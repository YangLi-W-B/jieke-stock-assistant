from __future__ import annotations

import json
from typing import Any

from app.ai.llm_gateway import LlmGateway, LlmUnavailableError
from app.storage.sqlite import SQLiteStore
from app.timemachine.models import (
    CoachExplainAnalogRequest,
    CoachExplainDrillRequest,
    CoachExplainResponse,
    ReviewNoteUpdateRequest,
)
from app.timemachine.store import TimeMachineStore

_UNCONFIGURED_MSG = (
    "未配置大模型 API Key，所有本地比对、扇形统计与盲测复盘仍可 0 Token 完整使用；"
    "如需 AI 教练点评请前往「系统设置 → 大模型网关」配置并启用模型。"
)


class CoachUnconfiguredError(RuntimeError):
    """Raised when user triggers on-demand AI coach without any configured LLM provider."""

    code = "LLM_UNCONFIGURED"

    def __init__(self, message: str = _UNCONFIGURED_MSG) -> None:
        super().__init__(message)
        self.message = message


class CoachService:
    """Single-shot, low-token, strictly on-demand AI coach for K-line TimeMachine."""

    def __init__(
        self,
        llm_gateway: LlmGateway,
        sqlite: SQLiteStore,
        store: TimeMachineStore,
    ) -> None:
        self.llm_gateway = llm_gateway
        self.sqlite = sqlite
        self.store = store

    async def _resolve_persona(self, agent_id: str) -> tuple[str, str, str]:
        target_id = (agent_id or "master").strip() or "master"
        agent = await self.sqlite.get_agent(target_id)
        if agent is None and target_id != "master":
            agent = await self.sqlite.get_agent("master")
        if agent is None:
            return (
                "master",
                "短线总教官",
                "你是资深 A 股短线量价与交易复盘教练，语言精炼、直击要害，只基于给定的结构化数据做判断，绝不编造未提供的数据。",
            )
        role_excerpt = str(agent.get("role_prompt") or "").strip()[:400]
        rubric_excerpt = str(agent.get("rubric_prompt") or "").strip()[:300]
        sys_prompt = (
            f"你是 Alpha·A 的「{agent['name']}」。请保持以下流派视角，用简明、高密度的中文给出单次复盘点评，"
            f"严禁编造输入 JSON 中不存在的数字或公告：\n{role_excerpt}\n{rubric_excerpt}"
        ).strip()
        return str(agent["agent_id"]), str(agent["name"]), sys_prompt

    async def explain_analog(self, req: CoachExplainAnalogRequest) -> CoachExplainResponse:
        agent_id, agent_name, sys_prompt = await self._resolve_persona(req.agent_id)
        horizon_key = f"return_{req.horizon}d"

        def _ret_val(item: dict[str, Any]) -> float:
            val = item.get(horizon_key)
            if val is None:
                val = item.get("return_10d", item.get("return_5d", 0.0))
            try:
                return float(val)
            except (TypeError, ValueError):
                return 0.0

        sorted_cases = sorted(req.cases, key=_ret_val, reverse=True)
        top_winners = sorted_cases[:3]
        top_losers = list(reversed(sorted_cases[-3:])) if len(sorted_cases) > 3 else []

        def _compact_case(c: dict[str, Any]) -> dict[str, Any]:
            return {
                "ts_code": c.get("ts_code"),
                "name": c.get("stock_name"),
                "industry": c.get("industry"),
                "window": f"{c.get('start_date')}~{c.get('end_date')}",
                "similarity": c.get("similarity"),
                "shape_sim": c.get("shape_sim"),
                "volume_sim": c.get("volume_sim"),
                "ma_sim": c.get("ma_sim"),
                "return_5d": c.get("return_5d"),
                "return_10d": c.get("return_10d"),
                "return_20d": c.get("return_20d"),
                "max_drawdown_20d": c.get("max_drawdown_20d"),
            }

        digest = {
            "target": {
                "ts_code": req.ts_code,
                "stock_name": req.stock_name,
                "end_date": req.end_date,
                "window_size": req.window_size,
                "horizon": req.horizon,
            },
            "horizon_stats": req.horizon_stats,
            "top_winning_analogs": [_compact_case(c) for c in top_winners],
            "top_losing_analogs": [_compact_case(c) for c in top_losers],
        }
        user_prompt = (
            "以下是本地多维相似 K 线比对的结构化摘要。请用 3 段清晰 Markdown（总字数控制在 450 字内）拆解：\n"
            "1. **共性结构与赔率特征**（结合胜率、盈亏比、回撤一句话定性当前形态的赔率）；\n"
            "2. **赢家分身 vs 输家分身的分水岭**（量能、均线位置或行业特征上哪一点最容易决定真突破 vs 假突破）；\n"
            "3. **当下最需紧盯的证伪信号与操作纪律**（给出 2 条可执行的观察点）。\n\n"
            f"```json\n{json.dumps(digest, ensure_ascii=False)}\n```"
        )

        try:
            res = await self.llm_gateway.complete_chat(
                scene="fast_attribution",
                system_prompt=sys_prompt,
                messages=[{"role": "user", "content": user_prompt}],
                max_tokens=1200,
                tool_choice_none=True,
                temperature=0.3,
            )
        except LlmUnavailableError as exc:
            raise CoachUnconfiguredError() from exc

        content = (res.content or res.reasoning or "").strip()
        return CoachExplainResponse(
            agent_id=agent_id,
            agent_name=agent_name,
            content=content,
            prompt_tokens=res.usage.prompt_tokens,
            completion_tokens=res.usage.completion_tokens,
            model=res.model,
        )

    async def explain_drill(
        self, drill_id: str, req: CoachExplainDrillRequest
    ) -> CoachExplainResponse:
        drill = await self.store.get_drill(drill_id)
        if drill is None:
            raise LookupError(f"未找到盲测记录：{drill_id}")
        if drill["status"] != "revealed":
            raise ValueError("请先提交判断并揭晓走势后，再触发 AI 教练复盘点评。")

        agent_id, agent_name, sys_prompt = await self._resolve_persona(req.agent_id)
        raw_ctx = dict(drill.get("context_pack") or {})
        announcements = [
            {"date": a.get("display_date"), "title": a.get("title")}
            for a in (raw_ctx.get("announcements") or [])[:5]
        ]
        analog = dict(drill.get("analog_summary") or {})
        compact_analog = (
            {
                "sample_count": analog.get("sample_count"),
                "win_rate": analog.get("win_rate"),
                "median_return": analog.get("median_return"),
                "consensus_direction": analog.get("consensus_direction"),
            }
            if analog.get("available")
            else {"available": False}
        )
        digest = {
            "stock": f"{drill['stock_name']} ({drill['ts_code']})",
            "as_of_date": drill["as_of_date"],
            "horizon_days": drill["horizon"],
            "user_prediction": drill["prediction"],
            "user_rationale": drill["rationale"],
            "setup_tags": drill["setup_tags"],
            "actual_return_pct": drill["actual_return_pct"],
            "is_correct": drill["is_correct"],
            "market_breadth": raw_ctx.get("market_breadth"),
            "indices": raw_ctx.get("indices"),
            "announcements": announcements,
            "t0_historical_analog": compact_analog,
        }
        user_prompt = (
            "以下是一道已揭晓的 A 股盲测 K 线复盘题。请站在你的交易流派视角，用 3 段精炼 Markdown（总字数 450 字内）点评：\n"
            "1. **一针见血评判本次判断**（结合用户的理由是对在逻辑上还是蒙对了，或者错在忽略了哪个关键量价/大盘/公告信号）；\n"
            "2. **拆解本案关键胜负手**（结合大盘水温、公告节点和 T0 历史分身概率）；\n"
            "3. **提炼 1 条可写进个人交易铁律的复盘教训**。\n\n"
            f"```json\n{json.dumps(digest, ensure_ascii=False)}\n```"
        )

        try:
            res = await self.llm_gateway.complete_chat(
                scene="fast_attribution",
                system_prompt=sys_prompt,
                messages=[{"role": "user", "content": user_prompt}],
                max_tokens=1200,
                tool_choice_none=True,
                temperature=0.3,
            )
        except LlmUnavailableError as exc:
            raise CoachUnconfiguredError() from exc

        content = (res.content or res.reasoning or "").strip()
        await self.store.update_drill_ai_critique(drill_id, content)
        linked_note = await self.store.get_note_by_drill(drill_id)
        if linked_note is not None:
            await self.store.update_note(
                linked_note.note_id,
                ReviewNoteUpdateRequest(ai_summary=content),
            )

        return CoachExplainResponse(
            agent_id=agent_id,
            agent_name=agent_name,
            content=content,
            prompt_tokens=res.usage.prompt_tokens,
            completion_tokens=res.usage.completion_tokens,
            model=res.model,
        )
