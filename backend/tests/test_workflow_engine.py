import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.ai.presets import PRESET_AGENTS
from app.ai.runner import AgentRunResult, CancellationToken
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import DailyBar, DataEnvelope, LimitUpItem, MarketOverview, Stock
from app.quant.screener_service import ScreenerService
from app.quant.store import QuantStore
from app.quant.subprocess_runner import SubprocessRunner
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.workflow.engine import WorkflowEngine, evaluate_condition
from app.workflow.models import WorkflowEdge, WorkflowGraph, WorkflowNode
from app.workflow.store import WorkflowStore
from app.ws.hub import WebSocketHub


class _FakeAggregator:
    def __init__(self) -> None:
        self.fetch_calls = 0

    async def get_market_overview(self) -> DataEnvelope[MarketOverview]:
        self.fetch_calls += 1
        return DataEnvelope(
            data=MarketOverview(
                timestamp=datetime.now(SHANGHAI_TZ),
                indices=[],
                total_amount=9500e8,
                up_count=3200,
                down_count=1700,
                flat_count=100,
                limit_up_count=65,
                limit_down_count=5,
                sentiment_score=68,
            ),
            provider_id="mock",
            fetched_at=datetime.now(SHANGHAI_TZ),
        )

    async def get_sectors(self, *_args: Any, **_kwargs: Any) -> DataEnvelope[list[Any]]:
        return DataEnvelope(data=[], provider_id="mock", fetched_at=datetime.now(SHANGHAI_TZ))

    async def get_limit_up_ladder(self) -> DataEnvelope[list[LimitUpItem]]:
        return DataEnvelope(
            data=[
                LimitUpItem(
                    ts_code="002261.SZ",
                    name="拓维信息",
                    trade_date=date(2026, 1, 15),
                    price=32.45,
                    change_pct=10.0,
                    consecutive_days=3,
                    status="SEALED",
                )
            ],
            provider_id="mock",
            fetched_at=datetime.now(SHANGHAI_TZ),
        )


class _FakeLhb:
    async def get_daily(self, *_args: Any, **_kwargs: Any) -> DataEnvelope[list[Any]]:
        return DataEnvelope(data=[], provider_id="mock", fetched_at=datetime.now(SHANGHAI_TZ))


