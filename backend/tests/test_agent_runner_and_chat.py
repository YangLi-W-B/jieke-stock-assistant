import asyncio

import pytest
from fastapi.testclient import TestClient

from app.ai.context_manager import ContextManager
from app.ai.llm_gateway import LlmCompletionResult, LlmUsage
from app.ai.presets import PRESET_AGENTS
from app.ai.prompt_builder import PromptBuilder
from app.ai.runner import AgentRunner, CancellationToken
from app.ai.tools.base import BaseToolProvider, ToolRegistry, ToolResult, ToolSpec
from app.core.calendar import TradingCalendar
from app.core.config import Settings
from app.core.crypto import SecretBox
from app.main import create_app
from app.storage.sqlite import SQLiteStore
from app.ws.hub import WebSocketHub


class _CountingToolProvider(BaseToolProvider):
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def get_specs(self) -> list[ToolSpec]:
        return [
            ToolSpec("tool_a", "test", "A", "tool a", {"type": "object", "properties": {"code": {"type": "string"}}}),
            ToolSpec("tool_b", "test", "B", "tool b", {"type": "object", "properties": {"code": {"type": "string"}}}),
        ]

    async def call_tool(self, name: str, arguments: dict) -> ToolResult:
        self.calls.append((name, dict(arguments)))
        await asyncio.sleep(0.01)
        return ToolResult(
            tool_name=name,
            data={"ok": True, "tool": name, "args": arguments},
            as_of="2026-12-11T10:30:00+08:00",
            source_provider="mock",
            is_degraded=False,
            summary_line=f"{name} 完成",
        )


class _ScriptedGateway:
    def __init__(self, script: list[LlmCompletionResult], *, slow_cancel: bool = False) -> None:
        self._script = list(script)
        self._idx = 0
        self.received_tools_per_call: list[list[dict] | None] = []
        self.received_tool_choice_none: list[bool] = []
        self._slow_cancel = slow_cancel

    async def complete_chat(
        self,
        *,
        scene,
        system_prompt,
        messages,
        tools=None,
        provider_id=None,
        model=None,
        temperature=0.2,
        max_tokens=2048,
        tool_choice_none=False,
        on_delta=None,
        cancel_event=None,
    ) -> LlmCompletionResult:
        self.received_tools_per_call.append(tools)
        self.received_tool_choice_none.append(bool(tool_choice_none))
        if self._slow_cancel:
            for _ in range(30):
                if cancel_event and cancel_event.is_set():
                    raise asyncio.CancelledError("aborted by user")
                await asyncio.sleep(0.01)
        res = self._script[min(self._idx, len(self._script) - 1)]
        self._idx += 1
        if on_delta and res.content:
            await on_delta("text", res.content)
        return res


