import json

import httpx
import pytest
import respx

from app.ai.llm_gateway import LlmGateway, LlmUnavailableError
from app.core.crypto import SecretBox
from app.storage.sqlite import SQLiteStore


@pytest.mark.asyncio
@respx.mock
async def test_llm_gateway_openai_stream_cache_anthropic_breakpoints_and_failover(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("llm-secret-key"))
    await sqlite.init_db()

    try:
        # 1. Encrypted API key masking on read
        p_primary = await sqlite.upsert_llm_provider(
            provider_id="deepseek-main",
            name="DeepSeek 主力",
            protocol="openai_compatible",
            base_url="https://api.deepseek.com/v1",
            api_key="sk-deepseek-secret-4321",
            models=["deepseek-chat"],
            default_model="deepseek-chat",
            supports_tools=True,
            supports_prompt_cache=True,
            enabled=True,
            priority=1,
        )
        assert "sk-deepseek-secret-4321" not in str(p_primary)
        assert p_primary["api_key_masked"].endswith("4321")

        await sqlite.upsert_llm_provider(
            provider_id="claude-pro",
            name="Claude 深度分析",
            protocol="anthropic",
            base_url="https://api.anthropic.com",
            api_key="sk-ant-secret-9876",
            models=["claude-3-7-sonnet-latest"],
            default_model="claude-3-7-sonnet-latest",
            supports_tools=True,
            supports_prompt_cache=True,
            enabled=True,
            priority=2,
        )
        await sqlite.set_llm_scene_route("master_chat", ["deepseek-main", "claude-pro"])

        # 2. Mock OpenAI/DeepSeek SSE stream with streamed tool call + cached_tokens
        def _sse(obj: dict) -> str:
            return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

        sse_lines = [
            _sse({"choices": [{"delta": {"content": "算力板块"}}]}),
            _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "get_market_overview", "arguments": '{"x":'}}]}}]}),
            _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "1}"}}]}}]}),
            _sse({"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_cache_hit_tokens": 820}}),
            "data: [DONE]\n\n",
        ]
        respx.post("https://api.deepseek.com/v1/chat/completions").mock(
            return_value=httpx.Response(200, content="".join(sse_lines).encode("utf-8"), headers={"content-type": "text/event-stream"})
        )

        gw = LlmGateway(sqlite)
        result = await gw.complete_chat(
            scene="master_chat",
            system_prompt="Static A-share research system prompt.",
            messages=[{"role": "user", "content": "今日大盘如何？"}],
            tools=[{"type": "function", "function": {"name": "get_market_overview", "description": "m", "parameters": {"type": "object", "properties": {}}}}],
        )
        assert result.provider_id == "deepseek-main"
        assert result.content == "算力板块"
        assert len(result.tool_calls) == 1
        assert result.tool_calls[0]["name"] == "get_market_overview"
        assert result.tool_calls[0]["arguments"] == {"x": 1}
        assert result.usage.cached_tokens == 820
        assert result.usage.cache_hit_rate == pytest.approx(82.0)

        # 3. Primary fails with HTTP 429 -> seamless failover to Anthropic + verify <= 4 cache_control breakpoints
        captured_anthropic_body: dict = {}

        def _anthropic_handler(request: httpx.Request) -> httpx.Response:
            nonlocal captured_anthropic_body
            captured_anthropic_body = json.loads(request.content.decode("utf-8"))
            ant_sse = (
                'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":200,"cache_read_input_tokens":800,"cache_creation_input_tokens":0}}}\n\n'
                'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"备选Claude接管成功"}}\n\n'
                'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":32}}\n\n'
                'event: message_stop\ndata: {"type":"message_stop"}\n\n'
            )
            return httpx.Response(200, content=ant_sse.encode("utf-8"), headers={"content-type": "text/event-stream"})

        respx.post("https://api.deepseek.com/v1/chat/completions").mock(return_value=httpx.Response(429, text="rate limited"))
        respx.post("https://api.anthropic.com/v1/messages").mock(side_effect=_anthropic_handler)

        failover_res = await gw.complete_chat(
            scene="master_chat",
            system_prompt="Static system prompt",
            messages=[
                {"role": "user", "content": "历史锚点", "is_anchor": True},
                {"role": "assistant", "content": "已了解"},
                {"role": "user", "content": "继续分析中际旭创"},
            ],
            tools=[{"type": "function", "function": {"name": "get_stock_profile", "description": "p", "parameters": {"type": "object", "properties": {}}}}],
        )
        assert failover_res.provider_id == "claude-pro"
        assert failover_res.content == "备选Claude接管成功"
        assert failover_res.usage.cached_tokens == 800
        # Verify Anthropic cache_control breakpoints <= 4 and applied to system + tool tail + anchor
        raw_json = json.dumps(captured_anthropic_body)
        bp_count = raw_json.count('"cache_control"')
        assert 2 <= bp_count <= 4

        # 4. Verify Anthropic merges parallel tool_results into a single user message and honors tool_choice_none
        captured_finalize_body: dict = {}

        def _anthropic_finalize(request: httpx.Request) -> httpx.Response:
            nonlocal captured_finalize_body
            captured_finalize_body = json.loads(request.content.decode("utf-8"))
            ant_sse = (
                'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"收敛完毕"}}\n\n'
                'event: message_stop\ndata: {"type":"message_stop"}\n\n'
            )
            return httpx.Response(200, content=ant_sse.encode("utf-8"), headers={"content-type": "text/event-stream"})

        respx.post("https://api.anthropic.com/v1/messages").mock(side_effect=_anthropic_finalize)
        fin_res = await gw.complete_chat(
            scene="master_chat",
            provider_id="claude-pro",
            system_prompt="Static",
            messages=[
                {"role": "user", "content": "查两项"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "t1", "name": "a", "arguments": {}}, {"id": "t2", "name": "b", "arguments": {}}]},
                {"role": "tool", "tool_call_id": "t1", "name": "a", "content": "{}"},
                {"role": "tool", "tool_call_id": "t2", "name": "b", "content": "{}"},
                {"role": "user", "content": "收敛总结"},
            ],
            tools=[{"type": "function", "function": {"name": "a", "description": "a", "parameters": {"type": "object", "properties": {}}}}],
            tool_choice_none=True,
        )
        assert fin_res.content == "收敛完毕"
        # Consecutive tool_results + finalize prompt must merge into a single 'user' message
        roles = [m["role"] for m in captured_finalize_body["messages"]]
        assert roles == ["user", "assistant", "user"]
        assert captured_finalize_body["tool_choice"] == {"type": "none"}

        # 5. Audits recorded
        audits = await sqlite.list_llm_call_audits(limit=10)
        assert len(audits) >= 2

        # 6. Zero enabled providers -> clean LlmUnavailableError (never unhandled 500)
        await sqlite.upsert_llm_provider(provider_id="deepseek-main", enabled=False)
        await sqlite.upsert_llm_provider(provider_id="claude-pro", enabled=False)
        with pytest.raises(LlmUnavailableError):
            await gw.complete_chat(scene="master_chat", system_prompt="s", messages=[{"role": "user", "content": "hi"}])
    finally:
        await sqlite.close()


