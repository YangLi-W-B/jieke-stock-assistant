from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.ai.presets import PRESET_AGENTS
from app.ai.runner import AgentRunResult
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import DataEnvelope, LimitUpItem, Stock
from app.market.notifier import NotifierService
from app.market.sync_service import SyncService
from app.quant.subprocess_runner import SubprocessRunner
from app.scheduler.cron import compute_next_run
from app.scheduler.engine import TradingCalendarScheduler
from app.scheduler.store import SchedulerStore
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.workflow.dag import validate_workflow_graph
from app.workflow.engine import WorkflowEngine
from app.workflow.models import WorkflowEdge, WorkflowGraph, WorkflowNode
from app.workflow.store import WorkflowStore
from app.workflow.templates import PRESET_WORKFLOW_TEMPLATES
from app.ws.hub import WebSocketHub


def test_preset_workflow_templates_use_canonical_preset_agent_ids_and_reject_dup_edge_ids() -> None:
    valid_agent_ids = {a["agent_id"] for a in PRESET_AGENTS}
    for tpl in PRESET_WORKFLOW_TEMPLATES:
        for node in tpl["graph"]["nodes"]:
            if node["type"] == "agent":
                aid = node["config"]["agent_id"]
                assert aid in valid_agent_ids, f"Template {tpl['workflow_id']} node {node['id']} references unknown agent_id={aid}"

    # Duplicate edge IDs must raise ValueError to protect active_edges branch tracking
    dup_edges = WorkflowGraph(
        nodes=[
            WorkflowNode(id="c", type="condition", label="C", position={"x": 0, "y": 0}, config={"expression": "True"}),
            WorkflowNode(id="a", type="transform", label="A", position={"x": 100, "y": 0}, config={}),
            WorkflowNode(id="b", type="transform", label="B", position={"x": 100, "y": 100}, config={}),
        ],
        edges=[
            WorkflowEdge(id="dup_e", source="c", target="a", source_handle="true"),
            WorkflowEdge(id="dup_e", source="c", target="b", source_handle="false"),
        ],
    )
    with pytest.raises(ValueError, match="连线 ID"):
        validate_workflow_graph(dup_edges)


