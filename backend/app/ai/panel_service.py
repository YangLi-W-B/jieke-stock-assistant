from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from app.ai.llm_gateway import LlmCompletionResult, LlmGateway, LlmUnavailableError, LlmUsage
from app.ai.prompt_builder import BuiltPrompt, PromptBuilder, RuntimeContext
from app.ai.runner import CancellationToken
from app.ai.tools.base import ToolRegistry, ToolResult
from app.ai.tools.builtin_provider import BuiltinResearchToolProvider
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.rules import normalize_ts_code
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.ws.hub import WebSocketHub

logger = logging.getLogger(__name__)

DEFAULT_PANEL_STYLE_IDS: tuple[str, ...] = ("livermore_trend", "vcp_momentum", "emotion_relay")
_BUNDLE_MAX_CHARS = 6500
_STAGE1_TOOL_TIMEOUT = 15.0


def _empty_usage() -> dict[str, Any]:
    return {
        "prompt_tokens": 0,
        "cached_tokens": 0,
        "completion_tokens": 0,
        "cache_hit_rate": 0.0,
        "ttft_ms": 0,
    }


def _usage_from_completion(res: LlmCompletionResult) -> dict[str, Any]:
    prompt_tokens = int(res.usage.prompt_tokens or 0)
    cached_tokens = int(res.usage.cached_tokens or 0)
    completion_tokens = int(res.usage.completion_tokens or 0)
    cache_hit_rate = round(min(100.0, cached_tokens / prompt_tokens * 100.0), 1) if prompt_tokens > 0 else 0.0
    return {
        "prompt_tokens": prompt_tokens,
        "cached_tokens": cached_tokens,
        "completion_tokens": completion_tokens,
        "cache_hit_rate": cache_hit_rate,
        "ttft_ms": int(res.usage.ttft_ms or 0),
    }


def _truncate_bundle(text: str, max_chars: int = _BUNDLE_MAX_CHARS) -> str:
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 20].rstrip() + "\n...(已按6500字符上限截断)"


