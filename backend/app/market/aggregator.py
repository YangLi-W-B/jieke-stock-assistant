from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Callable, Literal

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.domain.models import (
    Capability,
    DataEnvelope,
    IndexQuote,
    LimitUpItem,
    MarketDataStatus,
    MarketOverview,
    RealtimeQuote,
    SectorQuote,
    Stock,
)
from app.providers.router import DataRouter, ProviderUnavailableError
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore

CORE_INDICES: list[tuple[str, str]] = [
    ("000001.SH", "上证指数"),
    ("399001.SZ", "深证成指"),
    ("399006.SZ", "创业板指"),
    ("000688.SH", "科创50"),
    ("000300.SH", "沪深300"),
    ("000852.SH", "中证1000"),
]

CORE_ETFS: list[tuple[str, str, str]] = [
    # 宽基指数 (Broad)
    ("510300.SH", "沪深300ETF", "BROAD"),
    ("510500.SH", "中证500ETF", "BROAD"),
    ("512100.SH", "中证1000ETF", "BROAD"),
    ("563300.SH", "中证2000ETF", "BROAD"),
    ("588000.SH", "科创50ETF", "BROAD"),
    ("159915.SZ", "创业板ETF", "BROAD"),
    ("159949.SZ", "创业板50ETF", "BROAD"),
    ("510050.SH", "上证50ETF", "BROAD"),
    ("510880.SH", "红利ETF", "BROAD"),
    # 科技与成长 (Tech)
    ("588200.SH", "科创芯片ETF", "TECH"),
    ("512480.SH", "半导体ETF", "TECH"),
    ("159995.SZ", "芯片ETF", "TECH"),
    ("515880.SH", "通信ETF", "TECH"),
    ("159819.SZ", "人工智能ETF", "TECH"),
    ("562500.SH", "机器人ETF", "TECH"),
    ("515000.SH", "科技ETF", "TECH"),
    ("159869.SZ", "游戏ETF", "TECH"),
    ("512980.SH", "传媒ETF", "TECH"),
    # 顺周期与制造 (Industry)
    ("512000.SH", "券商ETF", "SECTOR"),
    ("512880.SH", "证券ETF", "SECTOR"),
    ("512800.SH", "银行ETF", "SECTOR"),
    ("512660.SH", "军工ETF", "SECTOR"),
    ("515030.SH", "新能源车ETF", "SECTOR"),
    ("159755.SZ", "电池ETF", "SECTOR"),
    ("515790.SH", "光伏ETF", "SECTOR"),
    ("516160.SH", "新能源ETF", "SECTOR"),
    ("512400.SH", "有色金属ETF", "SECTOR"),
    ("515220.SH", "煤炭ETF", "SECTOR"),
    ("515210.SH", "钢铁ETF", "SECTOR"),
    ("512200.SH", "房地产ETF", "SECTOR"),
    # 医药与消费 (Consumer)
    ("512010.SH", "医药ETF", "CONSUMER"),
    ("512170.SH", "医疗ETF", "CONSUMER"),
    ("159928.SZ", "消费ETF", "CONSUMER"),
    ("512690.SH", "酒ETF", "CONSUMER"),
    # 跨境 / 商品 / 国债 (Global & Bond)
    ("518880.SH", "黄金ETF", "GLOBAL"),
    ("513180.SH", "恒生科技ETF", "GLOBAL"),
    ("513050.SH", "中概互联ETF", "GLOBAL"),
    ("513330.SH", "恒生互联网ETF", "GLOBAL"),
    ("513060.SH", "恒生医疗ETF", "GLOBAL"),
    ("513100.SH", "纳指ETF", "GLOBAL"),
    ("513500.SH", "标普500ETF", "GLOBAL"),
    ("511090.SH", "30年国债ETF", "BOND"),
    ("511260.SH", "十年国债ETF", "BOND"),
    ("511010.SH", "国债ETF", "BOND"),
]
POOL_TYPES = ("SEALED", "BROKEN", "LIMIT_DOWN")


def _sentiment_label(score: int) -> str:
    if score >= 80:
        return "高潮过热"
    if score >= 65:
        return "主升发酵"
    if score >= 45:
        return "震荡轮动"
    if score >= 28:
        return "分歧退潮"
    return "冰点防守"


def _is_post_close_final(now: datetime, target_date: date, cutoff_hm: tuple[int, int]) -> bool:
    local = now.astimezone(SHANGHAI_TZ) if now.tzinfo else now.replace(tzinfo=SHANGHAI_TZ)
    return target_date < local.date() or (
        target_date == local.date() and (local.hour, local.minute) >= cutoff_hm
    )