@pytest.mark.asyncio
async def test_workflow_limit_ups_list_condition_and_join_and_agent_error_propagation(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-secret-key"))
    await sqlite.init_db()
    await sqlite.seed_preset_agents(PRESET_AGENTS)
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    wf_store = WorkflowStore(sqlite.session_factory)
    await wf_store.seed_templates(PRESET_WORKFLOW_TEMPLATES)

    # Real MarketAggregator.get_limit_up_ladder returns DataEnvelope[list[LimitUpItem]]
    fake_agg = SimpleNamespace(
        get_limit_up_ladder=AsyncMock(
            return_value=DataEnvelope(
                data=[
                    LimitUpItem(
                        ts_code="002261.SZ",
                        name="拓维信息",
                        trade_date=date(2026, 3, 6),
                        price=32.45,
                        change_pct=10.0,
                        consecutive_days=3,
                        status="SEALED",
                    ),
                    LimitUpItem(
                        ts_code="300308.SZ",
                        name="中际旭创",
                        trade_date=date(2026, 3, 6),
                        price=162.8,
                        change_pct=8.5,
                        consecutive_days=1,
                        status="BROKEN",
                    ),
                ],
                provider_id="tencent",
                fetched_at=datetime.now(SHANGHAI_TZ),
            )
        ),
    )

    called_agents: list[str] = []

    async def _fake_agent_run(*, agent, user_input, shared_fact_snapshot="", runtime_ctx=None, cancel_token=None):
        called_agents.append(agent["agent_id"])
        return AgentRunResult(run_id="r_ok", agent_id=agent["agent_id"], status="completed", output=f"ok:{agent['agent_id']}", steps_used=1)

    engine = WorkflowEngine(
        store=wf_store,
        sqlite=sqlite,
        warehouse=warehouse,
        aggregator=fake_agg,
        lhb=SimpleNamespace(),
        watchlist=SimpleNamespace(),
        screener=SimpleNamespace(
            run_strategy=AsyncMock(
                return_value=SimpleNamespace(
                    strategy_name="测试选股",
                    as_of_date=date(2026, 3, 6),
                    candidates=[],
                )
            )
        ),
        agent_runner=SimpleNamespace(run=_fake_agent_run),
        subprocess_runner=SubprocessRunner(tmp_path / "slices"),
        notifier=NotifierService(sqlite),
        ws_hub=WebSocketHub(),
        calendar=TradingCalendar(),
    )

    # Topology matching tpl_post_market_review:
    # trig -> (fetch_lim || scr)
    # fetch_lim -> agent_sector -> agent_debate
    # scr -> cond(candidate_count > 0) --true--> agent_debate
    #                                  --false-> tr_empty
    # (agent_debate || tr_empty) -> out
    g = WorkflowGraph(
        nodes=[
            WorkflowNode(id="trig", type="trigger", label="触发", position={"x": 0, "y": 0}, config={}),
            WorkflowNode(id="fetch_lim", type="data_fetch", label="连板", position={"x": 100, "y": 0}, config={"datasets": ["limit_ups"]}),
            WorkflowNode(id="scr", type="screener", label="选股", position={"x": 100, "y": 100}, config={"strategy_id": "preset_vol_breakout_20d"}),
            WorkflowNode(id="agent_sector", type="agent", label="板块", position={"x": 200, "y": 0}, config={"agent_id": "sector_rotation"}),
            WorkflowNode(id="cond", type="condition", label="非空判断", position={"x": 200, "y": 100}, config={"expression": "scr.candidate_count > 0"}),
            WorkflowNode(id="agent_debate", type="agent", label="辩论", position={"x": 300, "y": 0}, config={"agent_id": "chief_editor", "debate_rounds": 1}),
            WorkflowNode(id="tr_empty", type="transform", label="防守", position={"x": 300, "y": 100}, config={"mode": "template", "template": "防守:{{agent_sector.output}}"}),
            WorkflowNode(id="out", type="output_notify", label="输出", position={"x": 400, "y": 50}, config={"archive_report": True}),
        ],
        edges=[
            WorkflowEdge(id="e1", source="trig", target="fetch_lim"),
            WorkflowEdge(id="e2", source="trig", target="scr"),
            WorkflowEdge(id="e3", source="fetch_lim", target="agent_sector"),
            WorkflowEdge(id="e4", source="scr", target="cond"),
            WorkflowEdge(id="e5", source="agent_sector", target="agent_debate"),
            WorkflowEdge(id="e6", source="cond", target="agent_debate", source_handle="true"),
            WorkflowEdge(id="e7", source="cond", target="tr_empty", source_handle="false"),
            WorkflowEdge(id="e8", source="agent_debate", target="out"),
            WorkflowEdge(id="e9", source="tr_empty", target="out"),
        ],
    )
    wf = await wf_store.upsert_workflow(name="条件交汇测试", graph=g)
    run = await engine.submit_run(wf.workflow_id, wait=True)
    assert run.status == "COMPLETED", f"Unexpected failure: {run.error}"
    assert run.node_states["fetch_lim"].output_data["max_consecutive"] == 3
    # When candidate_count == 0, cond(true) is NOT active -> agent_debate MUST be SKIPPED despite agent_sector completing!
    assert run.node_states["agent_debate"].status == "SKIPPED"
    assert run.node_states["tr_empty"].status == "COMPLETED"
    assert run.node_states["out"].status == "COMPLETED"
    assert called_agents == ["sector_rotation"]

    # AgentRunner returning status="error" must fail the workflow node rather than silently completing
    async def _err_agent_run(*, agent, user_input, shared_fact_snapshot="", runtime_ctx=None, cancel_token=None):
        return AgentRunResult(run_id="r_err", agent_id=agent["agent_id"], status="error", output="", error="upstream timeout", steps_used=1)

    engine.agent_runner = SimpleNamespace(run=_err_agent_run)
    g_err = WorkflowGraph(
        nodes=[
            WorkflowNode(id="t", type="trigger", label="触发", position={"x": 0, "y": 0}, config={}),
            WorkflowNode(id="a", type="agent", label="出错节点", position={"x": 100, "y": 0}, config={"agent_id": "chief_editor"}),
        ],
        edges=[WorkflowEdge(id="e1", source="t", target="a")],
    )
    wf_err = await wf_store.upsert_workflow(name="Agent错误传播", graph=g_err)
    run_err = await engine.submit_run(wf_err.workflow_id, wait=True)
    assert run_err.status == "FAILED"
    assert run_err.node_states["a"].status == "FAILED"

    warehouse.close()
    await sqlite.close()


@pytest.mark.asyncio
async def test_scheduler_sync_failures_bars_count_max_retries_zero_cron_horizon_and_smtp_port(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-secret-key"))
    await sqlite.init_db()
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    cal = TradingCalendar()
    sched_store = SchedulerStore(sqlite.session_factory)

    # 1. max_retries=0 must round-trip as 0 (not coerced to 1)
    j0 = await sched_store.upsert_job(
        name="不重试任务",
        job_type="DATA_SYNC",
        cron_expr="0 16 * * 1-5",
        calendar_mode="TRADING_DAY_ONLY",
        config={"sync_action": "stock_basic"},
        max_retries=0,
    )
    assert j0.max_retries == 0

    # 2. Cron > 62 days away (annual schedule Jan 15 from Feb 1) must still resolve next_run_at
    annual_next = compute_next_run("0 9 15 1 *", "CALENDAR_DAY", cal, datetime(2026, 2, 1, 10, 0, tzinfo=SHANGHAI_TZ))
    assert annual_next is not None
    assert annual_next.date() == date(2027, 1, 15)

    # 3. DATA_SYNC reports actual bars count and treats status="failed" as FAILED (without swallowing)
    fake_sync = SimpleNamespace(
        sync_stock_basics=AsyncMock(return_value={"task": "stock_basic", "status": "failed", "error": "network down"}),
        backfill_daily_bars=AsyncMock(return_value={"task": "backfill", "status": "completed", "done": 2, "total": 2, "bars": 42}),
    )
    scheduler = TradingCalendarScheduler(
        store=sched_store,
        calendar=cal,
        sync_service=fake_sync,
        lhb_service=SimpleNamespace(),
        screener_service=SimpleNamespace(),
        workflow_engine=SimpleNamespace(),
    )

    fail_run = await scheduler.trigger_now(j0.job_id)
    assert fail_run.status == "FAILED"
    assert fail_run.attempts == 1  # max_retries=0 -> 1 attempt only

    j_close = await sched_store.upsert_job(
        name="收盘同步",
        job_type="DATA_SYNC",
        cron_expr="15 15 * * 1-5",
        calendar_mode="TRADING_DAY_ONLY",
        config={"sync_action": "daily_close_sync"},
        max_retries=0,
    )
    ok_run = await scheduler.trigger_now(j_close.job_id)
    assert ok_run.status == "COMPLETED"
    assert "42" in ok_run.summary

    # 4. SyncService.backfill_daily_bars invalidates completed_set when checkpoint end_date is older than today's last trading day
    await warehouse.upsert_stocks([Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT")])
    stale_date = (cal.last_trading_day(datetime.now(SHANGHAI_TZ).date()) - timedelta(days=5)).isoformat()
    await sqlite.set_sync_state("backfill_checkpoint", {"completed_codes": ["300308.SZ"], "end_date": stale_date})
    fetch_mock = AsyncMock(
        return_value=DataEnvelope(data=[], provider_id="baostock", fetched_at=datetime.now(SHANGHAI_TZ))
    )
    sync_svc = SyncService(SimpleNamespace(fetch=fetch_mock), warehouse, sqlite, cal)
    await sync_svc.backfill_daily_bars(years=1, limit_codes=10)
    assert fetch_mock.await_count == 1  # MUST NOT skip 300308.SZ when end_date advanced!

    # 5. Malformed smtp_port must return (False, ...) gracefully instead of raising ValueError
    notifier = NotifierService(sqlite)
    ok, _ms, msg = await notifier._send_email(
        {"extra": {"smtp_host": "smtp.example.com", "smtp_port": "not-a-port", "smtp_user": "a@b.com", "smtp_pass": "pw", "smtp_to": "c@d.com"}},
        "test",
        "body",
    )
    assert ok is False
    assert "端口" in msg or "port" in msg.lower()

    warehouse.close()
    await sqlite.close()