class MultiStylePanelService:
    """Single-snapshot parallel multi-style consensus orchestrator with live WS streaming & cancellation."""

    def __init__(
        self,
        llm_gateway: LlmGateway,
        tool_registry: ToolRegistry,
        prompt_builder: PromptBuilder,
        sqlite: SQLiteStore,
        warehouse: DuckDBWarehouse,
        ws_hub: WebSocketHub,
        calendar: TradingCalendar,
        *,
        builtin_provider: Optional[BuiltinResearchToolProvider] = None,
    ) -> None:
        self.llm_gateway = llm_gateway
        self.tool_registry = tool_registry
        self.prompt_builder = prompt_builder
        self.sqlite = sqlite
        self.warehouse = warehouse
        self.ws_hub = ws_hub
        self.calendar = calendar
        self.builtin_provider = builtin_provider
        self._active_tokens: dict[str, CancellationToken] = {}
        self._active_tasks: dict[str, set[asyncio.Task[Any]]] = {}
        self._session_runs: dict[str, set[str]] = {}

    def cancel_run(self, run_id: Optional[str] = None, session_id: Optional[str] = None) -> int:
        target_ids: list[str] = []
        if run_id is not None:
            rid_key = run_id.strip()
            if not rid_key:
                return 0
            if rid_key in self._active_tokens:
                target_ids.append(rid_key)
        elif session_id is not None:
            sid_key = session_id.strip()
            if not sid_key:
                return 0
            for rid in list(self._session_runs.get(sid_key, ())):
                if rid in self._active_tokens:
                    target_ids.append(rid)
        else:
            target_ids = list(self._active_tokens.keys())

        cancelled = 0
        for rid in target_ids:
            tok = self._active_tokens.get(rid)
            if tok is not None:
                tok.cancel()
                cancelled += 1
            for task in list(self._active_tasks.get(rid, ())):
                if not task.done():
                    task.cancel()
        return cancelled

    async def _emit(self, msg_type: str, payload: dict[str, Any]) -> None:
        await self.ws_hub.broadcast("agent.stream", msg_type, payload)

    async def _exec_tool_safely(self, name: str, arguments: dict[str, Any]) -> tuple[ToolResult, int]:
        t0 = time.perf_counter()
        try:
            res = await asyncio.wait_for(self.tool_registry.execute(name, arguments), timeout=_STAGE1_TOOL_TIMEOUT)
            return res, int((time.perf_counter() - t0) * 1000)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            return (
                ToolResult(
                    tool_name=name,
                    data={"error": "timeout"},
                    as_of=datetime.now(SHANGHAI_TZ).isoformat(),
                    source_provider="timeout",
                    is_degraded=True,
                    summary_line=f"{name} 超时",
                ),
                int((time.perf_counter() - t0) * 1000),
            )
        except Exception as exc:
            return (
                ToolResult(
                    tool_name=name,
                    data={"error": str(exc)},
                    as_of=datetime.now(SHANGHAI_TZ).isoformat(),
                    source_provider="error",
                    is_degraded=True,
                    summary_line=f"{name} 异常: {str(exc)[:60]}",
                ),
                int((time.perf_counter() - t0) * 1000),
            )

    async def _prefetch_stock_fallback(self, canon: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
        t0 = time.perf_counter()
        tool_calls: list[tuple[str, dict[str, Any]]] = [
            ("get_stock_short_term_snapshot", {"ts_code": canon}),
            ("get_stock_pivot_and_vcp", {"ts_code": canon}),
            ("get_sector_leader_and_sisters", {"ts_code": canon}),
            ("get_stock_valuation_and_risk_check", {"ts_code": canon}),
            ("get_emotion_cycle_metrics", {"days": 5}),
            ("get_stock_dragon_tiger_history", {"ts_code": canon, "days": 90}),
        ]
        results, stock = await asyncio.gather(
            asyncio.gather(*(self._exec_tool_safely(name, args) for name, args in tool_calls)),
            self.warehouse.get_stock(canon),
        )
        stock_name = stock.name if stock else canon
        lines = [f"### {stock_name}({canon}) 短线实战共享事实快照 | as_of={datetime.now(SHANGHAI_TZ).date().isoformat()}"]
        trace_items: list[dict[str, Any]] = []
        for (name, args), (tres, latency_ms) in zip(tool_calls, results):
            trace_items.append(
                {
                    "tool_name": name,
                    "arguments": args,
                    "latency_ms": latency_ms,
                    "is_degraded": tres.is_degraded,
                    "summary_line": tres.summary_line or f"{name} 完成",
                }
            )
            lines.append(f"\n【{name} | as_of={tres.as_of} | degraded={tres.is_degraded}】")
            lines.append(tres.to_compact_json(max_chars=950))
        meta = {
            "ts_code": canon,
            "stock_name": stock_name,
            "degraded_count": sum(1 for t in trace_items if t["is_degraded"]),
            "total_latency_ms": int((time.perf_counter() - t0) * 1000),
        }
        return _truncate_bundle("\n".join(lines)), trace_items, meta

    async def _prefetch_market_bundle(self) -> tuple[str, list[dict[str, Any]]]:
        now_dt = datetime.now(SHANGHAI_TZ)
        tool_calls: list[tuple[str, dict[str, Any]]] = [
            ("get_market_overview", {}),
            ("get_emotion_cycle_metrics", {"days": 5}),
            ("get_limit_up_ladder", {"top_n": 15}),
            ("get_sector_rankings", {"sector_type": "CONCEPT", "top_n": 10}),
            ("get_sector_rotation", {"sector_type": "CONCEPT", "days": 5}),
            ("get_market_rps_leaders", {"window_days": 60, "top_n": 12}),
            ("get_dragon_tiger_daily", {}),
        ]
        results = await asyncio.gather(*(self._exec_tool_safely(name, args) for name, args in tool_calls))
        trace_items: list[dict[str, Any]] = []
        by_name: dict[str, ToolResult] = {}
        for (name, args), (tres, latency_ms) in zip(tool_calls, results):
            by_name[name] = tres
            trace_items.append(
                {
                    "tool_name": name,
                    "arguments": args,
                    "latency_ms": latency_ms,
                    "is_degraded": tres.is_degraded,
                    "summary_line": tres.summary_line or f"{name} 完成",
                }
            )

        ov_res = by_name["get_market_overview"]
        ov = ov_res.data if isinstance(ov_res.data, dict) else {}
        indices = ov.get("indices") or []
        idx_str = " | ".join(
            f"{it.get('name', it.get('code'))}:{it.get('price')}({it.get('change_pct')}%)"
            for it in indices[:4]
            if isinstance(it, dict)
        ) or "暂无指数报价"
        amt = ov.get("total_amount")
        amt_str = f"{round(float(amt) / 1e8, 1)}亿" if isinstance(amt, (int, float)) else "缺失"

        emo_res = by_name["get_emotion_cycle_metrics"]
        emo = emo_res.data if isinstance(emo_res.data, dict) else {}

        lad_res = by_name["get_limit_up_ladder"]
        lad = lad_res.data if isinstance(lad_res.data, dict) else {}
        top_boards = [
            f"{it.get('name')}({it.get('ts_code')},{it.get('consecutive_days') or 1}板,{it.get('change_pct')}%)"
            for it in (lad.get("items") or [])[:8]
            if isinstance(it, dict)
        ]

        sec_res = by_name["get_sector_rankings"]
        sec = sec_res.data if isinstance(sec_res.data, dict) else {}
        top_secs = [
            f"{s.get('name')}({s.get('change_pct')}%,龙头:{s.get('leader_name') or '-'})"
            for s in (sec.get("top_sectors") or [])[:6]
            if isinstance(s, dict)
        ]
        weak_secs = [
            f"{s.get('name')}({s.get('change_pct')}%)"
            for s in (sec.get("weak_sectors") or [])[:4]
            if isinstance(s, dict)
        ]

        rot_res = by_name["get_sector_rotation"]
        rot = rot_res.data if isinstance(rot_res.data, dict) else {}
        rot_dates = rot.get("dates") or []
        rot_sectors: list[str] = []
        for s in (rot.get("sectors") or [])[:5]:
            if not isinstance(s, dict):
                continue
            daily_map = s.get("daily") or s.get("series") or s.get("ranks") or {}
            sample_cnt = len(daily_map) if hasattr(daily_map, "__len__") else 0
            cum_pct = s.get("cumulative_pct")
            cum_part = f",累计={cum_pct}%" if cum_pct is not None else ""
            rot_sectors.append(f"{s.get('name')}(样本:{sample_cnt}日{cum_part})")

        rps_res = by_name["get_market_rps_leaders"]
        rps = rps_res.data if isinstance(rps_res.data, dict) else {}
        rps_items = [
            f"{it.get('name')}({it.get('ts_code')},RPS60={it.get('rps_60')},Stage2={it.get('stage2_passed')})"
            for it in (rps.get("items") or [])[:8]
            if isinstance(it, dict)
        ]

        lhb_res = by_name["get_dragon_tiger_daily"]
        lhb = lhb_res.data if isinstance(lhb_res.data, dict) else {}
        lhb_items = [
            f"{it.get('name')}({it.get('ts_code')},净买={it.get('net_buy')},机构={it.get('inst_net_buy')})"
            for it in (lhb.get("items") or [])[:6]
            if isinstance(it, dict)
        ]

        lines = [
            f"### A 股盘面多风格会诊共享事实快照 | as_of={ov_res.as_of or now_dt.date().isoformat()}",
            "",
            f"【大盘指数、量能与涨跌广度 | as_of={ov_res.as_of} | degraded={ov_res.is_degraded}】",
            f"- 指数: {idx_str}",
            (
                f"- 两市成交额={amt_str} | 涨/平/跌={ov.get('up_count')}/{ov.get('flat_count')}/{ov.get('down_count')} | "
                f"涨停={ov.get('limit_up_count')} 跌停={ov.get('limit_down_count')} 炸板={ov.get('broken_board_count')} "
                f"最高连板={ov.get('max_consecutive_boards')} | 情绪分={ov.get('sentiment_score')}({ov.get('sentiment_label')})"
            ),
            "",
            f"【短线情绪周期指标 | as_of={emo_res.as_of} | degraded={emo_res.is_degraded}】",
            (
                f"- 阶段=「{emo.get('cycle_stage')}」 | 建议仓位={emo.get('position_cap_range')} | "
                f"封板率={emo.get('seal_rate_pct')}% | 1进2={emo.get('promotion_1_to_2_pct')}% | "
                f"2板+晋级={emo.get('promotion_2plus_pct')}% | 昨涨停溢价={emo.get('prev_limit_up_avg_pct')}% | "
                f"核按钮占比={emo.get('nuclear_button_pct')}%"
            ),
            "",
            f"【涨跌停梯队与连板高度 | as_of={lad_res.as_of} | degraded={lad_res.is_degraded}】",
            f"- 封板={lad.get('sealed_count')} 炸板={lad.get('broken_count')} 跌停={lad.get('limit_down_count')} 最高={lad.get('max_consecutive_boards')}板",
            f"- 前排梯队: {'; '.join(top_boards) or '暂无梯队记录'}",
            "",
            f"【强势/弱势板块与多日轮动 | as_of={sec_res.as_of} | degraded={sec_res.is_degraded or rot_res.is_degraded}】",
            f"- 领涨板块: {'; '.join(top_secs) or '暂无板块数据'}",
            f"- 走弱板块: {'; '.join(weak_secs) or '暂无'}",
            f"- 近{len(rot_dates)}日轮动({rot_dates[0] if rot_dates else '-'}~{rot_dates[-1] if rot_dates else '-'}): {'; '.join(rot_sectors) or '暂无轮动矩阵'}",
            "",
            f"【全市场 RPS60 领涨标杆 | as_of={rps_res.as_of} | degraded={rps_res.is_degraded}】",
            f"- 样本={rps.get('universe_count')} 二阶段通过={rps.get('stage2_count')} | Top: {'; '.join(rps_items) or '暂无RPS排行'}",
            "",
            f"【当日龙虎榜重点净买 | as_of={lhb_res.as_of} | degraded={lhb_res.is_degraded}】",
            f"- 上榜总数={lhb.get('count')} | 重点: {'; '.join(lhb_items) or '暂无龙虎榜数据'}",
        ]
        return _truncate_bundle("\n".join(lines)), trace_items

    @staticmethod
    def _build_member_prompt(
        *,
        target_type: str,
        canon: Optional[str],
        stock_name: Optional[str],
        style_label: str,
        question: str,
    ) -> str:
        q_note = f"\n用户补充聚焦问题：{question.strip()}" if question.strip() else ""
        if target_type == "stock":
            return (
                f"请严格依据你已载入的【已预取的共享事实数据包】，站在「{style_label}」视角，为 {stock_name}({canon}) "
                f"出具独立实战研判与可执行「短线作战卡」。"
                f"本轮不开放工具调用，所有价格、RPS、VCP、情绪周期与排雷结论必须严格锚定事实包中的数值与 as_of 日期，"
                f"如遇缺失或降级项须如实标明。请精炼直给核心判断与作战卡，避免冗长重复推演。{q_note}"
            )
        return (
            f"请严格依据你已载入的【已预取的共享事实数据包】，站在「{style_label}」视角，对当前 A 股大盘盘面、"
            f"情绪周期与主线板块出具独立实战研判与作战定调。"
            f"本轮不开放工具调用，所有指数点位、量能、封板率、连板晋级率、昨涨停溢价与主线板块必须严格锚定事实包中的数值与 as_of 日期，"
            f"如遇缺失或降级项须如实标明。请精炼直给核心判断与作战定调，避免冗长重复推演。{q_note}"
        )

    @staticmethod
    def _build_verdict_prompt(
        *,
        target_type: str,
        canon: Optional[str],
        stock_name: Optional[str],
        question: str,
        member_results: list[dict[str, Any]],
    ) -> str:
        target_label = f"{stock_name}({canon})" if target_type == "stock" else "当日 A 股盘面"
        report_blocks: list[str] = []
        failed_notes: list[str] = []
        for m in member_results:
            tag = f"（{m['style_tag']}）" if m.get("style_tag") else ""
            if m["status"] == "completed":
                report_blocks.append(f"#### 【{m['agent_name']}{tag}】\n{m['output']}")
            else:
                failed_notes.append(f"- {m['agent_name']}{tag}（{m['agent_id']}）：未能完成研判（原因：{m.get('error') or m['status']}）")

        q_line = f"\n用户聚焦问题：{question.strip()}" if question.strip() else ""
        failed_section = (
            "\n\n【未完成/异常流派说明（请在裁决中客观注明以下流派缺席）】\n" + "\n".join(failed_notes)
            if failed_notes
            else ""
        )
        return (
            f"请对 {target_label} 的多风格并行会诊结果执行投委会终审裁决。{q_line}\n"
            f"本轮不开放工具调用，请结合【已预取的共享事实数据包】与下方各流派独立观点，"
            f"先显式比较各流派核心共识与关键分歧、核查排雷一票否决与情绪周期仓位上限（如有缺席流派须明确注明），"
            f"随后输出最终统一可执行的「短线作战卡」。请精炼直给，避免冗长重复推演。\n\n"
            f"【各流派独立研判报告】\n" + "\n\n".join(report_blocks) + failed_section
        )

    @staticmethod
    def _format_summary_markdown(
        *,
        target_type: str,
        canon: Optional[str],
        stock_name: Optional[str],
        overall_status: str,
        member_results: list[dict[str, Any]],
        verdict_result: Optional[dict[str, Any]],
    ) -> str:
        target_label = f"{stock_name}({canon})" if target_type == "stock" else "当日 A 股盘面"
        sections: list[str] = [f"## 多风格并行会诊汇总 · {target_label}"]
        if overall_status == "aborted":
            sections.append("> 本次多风格并行会诊已在执行过程中中止。")
        if verdict_result is not None:
            if verdict_result["status"] == "completed" and verdict_result["output"]:
                trunc_note = "\n\n> ⚠️ 注：裁决输出已达长度上限，可能未完全展开。" if verdict_result.get("truncated") else ""
                sections.append(f"### ★ {verdict_result['agent_name']}综合裁决\n{verdict_result['output']}{trunc_note}")
            elif verdict_result["status"] == "error":
                sections.append(f"### ★ {verdict_result['agent_name']}综合裁决\n> 裁决阶段异常：{verdict_result['error']}")

        sections.append("### 各流派独立观点")
        for m in member_results:
            tag = f"（{m['style_tag']}）" if m.get("style_tag") else ""
            if m["status"] == "completed":
                trunc_note = "\n\n> ⚠️ 注：该流派输出已达长度上限，可能未完全展开。" if m.get("truncated") else ""
                sections.append(f"#### {m['agent_name']}{tag}\n{m['output']}{trunc_note}")
            elif m["status"] == "aborted":
                partial = f"\n{m['output']}" if m["output"] else ""
                sections.append(f"#### {m['agent_name']}{tag}\n> 已中止{partial}")
            else:
                sections.append(f"#### {m['agent_name']}{tag}\n> 研判失败：{m['error']}")
        return "\n\n".join(sections)

    async def _complete_with_empty_recovery(
        self,
        *,
        scene: str,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]],
        provider_id: Optional[str],
        model: Optional[str],
        temperature: float,
        on_delta: Any,
        cancel_event: asyncio.Event,
    ) -> LlmCompletionResult:
        res = await self.llm_gateway.complete_chat(
            scene=scene,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            provider_id=provider_id,
            model=model,
            temperature=temperature,
            tool_choice_none=True,
            on_delta=on_delta,
            cancel_event=cancel_event,
        )
        if res.content.strip() or cancel_event.is_set() or not (res.truncated or res.reasoning):
            return res

        recovery_messages = [
            *messages,
            {
                "role": "user",
                "content": (
                    "你上一轮仅输出了内部思考过程且尚未给出最终中文正文。"
                    "请不要重复冗长推演，立即基于共享事实快照直接输出精炼完整的最终结论与「短线作战卡」。"
                ),
            },
        ]
        rec = await self.llm_gateway.complete_chat(
            scene=scene,
            system_prompt=system_prompt,
            messages=recovery_messages,
            tools=tools,
            provider_id=provider_id,
            model=model,
            temperature=temperature,
            tool_choice_none=True,
            on_delta=on_delta,
            cancel_event=cancel_event,
        )
        merged_usage = LlmUsage(
            prompt_tokens=int(rec.usage.prompt_tokens or res.usage.prompt_tokens or 0),
            cached_tokens=int(rec.usage.cached_tokens or res.usage.cached_tokens or 0),
            completion_tokens=int((res.usage.completion_tokens or 0) + (rec.usage.completion_tokens or 0)),
            ttft_ms=int(res.usage.ttft_ms or rec.usage.ttft_ms or 0),
            total_ms=int((res.usage.total_ms or 0) + (rec.usage.total_ms or 0)),
        )
        return LlmCompletionResult(
            provider_id=rec.provider_id or res.provider_id,
            model=rec.model or res.model,
            content=rec.content,
            reasoning=rec.reasoning or res.reasoning,
            tool_calls=rec.tool_calls,
            usage=merged_usage,
            finish_reason=rec.finish_reason or res.finish_reason,
            truncated=bool(rec.truncated),
        )

    async def run_panel(
        self,
        *,
        target_type: Literal["stock", "market"],
        ts_code: Optional[str] = None,
        question: str = "",
        style_agent_ids: Optional[list[str]] = None,
        include_verdict: bool = True,
        session_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> dict[str, Any]:
        if target_type not in ("stock", "market"):
            raise ValueError(f"不支持的会诊目标类型: {target_type}")

        canon: Optional[str] = None
        stock_name: Optional[str] = None
        if target_type == "stock":
            if not ts_code or not str(ts_code).strip():
                raise ValueError("stock 模式必须提供有效的 ts_code")
            canon = normalize_ts_code(str(ts_code))

        if style_agent_ids is None:
            raw_ids = list(DEFAULT_PANEL_STYLE_IDS)
        else:
            raw_ids = [str(x).strip() for x in style_agent_ids if str(x).strip()]
        dedup_ids = list(dict.fromkeys(raw_ids))
        if len(dedup_ids) < 2 or len(dedup_ids) > 4:
            raise ValueError("style_agent_ids 必须包含 2 到 4 个不重复流派 Agent")

        style_agents: list[dict[str, Any]] = []
        for aid in dedup_ids:
            agent = await self.sqlite.get_agent(aid)
            if agent is None:
                raise ValueError(f"无效的会诊流派 Agent: {aid}")
            style_agents.append(agent)

        verdict_agent: Optional[dict[str, Any]] = None
        if include_verdict:
            verdict_agent = (await self.sqlite.get_agent("chief_editor")) or (await self.sqlite.get_agent("master"))
            if verdict_agent is None:
                raise ValueError("缺少投研主编 Agent (chief_editor)")

        sess: Optional[dict[str, Any]] = None
        if session_id is not None:
            sess = await self.sqlite.get_chat_session(session_id)
            if sess is None:
                raise KeyError(f"Session {session_id} not found")

        # Fail fast BEFORE Stage 1 or writing session user_msg if zero LLM candidates exist
        if hasattr(self.llm_gateway, "resolve_candidates"):
            cand_lists = await asyncio.gather(
                *(
                    self.llm_gateway.resolve_candidates(
                        str(ag.get("scene") or "stock_deep_research"),
                        provider_id=ag.get("provider_id"),
                        model=ag.get("model"),
                    )
                    for ag in style_agents
                )
            )
            if not any(cand_lists):
                raise LlmUnavailableError("尚未配置已启用的大模型供应商，请前往「系统设置 → 大模型网关」添加并启用模型。")

        if target_type == "stock" and canon is not None:
            st = await self.warehouse.get_stock(canon)
            stock_name = st.name if st else canon

        rid = run_id or f"run_panel_{uuid.uuid4().hex[:12]}"
        tok = CancellationToken()
        self._active_tokens[rid] = tok
        self._active_tasks[rid] = set()
        if session_id:
            self._session_runs.setdefault(session_id, set()).add(rid)

        panel_t0 = time.perf_counter()
        snapshot_trace: list[dict[str, Any]] = []
        snapshot_latency_ms = 0
        shared_fact_snapshot = ""
        member_results: list[dict[str, Any]] = []
        verdict_result: Optional[dict[str, Any]] = None
        user_msg: Optional[dict[str, Any]] = None
        overall_status = "completed"
        style_labels = " / ".join(a.get("style_tag") or a["name"] for a in style_agents)
        target_label = f"{stock_name}({canon})" if target_type == "stock" else "大盘盘面"
        user_prompt_text = f"【多风格并行会诊】{target_label}（{style_labels}）" + (
            f"：{question.strip()}" if question.strip() else ""
        )

        try:
            await self._emit(
                "panel_started",
                {
                    "run_id": rid,
                    "session_id": session_id,
                    "target_type": target_type,
                    "ts_code": canon,
                    "stock_name": stock_name,
                    "style_agent_ids": [a["agent_id"] for a in style_agents],
                    "include_verdict": include_verdict,
                },
            )

            # ---------- Stage 1: Single Deterministic Prefetch ----------
            stage1_t0 = time.perf_counter()

            async def _do_stage1() -> tuple[str, list[dict[str, Any]], Optional[str]]:
                if target_type == "stock":
                    assert canon is not None
                    if self.builtin_provider is not None:
                        snap, trace, meta = await self.builtin_provider.build_stock_snapshot_bundle(canon)
                        return _truncate_bundle(snap), trace, str(meta.get("stock_name") or stock_name or canon)
                    snap, trace, meta = await self._prefetch_stock_fallback(canon)
                    return snap, trace, str(meta.get("stock_name") or stock_name or canon)
                snap, trace = await self._prefetch_market_bundle()
                return snap, trace, None

            stage1_task = asyncio.create_task(_do_stage1())
            self._active_tasks[rid].add(stage1_task)
            try:
                shared_fact_snapshot, snapshot_trace, resolved_name = await stage1_task
                if resolved_name:
                    stock_name = resolved_name
                    target_label = f"{stock_name}({canon})"
                    user_prompt_text = f"【多风格并行会诊】{target_label}（{style_labels}）" + (
                        f"：{question.strip()}" if question.strip() else ""
                    )
            except asyncio.CancelledError:
                overall_status = "aborted"
            finally:
                self._active_tasks.get(rid, set()).discard(stage1_task)

            snapshot_latency_ms = int((time.perf_counter() - stage1_t0) * 1000)

            if tok.is_cancelled or overall_status == "aborted":
                overall_status = "aborted"
            else:
                await self._emit(
                    "panel_snapshot_ready",
                    {
                        "run_id": rid,
                        "session_id": session_id,
                        "target_type": target_type,
                        "ts_code": canon,
                        "stock_name": stock_name,
                        "snapshot_trace": snapshot_trace,
                        "snapshot_latency_ms": snapshot_latency_ms,
                        "degraded_count": sum(1 for item in snapshot_trace if item.get("is_degraded")),
                        "snapshot_chars": len(shared_fact_snapshot),
                    },
                )

                if session_id and sess is not None:
                    existing_all = await self.sqlite.list_chat_messages(session_id, active_only=False)
                    if not existing_all and sess.get("title") in ("新投研会话", "新会话", ""):
                        auto_title = f"多风格会诊·{stock_name or '大盘盘面'}"[:28]
                        await self.sqlite.update_chat_session(session_id, title=auto_title)
                    user_msg = await self.sqlite.append_chat_message(
                        session_id=session_id,
                        role="user",
                        content=user_prompt_text,
                    )

                # ---------- Stage 2: Parallel Tool-Free Style Reasoning ----------
                now_dt = datetime.now(SHANGHAI_TZ)
                rctx = RuntimeContext(
                    current_dt=now_dt,
                    market_session=self.calendar.get_session(now_dt),
                    page_title="多风格并行会诊",
                    active_stock_code=canon,
                    active_stock_name=stock_name,
                )

                partial_chunks_by_id: dict[str, list[str]] = {a["agent_id"]: [] for a in style_agents}
                start_times_by_id: dict[str, float] = {}
                llm_unavail_flags: dict[str, LlmUnavailableError] = {}

                async def _run_member(agent: dict[str, Any]) -> dict[str, Any]:
                    aid = agent["agent_id"]
                    aname = agent["name"]
                    style_tag = str(agent.get("style_tag") or "")
                    style_label = style_tag or aname
                    member_cfg = {**agent, "tools": [], "max_steps": 1}
                    member_input = self._build_member_prompt(
                        target_type=target_type,
                        canon=canon,
                        stock_name=stock_name,
                        style_label=style_label,
                        question=question,
                    )
                    built: BuiltPrompt = self.prompt_builder.build(
                        agent=member_cfg,
                        history=[],
                        user_input=member_input,
                        runtime_ctx=rctx,
                        shared_fact_snapshot=shared_fact_snapshot,
                    )

                    await self._emit(
                        "panel_member_started",
                        {
                            "run_id": rid,
                            "session_id": session_id,
                            "member_agent_id": aid,
                            "agent_name": aname,
                            "style_tag": style_tag,
                        },
                    )
                    m_t0 = time.perf_counter()
                    start_times_by_id[aid] = m_t0
                    chunks = partial_chunks_by_id[aid]

                    async def _on_delta(kind: str, chunk: str) -> None:
                        if kind == "text":
                            chunks.append(chunk)
                        await self._emit(
                            "panel_member_delta",
                            {
                                "run_id": rid,
                                "session_id": session_id,
                                "member_agent_id": aid,
                                "kind": kind,
                                "chunk": chunk,
                            },
                        )

                    member_timeout = float(agent.get("timeout_seconds") or 90)
                    temperature = 0.2 if agent.get("temperature") is None else float(agent["temperature"])
                    try:
                        res = await asyncio.wait_for(
                            self._complete_with_empty_recovery(
                                scene=str(agent.get("scene") or "stock_deep_research"),
                                system_prompt=built.system_prompt,
                                messages=built.messages,
                                tools=built.tools or None,
                                provider_id=agent.get("provider_id"),
                                model=agent.get("model"),
                                temperature=temperature,
                                on_delta=_on_delta,
                                cancel_event=tok.event,
                            ),
                            timeout=member_timeout,
                        )
                        latency_ms = int((time.perf_counter() - m_t0) * 1000)
                        usage = _usage_from_completion(res)
                        output = res.content.strip()
                        if output:
                            member_item = {
                                "agent_id": aid,
                                "agent_name": aname,
                                "style_tag": style_tag,
                                "status": "completed",
                                "output": output,
                                "usage": usage,
                                "latency_ms": latency_ms,
                                "truncated": bool(res.truncated),
                                "error": "",
                            }
                        else:
                            member_item = {
                                "agent_id": aid,
                                "agent_name": aname,
                                "style_tag": style_tag,
                                "status": "error",
                                "output": "",
                                "usage": usage,
                                "latency_ms": latency_ms,
                                "truncated": bool(res.truncated),
                                "error": (
                                    "模型在思考阶段耗尽输出上限，未返回有效正文"
                                    if res.truncated
                                    else "模型返回空正文"
                                ),
                            }
                    except asyncio.CancelledError:
                        raise
                    except asyncio.TimeoutError:
                        latency_ms = int((time.perf_counter() - m_t0) * 1000)
                        member_item = {
                            "agent_id": aid,
                            "agent_name": aname,
                            "style_tag": style_tag,
                            "status": "error",
                            "output": "".join(chunks).strip(),
                            "usage": _empty_usage(),
                            "latency_ms": latency_ms,
                            "truncated": False,
                            "error": f"流派推理超时（{int(member_timeout)}s）",
                        }
                    except Exception as exc:
                        if isinstance(exc, LlmUnavailableError):
                            llm_unavail_flags[aid] = exc
                        logger.warning("Panel member %s failed (%s): %s", aid, rid, exc)
                        latency_ms = int((time.perf_counter() - m_t0) * 1000)
                        member_item = {
                            "agent_id": aid,
                            "agent_name": aname,
                            "style_tag": style_tag,
                            "status": "error",
                            "output": "".join(chunks).strip(),
                            "usage": _empty_usage(),
                            "latency_ms": latency_ms,
                            "truncated": False,
                            "error": str(exc) or exc.__class__.__name__,
                        }

                    await self._emit(
                        "panel_member_done",
                        {
                            "run_id": rid,
                            "session_id": session_id,
                            "member_agent_id": aid,
                            "agent_name": aname,
                            "style_tag": style_tag,
                            "status": member_item["status"],
                            "output": member_item["output"],
                            "usage": member_item["usage"],
                            "latency_ms": member_item["latency_ms"],
                            "truncated": bool(member_item.get("truncated", False)),
                            "error": member_item["error"],
                        },
                    )
                    return member_item

                child_tasks = [] if tok.is_cancelled else [asyncio.create_task(_run_member(ag)) for ag in style_agents]
                for ct in child_tasks:
                    self._active_tasks[rid].add(ct)

                if child_tasks:
                    try:
                        raw_results = await asyncio.gather(*child_tasks, return_exceptions=True)
                    finally:
                        pending = [ct for ct in child_tasks if not ct.done()]
                        for ct in pending:
                            ct.cancel()
                        if pending:
                            await asyncio.gather(*pending, return_exceptions=True)
                        for ct in child_tasks:
                            self._active_tasks.get(rid, set()).discard(ct)
                else:
                    raw_results = []
                    overall_status = "aborted"

                for ag, item in zip(style_agents, raw_results):
                    aid = ag["agent_id"]
                    aname = ag["name"]
                    style_tag = str(ag.get("style_tag") or "")
                    if isinstance(item, BaseException):
                        if isinstance(item, asyncio.CancelledError):
                            m_t0 = start_times_by_id.get(aid, panel_t0)
                            aborted_item = {
                                "agent_id": aid,
                                "agent_name": aname,
                                "style_tag": style_tag,
                                "status": "aborted",
                                "output": "".join(partial_chunks_by_id.get(aid, [])).strip(),
                                "usage": _empty_usage(),
                                "latency_ms": int((time.perf_counter() - m_t0) * 1000),
                                "truncated": False,
                                "error": "",
                            }
                            member_results.append(aborted_item)
                            await self._emit(
                                "panel_member_done",
                                {
                                    "run_id": rid,
                                    "session_id": session_id,
                                    "member_agent_id": aid,
                                    "agent_name": aname,
                                    "style_tag": style_tag,
                                    "status": "aborted",
                                    "output": aborted_item["output"],
                                    "usage": aborted_item["usage"],
                                    "latency_ms": aborted_item["latency_ms"],
                                    "truncated": False,
                                    "error": "",
                                },
                            )
                        else:
                            member_results.append(
                                {
                                    "agent_id": aid,
                                    "agent_name": aname,
                                    "style_tag": style_tag,
                                    "status": "error",
                                    "output": "",
                                    "usage": _empty_usage(),
                                    "latency_ms": 0,
                                    "truncated": False,
                                    "error": str(item) or item.__class__.__name__,
                                }
                            )
                    else:
                        member_results.append(item)

                if tok.is_cancelled or overall_status == "aborted" or any(m["status"] == "aborted" for m in member_results):
                    overall_status = "aborted"
                else:
                    completed_members = [m for m in member_results if m["status"] == "completed"]
                    if not completed_members:
                        if len(llm_unavail_flags) == len(style_agents):
                            if user_msg is not None:
                                await self.sqlite.delete_chat_message(int(user_msg["id"]))
                                user_msg = None
                            raise next(iter(llm_unavail_flags.values()))
                        overall_status = "error"

                    # ---------- Stage 3: Chief Editor Consensus Verdict ----------
                    if include_verdict and verdict_agent is not None and completed_members and not tok.is_cancelled:
                        v_aid = verdict_agent["agent_id"]
                        v_name = verdict_agent["name"]
                        verdict_cfg = {**verdict_agent, "tools": [], "max_steps": 1}
                        verdict_input = self._build_verdict_prompt(
                            target_type=target_type,
                            canon=canon,
                            stock_name=stock_name,
                            question=question,
                            member_results=member_results,
                        )
                        v_built = self.prompt_builder.build(
                            agent=verdict_cfg,
                            history=[],
                            user_input=verdict_input,
                            runtime_ctx=rctx,
                            shared_fact_snapshot=shared_fact_snapshot,
                        )
                        v_chunks: list[str] = []

                        async def _on_verdict_delta(kind: str, chunk: str) -> None:
                            if kind == "text":
                                v_chunks.append(chunk)
                            await self._emit(
                                "panel_verdict_delta",
                                {
                                    "run_id": rid,
                                    "session_id": session_id,
                                    "agent_id": v_aid,
                                    "kind": kind,
                                    "chunk": chunk,
                                },
                            )

                        v_timeout = float(verdict_agent.get("timeout_seconds") or 120)
                        v_temp = 0.2 if verdict_agent.get("temperature") is None else float(verdict_agent["temperature"])
                        v_t0 = time.perf_counter()

                        async def _do_verdict() -> LlmCompletionResult:
                            return await asyncio.wait_for(
                                self._complete_with_empty_recovery(
                                    scene=str(verdict_agent.get("scene") or "stock_deep_research"),
                                    system_prompt=v_built.system_prompt,
                                    messages=v_built.messages,
                                    tools=v_built.tools or None,
                                    provider_id=verdict_agent.get("provider_id"),
                                    model=verdict_agent.get("model"),
                                    temperature=v_temp,
                                    on_delta=_on_verdict_delta,
                                    cancel_event=tok.event,
                                ),
                                timeout=v_timeout,
                            )

                        verdict_task = asyncio.create_task(_do_verdict())
                        self._active_tasks[rid].add(verdict_task)
                        try:
                            v_res = await verdict_task
                            v_latency = int((time.perf_counter() - v_t0) * 1000)
                            v_output = v_res.content.strip()
                            if v_output:
                                verdict_result = {
                                    "agent_id": v_aid,
                                    "agent_name": v_name,
                                    "status": "completed",
                                    "output": v_output,
                                    "usage": _usage_from_completion(v_res),
                                    "latency_ms": v_latency,
                                    "truncated": bool(v_res.truncated),
                                    "error": "",
                                }
                            else:
                                verdict_result = {
                                    "agent_id": v_aid,
                                    "agent_name": v_name,
                                    "status": "error",
                                    "output": "",
                                    "usage": _usage_from_completion(v_res),
                                    "latency_ms": v_latency,
                                    "truncated": bool(v_res.truncated),
                                    "error": (
                                        "主编裁决在思考阶段耗尽输出上限，未返回有效正文"
                                        if v_res.truncated
                                        else "主编裁决返回空正文"
                                    ),
                                }
                        except asyncio.CancelledError:
                            overall_status = "aborted"
                            verdict_result = None
                        except asyncio.TimeoutError:
                            verdict_result = {
                                "agent_id": v_aid,
                                "agent_name": v_name,
                                "status": "error",
                                "output": "".join(v_chunks).strip(),
                                "usage": _empty_usage(),
                                "latency_ms": int((time.perf_counter() - v_t0) * 1000),
                                "truncated": False,
                                "error": f"主编裁决超时（{int(v_timeout)}s）",
                            }
                        except Exception as exc:
                            logger.warning("Panel verdict failed (%s): %s", rid, exc)
                            verdict_result = {
                                "agent_id": v_aid,
                                "agent_name": v_name,
                                "status": "error",
                                "output": "".join(v_chunks).strip(),
                                "usage": _empty_usage(),
                                "latency_ms": int((time.perf_counter() - v_t0) * 1000),
                                "truncated": False,
                                "error": str(exc) or exc.__class__.__name__,
                            }
                        finally:
                            self._active_tasks.get(rid, set()).discard(verdict_task)

            total_prompt = sum(int(m["usage"].get("prompt_tokens", 0)) for m in member_results) + (
                int(verdict_result["usage"].get("prompt_tokens", 0)) if verdict_result else 0
            )
            total_cached = sum(int(m["usage"].get("cached_tokens", 0)) for m in member_results) + (
                int(verdict_result["usage"].get("cached_tokens", 0)) if verdict_result else 0
            )
            total_completion = sum(int(m["usage"].get("completion_tokens", 0)) for m in member_results) + (
                int(verdict_result["usage"].get("completion_tokens", 0)) if verdict_result else 0
            )
            total_cache_rate = round(min(100.0, total_cached / total_prompt * 100.0), 1) if total_prompt > 0 else 0.0
            total_latency_ms = int((time.perf_counter() - panel_t0) * 1000)

            total_usage = {
                "prompt_tokens": total_prompt,
                "cached_tokens": total_cached,
                "completion_tokens": total_completion,
                "cache_hit_rate": total_cache_rate,
                "total_latency_ms": total_latency_ms,
            }

            summary_markdown = self._format_summary_markdown(
                target_type=target_type,
                canon=canon,
                stock_name=stock_name,
                overall_status=overall_status,
                member_results=member_results,
                verdict_result=verdict_result,
            )

            err_parts = [f"{m['agent_id']}:{m['error']}" for m in member_results if m.get("error")]
            if verdict_result and verdict_result.get("error"):
                err_parts.append(f"{verdict_result['agent_id']}:{verdict_result['error']}")
            err_summary = "; ".join(err_parts)

            await self.sqlite.save_agent_run(
                run_id=rid,
                agent_id="panel_consensus",
                session_id=session_id,
                prompt=user_prompt_text,
                output=summary_markdown,
                status=overall_status,
                steps_used=len(member_results) + (1 if verdict_result else 0),
                tool_trace=snapshot_trace,
                usage=total_usage,
                error=err_summary,
            )

            if session_id and user_msg is not None:
                await self.sqlite.append_chat_message(
                    session_id=session_id,
                    role="assistant",
                    content=summary_markdown,
                    agent_id="panel_consensus",
                    tool_trace=snapshot_trace,
                )
                await self.sqlite.update_chat_session(
                    session_id,
                    last_prompt_tokens=total_prompt,
                    last_cached_tokens=total_cached,
                    last_cache_hit_rate=total_cache_rate,
                )

            payload = {
                "run_id": rid,
                "status": overall_status,
                "target_type": target_type,
                "ts_code": canon,
                "stock_name": stock_name,
                "snapshot_trace": snapshot_trace,
                "snapshot_latency_ms": snapshot_latency_ms,
                "members": member_results,
                "verdict": verdict_result,
                "total_usage": total_usage,
            }

            if overall_status == "aborted":
                await self._emit("panel_aborted", {**payload, "session_id": session_id})
            else:
                await self._emit("panel_done", {**payload, "session_id": session_id})

            return payload
        finally:
            for t in list(self._active_tasks.get(rid, ())):
                if not t.done():
                    t.cancel()
            self._active_tasks.pop(rid, None)
            self._active_tokens.pop(rid, None)
            if session_id and session_id in self._session_runs:
                self._session_runs[session_id].discard(rid)
                if not self._session_runs[session_id]:
                    self._session_runs.pop(session_id, None)
