from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.ai.presets import PRESET_AGENT_MAP, PRESET_AGENTS, PRESET_TEMPLATE_VERSION
from app.ai.prompt_builder import PromptBuilder, RuntimeContext
from app.ai.runner import AgentRunResult
from app.ai.tools.base import ToolRegistry
from app.ai.tools.builtin_provider import BUILTIN_TOOL_NAMES, BuiltinResearchToolProvider
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.config import Settings
from app.core.crypto import SecretBox
from app.main import create_app
from app.market.aggregator import MarketAggregator
from app.market.lhb_service import LhbService
from app.market.watchlist_service import WatchlistService
from app.providers.router import DataRouter
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


@pytest.mark.asyncio
async def test_preset_schema_migration_safe_upgrade_and_custom_protection(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"

    # Build a legacy v0 SQLite agent_profiles table WITHOUT category/style_tag/preset_version/is_customized
    raw_conn = sqlite3.connect(db_path)
    try:
        raw_conn.execute(
            """
            CREATE TABLE agent_profiles (
                agent_id VARCHAR(64) PRIMARY KEY,
                name VARCHAR(128) NOT NULL,
                mention_key VARCHAR(64) NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                is_preset BOOLEAN NOT NULL DEFAULT 0,
                scene VARCHAR(64) NOT NULL DEFAULT 'master_chat',
                provider_id VARCHAR(64),
                model VARCHAR(128),
                role_prompt TEXT NOT NULL DEFAULT '',
                rubric_prompt TEXT NOT NULL DEFAULT '',
                tool_protocol_prompt TEXT NOT NULL DEFAULT '',
                falsification_prompt TEXT NOT NULL DEFAULT '',
                output_contract_prompt TEXT NOT NULL DEFAULT '',
                tools_json TEXT NOT NULL DEFAULT '[]',
                max_steps INTEGER NOT NULL DEFAULT 6,
                timeout_seconds INTEGER NOT NULL DEFAULT 120,
                temperature FLOAT NOT NULL DEFAULT 0.2,
                updated_at DATETIME
            )
            """
        )
        raw_conn.execute(
            """
            INSERT INTO agent_profiles (
                agent_id, name, mention_key, description, is_preset, scene,
                provider_id, model, role_prompt, tools_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "master",
                "旧主Agent",
                "主Agent",
                "old desc",
                1,
                "master_chat",
                "llm_custom",
                "deepseek-r1",
                "legacy master role prompt",
                '["get_market_overview"]',
            ),
        )
        raw_conn.execute(
            """
            INSERT INTO agent_profiles (
                agent_id, name, mention_key, description, is_preset, scene,
                provider_id, model, role_prompt, tools_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "chief_editor",
                "旧主编",
                "投研主编",
                "old editor desc",
                1,
                "stock_deep_research",
                None,
                None,
                "legacy editor prompt",
                '["get_market_overview"]',
            ),
        )
        raw_conn.execute(
            """
            INSERT INTO agent_profiles (
                agent_id, name, mention_key, description, is_preset, scene,
                provider_id, model, role_prompt, tools_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "my_custom",
                "自建策略手",
                "自建",
                "user custom",
                0,
                "stock_deep_research",
                "llm_custom",
                "gpt-4o",
                "user own custom prompt",
                '["get_stock_short_term_snapshot"]',
            ),
        )
        raw_conn.commit()
    finally:
        raw_conn.close()

    sqlite = SQLiteStore(db_path, SecretBox("migration-secret"))
    try:
        # init_db() must add missing columns idempotently via PRAGMA table_info + ALTER TABLE
        await sqlite.init_db()
        await sqlite.init_db()

        check_conn = sqlite3.connect(db_path)
        try:
            cols = {row[1] for row in check_conn.execute("PRAGMA table_info(agent_profiles)").fetchall()}
        finally:
            check_conn.close()
        assert {"category", "style_tag", "preset_version", "is_customized"}.issubset(cols)

        await sqlite.seed_preset_agents(PRESET_AGENTS)
        agents = await sqlite.list_agents()
        by_id = {a["agent_id"]: a for a in agents}

        assert len(agents) == 11  # 10 presets + 1 custom
        for expected_id in PRESET_AGENT_MAP:
            assert expected_id in by_id

        # Legacy uncustomized master & chief_editor upgraded to v2 while preserving provider_id/model
        master = by_id["master"]
        assert master["preset_version"] == PRESET_TEMPLATE_VERSION == 2
        assert master["category"] == "master"
        assert master["style_tag"] == "总管统筹"
        assert master["is_customized"] is False
        assert master["has_preset_update"] is False
        assert master["role_prompt"] == PRESET_AGENT_MAP["master"]["role_prompt"]
        assert master["provider_id"] == "llm_custom"
        assert master["model"] == "deepseek-r1"

        editor = by_id["chief_editor"]
        assert editor["preset_version"] == 2
        assert "search_market_news" in editor["tools"]

        # Custom user agent untouched
        custom = by_id["my_custom"]
        assert custom["is_preset"] is False
        assert custom["category"] == "custom"
        assert custom["role_prompt"] == "user own custom prompt"
        assert custom["provider_id"] == "llm_custom"
        assert custom["model"] == "gpt-4o"

        # Editing a preset marks is_customized=True and preserves category/style_tag
        edited = await sqlite.upsert_agent(
            {
                "agent_id": "livermore_trend",
                "name": "我的利弗莫尔",
                "role_prompt": "用户手动微调的利弗莫尔提示词",
                "provider_id": "llm_custom",
                "model": "claude-sonnet",
            }
        )
        assert edited["is_customized"] is True
        assert edited["category"] == "trading_style"
        assert edited["style_tag"] == "关键点趋势"

        # Simulate stale preset_version=1 in DB and re-run seed_preset_agents
        upd_conn = sqlite3.connect(db_path)
        try:
            upd_conn.execute("UPDATE agent_profiles SET preset_version = 1 WHERE agent_id = 'livermore_trend'")
            upd_conn.commit()
        finally:
            upd_conn.close()

        await sqlite.seed_preset_agents(PRESET_AGENTS)
        protected = await sqlite.get_agent("livermore_trend")
        assert protected is not None
        assert protected["role_prompt"] == "用户手动微调的利弗莫尔提示词"
        assert protected["is_customized"] is True
        assert protected["has_preset_update"] is True
        assert protected["provider_id"] == "llm_custom"
        assert protected["model"] == "claude-sonnet"

        # sync_preset_agents(overwrite_customized=False) skips customized rows
        sync_safe = await sqlite.sync_preset_agents(PRESET_AGENTS, overwrite_customized=False)
        assert sync_safe["skipped_customized"] == 1
        assert sync_safe["updated"] == 0
        assert sync_safe["inserted"] == 0
        still_custom = await sqlite.get_agent("livermore_trend")
        assert still_custom is not None
        assert still_custom["role_prompt"] == "用户手动微调的利弗莫尔提示词"

        # reset_preset_agent restores official template while preserving provider_id/model
        reset_res = await sqlite.reset_preset_agent("livermore_trend", PRESET_AGENT_MAP["livermore_trend"])
        assert reset_res is not None
        assert reset_res["role_prompt"] == PRESET_AGENT_MAP["livermore_trend"]["role_prompt"]
        assert reset_res["is_customized"] is False
        assert reset_res["has_preset_update"] is False
        assert reset_res["preset_version"] == 2
        assert reset_res["provider_id"] == "llm_custom"
        assert reset_res["model"] == "claude-sonnet"

        # sync_preset_agents(overwrite_customized=True) overwrites customized presets while preserving model binding
        await sqlite.upsert_agent(
            {
                "agent_id": "vcp_momentum",
                "name": "自定义VCP",
                "role_prompt": "用户魔改VCP",
                "provider_id": "llm_custom",
                "model": "qwen-max",
            }
        )
        sync_force = await sqlite.sync_preset_agents(PRESET_AGENTS, overwrite_customized=True)
        assert sync_force["updated"] == 1
        assert sync_force["skipped_customized"] == 0
        restored_vcp = await sqlite.get_agent("vcp_momentum")
        assert restored_vcp is not None
        assert restored_vcp["role_prompt"] == PRESET_AGENT_MAP["vcp_momentum"]["role_prompt"]
        assert restored_vcp["is_customized"] is False
        assert restored_vcp["has_preset_update"] is False
        assert restored_vcp["provider_id"] == "llm_custom"
        assert restored_vcp["model"] == "qwen-max"
    finally:
        await sqlite.close()


@pytest.mark.asyncio
async def test_all_10_presets_reference_only_valid_tools_and_stable_prompt_cache(tmp_path: Path) -> None:
    assert PRESET_TEMPLATE_VERSION == 2
    assert len(PRESET_AGENTS) == 10
    assert len(PRESET_AGENT_MAP) == 10

    categories: dict[str, list[str]] = {}
    for p in PRESET_AGENTS:
        categories.setdefault(p["category"], []).append(p["agent_id"])

    assert categories.get("master") == ["master"]
    assert set(categories.get("trading_style", [])) == {"livermore_trend", "vcp_momentum", "emotion_relay"}
    assert set(categories.get("specialist", [])) == {
        "market_sentiment",
        "sector_rotation",
        "lhb_hot_money",
        "stock_technical",
        "fundamental_strategy",
        "chief_editor",
    }

    valid_tools = set(BUILTIN_TOOL_NAMES)
    assert len(valid_tools) == 25

    for p in PRESET_AGENTS:
        assert p["tools"], f"{p['agent_id']} has empty tools"
        unknown = [t for t in p["tools"] if t not in valid_tools]
        assert not unknown, f"{p['agent_id']} references unknown tools: {unknown}"
        assert len(p["tools"]) == len(set(p["tools"])), f"{p['agent_id']} has duplicate tools"
        assert p.get("preset_version") == 2
        assert p.get("style_tag")
        assert p.get("mention_key")

    assert "search_market_news" in PRESET_AGENT_MAP["vcp_momentum"]["tools"]
    assert "search_market_news" in PRESET_AGENT_MAP["chief_editor"]["tools"]
    assert PRESET_AGENT_MAP["master"]["max_steps"] == 6
    for aid in ("livermore_trend", "vcp_momentum", "emotion_relay"):
        assert PRESET_AGENT_MAP[aid]["max_steps"] == 5

    # Battle Card & anti-fluff checks on trade-oriented presets
    for aid in ("master", "livermore_trend", "vcp_momentum", "emotion_relay", "stock_technical", "chief_editor"):
        combined = "\n".join(
            [
                PRESET_AGENT_MAP[aid]["role_prompt"],
                PRESET_AGENT_MAP[aid]["rubric_prompt"],
                PRESET_AGENT_MAP[aid]["tool_protocol_prompt"],
                PRESET_AGENT_MAP[aid]["falsification_prompt"],
                PRESET_AGENT_MAP[aid]["output_contract_prompt"],
            ]
        )
        assert "短线作战卡" in combined
        assert "观望回避" in combined
        assert "硬性止损" in combined
        assert "2R" in combined and "3R" in combined
        assert "一票否决" in combined
        assert "get_stock_short_term_snapshot" in combined

    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("cache-secret"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    router = DataRouter({}, sqlite)
    cal = TradingCalendar()
    try:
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
        builder = PromptBuilder(reg)

        for p in PRESET_AGENTS:
            sp1 = PromptBuilder.build_static_system_prompt(p)
            sp2 = PromptBuilder.build_static_system_prompt(p)
            assert sp1 == sp2 and len(sp1) > 150
            assert re.search(r"\d{4}-\d{2}-\d{2}", sp1) is None
            assert re.search(r"\d{2}:\d{2}:\d{2}", sp1) is None

            built_a = builder.build(
                agent=p,
                history=[],
                user_input="评估中际旭创短线买点",
                runtime_ctx=RuntimeContext(
                    current_dt=datetime(2026, 12, 15, 10, 5, tzinfo=SHANGHAI_TZ),
                    market_session="INTRADAY",
                    page_title="Agent工作室",
                    active_stock_code="300308.SZ",
                    active_stock_name="中际旭创",
                ),
            )
            built_b = builder.build(
                agent=p,
                history=[],
                user_input="评估海光信息短线买点",
                runtime_ctx=RuntimeContext(
                    current_dt=datetime(2026, 12, 16, 14, 35, tzinfo=SHANGHAI_TZ),
                    market_session="INTRADAY",
                    page_title="个股详情",
                    active_stock_code="688041.SH",
                    active_stock_name="海光信息",
                ),
            )
            assert built_a.system_prompt == built_b.system_prompt
            assert built_a.tools == built_b.tools
            tool_names = [t["function"]["name"] for t in built_a.tools]
            assert tool_names == sorted(p["tools"])
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()


def test_api_preset_reset_sync_and_single_style_overrides(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path,
            access_token=None,
            enable_poller=False,
            enable_scheduler=False,
        )
    )
    with TestClient(app) as client:
        # 1. All 10 presets seeded with new metadata
        agents_resp = client.get("/api/agents")
        assert agents_resp.status_code == 200
        items = agents_resp.json()["items"]
        assert len(items) == 10
        by_id = {a["agent_id"]: a for a in items}
        assert by_id["livermore_trend"]["category"] == "trading_style"
        assert by_id["livermore_trend"]["style_tag"] == "关键点趋势"
        assert by_id["livermore_trend"]["preset_version"] == 2
        assert by_id["livermore_trend"]["is_customized"] is False
        assert by_id["livermore_trend"]["has_preset_update"] is False

        # 2. Customize livermore_trend via PUT /api/agents/{id}, verify sync-presets protects it
        put_resp = client.put(
            "/api/agents/livermore_trend",
            json={
                "name": "我的利弗莫尔",
                "role_prompt": "API自定义利弗莫尔",
                "provider_id": "llm_custom",
                "model": "deepseek-chat",
                "tools": by_id["livermore_trend"]["tools"],
            },
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["is_customized"] is True
        assert put_resp.json()["category"] == "trading_style"

        sync_no_body = client.post("/api/agents/sync-presets")
        assert sync_no_body.status_code == 200
        assert sync_no_body.json()["skipped_customized"] == 1
        assert sync_no_body.json()["updated"] == 0

        sync_explicit_false = client.post("/api/agents/sync-presets", json={"overwrite_customized": False})
        assert sync_explicit_false.status_code == 200
        assert sync_explicit_false.json()["skipped_customized"] == 1
        assert sync_explicit_false.json()["updated"] == 0

        # Custom agent cannot be reset as a preset and defaults to category="custom"
        custom_created = client.post(
            "/api/agents",
            json={"name": "测试自定义Agent", "role_prompt": "custom", "tools": ["get_market_overview"]},
        )
        assert custom_created.status_code == 200
        custom_id = custom_created.json()["agent_id"]
        assert custom_created.json()["category"] == "custom"
        assert custom_created.json()["is_preset"] is False
        assert custom_created.json()["has_preset_update"] is False
        assert client.post(f"/api/agents/{custom_id}/reset-preset").status_code == 404

        # 3. Reset single preset via POST /api/agents/{id}/reset-preset
        reset_resp = client.post("/api/agents/livermore_trend/reset-preset")
        assert reset_resp.status_code == 200
        reset_data = reset_resp.json()
        assert reset_data["role_prompt"] == PRESET_AGENT_MAP["livermore_trend"]["role_prompt"]
        assert reset_data["is_customized"] is False
        assert reset_data["provider_id"] == "llm_custom"
        assert reset_data["model"] == "deepseek-chat"

        assert client.post("/api/agents/non_existent_preset/reset-preset").status_code == 404

        # 4. Sync with overwrite_customized=True restores customized presets
        client.put(
            "/api/agents/vcp_momentum",
            json={
                "name": "我的VCP",
                "role_prompt": "API自定义VCP",
                "tools": by_id["vcp_momentum"]["tools"],
            },
        )
        sync_force = client.post("/api/agents/sync-presets", json={"overwrite_customized": True})
        assert sync_force.status_code == 200
        assert sync_force.json()["updated"] == 1
        assert sync_force.json()["skipped_customized"] == 0

        # 5. PATCH /api/chat/sessions/{session_id} supports title, agent_id, or both
        sess = client.post("/api/chat/sessions", json={"title": "初始会话"}).json()
        sid = sess["session_id"]

        assert client.patch(f"/api/chat/sessions/{sid}", json={}).status_code == 400
        assert client.patch(f"/api/chat/sessions/{sid}", json={"title": "   "}).status_code == 400
        assert client.patch(f"/api/chat/sessions/{sid}", json={"agent_id": "unknown_style"}).status_code == 404
        assert client.patch("/api/chat/sessions/sess_missing", json={"agent_id": "livermore_trend"}).status_code == 404

        p1 = client.patch(f"/api/chat/sessions/{sid}", json={"agent_id": "livermore_trend"})
        assert p1.status_code == 200
        assert p1.json()["agent_id"] == "livermore_trend"
        assert p1.json()["title"] == "初始会话"

        p2 = client.patch(
            f"/api/chat/sessions/{sid}",
            json={"title": "VCP专项复盘", "agent_id": "vcp_momentum"},
        )
        assert p2.status_code == 200
        assert p2.json()["agent_id"] == "vcp_momentum"
        assert p2.json()["title"] == "VCP专项复盘"

        # 6. Unknown agent_id on stock-report and market-analysis returns 404
        assert client.post("/api/ai/stock-report/300308.SZ", json={"agent_id": "unknown_agent"}).status_code == 404
        assert client.post("/api/ai/market-analysis", json={"agent_id": "unknown_agent"}).status_code == 404

        # 7. Single-style overrides in ChatService & REST endpoints route to requested agent_id
        container = app.state.container
        recorded_calls: list[dict] = []

        async def _fake_runner_run(*, agent, user_input, runtime_ctx=None, run_id=None, **kwargs):
            recorded_calls.append(
                {
                    "agent_id": agent["agent_id"],
                    "user_input": user_input,
                    "active_stock_code": runtime_ctx.active_stock_code if runtime_ctx else None,
                }
            )
            return AgentRunResult(
                run_id=run_id or "run_stub",
                agent_id=agent["agent_id"],
                status="completed",
                output=f"stub:{agent['agent_id']}",
                steps_used=1,
            )

        container.chat_service.runner = SimpleNamespace(run=_fake_runner_run)

        sr_resp = client.post(
            "/api/ai/stock-report/300308.SZ",
            json={"mode": "full", "agent_id": "livermore_trend"},
        )
        assert sr_resp.status_code == 200
        assert sr_resp.json()["output"] == "stub:livermore_trend"
        assert recorded_calls[-1]["agent_id"] == "livermore_trend"
        assert recorded_calls[-1]["active_stock_code"] == "300308.SZ"

        ma_resp = client.post(
            "/api/ai/market-analysis",
            json={"focus": "连板高度", "agent_id": "emotion_relay"},
        )
        assert ma_resp.status_code == 200
        assert ma_resp.json()["output"] == "stub:emotion_relay"
        assert recorded_calls[-1]["agent_id"] == "emotion_relay"

        # Default behavior preserved when agent_id omitted
        sr_default = client.post("/api/ai/stock-report/300308.SZ", json={"mode": "full"})
        assert sr_default.status_code == 200
        assert sr_default.json()["agent_id"] == "chief_editor"
        assert sr_default.json()["output"] == "stub:chief_editor"

        sr_fin = client.post("/api/ai/stock-report/300308.SZ", json={"mode": "financial"})
        assert sr_fin.status_code == 200
        assert sr_fin.json()["agent_id"] == "fundamental_strategy"

        sr_news = client.post("/api/ai/stock-report/300308.SZ", json={"mode": "news"})
        assert sr_news.status_code == 200
        assert sr_news.json()["agent_id"] == "fundamental_strategy"

        ma_default = client.post("/api/ai/market-analysis", json={"focus": ""})
        assert ma_default.status_code == 200
        assert ma_default.json()["agent_id"] == "market_sentiment"
        assert ma_default.json()["output"] == "stub:market_sentiment"