class _FakeWatchlist:
    def __init__(self) -> None:
        self.added: list[str] = []

    async def list_enriched(self, *_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        return []

    async def add(self, ts_code: str, **_kwargs: Any) -> dict[str, Any]:
        self.added.append(ts_code)
        return {"ts_code": ts_code}


class _FakeNotifier:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    async def dispatch_message(self, title: str, text: str, **_kwargs: Any) -> list[dict[str, Any]]:
        self.messages.append((title, text))
        return [{"ok": True}]


class _FakeAgentRunner:
    def __init__(self, *, slow_delay: float = 0.0) -> None:
        self.calls: list[dict[str, Any]] = []
        self.slow_delay = slow_delay

    async def run(
        self,
        *,
        agent: dict[str, Any],
        user_input: str,
        shared_fact_snapshot: str = "",
        cancel_token: CancellationToken | None = None,
        **_kwargs: Any,
    ) -> AgentRunResult:
        if self.slow_delay > 0:
            end = asyncio.get_running_loop().time() + self.slow_delay
            while asyncio.get_running_loop().time() < end:
                if cancel_token and cancel_token.is_cancelled:
                    return AgentRunResult(run_id="r", agent_id=agent["agent_id"], status="aborted", output="", steps_used=0)
                await asyncio.sleep(0.05)
        self.calls.append(
            {
                "agent_id": agent["agent_id"],
                "tools": list(agent.get("tools", [])),
                "shared_fact_snapshot": shared_fact_snapshot,
                "user_input": user_input,
            }
        )
        return AgentRunResult(
            run_id=f"ar_{len(self.calls)}",
            agent_id=agent["agent_id"],
            status="completed",
            output=f"[{agent['name']}] 结论：基于共享事实快照看多主线。",
            steps_used=1,
        )


def test_safe_condition_evaluator_rejects_unsafe_code() -> None:
    ctx = {"fetch_1": {"sentiment_score": 68.5}, "screen_1": {"candidate_count": 2}}
    assert evaluate_condition("fetch_1.sentiment_score >= 60 and screen_1.candidate_count > 0", ctx) is True
    assert evaluate_condition("fetch_1.sentiment_score < 30", ctx) is False
    with pytest.raises(ValueError):
        evaluate_condition("__import__('os').system('echo pwned')", ctx)


@pytest.mark.asyncio
async def test_workflow_parallel_debate_shared_snapshot_branch_skip_and_cancel(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret"))
    await sqlite.init_db()
    await sqlite.seed_preset_agents(PRESET_AGENTS)
    wf_store = WorkflowStore(sqlite.session_factory)
    q_store = QuantStore(sqlite.session_factory)
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    await wh.upsert_stocks([Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="光模块")])
    base = date(2026, 1, 5)
    await wh.upsert_daily_bars(
        [
            DailyBar(ts_code="300308.SZ", trade_date=base + timedelta(days=i), open=100 + i, high=102 + i, low=99 + i, close=101 + i, pre_close=100 + i, change_pct=3.0, volume=3000 + i * 200, amount=3e8)
            for i in range(8)
            if (base + timedelta(days=i)).weekday() < 5
        ]
    )

    sub_runner = SubprocessRunner(tmp_path / "tmp_slices")
    screener = ScreenerService(q_store, wh, sub_runner, None, TradingCalendar())  # type: ignore[arg-type]
    await screener.seed_presets()

    agg = _FakeAggregator()
    watch = _FakeWatchlist()
    notifier = _FakeNotifier()
    fake_agent = _FakeAgentRunner()
    ws_hub = WebSocketHub()

    engine = WorkflowEngine(
        store=wf_store,
        sqlite=sqlite,
        warehouse=wh,
        aggregator=agg,  # type: ignore[arg-type]
        lhb=_FakeLhb(),  # type: ignore[arg-type]
        watchlist=watch,  # type: ignore[arg-type]
        screener=screener,
        agent_runner=fake_agent,  # type: ignore[arg-type]
        subprocess_runner=sub_runner,
        notifier=notifier,  # type: ignore[arg-type]
        ws_hub=ws_hub,
        calendar=TradingCalendar(),
    )

    graph = WorkflowGraph(
        nodes=[
            WorkflowNode(id="t1", type="trigger", label="触发", position={"x": 0, "y": 0}, config={}),
            WorkflowNode(id="f1", type="data_fetch", label="大盘快照", position={"x": 150, "y": 0}, config={"datasets": ["market_overview"]}),
            WorkflowNode(id="c1", type="condition", label="情绪判断", position={"x": 300, "y": 0}, config={"expression": "f1.sentiment_score >= 50"}),
            WorkflowNode(id="a_debate", type="agent", label="2轮多空辩论", position={"x": 450, "y": 0}, config={"agent_id": "chief_research_editor", "prompt_template": "综合判断", "debate_rounds": 2, "use_shared_snapshot": True}),
            WorkflowNode(id="dead_branch", type="transform", label="未命中分支", position={"x": 450, "y": 150}, config={"mode": "template", "template": "SHOULD_NOT_RUN"}),
            WorkflowNode(id="tr_py", type="transform", label="Python摘要", position={"x": 620, "y": 0}, config={"mode": "python", "python_code": "def transform(inputs):\n    return {'output': 'PY_MERGED: ' + str(inputs.get('a_debate', {}).get('output', ''))}\n"}),
            WorkflowNode(id="out", type="output_notify", label="归档推送", position={"x": 780, "y": 0}, config={"title_template": "自动化复盘报告", "archive_report": True, "notify_external": True}),
        ],
        edges=[
            WorkflowEdge(id="e1", source="t1", target="f1"),
            WorkflowEdge(id="e2", source="f1", target="c1"),
            WorkflowEdge(id="e3", source="c1", target="a_debate", source_handle="true"),
            WorkflowEdge(id="e4", source="c1", target="dead_branch", source_handle="false"),
            WorkflowEdge(id="e5", source="a_debate", target="tr_py"),
            WorkflowEdge(id="e6", source="tr_py", target="out"),
            WorkflowEdge(id="e7", source="dead_branch", target="out"),
        ],
    )
    wf = await wf_store.upsert_workflow(name="测试闭环工作流", graph=graph)
    run = await engine.submit_run(wf.workflow_id, wait=True)

    assert run.status == "COMPLETED", f"Run failed: {run.error}"
    assert run.node_states["dead_branch"].status == "SKIPPED"
    assert run.node_states["a_debate"].status == "COMPLETED"
    assert run.node_states["tr_py"].output_text.startswith("PY_MERGED:")
    assert run.report_id is not None
    assert len(notifier.messages) == 1

    # Verify 2-round Bull/Bear + Judge = 5 calls, ALL sharing identical upstream fact snapshot and single data fetch!
    assert agg.fetch_calls == 1
    assert len(fake_agent.calls) == 5
    snapshots = {c["shared_fact_snapshot"] for c in fake_agent.calls}
    assert len(snapshots) == 1 and "68" in next(iter(snapshots))
    # Bull & Bear debate turns use zero external tools (relying on immutable snapshot)
    assert all(c["tools"] == [] for c in fake_agent.calls[:4])

    # Cancel test with slow agent
    slow_engine = WorkflowEngine(
        store=wf_store,
        sqlite=sqlite,
        warehouse=wh,
        aggregator=agg,  # type: ignore[arg-type]
        lhb=_FakeLhb(),  # type: ignore[arg-type]
        watchlist=watch,  # type: ignore[arg-type]
        screener=screener,
        agent_runner=_FakeAgentRunner(slow_delay=5.0),  # type: ignore[arg-type]
        subprocess_runner=sub_runner,
        notifier=notifier,  # type: ignore[arg-type]
        ws_hub=ws_hub,
        calendar=TradingCalendar(),
    )
    started = await slow_engine.submit_run(wf.workflow_id, wait=False)
    await asyncio.sleep(0.25)
    assert slow_engine.cancel_run(started.run_id) is True
    await slow_engine.shutdown()
    cancelled = await wf_store.get_run(started.run_id)
    assert cancelled is not None and cancelled.status == "CANCELLED"

    wh.close()
    await sqlite.close()
