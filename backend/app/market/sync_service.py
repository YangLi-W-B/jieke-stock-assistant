from __future__ import annotations

import asyncio
import logging
from bisect import bisect_left
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable, Optional

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.domain.models import Capability, DailyBar, QuarterlyFinancial, RealtimeQuote, Stock
from app.market.history_job import HistoryJob
from app.providers.router import DataRouter, ProviderUnavailableError
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]

_CORE_INDEX_CODES: tuple[str, ...] = (
    "000001.SH",
    "399001.SZ",
    "399006.SZ",
    "000688.SH",
    "000300.SH",
    "000905.SH",
    "000852.SH",
)

# Representative liquid A-share starter catalog so a brand-new install shows real live Tencent quotes immediately
_STARTER_STOCKS: list[dict[str, Any]] = [
    {"ts_code": "300308.SZ", "symbol": "300308", "name": "中际旭创", "exchange": "SZ", "board": "CHINEXT", "industry": "通信设备", "concepts": ["算力CPO", "AI硬件"], "total_mv": 1824e8, "pe_ttm": 34.2, "pb": 10.4},
    {"ts_code": "601138.SH", "symbol": "601138", "name": "工业富联", "exchange": "SH", "board": "MAIN", "industry": "消费电子", "concepts": ["算力CPO", "AI服务器"], "total_mv": 5750e8, "pe_ttm": 22.8, "pb": 3.9},
    {"ts_code": "002261.SZ", "symbol": "002261", "name": "拓维信息", "exchange": "SZ", "board": "MAIN", "industry": "计算机", "concepts": ["华为昇腾", "国产算力"], "total_mv": 408e8, "pe_ttm": 118.0, "pb": 14.2},
    {"ts_code": "688041.SH", "symbol": "688041", "name": "海光信息", "exchange": "SH", "board": "STAR", "industry": "半导体", "concepts": ["国产芯片", "AI算力"], "total_mv": 3220e8, "pe_ttm": 142.5, "pb": 15.8},
    {"ts_code": "002475.SZ", "symbol": "002475", "name": "立讯精密", "exchange": "SZ", "board": "MAIN", "industry": "消费电子", "concepts": ["AI终端", "果链"], "total_mv": 3110e8, "pe_ttm": 23.5, "pb": 4.8},
    {"ts_code": "300750.SZ", "symbol": "300750", "name": "宁德时代", "exchange": "SZ", "board": "CHINEXT", "industry": "电池", "concepts": ["固态电池", "新能源"], "total_mv": 11810e8, "pe_ttm": 21.4, "pb": 5.1},
    {"ts_code": "002156.SZ", "symbol": "002156", "name": "通富微电", "exchange": "SZ", "board": "MAIN", "industry": "半导体", "concepts": ["国产芯片", "先进封装"], "total_mv": 472e8, "pe_ttm": 68.2, "pb": 3.4},
    {"ts_code": "600519.SH", "symbol": "600519", "name": "贵州茅台", "exchange": "SH", "board": "MAIN", "industry": "食品饮料", "concepts": ["大消费"], "total_mv": 19060e8, "pe_ttm": 22.1, "pb": 8.2},
    {"ts_code": "000063.SZ", "symbol": "000063", "name": "中兴通讯", "exchange": "SZ", "board": "MAIN", "industry": "通信设备", "concepts": ["国产算力", "5.5G"], "total_mv": 1852e8, "pe_ttm": 19.6, "pb": 2.6},
    {"ts_code": "600418.SH", "symbol": "600418", "name": "江淮汽车", "exchange": "SH", "board": "MAIN", "industry": "汽车整车", "concepts": ["华为汽车"], "total_mv": 896e8, "pe_ttm": 165.0, "pb": 6.7},
    {"ts_code": "300059.SZ", "symbol": "300059", "name": "东方财富", "exchange": "SZ", "board": "CHINEXT", "industry": "证券", "concepts": ["互联网金融"], "total_mv": 3840e8, "pe_ttm": 41.2, "pb": 5.1},
    {"ts_code": "002594.SZ", "symbol": "002594", "name": "比亚迪", "exchange": "SZ", "board": "MAIN", "industry": "汽车整车", "concepts": ["新能源", "智能驾驶"], "total_mv": 8420e8, "pe_ttm": 24.5, "pb": 5.4},
]