class MarketAggregator:
    """Aggregates live market overview, sectors, fund flow, and limit-up ladder with local fallback."""

    def __init__(
        self,
        router: DataRouter,
        warehouse: DuckDBWarehouse,
        calendar: TradingCalendar | None = None,
        stock_list_service: Any = None,
        sqlite: SQLiteStore | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.router = router
        self.warehouse = warehouse
        self.calendar = calendar or TradingCalendar()
        self.stock_list_service = stock_list_service
        self.sqlite = sqlite
        self._now_fn = now_fn
        self._latest_quotes: dict[str, RealtimeQuote] = {}
        self._limit_up_cache: DataEnvelope[list[LimitUpItem]] | None = None
        self._limit_up_cache_day: date | None = None
        self._limit_up_cache_phase: str | None = None
        self._limit_up_cache_mono: float = 0.0
        self._limit_up_lock = asyncio.Lock()

    def _now(self) -> datetime:
        dt = self._now_fn() if self._now_fn is not None else datetime.now(SHANGHAI_TZ)
        return dt.astimezone(SHANGHAI_TZ) if dt.tzinfo else dt.replace(tzinfo=SHANGHAI_TZ)

    def _quote_ttl(self, now: datetime) -> float:
        session = self.calendar.get_session(now)
        if session in ("AUCTION", "INTRADAY"):
            return 8.0
        if session == "NOON_BREAK":
            return 30.0
        return 300.0

    def _market_phase(self, now: datetime, target: date, cutoff_hm: tuple[int, int] = (15, 5)) -> str:
        if _is_post_close_final(now, target, cutoff_hm):
            return "final"
        return self.calendar.get_session(now)

    async def _is_archive_finalized(self, dataset: str, now: datetime, target: date) -> bool:
        if target < now.date():
            return True
        if self.sqlite is not None:
            return await self.sqlite.is_archive_finalized(dataset, target)
        return False

    async def _mark_archive_finalized(self, dataset: str, day: date, source: str) -> None:
        if self.sqlite is not None:
            await self.sqlite.mark_archive_finalized(dataset, day, source)

    def _status(
        self, now: datetime, *, source: str, trade_date: date | None = None,
        quote_time: datetime | None = None, covered: int | None = None, total: int | None = None,
        estimated: bool = False, partial: bool = False,
    ) -> MarketDataStatus:
        if estimated:
            state = "estimated"
        elif partial:
            state = "partial"
        elif trade_date is None:
            state = "unknown_date" if covered else "missing"
        elif trade_date < self.calendar.market_data_day(now):
            state = "delayed" if self.calendar.is_live_polling_session(now) else "previous"
        elif trade_date < now.date():
            state = "previous"
        elif self.calendar.is_live_polling_session(now) and quote_time is not None:
            state = "live" if 0 <= (now - quote_time).total_seconds() <= 30 else "delayed"
        else:
            state = "dated"
        return MarketDataStatus(
            state=state, trade_date=trade_date, quote_time=quote_time, source=source, covered=covered, total=total,
        )

    def _quote_time(self, value: datetime | str | None, now: datetime) -> datetime | None:
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                return None
        if value is None:
            return None
        local = value.astimezone(SHANGHAI_TZ) if value.tzinfo else value.replace(tzinfo=SHANGHAI_TZ)
        if local <= now and self.calendar.is_trading_day(local.date()):
            return local
        return None

    def _same_day_quotes(
        self, qmap: dict[str, RealtimeQuote], now: datetime,
    ) -> tuple[dict[str, RealtimeQuote], datetime | None]:
        dated = {
            code: ts for code, q in qmap.items()
            if q.trade_time_verified and (ts := self._quote_time(q.trade_time, now)) is not None
        }
        latest = max(dated.values(), default=None)
        if latest is None:
            return {}, None
        return {code: qmap[code] for code, ts in dated.items() if ts.date() == latest.date()}, latest

    async def refresh_quotes(
        self, ts_codes: list[str], *, force_refresh: bool = False
    ) -> DataEnvelope[list[RealtimeQuote]]:
        now = self._now()
        if not ts_codes:
            return DataEnvelope(data=[], provider_id="none", fetched_at=now)
        env = await self.router.fetch(
            Capability.REALTIME_QUOTE,
            "fetch_realtime_quotes",
            ts_codes,
            cache_key=f"quotes:{','.join(sorted(ts_codes[:20]))}:{len(ts_codes)}",
            ttl_seconds=self._quote_ttl(now),
            per_attempt_timeout=4.0,
            force_refresh=force_refresh,
        )
        for q in env.data:
            self._latest_quotes[q.ts_code] = q
        return env

    async def _sample_market_quotes(self) -> tuple[list[Stock], dict[str, RealtimeQuote], str, bool]:
        stocks = await self.warehouse.query_stocks(limit=240, offset=0)
        if not stocks:
            return [], {}, "local", False
        codes = [s.ts_code for s in stocks]
        try:
            env = await self.refresh_quotes(codes)
            qmap = {q.ts_code: q for q in env.data}
            return stocks, qmap, env.provider_id, env.is_degraded
        except ProviderUnavailableError:
            return stocks, {c: self._latest_quotes[c] for c in codes if c in self._latest_quotes}, "cache", True

    @staticmethod
    def _dedupe_sectors(rows: list[SectorQuote]) -> list[SectorQuote]:
        best: dict[tuple[str, str], SectorQuote] = {}
        for row in rows:
            key = (row.sector_type, row.name.strip())
            prev = best.get(key)
            if prev is None:
                best[key] = row
                continue
            cur_rank = (
                1 if row.net_inflow is not None else 0,
                1 if row.leader_name else 0,
                float(row.amount or 0.0),
                abs(float(row.change_pct or 0.0)),
            )
            prev_rank = (
                1 if prev.net_inflow is not None else 0,
                1 if prev.leader_name else 0,
                float(prev.amount or 0.0),
                abs(float(prev.change_pct or 0.0)),
            )
            if cur_rank > prev_rank:
                best[key] = row
        return sorted(best.values(), key=lambda x: (-x.change_pct, x.sector_code))

    async def _load_saved_indices(self) -> tuple[list[IndexQuote], str]:
        if self.sqlite is None:
            return [], "sqlite"
        try:
            state = await self.sqlite.get_sync_state("last_indices_snapshot")
        except Exception:
            return [], "sqlite"
        raw_items = state.get("indices")
        if not isinstance(raw_items, list) or not raw_items:
            return [], "sqlite"
        parsed: list[IndexQuote] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            try:
                parsed.append(IndexQuote.model_validate(item))
            except Exception:
                continue
        prov = str(state.get("provider_id") or "sqlite").removeprefix("cache:").removeprefix("archive:")
        return parsed, prov or "sqlite"

    async def _save_indices_snapshot(self, indices: list[IndexQuote], provider_id: str, now: datetime) -> None:
        if self.sqlite is None or not indices:
            return
        try:
            await self.sqlite.set_sync_state(
                "last_indices_snapshot",
                {
                    "saved_at": now.isoformat(),
                    "provider_id": provider_id.removeprefix("cache:"),
                    "indices": [item.model_dump(mode="json") for item in indices],
                },
            )
        except Exception:
            pass

    async def get_market_overview(
        self,
        *,
        prefer_archive: bool = False,
        force_refresh: bool = False,
    ) -> DataEnvelope[MarketOverview]:
        now = self._now()
        session = self.calendar.get_session(now)
        index_codes = [c for c, _ in CORE_INDICES]
        quote_ttl = self._quote_ttl(now)
        target_day = self.calendar.market_data_day(now)

        async def _fetch_indices() -> tuple[list[IndexQuote], str, bool, str | None]:
            saved_indices, saved_prov = await self._load_saved_indices()
            if prefer_archive and not force_refresh and saved_indices:
                saved_times = [self._quote_time(item.trade_time, now) for item in saved_indices]
                latest_saved = max((ts for ts in saved_times if ts is not None), default=None)
                if (
                    latest_saved is not None
                    and latest_saved.date() == target_day
                    and _is_post_close_final(now, target_day, (15, 5))
                    and len(saved_indices) >= 4
                ):
                    return saved_indices, f"archive:{saved_prov}", False, None
            try:
                idx_env = await self.router.fetch(
                    Capability.REALTIME_QUOTE,
                    "fetch_index_quotes",
                    index_codes,
                    cache_key="indices:core",
                    ttl_seconds=quote_ttl,
                    per_attempt_timeout=4.0,
                    force_refresh=force_refresh,
                )
                if idx_env.data:
                    await self._save_indices_snapshot(idx_env.data, idx_env.provider_id, now)
                    return idx_env.data, idx_env.provider_id, idx_env.is_degraded, idx_env.degraded_reason
                if saved_indices:
                    return (
                        saved_indices,
                        f"archive:{saved_prov}",
                        True,
                        idx_env.degraded_reason or "cached_indices_fallback (empty_upstream)",
                    )
                return [], idx_env.provider_id, idx_env.is_degraded, idx_env.degraded_reason
            except ProviderUnavailableError as exc:
                if saved_indices:
                    return saved_indices, f"archive:{saved_prov}", True, f"cached_indices_fallback ({exc})"
                return [], "local", True, str(exc)

        (indices, provider_id, is_degraded, degraded_reason), ladder = await asyncio.gather(
            _fetch_indices(),
            self.get_limit_up_ladder(prefer_archive=prefer_archive, force_refresh=force_refresh),
        )

        index_times = [(item.code, self._quote_time(item.trade_time, now)) for item in indices]
        index_time = max((ts for _, ts in index_times if ts is not None), default=None)
        dated_index_codes = {
            code for code, ts in index_times if ts is not None and index_time and ts.date() == index_time.date()
        }
        index_status = self._status(
            now, source=provider_id, trade_date=index_time.date() if index_time else None, quote_time=index_time,
            covered=len(indices), total=len(index_codes),
            partial=bool(index_time and len(dated_index_codes) < len(index_codes)),
        )

        snap_items: list[dict[str, Any]] = []
        if self.stock_list_service is not None:
            snap_items, q_deg = self.stock_list_service.get_cached_snapshot_quotes()
            if len(snap_items) < 50:
                refresh_fn = getattr(self.stock_list_service, "refresh_full_snapshot_if_due", None)
                if callable(refresh_fn):
                    try:
                        await asyncio.wait_for(refresh_fn(force=False), timeout=12.0)
                        snap_items, q_deg = self.stock_list_service.get_cached_snapshot_quotes()
                    except Exception:
                        pass
        else:
            q_deg = False

        q_pid = getattr(self.stock_list_service, "snapshot_source", None) or "shared_snapshot"
        total = len(snap_items)
        partial_breadth = False
        if len(snap_items) >= 50:
            dated = [
                (item, ts) for item in snap_items
                if item.get("change_pct") is not None and (ts := self._quote_time(item.get("trade_time"), now))
            ]
            breadth_time = max((ts for _, ts in dated), default=None)
            breadth_rows = [item for item, ts in dated if ts.date() == breadth_time.date()] if breadth_time else []
            partial_breadth = 0 < len(breadth_rows) < total
            breadth_estimated = False
        else:
            # Prefer full-market DuckDB daily_bars breadth on the latest completed session when live snapshot isn't ready
            db_breadth: dict[str, Any] | None = None
            db_breadth_day: date | None = None
            day_breadth_fn = getattr(self.warehouse, "get_market_day_breadth", None)
            if callable(day_breadth_fn) and self.stock_list_service is not None:
                try:
                    for probe_day in (target_day, self.calendar.previous_trading_day(target_day)):
                        cand = await day_breadth_fn(probe_day)
                        if int(cand.get("sample_stocks") or 0) >= 500:
                            db_breadth = cand
                            db_breadth_day = probe_day
                            break
                except Exception:
                    db_breadth = None

            if db_breadth is not None and db_breadth_day is not None:
                up = int(db_breadth["up_count"])
                down = int(db_breadth["down_count"])
                flat = int(db_breadth["flat_count"])
                total = int(db_breadth["sample_stocks"])
                breadth_rows = []
                breadth_time = datetime(
                    db_breadth_day.year, db_breadth_day.month, db_breadth_day.day, 15, 0, tzinfo=SHANGHAI_TZ
                )
                q_pid = "archive:duckdb"
                q_deg = True
                breadth_estimated = False
            else:
                stocks, qmap, q_pid, q_deg = await self._sample_market_quotes()
                total = len(stocks)
                qmap, breadth_time = self._same_day_quotes(qmap, now)
                breadth_rows = [q.model_dump() for q in qmap.values()]
                breadth_estimated = bool(breadth_rows)

        if breadth_rows or (len(snap_items) >= 50):
            up = sum(1 for item in breadth_rows if item["change_pct"] > 0)
            down = sum(1 for item in breadth_rows if item["change_pct"] < 0)
            flat = sum(1 for item in breadth_rows if item["change_pct"] == 0)
            covered_breadth = len(breadth_rows)
        elif q_pid == "archive:duckdb":
            covered_breadth = up + down + flat
        else:
            up = down = flat = 0
            covered_breadth = 0
        fallback_amount = sum(float(item.get("amount") or 0.0) for item in breadth_rows)
        breadth_status = self._status(
            now, source=q_pid, trade_date=breadth_time.date() if breadth_time else None, quote_time=breadth_time,
            covered=covered_breadth, total=total,
            estimated=breadth_estimated, partial=partial_breadth,
        )

        pools = dict(ladder.pool_status or {})
        counts = {key: sum(item.status == key for item in ladder.data) for key in POOL_TYPES}
        for key, flag in (("SEALED", "is_limit_up"), ("LIMIT_DOWN", "is_limit_down")):
            if pools[key].state == "missing" and breadth_rows:
                counts[key] = sum(bool(item.get(flag)) for item in breadth_rows)
                pools[key] = breadth_status.model_copy(update={"state": "estimated"})
        limit_up, limit_down = counts["SEALED"], counts["LIMIT_DOWN"]
        max_consec = max(
            (x.consecutive_days for x in ladder.data if x.status == "SEALED" and x.consecutive_days is not None),
            default=None,
        )

        # Total market turnover from SH + SZ composite indices when available
        amount_codes = {"000001.SH", "399001.SZ"}
        if amount_codes <= dated_index_codes:
            total_amount = sum(i.amount for i in indices if i.code in amount_codes)
            amount_status = index_status
        else:
            total_amount = fallback_amount
            amount_status = breadth_status.model_copy(update={"state": "estimated"}) if breadth_rows else breadth_status

        # Compute 0-100 sentiment score from breadth + limit-up/down ratio
        total_cnt = max(1, up + down + flat)
        breadth_ratio = up / total_cnt
        dated_indices = [i for i in indices if i.code in dated_index_codes]
        avg_idx_pct = sum(i.change_pct for i in dated_indices) / len(dated_indices) if dated_indices else 0.0
        score = int(max(5, min(98, round(breadth_ratio * 70 + 15 + avg_idx_pct * 5 + (limit_up - limit_down) * 0.2))))

        if provider_id == "local" and q_pid != "local":
            provider_id = q_pid
        if q_deg and not degraded_reason:
            degraded_reason = f"quotes_degraded:{q_pid}"

        overview = MarketOverview(
            timestamp=now,
            session=session,
            indices=indices,
            total_amount=total_amount,
            up_count=up,
            down_count=down,
            flat_count=flat,
            limit_up_count=limit_up,
            limit_down_count=limit_down,
            broken_board_count=counts["BROKEN"] if pools["BROKEN"].state != "missing" else None,
            max_consecutive_boards=max_consec,
            sentiment_score=score,
            sentiment_label=_sentiment_label(score),
            index_status=index_status,
            breadth_status=breadth_status,
            amount_status=amount_status,
            pool_status=pools,
        )
        return DataEnvelope(
            data=overview,
            provider_id=provider_id,
            fetched_at=now,
            is_degraded=is_degraded or q_deg,
            degraded_reason=degraded_reason,
        )

    async def get_sectors(
        self,
        sector_type: Literal["INDUSTRY", "CONCEPT"] = "CONCEPT",
        *,
        prefer_archive: bool = False,
        force_refresh: bool = False,
    ) -> DataEnvelope[list[SectorQuote]]:
        now = self._now()
        end = self.calendar.market_data_day(now)
        dataset = f"sectors:{sector_type}"
        if prefer_archive and not force_refresh and await self._is_archive_finalized(dataset, now, end):
            archived, archive_source = await self.warehouse.query_sector_snapshot(sector_type, end)
            if archived and archived[0].trade_date == end:
                deduped = self._dedupe_sectors(archived)
                source = f"archive:{archive_source or 'duckdb'}"
                return DataEnvelope(
                    data=deduped,
                    provider_id=source,
                    fetched_at=now,
                    is_degraded=False,
                    market_status=self._status(now, source=source, trade_date=deduped[0].trade_date),
                )

        undated: list[SectorQuote] = []
        undated_source = ""
        phase = self._market_phase(now, end, (15, 5))
        try:
            env = await self.router.fetch(
                Capability.SECTOR_AND_HEATMAP,
                "fetch_sectors",
                sector_type,
                cache_key=f"sectors:{sector_type}:{end.isoformat()}:{phase}",
                ttl_seconds=120.0,
                per_attempt_timeout=14.0,
                force_refresh=force_refresh,
                accept=lambda rows: bool(rows) and any(row.sector_type == sector_type for row in rows),
            )
            valid = [
                s for s in env.data
                if s.sector_type == sector_type and s.date_basis in ("upstream", "verified_request")
                and s.trade_date is not None and s.trade_date <= end and self.calendar.is_trading_day(s.trade_date)
            ]
            if valid:
                source_name = env.provider_id.removeprefix("cache:")
                await self.warehouse.upsert_sector_quotes(valid, source=source_name)
                latest = max(s.trade_date for s in valid)
                if not env.provider_id.startswith("cache:") and _is_post_close_final(now, latest, (15, 5)):
                    await self._mark_archive_finalized(dataset, latest, source_name)
                return env.model_copy(update={
                    "data": self._dedupe_sectors([s for s in valid if s.trade_date == latest]),
                    "market_status": self._status(now, source=env.provider_id, trade_date=latest),
                })
            undated = [s for s in env.data if s.sector_type == sector_type and s.trade_date is None]
            undated_source = env.provider_id
        except ProviderUnavailableError as exc:
            reason = f"derived_from_quotes ({exc})"
        else:
            reason = "derived_from_quotes (sector_date_unverified_or_empty)"

        archived, archive_source = await self.warehouse.query_sector_snapshot(sector_type, end)
        if archived:
            deduped = self._dedupe_sectors(archived)
            source = f"archive:{archive_source}" if archive_source else "duckdb"
            return DataEnvelope(
                data=deduped, provider_id=source, fetched_at=now, is_degraded=True, degraded_reason=reason,
                market_status=self._status(now, source=source, trade_date=deduped[0].trade_date),
            )
        if undated:
            deduped_undated = self._dedupe_sectors(undated)
            return DataEnvelope(
                data=deduped_undated, provider_id=undated_source, fetched_at=env.fetched_at, is_degraded=True,
                degraded_reason="sector_date_unverified",
                market_status=self._status(now, source=undated_source, covered=len(deduped_undated)),
            )

        # Local derivation from Tencent/Sina quotes + cached DuckDB stocks/concepts
        stocks, qmap, q_pid, _ = await self._sample_market_quotes()
        qmap, quote_time = self._same_day_quotes(qmap, now)
        buckets: dict[str, list[tuple[Stock, RealtimeQuote]]] = defaultdict(list)
        for s in stocks:
            q = qmap.get(s.ts_code)
            if q is None:
                continue
            keys = s.concepts if sector_type == "CONCEPT" else [s.industry]
            for k in sorted({key.strip() for key in keys if key.strip()}):
                buckets[k].append((s, q))

        derived: list[SectorQuote] = []
        for idx, (name, pairs) in enumerate(buckets.items(), start=1):
            avg_pct = round(sum(q.change_pct for _, q in pairs) / len(pairs), 2)
            total_amt = round(sum(q.amount for _, q in pairs), 2)
            up_cnt = sum(1 for _, q in pairs if q.change_pct > 0)
            dn_cnt = sum(1 for _, q in pairs if q.change_pct < 0)
            lu_cnt = sum(1 for _, q in pairs if q.is_limit_up)
            leader_s, leader_q = max(pairs, key=lambda p: p[1].change_pct)
            derived.append(
                SectorQuote(
                    sector_code=f"LOCAL_{sector_type[:3]}_{idx:03d}",
                    name=name,
                    sector_type=sector_type,
                    trade_date=quote_time.date() if quote_time else None,
                    change_pct=avg_pct,
                    amount=total_amt,
                    net_inflow=None,
                    up_count=up_cnt,
                    down_count=dn_cnt,
                    limit_up_count=lu_cnt,
                    leader_ts_code=leader_s.ts_code,
                    leader_name=leader_s.name,
                    leader_change_pct=leader_q.change_pct,
                    constituents=[s.ts_code for s, _ in pairs],
                )
            )
        derived.sort(key=lambda x: x.change_pct, reverse=True)
        visible = derived[:30]
        source = f"derived:{q_pid}"
        return DataEnvelope(
            data=visible,
            provider_id=source,
            fetched_at=now,
            is_degraded=True,
            degraded_reason=reason,
            market_status=self._status(
                now, source=source, quote_time=quote_time if visible else None,
                trade_date=quote_time.date() if visible and quote_time else None, estimated=bool(visible),
                covered=len({code for sector in visible for code in sector.constituents}), total=len(stocks),
            ),
        )

    async def get_sector_rotation(self, sector_type: Literal["INDUSTRY", "CONCEPT"] = "CONCEPT", days: int = 5) -> dict[str, Any]:
        now = self._now()
        rows = await self.warehouse.query_sector_rotation(
            sector_type, days=days, end_date=self.calendar.market_data_day(now),
        )
        if rows:
            return rows[0]
        return {"dates": [], "missing_dates": [], "requested_days": days, "sectors": []}

    async def get_limit_up_ladder(
        self,
        *,
        prefer_archive: bool = False,
        force_refresh: bool = False,
    ) -> DataEnvelope[list[LimitUpItem]]:
        now = self._now()
        target = self.calendar.market_data_day(now)
        phase = self._market_phase(now, target, (15, 5))
        if prefer_archive and not force_refresh and await self._is_archive_finalized("limit_up", now, target):
            cached, archive_source = await self.warehouse.query_limit_up_snapshot(target)
            if cached and cached[0].trade_date == target:
                source = f"archive:{archive_source or 'duckdb'}"
                return self._ladder_envelope(
                    now, cached, source, target, complete=set(POOL_TYPES), degraded=False,
                )

        async with self._limit_up_lock:
            if (
                not force_refresh
                and self._limit_up_cache is not None
                and self._limit_up_cache_day == target
                and self._limit_up_cache_phase == phase
                and time.monotonic() - self._limit_up_cache_mono < 30
            ):
                return self._limit_up_cache
            env = await self._read_limit_up_ladder(now, target, phase=phase, force_refresh=force_refresh)
            self._limit_up_cache = env
            self._limit_up_cache_day = target
            self._limit_up_cache_phase = phase
            self._limit_up_cache_mono = time.monotonic()
            return env

    async def _read_limit_up_ladder(
        self, now: datetime, target: date, *, phase: str, force_refresh: bool = False,
    ) -> DataEnvelope[list[LimitUpItem]]:
        reason = "pool_date_unverified_or_missing"
        try:
            env = await asyncio.wait_for(
                self.router.fetch(
                    Capability.LIMIT_UP_POOL,
                    "fetch_limit_up_pool_snapshot",
                    target,
                    cache_key=f"limit_ups:{target.isoformat()}:{phase}",
                    ttl_seconds=30.0,
                    per_attempt_timeout=4.5,
                    force_refresh=force_refresh,
                    accept=lambda value: value.trade_date is not None and bool(value.items or value.complete_pools),
                ), timeout=5.0,
            )
            snapshot = env.data
            day = snapshot.trade_date
            if day is not None and day <= target and self.calendar.is_trading_day(day):
                items = [
                    item for item in snapshot.items if item.trade_date == day
                    and item.date_basis in ("upstream", "verified_request")
                ]
                rejected_pools = {item.status for item in snapshot.items if item not in items}
                complete = snapshot.complete_pools - rejected_pools
                if items or complete:
                    source_name = env.provider_id.removeprefix("cache:")
                    await self.warehouse.upsert_limit_ups(items, source=source_name)
                    result = self._ladder_envelope(
                        now, items, env.provider_id, day, complete=complete, fetched_at=env.fetched_at,
                        degraded=env.is_degraded, reason=env.degraded_reason,
                    )
                    if (
                        not result.is_degraded
                        and not env.provider_id.startswith("cache:")
                        and _is_post_close_final(now, day, (15, 5))
                    ):
                        await self._mark_archive_finalized("limit_up", day, source_name)
                    return result
        except ProviderUnavailableError as exc:
            reason = str(exc)
        except asyncio.TimeoutError:
            reason = "limit_pool_timeout"

        cached, archive_source = await self.warehouse.query_limit_up_snapshot(target)
        if cached:
            source = f"archive:{archive_source}" if archive_source else "duckdb"
            return self._ladder_envelope(now, cached, source, cached[0].trade_date, degraded=True, reason=reason)

        stocks, qmap, q_pid, _ = await self._sample_market_quotes()
        qmap, quote_time = self._same_day_quotes(qmap, now)
        day = quote_time.date() if quote_time else None
        stock_by_code = {s.ts_code: s for s in stocks}
        items = []
        for code, q in qmap.items():
            if not (q.is_limit_up or q.is_limit_down):
                continue
            s = stock_by_code.get(code)
            tags = [s.industry, *s.concepts[:2]] if s else []
            items.append(LimitUpItem(
                ts_code=code, name=q.name or (s.name if s else code), trade_date=day,
                price=q.price, change_pct=q.change_pct, reason_tags=[tag for tag in tags if tag],
                status="SEALED" if q.is_limit_up else "LIMIT_DOWN",
            ))
        return self._ladder_envelope(
            now, items, f"derived:{q_pid}", day, degraded=True, reason=reason,
            estimated=True, quote_time=quote_time, sample_size=len(qmap), sample_total=len(stocks),
        )

    def _ladder_envelope(
        self, now: datetime, items: list[LimitUpItem], source: str, day: date | None, *,
        complete: set[str] | None = None, fetched_at: datetime | None = None, degraded: bool = False,
        reason: str | None = None, estimated: bool = False, quote_time: datetime | None = None,
        sample_size: int | None = None, sample_total: int | None = None,
    ) -> DataEnvelope[list[LimitUpItem]]:
        complete = complete or set()
        pools = {}
        for key in POOL_TYPES:
            count = sum(item.status == key for item in items)
            if count or key in complete:
                pools[key] = self._status(
                    now, source=source, trade_date=day, quote_time=quote_time, estimated=estimated,
                    partial=key not in complete, covered=sample_size if estimated else count, total=sample_total,
                )
            else:
                pools[key] = self._status(now, source=source)
        return DataEnvelope(
            data=items, provider_id=source, fetched_at=fetched_at or now, pool_status=pools,
            is_degraded=degraded or len(complete) != len(POOL_TYPES), degraded_reason=reason or (
                "some_limit_pools_unavailable" if len(complete) != len(POOL_TYPES) else None
            ),
        )

    async def get_market_fund_flow(
        self,
        *,
        prefer_archive: bool = False,
        force_refresh: bool = False,
    ) -> DataEnvelope[dict[str, Any]]:
        now = self._now()
        target = self.calendar.market_data_day(now)
        etf_names = {code: name for code, name, _ in CORE_ETFS}

        def _build_etfs(quotes_map: dict[str, RealtimeQuote], src: str) -> list[dict[str, Any]]:
            rows: list[dict[str, Any]] = []
            for code, name, category in CORE_ETFS:
                q = quotes_map.get(code)
                ts = self._quote_time(q.trade_time, now) if q and q.trade_time_verified else None
                status = self._status(
                    now, source=src, trade_date=ts.date() if ts else None, quote_time=ts, covered=int(q is not None),
                )
                rows.append({
                    "ts_code": code,
                    "name": name,
                    "category": category,
                    "price": q.price if q else None,
                    "pre_close": q.pre_close if q else None,
                    "open": q.open if q else None,
                    "high": q.high if q else None,
                    "low": q.low if q else None,
                    "change_pct": q.change_pct if q else None,
                    "amount": q.amount if q else None,
                    "volume": q.volume if q else None,
                    "turnover_rate": q.turnover_rate if q else None,
                    "volume_ratio": q.volume_ratio if q else None,
                    "market_status": status.model_dump(mode="json"),
                })
            return rows

        if prefer_archive and not force_refresh and await self._is_archive_finalized("fund_flow", now, target):
            saved, saved_day, saved_source = await self.warehouse.query_sector_fund_flow_snapshot(target)
            if saved and saved_day == target:
                arch_provider = saved_source if saved_source.startswith("archive:") else f"archive:{saved_source}"
                cached_quotes = {c: self._latest_quotes[c] for c in etf_names if c in self._latest_quotes}
                etfs = _build_etfs(cached_quotes, "cache" if cached_quotes else arch_provider)
                flow_status = self._status(
                    now, source=arch_provider, trade_date=saved_day, covered=len(saved), partial=False,
                )
                return DataEnvelope(
                    data={
                        "timestamp": now.isoformat(), "total_main_net": None, "sector_flows": saved,
                        "etfs": etfs, "flow_status": flow_status.model_dump(mode="json"),
                    },
                    provider_id=arch_provider,
                    fetched_at=now,
                    is_degraded=False,
                )

        etf_source = "none"
        try:
            etf_env = await self.refresh_quotes(list(etf_names), force_refresh=force_refresh)
            etf_source = etf_env.provider_id
            quotes = {q.ts_code: q for q in etf_env.data if q.ts_code in etf_names}
        except ProviderUnavailableError:
            quotes = {}
        etfs = _build_etfs(quotes, etf_source)

        sector_flows: list[dict[str, Any]] = []
        reason = None
        provider_id = "none"
        flow_status = self._status(now, source=provider_id)
        phase = self._market_phase(now, target, (15, 5))
        try:
            env = await self.router.fetch(
                Capability.FUND_FLOW,
                "fetch_fund_flows",
                "SECTOR",
                cache_key=f"fund_flow:sector:{target.isoformat()}:{phase}",
                ttl_seconds=120.0,
                per_attempt_timeout=14.0,
                force_refresh=force_refresh,
                accept=lambda rows: any(item.target_type == "SECTOR" and item.main_net_inflow is not None for item in rows),
            )
            provider_id = env.provider_id
            valid = [
                item for item in env.data if item.target_type == "SECTOR"
                and item.trade_date is not None and item.trade_date <= target
                and item.date_basis in ("upstream", "verified_request")
                and self.calendar.is_trading_day(item.trade_date)
            ]
            day = max((item.trade_date for item in valid), default=None)
            current = [item for item in valid if item.trade_date == day]
            if current:
                source_name = provider_id.removeprefix("cache:")
                await self.warehouse.upsert_fund_flows(current, source=source_name)
                if (
                    day is not None
                    and not provider_id.startswith("cache:")
                    and _is_post_close_final(now, day, (15, 5))
                    and any(item.main_net_inflow is not None for item in current)
                ):
                    await self._mark_archive_finalized("fund_flow", day, source_name)
            else:
                current = [item for item in env.data if item.target_type == "SECTOR" and item.trade_date is None]
            # Sort by signed net_inflow (inflows desc, outflows at tail) preserving non-null flows first
            ranked_flows = sorted(
                current,
                key=lambda item: (
                    item.main_net_inflow is None,
                    -(item.main_net_inflow if item.main_net_inflow is not None else 0.0),
                ),
            )
            sector_flows = [
                {"code": item.target_code, "name": item.target_name, "net_inflow": item.main_net_inflow}
                for item in ranked_flows
            ]
            flow_status = self._status(
                now, source=provider_id, trade_date=day, covered=sum(item.main_net_inflow is not None for item in current),
                partial=bool(day) and any(item.main_net_inflow is not None for item in current),
            )
            if not flow_status.covered:
                flow_status = self._status(now, source=provider_id)
            reason = env.degraded_reason or ("sector_flow_date_unverified" if day is None and current else None)
            reason = reason or ("sector_flow_unavailable" if not flow_status.covered else None)
        except ProviderUnavailableError as exc:
            reason = f"etf_only_fallback ({exc})"
            saved, saved_day, saved_source = await self.warehouse.query_sector_fund_flow_snapshot(target)
            if saved:
                sector_flows, provider_id = saved, saved_source
                flow_status = self._status(
                    now, source=saved_source, trade_date=saved_day, covered=len(saved), partial=True,
                )
                reason = f"archived_sector_flow ({exc})"

        return DataEnvelope(
            data={
                "timestamp": now.isoformat(), "total_main_net": None, "sector_flows": sector_flows,
                "etfs": etfs, "flow_status": flow_status.model_dump(mode="json"),
            },
            provider_id=provider_id, fetched_at=now,
            is_degraded=bool(reason) or len(quotes) < len(etf_names), degraded_reason=reason,
        )
