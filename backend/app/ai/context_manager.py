from __future__ import annotations

import re
from typing import Any, Optional

from app.ai.llm_gateway import LlmGateway, LlmUnavailableError
from app.storage.sqlite import SQLiteStore

_TS_CODE_RE = re.compile(r"\b\d{6}\.(?:SH|SZ|BJ)\b", re.IGNORECASE)


def estimate_tokens(text: str) -> int:
    """Fast cross-script token estimator (~1.3 chars/token for Chinese, ~4 chars/token for ASCII)."""
    if not text:
        return 0
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    non_ascii = len(text) - ascii_chars
    return int(ascii_chars / 3.8 + non_ascii * 0.78) + 1


class ContextManager:
    """Manages tool artifact offloading and dual-watermark hysteresis compaction (no sliding-window cache thrash)."""

    def __init__(
        self,
        sqlite: SQLiteStore,
        *,
        high_watermark_tokens: int = 24000,
        low_watermark_tokens: int = 8000,
        keep_recent_messages: int = 4,
    ) -> None:
        self.sqlite = sqlite
        self.high_watermark_tokens = high_watermark_tokens
        self.low_watermark_tokens = low_watermark_tokens
        self.keep_recent_messages = keep_recent_messages

    async def offload_tool_output(
        self,
        *,
        session_id: Optional[str],
        tool_name: str,
        raw_payload: Any,
    ) -> str:
        return await self.sqlite.save_tool_artifact(
            session_id=session_id,
            tool_name=tool_name,
            payload=raw_payload,
        )

    async def estimate_session_tokens(self, session_id: str) -> dict[str, Any]:
        sess = await self.sqlite.get_chat_session(session_id)
        if sess is None:
            return {"tokens": 0, "high_watermark": self.high_watermark_tokens, "ratio_pct": 0.0}
        active = await self.sqlite.list_chat_messages(session_id, active_only=True)
        total = estimate_tokens(sess.get("compaction_anchor", ""))
        for m in active:
            total += estimate_tokens(m.get("content", ""))
        ratio = round(min(100.0, total / max(1, self.high_watermark_tokens) * 100.0), 1)
        return {
            "tokens": total,
            "active_messages": len(active),
            "high_watermark": self.high_watermark_tokens,
            "low_watermark": self.low_watermark_tokens,
            "ratio_pct": ratio,
        }

    async def maybe_compact(
        self,
        session_id: str,
        *,
        llm_gateway: Optional[LlmGateway] = None,
        force: bool = False,
    ) -> dict[str, Any]:
        sess = await self.sqlite.get_chat_session(session_id)
        if sess is None:
            return {"compacted": False, "reason": "session_not_found"}

        active = await self.sqlite.list_chat_messages(session_id, active_only=True)
        before_stats = await self.estimate_session_tokens(session_id)
        tokens_before = before_stats["tokens"]

        if not force and tokens_before < self.high_watermark_tokens:
            return {
                "compacted": False,
                "tokens_before": tokens_before,
                "tokens_after": tokens_before,
                "reason": "below_high_watermark",
            }

        if len(active) <= 2:
            return {
                "compacted": False,
                "tokens_before": tokens_before,
                "tokens_after": tokens_before,
                "reason": "too_few_messages",
            }

        # Walk backwards to retain latest turns within low_watermark_tokens (at least 2 messages),
        # and ensure retained tail starts on a 'user' message so role alternation never breaks after anchor ack.
        kept_tokens = 0
        keep_count = 0
        for m in reversed(active):
            t = estimate_tokens(m.get("content", ""))
            if keep_count >= 2 and (kept_tokens + t > self.low_watermark_tokens or keep_count >= self.keep_recent_messages):
                break
            kept_tokens += t
            keep_count += 1
        keep_count = max(2, min(keep_count, len(active) - 1))
        split_idx = len(active) - keep_count
        while split_idx < len(active) - 1 and active[split_idx].get("role") != "user":
            split_idx += 1
        if split_idx == 0:
            return {"compacted": False, "tokens_before": tokens_before, "tokens_after": tokens_before, "reason": "cannot_split"}
        to_compact = active[:split_idx]
        if not to_compact:
            return {"compacted": False, "tokens_before": tokens_before, "tokens_after": tokens_before}

        prev_anchor = sess.get("compaction_anchor", "").strip()
        new_anchor = await self._summarize_into_five_slots(prev_anchor, to_compact, llm_gateway)

        await self.sqlite.mark_messages_compacted([int(m["id"]) for m in to_compact])
        await self.sqlite.update_chat_session(
            session_id,
            compaction_anchor=new_anchor,
            compacted_count=int(sess.get("compacted_count", 0)) + len(to_compact),
        )
        after_stats = await self.estimate_session_tokens(session_id)
        return {
            "compacted": True,
            "compacted_messages": len(to_compact),
            "tokens_before": tokens_before,
            "tokens_after": after_stats["tokens"],
            "anchor": new_anchor,
        }

    async def _summarize_into_five_slots(
        self,
        prev_anchor: str,
        messages: list[dict[str, Any]],
        llm_gateway: Optional[LlmGateway],
    ) -> str:
        # Build condensed transcript including 1-line tool summaries (raw JSON already offloaded to tool_artifacts)
        transcript_lines: list[str] = []
        if prev_anchor:
            transcript_lines.append(f"[已有历史锚点]\n{prev_anchor}")
        for m in messages:
            role_lbl = "用户" if m["role"] == "user" else "助手"
            body = m.get("content", "").strip()[:500]
            transcript_lines.append(f"{role_lbl}: {body}")
            for tr in m.get("tool_trace") or []:
                sline = tr.get("summary_line") or tr.get("tool_name")
                if sline:
                    transcript_lines.append(f"  [工具结论: {sline}]")
        transcript = "\n".join(transcript_lines)

        if llm_gateway is not None:
            try:
                res = await llm_gateway.complete_chat(
                    scene="compaction_summary",
                    system_prompt=(
                        "你是 A 股投研对话压缩助手。请将对话整理为严格 5 个固定槽位的紧凑中文锚点，严禁丢失股票代码、价格基准、已核验数据结论与风险证伪线：\n"
                        "① 已讨论核心标的（代码/价格基准）\n"
                        "② 已核验的财报、龙虎榜、资金与技术结论\n"
                        "③ 用户交易偏好与风控底线\n"
                        "④ 已形成的观察池或策略条件\n"
                        "⑤ 未解决待跟进问题与证伪线"
                    ),
                    messages=[{"role": "user", "content": transcript}],
                    temperature=0.1,
                    max_tokens=700,
                )
                if res.content.strip():
                    return res.content.strip()
            except LlmUnavailableError:
                pass
            except Exception:
                pass

        return self._deterministic_five_slot_summary(prev_anchor, messages)

    @staticmethod
    def _deterministic_five_slot_summary(prev_anchor: str, messages: list[dict[str, Any]]) -> str:
        codes: list[str] = []
        tool_facts: list[str] = []
        user_asks: list[str] = []
        risk_notes: list[str] = []

        full_text = prev_anchor + "\n" + "\n".join(m.get("content", "") for m in messages)
        for c in _TS_CODE_RE.findall(full_text):
            up = c.upper()
            if up not in codes:
                codes.append(up)

        for m in messages:
            txt = m.get("content", "").strip()
            if m["role"] == "user" and txt:
                user_asks.append(txt[:90])
            for tr in m.get("tool_trace") or []:
                sline = tr.get("summary_line")
                if sline and sline not in tool_facts:
                    tool_facts.append(str(sline))
            if any(k in txt for k in ("风险", "证伪", "止损", "跌破")):
                risk_notes.append(txt[:110])

        return "\n".join([
            f"① 已讨论核心标的：{', '.join(codes[:10]) if codes else '大盘与板块整体'}",
            f"② 已核验数据结论：{'；'.join(tool_facts[:8]) if tool_facts else '见近期对话历史与指标快照'}",
            f"③ 交易偏好与风控底线：{'；'.join(user_asks[-2:]) if user_asks else '遵循稳健风控与证据溯源'}",
            f"④ 观察池与策略条件：聚焦 {', '.join(codes[:5]) if codes else '当前核心主线板块'}",
            f"⑤ 待跟进与证伪线：{'；'.join(risk_notes[-2:]) if risk_notes else '持续跟踪量能与关键均线支撑有效性'}",
        ])
