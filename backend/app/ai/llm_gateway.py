from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Optional

import httpx

if TYPE_CHECKING:
    from app.storage.sqlite import SQLiteStore

logger = logging.getLogger(__name__)
_QUERY_KEY_RE = re.compile(r"([?&]key=)[^&\s\"']+", re.IGNORECASE)


def _redact_llm_error(msg: str, api_key: str = "") -> str:
    clean = msg.replace(api_key, "[redacted-key]") if api_key else msg
    return _QUERY_KEY_RE.sub(r"\1[redacted]", clean)[:320]

LLM_SCENES: list[dict[str, str]] = [
    {"id": "master_chat", "label": "主 Agent 长对话"},
    {"id": "market_analysis", "label": "大盘 AI 分析"},
    {"id": "stock_deep_research", "label": "个股深度研报"},
    {"id": "fast_attribution", "label": "盘中快速异动归因"},
    {"id": "compaction_summary", "label": "长对话摘要压缩轻模型"},
    {"id": "screener_nl", "label": "自然语言选股转译"},
]

DEFAULT_MAX_TOKENS_BY_SCENE: dict[str, int] = {
    "master_chat": 8192,
    "market_analysis": 8192,
    "stock_deep_research": 8192,
    "fast_attribution": 4096,
    "compaction_summary": 2048,
    "screener_nl": 2048,
}


class LlmUnavailableError(RuntimeError):
    """Raised when no enabled LLM provider succeeds for the requested scene."""


@dataclass
class LlmUsage:
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    ttft_ms: int = 0
    total_ms: int = 0

    @property
    def cache_hit_rate(self) -> float:
        if self.prompt_tokens <= 0:
            return 0.0
        return round(min(100.0, self.cached_tokens / self.prompt_tokens * 100.0), 1)


@dataclass
class LlmCompletionResult:
    provider_id: str
    model: str
    content: str = ""
    reasoning: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: LlmUsage = field(default_factory=LlmUsage)
    finish_reason: str = ""
    truncated: bool = False


DeltaCallback = Callable[[str, str], Awaitable[None]]  # (kind: "text"|"reasoning", chunk: str)


