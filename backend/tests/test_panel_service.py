from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.ai.panel_service import MultiStylePanelService
from app.ai.llm_gateway import LlmCompletionResult, LlmUsage
from app.ai.presets import PRESET_AGENT_MAP, PRESET_AGENTS
from app.ai.prompt_builder import PromptBuilder
from app.ai.tools.base import ToolRegistry
from app.ai.tools.builtin_provider import BuiltinResearchToolProvider
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.config import Settings
from app.core.crypto import SecretBox
from app.domain.models import (
    Capability,
    DailyBar,
    DailyValuationSnapshot,
    DragonTigerRecord,
    DragonTigerSeat,
    LimitUpItem,
    NewsItem,
    RealtimeQuote,
    SectorQuote,
    Stock,
    StockFinancialReport,
)
from app.main import create_app
from app.market.aggregator import MarketAggregator
from app.market.lhb_service import LhbService
from app.market.watchlist_service import WatchlistService
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.router import DataRouter
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.ws.hub import WebSocketHub


class _FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def accept(self) -> None:
        pass

    async def send_json(self, data: dict[str, Any]) -> None:
        self.sent.append(data)


def _trading_days_ending(end_day: date, count: int) -> list[date]:
    cal = TradingCalendar()
    days: list[date] = []
    cur = end_day
    while len(days) < count:
        if cal.is_trading_day(cur):
            days.append(cur)
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _make_bar(
    ts_code: str,
    trade_date: date,
    close: float,
    pre_close: float,
    *,
    volume: float = 2_000_000.0,
) -> DailyBar:
    pct = round((close - pre_close) / pre_close * 100.0, 2) if pre_close > 0 else 0.0
    return DailyBar(
        ts_code=ts_code,
        trade_date=trade_date,
        open=round((close + pre_close) / 2.0, 2),
        high=round(max(close, pre_close) * 1.015, 2),
        low=round(min(close, pre_close) * 0.985, 2),
        close=close,
        pre_close=pre_close,
        change_pct=pct,
        volume=volume,
        amount=round(close * volume, 2),
    )


