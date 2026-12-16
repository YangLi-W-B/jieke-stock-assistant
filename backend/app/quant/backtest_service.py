from __future__ import annotations

import asyncio
import logging
import re
import shutil
from datetime import timedelta
from typing import Any, Optional

from app.quant.models import BacktestConfig, BacktestRunRecord
from app.quant.store import QuantStore
from app.quant.subprocess_runner import SubprocessRunner
from app.quant.validator import validate_strategy
from app.storage.duckdb_store import DuckDBWarehouse
from app.ws.hub import WebSocketHub

logger = logging.getLogger(__name__)
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class BacktestService:
    """Manages isolated subprocess A-share backtests with WS progress streaming and cancellation."""

    def __init__(
        self,
        store: QuantStore,
        warehouse: DuckDBWarehouse,
        subprocess_runner: SubprocessRunner,
        ws_hub: WebSocketHub,
    ) -> None:
        self.store = store
        self.warehouse = warehouse
        self.runner = subprocess_runner
        self.ws_hub = ws_hub
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}

    async def submit_run(
        self,
        config: BacktestConfig,
        *,
        run_id: Optional[str] = None,
        wait: bool = False,
    ) -> BacktestRunRecord:
        if config.start_date > config.end_date:
            raise ValueError("回测开始日期不能晚于结束日期")

        if run_id is not None:
            clean_rid = run_id.strip()
            if not _RUN_ID_RE.match(clean_rid):
                raise ValueError("非法的 run_id 格式：仅允许 1–64 位字母、数字、下划线或连字符")
            if await self.store.get_backtest_run(clean_rid) is not None:
                raise ValueError(f"回测 run_id 已存在：{clean_rid}")
            run_id = clean_rid

        strat = await self.store.get_strategy(config.strategy_id)
        if strat is None:
            raise ValueError(f"策略不存在：{config.strategy_id}")

        cov = await self.warehouse.get_coverage_stats()
        validation = validate_strategy(strat.strategy_type, strat.condition_group, strat.python_code, cov)
        if validation.errors:
            raise ValueError("策略校验失败：" + "；".join(validation.errors))
        if strat.live_only or validation.live_only:
            reasons = validation.live_only_reasons or strat.live_only_reasons or ["该策略标记为仅实盘（live_only）"]
            raise ValueError("策略不支持历史回测（live_only）：" + "；".join(reasons))

        record = await self.store.create_backtest_run(
            run_id=run_id,
            strategy_id=strat.strategy_id,
            strategy_name=strat.name,
            config=config,
        )
        rid = record.run_id
        cancel_ev = asyncio.Event()
        self._cancel_events[rid] = cancel_ev

        strategy_payload = {
            "strategy_id": strat.strategy_id,
            "strategy_type": strat.strategy_type,
            "condition_group": strat.condition_group.model_dump(mode="json"),
            "python_code": strat.python_code,
            "sort_spec": strat.sort_spec.model_dump(mode="json"),
            "max_candidates": strat.max_candidates,
        }
        required_tables = sorted(set(validation.required_tables) | {"stocks", "daily_bars"})

        task = asyncio.create_task(
            self._execute_run(rid, strategy_payload, config, required_tables, cancel_ev)
        )
        self._tasks[rid] = task
        task.add_done_callback(lambda _t, _rid=rid: self._cleanup_task(_rid))

        if wait:
            await task
            updated = await self.store.get_backtest_run(rid)
            return updated or record
        return record

    def _cleanup_task(self, run_id: str) -> None:
        self._tasks.pop(run_id, None)
        self._cancel_events.pop(run_id, None)

    def cancel_run(self, run_id: Optional[str] = None) -> bool:
        if run_id:
            ev = self._cancel_events.get(run_id)
            if ev is not None:
                ev.set()
            return self.runner.cancel(run_id) or (ev is not None)
        cancelled_any = False
        for rid, ev in list(self._cancel_events.items()):
            ev.set()
            self.runner.cancel(rid)
            cancelled_any = True
        return cancelled_any

    async def shutdown(self) -> None:
        self.cancel_run(None)
        tasks = list(self._tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def get_run(self, run_id: str) -> Optional[BacktestRunRecord]:
        return await self.store.get_backtest_run(run_id)

    async def list_runs(self, *, strategy_id: Optional[str] = None, limit: int = 30) -> list[BacktestRunRecord]:
        return await self.store.list_backtest_runs(strategy_id=strategy_id, limit=limit)

    async def delete_run(self, run_id: str) -> bool:
        self.cancel_run(run_id)
        return await self.store.delete_backtest_run(run_id)

    async def _execute_run(
        self,
        run_id: str,
        strategy_payload: dict[str, Any],
        config: BacktestConfig,
        required_tables: list[str],
        cancel_ev: asyncio.Event,
    ) -> None:
        try:
            await self.store.update_backtest_run(
                run_id,
                status="RUNNING",
                progress_pct=5.0,
                progress_message="正在导出只读历史行情切片...",
            )
            await self.ws_hub.broadcast(
                "backtest.progress",
                "progress",
                {"run_id": run_id, "status": "RUNNING", "progress_pct": 5.0, "message": "正在导出只读历史行情切片..."},
            )

            slice_dir = self.runner.tmp_root / f"bt_{run_id}"
            lookback_start = config.start_date - timedelta(days=200)
            try:
                await self.warehouse.export_quant_slice(
                    slice_dir,
                    end_date=config.end_date,
                    start_date=lookback_start,
                    tables=required_tables,
                )

                if cancel_ev.is_set():
                    await self._mark_cancelled(run_id)
                    return

                async def _on_progress(frame: dict[str, Any]) -> None:
                    pct = min(98.0, max(5.0, float(frame.get("pct") or 10.0)))
                    td = str(frame.get("trade_date") or "")
                    msg = f"回测推进至 {td} ({pct:.0f}%)" if td else f"回测计算中 ({pct:.0f}%)"
                    await self.store.update_backtest_run(run_id, progress_pct=pct, progress_message=msg)
                    await self.ws_hub.broadcast(
                        "backtest.progress",
                        "progress",
                        {"run_id": run_id, "status": "RUNNING", "progress_pct": pct, "trade_date": td, "message": msg},
                    )

                sub_res = await self.runner.run_job(
                    run_id,
                    "backtest",
                    {
                        "strategy": strategy_payload,
                        "config": config.model_dump(mode="json"),
                    },
                    slice_dir=slice_dir,
                    timeout_seconds=300.0,
                    memory_limit_mb=2048,
                    on_progress=_on_progress,
                    cancel_event=cancel_ev,
                )
            finally:
                shutil.rmtree(slice_dir, ignore_errors=True)

            if sub_res.cancelled:
                await self._mark_cancelled(run_id)
                return

            if not sub_res.ok:
                err_text = sub_res.error or "回测子进程异常失败"
                await self.store.update_backtest_run(
                    run_id,
                    status="FAILED",
                    progress_message="回测失败",
                    error=err_text,
                    completed=True,
                )
                await self.ws_hub.broadcast(
                    "backtest.progress",
                    "failed",
                    {"run_id": run_id, "status": "FAILED", "error": err_text},
                )
                return

            data = sub_res.data
            await self.store.update_backtest_run(
                run_id,
                status="COMPLETED",
                progress_pct=100.0,
                progress_message="回测完成",
                benchmark_is_synthetic=bool(data.get("benchmark_is_synthetic", False)),
                metrics=data.get("metrics") or {},
                equity_curve=data.get("equity_curve") or [],
                monthly_returns=data.get("monthly_returns") or [],
                trades=data.get("trades") or [],
                completed=True,
            )
            await self.ws_hub.broadcast(
                "backtest.progress",
                "completed",
                {
                    "run_id": run_id,
                    "status": "COMPLETED",
                    "progress_pct": 100.0,
                    "metrics": data.get("metrics") or {},
                },
            )
        except Exception as exc:
            logger.exception("Backtest run %s failed unexpectedly", run_id)
            err = f"{type(exc).__name__}: {exc}"
            await self.store.update_backtest_run(
                run_id,
                status="FAILED",
                progress_message="回测异常终止",
                error=err,
                completed=True,
            )
            await self.ws_hub.broadcast(
                "backtest.progress",
                "failed",
                {"run_id": run_id, "status": "FAILED", "error": err},
            )

    async def _mark_cancelled(self, run_id: str) -> None:
        await self.store.update_backtest_run(
            run_id,
            status="CANCELLED",
            progress_message="已由用户中止",
            error="任务已由用户中止",
            completed=True,
        )
        await self.ws_hub.broadcast(
            "backtest.progress",
            "cancelled",
            {"run_id": run_id, "status": "CANCELLED"},
        )