class SyncService:
    """Resumable stock catalog, historical daily-bar backfill, and post-close snapshot accumulator."""

    def __init__(
        self,
        router: DataRouter,
        warehouse: DuckDBWarehouse,
        sqlite: SQLiteStore,
        calendar: TradingCalendar | None = None,
        on_progress: Optional[ProgressCallback] = None,
        *,
        backfill_interval_seconds: float = 1.0,
    ) -> None:
        self.router = router
        self.warehouse = warehouse
        self.sqlite = sqlite
        self.calendar = calendar or TradingCalendar()
        self._on_progress = on_progress
        self._running = False
        self._cancel_event = asyncio.Event()
        self._active_task: Optional[asyncio.Task[Any]] = None
        self._backfill_interval = backfill_interval_seconds
        self.extra = HistoryJob(self)

    async def ensure_starter_seed(self) -> None:
        """Seed minimal starter securities on an empty market database."""
        if await self.warehouse.count_stocks() == 0:
            await self.warehouse.upsert_stocks([Stock(**item) for item in _STARTER_STOCKS])

    async def _emit(self, payload: dict[str, Any]) -> None:
        await self.sqlite.set_sync_state("last_sync", payload)
        if self._on_progress:
            await self._on_progress(payload)

    def cancel(self) -> None:
        self._cancel_event.set()

    def start_task(self, mode: str, *, years: int = 3, limit_codes: int = 40, workers: int = 1) -> bool:
        if self._running or (self._active_task is not None and not self._active_task.done()):
            return False
        if mode == "stock_basic":
            coro = self.sync_stock_basics()
        elif mode == "fundamentals":
            coro = self.sync_fundamentals(years=years, limit_codes=limit_codes)
        elif mode == "sector_history":
            coro = self.backfill_sector_history()
        else:
            coro = self.backfill_daily_bars(years=years, limit_codes=limit_codes, workers=workers)
        self._active_task = asyncio.create_task(coro, name=f"sync-{mode}")
        return True

    async def shutdown(self) -> None:
        await self.extra.shutdown()
        self._cancel_event.set()
        if self._active_task is not None and not self._active_task.done():
            self._active_task.cancel()
            try:
                await self._active_task
            except (asyncio.CancelledError, Exception):
                pass
            self._active_task = None

    async def sync_stock_basics(self) -> dict[str, Any]:
        if self._running:
            return {"status": "already_running"}
        self._running = True
        try:
            await self._emit({"task": "stock_basic", "status": "running", "percent": 10})
            env = await self.router.fetch(
                Capability.STOCK_BASIC, "fetch_stock_catalog", accept=lambda result: bool(result.stocks),
            )
            catalog = env.data
            primary = {stock.ts_code: stock for stock in catalog.stocks}
            missing = {
                exchange for exchange in ("SH", "SZ", "BJ")
                if not any(stock.exchange == exchange for stock in primary.values())
            }
            missing.update(partition.split(":", 1)[0] for partition in catalog.failed_partitions)
            fallback_count, fallback_provider = 0, None
            if missing:
                try:
                    alt = await asyncio.wait_for(self.router.fetch(
                        Capability.STOCK_BASIC, "fetch_stock_catalog",
                        exclude_providers={env.provider_id},
                        per_attempt_timeout=30.0,
                        accept=lambda result: any(stock.exchange in missing for stock in result.stocks),
                    ), timeout=30)
                    additions = {
                        stock.ts_code: stock for stock in alt.data.stocks
                        if stock.exchange in missing and stock.ts_code not in primary
                    }
                    primary.update(additions)
                    fallback_count, fallback_provider = len(additions), alt.provider_id
                except (ProviderUnavailableError, asyncio.TimeoutError) as exc:
                    logger.info("No supplemental catalog for %s: %s", sorted(missing), exc)
            # Enrich missing industry tags from EastMoney datacenter when primary catalog lacks them
            empty_ind = sum(1 for stock in primary.values() if not stock.industry)
            if primary and empty_ind * 5 > len(primary):
                em = getattr(self.router, "providers", {}).get("eastmoney")
                if em is not None and hasattr(em, "fetch_industry_map"):
                    try:
                        ind_map = await asyncio.wait_for(em.fetch_industry_map(), timeout=20.0)
                        for code, stock in list(primary.items()):
                            if not stock.industry and code in ind_map:
                                primary[code] = stock.model_copy(update={"industry": ind_map[code]})
                    except Exception as exc:
                        logger.info("Supplemental industry enrichment skipped: %s", exc)
            count = await self.warehouse.upsert_stocks(list(primary.values()))
            by_market = {exchange: sum(stock.exchange == exchange for stock in primary.values())
                         for exchange in ("SH", "SZ", "BJ")}
            res = {
                "task": "stock_basic", "status": "partial" if catalog.failed_partitions or not all(by_market.values()) else "completed",
                "count": count, "provider_id": env.provider_id, "by_market": by_market,
                "failed_partitions": catalog.failed_partitions,
                "fallback_count": fallback_count, "fallback_provider": fallback_provider,
            }
            await self._emit(res)
            return res
        except Exception as exc:
            logger.warning("sync_stock_basics failed: %s", exc)
            err = {"task": "stock_basic", "status": "failed", "error": str(exc)}
            await self._emit(err)
            return err
        finally:
            self._running = False

    async def backfill_core_indices(self, *, years: int = 3) -> int:
        """Keep core index daily histories up to date for benchmark overlays and TimeMachine."""
        now = datetime.now(SHANGHAI_TZ)
        end_dt = self.calendar.completed_session_day(now)
        start_dt = end_dt - timedelta(days=365 * years)
        bar_bounds = await self.warehouse.query_daily_bar_bounds()
        inserted = 0
        for idx_code in _CORE_INDEX_CODES:
            idx_bounds = bar_bounds.get(idx_code)
            if idx_bounds is not None and idx_bounds[1] >= end_dt:
                continue
            try:
                idx_env = await asyncio.wait_for(
                    self.router.fetch(
                        Capability.DAILY_BAR,
                        "fetch_daily_bars",
                        idx_code,
                        start_dt,
                        end_dt,
                        per_attempt_timeout=10.0,
                        accept=bool,
                    ),
                    timeout=15.0,
                )
                idx_rows = [
                    bar for bar in (idx_env.data or [])
                    if bar.ts_code == idx_code and start_dt <= bar.trade_date <= end_dt
                ]
                if idx_rows:
                    inserted += await self.warehouse.upsert_daily_bars(idx_rows)
            except (ProviderUnavailableError, TimeoutError, Exception) as exc:
                logger.debug("Core index backfill skipped for %s: %s", idx_code, exc)
        return inserted

    async def backfill_daily_bars(
        self,
        *,
        years: int = 3,
        limit_codes: int = 50,
        workers: int = 1,
    ) -> dict[str, Any]:
        if self._running:
            return {"status": "already_running"}
        self._running = True
        self._cancel_event.clear()
        now = datetime.now(SHANGHAI_TZ)
        end_dt = self.calendar.completed_session_day(now)
        start_dt = end_dt - timedelta(days=365 * years)
        trading_days = []
        day = start_dt
        while day <= end_dt:
            if self.calendar.is_trading_day(day):
                trading_days.append(day)
            day += timedelta(days=1)

        try:
            checkpoint = await self.sqlite.get_sync_state("backfill_checkpoint")
            window = {"start_date": start_dt.isoformat(), "end_date": end_dt.isoformat()}
            same_window = all(checkpoint.get(key) == value for key, value in window.items())
            completed_set = set(checkpoint.get("completed_codes", [])) if same_window else set()
            previous_failures = set(checkpoint.get("failed_codes", [])) if same_window else set()
            catalog = await self.warehouse.query_stocks(limit=await self.warehouse.count_stocks(), offset=0)
            watchlist = {row["ts_code"] for row in await self.sqlite.list_watchlist()}
            val_min_dates = await self.warehouse.query_valuation_min_dates()
            total_bars = 0
            suspended_today: set[str] = set()

            # Fast single-day closing-bar catch-up when advancing by 1 trading day (e.g. post-market daily close)
            if not same_window and checkpoint.get("completed_codes") and checkpoint.get("end_date"):
                try:
                    prev_start = date.fromisoformat(str(checkpoint["start_date"]))
                    prev_end = date.fromisoformat(str(checkpoint["end_date"]))
                except (KeyError, ValueError):
                    prev_start = prev_end = None
                if (
                    prev_start is not None
                    and prev_end is not None
                    and prev_start <= start_dt
                    and prev_end < end_dt
                    and self.calendar.previous_trading_day(end_dt) == prev_end
                ):
                    all_codes = [s.ts_code for s in catalog if s.status == "LISTED"]
                    prev_completed = set(checkpoint.get("completed_codes", []))
                    prev_failed = set(checkpoint.get("failed_codes", []))
                    try:
                        q_env = await asyncio.wait_for(
                            self.router.fetch(
                                Capability.REALTIME_QUOTE,
                                "fetch_realtime_quotes",
                                all_codes,
                                per_attempt_timeout=30.0,
                            ),
                            timeout=30,
                        )
                        quotes: list[RealtimeQuote] = list(q_env.data or [])
                    except (ProviderUnavailableError, TimeoutError, Exception) as exc:
                        logger.warning("Fast daily close catch-up skipped: %s", exc)
                        quotes = []
                    if quotes:
                        prev_closes = await self.warehouse.query_closes_on_date(prev_end)
                        qmap = {q.ts_code: q for q in quotes}
                        fast_bars: list[DailyBar] = []
                        advanced_codes: set[str] = set()
                        for code, q in qmap.items():
                            prev_c = prev_closes.get(code)
                            if prev_c is None:
                                continue
                            if q.trade_time.date() == end_dt and q.volume == 0:
                                suspended_today.add(code)
                                if code in prev_completed:
                                    completed_set.add(code)
                                continue
                            if (
                                q.trade_time.date() == end_dt
                                and q.price > 0
                                and q.open > 0
                                and q.high > 0
                                and q.low > 0
                                and q.volume > 0
                                and abs(q.pre_close - prev_c) <= max(0.02, prev_c * 0.002)
                            ):
                                fast_bars.append(
                                    DailyBar(
                                        ts_code=code,
                                        trade_date=end_dt,
                                        open=q.open,
                                        high=q.high,
                                        low=q.low,
                                        close=q.price,
                                        pre_close=q.pre_close,
                                        change_pct=q.change_pct,
                                        volume=q.volume,
                                        amount=q.amount,
                                        turnover_rate=q.turnover_rate,
                                        adj_factor=1.0,
                                    )
                                )
                                advanced_codes.add(code)
                        if fast_bars:
                            total_bars += await self.warehouse.upsert_daily_bars(fast_bars)
                            completed_set.update(prev_completed & advanced_codes)
                            previous_failures = set(prev_failed)

            # Reconcile already-complete stocks in DuckDB (including recent IPOs whose valuation min_date proves listing date)
            bar_bounds = await self.warehouse.query_daily_bar_bounds()
            if isinstance(self.router, DataRouter):
                total_bars += await self.backfill_core_indices(years=years)

            def _effective_start(stock: Stock) -> date:
                inferred = stock.list_date or val_min_dates.get(stock.ts_code)
                return max(start_dt, inferred) if inferred else start_dt

            for s in catalog:
                if s.ts_code in completed_set or s.status != "LISTED":
                    continue
                bounds = bar_bounds.get(s.ts_code)
                if bounds is None:
                    continue
                b_min, b_max, b_cnt = bounds
                eff_start = _effective_start(s)
                expected = max(1, len(trading_days) - bisect_left(trading_days, eff_start))
                max_ok = b_max == end_dt or (
                    s.ts_code in suspended_today and b_max >= self.calendar.previous_trading_day(end_dt)
                )
                if max_ok and b_min <= eff_start + timedelta(days=10) and b_cnt * 10 >= expected * 9:
                    completed_set.add(s.ts_code)
                    previous_failures.discard(s.ts_code)

            pending = [s for s in catalog if s.ts_code not in completed_set and s.status == "LISTED"
                       and (s.list_date is None or s.list_date <= end_dt)]
            pending.sort(key=lambda s: (s.ts_code in previous_failures, s.ts_code not in watchlist, s.ts_code))
            stocks = pending[:limit_codes] if limit_codes else pending
            total = len(stocks)
            done = 0
            retry_codes = set(previous_failures)
            remaining = len(pending)
            failures = 0
            stops_early = False

            async def save_checkpoint() -> None:
                await self.sqlite.set_sync_state("backfill_checkpoint", {
                    **window, "completed_codes": sorted(completed_set), "failed_codes": sorted(retry_codes),
                })

            if total_bars > 0 or (not same_window and completed_set):
                await save_checkpoint()

            workers = max(1, min(workers, 8))

            async def download(s: Stock, lane: int):
                # BaoStock uses a process-wide login. Only one lane may use it.
                options = {"exclude_providers": {"baostock"}} if lane else {}
                expected_start = _effective_start(s)
                partial_rows = []

                def rows_in_scope(bars):
                    return [bar for bar in bars if bar.ts_code == s.ts_code
                            and expected_start <= bar.trade_date <= end_dt
                            and self.calendar.is_trading_day(bar.trade_date)]

                def has_coverage(bars) -> bool:
                    if not bars:
                        return False
                    days = {bar.trade_date for bar in bars}
                    expected = max(1, len(trading_days) - bisect_left(trading_days, expected_start))
                    end_ok = end_dt in days or (
                        s.ts_code in suspended_today and max(days) >= self.calendar.previous_trading_day(end_dt)
                    )
                    return (
                        end_ok and min(days) <= expected_start + timedelta(days=10)
                        and len(days) * 10 >= expected * 9
                    )

                def accept_bars(bars) -> bool:
                    nonlocal partial_rows
                    rows = rows_in_scope(bars)
                    if len(rows) > len(partial_rows):
                        partial_rows = rows
                    # Defer expensive source retries for possible recent listings until the retry pass.
                    defer_retry = (
                        workers > 1 and s.list_date is None and s.ts_code not in previous_failures
                        and rows and max(b.trade_date for b in rows) == end_dt
                        and min(b.trade_date for b in rows) > expected_start + timedelta(days=10)
                    )
                    return has_coverage(rows) or bool(defer_retry)

                try:
                    env = await asyncio.wait_for(
                        self.router.fetch(
                            Capability.DAILY_BAR, "fetch_daily_bars", s.ts_code, expected_start, end_dt,
                            accept=accept_bars, **options,
                        ),
                        timeout=45,
                    )
                    rows = rows_in_scope(env.data)
                    return rows, has_coverage(rows)
                except (ProviderUnavailableError, TimeoutError) as exc:
                    logger.warning("Backfill skipped %s: %s", s.ts_code, exc)
                    return partial_rows, False

            await self._emit({"task": "backfill", "status": "running", "workers": workers,
                              "done": 0, "total": total, "remaining": remaining, "bars": 0})
            for offset in range(0, total, workers):
                if self._cancel_event.is_set():
                    summary = {"task": "backfill", "status": "cancelled", "done": done,
                               "total": total, "bars": total_bars}
                    await self._emit(summary)
                    return summary
                batch = stocks[offset:offset + workers]
                results = await asyncio.gather(*(download(s, lane) for lane, s in enumerate(batch)))
                total_bars += await self.warehouse.upsert_daily_bars([bar for rows, _ in results for bar in rows])
                for s, (rows, complete) in zip(batch, results):
                    if complete:
                        remaining -= 1
                        completed_set.add(s.ts_code)
                        retry_codes.discard(s.ts_code)
                    else:
                        retry_codes.add(s.ts_code)
                    failures = 0 if rows else failures + 1
                done += len(batch)
                await save_checkpoint()
                await self._emit({
                    "task": "backfill", "status": "running", "done": done, "total": total,
                    "percent": round(done / total * 100, 1), "current_code": batch[-1].ts_code,
                    "bars": total_bars, "workers": workers, "remaining": remaining,
                })
                if failures >= max(5, workers):
                    stops_early = True
                    break
                if done < total and self._backfill_interval > 0:
                    try:
                        await asyncio.wait_for(self._cancel_event.wait(), timeout=self._backfill_interval)
                    except asyncio.TimeoutError:
                        pass
            remaining = sum(s.ts_code not in completed_set for s in pending)
            summary = {
                "task": "backfill", "status": "partial" if remaining else "completed",
                "done": done, "total": total, "bars": total_bars, "remaining": remaining,
                "failed_codes": sorted(retry_codes), "stopped_after_failures": stops_early,
            }
            await self._emit(summary)
            return summary
        except Exception:
            logger.exception("Daily backfill failed")
            await self._emit({"task": "backfill", "status": "failed"})
            raise
        finally:
            self._running = False

    async def sync_fundamentals(self, *, years: int = 3, limit_codes: int = 40) -> dict[str, Any]:
        if self._running:
            return {"status": "already_running"}
        self._running = True
        self._cancel_event.clear()
        end = self.calendar.completed_session_day(datetime.now(SHANGHAI_TZ))
        start = end - timedelta(days=365 * years)
        counts = {"reports": 0, "valuations": 0, "failed": 0}
        try:
            watchlist = {row["ts_code"] for row in await self.sqlite.list_watchlist()}
            catalog = await self.warehouse.query_stocks(limit=await self.warehouse.count_stocks())
            eligible = sorted((s for s in catalog if s.status == "LISTED"), key=lambda s: (s.ts_code not in watchlist, s.ts_code))
            stocks = eligible[: min(limit_codes or 40, 200)]
            done = 0
            await self._emit({"task": "fundamentals", "status": "running", "total": len(stocks), "done": done})
            for stock in stocks:
                if self._cancel_event.is_set():
                    break
                try:
                    env = await asyncio.wait_for(self.router.fetch(
                        Capability.FINANCIAL_SUMMARY,
                        "fetch_financial_history",
                        stock.ts_code,
                        per_attempt_timeout=15.0,
                        accept=bool,
                    ), timeout=15)
                    reports = sorted((r for r in env.data
                                      if r.ts_code == stock.ts_code and start.isoformat() <= r.report_period <= end.isoformat()),
                                     key=lambda r: r.report_period, reverse=True)
                    if reports and not reports[0].quarters:
                        reports[0] = reports[0].model_copy(update={"quarters": [
                            QuarterlyFinancial(period=r.report_period, revenue=r.revenue, net_profit=r.net_profit)
                            for r in reports[:6]
                        ]})
                    counts["reports"] += await self.warehouse.upsert_financial_reports(reports)
                except (ProviderUnavailableError, asyncio.TimeoutError):
                    counts["failed"] += 1
                try:
                    env = await asyncio.wait_for(self.router.fetch(
                        Capability.STOCK_VALUATION, "fetch_stock_valuations", stock.ts_code, start, end, accept=bool,
                    ), timeout=15)
                    valuations = [row for row in env.data if row.ts_code == stock.ts_code
                                  and start <= row.trade_date <= end and self.calendar.is_trading_day(row.trade_date)]
                    counts["valuations"] += await self.warehouse.upsert_valuation_snapshots(valuations)
                except (ProviderUnavailableError, asyncio.TimeoutError):
                    counts["failed"] += 1
                done += 1
                await self._emit({
                    "task": "fundamentals", "status": "running", "total": len(stocks), "done": done,
                    "current_code": stock.ts_code, **counts,
                })
                if done < len(stocks) and self._backfill_interval > 0:
                    try:
                        await asyncio.wait_for(self._cancel_event.wait(), timeout=self._backfill_interval)
                    except asyncio.TimeoutError:
                        pass
            status = "cancelled" if self._cancel_event.is_set() else "partial" if counts["failed"] else "completed"
            summary = {"task": "fundamentals", "status": status, "total": len(stocks), "done": done, **counts}
            await self._emit(summary)
            return summary
        finally:
            self._running = False

    async def backfill_sector_history(self) -> dict[str, Any]:
        if self._running:
            return {"status": "already_running"}
        self._running = True
        self._cancel_event.clear()
        end = self.calendar.completed_session_day(datetime.now(SHANGHAI_TZ))
        start = end - timedelta(days=30)
        by_type = {}
        failures = {}
        try:
            for sector_type in ("INDUSTRY", "CONCEPT"):
                if self._cancel_event.is_set():
                    break
                await self._emit({"task": "sector_history", "status": "running", "sector_type": sector_type})
                try:
                    env = await asyncio.wait_for(self.router.fetch(
                        Capability.SECTOR_HISTORY, "fetch_sector_history", sector_type, start, end, 8, accept=bool,
                    ), timeout=100)
                    by_type[sector_type] = await self.warehouse.upsert_sector_quotes(
                        [row for row in env.data if row.sector_type == sector_type and row.trade_date
                         and start <= row.trade_date <= end], source=env.provider_id,
                    )
                except (ProviderUnavailableError, asyncio.TimeoutError) as exc:
                    failures[sector_type] = str(exc)[:160] or "等待历史板块数据超时"
            status = "cancelled" if self._cancel_event.is_set() else "partial" if failures else "completed"
            summary = {
                "task": "sector_history", "status": status, "count": sum(by_type.values()),
                "by_type": by_type, "failed_partitions": failures,
            }
            await self._emit(summary)
            return summary
        finally:
            self._running = False

    async def get_status(self) -> dict[str, Any]:
        coverage = await self.warehouse.get_coverage_stats()
        last_sync = await self.sqlite.get_sync_state("last_sync")
        return {
            "running": self._running,
            "last_sync": last_sync,
            "coverage": coverage,
        }