async def _seed_market_fixture(tmp_path: Path) -> tuple[
    SQLiteStore,
    DuckDBWarehouse,
    DataRouter,
    TradingCalendar,
    ToolRegistry,
    BuiltinResearchToolProvider,
    WebSocketHub,
]:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("panel-test-secret"))
    await sqlite.init_db()
    await sqlite.seed_preset_agents(PRESET_AGENTS)

    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    cal = TradingCalendar()
    today = datetime.now(SHANGHAI_TZ).date()
    days = _trading_days_ending(cal.previous_trading_day(today), 70)
    latest_day = days[-1]

    class _MockMarketProvider(BaseDataProvider):
        provider_id = "mock_east"
        display_name = "Mock Market"
        capabilities = {
            Capability.REALTIME_QUOTE,
            Capability.STOCK_NEWS,
            Capability.STOCK_ANNOUNCEMENTS,
            Capability.FINANCIAL_SUMMARY,
        }

        def __init__(self) -> None:
            self.quote_calls = 0

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=1)

        async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
            self.quote_calls += 1
            q_dt = datetime(today.year, today.month, today.day, 10, 30, tzinfo=SHANGHAI_TZ)
            out: list[RealtimeQuote] = []
            for code in ts_codes:
                px = 104.5 if code == "300308.SZ" else 42.0
                out.append(
                    RealtimeQuote(
                        ts_code=code,
                        name="中际旭创" if code == "300308.SZ" else code,
                        trade_time=q_dt,
                        price=px,
                        pre_close=round(px * 0.96, 2),
                        open=round(px * 0.98, 2),
                        high=round(px * 1.02, 2),
                        low=round(px * 0.97, 2),
                        change_pct=4.17,
                        volume=3_500_000.0,
                        amount=px * 3_500_000.0,
                        turnover_rate=4.8,
                        volume_ratio=1.7,
                        limit_up_price=round(px * 1.15, 2),
                        limit_down_price=round(px * 0.85, 2),
                    )
                )
            return out

        async def fetch_stock_news(self, ts_code: str, limit: int = 20) -> list[NewsItem]:
            return [
                NewsItem(
                    news_id=f"news_{ts_code}",
                    news_type="FLASH",
                    source="财联社",
                    published_at=datetime(today.year, today.month, today.day, 9, 15, tzinfo=SHANGHAI_TZ),
                    title="800G光模块放量交付",
                    content="算力资本开支维持高景气",
                    related_codes=[ts_code],
                )
            ]

    router = DataRouter({"mock_east": _MockMarketProvider()}, sqlite)
    agg = MarketAggregator(router, wh, cal, sqlite=sqlite)
    lhb = LhbService(router, wh, sqlite, cal)
    wl = WatchlistService(sqlite, router, wh)
    hub = WebSocketHub()

    await wh.upsert_stocks([
        Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="通信设备", concepts=["算力CPO"], total_mv=1824e8, circ_mv=1700e8, pe_ttm=34.2, pb=5.1),
        Stock(ts_code="300502.SZ", symbol="300502", name="新易盛", exchange="SZ", board="CHINEXT", industry="通信设备", concepts=["算力CPO"], total_mv=1100e8, circ_mv=1000e8, pe_ttm=38.0, pb=6.0),
        Stock(ts_code="002281.SZ", symbol="002281", name="光迅科技", exchange="SZ", board="MAIN", industry="通信设备", concepts=["算力CPO"], total_mv=600e8, circ_mv=550e8, pe_ttm=40.0, pb=4.5),
    ])

    bars: list[DailyBar] = []
    for code, base in (("300308.SZ", 75.0), ("300502.SZ", 55.0), ("002281.SZ", 35.0)):
        prev = base
        for i, d in enumerate(days):
            close = round(base + i * 0.4, 2)
            bars.append(_make_bar(code, d, close, prev, volume=2_500_000.0))
            prev = close
    await wh.upsert_daily_bars(bars)

    await wh.upsert_valuation_snapshots([
        DailyValuationSnapshot(ts_code="300308.SZ", trade_date=latest_day - timedelta(days=120), pe_ttm=28.0, pb=4.0, total_mv=1500e8, circ_mv=1400e8),
        DailyValuationSnapshot(ts_code="300308.SZ", trade_date=latest_day, pe_ttm=34.2, pb=5.1, total_mv=1824e8, circ_mv=1700e8),
    ])
    await wh.upsert_financial_report(
        StockFinancialReport(
            ts_code="300308.SZ",
            report_period="2026-09-30",
            announcement_date=latest_day - timedelta(days=15),
            revenue=189.4e8,
            revenue_yoy=114.2,
            net_profit=39.8e8,
            net_profit_yoy=142.6,
            deducted_net_profit=38.5e8,
            gross_margin=33.4,
            net_margin=21.0,
            roe=24.6,
            ocf_to_net_profit=1.12,
            debt_ratio=36.5,
        )
    )
    await wh.upsert_limit_ups([
        LimitUpItem(ts_code="300308.SZ", name="中际旭创", trade_date=days[-2], date_basis="upstream", price=100.0, change_pct=20.0, consecutive_days=1, status="SEALED"),
        LimitUpItem(ts_code="300308.SZ", name="中际旭创", trade_date=latest_day, date_basis="upstream", price=102.6, change_pct=10.0, consecutive_days=2, status="SEALED"),
    ], source="test")
    cpo_pcts = [2.0, 1.5, 3.0, -0.5, 4.8]
    sector_rows: list[SectorQuote] = [
        SectorQuote(
            sector_code="BK_CPO",
            name="算力CPO",
            sector_type="CONCEPT",
            trade_date=td,
            date_basis="upstream",
            change_pct=pct,
            leader_ts_code="300308.SZ",
            leader_name="中际旭创",
            limit_up_count=4,
        )
        for td, pct in zip(days[-5:], cpo_pcts)
    ]
    for td, pct in zip(days[-3:], [1.0, 2.0, -1.0]):
        sector_rows.append(
            SectorQuote(
                sector_code="BK_AI",
                name="AI应用",
                sector_type="CONCEPT",
                trade_date=td,
                date_basis="upstream",
                change_pct=pct,
                leader_ts_code="300502.SZ",
                leader_name="新易盛",
                limit_up_count=1,
            )
        )
    await wh.upsert_sector_quotes(sector_rows, source="test")
    await wh.upsert_dragon_tiger([
        DragonTigerRecord(
            ts_code="300308.SZ",
            name="中际旭创",
            trade_date=latest_day,
            close=102.6,
            change_pct=10.0,
            reason="日涨幅偏离",
            buy_total=3.2e8,
            sell_total=1.1e8,
            net_buy=2.1e8,
            inst_net_buy=1.2e8,
            seats=[DragonTigerSeat(direction="BUY", seat_name="机构专用", seat_tag="机构", buy_amount=1.2e8, net_amount=1.2e8)],
        )
    ])
    await wh.upsert_news([
        NewsItem(
            news_id="notice_300308_clean",
            news_type="NOTICE",
            source="巨潮资讯",
            published_at=datetime(today.year, today.month, today.day, 8, 0, tzinfo=SHANGHAI_TZ) - timedelta(days=2),
            title="关于2026年三季度业绩说明会召开情况的公告",
            content="经营正常",
            related_codes=["300308.SZ"],
        )
    ])

    builtin = BuiltinResearchToolProvider(agg, lhb, wl, router, wh)
    reg = ToolRegistry()
    reg.register_provider(builtin)
    return sqlite, wh, router, cal, reg, builtin, hub


