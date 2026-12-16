from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from app.ai.tools.base import ToolRegistry
from app.core.calendar import SHANGHAI_TZ


@dataclass
class RuntimeContext:
    current_dt: datetime
    market_session: str
    page_title: Optional[str] = None
    active_stock_code: Optional[str] = None
    active_stock_name: Optional[str] = None
    extra_note: Optional[str] = None

    def format_tail_block(self) -> str:
        dt = self.current_dt.astimezone(SHANGHAI_TZ) if self.current_dt.tzinfo else self.current_dt.replace(tzinfo=SHANGHAI_TZ)
        parts = [
            f"时间(UTC+8): {dt.strftime('%Y-%m-%d %H:%M')}",
            f"市场状态: {self.market_session}",
            f"交易基准日: {dt.date().isoformat()}",
        ]
        if self.page_title:
            parts.append(f"当前页面: {self.page_title}")
        if self.active_stock_code:
            label = f"{self.active_stock_name} ({self.active_stock_code})" if self.active_stock_name else self.active_stock_code
            parts.append(f"当前聚焦标的: {label}")
        if self.extra_note:
            parts.append(f"附加上下文: {self.extra_note}")
        return "[运行时上下文 | " + " · ".join(parts) + "]"


@dataclass
class BuiltPrompt:
    system_prompt: str
    tools: list[dict[str, Any]]
    messages: list[dict[str, Any]]


class PromptBuilder:
    """Assembles Cache-Friendly 3-layer prompts: Static Layer 1 -> Append-Only Layer 2 -> Dynamic Tail Layer 3."""

    def __init__(self, tool_registry: ToolRegistry) -> None:
        self.tool_registry = tool_registry

    @staticmethod
    def build_static_system_prompt(agent: dict[str, Any]) -> str:
        """Layer 1: 100% byte-stable static system prompt (ZERO timestamps or volatile page state)."""
        sections = [
            agent.get("role_prompt", "").strip(),
            agent.get("rubric_prompt", "").strip(),
            agent.get("tool_protocol_prompt", "").strip(),
            agent.get("falsification_prompt", "").strip(),
            agent.get("output_contract_prompt", "").strip(),
        ]
        return "\n\n".join(s for s in sections if s)

    def build(
        self,
        *,
        agent: dict[str, Any],
        history: list[dict[str, Any]],
        user_input: str,
        runtime_ctx: RuntimeContext,
        compaction_anchor: str = "",
        shared_fact_snapshot: str = "",
    ) -> BuiltPrompt:
        # Layer 1: byte-stable static prefix (sorted tools + 5-part static system prompt)
        system_prompt = self.build_static_system_prompt(agent)
        tools = self.tool_registry.list_openai_schemas(agent.get("tools") or [])

        # Layer 2: Semi-static compaction anchor + append-only active history
        messages: list[dict[str, Any]] = []
        if compaction_anchor.strip():
            messages.append(
                {
                    "role": "user",
                    "content": f"【历史会话压缩锚点（已核验记忆，请延续此基准）】\n{compaction_anchor.strip()}",
                    "is_anchor": True,
                }
            )
            messages.append({"role": "assistant", "content": "已载入历史投研锚点，将继续在此基础上为您分析。"})

        if shared_fact_snapshot.strip():
            messages.append(
                {
                    "role": "user",
                    "content": f"【已预取的共享事实数据包】\n{shared_fact_snapshot.strip()}",
                    "is_anchor": not bool(compaction_anchor.strip()),
                }
            )
            messages.append({"role": "assistant", "content": "已载入预取事实数据包，将严格基于此基准分析。"})

        for msg in history:
            role = msg.get("role", "user")
            content = str(msg.get("content", ""))
            if role not in ("user", "assistant"):
                continue
            messages.append({"role": role, "content": content})

        # Layer 3: Dynamic runtime tail appended strictly to the latest user message
        tail = runtime_ctx.format_tail_block()
        messages.append({"role": "user", "content": f"{user_input.strip()}\n\n{tail}"})

        return BuiltPrompt(system_prompt=system_prompt, tools=tools, messages=messages)