@pytest.mark.asyncio
async def test_agent_runner_parallel_tools_dedup_finalize_and_cancel(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("runner-secret-key"))
    await sqlite.init_db()
    await sqlite.seed_preset_agents(PRESET_AGENTS)
    hub = WebSocketHub()

    try:
        provider = _CountingToolProvider()
        reg = ToolRegistry()
        reg.register_provider(provider)
        builder = PromptBuilder(reg)
        ctx_mgr = ContextManager(sqlite)

        agent = {
            "agent_id": "test_agent",
            "name": "测试Agent",
            "scene": "master_chat",
            "role_prompt": "Test role",
            "tools": ["tool_a", "tool_b"],
            "max_steps": 2,
            "timeout_seconds": 30,
            "temperature": 0.1,
        }

        # Step 1: parallel call (tool_a + tool_b)
        # Step 2: duplicate call to tool_a with identical args (must be intercepted by Duplicate Call Guard!)
        # Finalize step (tools=None): produces grounded final synthesis
        gw = _ScriptedGateway([
            LlmCompletionResult(
                provider_id="mock", model="m1", content="",
                tool_calls=[
                    {"id": "c1", "name": "tool_a", "arguments": {"code": "300308.SZ"}},
                    {"id": "c2", "name": "tool_b", "arguments": {"code": "300308.SZ"}},
                ],
                usage=LlmUsage(prompt_tokens=300, cached_tokens=200, completion_tokens=30, ttft_ms=50),
            ),
            LlmCompletionResult(
                provider_id="mock", model="m1", content="",
                tool_calls=[
                    {"id": "c3", "name": "tool_a", "arguments": {"code": "300308.SZ"}},
                ],
                usage=LlmUsage(prompt_tokens=500, cached_tokens=380, completion_tokens=20, ttft_ms=45),
            ),
            LlmCompletionResult(
                provider_id="mock", model="m1", content="基于已查实数据收敛结论：存在证伪风险线。",
                tool_calls=[],
                usage=LlmUsage(prompt_tokens=620, cached_tokens=480, completion_tokens=40, ttft_ms=40),
            ),
        ])

        runner = AgentRunner(gw, reg, builder, ctx_mgr, sqlite, hub, TradingCalendar())  # type: ignore[arg-type]
        result = await runner.run(agent=agent, user_input="分析300308.SZ")

        assert result.status == "completed"
        assert "收敛结论" in result.output
        # tool_a was only executed ONCE despite being called twice with same args
        assert len(provider.calls) == 2
        assert any(t.get("duplicate_blocked") for t in result.tool_trace)
        # Finalize step disabled tool calling cleanly
        assert gw.received_tool_choice_none[-1] is True

        # Review Focus #2: CancellationToken aborts in-flight run cleanly
        slow_gw = _ScriptedGateway([], slow_cancel=True)
        slow_runner = AgentRunner(slow_gw, reg, builder, ctx_mgr, sqlite, hub, TradingCalendar())  # type: ignore[arg-type]
        token = CancellationToken()

        async def _trigger_cancel() -> None:
            await asyncio.sleep(0.05)
            token.cancel()

        cancel_task = asyncio.create_task(_trigger_cancel())
        aborted_res = await slow_runner.run(agent=agent, user_input="取消测试", cancel_token=token)
        await cancel_task
        assert aborted_res.status == "aborted"
    finally:
        await sqlite.close()


def test_chat_and_ai_api_zero_llm_graceful_response(tmp_path) -> None:
    # Review Focus #3: zero LLM providers must return clean 400 guidance, never 500
    app = create_app(Settings(data_dir=tmp_path, access_token=None, enable_poller=False))
    with TestClient(app) as client:
        agents = client.get("/api/agents").json()
        assert len(agents["items"]) == 10

        tools = client.get("/api/agents/tools").json()
        assert len(tools["items"]) == 25

        sess = client.post("/api/chat/sessions", json={"title": "测试会话"}).json()
        assert sess["session_id"].startswith("sess_")

        resp = client.post(
            f"/api/chat/sessions/{sess['session_id']}/messages",
            json={"content": "今日大盘怎么看？"},
        )
        assert resp.status_code == 400
        assert "大模型网关" in resp.json()["detail"]

        # Verify no orphaned user message left in session history on LLM failure
        sess_detail = client.get(f"/api/chat/sessions/{sess['session_id']}").json()
        assert sess_detail["messages"] == []

        m_resp = client.post("/api/ai/market-analysis", json={})
        assert m_resp.status_code == 400


