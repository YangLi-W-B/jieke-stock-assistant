from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

from app.ai.context_manager import ContextManager
from app.ai.llm_gateway import LlmGateway, LlmUnavailableError
from app.ai.prompt_builder import RuntimeContext
from app.ai.runner import AgentRunResult, AgentRunner
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.rules import normalize_ts_code
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore

_MENTION_RE = re.compile(r"@([\w\u4e00-\u9fa5]+)")


class ChatService:
    """Multi-session Master Copilot & specialized @subagent orchestration + one-click Market/Stock/Anomaly AI."""

    def __init__(
        self,
        runner: AgentRunner,
        context_manager: ContextManager,
        llm_gateway: LlmGateway,
        sqlite: SQLiteStore,
        warehouse: DuckDBWarehouse,
        calendar: TradingCalendar,
    ) -> None:
        self.runner = runner
        self.context_manager = context_manager
        self.llm_gateway = llm_gateway
        self.sqlite = sqlite
        self.warehouse = warehouse
        self.calendar = calendar

    async def resolve_agent_for_message(self, content: str, default_agent_id: str = "master") -> dict[str, Any]:
        agents = await self.sqlite.list_agents()
        by_id = {a["agent_id"]: a for a in agents}
        by_mention = {a["mention_key"]: a for a in agents if a.get("mention_key")}
        by_name = {a["name"]: a for a in agents}

        for m in _MENTION_RE.findall(content):
            if m in by_mention:
                return by_mention[m]
            if m in by_id:
                return by_id[m]
            if m in by_name:
                return by_name[m]

        return by_id.get(default_agent_id) or by_id.get("master") or agents[0]

    async def get_session_detail(self, session_id: str) -> Optional[dict[str, Any]]:
        sess = await self.sqlite.get_chat_session(session_id)
        if sess is None:
            return None
        messages = await self.sqlite.list_chat_messages(session_id, active_only=False)
        token_stats = await self.context_manager.estimate_session_tokens(session_id)
        return {
            "session": sess,
            "messages": messages,
            "diagnostics": {
                "estimated_tokens": token_stats["tokens"],
                "high_watermark": token_stats["high_watermark"],
                "low_watermark": token_stats["low_watermark"],
                "watermark_pct": token_stats["ratio_pct"],
                "compacted_count": sess["compacted_count"],
                "compaction_anchor": sess["compaction_anchor"],
                "last_prompt_tokens": sess["last_prompt_tokens"],
                "last_cached_tokens": sess["last_cached_tokens"],
                "last_cache_hit_rate": sess["last_cache_hit_rate"],
                "last_ttft_ms": sess["last_ttft_ms"],
            },
        }

    async def send_message(
        self,
        *,
        session_id: str,
        content: str,
        page_title: Optional[str] = None,
        active_stock_code: Optional[str] = None,
        active_stock_name: Optional[str] = None,
        agent_id_override: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> dict[str, Any]:
        sess = await self.sqlite.get_chat_session(session_id)
        if sess is None:
            raise KeyError(f"Session {session_id} not found")

        agent = await self.resolve_agent_for_message(content, agent_id_override or sess["agent_id"])
        # Fail fast before writing user_msg or auto-titling if zero LLM providers are available
        candidates = await self.llm_gateway.resolve_candidates(
            str(agent.get("scene") or "master_chat"),
            provider_id=agent.get("provider_id"),
            model=agent.get("model"),
        )
        if not candidates:
            raise LlmUnavailableError("尚未配置已启用的大模型供应商，请前往「系统设置 → 大模型网关」添加并启用模型。")

        # Auto-title first user message
        existing_all = await self.sqlite.list_chat_messages(session_id, active_only=False)
        if not existing_all and sess["title"] in ("新投研会话", "新会话", ""):
            auto_title = content.strip().replace("\n", " ")[:28]
            await self.sqlite.update_chat_session(session_id, title=auto_title)

        # Dual-watermark hysteresis check BEFORE appending new turn (preserves Append-Only below threshold)
        compact_report = await self.context_manager.maybe_compact(session_id, llm_gateway=self.llm_gateway, force=False)
        if compact_report.get("compacted"):
            await self.runner._emit(
                "compacted",
                {
                    "session_id": session_id,
                    "tokens_before": compact_report["tokens_before"],
                    "tokens_after": compact_report["tokens_after"],
                },
            )

        sess = (await self.sqlite.get_chat_session(session_id)) or sess
        active_history = await self.sqlite.list_chat_messages(session_id, active_only=True)

        now = datetime.now(SHANGHAI_TZ)
        canon_code = None
        stock_name = active_stock_name
        if active_stock_code:
            try:
                canon_code = normalize_ts_code(active_stock_code)
                if not stock_name:
                    st = await self.warehouse.get_stock(canon_code)
                    stock_name = st.name if st else None
            except ValueError:
                canon_code = None

        rctx = RuntimeContext(
            current_dt=now,
            market_session=self.calendar.get_session(now),
            page_title=page_title,
            active_stock_code=canon_code,
            active_stock_name=stock_name,
        )

        user_msg = await self.sqlite.append_chat_message(session_id=session_id, role="user", content=content)

        try:
            res: AgentRunResult = await self.runner.run(
                agent=agent,
                user_input=content,
                session_id=session_id,
                history=active_history,
                compaction_anchor=sess.get("compaction_anchor", ""),
                runtime_ctx=rctx,
                run_id=run_id,
            )
        except LlmUnavailableError:
            await self.sqlite.delete_chat_message(int(user_msg["id"]))
            raise

        assistant_msg = await self.sqlite.append_chat_message(
            session_id=session_id,
            role="assistant",
            content=res.output,
            agent_id=agent["agent_id"],
            tool_trace=res.tool_trace,
        )
        await self.sqlite.update_chat_session(
            session_id,
            last_prompt_tokens=int(res.usage.get("prompt_tokens", 0)),
            last_cached_tokens=int(res.usage.get("cached_tokens", 0)),
            last_cache_hit_rate=float(res.usage.get("cache_hit_rate", 0.0)),
            last_ttft_ms=int(res.usage.get("ttft_ms", 0)),
        )
        detail = await self.get_session_detail(session_id)
        return {
            "run_id": res.run_id,
            "status": res.status,
            "agent_id": agent["agent_id"],
            "agent_name": agent["name"],
            "user_message": user_msg,
            "assistant_message": assistant_msg,
            "usage": res.usage,
            "truncated": res.truncated,
            "diagnostics": detail["diagnostics"] if detail else {},
        }

    async def _resolve_agent_or_raise(
        self,
        agent_id: Optional[str],
        default_agent_id: str,
        *,
        secondary_fallback: Optional[str] = None,
    ) -> dict[str, Any]:
        if agent_id is not None and agent_id.strip():
            aid = agent_id.strip()
            agent = await self.sqlite.get_agent(aid)
            if agent is None:
                raise KeyError(f"Agent {aid} not found")
            return agent
        agent = await self.sqlite.get_agent(default_agent_id)
        if agent is None and secondary_fallback:
            agent = await self.sqlite.get_agent(secondary_fallback)
        assert agent is not None
        return agent

    async def run_market_analysis(
        self,
        *,
        focus: str = "",
        agent_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> AgentRunResult:
        agent = await self._resolve_agent_or_raise(agent_id, "market_sentiment", secondary_fallback="master")
        prompt = (
            "请基于可验证的盘面指数、两市量能、连板高度、资金流向与强势板块，按你的实战方法论与输出契约给出精炼的 A 股盘面研判。"
            "引用工具的交易日和数据状态，明确样本范围和缺失项，分清实时与历史行情，给出关键风险与证伪线。"
        )
        if focus.strip():
            prompt += f" 重点关注：{focus.strip()}。"
        return await self.runner.run(agent=agent, user_input=prompt, run_id=run_id)

    async def run_stock_report(
        self,
        ts_code: str,
        *,
        mode: str = "full",
        agent_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> AgentRunResult:
        canon = normalize_ts_code(ts_code)
        st = await self.warehouse.get_stock(canon)
        sname = st.name if st else canon
        if agent_id is not None and agent_id.strip():
            agent = await self._resolve_agent_or_raise(agent_id, "chief_editor")
            style_label = agent.get("style_tag") or agent.get("name") or agent["agent_id"]
            prompt = (
                f"请从「{style_label}」视角，为 {sname}({canon}) 生成实战短线研判与可执行作战卡："
                f"结合大盘情绪、所属板块联动、量价关键点/VCP、筹码与排雷情况，给出明确的触发条件、硬性止损、目标位盈亏比与证伪红线。"
            )
        elif mode == "financial":
            agent = await self._resolve_agent_or_raise(None, "fundamental_strategy")
            prompt = f"请深入解读 {sname}({canon}) 的最新营收与盈利财务表现、主营业务结构及潜在业绩催化与证伪风险。"
        elif mode == "news":
            agent = await self._resolve_agent_or_raise(None, "fundamental_strategy")
            prompt = f"请检索 {sname}({canon}) 近期最新快讯与公司公告，提炼核心催化利好与潜在风险点。"
        else:
            agent = await self._resolve_agent_or_raise(None, "chief_editor")
            prompt = f"请为 {sname}({canon}) 生成全维度投研诊断报告：涵盖实时量价技术面、筹码支撑阻力、营收财报质量、近期龙虎榜/新闻催化，以及明确的多空风险与证伪条件。"
        now = datetime.now(SHANGHAI_TZ)
        rctx = RuntimeContext(
            current_dt=now,
            market_session=self.calendar.get_session(now),
            page_title="个股深度研究抽屉",
            active_stock_code=canon,
            active_stock_name=sname,
        )
        return await self.runner.run(agent=agent, user_input=prompt, runtime_ctx=rctx, run_id=run_id)

    async def run_anomaly_attribution(self, event_id: str, *, run_id: Optional[str] = None) -> dict[str, Any]:
        ev = await self.sqlite.get_anomaly_event(event_id)
        if ev is None:
            raise KeyError(f"Anomaly event {event_id} not found")
        agent = (await self.sqlite.get_agent("stock_technical")) or (await self.sqlite.get_agent("master"))
        assert agent is not None
        # Use fast attribution scene override for quick intraday turnaround
        fast_agent = {**agent, "scene": "fast_attribution", "max_steps": 3}
        prompt = (
            f"盘中异动触发：{ev['summary']}（规则：{ev['rule_type']}，时间：{ev['triggered_at']}）。"
            f"请结合该标的实时盘口、所属板块强弱及最新快讯，用 3–5 句简洁要点给出即时异动归因与追高/承接风控提示。"
        )
        now = datetime.now(SHANGHAI_TZ)
        rctx = RuntimeContext(
            current_dt=now,
            market_session=self.calendar.get_session(now),
            page_title="盘中异动归因",
            active_stock_code=ev.get("ts_code"),
            active_stock_name=ev.get("name"),
        )
        res = await self.runner.run(agent=fast_agent, user_input=prompt, runtime_ctx=rctx, run_id=run_id)
        await self.sqlite.update_anomaly_attribution(event_id, res.output)
        return {"event_id": event_id, "run_id": res.run_id, "attribution": res.output, "tool_trace": res.tool_trace}
