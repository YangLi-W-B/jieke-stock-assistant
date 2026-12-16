from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from app.core.calendar import SHANGHAI_TZ


@dataclass(frozen=True)
class ToolSpec:
    name: str
    domain: str
    display_name: str
    description: str
    parameters: dict[str, Any]
    max_result_chars: int = 3600

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def to_catalog_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "domain": self.domain,
            "display_name": self.display_name,
            "description": self.description,
        }


@dataclass
class ToolResult:
    tool_name: str
    data: Any
    as_of: str
    source_provider: str = "local"
    is_degraded: bool = False
    summary_line: str = ""
    artifact_id: Optional[str] = None

    def to_compact_json(self, max_chars: int = 4000) -> str:
        payload = {
            "tool": self.tool_name,
            "as_of": self.as_of,
            "source_provider": self.source_provider,
            "is_degraded": self.is_degraded,
            "data": self.data,
        }
        raw = json.dumps(payload, ensure_ascii=False, default=str)
        if len(raw) <= max_chars:
            return raw
        truncated = raw[: max_chars - 60]
        return json.dumps(
            {
                "tool": self.tool_name,
                "as_of": self.as_of,
                "source_provider": self.source_provider,
                "is_degraded": self.is_degraded,
                "truncated": True,
                "preview": truncated,
            },
            ensure_ascii=False,
        )


class BaseToolProvider(ABC):
    """Extensible read-only tool provider interface (reserved slot for future MCP Client plugins)."""

    provider_name: str = "builtin"

    @abstractmethod
    def get_specs(self) -> list[ToolSpec]:
        raise NotImplementedError

    @abstractmethod
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        raise NotImplementedError


class ToolRegistry:
    """Central registry guaranteeing strict lexicographical tool ordering for Prompt Cache byte stability."""

    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._owners: dict[str, BaseToolProvider] = {}

    def register_provider(self, provider: BaseToolProvider) -> None:
        for spec in provider.get_specs():
            self._specs[spec.name] = spec
            self._owners[spec.name] = provider

    def list_catalog(self) -> list[dict[str, Any]]:
        return [self._specs[name].to_catalog_dict() for name in sorted(self._specs.keys())]

    def list_openai_schemas(self, allowlist: Optional[list[str]] = None) -> list[dict[str, Any]]:
        allowed = set(allowlist) if allowlist is not None else set(self._specs.keys())
        # Strict lexicographical sort ensures byte-identical Layer 1 prefix across sessions
        ordered_names = sorted(n for n in allowed if n in self._specs)
        return [self._specs[n].to_openai_schema() for n in ordered_names]

    def has_tool(self, name: str) -> bool:
        return name in self._owners

    def get_spec(self, name: str) -> Optional[ToolSpec]:
        return self._specs.get(name)

    async def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        owner = self._owners.get(name)
        if owner is None:
            return ToolResult(
                tool_name=name,
                data={"error": f"未知工具：{name}"},
                as_of=datetime.now(SHANGHAI_TZ).isoformat(),
                source_provider="registry",
                is_degraded=True,
                summary_line=f"{name} 未注册",
            )
        return await owner.call_tool(name, arguments or {})
