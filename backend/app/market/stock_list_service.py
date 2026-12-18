from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import datetime
from typing import Any, Optional

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.domain.models import Capability, RealtimeQuote, Stock
from app.providers.router import DataRouter, ProviderUnavailableError, _HealthStats
from app.storage.duckdb_store import DuckDBWarehouse
from app.ws.hub import WebSocketHub

logger = logging.getLogger(__name__)

_VALID_SORT_FIELDS = {"change_pct", "price", "turnover_rate", "amount", "total_mv", "pe_ttm"}


def _estimate_turnover_rate(circ_mv: Optional[float], amount: Optional[float]) -> Optional[float]:
    if circ_mv is None or amount is None or circ_mv <= 0 or amount < 0:
        return None
    if amount == 0:
        return 0.0
    return round((amount / circ_mv) * 100.0, 2)


def _merge_stock_quote(
    stock: Stock,
    quote: Optional[RealtimeQuote],
    prev_item: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    turnover_rate: Optional[float] = None
    volume_ratio: Optional[float] = None
    if quote is not None:
        turnover_rate = quote.turnover_rate
        if turnover_rate is None:
            turnover_rate = _estimate_turnover_rate(stock.circ_mv, quote.amount)
        if turnover_rate is None and prev_item is not None:
            turnover_rate = prev_item.get("turnover_rate")
        volume_ratio = quote.volume_ratio
        if volume_ratio is None and prev_item is not None:
            volume_ratio = prev_item.get("volume_ratio")
    elif prev_item is not None:
        turnover_rate = prev_item.get("turnover_rate")
        volume_ratio = prev_item.get("volume_ratio")

    return {
        **stock.model_dump(mode="json"),
        "price": quote.price if quote else (prev_item.get("price") if prev_item else None),
        "change_pct": quote.change_pct if quote else (prev_item.get("change_pct") if prev_item else None),
        "turnover_rate": turnover_rate,
        "volume_ratio": volume_ratio,
        "amount": quote.amount if quote else (prev_item.get("amount") if prev_item else None),
        "is_limit_up": quote.is_limit_up if quote else (bool(prev_item.get("is_limit_up")) if prev_item else False),
        "is_limit_down": quote.is_limit_down if quote else (bool(prev_item.get("is_limit_down")) if prev_item else False),
        "trade_time": (
            quote.trade_time.isoformat() if quote.trade_time_verified else None
        ) if quote else (prev_item.get("trade_time") if prev_item else None),
    }


def _compute_coverage(
    stocks: list[Stock], quoted_codes: set[str]
) -> tuple[float, dict[str, dict[str, int]]]:
    by_ex: dict[str, dict[str, int]] = {}
    for s in stocks:
        bucket = by_ex.setdefault(s.exchange, {"quoted": 0, "total": 0})
        bucket["total"] += 1
        if s.ts_code in quoted_codes:
            bucket["quoted"] += 1
    total = len(stocks)
    pct = round((len(quoted_codes) / total) * 100.0, 2) if total > 0 else 0.0
    return pct, by_ex


class StockListService:
    """Hybrid tiered full A-share snapshot cache with coverage backfill, fast-tier quote overlay, and WS notifications."""

    def __init__(
        self,
        router: DataRouter,
        warehouse: DuckDBWarehouse,
        aggregator: Any,
        *,
        cache_ttl_seconds: float = 10.0,
        min_force_refresh_interval: float = 3.0,
        idle_ttl_seconds: float = 300.0,
        calendar: Optional[TradingCalendar] = None,
        ws_hub: Optional[WebSocketHub] = None,
    ) -> None:
        self.router = router
        self.warehouse = warehouse
        self.aggregator = aggregator
        self.cache_ttl_seconds = float(cache_ttl_seconds)
        self._min_force_interval = float(min_force_refresh_interval)
        self._idle_ttl_seconds = float(idle_ttl_seconds)
        self.calendar = calendar
        self.ws_hub = ws_hub

        self._items: list[dict[str, Any]] = []
        self._index_by_code: dict[str, int] = {}
        self._fetched_at: Optional[datetime] = None
        self._quote_time: Optional[datetime] = None
        self._monotonic_ts: float = 0.0
        self._last_access_mono: float = 0.0
        self._source: str = "local"
        self._is_degraded: bool = False
        self._snapshot_version: int = 0
        self._coverage_pct: float = 0.0
        self._exchange_coverage: dict[str, dict[str, int]] = {}
        self._lock = asyncio.Lock()
        self._bg_refresh_task: Optional[asyncio.Task[Any]] = None

    def get_cached_snapshot_quotes(self) -> tuple[list[dict[str, Any]], bool]:
        """Non-blocking snapshot accessor for MarketAggregator breadth computation."""
        return list(self._items), self._is_degraded

    def get_cached_quote_item(self, ts_code: str) -> Optional[dict[str, Any]]:
        """O(1) non-blocking lookup of a single stock's latest cached snapshot entry."""
        idx = self._index_by_code.get(ts_code)
        if idx is None or idx >= len(self._items):
            return None
        return dict(self._items[idx])

    @property
    def snapshot_source(self) -> str:
        return self._source

    def has_recent_activity(self, window_seconds: float = 60.0) -> bool:
        return self._last_access_mono > 0.0 and (time.monotonic() - self._last_access_mono) <= window_seconds

    def _effective_ttl(self) -> float:
        if self.calendar is None or self.calendar.is_live_polling_session():
            return self.cache_ttl_seconds
        return max(self.cache_ttl_seconds, self._idle_ttl_seconds)

    def apply_quote_overlay(self, quotes: list[RealtimeQuote], provider_id: str = "") -> int:
        """Apply fast-tier visible/watchlist quotes into the shared snapshot in O(k) time."""
        if not quotes or not self._items:
            return 0
        updated = 0
        latest_trade_time = self._quote_time
        for q in quotes:
            idx = self._index_by_code.get(q.ts_code)
            if idx is None or idx >= len(self._items):
                continue
            prev = self._items[idx]
            turnover_rate = q.turnover_rate
            if turnover_rate is None:
                turnover_rate = _estimate_turnover_rate(prev.get("circ_mv"), q.amount)
            if turnover_rate is None:
                turnover_rate = prev.get("turnover_rate")
            volume_ratio = q.volume_ratio if q.volume_ratio is not None else prev.get("volume_ratio")
            self._items[idx] = {
                **prev,
                "price": q.price,
                "change_pct": q.change_pct,
                "turnover_rate": turnover_rate,
                "volume_ratio": volume_ratio,
                "amount": q.amount,
                "is_limit_up": q.is_limit_up,
                "is_limit_down": q.is_limit_down,
                "trade_time": q.trade_time.isoformat() if q.trade_time_verified else None,
            }
            if latest_trade_time is None or (q.trade_time and q.trade_time > latest_trade_time):
                latest_trade_time = q.trade_time
            updated += 1
        if updated > 0:
            self._snapshot_version += 1
            if latest_trade_time is not None:
                self._quote_time = latest_trade_time
        return updated

    async def shutdown(self) -> None:
        if self._bg_refresh_task is not None and not self._bg_refresh_task.done():
            self._bg_refresh_task.cancel()
            try:
                await self._bg_refresh_task
            except (asyncio.CancelledError, Exception):
                pass
            self._bg_refresh_task = None

    async def _fetch_full_snapshot(
        self,
    ) -> tuple[list[dict[str, Any]], str, bool, datetime, Optional[datetime], float, dict[str, dict[str, int]]]:
        """Fetch full A-share stock+quote snapshot with coverage gate and targeted missing-code backfill."""
        existing_stocks = await self.warehouse.query_stocks(limit=10000, offset=0)
        existing_by_code = {s.ts_code: s for s in existing_stocks}
        prev_items_by_code = {str(item["ts_code"]): item for item in self._items if "ts_code" in item}

        # Tier 1: When DuckDB already holds the full catalog (>= 1000 stocks), batch-fetch quotes via Tencent/Sina
        if len(existing_stocks) >= 1000:
            codes = [s.ts_code for s in existing_stocks]
            try:
                q_env = await asyncio.wait_for(
                    self.router.fetch(
                        Capability.REALTIME_QUOTE,
                        "fetch_realtime_quotes",
                        codes,
                        cache_key="quotes:full_market",
                        per_attempt_timeout=18.0,
                    ),
                    timeout=18.0,
                )
                qmap: dict[str, RealtimeQuote] = {q.ts_code: q for q in q_env.data}
                source = q_env.provider_id
                is_router_cache = source.startswith("cache:")
                is_degraded = bool(q_env.is_degraded) or is_router_cache

                # Backfill only missing codes from backup provider when primary coverage is incomplete
                missing_codes = [c for c in codes if c not in qmap]
                if not is_router_cache and missing_codes and (len(qmap) / len(codes)) < 0.98:
                    try:
                        backup_env = await asyncio.wait_for(
                            self.router.fetch(
                                Capability.REALTIME_QUOTE,
                                "fetch_realtime_quotes",
                                missing_codes,
                                exclude_providers={q_env.provider_id},
                                per_attempt_timeout=12.0,
                            ),
                            timeout=12.0,
                        )
                        backfilled = 0
                        for q in backup_env.data:
                            if q.ts_code not in qmap:
                                qmap[q.ts_code] = q
                                backfilled += 1
                        if backfilled > 0:
                            source = f"{q_env.provider_id}+{backup_env.provider_id}"
                    except Exception as bf_exc:
                        logger.debug("Missing-code backfill skipped/failed (%d missing): %s", len(missing_codes), bf_exc)

                coverage_pct, exchange_coverage = _compute_coverage(existing_stocks, set(qmap.keys()))
                min_required = max(50, int(len(existing_stocks) * 0.8))
                if len(qmap) >= min_required or (is_router_cache and len(qmap) >= 50):
                    merged = [
                        _merge_stock_quote(s, qmap.get(s.ts_code), prev_items_by_code.get(s.ts_code))
                        for s in existing_stocks
                    ]
                    quote_times = [q.trade_time for q in qmap.values() if q.trade_time is not None]
                    quote_time = max(quote_times) if quote_times else q_env.fetched_at
                    if coverage_pct < 95.0:
                        is_degraded = True
                    return merged, source, is_degraded, q_env.fetched_at, quote_time, coverage_pct, exchange_coverage
                logger.warning(
                    "Full-market quote coverage below 80%% gate (%d/%d = %.1f%% from %s), falling back to spot snapshot",
                    len(qmap),
                    len(existing_stocks),
                    coverage_pct,
                    source,
                )
            except Exception as exc:
                logger.warning("Full-market batched quote refresh failed, falling back to spot snapshot: %s", exc)

        # Tier 2: Full spot snapshot providers (Sina hs_a paged -> EastMoney follow_redirects paged)
        candidates = await self.router._ordered_candidates(Capability.STOCK_BASIC)
        now_mono = time.monotonic()
        errors: list[str] = []

        for idx, prov in enumerate(candidates):
            if prov.provider_id not in ("eastmoney", "sina") and not hasattr(prov, "fetch_market_spot_snapshot"):
                continue
            stat = self.router._health.setdefault((prov.provider_id, Capability.STOCK_BASIC.value), _HealthStats())
            if stat.cooldown_until > now_mono:
                continue
            try:
                pairs = await asyncio.wait_for(prov.fetch_market_spot_snapshot(), timeout=22.0)
            except NotImplementedError:
                continue
            except Exception as exc:
                errors.append(f"{prov.provider_id}: {exc}")
                logger.warning("Spot snapshot provider %s failed: %s", prov.provider_id, exc)
                if stat is not None:
                    stat.total_calls += 1
                    stat.failed_calls += 1
                    stat.last_error = str(exc)[:200]
                    stat.cooldown_until = time.monotonic() + self.router.cooldown_seconds
                continue

            if not pairs:
                continue

            # Preserve existing DuckDB industry/concepts metadata if the spot source omits them (e.g., Sina)
            enriched_stocks: list[Stock] = []
            merged_items: list[dict[str, Any]] = []
            quote_times: list[datetime] = []
            for s, q in pairs:
                prev = existing_by_code.get(s.ts_code)
                if prev is not None:
                    merged_stock = s.model_copy(
                        update={
                            "industry": s.industry or prev.industry,
                            "concepts": s.concepts or prev.concepts,
                            "list_date": s.list_date or prev.list_date,
                            "total_mv": s.total_mv if s.total_mv is not None else prev.total_mv,
                            "circ_mv": s.circ_mv if s.circ_mv is not None else prev.circ_mv,
                            "pe_ttm": s.pe_ttm if s.pe_ttm is not None else prev.pe_ttm,
                            "pb": s.pb if s.pb is not None else prev.pb,
                        }
                    )
                else:
                    merged_stock = s
                enriched_stocks.append(merged_stock)
                merged_items.append(_merge_stock_quote(merged_stock, q, prev_items_by_code.get(merged_stock.ts_code)))
                if q and q.trade_time is not None:
                    quote_times.append(q.trade_time)

            # Auto-backfill DuckDB catalog when local DB only had starter seeds or when refreshing full catalog
            if len(enriched_stocks) > 50 and (len(existing_stocks) < 100 or prov.provider_id == "eastmoney"):
                try:
                    await self.warehouse.upsert_stocks(enriched_stocks)
                except Exception as exc:
                    logger.warning("Failed to auto-backfill DuckDB stocks catalog: %s", exc)

            fetched_at = datetime.now(SHANGHAI_TZ)
            quote_time = max(quote_times) if quote_times else fetched_at
            quoted_codes = {s.ts_code for s, q in pairs if q is not None}
            coverage_pct, exchange_coverage = _compute_coverage(enriched_stocks, quoted_codes)
            return merged_items, prov.provider_id, idx > 0 or bool(errors), fetched_at, quote_time, coverage_pct, exchange_coverage

        raise RuntimeError("全 A 行情快照源暂不可用：" + ("; ".join(errors) or "无可用数据源"))

    async def _broadcast_snapshot_updated(self) -> None:
        if self.ws_hub is None or not self.ws_hub.has_channel_subscribers("market.stock_list"):
            return
        try:
            await self.ws_hub.broadcast(
                "market.stock_list",
                "snapshot_updated",
                {
                    "version": self._snapshot_version,
                    "cached_at": (self._fetched_at or datetime.now(SHANGHAI_TZ)).isoformat(),
                    "quote_time": (self._quote_time or self._fetched_at or datetime.now(SHANGHAI_TZ)).isoformat(),
                    "snapshot_source": self._source,
                    "is_degraded": self._is_degraded,
                    "coverage_pct": self._coverage_pct,
                    "total": len(self._items),
                },
            )
        except Exception as exc:
            logger.debug("StockListService WS broadcast failed: %s", exc)

    async def _refresh_locked(self, *, force: bool = False) -> bool:
        updated = False
        async with self._lock:
            now_mono = time.monotonic()
            age = now_mono - self._monotonic_ts if self._monotonic_ts > 0 else float("inf")
            eff_ttl = self._effective_ttl()
            if self._items:
                if not force and age < eff_ttl:
                    return True
                if force and age < self._min_force_interval:
                    return True
            try:
                result = await self._fetch_full_snapshot()
                # Support 3-tuple mocks in existing tests as well as full 7-tuple
                if len(result) == 3:
                    items, source, is_degraded = result  # type: ignore[misc]
                    fetched_at = datetime.now(SHANGHAI_TZ)
                    quote_time = fetched_at
                    coverage_pct = 100.0 if items else 0.0
                    exchange_coverage: dict[str, dict[str, int]] = {}
                else:
                    items, source, is_degraded, fetched_at, quote_time, coverage_pct, exchange_coverage = result
                if items:
                    self._items = items
                    self._index_by_code = {str(item["ts_code"]): idx for idx, item in enumerate(items) if "ts_code" in item}
                    self._fetched_at = fetched_at
                    self._quote_time = quote_time
                    self._monotonic_ts = time.monotonic()
                    self._source = source
                    self._is_degraded = is_degraded
                    self._coverage_pct = coverage_pct
                    self._exchange_coverage = exchange_coverage
                    self._snapshot_version += 1
                    updated = True
            except Exception as exc:
                logger.warning("StockListService refresh failed: %s", exc)
                if self._items:
                    self._is_degraded = True
                    # Back off before retrying SWR so failed upstreams aren't hammered on every request
                    self._monotonic_ts = time.monotonic() - eff_ttl + min(10.0, eff_ttl)
                    return True
                return False
        if updated:
            await self._broadcast_snapshot_updated()
            return True
        return False

    async def refresh_full_snapshot_if_due(self, *, force: bool = False) -> bool:
        """Called by IntradayPoller during active sessions to proactively refresh the shared full snapshot."""
        now_mono = time.monotonic()
        age = now_mono - self._monotonic_ts if self._monotonic_ts > 0 else float("inf")
        if not force and self._items and age < self._effective_ttl():
            return False
        return await self._refresh_locked(force=force)

    def _schedule_bg_refresh(self) -> None:
        if self._bg_refresh_task is not None and not self._bg_refresh_task.done():
            return
        self._bg_refresh_task = asyncio.create_task(self._refresh_locked(force=False), name="stock-list-swr")

    async def _fallback_option_a_page(
        self,
        *,
        search: str,
        industry: str,
        board: str,
        quick_filter: str,
        sort_by: str,
        sort_dir: str,
        page: int,
        page_size: int,
        offset_override: Optional[int],
    ) -> dict[str, Any]:
        """Option A graceful fallback: DuckDB filtered pagination + current-page quote fetch."""
        total = await self.warehouse.count_stocks()
        filtered_total = await self.warehouse.count_stocks(search=search, industry=industry, board=board)
        total_pages = max(1, math.ceil(filtered_total / max(1, page_size)))
        if offset_override is not None:
            offset = max(0, offset_override)
            eff_page = (offset // max(1, page_size)) + 1
        else:
            eff_page = min(max(1, page), total_pages)
            offset = (eff_page - 1) * page_size

        stocks = await self.warehouse.query_stocks(
            search=search, industry=industry, board=board, limit=page_size, offset=offset
        )
        quote_map: dict[str, RealtimeQuote] = {}
        if stocks:
            try:
                q_env = await self.aggregator.refresh_quotes([s.ts_code for s in stocks])
                quote_map = {q.ts_code: q for q in q_env.data}
            except ProviderUnavailableError:
                pass
        items = [_merge_stock_quote(s, quote_map.get(s.ts_code)) for s in stocks]
        if quick_filter and quick_filter.upper() != "ALL":
            items = self._apply_quick_filter(items, quick_filter)
            filtered_total = len(items)
            total_pages = 1
            eff_page = 1
        items = self._sort_items(items, sort_by, sort_dir)
        return {
            "total": total,
            "filtered_total": filtered_total,
            "page": eff_page,
            "page_size": page_size,
            "total_pages": total_pages,
            "cached_at": datetime.now(SHANGHAI_TZ).isoformat(),
            "cache_ttl_seconds": int(self.cache_ttl_seconds),
            "snapshot_source": "local_fallback",
            "is_degraded": True,
            "items": items,
        }

    @staticmethod
    def _apply_quick_filter(items: list[dict[str, Any]], quick_filter: str) -> list[dict[str, Any]]:
        qf = quick_filter.upper()
        if qf == "LIMIT_UP":
            return [x for x in items if x.get("is_limit_up")]
        if qf == "STRONG":
            return [x for x in items if (x.get("change_pct") is not None and float(x["change_pct"]) > 3.0)]
        if qf == "HIGH_TURNOVER":
            return [x for x in items if (x.get("turnover_rate") is not None and float(x["turnover_rate"]) > 5.0)]
        return items

    @staticmethod
    def _sort_items(items: list[dict[str, Any]], sort_by: str, sort_dir: str) -> list[dict[str, Any]]:
        field = sort_by if sort_by in _VALID_SORT_FIELDS else "change_pct"
        desc = sort_dir.lower() != "asc"

        # Place None values strictly at the bottom regardless of asc/desc
        with_val = [x for x in items if x.get(field) is not None]
        without_val = [x for x in items if x.get(field) is None]
        with_val.sort(key=lambda x: float(x[field]), reverse=desc)
        return with_val + without_val

    async def query_page(
        self,
        *,
        search: str = "",
        industry: str = "",
        board: str = "ALL",
        quick_filter: str = "ALL",
        sort_by: str = "change_pct",
        sort_dir: str = "desc",
        page: int = 1,
        page_size: int = 50,
        offset_override: Optional[int] = None,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        eff_page = max(1, int(page))
        eff_size = max(1, min(200, int(page_size)))
        now_mono = time.monotonic()
        self._last_access_mono = now_mono
        age = now_mono - self._monotonic_ts if self._monotonic_ts > 0 else float("inf")
        eff_ttl = self._effective_ttl()

        has_snapshot = bool(self._items)
        if force_refresh or not has_snapshot:
            has_snapshot = await self._refresh_locked(force=force_refresh)
        elif age >= eff_ttl:
            # Stale-While-Revalidate: return current snapshot immediately while refreshing once in background
            self._schedule_bg_refresh()

        if not has_snapshot:
            return await self._fallback_option_a_page(
                search=search,
                industry=industry,
                board=board,
                quick_filter=quick_filter,
                sort_by=sort_by,
                sort_dir=sort_dir,
                page=eff_page,
                page_size=eff_size,
                offset_override=offset_override,
            )

        snapshot = list(self._items)
        total = len(snapshot)
        filtered = snapshot

        kw = search.strip().lower()
        if kw:
            filtered = [
                x
                for x in filtered
                if kw in str(x.get("ts_code", "")).lower()
                or kw in str(x.get("symbol", "")).lower()
                or kw in str(x.get("name", "")).lower()
                or kw in str(x.get("industry", "")).lower()
                or any(kw in str(c).lower() for c in (x.get("concepts") or []))
            ]

        ind = industry.strip()
        if ind:
            filtered = [x for x in filtered if str(x.get("industry", "")) == ind]

        brd = board.strip().upper()
        if brd and brd != "ALL":
            filtered = [x for x in filtered if str(x.get("board", "")).upper() == brd]

        if quick_filter and quick_filter.upper() != "ALL":
            filtered = self._apply_quick_filter(filtered, quick_filter)

        filtered = self._sort_items(filtered, sort_by, sort_dir)
        filtered_total = len(filtered)
        total_pages = max(1, math.ceil(filtered_total / eff_size))
        if offset_override is not None:
            start = max(0, offset_override)
            eff_page = (start // eff_size) + 1
        else:
            eff_page = min(eff_page, total_pages)
            start = (eff_page - 1) * eff_size
        page_items = filtered[start : start + eff_size]

        return {
            "total": total,
            "filtered_total": filtered_total,
            "page": eff_page,
            "page_size": eff_size,
            "total_pages": total_pages,
            "cached_at": (self._fetched_at or datetime.now(SHANGHAI_TZ)).isoformat(),
            "quote_time": (self._quote_time or self._fetched_at or datetime.now(SHANGHAI_TZ)).isoformat(),
            "cache_ttl_seconds": int(self.cache_ttl_seconds),
            "snapshot_source": self._source,
            "snapshot_version": self._snapshot_version,
            "coverage_pct": self._coverage_pct,
            "exchange_coverage": self._exchange_coverage,
            "is_degraded": self._is_degraded,
            "items": page_items,
        }
