from datetime import datetime

import pytest

from app.ai.context_manager import ContextManager
from app.ai.presets import PRESET_AGENTS
from app.ai.prompt_builder import PromptBuilder, RuntimeContext
from app.ai.tools.base import ToolRegistry
from app.ai.tools.builtin_provider import BuiltinResearchToolProvider
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.market.aggregator import MarketAggregator
from app.market.lhb_service import LhbService
from app.market.watchlist_service import WatchlistService
from app.providers.router import DataRouter
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


@pytest.mark.asyncio
async def test_prompt_layer1_byte_stability_and_hysteresis_compaction(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("prompt-secret-key"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()

    try:
        await sqlite.seed_preset_agents(PRESET_AGENTS)
        agents = await sqlite.list_agents()
        assert len(agents) == 10  # master + 3 classic trading styles + 6 specialist A-share agents

        router = DataRouter({}, sqlite)
        cal = TradingCalendar()
        reg = ToolRegistry()
        reg.register_provider(
            BuiltinResearchToolProvider(
                MarketAggregator(router, wh, cal),
                LhbService(router, wh, sqlite, cal),
                WatchlistService(sqlite, router, wh),
                router,
                wh,
            )
        )

        master = next(a for a in agents if a["agent_id"] == "master")
        builder = PromptBuilder(reg)

        # Review Focus #1a: Layer 1 static system prompt & tool schemas stay byte-identical across different timestamps & stocks
        p1 = builder.build(
            agent=master,
            history=[{"role": "user", "content": "先看大盘"}, {"role": "assistant", "content": "今日震荡走强"}],
            user_input="看看中际旭创",
            runtime_ctx=RuntimeContext(
                current_dt=datetime(2026, 12, 11, 10, 15, tzinfo=SHANGHAI_TZ),
                market_session="INTRADAY",
                page_title="大盘概览",
                active_stock_code="300308.SZ",
                active_stock_name="中际旭创",
            ),
        )
        p2 = builder.build(
            agent=master,
            history=[{"role": "user", "content": "先看大盘"}, {"role": "assistant", "content": "今日震荡走强"}],
            user_input="看看海光信息",
            runtime_ctx=RuntimeContext(
                current_dt=datetime(2026, 12, 11, 14, 42, tzinfo=SHANGHAI_TZ),
                market_session="INTRADAY",
                page_title="股票列表",
                active_stock_code="688041.SH",
                active_stock_name="海光信息",
            ),
        )
        assert p1.system_prompt == p2.system_prompt
        assert p1.tools == p2.tools
        assert "2026-12-11" not in p1.system_prompt
        assert "300308.SZ" not in p1.system_prompt
        assert "300308.SZ" in p1.messages[-1]["content"]
        assert "688041.SH" in p2.messages[-1]["content"]
        # Append-only check: earlier history messages are untouched
        assert p1.messages[:-1] == p2.messages[:-1]

        # Review Focus #1b: Tool artifact offloading & dual-watermark hysteresis compaction
        sess = await sqlite.create_chat_session(title="算力CPO长对话", agent_id="master")
        ctx_mgr = ContextManager(sqlite, high_watermark_tokens=600, low_watermark_tokens=200)

        artifact_id = await ctx_mgr.offload_tool_output(
            session_id=sess["session_id"],
            tool_name="get_stock_financials",
            raw_payload={"ts_code": "300308.SZ", "revenue": 189.4e8, "quarters": list(range(100))},
        )
        assert artifact_id.startswith("art_")

        # Add 8 long turns exceeding high_watermark_tokens=600
        for i in range(8):
            await sqlite.append_chat_message(
                session_id=sess["session_id"],
                role="user",
                content=f"第{i+1}轮分析：请关注 300308.SZ 中际旭创与 688041.SH 海光信息的营收增速与量价结构。" + ("详情" * 35),
            )
            await sqlite.append_chat_message(
                session_id=sess["session_id"],
                role="assistant",
                content=f"第{i+1}轮结论：300308.SZ 处于多头趋势，需防范跌破20日线证伪风险。" + ("证据" * 35),
                tool_trace=[{"tool_name": "get_stock_financials", "summary_line": "300308.SZ 营收189.4亿+114%", "artifact_id": artifact_id}],
            )

        report = await ctx_mgr.maybe_compact(sess["session_id"], llm_gateway=None)
        assert report["compacted"] is True
        assert report["tokens_after"] < report["tokens_before"]

        updated_sess = await sqlite.get_chat_session(sess["session_id"])
        anchor = updated_sess["compaction_anchor"]
        assert "①" in anchor and "②" in anchor and "③" in anchor and "④" in anchor and "⑤" in anchor
        assert "300308.SZ" in anchor

        # Verify subsequent build injects anchor cleanly as Layer 2 with is_anchor=True
        active_msgs = await sqlite.list_chat_messages(sess["session_id"], active_only=True)
        built_after = builder.build(
            agent=master,
            history=active_msgs,
            compaction_anchor=anchor,
            user_input="继续跟踪下一步买点",
            runtime_ctx=RuntimeContext(current_dt=datetime(2026, 12, 11, 14, 50, tzinfo=SHANGHAI_TZ), market_session="INTRADAY"),
        )
        assert built_after.messages[0].get("is_anchor") is True
        assert "①" in built_after.messages[0]["content"]
    finally:
        wh.close()
        await sqlite.close()
