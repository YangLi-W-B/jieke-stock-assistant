from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Optional

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.market.aggregator import MarketAggregator
from app.market.lhb_service import LhbService
from app.market.sync_service import SyncService
from app.quant.screener_service import ScreenerService
from app.scheduler.cron import compute_next_run, should_fire_at
from app.scheduler.models import ScheduledJobRecord, SchedulerRunRecord
from app.scheduler.store import SchedulerStore
from app.workflow.engine import WorkflowEngine

logger = logging.getLogger(__name__)


class TradingCalendarScheduler:
    """Async A-share trading-calendar-aware scheduler for data sync, screener scans, and DAG workflows."""

    def __init__(
        self,
        *,
        store: SchedulerStore,
        calendar: TradingCalendar,
        sync_service: SyncService,
        lhb_service: LhbService,
        screener_service: ScreenerService,
        workflow_engine: WorkflowEngine,
        market_aggregator: MarketAggregator | None = None,
        tick_seconds: float = 15.0,
    ) -> None:
        self.store = store
        self.calendar = calendar
        self.sync_service = sync_service
        self.lhb_service = lhb_service
        self.screener_service = screener_service
        self.workflow_engine = workflow_engine
        self.market_aggregator = market_aggregator
        self._tick_seconds = max(1.0, tick_seconds)
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()
        self._fired_minute_keys: set[tuple[str, str]] = set()
        self._bg_jobs: set[asyncio.Task[Any]] = set()

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="a-share-scheduler")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        if self._bg_jobs:
            for t in list(self._bg_jobs):
                t.cancel()
            await asyncio.gather(*self._bg_jobs, return_exceptions=True)
            self._bg_jobs.clear()

    def get_calendar_status(self, now: Optional[datetime] = None) -> dict[str, Any]:
        cur = (now or datetime.now(SHANGHAI_TZ)).astimezone(SHANGHAI_TZ)
        today = cur.date()
        is_td = self.calendar.is_trading_day(today)
        nxt = today + timedelta(days=1)
        for _ in range(30):
            if self.calendar.is_trading_day(nxt):
                break
            nxt += timedelta(days=1)
        return {
            "current_time": cur.isoformat(),
            "today": today.isoformat(),
            "is_trading_day": is_td,
            "market_session": self.calendar.get_session(cur),
            "next_trading_day": nxt.isoformat(),
            "scheduler_running": bool(self._task is not None and not self._task.done()),
        }

    def enrich_job_next_run(self, job: ScheduledJobRecord, now: Optional[datetime] = None) -> ScheduledJobRecord:
        if not job.enabled:
            return job.model_copy(update={"next_run_at": None})
        try:
            nxt = compute_next_run(job.cron_expr, job.calendar_mode, self.calendar, now)
            return job.model_copy(update={"next_run_at": nxt.isoformat() if nxt else None})
        except ValueError:
            return job.model_copy(update={"next_run_at": None})

    async def list_jobs_enriched(self) -> list[ScheduledJobRecord]:
        now = datetime.now(SHANGHAI_TZ)
        jobs = await self.store.list_jobs()
        return [self.enrich_job_next_run(j, now) for j in jobs]

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.tick(datetime.now(SHANGHAI_TZ))
            except Exception as exc:
                logger.warning("Scheduler tick error: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._tick_seconds)
            except asyncio.TimeoutError:
                pass

    async def tick(self, now: datetime) -> list[str]:
        """Evaluate all enabled jobs against Asia/Shanghai trading calendar at `now`."""
        local = now.astimezone(SHANGHAI_TZ) if now.tzinfo else now.replace(tzinfo=SHANGHAI_TZ)
        minute_key = local.strftime("%Y-%m-%d %H:%M")
        # Prune old minute keys so memory stays bounded
        if len(self._fired_minute_keys) > 500:
            self._fired_minute_keys = {k for k in self._fired_minute_keys if k[1] == minute_key}

        jobs = await self.store.list_jobs()
        dispatched: list[str] = []
        for job in jobs:
            if not job.enabled:
                continue
            dedup = (job.job_id, minute_key)
            if dedup in self._fired_minute_keys:
                continue
            try:
                if should_fire_at(job.cron_expr, job.calendar_mode, self.calendar, local):
                    self._fired_minute_keys.add(dedup)
                    dispatched.append(job.job_id)
                    task = asyncio.create_task(self.execute_job(job, trigger_mode="schedule"))
                    self._bg_jobs.add(task)
                    task.add_done_callback(self._bg_jobs.discard)
            except ValueError as exc:
                logger.warning("Invalid cron on job %s: %s", job.job_id, exc)
        return dispatched

    async def trigger_now(self, job_id: str) -> SchedulerRunRecord:
        job = await self.store.get_job(job_id)
        if job is None:
            raise ValueError(f"定时任务不存在：{job_id}")
        return await self.execute_job(job, trigger_mode="manual")

    async def execute_job(self, job: ScheduledJobRecord, *, trigger_mode: str = "schedule") -> SchedulerRunRecord:
        t0 = time.perf_counter()
        attempts = 0
        last_err = ""
        max_attempts = max(1, int(job.max_retries) + 1)

        for attempts in range(1, max_attempts + 1):
            try:
                summary = await self._run_job_body(job)
                dur = int((time.perf_counter() - t0) * 1000)
                await self.store.update_job_last_run(job.job_id, status="COMPLETED", summary=summary)
                return await self.store.record_run(
                    job_id=job.job_id,
                    job_name=job.name,
                    job_type=job.job_type,
                    trigger_mode=trigger_mode,
                    status="COMPLETED",
                    attempts=attempts,
                    duration_ms=dur,
                    summary=summary,
                )
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                logger.warning("Scheduled job %s attempt %d/%d failed: %s", job.job_id, attempts, max_attempts, last_err)
                if attempts < max_attempts:
                    await asyncio.sleep(0.3)

        dur = int((time.perf_counter() - t0) * 1000)
        await self.store.update_job_last_run(job.job_id, status="FAILED", summary=last_err)
        return await self.store.record_run(
            job_id=job.job_id,
            job_name=job.name,
            job_type=job.job_type,
            trigger_mode=trigger_mode,
            status="FAILED",
            attempts=attempts,
            duration_ms=dur,
            error=last_err,
        )

    async def _run_job_body(self, job: ScheduledJobRecord) -> str:
        cfg = job.config or {}
        if job.job_type == "DATA_SYNC":
            action = str(cfg.get("sync_action") or "stock_basic")
            if action == "stock_basic":
                res = await self.sync_service.sync_stock_basics()
                if res.get("status") in ("failed", "error"):
                    raise RuntimeError(str(res.get("error") or "证券基础表同步失败"))
                return f"证券基础表同步完成（{res.get('count', 0)} 条）"
            if action == "lhb_and_limit_up":
                env = await self.lhb_service.get_daily(None, force_refresh=True)
                if self.market_aggregator is not None:
                    ladder = await self.market_aggregator.get_limit_up_ladder(force_refresh=True)
                    count = await self.lhb_service.backfill_top_seats(env.data)
                    return f"龙虎榜 {len(env.data)} 条，席位补齐 {count} 条，涨跌停池 {len(ladder.data)} 条"
                return f"龙虎榜补抓完成（{len(env.data)} 条，源：{env.provider_id}）"
            if action == "fundamentals":
                res = await self.sync_service.sync_fundamentals(
                    years=int(cfg.get("years") or 3), limit_codes=int(cfg.get("limit_codes") or 40),
                )
                return f"财报 {res.get('reports', 0)} 条，估值 {res.get('valuations', 0)} 条，状态 {res.get('status')}"
            # daily_close_sync
            res = await self.sync_service.backfill_daily_bars(years=1, limit_codes=int(cfg.get("limit_codes") or 40))
            if res.get("status") in ("failed", "error"):
                raise RuntimeError(str(res.get("error") or "收盘增量日线同步失败"))
            return f"收盘日线写入 {res.get('bars', 0)} 条，待补 {res.get('remaining', 0)} 只"

        if job.job_type == "SCREENER_SCAN":
            sid = str(cfg.get("strategy_id") or "preset_vol_breakout_20d")
            res = await self.screener_service.run_strategy(strategy_id=sid)
            snap = await self.store.save_screener_snapshot(
                trade_date=res.as_of_date.isoformat(),
                strategy_id=sid,
                strategy_name=res.strategy_name,
                candidates=[c.model_dump(mode="json") for c in res.candidates[:30]],
            )
            return f"策略「{res.strategy_name}」巡检完成，命中 {snap.candidate_count} 只标的（快照 {snap.snapshot_id}）"

        if job.job_type == "WORKFLOW_RUN":
            wid = str(cfg.get("workflow_id") or "tpl_post_market_review")
            run = await self.workflow_engine.submit_run(
                wid,
                trigger_input=dict(cfg.get("trigger_input") or {}),
                trigger_source="schedule",
                wait=True,
            )
            if run.status != "COMPLETED":
                raise RuntimeError(run.error or f"工作流状态异常：{run.status}")
            return f"工作流「{run.workflow_name}」执行成功（run={run.run_id}" + (f", 研报={run.report_id}" if run.report_id else "") + "）"

        raise ValueError(f"不支持的任务类型：{job.job_type}")
