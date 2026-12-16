from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from app.ai.context_manager import ContextManager
from app.ai.llm_gateway import LlmGateway, LlmUnavailableError
from app.ai.prompt_builder import PromptBuilder, RuntimeContext
from app.ai.tools.base import ToolRegistry
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.rules import normalize_ts_code
from app.storage.sqlite import SQLiteStore
from app.ws.hub import WebSocketHub

logger = logging.getLogger(__name__)


class CancellationToken:
    """Per-run cancellation handle triggered via WebSocket or REST cancel."""

    def __init__(self) -> None:
        self.event = asyncio.Event()

    def cancel(self) -> None:
        self.event.set()

    @property
    def is_cancelled(self) -> bool:
        return self.event.is_set()


@dataclass
class AgentRunResult:
    run_id: str
    agent_id: str
    status: str  # completed | aborted | error
    output: str
    steps_used: int
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    truncated: bool = False


class AgentRunner:
    """Bounded ReAct Agent state machine with 5 anti-runaway guardrails & live WS streaming."""

    def __init__(
        self,
        llm_gateway: LlmGateway,
        tool_registry: ToolRegistry,
        prompt_builder: PromptBuilder,
        context_manager: ContextManager,
        sqlite: SQLiteStore,
        ws_hub: WebSocketHub,
        calendar: TradingCalendar,
        *,
        per_tool_timeout: float = 15.0,
    ) -> None:
        self.llm_gateway = llm_gateway
        self.tool_registry = tool_registry
        self.prompt_builder = prompt_builder
        self.context_manager = context_manager
        self.sqlite = sqlite
        self.ws_hub = ws_hub
        self.calendar = calendar
        self.per_tool_timeout = per_tool_timeout
        self._active_tokens: dict[str, CancellationToken] = {}
        self._session_runs: dict[str, set[str]] = {}

    def cancel_run(self, run_id: Optional[str] = None, session_id: Optional[str] = None) -> int:
        cancelled = 0
        if run_id and run_id in self._active_tokens:
            self._active_tokens[run_id].cancel()
            cancelled += 1
        elif session_id and session_id in self._session_runs:
            for rid in list(self._session_runs[session_id]):
                if rid in self._active_tokens:
                    self._active_tokens[rid].cancel()
                    cancelled += 1
        elif run_id is None and session_id is None:
            for tok in list(self._active_tokens.values()):
                tok.cancel()
                cancelled += 1
        return cancelled

    def _canonicalize_args(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        norm: dict[str, Any] = {}
        spec = self.tool_registry.get_spec(tool_name)
        if spec and isinstance(spec.parameters, dict):
            props = spec.parameters.get("properties")
            if isinstance(props, dict):
                for key, schema in props.items():
                    if isinstance(schema, dict) and "default" in schema:
                        norm[key] = schema["default"]
        for key, val in (arguments or {}).items():
            if val is None:
                continue
            if isinstance(val, str):
                cleaned = val.strip()
                if not cleaned:
                    continue
                if key == "ts_code":
                    try:
                        cleaned = normalize_ts_code(cleaned)
                    except ValueError:
                        cleaned = cleaned.upper()
                elif key == "sector_type":
                    cleaned = cleaned.upper()
                norm[key] = cleaned
            else:
                norm[key] = val
        return norm

    def _call_hash(self, tool_name: str, arguments: dict[str, Any]) -> str:
        norm_args = self._canonicalize_args(tool_name, arguments)
        canon = json.dumps({"n": tool_name, "a": norm_args}, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha1(canon.encode("utf-8")).hexdigest()[:16]

    async def _emit(self, msg_type: str, payload: dict[str, Any]) -> None:
        await self.ws_hub.broadcast("agent.stream", msg_type, payload)

    async def run(
        self,
        *,
        agent: dict[str, Any],
        user_input: str,
        session_id: Optional[str] = None,
        history: Optional[list[dict[str, Any]]] = None,
        compaction_anchor: str = "",
        shared_fact_snapshot: str = "",
        runtime_ctx: Optional[RuntimeContext] = None,
        cancel_token: Optional[CancellationToken] = None,
        run_id: Optional[str] = None,
    ) -> AgentRunResult:
        rid = run_id or f"run_{uuid.uuid4().hex[:12]}"
        tok = cancel_token or CancellationToken()
        self._active_tokens[rid] = tok
        if session_id:
            self._session_runs.setdefault(session_id, set()).add(rid)

        now = datetime.now(SHANGHAI_TZ)
        rctx = runtime_ctx or RuntimeContext(current_dt=now, market_session=self.calendar.get_session(now))
        built = self.prompt_builder.build(
            agent=agent,
            history=history or [],
            user_input=user_input,
            runtime_ctx=rctx,
            compaction_anchor=compaction_anchor,
            shared_fact_snapshot=shared_fact_snapshot,
        )

        max_steps = max(1, int(agent.get("max_steps") or 6))
        total_timeout = float(agent.get("timeout_seconds") or 120)
        scene = str(agent.get("scene") or "master_chat")
        provider_id = agent.get("provider_id")
        model = agent.get("model")
        temperature = 0.2 if agent.get("temperature") is None else float(agent["temperature"])

        messages = list(built.messages)
        tools = built.tools or None
        tool_trace: list[dict[str, Any]] = []
        seen_calls: dict[str, str] = {}
        streamed_chunks: list[str] = []
        steps_used = 0
        total_prompt = 0
        total_cached = 0
        total_completion = 0
        first_ttft = 0
        final_output = ""
        truncated = False
        status = "completed"
        err_msg = ""

        await self._emit(
            "run_started",
            {"run_id": rid, "session_id": session_id, "agent_id": agent["agent_id"], "agent_name": agent["name"]},
        )

        async def _on_delta(kind: str, chunk: str) -> None:
            if kind == "text":
                streamed_chunks.append(chunk)
            await self._emit("delta", {"run_id": rid, "session_id": session_id, "kind": kind, "chunk": chunk})

        async def _execute_loop() -> None:
            nonlocal steps_used, total_prompt, total_cached, total_completion, first_ttft, final_output, truncated, status, err_msg

            async def _recover_if_empty(res_obj: Any) -> None:
                nonlocal total_prompt, total_cached, total_completion, first_ttft, final_output, truncated, status, err_msg
                final_output = res_obj.content.strip()
                truncated = bool(res_obj.truncated)
                if not final_output and not tok.is_cancelled and (res_obj.truncated or res_obj.reasoning):
                    recovery_messages = [
                        *messages,
                        {
                            "role": "user",
                            "content": (
                                "你上一轮仅输出了内部思考过程且尚未输出最终中文正文。"
                                "请不要重复冗长推演，立即基于已获取的真实数据直接输出精炼完整的最终结论与「短线作战卡」。"
                            ),
                        },
                    ]
                    rec = await self.llm_gateway.complete_chat(
                        scene=scene,
                        system_prompt=built.system_prompt,
                        messages=recovery_messages,
                        tools=tools,
                        provider_id=provider_id,
                        model=model,
                        temperature=temperature,
                        tool_choice_none=True,
                        on_delta=_on_delta,
                        cancel_event=tok.event,
                    )
                    total_prompt = rec.usage.prompt_tokens or total_prompt
                    total_cached = rec.usage.cached_tokens or total_cached
                    total_completion += rec.usage.completion_tokens
                    if first_ttft == 0 and rec.usage.ttft_ms > 0:
                        first_ttft = rec.usage.ttft_ms
                    final_output = rec.content.strip()
                    truncated = bool(rec.truncated)
                if not final_output:
                    status = "error"
                    err_msg = (
                        "模型在思考阶段耗尽输出上限，未返回有效正文，请重试。"
                        if truncated
                        else "模型未返回有效正文，请重试。"
                    )
                    await self._emit("error", {"run_id": rid, "session_id": session_id, "message": err_msg})

            for step in range(1, max_steps + 1):
                if tok.is_cancelled:
                    raise asyncio.CancelledError("Cancelled before step")
                steps_used = step
                streamed_chunks.clear()

                res = await self.llm_gateway.complete_chat(
                    scene=scene,
                    system_prompt=built.system_prompt,
                    messages=messages,
                    tools=tools,
                    provider_id=provider_id,
                    model=model,
                    temperature=temperature,
                    on_delta=_on_delta,
                    cancel_event=tok.event,
                )
                total_prompt = res.usage.prompt_tokens
                total_cached = res.usage.cached_tokens
                total_completion += res.usage.completion_tokens
                if first_ttft == 0 and res.usage.ttft_ms > 0:
                    first_ttft = res.usage.ttft_ms

                if not res.tool_calls:
                    await _recover_if_empty(res)
                    return

                # Record assistant tool_calls turn
                messages.append(
                    {
                        "role": "assistant",
                        "content": res.content or "",
                        "tool_calls": [
                            {
                                "id": tc["id"],
                                "type": "function",
                                "function": {
                                    "name": tc["name"],
                                    "arguments": json.dumps(tc["arguments"], ensure_ascii=False),
                                },
                            }
                            for tc in res.tool_calls
                        ],
                    }
                )

                # Guardrail #2 & #4: Pre-reserve duplicate hashes synchronously so parallel calls cannot race
                step_reserved: set[str] = set()
                dispatch_plan: list[tuple[dict[str, Any], str, bool]] = []
                for tc in res.tool_calls:
                    tname = tc["name"]
                    targs = tc["arguments"] if isinstance(tc["arguments"], dict) else {}
                    chash = self._call_hash(tname, targs)
                    is_dup = chash in seen_calls or chash in step_reserved
                    step_reserved.add(chash)
                    dispatch_plan.append((tc, chash, is_dup))

                async def _run_single_tool(tc: dict[str, Any], chash: str, is_dup: bool) -> tuple[dict[str, Any], str]:
                    tname = tc["name"]
                    targs = tc["arguments"] if isinstance(tc["arguments"], dict) else {}

                    if is_dup:
                        trace_item = {
                            "tool_name": tname,
                            "arguments": targs,
                            "latency_ms": 0,
                            "is_degraded": False,
                            "duplicate_blocked": True,
                            "summary_line": f"拦截重复调用 {tname}，复用既有结果",
                        }
                        tool_trace.append(trace_item)
                        await self._emit("tool_end", {"run_id": rid, "session_id": session_id, **trace_item})
                        cached_preview = seen_calls.get(chash, "本轮同参调用已合并执行")[:600]
                        return tc, f"【重复调用已拦截】此前已执行相同参数的 {tname}，请直接复用既有结果：{cached_preview}"

                    await self._emit("tool_start", {"run_id": rid, "session_id": session_id, "tool_name": tname, "arguments": targs})
                    t0 = time.perf_counter()
                    try:
                        tres = await asyncio.wait_for(
                            self.tool_registry.execute(tname, targs),
                            timeout=self.per_tool_timeout,
                        )
                        latency = int((time.perf_counter() - t0) * 1000)
                        artifact_id = await self.context_manager.offload_tool_output(
                            session_id=session_id,
                            tool_name=tname,
                            raw_payload=tres.data,
                        )
                        max_chars = spec.max_result_chars if (spec := self.tool_registry.get_spec(tname)) else 3600
                        compact = tres.to_compact_json(max_chars=max_chars)
                        seen_calls[chash] = compact
                        trace_item = {
                            "tool_name": tname,
                            "arguments": targs,
                            "latency_ms": latency,
                            "is_degraded": tres.is_degraded,
                            "duplicate_blocked": False,
                            "summary_line": tres.summary_line or f"{tname} 完成",
                            "artifact_id": artifact_id,
                        }
                        tool_trace.append(trace_item)
                        await self._emit("tool_end", {"run_id": rid, "session_id": session_id, **trace_item})
                        return tc, compact
                    except asyncio.TimeoutError:
                        latency = int((time.perf_counter() - t0) * 1000)
                        trace_item = {
                            "tool_name": tname,
                            "arguments": targs,
                            "latency_ms": latency,
                            "is_degraded": True,
                            "duplicate_blocked": False,
                            "summary_line": f"{tname} 超时({int(self.per_tool_timeout)}s)",
                        }
                        tool_trace.append(trace_item)
                        await self._emit("tool_end", {"run_id": rid, "session_id": session_id, **trace_item})
                        return tc, json.dumps({"tool": tname, "error": "timeout", "is_degraded": True}, ensure_ascii=False)

                results = await asyncio.gather(*[_run_single_tool(tc, chash, is_dup) for tc, chash, is_dup in dispatch_plan])
                for tc, content_str in results:
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "name": tc["name"], "content": content_str})

            # Guardrail #1: Reached max_steps -> FINALIZE_STEP (disable tool calls, force grounded synthesis)
            messages.append(
                {
                    "role": "user",
                    "content": "已达本轮最大查询步数上限，请立即基于以上已获取的全部真实数据收敛输出完整分析结论与风控证伪线，不要再请求工具。",
                }
            )
            fin = await self.llm_gateway.complete_chat(
                scene=scene,
                system_prompt=built.system_prompt,
                messages=messages,
                tools=tools,
                provider_id=provider_id,
                model=model,
                temperature=temperature,
                tool_choice_none=True,
                on_delta=_on_delta,
                cancel_event=tok.event,
            )
            total_prompt = fin.usage.prompt_tokens
            total_cached = fin.usage.cached_tokens
            total_completion += fin.usage.completion_tokens
            if first_ttft == 0 and fin.usage.ttft_ms > 0:
                first_ttft = fin.usage.ttft_ms
            await _recover_if_empty(fin)

        try:
            await asyncio.wait_for(_execute_loop(), timeout=total_timeout)
        except asyncio.CancelledError:
            status = "aborted"
            final_output = "".join(streamed_chunks).strip() or "本次分析已中止。"
            await self._emit("aborted", {"run_id": rid, "session_id": session_id, "output": final_output})
        except asyncio.TimeoutError:
            status = "error"
            err_msg = f"Agent 运行超过总超时上限（{int(total_timeout)}s）"
            final_output = "".join(streamed_chunks).strip() or err_msg
            await self._emit("error", {"run_id": rid, "session_id": session_id, "message": err_msg})
        except LlmUnavailableError as exc:
            await self._emit("error", {"run_id": rid, "session_id": session_id, "message": str(exc)})
            raise
        except Exception as exc:
            status = "error"
            err_msg = str(exc)
            logger.warning("AgentRunner error (%s): %s", rid, exc)
            final_output = "".join(streamed_chunks).strip() or f"分析执行失败：{err_msg}"
            await self._emit("error", {"run_id": rid, "session_id": session_id, "message": err_msg})
        finally:
            self._active_tokens.pop(rid, None)
            if session_id and session_id in self._session_runs:
                self._session_runs[session_id].discard(rid)
                if not self._session_runs[session_id]:
                    self._session_runs.pop(session_id, None)

        cache_rate = round(min(100.0, total_cached / total_prompt * 100.0), 1) if total_prompt > 0 else 0.0
        usage_dict = {
            "prompt_tokens": total_prompt,
            "cached_tokens": total_cached,
            "completion_tokens": total_completion,
            "cache_hit_rate": cache_rate,
            "ttft_ms": first_ttft,
        }

        await self.sqlite.save_agent_run(
            run_id=rid,
            agent_id=agent["agent_id"],
            session_id=session_id,
            prompt=user_input,
            output=final_output,
            status=status,
            steps_used=steps_used,
            tool_trace=tool_trace,
            usage=usage_dict,
            error=err_msg,
        )

        if status == "completed":
            await self._emit(
                "done",
                {
                    "run_id": rid,
                    "session_id": session_id,
                    "status": status,
                    "output": final_output,
                    "steps_used": steps_used,
                    "tool_trace": tool_trace,
                    "usage": usage_dict,
                    "truncated": truncated,
                },
            )

        return AgentRunResult(
            run_id=rid,
            agent_id=agent["agent_id"],
            status=status,
            output=final_output,
            steps_used=steps_used,
            tool_trace=tool_trace,
            usage=usage_dict,
            error=err_msg,
            truncated=truncated,
        )