@pytest.mark.asyncio
async def test_agent_runner_empty_reasoning_recovery_and_canonical_arg_dedup(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("runner-secret-key"))
    await sqlite.init_db()
    hub = WebSocketHub()

    class _DefaultedToolProvider(BaseToolProvider):
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def get_specs(self) -> list[ToolSpec]:
            return [
                ToolSpec(
                    "get_sector_rotation",
                    "test",
                    "板块轮动",
                    "轮动",
                    {
                        "type": "object",
                        "properties": {
                            "sector_type": {"type": "string", "default": "CONCEPT"},
                            "days": {"type": "integer", "default": 5},
                        },
                    },
                )
            ]

        async def call_tool(self, name: str, arguments: dict) -> ToolResult:
            self.calls.append(dict(arguments))
            return ToolResult(
                tool_name=name,
                data={"dates": ["2026-12-14"]},
                as_of="2026-12-14",
                source_provider="mock",
                summary_line="ok",
            )

    try:
        provider = _DefaultedToolProvider()
        reg = ToolRegistry()
        reg.register_provider(provider)
        builder = PromptBuilder(reg)
        ctx_mgr = ContextManager(sqlite)
        agent = {
            "agent_id": "livermore_trend",
            "name": "利弗莫尔",
            "scene": "stock_deep_research",
            "role_prompt": "Test",
            "tools": ["get_sector_rotation"],
            "max_steps": 4,
            "timeout_seconds": 30,
            "temperature": 0.1,
        }

        # Step 1 calls get_sector_rotation({}) and get_sector_rotation({"sector_type": "concept", "days": 5}) -> deduped!
        # Step 2 burns tokens inside reasoning_content with empty content + truncated=True -> triggers concise recovery!
        gw = _ScriptedGateway([
            LlmCompletionResult(
                provider_id="mock",
                model="deepseek-v4",
                content="",
                tool_calls=[
                    {"id": "c1", "name": "get_sector_rotation", "arguments": {}},
                    {"id": "c2", "name": "get_sector_rotation", "arguments": {"sector_type": "concept", "days": 5}},
                ],
                usage=LlmUsage(prompt_tokens=200, completion_tokens=30, ttft_ms=20),
            ),
            LlmCompletionResult(
                provider_id="mock",
                model="deepseek-v4",
                content="",
                reasoning="长篇思考过程把预算耗尽了...",
                tool_calls=[],
                finish_reason="length",
                truncated=True,
                usage=LlmUsage(prompt_tokens=400, completion_tokens=4096, ttft_ms=50),
            ),
            LlmCompletionResult(
                provider_id="mock",
                model="deepseek-v4",
                content="### 恢复后的短线作战卡\n关键点：450.00，止损：420.00。",
                tool_calls=[],
                finish_reason="stop",
                truncated=False,
                usage=LlmUsage(prompt_tokens=450, completion_tokens=180, ttft_ms=35),
            ),
        ])

        runner = AgentRunner(gw, reg, builder, ctx_mgr, sqlite, hub, TradingCalendar())  # type: ignore[arg-type]
        res = await runner.run(agent=agent, user_input="分析主线轮动")
        assert res.status == "completed"
        assert "恢复后的短线作战卡" in res.output
        assert res.truncated is False
        assert len(provider.calls) == 1
        assert any(t.get("duplicate_blocked") for t in res.tool_trace)
        assert gw.received_tool_choice_none[-1] is True

        # When even recovery returns empty content, status MUST become "error" (never silent completed + "")
        empty_gw = _ScriptedGateway([
            LlmCompletionResult(
                provider_id="mock",
                model="deepseek-v4",
                content="",
                reasoning="仍在思考...",
                finish_reason="length",
                truncated=True,
                usage=LlmUsage(prompt_tokens=300, completion_tokens=4096, ttft_ms=40),
            ),
            LlmCompletionResult(
                provider_id="mock",
                model="deepseek-v4",
                content="",
                reasoning="再次耗尽...",
                finish_reason="length",
                truncated=True,
                usage=LlmUsage(prompt_tokens=350, completion_tokens=4096, ttft_ms=40),
            ),
        ])
        empty_runner = AgentRunner(empty_gw, reg, builder, ctx_mgr, sqlite, hub, TradingCalendar())  # type: ignore[arg-type]
        err_res = await empty_runner.run(agent=agent, user_input="再次测试空输出")
        assert err_res.status == "error"
        assert err_res.output == ""
        assert "输出上限" in err_res.error
    finally:
        await sqlite.close()