class _RecordingPanelGateway:
    def __init__(
        self,
        *,
        fail_match: str | None = None,
        slow_members: bool = False,
        expected_slow_members: int = 3,
        has_candidates: bool = True,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_match = fail_match
        self.slow_members = slow_members
        self.expected_slow_members = expected_slow_members
        self.has_candidates = has_candidates
        self.child_tasks_seen: list[asyncio.Task[Any]] = []
        self.member_started_event = asyncio.Event()
        self.member_count_started = 0

    async def resolve_candidates(self, scene: str, *, provider_id=None, model=None):
        if not self.has_candidates:
            return []
        return [({"provider_id": "mock_llm", "name": "MockLLM", "enabled": True}, "mock-model")]

    async def complete_chat(
        self,
        *,
        scene: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools=None,
        provider_id=None,
        model=None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        tool_choice_none: bool = False,
        on_delta=None,
        cancel_event=None,
    ) -> LlmCompletionResult:
        cur_task = asyncio.current_task()
        if cur_task is not None:
            self.child_tasks_seen.append(cur_task)

        last_user = str(messages[-1]["content"]) if messages else ""
        self.calls.append(
            {
                "scene": scene,
                "system_prompt": system_prompt,
                "messages": list(messages),
                "tools": tools,
                "tool_choice_none": tool_choice_none,
                "last_user": last_user,
            }
        )

        is_verdict = "投委会决策主编" in system_prompt or "chief_editor" in system_prompt
        if not is_verdict:
            self.member_count_started += 1
            if self.member_count_started >= self.expected_slow_members:
                self.member_started_event.set()
        if self.slow_members and not is_verdict:
            for _ in range(100):
                if cancel_event and cancel_event.is_set():
                    raise asyncio.CancelledError("Cancelled via token")
                await asyncio.sleep(0.02)

        if self.fail_match and self.fail_match in system_prompt:
            raise RuntimeError(f"Simulated LLM failure for {self.fail_match}")

        if is_verdict:
            txt = "### 投研主编综合裁决\n- 共识与分歧已汇总。\n- 结论定性：`轻仓试错`"
        elif "杰西·利弗莫尔" in system_prompt:
            txt = "利弗莫尔视角：最小阻力线向上，姐妹股共振。"
        elif "欧奈尔" in system_prompt:
            txt = "VCP突破视角：第二阶段趋势成型，枢轴附近放量。"
        elif "超短线龙头接力手" in system_prompt:
            txt = "情绪接力视角：连板晋级顺畅，前排领涨。"
        else:
            txt = "通用专家研判：量价与情绪结构健康。"

        if on_delta:
            await on_delta("text", txt[:10])
            await on_delta("text", txt[10:])

        return LlmCompletionResult(
            provider_id="mock_llm",
            model="mock-model",
            content=txt,
            tool_calls=[],
            usage=LlmUsage(prompt_tokens=1000, cached_tokens=700, completion_tokens=120, ttft_ms=25),
        )


@pytest.mark.asyncio
async def test_panel_stock_single_snapshot_parallel_members_verdict_and_session_writeback(tmp_path: Path) -> None:
    sqlite, wh, router, cal, reg, builtin, hub = await _seed_market_fixture(tmp_path)
    ws = _FakeWS()
    cid = await hub.connect(ws)
    await hub.handle_message(cid, {"type": "subscribe", "channel": "agent.stream"})

    # Count tool executions & bundle builds
    orig_bundle = builtin.build_stock_snapshot_bundle
    bundle_calls = 0

    async def _counting_bundle(ts_code: str):
        nonlocal bundle_calls
        bundle_calls += 1
        return await orig_bundle(ts_code)

    builtin.build_stock_snapshot_bundle = _counting_bundle  # type: ignore[method-assign]

    orig_exec = reg.execute
    tool_exec_calls: list[str] = []

    async def _counting_exec(name: str, arguments: dict[str, Any]):
        tool_exec_calls.append(name)
        return await orig_exec(name, arguments)

    reg.execute = _counting_exec  # type: ignore[method-assign]

    gw = _RecordingPanelGateway()
    panel = MultiStylePanelService(
        gw,  # type: ignore[arg-type]
        reg,
        PromptBuilder(reg),
        sqlite,
        wh,
        hub,
        cal,
        builtin_provider=builtin,
    )

    try:
        sess = await sqlite.create_chat_session(title="新投研会话")
        sid = sess["session_id"]

        res = await panel.run_panel(
            target_type="stock",
            ts_code="300308",
            question="当前买点是否成立？",
            style_agent_ids=["livermore_trend", "vcp_momentum", "emotion_relay"],
            include_verdict=True,
            session_id=sid,
        )

        # Stage 1 prefetched ONCE; zero tool calls in Stage 2 / Stage 3
        assert bundle_calls == 1
        assert tool_exec_calls == []
        assert res["status"] == "completed"
        assert res["target_type"] == "stock"
        assert res["ts_code"] == "300308.SZ"
        assert res["stock_name"] == "中际旭创"
        assert len(res["snapshot_trace"]) >= 4
        assert res["snapshot_latency_ms"] >= 0

        # 3 members + 1 verdict = 4 LLM calls, all with zero tools
        assert len(gw.calls) == 4
        member_calls = gw.calls[:3]
        verdict_call = gw.calls[3]
        snapshots_seen = []
        for c in gw.calls:
            assert not c["tools"]
            anchor_msgs = [m for m in c["messages"] if m.get("is_anchor") and "【已预取的共享事实数据包】" in m["content"]]
            assert len(anchor_msgs) == 1
            snapshots_seen.append(anchor_msgs[0]["content"])
            assert len(anchor_msgs[0]["content"]) <= 6600
        # Identical shared_fact_snapshot across all members and verdict
        assert len(set(snapshots_seen)) == 1
        # Layer 1 byte-stability check
        expected_l1 = {
            PromptBuilder.build_static_system_prompt(PRESET_AGENT_MAP[aid])
            for aid in ("livermore_trend", "vcp_momentum", "emotion_relay")
        }
        assert {c["system_prompt"] for c in member_calls} == expected_l1
        assert verdict_call["system_prompt"] == PromptBuilder.build_static_system_prompt(PRESET_AGENT_MAP["chief_editor"])

        # All 3 members completed + verdict synthesized all 3 views
        assert [m["agent_id"] for m in res["members"]] == ["livermore_trend", "vcp_momentum", "emotion_relay"]
        assert all(m["status"] == "completed" and m["output"] for m in res["members"])
        assert res["verdict"] is not None
        assert res["verdict"]["agent_id"] == "chief_editor"
        assert res["verdict"]["status"] == "completed"
        for m in res["members"]:
            assert m["output"] in verdict_call["last_user"]

        # Total usage aggregation
        assert res["total_usage"]["prompt_tokens"] == 4000
        assert res["total_usage"]["cached_tokens"] == 2800
        assert res["total_usage"]["completion_tokens"] == 480
        assert res["total_usage"]["cache_hit_rate"] == 70.0
        assert res["total_usage"]["total_latency_ms"] >= 0

        # WS events
        ws_types = [m["type"] for m in ws.sent if m["channel"] == "agent.stream"]
        for req_ev in (
            "panel_started",
            "panel_snapshot_ready",
            "panel_member_started",
            "panel_member_delta",
            "panel_member_done",
            "panel_verdict_delta",
            "panel_done",
        ):
            assert req_ev in ws_types

        # Persistence in agent_runs + chat_messages
        runs = await sqlite.list_agent_runs(agent_id="panel_consensus", limit=5)
        assert len(runs) == 1
        assert runs[0]["run_id"] == res["run_id"]
        assert runs[0]["session_id"] == sid
        assert runs[0]["status"] == "completed"

        msgs = await sqlite.list_chat_messages(sid)
        assert len(msgs) == 2
        assert msgs[0]["role"] == "user"
        assert msgs[1]["role"] == "assistant"
        assert "中际旭创" in msgs[0]["content"]
        assert "投研主编综合裁决" in msgs[1]["content"]
    finally:
        hub.disconnect(cid)
        await router.aclose()
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_panel_market_mode_and_validation_errors(tmp_path: Path) -> None:
    sqlite, wh, router, cal, reg, builtin, hub = await _seed_market_fixture(tmp_path)
    gw = _RecordingPanelGateway()
    panel = MultiStylePanelService(
        gw,  # type: ignore[arg-type]
        reg,
        PromptBuilder(reg),
        sqlite,
        wh,
        hub,
        cal,
        builtin_provider=builtin,
    )

    try:
        # Market mode works without ts_code
        mkt_res = await panel.run_panel(
            target_type="market",
            question="今天情绪周期和主线怎么打？",
            style_agent_ids=["livermore_trend", "emotion_relay"],
        )
        assert mkt_res["status"] == "completed"
        assert mkt_res["target_type"] == "market"
        assert mkt_res["ts_code"] is None
        assert len(mkt_res["members"]) == 2
        assert len(mkt_res["snapshot_trace"]) == 7
        assert mkt_res["verdict"] is not None

        # Regression: sector rotation snapshot must reflect real daily sample counts and cumulative return
        mkt_snap = next(
            m["content"]
            for m in gw.calls[0]["messages"]
            if m.get("is_anchor") and "【已预取的共享事实数据包】" in m["content"]
        )
        assert "算力CPO(样本:5日,累计=11.2%)" in mkt_snap
        assert "AI应用(样本:3日)" in mkt_snap
        assert "样本:0" not in mkt_snap

        # 3) Fallback stock path (builtin_provider=None) and include_verdict=False
        panel_fallback = MultiStylePanelService(
            gw,  # type: ignore[arg-type]
            reg,
            PromptBuilder(reg),
            sqlite,
            wh,
            hub,
            cal,
            builtin_provider=None,
        )
        fb_res = await panel_fallback.run_panel(
            target_type="stock",
            ts_code="300308.SZ",
            style_agent_ids=["livermore_trend", "vcp_momentum"],
            include_verdict=False,
        )
        assert fb_res["status"] == "completed"
        assert fb_res["verdict"] is None
        assert len(fb_res["members"]) == 2
        assert len(fb_res["snapshot_trace"]) == 6

        # 4) Validation errors
        with pytest.raises(ValueError):
            await panel.run_panel(target_type="stock", ts_code=None)
        with pytest.raises(ValueError):
            await panel.run_panel(target_type="stock", ts_code="BAD_CODE")
        with pytest.raises(ValueError):
            await panel.run_panel(target_type="market", style_agent_ids=["livermore_trend"])
        with pytest.raises(ValueError):
            await panel.run_panel(target_type="market", style_agent_ids=[])
        with pytest.raises(ValueError):
            await panel.run_panel(
                target_type="market",
                style_agent_ids=["livermore_trend", "vcp_momentum", "emotion_relay", "market_sentiment", "sector_rotation"],
            )
        with pytest.raises(ValueError):
            await panel.run_panel(target_type="market", style_agent_ids=["livermore_trend", "nonexistent_agent"])
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()

    # HTTP validation & fail-fast LlmUnavailableError check before session user_msg write
    api_dir = tmp_path / "api_check"
    app = create_app(Settings(data_dir=api_dir, access_token=None, enable_poller=False, enable_scheduler=False))
    with TestClient(app) as client:
        sess = client.post("/api/chat/sessions", json={"title": "API校验会话"}).json()
        sid = sess["session_id"]

        assert client.post("/api/ai/panel-analysis", json={"target_type": "stock"}).status_code == 400
        assert client.post("/api/ai/panel-analysis", json={"target_type": "market", "style_agent_ids": ["livermore_trend"]}).status_code == 400
        assert client.post("/api/ai/panel-analysis", json={"target_type": "market", "style_agent_ids": ["livermore_trend", "vcp_momentum", "emotion_relay", "market_sentiment", "sector_rotation"]}).status_code == 400

        # Zero LLM configured -> HTTP 400 and NO orphaned user message written to session
        no_llm_resp = client.post(
            "/api/ai/panel-analysis",
            json={"target_type": "market", "session_id": sid},
        )
        assert no_llm_resp.status_code == 400
        assert "大模型网关" in no_llm_resp.json()["detail"]
        sess_detail = client.get(f"/api/chat/sessions/{sid}").json()
        assert sess_detail["messages"] == []


@pytest.mark.asyncio
async def test_panel_partial_member_failure_and_midflight_cancellation(tmp_path: Path) -> None:
    sqlite, wh, router, cal, reg, builtin, hub = await _seed_market_fixture(tmp_path)
    ws = _FakeWS()
    cid = await hub.connect(ws)
    await hub.handle_message(cid, {"type": "subscribe", "channel": "agent.stream"})

    try:
        # 1) Partial member failure (1 of 3 fails -> overall completed, surviving 2 + verdict noting failed member)
        fail_gw = _RecordingPanelGateway(fail_match="欧奈尔")
        panel_fail = MultiStylePanelService(
            fail_gw,  # type: ignore[arg-type]
            reg,
            PromptBuilder(reg),
            sqlite,
            wh,
            hub,
            cal,
            builtin_provider=builtin,
        )
        partial_res = await panel_fail.run_panel(
            target_type="stock",
            ts_code="300308.SZ",
            style_agent_ids=["livermore_trend", "vcp_momentum", "emotion_relay"],
            include_verdict=True,
        )
        assert partial_res["status"] == "completed"
        by_id = {m["agent_id"]: m for m in partial_res["members"]}
        assert by_id["livermore_trend"]["status"] == "completed"
        assert by_id["emotion_relay"]["status"] == "completed"
        assert by_id["vcp_momentum"]["status"] == "error"
        assert by_id["vcp_momentum"]["error"]
        assert partial_res["verdict"] is not None
        assert partial_res["verdict"]["status"] == "completed"

        verdict_prompt = fail_gw.calls[-1]["last_user"]
        assert "利弗莫尔视角" in verdict_prompt
        assert "情绪接力视角" in verdict_prompt
        assert "VCP" in verdict_prompt and "未能完成" in verdict_prompt

        # 2) Mid-Stage 2 cancellation via cancel_run(run_id) -> zero orphan tasks, status == "aborted", WS emits panel_aborted
        ws.sent.clear()
        slow_gw = _RecordingPanelGateway(slow_members=True)
        panel_cancel = MultiStylePanelService(
            slow_gw,  # type: ignore[arg-type]
            reg,
            PromptBuilder(reg),
            sqlite,
            wh,
            hub,
            cal,
            builtin_provider=builtin,
        )

        cancel_run_id = "run_panel_cancel_99"
        panel_task = asyncio.create_task(
            panel_cancel.run_panel(
                target_type="stock",
                ts_code="300308.SZ",
                style_agent_ids=["livermore_trend", "vcp_momentum", "emotion_relay"],
                run_id=cancel_run_id,
            )
        )

        # Wait until all 3 Stage 2 members have entered LLM execution
        await asyncio.wait_for(slow_gw.member_started_event.wait(), timeout=2.0)

        cancelled_cnt = panel_cancel.cancel_run(cancel_run_id)
        assert cancelled_cnt == 1

        aborted_res = await asyncio.wait_for(panel_task, timeout=2.0)
        assert aborted_res["status"] == "aborted"
        assert aborted_res["verdict"] is None
        assert len(slow_gw.child_tasks_seen) == 3
        assert all(t.done() for t in slow_gw.child_tasks_seen)

        ws_types = [m["type"] for m in ws.sent if m["channel"] == "agent.stream"]
        assert "panel_aborted" in ws_types
        assert "panel_done" not in ws_types

        # 3) REST & WS cancel cascade + HTTP happy path (100% offline via local providers/warehouse)
        app = create_app(Settings(data_dir=tmp_path / "cancel_api", access_token=None, enable_poller=False, enable_scheduler=False))
        async with app.router.lifespan_context(app):
            c = app.state.container
            # Clear external HTTP providers & point panel_service at seeded offline data so tests never hit network
            c.router.providers.clear()
            c.panel_service.tool_registry = reg
            c.panel_service.builtin_provider = builtin
            c.panel_service.warehouse = wh

            # Happy path POST /api/ai/panel-analysis
            happy_gw = _RecordingPanelGateway()
            c.panel_service.llm_gateway = happy_gw  # type: ignore[assignment]
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                http_res = await client.post(
                    "/api/ai/panel-analysis",
                    json={"target_type": "market", "style_agent_ids": ["livermore_trend", "vcp_momentum"]},
                )
                assert http_res.status_code == 200
                body = http_res.json()
                assert body["status"] == "completed"
                assert len(body["members"]) == 2
                assert body["verdict"] is not None
                assert set(body["total_usage"].keys()) == {
                    "prompt_tokens",
                    "cached_tokens",
                    "completion_tokens",
                    "cache_hit_rate",
                    "total_latency_ms",
                }

                # Active run cancelled via POST /api/agents/runs/{run_id}/cancel
                slow_gw_rest = _RecordingPanelGateway(slow_members=True)
                c.panel_service.llm_gateway = slow_gw_rest  # type: ignore[assignment]
                api_ws = _FakeWS()
                api_cid = await c.ws_hub.connect(api_ws)
                await c.ws_hub.handle_message(api_cid, {"type": "subscribe", "channel": "agent.stream"})
                try:
                    rest_task = asyncio.create_task(
                        client.post(
                            "/api/ai/panel-analysis",
                            json={"target_type": "stock", "ts_code": "300308.SZ", "run_id": "run_rest_cancel"},
                        )
                    )
                    await asyncio.wait_for(slow_gw_rest.member_started_event.wait(), timeout=2.0)

                    cancel_resp = await client.post("/api/agents/runs/run_rest_cancel/cancel")
                    assert cancel_resp.status_code == 200
                    assert cancel_resp.json()["cancelled"] == 1
                    rest_done = await asyncio.wait_for(rest_task, timeout=2.0)
                    assert rest_done.status_code == 200
                    assert rest_done.json()["status"] == "aborted"
                    assert len(slow_gw_rest.child_tasks_seen) == 3
                    assert all(t.done() for t in slow_gw_rest.child_tasks_seen)

                    # Active run cancelled via WS target="panel" and WS target="agent"
                    for target in ("panel", "agent"):
                        api_ws.sent.clear()
                        ws_gw = _RecordingPanelGateway(slow_members=True)
                        c.panel_service.llm_gateway = ws_gw  # type: ignore[assignment]
                        ws_run_id = f"run_ws_cancel_{target}"
                        ws_task = asyncio.create_task(
                            c.panel_service.run_panel(
                                target_type="stock",
                                ts_code="300308.SZ",
                                run_id=ws_run_id,
                            )
                        )
                        await asyncio.wait_for(ws_gw.member_started_event.wait(), timeout=2.0)

                        await c.ws_hub.handle_message(api_cid, {"type": "cancel", "target": target, "run_id": ws_run_id})
                        ws_done = await asyncio.wait_for(ws_task, timeout=2.0)
                        assert ws_done["status"] == "aborted"
                        assert len(ws_gw.child_tasks_seen) == 3
                        assert all(t.done() for t in ws_gw.child_tasks_seen)
                        assert any(m.get("type") == "panel_aborted" for m in api_ws.sent)
                finally:
                    c.ws_hub.disconnect(api_cid)
    finally:
        hub.disconnect(cid)
        await router.aclose()
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_panel_cancel_run_empty_and_whitespace_strings_are_noops(tmp_path: Path) -> None:
    sqlite, wh, router, cal, reg, builtin, hub = await _seed_market_fixture(tmp_path)
    ws = _FakeWS()
    cid = await hub.connect(ws)
    await hub.handle_message(cid, {"type": "subscribe", "channel": "agent.stream"})

    async def _cancel_panel(_cid: str, payload: dict) -> None:
        panel_svc.cancel_run(
            run_id=payload.get("run_id"),
            session_id=payload.get("session_id"),
        )

    hub.register_cancel_handler("panel", _cancel_panel)

    try:
        slow_gw = _RecordingPanelGateway(slow_members=True)
        panel_svc = MultiStylePanelService(
            slow_gw,  # type: ignore[arg-type]
            reg,
            PromptBuilder(reg),
            sqlite,
            wh,
            hub,
            cal,
            builtin_provider=builtin,
        )

        sess = await sqlite.create_chat_session(title="取消保护测试会话")
        run_id = "run_panel_active_guard"
        session_id = sess["session_id"]
        panel_task = asyncio.create_task(
            panel_svc.run_panel(
                target_type="stock",
                ts_code="300308.SZ",
                style_agent_ids=["livermore_trend", "vcp_momentum", "emotion_relay"],
                session_id=session_id,
                run_id=run_id,
            )
        )
        await asyncio.wait_for(slow_gw.member_started_event.wait(), timeout=2.0)

        # Empty or whitespace run_id / session_id must NOT fall back to global cancel-all
        assert panel_svc.cancel_run(run_id="") == 0
        assert panel_svc.cancel_run(run_id="   ") == 0
        assert panel_svc.cancel_run(session_id="") == 0
        assert panel_svc.cancel_run(session_id="   ") == 0
        assert panel_svc.cancel_run(run_id="", session_id=session_id) == 0
        await hub.handle_message(cid, {"type": "cancel", "target": "panel", "run_id": ""})
        await hub.handle_message(cid, {"type": "cancel", "target": "panel", "session_id": ""})
        await asyncio.sleep(0.02)
        assert not panel_task.done()
        assert not panel_svc._active_tokens[run_id].is_cancelled

        # Explicit cancel_run() with both None still cancels all active runs
        assert panel_svc.cancel_run() == 1
        aborted = await asyncio.wait_for(panel_task, timeout=2.0)
        assert aborted["status"] == "aborted"
    finally:
        hub.disconnect(cid)
        await router.aclose()
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_panel_empty_reasoning_recovery_error_fallback_and_truncated_flag(tmp_path: Path) -> None:
    sqlite, wh, router, cal, reg, builtin, hub = await _seed_market_fixture(tmp_path)
    ws = _FakeWS()
    cid = await hub.connect(ws)
    await hub.handle_message(cid, {"type": "subscribe", "channel": "agent.stream"})

    class _TruncationPanelGateway:
        def __init__(self) -> None:
            self.calls_by_role: dict[str, int] = {}

        async def resolve_candidates(self, scene: str, *, provider_id=None, model=None):
            return [({"provider_id": "mock", "name": "Mock"}, "deepseek-v4")]

        async def complete_chat(
            self,
            *,
            scene: str,
            system_prompt: str,
            messages: list[dict[str, Any]],
            tools=None,
            provider_id=None,
            model=None,
            temperature: float = 0.2,
            max_tokens=None,
            tool_choice_none: bool = False,
            on_delta=None,
            cancel_event=None,
        ) -> LlmCompletionResult:
            user_text = " ".join(str(m.get("content") or "") for m in messages)
            if "投委会终审裁决" in user_text:
                role = "verdict"
            elif "站在「关键点趋势」" in user_text:
                role = "livermore"
            elif "站在「VCP突破」" in user_text:
                role = "vcp"
            else:
                role = "relay"
            self.calls_by_role[role] = self.calls_by_role.get(role, 0) + 1
            n = self.calls_by_role[role]

            if role == "livermore":
                # 1st attempt burns tokens in reasoning with empty content -> 2nd recovery succeeds
                if n == 1:
                    return LlmCompletionResult(
                        provider_id="mock",
                        model="deepseek-v4",
                        content="",
                        reasoning="深度推演关键点...",
                        finish_reason="length",
                        truncated=True,
                        usage=LlmUsage(prompt_tokens=1000, cached_tokens=700, completion_tokens=4096, ttft_ms=80),
                    )
                txt = "### 利弗莫尔恢复作战卡\n关键点明确，轻仓试错。"
                if on_delta:
                    await on_delta("text", txt)
                return LlmCompletionResult(
                    provider_id="mock",
                    model="deepseek-v4",
                    content=txt,
                    finish_reason="stop",
                    truncated=False,
                    usage=LlmUsage(prompt_tokens=1100, cached_tokens=800, completion_tokens=160, ttft_ms=60),
                )

            if role == "vcp":
                # Both attempts return empty reasoning -> MUST mark status="error" (not silent completed)
                return LlmCompletionResult(
                    provider_id="mock",
                    model="deepseek-v4",
                    content="",
                    reasoning="思考耗尽...",
                    finish_reason="length",
                    truncated=True,
                    usage=LlmUsage(prompt_tokens=900, cached_tokens=600, completion_tokens=4096, ttft_ms=70),
                )

            if role == "relay":
                # Non-empty content but hit length limit -> completed with truncated=True
                txt = "### 情绪接力观点\n短线承接尚可，但若跌破昨收"
                if on_delta:
                    await on_delta("text", txt)
                return LlmCompletionResult(
                    provider_id="mock",
                    model="deepseek-v4",
                    content=txt,
                    finish_reason="length",
                    truncated=True,
                    usage=LlmUsage(prompt_tokens=950, cached_tokens=650, completion_tokens=4096, ttft_ms=75),
                )

            # Verdict succeeds with truncated=True to test verdict flag propagation
            vtxt = "## 主编综合裁决\n利弗莫尔与情绪接力均关注承接，VCP流派缺席。"
            if on_delta:
                await on_delta("text", vtxt)
            return LlmCompletionResult(
                provider_id="mock",
                model="deepseek-v4",
                content=vtxt,
                finish_reason="length",
                truncated=True,
                usage=LlmUsage(prompt_tokens=1500, cached_tokens=900, completion_tokens=300, ttft_ms=90),
            )

    try:
        gw = _TruncationPanelGateway()
        svc = MultiStylePanelService(
            gw,  # type: ignore[arg-type]
            reg,
            PromptBuilder(reg),
            sqlite,
            wh,
            hub,
            cal,
            builtin_provider=builtin,
        )
        res = await svc.run_panel(
            target_type="stock",
            ts_code="300308.SZ",
            style_agent_ids=["livermore_trend", "vcp_momentum", "emotion_relay"],
        )
        by_id = {m["agent_id"]: m for m in res["members"]}

        # 1) Livermore recovered cleanly via 2nd call
        assert by_id["livermore_trend"]["status"] == "completed"
        assert "恢复作战卡" in by_id["livermore_trend"]["output"]
        assert by_id["livermore_trend"]["truncated"] is False
        assert gw.calls_by_role["livermore"] == 2

        # 2) VCP stayed empty -> status="error" with clear message (never silent empty completed)
        assert by_id["vcp_momentum"]["status"] == "error"
        assert by_id["vcp_momentum"]["output"] == ""
        assert "输出上限" in by_id["vcp_momentum"]["error"]
        assert gw.calls_by_role["vcp"] == 2

        # 3) Emotion relay partial output propagates truncated=True
        assert by_id["emotion_relay"]["status"] == "completed"
        assert by_id["emotion_relay"]["truncated"] is True

        # 4) Verdict propagates truncated=True and WS panel_member_done carries truncated
        assert res["verdict"] is not None
        assert res["verdict"]["truncated"] is True
        member_done_events = [m for m in ws.sent if m.get("type") == "panel_member_done"]
        relay_ev = next(e for e in member_done_events if e["payload"]["member_agent_id"] == "emotion_relay")
        assert relay_ev["payload"]["truncated"] is True
    finally:
        hub.disconnect(cid)
        await router.aclose()
        wh.close()
        await sqlite.close()