class LlmGateway:
    """Unified multi-vendor LLM client supporting OpenAI-compatible, Anthropic (with Prompt Cache breakpoints), and Gemini."""

    def __init__(self, sqlite: SQLiteStore, *, timeout: float = 90.0) -> None:
        self.sqlite = sqlite
        self._timeout = timeout

    async def resolve_candidates(
        self,
        scene: str,
        *,
        provider_id: Optional[str] = None,
        model: Optional[str] = None,
    ) -> list[tuple[dict[str, Any], str]]:
        providers = await self.sqlite.list_llm_providers(decrypt=True)
        enabled_map = {p["provider_id"]: p for p in providers if p["enabled"]}
        if not enabled_map:
            return []

        ordered_ids: list[str] = []
        if provider_id and provider_id in enabled_map:
            ordered_ids.append(provider_id)
        routes = await self.sqlite.get_llm_scene_routes()
        for pid in routes.get(scene, []):
            if pid in enabled_map and pid not in ordered_ids:
                ordered_ids.append(pid)
        for p in providers:
            if p["enabled"] and p["provider_id"] not in ordered_ids:
                ordered_ids.append(p["provider_id"])

        out: list[tuple[dict[str, Any], str]] = []
        for idx, pid in enumerate(ordered_ids):
            prov = enabled_map[pid]
            mdl = (model if idx == 0 and model else None) or prov["default_model"] or (prov["models"][0] if prov["models"] else "")
            if mdl:
                out.append((prov, mdl))
        return out

    async def complete_chat(
        self,
        *,
        scene: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        provider_id: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
        tool_choice_none: bool = False,
        on_delta: Optional[DeltaCallback] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> LlmCompletionResult:
        eff_max_tokens = int(max_tokens) if max_tokens is not None else DEFAULT_MAX_TOKENS_BY_SCENE.get(scene, 8192)
        candidates = await self.resolve_candidates(scene, provider_id=provider_id, model=model)
        if not candidates:
            raise LlmUnavailableError("尚未配置已启用的大模型供应商，请前往「系统设置 → 大模型网关」添加并启用模型。")

        errors: list[str] = []
        for prov, mdl in candidates:
            if cancel_event and cancel_event.is_set():
                raise asyncio.CancelledError("LLM call cancelled")
            eff_tools = tools if (tools and prov.get("supports_tools", True)) else None
            t0 = time.perf_counter()
            try:
                proto = prov["protocol"]
                if proto == "anthropic":
                    res = await self._call_anthropic(
                        prov, mdl, system_prompt, messages, eff_tools, temperature, eff_max_tokens,
                        tool_choice_none, on_delta, cancel_event,
                    )
                elif proto == "gemini":
                    res = await self._call_gemini(
                        prov, mdl, system_prompt, messages, eff_tools, temperature, eff_max_tokens,
                        tool_choice_none, on_delta, cancel_event,
                    )
                else:
                    res = await self._call_openai_compat(
                        prov, mdl, system_prompt, messages, None if tool_choice_none else eff_tools,
                        temperature, eff_max_tokens, on_delta, cancel_event,
                    )
                res.usage.total_ms = int((time.perf_counter() - t0) * 1000)
                await self.sqlite.record_llm_call_audit(
                    provider_id=prov["provider_id"],
                    model=mdl,
                    scene=scene,
                    prompt_tokens=res.usage.prompt_tokens,
                    cached_tokens=res.usage.cached_tokens,
                    completion_tokens=res.usage.completion_tokens,
                    cache_hit_rate=res.usage.cache_hit_rate,
                    ttft_ms=res.usage.ttft_ms,
                    total_ms=res.usage.total_ms,
                    status="ok",
                )
                return res
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                total_ms = int((time.perf_counter() - t0) * 1000)
                safe_err = _redact_llm_error(str(exc), str(prov.get("api_key") or ""))
                errors.append(f"{prov['name']}({mdl}): {safe_err}")
                logger.warning("LLM provider %s failed on scene %s: %s", prov["provider_id"], scene, safe_err)
                await self.sqlite.record_llm_call_audit(
                    provider_id=prov["provider_id"],
                    model=mdl,
                    scene=scene,
                    prompt_tokens=0,
                    cached_tokens=0,
                    completion_tokens=0,
                    cache_hit_rate=0.0,
                    ttft_ms=0,
                    total_ms=total_ms,
                    status="error",
                    error=safe_err,
                )

        raise LlmUnavailableError("全部可用大模型均调用失败：" + "; ".join(errors))

    async def test_provider(self, provider_id: str) -> dict[str, Any]:
        prov = await self.sqlite.get_llm_provider(provider_id, decrypt=True)
        if prov is None:
            raise KeyError(f"LLM provider {provider_id} not found")
        mdl = prov["default_model"] or (prov["models"][0] if prov["models"] else "")
        if not mdl:
            return {"provider_id": provider_id, "ok": False, "ttft_ms": 0, "message": "未配置默认模型名"}
        t0 = time.perf_counter()
        try:
            proto = prov["protocol"]
            if proto == "anthropic":
                res = await self._call_anthropic(
                    prov, mdl, "You are a connectivity probe.", [{"role": "user", "content": "回复OK"}],
                    None, 0.0, 16, False, None, None,
                )
            elif proto == "gemini":
                res = await self._call_gemini(
                    prov, mdl, "You are a connectivity probe.", [{"role": "user", "content": "回复OK"}],
                    None, 0.0, 16, False, None, None,
                )
            else:
                res = await self._call_openai_compat(
                    prov, mdl, "You are a connectivity probe.", [{"role": "user", "content": "回复OK"}],
                    None, 0.0, 16, None, None,
                )
            ttft = res.usage.ttft_ms or int((time.perf_counter() - t0) * 1000)
            return {
                "provider_id": provider_id,
                "model": mdl,
                "ok": True,
                "ttft_ms": ttft,
                "message": f"连通正常（模型 {mdl}，首字 {ttft} ms）",
            }
        except Exception as exc:
            return {
                "provider_id": provider_id,
                "model": mdl,
                "ok": False,
                "ttft_ms": int((time.perf_counter() - t0) * 1000),
                "message": _redact_llm_error(str(exc), str(prov.get("api_key") or "")),
            }

    # ---------- OpenAI-Compatible (OpenAI / DeepSeek / Kimi / Qwen / GLM / SiliconFlow / Ollama) ----------
    async def _call_openai_compat(
        self,
        prov: dict[str, Any],
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]],
        temperature: float,
        max_tokens: int,
        on_delta: Optional[DeltaCallback],
        cancel_event: Optional[asyncio.Event],
    ) -> LlmCompletionResult:
        base = prov["base_url"].rstrip("/")
        url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if prov.get("api_key"):
            headers["Authorization"] = f"Bearer {prov['api_key']}"

        api_messages: list[dict[str, Any]] = []
        if system_prompt:
            api_messages.append({"role": "system", "content": system_prompt})
        for m in messages:
            cleaned = {k: v for k, v in m.items() if k in ("role", "content", "tool_calls", "tool_call_id", "name")}
            api_messages.append(cleaned)

        body: dict[str, Any] = {
            "model": model,
            "messages": api_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            body["tools"] = tools

        t0 = time.perf_counter()
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_buf: dict[int, dict[str, Any]] = {}
        usage = LlmUsage()
        finish_reason = ""

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            async with client.stream("POST", url, headers=headers, json=body) as resp:
                if resp.status_code >= 400:
                    err_text = (await resp.aread()).decode("utf-8", errors="ignore")[:300]
                    raise RuntimeError(f"HTTP {resp.status_code}: {err_text}")

                ct = resp.headers.get("content-type", "")
                if "text/event-stream" not in ct:
                    raw = json.loads((await resp.aread()).decode("utf-8", errors="ignore"))
                    parsed = self._parse_openai_non_stream(prov["provider_id"], model, raw, t0)
                    if on_delta and parsed.content:
                        await on_delta("text", parsed.content)
                    return parsed

                async for line in resp.aiter_lines():
                    if cancel_event and cancel_event.is_set():
                        raise asyncio.CancelledError("Stream cancelled")
                    if not line.startswith("data:"):
                        continue
                    payload_str = line[5:].strip()
                    if not payload_str or payload_str == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(payload_str)
                    except json.JSONDecodeError:
                        continue

                    if u := chunk.get("usage"):
                        usage.prompt_tokens = int(u.get("prompt_tokens") or usage.prompt_tokens)
                        usage.completion_tokens = int(u.get("completion_tokens") or usage.completion_tokens)
                        cached = (
                            (u.get("prompt_tokens_details") or {}).get("cached_tokens")
                            if isinstance(u.get("prompt_tokens_details"), dict)
                            else None
                        )
                        if cached is None:
                            cached = u.get("prompt_cache_hit_tokens")
                        if cached is not None:
                            usage.cached_tokens = int(cached)

                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    if choices[0].get("finish_reason"):
                        finish_reason = str(choices[0]["finish_reason"])
                    delta = choices[0].get("delta") or {}

                    if delta.get("reasoning_content"):
                        rc = str(delta["reasoning_content"])
                        if usage.ttft_ms == 0:
                            usage.ttft_ms = int((time.perf_counter() - t0) * 1000)
                        reasoning_parts.append(rc)
                        if on_delta:
                            await on_delta("reasoning", rc)

                    if delta.get("content"):
                        txt = str(delta["content"])
                        if usage.ttft_ms == 0:
                            usage.ttft_ms = int((time.perf_counter() - t0) * 1000)
                        content_parts.append(txt)
                        if on_delta:
                            await on_delta("text", txt)

                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index", 0))
                        slot = tool_buf.setdefault(idx, {"id": f"call_{idx}", "name": "", "arguments_raw": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            slot["arguments_raw"] += str(fn["arguments"])

        parsed_tools = [
            {
                "id": slot["id"],
                "name": slot["name"],
                "arguments": self._safe_json_loads(slot["arguments_raw"]),
            }
            for _, slot in sorted(tool_buf.items())
            if slot["name"]
        ]
        return LlmCompletionResult(
            provider_id=prov["provider_id"],
            model=model,
            content="".join(content_parts),
            reasoning="".join(reasoning_parts),
            tool_calls=parsed_tools,
            usage=usage,
            finish_reason=finish_reason,
            truncated=finish_reason.lower() in ("length", "max_tokens"),
        )

    def _parse_openai_non_stream(self, provider_id: str, model: str, raw: dict[str, Any], t0: float) -> LlmCompletionResult:
        first_choice = (raw.get("choices") or [{}])[0]
        msg = first_choice.get("message") or {}
        finish_reason = str(first_choice.get("finish_reason") or "")
        u = raw.get("usage") or {}
        cached = (
            (u.get("prompt_tokens_details") or {}).get("cached_tokens")
            if isinstance(u.get("prompt_tokens_details"), dict)
            else u.get("prompt_cache_hit_tokens", 0)
        )
        tcs = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            tcs.append({
                "id": tc.get("id", "call_0"),
                "name": fn.get("name", ""),
                "arguments": self._safe_json_loads(str(fn.get("arguments") or "{}")),
            })
        return LlmCompletionResult(
            provider_id=provider_id,
            model=model,
            content=str(msg.get("content") or ""),
            reasoning=str(msg.get("reasoning_content") or ""),
            tool_calls=tcs,
            usage=LlmUsage(
                prompt_tokens=int(u.get("prompt_tokens") or 0),
                cached_tokens=int(cached or 0),
                completion_tokens=int(u.get("completion_tokens") or 0),
                ttft_ms=int((time.perf_counter() - t0) * 1000),
            ),
            finish_reason=finish_reason,
            truncated=finish_reason.lower() in ("length", "max_tokens"),
        )

    # ---------- Anthropic Claude Messages API (with <= 4 Prompt Cache Breakpoints) ----------
    async def _call_anthropic(
        self,
        prov: dict[str, Any],
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]],
        temperature: float,
        max_tokens: int,
        tool_choice_none: bool,
        on_delta: Optional[DeltaCallback],
        cancel_event: Optional[asyncio.Event],
    ) -> LlmCompletionResult:
        base = prov["base_url"].rstrip("/")
        url = base if base.endswith("/v1/messages") else f"{base}/v1/messages"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": prov.get("api_key", ""),
            "anthropic-version": "2023-06-01",
        }
        use_cache = bool(prov.get("supports_prompt_cache", True))
        breakpoints_used = 0

        ant_tools: list[dict[str, Any]] = []
        if tools:
            for t in tools:
                fn = t.get("function") or {}
                ant_tools.append({
                    "name": fn.get("name", ""),
                    "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
                })
            if use_cache and ant_tools and breakpoints_used < 4:
                ant_tools[-1]["cache_control"] = {"type": "ephemeral"}
                breakpoints_used += 1

        system_blocks: list[dict[str, Any]] = []
        if system_prompt:
            blk: dict[str, Any] = {"type": "text", "text": system_prompt}
            if use_cache and breakpoints_used < 4:
                blk["cache_control"] = {"type": "ephemeral"}
                breakpoints_used += 1
            system_blocks.append(blk)

        ant_messages: list[dict[str, Any]] = []
        anchor_marked = False

        def _append_ant_msg(target_role: str, new_blocks: list[dict[str, Any]]) -> None:
            if not new_blocks:
                return
            if ant_messages and ant_messages[-1]["role"] == target_role:
                ant_messages[-1]["content"].extend(new_blocks)
            else:
                ant_messages.append({"role": target_role, "content": list(new_blocks)})

        for m in messages:
            role = m.get("role", "user")
            if role == "tool":
                _append_ant_msg(
                    "user",
                    [{"type": "tool_result", "tool_use_id": m.get("tool_call_id", ""), "content": str(m.get("content", ""))}],
                )
                continue
            if role == "assistant" and m.get("tool_calls"):
                blocks: list[dict[str, Any]] = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": str(m["content"])})
                for tc in m["tool_calls"]:
                    fn = tc.get("function") or tc
                    args = fn.get("arguments", {})
                    if isinstance(args, str):
                        args = self._safe_json_loads(args)
                    blocks.append({"type": "tool_use", "id": tc.get("id", "call_0"), "name": fn.get("name", ""), "input": args})
                _append_ant_msg("assistant", blocks)
                continue

            text_block: dict[str, Any] = {"type": "text", "text": str(m.get("content", ""))}
            if use_cache and m.get("is_anchor") and not anchor_marked and breakpoints_used < 4:
                text_block["cache_control"] = {"type": "ephemeral"}
                anchor_marked = True
                breakpoints_used += 1
            _append_ant_msg("assistant" if role == "assistant" else "user", [text_block])

        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
            "messages": ant_messages,
        }
        if system_blocks:
            body["system"] = system_blocks
        if ant_tools:
            body["tools"] = ant_tools
            if tool_choice_none:
                body["tool_choice"] = {"type": "none"}

        t0 = time.perf_counter()
        content_parts: list[str] = []
        tool_blocks: dict[int, dict[str, Any]] = {}
        usage = LlmUsage()
        stop_reason = ""

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            async with client.stream("POST", url, headers=headers, json=body) as resp:
                if resp.status_code >= 400:
                    err_text = (await resp.aread()).decode("utf-8", errors="ignore")[:300]
                    raise RuntimeError(f"HTTP {resp.status_code}: {err_text}")

                async for line in resp.aiter_lines():
                    if cancel_event and cancel_event.is_set():
                        raise asyncio.CancelledError("Stream cancelled")
                    if not line.startswith("data:"):
                        continue
                    try:
                        ev = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    etype = ev.get("type")
                    if etype == "message_start":
                        u = (ev.get("message") or {}).get("usage") or {}
                        cache_read = int(u.get("cache_read_input_tokens") or 0)
                        cache_create = int(u.get("cache_creation_input_tokens") or 0)
                        inp = int(u.get("input_tokens") or 0)
                        usage.cached_tokens = cache_read
                        usage.prompt_tokens = inp + cache_read + cache_create
                    elif etype == "content_block_start":
                        cb = ev.get("content_block") or {}
                        if cb.get("type") == "tool_use":
                            tool_blocks[int(ev.get("index", 0))] = {
                                "id": cb.get("id", "call_0"),
                                "name": cb.get("name", ""),
                                "arguments_raw": "",
                            }
                    elif etype == "content_block_delta":
                        delta = ev.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            txt = str(delta["text"])
                            if usage.ttft_ms == 0:
                                usage.ttft_ms = int((time.perf_counter() - t0) * 1000)
                            content_parts.append(txt)
                            if on_delta:
                                await on_delta("text", txt)
                        elif delta.get("type") == "input_json_delta":
                            idx = int(ev.get("index", 0))
                            if idx in tool_blocks:
                                tool_blocks[idx]["arguments_raw"] += str(delta.get("partial_json", ""))
                    elif etype == "message_delta":
                        delta = ev.get("delta") or {}
                        if delta.get("stop_reason"):
                            stop_reason = str(delta["stop_reason"])
                        u = ev.get("usage") or {}
                        if u.get("output_tokens") is not None:
                            usage.completion_tokens = int(u["output_tokens"])

        parsed_tools = [
            {"id": tb["id"], "name": tb["name"], "arguments": self._safe_json_loads(tb["arguments_raw"])}
            for _, tb in sorted(tool_blocks.items())
            if tb["name"]
        ]
        return LlmCompletionResult(
            provider_id=prov["provider_id"],
            model=model,
            content="".join(content_parts),
            tool_calls=parsed_tools,
            usage=usage,
            finish_reason=stop_reason,
            truncated=stop_reason.lower() in ("length", "max_tokens"),
        )

    # ---------- Google Gemini REST API (Header Auth + Multi-Turn Tools + SSE Stream) ----------
    async def _call_gemini(
        self,
        prov: dict[str, Any],
        model: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]],
        temperature: float,
        max_tokens: int,
        tool_choice_none: bool,
        on_delta: Optional[DeltaCallback],
        cancel_event: Optional[asyncio.Event],
    ) -> LlmCompletionResult:
        base = prov["base_url"].rstrip("/")
        url = f"{base}/v1beta/models/{model}:streamGenerateContent?alt=sse"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": prov.get("api_key", ""),
        }
        contents: list[dict[str, Any]] = []

        def _append_gem(role: str, parts: list[dict[str, Any]]) -> None:
            if not parts:
                return
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"].extend(parts)
            else:
                contents.append({"role": role, "parts": list(parts)})

        for m in messages:
            role = m.get("role", "user")
            if role == "tool":
                raw_content = str(m.get("content", ""))
                parsed = self._safe_json_loads(raw_content)
                _append_gem(
                    "user",
                    [{"functionResponse": {"name": str(m.get("name") or "tool"), "response": parsed}}],
                )
                continue
            if role == "assistant" and m.get("tool_calls"):
                parts: list[dict[str, Any]] = []
                if m.get("content"):
                    parts.append({"text": str(m["content"])})
                for tc in m["tool_calls"]:
                    fn = tc.get("function") or tc
                    args = fn.get("arguments", {})
                    if isinstance(args, str):
                        args = self._safe_json_loads(args)
                    parts.append({"functionCall": {"name": str(fn.get("name", "")), "args": args}})
                _append_gem("model", parts)
                continue
            _append_gem("model" if role == "assistant" else "user", [{"text": str(m.get("content", ""))}])

        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if system_prompt:
            body["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        if tools and not tool_choice_none:
            decls = []
            for t in tools:
                fn = t.get("function") or {}
                decls.append({
                    "name": fn.get("name", ""),
                    "description": fn.get("description", ""),
                    "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
                })
            body["tools"] = [{"functionDeclarations": decls}]

        t0 = time.perf_counter()
        texts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        usage = LlmUsage()
        finish_reason = ""

        def _consume_chunk(raw: dict[str, Any]) -> list[str]:
            nonlocal finish_reason
            new_texts: list[str] = []
            first_cand = (raw.get("candidates") or [{}])[0]
            if first_cand.get("finishReason"):
                finish_reason = str(first_cand["finishReason"])
            parts = (first_cand.get("content") or {}).get("parts") or []
            for p in parts:
                if "text" in p and p["text"]:
                    new_texts.append(str(p["text"]))
                elif "functionCall" in p:
                    fc = p["functionCall"]
                    tool_calls.append({
                        "id": f"gem_{len(tool_calls)}",
                        "name": str(fc.get("name", "")),
                        "arguments": fc.get("args") or {},
                    })
            if um := raw.get("usageMetadata"):
                usage.prompt_tokens = int(um.get("promptTokenCount") or usage.prompt_tokens)
                usage.cached_tokens = int(um.get("cachedContentTokenCount") or usage.cached_tokens)
                usage.completion_tokens = int(um.get("candidatesTokenCount") or usage.completion_tokens)
            return new_texts

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            async with client.stream("POST", url, headers=headers, json=body) as resp:
                if resp.status_code >= 400:
                    err_text = (await resp.aread()).decode("utf-8", errors="ignore")[:300]
                    raise RuntimeError(f"HTTP {resp.status_code}: {err_text}")

                ct = resp.headers.get("content-type", "")
                if "text/event-stream" not in ct:
                    raw = json.loads((await resp.aread()).decode("utf-8", errors="ignore"))
                    chunk_texts = _consume_chunk(raw)
                    if chunk_texts:
                        usage.ttft_ms = int((time.perf_counter() - t0) * 1000)
                        joined = "".join(chunk_texts)
                        texts.append(joined)
                        if on_delta:
                            await on_delta("text", joined)
                else:
                    async for line in resp.aiter_lines():
                        if cancel_event and cancel_event.is_set():
                            raise asyncio.CancelledError("Stream cancelled")
                        if not line.startswith("data:"):
                            continue
                        payload_str = line[5:].strip()
                        if not payload_str or payload_str == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(payload_str)
                        except json.JSONDecodeError:
                            continue
                        for txt in _consume_chunk(chunk):
                            if usage.ttft_ms == 0:
                                usage.ttft_ms = int((time.perf_counter() - t0) * 1000)
                            texts.append(txt)
                            if on_delta:
                                await on_delta("text", txt)

        return LlmCompletionResult(
            provider_id=prov["provider_id"],
            model=model,
            content="".join(texts),
            tool_calls=tool_calls,
            usage=usage,
            finish_reason=finish_reason,
            truncated=finish_reason.lower() in ("length", "max_tokens"),
        )

    @staticmethod
    def _safe_json_loads(raw: str) -> dict[str, Any]:
        if not raw or not raw.strip():
            return {}
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {"value": obj}
        except json.JSONDecodeError:
            return {"raw": raw}