@pytest.mark.asyncio
@respx.mock
async def test_llm_gateway_default_max_tokens_4096_and_truncation_detection(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("llm-secret-key"))
    await sqlite.init_db()
    try:
        await sqlite.upsert_llm_provider(
            provider_id="openai-main",
            name="OpenAI Main",
            protocol="openai_compatible",
            base_url="https://api.example.com/v1",
            api_key="sk-test-1111",
            models=["gpt-test"],
            default_model="gpt-test",
            enabled=True,
            priority=1,
        )
        await sqlite.upsert_llm_provider(
            provider_id="claude-main",
            name="Claude Main",
            protocol="anthropic",
            base_url="https://api.anthropic.com",
            api_key="sk-ant-2222",
            models=["claude-test"],
            default_model="claude-test",
            enabled=True,
            priority=2,
        )
        await sqlite.upsert_llm_provider(
            provider_id="gemini-main",
            name="Gemini Main",
            protocol="gemini",
            base_url="https://generativelanguage.googleapis.com",
            api_key="AIza-test-3333",
            models=["gemini-2.5-flash"],
            default_model="gemini-2.5-flash",
            enabled=True,
            priority=3,
        )

        captured_openai: dict = {}

        def _openai_len(request: httpx.Request) -> httpx.Response:
            nonlocal captured_openai
            captured_openai = json.loads(request.content.decode("utf-8"))
            sse = (
                'data: {"choices":[{"delta":{"content":"长文研报前半段"}}]}\n\n'
                'data: {"choices":[{"delta":{},"finish_reason":"length"}],"usage":{"prompt_tokens":300,"completion_tokens":4096}}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, content=sse.encode("utf-8"), headers={"content-type": "text/event-stream"})

        respx.post("https://api.example.com/v1/chat/completions").mock(side_effect=_openai_len)
        gw = LlmGateway(sqlite)
        res_oai = await gw.complete_chat(
            scene="market_analysis",
            provider_id="openai-main",
            system_prompt="sys",
            messages=[{"role": "user", "content": "分析大盘"}],
        )
        assert captured_openai["max_tokens"] == 8192
        assert res_oai.finish_reason == "length"
        assert res_oai.truncated is True

        # Lightweight fast_attribution scene retains 4096 default budget
        await gw.complete_chat(
            scene="fast_attribution",
            provider_id="openai-main",
            system_prompt="sys",
            messages=[{"role": "user", "content": "快讯归因"}],
        )
        assert captured_openai["max_tokens"] == 4096

        ant_sse = (
            'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"部分输出"}}\n\n'
            'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"max_tokens"},"usage":{"output_tokens":4096}}\n\n'
            'event: message_stop\ndata: {"type":"message_stop"}\n\n'
        )
        respx.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(200, content=ant_sse.encode("utf-8"), headers={"content-type": "text/event-stream"})
        )
        res_ant = await gw.complete_chat(
            scene="market_analysis",
            provider_id="claude-main",
            system_prompt="sys",
            messages=[{"role": "user", "content": "分析大盘"}],
        )
        assert res_ant.finish_reason == "max_tokens"
        assert res_ant.truncated is True

        gem_sse = (
            'data: {"candidates":[{"content":{"parts":[{"text":"Gemini半截"}]},"finishReason":"MAX_TOKENS"}],"usageMetadata":{"promptTokenCount":100,"candidatesTokenCount":4096}}\n\n'
        )
        respx.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse").mock(
            return_value=httpx.Response(200, content=gem_sse.encode("utf-8"), headers={"content-type": "text/event-stream"})
        )
        res_gem = await gw.complete_chat(
            scene="market_analysis",
            provider_id="gemini-main",
            system_prompt="sys",
            messages=[{"role": "user", "content": "分析大盘"}],
        )
        assert res_gem.finish_reason == "MAX_TOKENS"
        assert res_gem.truncated is True
    finally:
        await sqlite.close()
