"""Independent, resumable history imports sharing the live warehouse writer."""

import asyncio
import logging
from datetime import date, datetime, timedelta

from app.core.calendar import SHANGHAI_TZ
from app.domain.models import Capability, QuarterlyFinancial
from app.providers.router import ProviderUnavailableError

log = logging.getLogger(__name__)


class HistoryJob:
    kinds = ("reports", "valuations", "INDUSTRY", "CONCEPT", "EM_INDUSTRY", "EM_CONCEPT")

    def __init__(self, service):
        self.service = service
        self.task = None
        self.stop = asyncio.Event()
        self.progress = {}

    @property
    def running(self):
        return self.task is not None and not self.task.done()

    def start(self, years, workers, limit):
        if self.running:
            return False
        self.stop.clear()
        self.progress = {}
        self.task = asyncio.create_task(self.run(years, workers, limit))
        return True

    async def shutdown(self):
        self.stop.set()
        if self.running:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def status(self):
        if not self.progress:
            return await self.service.sqlite.get_sync_state("extra_progress")
        return self.progress

    async def run(self, years, workers, limit):
        svc = self.service
        self.end = svc.calendar.completed_session_day(datetime.now(SHANGHAI_TZ))
        self.start_date = self.end - timedelta(days=365 * years)
        self.window = [self.start_date.isoformat(), self.end.isoformat()]
        self.progress = {"window": self.window, "status": "running"}
        try:
            stocks = await svc.warehouse.query_stocks(limit=await svc.warehouse.count_stocks())
            watch = {r["ts_code"] for r in await svc.sqlite.list_watchlist()}
            codes = sorted(
                (
                    s.ts_code
                    for s in stocks
                    if s.status == "LISTED" and (not s.list_date or s.list_date <= self.end)
                ),
                key=lambda code: (code not in watch, code),
            )
            async with asyncio.TaskGroup() as group:
                for kind in self.kinds:
                    group.create_task(self.lane(kind, codes, min(workers, 3), limit))
            complete = all(self.progress[k]["status"] == "completed" for k in self.kinds)
            self.progress["status"] = (
                "cancelled" if self.stop.is_set() else "completed" if complete else "partial"
            )
        except Exception:
            log.exception("History job failed")
            self.progress["status"] = "failed"
        finally:
            await svc.sqlite.set_sync_state("extra_progress", self.progress)

    async def fetch(self, *args, **kwargs):
        timeout = 360 if args[1] == "fetch_sector_catalog" else 60
        kwargs.setdefault("per_attempt_timeout", float(timeout))
        return await asyncio.wait_for(
            self.service.router.fetch(*args, **kwargs),
            timeout=timeout,
        )

    async def pause(self, seconds):
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=seconds)
        except TimeoutError:
            pass

    async def em_catalog(self, kind, state):
        boards = await self.service.warehouse.known_board_codes(kind)
        if kind == "CONCEPT":
            return boards
        # Use the latest quarter with at least six weeks for disclosures.
        day = self.end - timedelta(days=42)
        period = date(day.year, (day.month - 1) // 3 * 3 + 1, 1) - timedelta(days=1)
        cache = await self.service.sqlite.get_sync_state("em_industry_catalog")
        page = 1
        if cache.get("period") == period.isoformat():
            boards.update(cache["boards"])
            page = cache["next"]
            if not page:
                return boards
        while not self.stop.is_set():
            try:
                env = await self.fetch(
                    Capability.FINANCIAL_SUMMARY,
                    "fetch_industry_codes",
                    period,
                    page,
                    exclude_providers={"tushare", "sina"},
                )
            except (TimeoutError, ProviderUnavailableError):
                state["catalog_partial"] = True
                break
            pages, names = env.data
            boards.update(names)
            if not pages:
                state["catalog_partial"] = True
                break
            page = page + 1 if page < pages else 0
            state["discovered"] = len(boards)
            await self.service.sqlite.set_sync_state(
                "em_industry_catalog",
                {
                    "period": period.isoformat(),
                    "boards": boards,
                    "next": page,
                },
            )
            if not page:
                break
            await self.pause(self.service._backfill_interval)
        return boards

    async def lane(self, kind, codes, workers, limit):
        svc = self.service
        state = self.progress[kind] = {
            "status": "running",
            "written": 0,
            "attempted": 0,
        }
        key = "extra_" + kind
        saved = await svc.sqlite.get_sync_state(key)
        if saved.get("window") != self.window:
            saved = await self._carry_forward_checkpoint(kind, saved, state)
        done = set(saved.get("done", []))
        failed = set(saved.get("failed", []))
        sectors = {}
        try:
            if kind.startswith("EM_"):
                workers = 1
                sectors = await self.em_catalog(kind[3:], state)
                if not sectors:
                    state["status"] = "unavailable"
                    return
                codes = list(sectors)
            elif kind in ("INDUSTRY", "CONCEPT"):
                workers = max(1, min(workers, 2))
                for attempt in range(3):
                    if self.stop.is_set():
                        state["status"] = "cancelled"
                        return
                    try:
                        env = await self.fetch(
                            Capability.SECTOR_AND_HEATMAP,
                            "fetch_sector_catalog",
                            kind,
                            exclude_providers={"eastmoney"},
                            accept=bool,
                        )
                        break
                    except (TimeoutError, ProviderUnavailableError):
                        if attempt == 2 or self.stop.is_set():
                            state["status"] = "cancelled" if self.stop.is_set() else "unavailable"
                            return
                        await self.pause(65)
                sectors = {s.sector_code: s for s in env.data if s.sector_code.startswith("THS:")}
                codes = list(sectors)
            pending = sorted((code for code in codes if code not in done), key=failed.__contains__)
            state.update(total=len(codes), remaining=len(pending))
            pending = pending[: limit or None]
            use_val_batch = kind == "valuations" and self._supports_valuation_batch()
            val_chunk_size = 5
            consecutive = 0
            while pending and not self.stop.is_set():
                step_size = workers * val_chunk_size if use_val_batch else workers
                batch = pending[:step_size]
                state["status"] = "running"
                state["current"] = batch
                if use_val_batch:
                    chunks = [batch[i : i + val_chunk_size] for i in range(0, len(batch), val_chunk_size)]
                    chunk_results = await asyncio.gather(*(self.download_valuations_chunk(c) for c in chunks))
                    results = []
                    for chunk, res in zip(chunks, chunk_results, strict=True):
                        if res is None:
                            results.extend([None] * len(chunk))
                        else:
                            results.extend(res.get(code, []) for code in chunk)
                else:
                    results = await asyncio.gather(
                        *(self.download(kind, code, sectors.get(code)) for code in batch)
                    )
                unavailable = all(rows is None for rows in results)
                if unavailable and consecutive < 3:
                    consecutive += 1
                    # A single unresponsive symbol must not monopolize the recovery probe.
                    if len(pending) > len(batch):
                        pending = pending[len(batch) :] + batch
                    state["status"] = "cooldown"
                    await self.pause(65 * consecutive)
                    continue
                if unavailable:
                    state["status"] = "unavailable"
                    return
                consecutive = 0
                state["status"] = "running"
                rows = [r for group in results if group for r in group]
                if rows:
                    if kind == "reports":
                        count = await svc.warehouse.upsert_financial_reports(rows)
                    elif kind == "valuations":
                        count = await svc.warehouse.upsert_valuation_snapshots(rows)
                    else:
                        count = await svc.warehouse.upsert_sector_quotes(
                            rows,
                            source="eastmoney" if kind.startswith("EM_") else "ths",
                            history_only=True,
                        )
                    state["written"] += count
                for code, result in zip(batch, results, strict=True):
                    complete = bool(result)
                    if result and sectors:
                        dates = {r.trade_date for r in result}
                        complete = self.end in dates
                    if complete:
                        done.add(code)
                        failed.discard(code)
                        state["remaining"] -= 1
                    else:
                        failed.add(code)
                state["attempted"] += len(batch)
                state["failed"] = len(failed)
                await svc.sqlite.set_sync_state(
                    key,
                    {
                        "window": self.window,
                        "done": sorted(done),
                        "failed": sorted(failed),
                    },
                )
                del pending[: len(batch)]
                if pending:
                    await self.pause(svc._backfill_interval)
            state["status"] = (
                "cancelled"
                if self.stop.is_set()
                else "partial"
                if state["remaining"] or state.get("catalog_partial")
                else "completed"
            )
        except Exception:
            log.exception("History lane failed: %s", kind)
            state["status"] = "failed"

    def _supports_valuation_batch(self) -> bool:
        providers = getattr(self.service.router, "providers", None)
        if not isinstance(providers, dict):
            return False
        from app.providers.base import BaseDataProvider

        for prov in providers.values():
            if Capability.STOCK_VALUATION in getattr(prov, "capabilities", ()):
                if type(prov).fetch_stock_valuations_batch is not BaseDataProvider.fetch_stock_valuations_batch:
                    return True
        return False

    def _supports_valuation_by_date(self) -> bool:
        providers = getattr(self.service.router, "providers", None)
        if not isinstance(providers, dict):
            return False
        return any(
            Capability.STOCK_VALUATION in getattr(prov, "capabilities", ())
            and hasattr(prov, "fetch_market_valuations_by_date")
            for prov in providers.values()
        )

    async def _carry_forward_checkpoint(self, kind: str, saved: dict, state: dict) -> dict:
        prev_window = saved.get("window")
        if not isinstance(prev_window, list) or len(prev_window) != 2 or not saved.get("done"):
            return {}
        try:
            prev_start = date.fromisoformat(str(prev_window[0]))
            prev_end = date.fromisoformat(str(prev_window[1]))
        except ValueError:
            return {}
        if prev_start > self.start_date or prev_end >= self.end:
            return {}
        svc = self.service
        if kind == "reports" and (self.end - prev_end).days <= 14:
            return saved
        if kind == "valuations" and self._supports_valuation_by_date():
            missing_days: list[date] = []
            cur = prev_end + timedelta(days=1)
            while cur <= self.end:
                if svc.calendar.is_trading_day(cur):
                    missing_days.append(cur)
                cur += timedelta(days=1)
            if 1 <= len(missing_days) <= 10:
                all_ok = True
                for day in missing_days:
                    try:
                        env = await self.fetch(
                            Capability.STOCK_VALUATION,
                            "fetch_market_valuations_by_date",
                            day,
                            accept=bool,
                        )
                    except (TimeoutError, ProviderUnavailableError):
                        all_ok = False
                        break
                    if env.data:
                        state["written"] += await svc.warehouse.upsert_valuation_snapshots(env.data)
                    else:
                        all_ok = False
                        break
                if all_ok:
                    carried = {
                        "window": self.window,
                        "done": list(saved.get("done", [])),
                        "failed": list(saved.get("failed", [])),
                    }
                    await svc.sqlite.set_sync_state("extra_" + kind, carried)
                    return carried
        return {}

    async def download_valuations_chunk(self, codes: list[str]):
        try:
            env = await self.fetch(
                Capability.STOCK_VALUATION,
                "fetch_stock_valuations_batch",
                codes,
                self.start_date,
                self.end,
            )
            grouped = env.data if isinstance(env.data, dict) else {}
            return {code: [r for r in grouped.get(code, []) if r.ts_code == code] for code in codes}
        except (TimeoutError, ProviderUnavailableError) as exc:
            log.warning("History unavailable for valuations batch %s: %s", codes[:2], exc)
            return None

    async def download(self, kind, code, sector):
        start, end = self.start_date, self.end
        try:
            if kind == "reports":
                env = await self.fetch(
                    Capability.FINANCIAL_SUMMARY,
                    "fetch_financial_history",
                    code,
                    exclude_providers={"tushare"},
                    accept=bool,
                )
                reports = {
                    r.report_period: r
                    for r in env.data
                    if r.ts_code == code
                    and self.window[0] <= r.report_period <= self.window[1]
                    and (not r.announcement_date or r.announcement_date <= end)
                }
                rows = sorted(reports.values(), key=lambda r: r.report_period, reverse=True)
                if rows and not rows[0].quarters:
                    rows[0] = rows[0].model_copy(
                        update={
                            "quarters": [
                                QuarterlyFinancial(
                                    period=r.report_period,
                                    revenue=r.revenue,
                                    net_profit=r.net_profit,
                                )
                                for r in rows[:6]
                            ]
                        }
                    )
                return rows
            if kind.startswith("EM_"):
                env = await self.fetch(
                    Capability.SECTOR_HISTORY,
                    "fetch_board_bars",
                    kind[3:],
                    code,
                    start,
                    end,
                    exclude_providers={"ths"},
                )
                rows = [
                    r
                    for r in env.data
                    if r.sector_code == code
                    and r.sector_type == kind[3:]
                    and r.date_basis == "upstream"
                ]
            elif kind == "valuations":
                env = await self.fetch(
                    Capability.STOCK_VALUATION,
                    "fetch_stock_valuations",
                    code,
                    start,
                    end,
                )
                rows = [r for r in env.data if r.ts_code == code]
            else:
                env = await self.fetch(
                    Capability.SECTOR_HISTORY,
                    "fetch_sector_history",
                    kind,
                    start,
                    end,
                    1,
                    sector=sector,
                    exclude_providers={"eastmoney"},
                )
                rows = [
                    r
                    for r in env.data
                    if r.sector_code == code
                    and r.sector_type == kind
                    and r.date_basis == "upstream"
                ]
            return list(
                {
                    r.trade_date: r
                    for r in rows
                    if r.trade_date
                    and start <= r.trade_date <= end
                    and self.service.calendar.is_trading_day(r.trade_date)
                }.values()
            )
        except (TimeoutError, ProviderUnavailableError) as exc:
            log.warning("History unavailable for %s %s: %s", kind, code, exc)
            return None
