from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint, delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.ai.presets import PRESET_AGENT_MAP, PRESET_TEMPLATE_VERSION
from app.core.crypto import SecretBox, mask_config_dict, mask_secret
from app.core.rules import normalize_ts_code
from app.domain.models import AnomalyEvent, Capability


_LEGACY_V1_CAPABILITY_PRIORITIES: dict[Capability, list[str]] = {
    Capability.SECTOR_AND_HEATMAP: ["eastmoney"],
    Capability.FUND_FLOW: ["eastmoney"],
    Capability.DRAGON_TIGER: ["tushare"],
    Capability.FINANCIAL_SUMMARY: ["eastmoney", "tushare"],
    Capability.DAILY_BAR: ["baostock", "tencent", "akshare", "tushare"],
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class ProviderConfigORM(Base):
    __tablename__ = "provider_configs"

    provider_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    encrypted_config: Mapped[str] = mapped_column(Text, default="", nullable=False)
    disabled_capabilities_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class CapabilityPriorityORM(Base):
    __tablename__ = "capability_priorities"

    capability: Mapped[str] = mapped_column(String(64), primary_key=True)
    ordered_provider_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class WatchlistItemORM(Base):
    __tablename__ = "watchlist_items"
    __table_args__ = (UniqueConstraint("ts_code", "group_name", name="uq_watchlist_code_group"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    group_name: Mapped[str] = mapped_column(String(64), default="核心主线", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class UserPreferenceORM(Base):
    __tablename__ = "user_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    theme: Mapped[str] = mapped_column(String(32), default="graphite", nullable=False)
    layout: Mapped[str] = mapped_column(String(32), default="compact", nullable=False)
    sidebar_collapsed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    extra_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class SyncStateORM(Base):
    __tablename__ = "sync_states"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class SeatTagORM(Base):
    __tablename__ = "seat_tags"

    pattern: Mapped[str] = mapped_column(String(128), primary_key=True)
    tag_label: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class AnomalyRuleORM(Base):
    __tablename__ = "anomaly_rules"

    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(32), nullable=False)
    ts_code: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="WARN", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AnomalyEventORM(Base):
    __tablename__ = "anomaly_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ts_code: Mapped[Optional[str]] = mapped_column(String(16), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    sector_name: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="WARN", nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    ai_attribution: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class NotificationChannelORM(Base):
    __tablename__ = "notification_channels"

    channel_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    channel_type: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    encrypted_config: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class LlmProviderORM(Base):
    __tablename__ = "llm_providers"

    provider_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    protocol: Mapped[str] = mapped_column(String(32), default="openai_compatible", nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    encrypted_api_key: Mapped[str] = mapped_column(Text, default="", nullable=False)
    models_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    default_model: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    supports_tools: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    supports_prompt_cache: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    context_window: Mapped[int] = mapped_column(Integer, default=64000, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class LlmSceneRouteORM(Base):
    __tablename__ = "llm_scene_routes"

    scene: Mapped[str] = mapped_column(String(64), primary_key=True)
    ordered_provider_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class LlmCallAuditORM(Base):
    __tablename__ = "llm_call_audits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_id: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    scene: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cache_hit_rate: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ttft_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ok", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class AgentProfileORM(Base):
    __tablename__ = "agent_profiles"

    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    mention_key: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_preset: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="custom", nullable=False)
    style_tag: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    preset_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_customized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    scene: Mapped[str] = mapped_column(String(64), default="master_chat", nullable=False)
    provider_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    role_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    rubric_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tool_protocol_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    falsification_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    output_contract_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tools_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    max_steps: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=120, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.2, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class ChatSessionORM(Base):
    __tablename__ = "chat_sessions"

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(64), default="master", nullable=False)
    compaction_anchor: Mapped[str] = mapped_column(Text, default="", nullable=False)
    compacted_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_cached_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_cache_hit_rate: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    last_ttft_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, index=True)


class ChatMessageORM(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    agent_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tool_trace_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    is_compacted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ToolArtifactORM(Base):
    __tablename__ = "tool_artifacts"

    artifact_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AgentRunORM(Base):
    __tablename__ = "agent_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    session_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    output: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="completed", nullable=False)
    steps_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tool_trace_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    usage_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class SQLiteStore:
    """Async SQLite repository for provider configs, watchlists, preferences, and sync state."""

    def __init__(self, db_path: Path, secret_box: SecretBox) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._secret_box = secret_box
        self._engine: AsyncEngine = create_async_engine(
            f"sqlite+aiosqlite:///{self.db_path.as_posix()}",
            future=True,
        )
        self._session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self._engine, expire_on_commit=False
        )

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        return self._session_factory

    async def init_db(self) -> None:
        # Ensure quant, workflow, scheduler & timemachine ORM tables are registered with Base.metadata
        import app.quant.store  # noqa: F401
        import app.scheduler.store  # noqa: F401
        import app.timemachine.store  # noqa: F401
        import app.workflow.store  # noqa: F401

        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(self._migrate_agent_profiles_sync)

    @staticmethod
    def _migrate_agent_profiles_sync(sync_conn: Any) -> None:
        rows = sync_conn.execute(text("PRAGMA table_info(agent_profiles)")).fetchall()
        existing_cols = {row[1] for row in rows}
        alter_stmts = {
            "category": "ALTER TABLE agent_profiles ADD COLUMN category VARCHAR(32) NOT NULL DEFAULT 'custom'",
            "style_tag": "ALTER TABLE agent_profiles ADD COLUMN style_tag VARCHAR(64) NOT NULL DEFAULT ''",
            "preset_version": "ALTER TABLE agent_profiles ADD COLUMN preset_version INTEGER NOT NULL DEFAULT 0",
            "is_customized": "ALTER TABLE agent_profiles ADD COLUMN is_customized BOOLEAN NOT NULL DEFAULT 0",
        }
        for col_name, ddl in alter_stmts.items():
            if col_name not in existing_cols:
                sync_conn.execute(text(ddl))

    async def close(self) -> None:
        await self._engine.dispose()

    # ---------- Provider Configs ----------
    async def upsert_provider_config(
        self,
        provider_id: str,
        *,
        enabled: Optional[bool] = None,
        secret_config: Optional[dict[str, Any]] = None,
        disabled_capabilities: Optional[list[str]] = None,
        default_enabled: bool = True,
    ) -> dict[str, Any]:
        async with self._session_factory() as session:
            row = await session.get(ProviderConfigORM, provider_id)
            if row is None:
                row = ProviderConfigORM(provider_id=provider_id, enabled=default_enabled)
                session.add(row)
            if enabled is not None:
                row.enabled = enabled
            if secret_config is not None:
                # Merge with existing decrypted config so empty/masked fields don't wipe secrets
                existing = self._secret_box.decrypt_dict(row.encrypted_config) if row.encrypted_config else {}
                for k, v in secret_config.items():
                    if isinstance(v, str) and "****" in v:
                        continue
                    existing[k] = v
                row.encrypted_config = self._secret_box.encrypt_dict(existing)
            if disabled_capabilities is not None:
                row.disabled_capabilities_json = json.dumps(disabled_capabilities, ensure_ascii=False)
            await session.commit()
            await session.refresh(row)
            return self._serialize_provider_row(row, decrypt=False)

    async def get_provider_config(self, provider_id: str, *, decrypt: bool = False) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(ProviderConfigORM, provider_id)
            if row is None:
                return None
            return self._serialize_provider_row(row, decrypt=decrypt)

    async def list_provider_configs(self, *, decrypt: bool = False) -> dict[str, dict[str, Any]]:
        async with self._session_factory() as session:
            rows = (await session.execute(select(ProviderConfigORM))).scalars().all()
            return {r.provider_id: self._serialize_provider_row(r, decrypt=decrypt) for r in rows}

    async def get_raw_encrypted_secret(self, provider_id: str) -> str:
        async with self._session_factory() as session:
            row = await session.get(ProviderConfigORM, provider_id)
            return row.encrypted_config if row else ""

    def _serialize_provider_row(self, row: ProviderConfigORM, *, decrypt: bool) -> dict[str, Any]:
        plain = self._secret_box.decrypt_dict(row.encrypted_config) if row.encrypted_config else {}
        return {
            "provider_id": row.provider_id,
            "enabled": row.enabled,
            "disabled_capabilities": json.loads(row.disabled_capabilities_json or "[]"),
            "config": plain if decrypt else {},
            "config_masked": mask_config_dict(plain),
            "has_credentials": bool(any(bool(v) for v in plain.values())),
        }

    # ---------- Capability Priorities ----------
    async def get_capability_priorities(self) -> dict[str, list[str]]:
        async with self._session_factory() as session:
            rows = (await session.execute(select(CapabilityPriorityORM))).scalars().all()
            return {r.capability: json.loads(r.ordered_provider_ids_json or "[]") for r in rows}

    async def update_capability_priorities(
        self, capability: Capability | str, ordered_provider_ids: list[str]
    ) -> list[str]:
        cap_key = capability.value if isinstance(capability, Capability) else str(capability)
        async with self._session_factory() as session:
            row = await session.get(CapabilityPriorityORM, cap_key)
            if row is None:
                row = CapabilityPriorityORM(capability=cap_key)
                session.add(row)
            row.ordered_provider_ids_json = json.dumps(ordered_provider_ids, ensure_ascii=False)
            await session.commit()
            return ordered_provider_ids

    async def seed_default_priorities(self, defaults: dict[Capability, list[str]]) -> None:
        existing = await self.get_capability_priorities()
        for cap, ids in defaults.items():
            if cap.value not in existing:
                await self.update_capability_priorities(cap, ids)

    async def migrate_legacy_capability_priorities(
        self, defaults: dict[Capability, list[str]]
    ) -> list[str]:
        """One-time upgrade of exact v1 legacy capability priorities; preserves custom user edits."""
        marker_key = "migration:capability_priorities_v2"
        state = await self.get_sync_state(marker_key)
        if state.get("done"):
            return []
        existing = await self.get_capability_priorities()
        migrated: list[str] = []
        for cap, legacy_ids in _LEGACY_V1_CAPABILITY_PRIORITIES.items():
            if cap in defaults and existing.get(cap.value) == legacy_ids:
                await self.update_capability_priorities(cap, defaults[cap])
                migrated.append(cap.value)
        await self.set_sync_state(
            marker_key,
            {"done": True, "migrated": migrated, "migrated_at": _utcnow().isoformat()},
        )
        return migrated

    # ---------- Watchlist ----------
    async def list_watchlist(self, group_name: Optional[str] = None) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            stmt = select(WatchlistItemORM).order_by(WatchlistItemORM.id.asc())
            if group_name:
                stmt = stmt.where(WatchlistItemORM.group_name == group_name)
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    "id": r.id,
                    "ts_code": r.ts_code,
                    "group_name": r.group_name,
                    "note": r.note,
                    "tags": json.loads(r.tags_json or "[]"),
                }
                for r in rows
            ]

    async def add_watchlist_item(
        self,
        ts_code: str,
        group_name: str = "核心主线",
        note: str = "",
        tags: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        canon = normalize_ts_code(ts_code)
        async with self._session_factory() as session:
            stmt = select(WatchlistItemORM).where(
                WatchlistItemORM.ts_code == canon, WatchlistItemORM.group_name == group_name
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                row = WatchlistItemORM(ts_code=canon, group_name=group_name)
                session.add(row)
            row.note = note
            if tags is not None:
                row.tags_json = json.dumps(tags, ensure_ascii=False)
            await session.commit()
            await session.refresh(row)
            return {
                "id": row.id,
                "ts_code": row.ts_code,
                "group_name": row.group_name,
                "note": row.note,
                "tags": json.loads(row.tags_json or "[]"),
            }

    async def delete_watchlist_item(self, ts_code: str, group_name: Optional[str] = None) -> int:
        canon = normalize_ts_code(ts_code)
        async with self._session_factory() as session:
            stmt = delete(WatchlistItemORM).where(WatchlistItemORM.ts_code == canon)
            if group_name:
                stmt = stmt.where(WatchlistItemORM.group_name == group_name)
            res = await session.execute(stmt)
            await session.commit()
            return res.rowcount or 0

    # ---------- User Preferences ----------
    async def get_preferences(self) -> dict[str, Any]:
        async with self._session_factory() as session:
            row = await session.get(UserPreferenceORM, 1)
            if row is None:
                return {"theme": "graphite", "layout": "compact", "sidebar_collapsed": False}
            extra = json.loads(row.extra_json or "{}")
            return {
                "theme": row.theme,
                "layout": row.layout,
                "sidebar_collapsed": row.sidebar_collapsed,
                **extra,
            }

    async def update_preferences(
        self,
        *,
        theme: Optional[str] = None,
        layout: Optional[str] = None,
        sidebar_collapsed: Optional[bool] = None,
    ) -> dict[str, Any]:
        async with self._session_factory() as session:
            row = await session.get(UserPreferenceORM, 1)
            if row is None:
                row = UserPreferenceORM(id=1, theme="graphite", layout="compact", sidebar_collapsed=False)
                session.add(row)
            if theme is not None:
                row.theme = theme
            if layout is not None:
                row.layout = layout
            if sidebar_collapsed is not None:
                row.sidebar_collapsed = sidebar_collapsed
            await session.commit()
            await session.refresh(row)
            return {
                "theme": row.theme,
                "layout": row.layout,
                "sidebar_collapsed": row.sidebar_collapsed,
            }

    # ---------- Sync State ----------
    async def get_sync_state(self, key: str) -> dict[str, Any]:
        async with self._session_factory() as session:
            row = await session.get(SyncStateORM, key)
            return json.loads(row.value_json) if row else {}

    async def set_sync_state(self, key: str, value: dict[str, Any]) -> None:
        async with self._session_factory() as session:
            row = await session.get(SyncStateORM, key)
            if row is None:
                row = SyncStateORM(key=key)
                session.add(row)
            row.value_json = json.dumps(value, ensure_ascii=False)
            await session.commit()

    @staticmethod
    def _archive_finalized_key(dataset: str, trade_date: date) -> str:
        return f"archive_finalized:{dataset}:{trade_date.isoformat()}"

    async def is_archive_finalized(self, dataset: str, trade_date: date) -> bool:
        state = await self.get_sync_state(self._archive_finalized_key(dataset, trade_date))
        return bool(state.get("finalized"))

    async def mark_archive_finalized(self, dataset: str, trade_date: date, source: str) -> None:
        await self.set_sync_state(
            self._archive_finalized_key(dataset, trade_date),
            {"finalized": True, "source": source, "finalized_at": _utcnow().isoformat()},
        )

    # ---------- Custom LHB Seat Tags ----------
    async def list_seat_tags(self) -> list[dict[str, str]]:
        async with self._session_factory() as session:
            rows = (await session.execute(select(SeatTagORM))).scalars().all()
            return [{"pattern": r.pattern, "tag_label": r.tag_label, "note": r.note} for r in rows]

    async def upsert_seat_tag(self, pattern: str, tag_label: str, note: str = "") -> dict[str, str]:
        pat = pattern.strip()
        lbl = tag_label.strip()
        async with self._session_factory() as session:
            row = await session.get(SeatTagORM, pat)
            if row is None:
                row = SeatTagORM(pattern=pat, tag_label=lbl, note=note)
                session.add(row)
            else:
                row.tag_label = lbl
                row.note = note
            await session.commit()
            return {"pattern": row.pattern, "tag_label": row.tag_label, "note": row.note}

    async def delete_seat_tag(self, pattern: str) -> int:
        async with self._session_factory() as session:
            res = await session.execute(delete(SeatTagORM).where(SeatTagORM.pattern == pattern.strip()))
            await session.commit()
            return res.rowcount or 0

    # ---------- Anomaly Rules & Events ----------
    async def list_anomaly_rules(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            stmt = select(AnomalyRuleORM).order_by(AnomalyRuleORM.created_at.desc())
            if enabled_only:
                stmt = stmt.where(AnomalyRuleORM.enabled.is_(True))
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    "rule_id": r.rule_id,
                    "name": r.name,
                    "rule_type": r.rule_type,
                    "ts_code": r.ts_code,
                    "threshold": r.threshold,
                    "severity": r.severity,
                    "enabled": r.enabled,
                }
                for r in rows
            ]

    async def create_anomaly_rule(
        self,
        *,
        name: str,
        rule_type: str,
        threshold: float,
        ts_code: Optional[str] = None,
        severity: str = "WARN",
        enabled: bool = True,
    ) -> dict[str, Any]:
        canon = normalize_ts_code(ts_code) if ts_code and ts_code.strip() else None
        rid = f"rule_{uuid.uuid4().hex[:10]}"
        async with self._session_factory() as session:
            row = AnomalyRuleORM(
                rule_id=rid,
                name=name.strip(),
                rule_type=rule_type,
                ts_code=canon,
                threshold=float(threshold),
                severity=severity,
                enabled=enabled,
            )
            session.add(row)
            await session.commit()
            return {
                "rule_id": row.rule_id,
                "name": row.name,
                "rule_type": row.rule_type,
                "ts_code": row.ts_code,
                "threshold": row.threshold,
                "severity": row.severity,
                "enabled": row.enabled,
            }

    async def update_anomaly_rule(
        self,
        rule_id: str,
        *,
        enabled: Optional[bool] = None,
        threshold: Optional[float] = None,
        name: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(AnomalyRuleORM, rule_id)
            if row is None:
                return None
            if enabled is not None:
                row.enabled = enabled
            if threshold is not None:
                row.threshold = float(threshold)
            if name is not None:
                row.name = name.strip()
            await session.commit()
            return {
                "rule_id": row.rule_id,
                "name": row.name,
                "rule_type": row.rule_type,
                "ts_code": row.ts_code,
                "threshold": row.threshold,
                "severity": row.severity,
                "enabled": row.enabled,
            }

    async def delete_anomaly_rule(self, rule_id: str) -> int:
        async with self._session_factory() as session:
            res = await session.execute(delete(AnomalyRuleORM).where(AnomalyRuleORM.rule_id == rule_id))
            await session.commit()
            return res.rowcount or 0

    async def save_anomaly_event(self, event: AnomalyEvent) -> None:
        async with self._session_factory() as session:
            row = AnomalyEventORM(
                event_id=event.event_id,
                ts_code=event.ts_code,
                name=event.name,
                sector_name=event.sector_name,
                triggered_at=event.triggered_at,
                rule_id=event.rule_id,
                rule_type=event.rule_type,
                severity=event.severity,
                summary=event.summary,
                metrics_json=json.dumps(event.metrics, ensure_ascii=False),
                ai_attribution=event.ai_attribution,
            )
            session.add(row)
            await session.commit()

    async def list_anomaly_events(
        self,
        *,
        limit: int = 50,
        ts_codes: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            stmt = select(AnomalyEventORM).order_by(AnomalyEventORM.triggered_at.desc()).limit(limit * 2)
            rows = (await session.execute(stmt)).scalars().all()
            out = []
            for r in rows:
                if ts_codes is not None and r.ts_code not in ts_codes:
                    continue
                out.append(self._serialize_anomaly_event(r))
                if len(out) >= limit:
                    break
            return out

    async def get_anomaly_event(self, event_id: str) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(AnomalyEventORM, event_id)
            return self._serialize_anomaly_event(row) if row else None

    async def update_anomaly_attribution(self, event_id: str, attribution: str) -> None:
        async with self._session_factory() as session:
            row = await session.get(AnomalyEventORM, event_id)
            if row is not None:
                row.ai_attribution = attribution
                await session.commit()

    @staticmethod
    def _serialize_anomaly_event(r: AnomalyEventORM) -> dict[str, Any]:
        return {
            "event_id": r.event_id,
            "ts_code": r.ts_code,
            "name": r.name,
            "sector_name": r.sector_name,
            "triggered_at": r.triggered_at.isoformat(),
            "rule_id": r.rule_id,
            "rule_type": r.rule_type,
            "severity": r.severity,
            "summary": r.summary,
            "metrics": json.loads(r.metrics_json or "{}"),
            "ai_attribution": r.ai_attribution,
        }

    # ---------- Notification Channels (Encrypted Webhook Secrets) ----------
    async def upsert_notification_channel(
        self,
        *,
        channel_id: Optional[str],
        name: str,
        channel_type: str,
        webhook_url: Optional[str] = None,
        secret: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        cid = channel_id or f"ch_{uuid.uuid4().hex[:10]}"
        async with self._session_factory() as session:
            row = await session.get(NotificationChannelORM, cid)
            existing = self._secret_box.decrypt_dict(row.encrypted_config) if (row and row.encrypted_config) else {}
            if webhook_url is not None and "****" not in webhook_url:
                existing["webhook_url"] = webhook_url.strip()
            if secret is not None and "****" not in secret:
                existing["secret"] = secret.strip()
            if isinstance(extra, dict):
                cur_extra = existing.get("extra") if isinstance(existing.get("extra"), dict) else {}
                for k, v in extra.items():
                    if v is None:
                        continue
                    if isinstance(v, str) and "****" in v:
                        continue
                    cur_extra[str(k)] = v.strip() if isinstance(v, str) else v
                existing["extra"] = cur_extra
            enc = self._secret_box.encrypt_dict(existing)
            if row is None:
                row = NotificationChannelORM(
                    channel_id=cid,
                    name=name.strip(),
                    channel_type=channel_type,
                    enabled=enabled,
                    encrypted_config=enc,
                )
                session.add(row)
            else:
                row.name = name.strip()
                row.channel_type = channel_type
                row.enabled = enabled
                row.encrypted_config = enc
            await session.commit()
            await session.refresh(row)
            return self._serialize_notification_channel(row, decrypt=False)

    async def list_notification_channels(self, *, decrypt: bool = False) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            rows = (await session.execute(select(NotificationChannelORM))).scalars().all()
            return [self._serialize_notification_channel(r, decrypt=decrypt) for r in rows]

    async def get_notification_channel(self, channel_id: str, *, decrypt: bool = False) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(NotificationChannelORM, channel_id)
            return self._serialize_notification_channel(row, decrypt=decrypt) if row else None

    async def delete_notification_channel(self, channel_id: str) -> int:
        async with self._session_factory() as session:
            res = await session.execute(delete(NotificationChannelORM).where(NotificationChannelORM.channel_id == channel_id))
            await session.commit()
            return res.rowcount or 0

    def _serialize_notification_channel(self, row: NotificationChannelORM, *, decrypt: bool) -> dict[str, Any]:
        plain = self._secret_box.decrypt_dict(row.encrypted_config) if row.encrypted_config else {}
        url = str(plain.get("webhook_url", ""))
        sec = str(plain.get("secret", ""))
        raw_extra = plain.get("extra") if isinstance(plain.get("extra"), dict) else {}
        secret_keys = {"bot_token", "smtp_pass", "password", "token", "secret", "api_key"}
        extra_masked = {
            k: (mask_secret(str(v)) if (k.lower() in secret_keys and v) else v)
            for k, v in raw_extra.items()
        }
        out: dict[str, Any] = {
            "channel_id": row.channel_id,
            "name": row.name,
            "channel_type": row.channel_type,
            "enabled": row.enabled,
            "webhook_url_masked": mask_secret(url) if url else "",
            "has_secret": bool(sec or any(raw_extra.get(k) for k in secret_keys)),
            "extra_masked": extra_masked,
        }
        if decrypt:
            out["webhook_url"] = url
            out["secret"] = sec
            out["extra"] = dict(raw_extra)
        return out

    # ---------- Multi-Source LLM Providers, Routes & Audits ----------
    async def upsert_llm_provider(
        self,
        *,
        provider_id: Optional[str] = None,
        name: Optional[str] = None,
        protocol: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        models: Optional[list[str]] = None,
        default_model: Optional[str] = None,
        supports_tools: Optional[bool] = None,
        supports_prompt_cache: Optional[bool] = None,
        context_window: Optional[int] = None,
        enabled: Optional[bool] = None,
        priority: Optional[int] = None,
    ) -> dict[str, Any]:
        pid = (provider_id or f"llm_{uuid.uuid4().hex[:8]}").strip()
        async with self._session_factory() as session:
            row = await session.get(LlmProviderORM, pid)
            if row is None:
                if not name or not base_url:
                    raise ValueError("Creating a new LLM provider requires name and base_url")
                model_list = [m.strip() for m in (models or []) if m.strip()]
                row = LlmProviderORM(
                    provider_id=pid,
                    name=name.strip(),
                    protocol=protocol or "openai_compatible",
                    base_url=base_url.strip().rstrip("/"),
                    encrypted_api_key=self._secret_box.encrypt(api_key.strip()) if (api_key and "****" not in api_key) else "",
                    models_json=json.dumps(model_list, ensure_ascii=False),
                    default_model=(default_model or (model_list[0] if model_list else "")).strip(),
                    supports_tools=True if supports_tools is None else supports_tools,
                    supports_prompt_cache=True if supports_prompt_cache is None else supports_prompt_cache,
                    context_window=context_window or 64000,
                    enabled=True if enabled is None else enabled,
                    priority=10 if priority is None else priority,
                )
                session.add(row)
            else:
                if name is not None:
                    row.name = name.strip()
                if protocol is not None:
                    row.protocol = protocol
                if base_url is not None:
                    row.base_url = base_url.strip().rstrip("/")
                if api_key is not None and "****" not in api_key:
                    row.encrypted_api_key = self._secret_box.encrypt(api_key.strip()) if api_key.strip() else ""
                if models is not None:
                    model_list = [m.strip() for m in models if m.strip()]
                    row.models_json = json.dumps(model_list, ensure_ascii=False)
                if default_model is not None:
                    row.default_model = default_model.strip()
                if supports_tools is not None:
                    row.supports_tools = supports_tools
                if supports_prompt_cache is not None:
                    row.supports_prompt_cache = supports_prompt_cache
                if context_window is not None:
                    row.context_window = int(context_window)
                if enabled is not None:
                    row.enabled = enabled
                if priority is not None:
                    row.priority = int(priority)
            await session.commit()
            await session.refresh(row)
            return self._serialize_llm_provider(row, decrypt=False)

    async def list_llm_providers(self, *, decrypt: bool = False) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(select(LlmProviderORM).order_by(LlmProviderORM.priority.asc(), LlmProviderORM.name.asc()))
            ).scalars().all()
            return [self._serialize_llm_provider(r, decrypt=decrypt) for r in rows]

    async def get_llm_provider(self, provider_id: str, *, decrypt: bool = False) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(LlmProviderORM, provider_id)
            return self._serialize_llm_provider(row, decrypt=decrypt) if row else None

    async def delete_llm_provider(self, provider_id: str) -> int:
        async with self._session_factory() as session:
            res = await session.execute(delete(LlmProviderORM).where(LlmProviderORM.provider_id == provider_id))
            await session.commit()
            return res.rowcount or 0

    def _serialize_llm_provider(self, row: LlmProviderORM, *, decrypt: bool) -> dict[str, Any]:
        plain_key = self._secret_box.decrypt(row.encrypted_api_key) if row.encrypted_api_key else ""
        models = json.loads(row.models_json or "[]")
        out: dict[str, Any] = {
            "provider_id": row.provider_id,
            "name": row.name,
            "protocol": row.protocol,
            "base_url": row.base_url,
            "models": models,
            "default_model": row.default_model or (models[0] if models else ""),
            "supports_tools": row.supports_tools,
            "supports_prompt_cache": row.supports_prompt_cache,
            "context_window": row.context_window,
            "enabled": row.enabled,
            "priority": row.priority,
            "has_api_key": bool(plain_key),
            "api_key_masked": mask_secret(plain_key) if plain_key else "",
        }
        if decrypt:
            out["api_key"] = plain_key
        return out

    async def get_llm_scene_routes(self) -> dict[str, list[str]]:
        async with self._session_factory() as session:
            rows = (await session.execute(select(LlmSceneRouteORM))).scalars().all()
            return {r.scene: json.loads(r.ordered_provider_ids_json or "[]") for r in rows}

    async def set_llm_scene_route(self, scene: str, ordered_provider_ids: list[str]) -> list[str]:
        cleaned = [p.strip() for p in ordered_provider_ids if p.strip()]
        async with self._session_factory() as session:
            row = await session.get(LlmSceneRouteORM, scene)
            if row is None:
                row = LlmSceneRouteORM(scene=scene, ordered_provider_ids_json=json.dumps(cleaned))
                session.add(row)
            else:
                row.ordered_provider_ids_json = json.dumps(cleaned)
            await session.commit()
            return cleaned

    async def record_llm_call_audit(
        self,
        *,
        provider_id: str,
        model: str,
        scene: str,
        prompt_tokens: int,
        cached_tokens: int,
        completion_tokens: int,
        cache_hit_rate: float,
        ttft_ms: int,
        total_ms: int,
        status: str = "ok",
        error: str = "",
    ) -> None:
        async with self._session_factory() as session:
            session.add(
                LlmCallAuditORM(
                    provider_id=provider_id,
                    model=model,
                    scene=scene,
                    prompt_tokens=prompt_tokens,
                    cached_tokens=cached_tokens,
                    completion_tokens=completion_tokens,
                    cache_hit_rate=cache_hit_rate,
                    ttft_ms=ttft_ms,
                    total_ms=total_ms,
                    status=status,
                    error=error[:400],
                )
            )
            await session.commit()

    async def list_llm_call_audits(self, *, limit: int = 30) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(select(LlmCallAuditORM).order_by(LlmCallAuditORM.created_at.desc()).limit(limit))
            ).scalars().all()
            return [
                {
                    "id": r.id,
                    "provider_id": r.provider_id,
                    "model": r.model,
                    "scene": r.scene,
                    "prompt_tokens": r.prompt_tokens,
                    "cached_tokens": r.cached_tokens,
                    "completion_tokens": r.completion_tokens,
                    "cache_hit_rate": r.cache_hit_rate,
                    "ttft_ms": r.ttft_ms,
                    "total_ms": r.total_ms,
                    "status": r.status,
                    "error": r.error,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]

    # ---------- Agent Profiles ----------
    @staticmethod
    def _apply_preset_to_row(row: AgentProfileORM, preset: dict[str, Any]) -> None:
        # Preserve user-bound provider_id and model across official template upgrades and resets.
        row.name = preset["name"]
        row.mention_key = preset.get("mention_key", "")
        row.description = preset.get("description", "")
        row.is_preset = True
        row.category = preset.get("category", "specialist")
        row.style_tag = preset.get("style_tag", "")
        row.preset_version = int(preset.get("preset_version", PRESET_TEMPLATE_VERSION))
        row.is_customized = False
        row.scene = preset.get("scene", "master_chat")
        row.role_prompt = preset.get("role_prompt", "")
        row.rubric_prompt = preset.get("rubric_prompt", "")
        row.tool_protocol_prompt = preset.get("tool_protocol_prompt", "")
        row.falsification_prompt = preset.get("falsification_prompt", "")
        row.output_contract_prompt = preset.get("output_contract_prompt", "")
        row.tools_json = json.dumps(sorted(preset.get("tools", [])), ensure_ascii=False)
        row.max_steps = int(preset.get("max_steps", 6))
        row.timeout_seconds = int(preset.get("timeout_seconds", 120))
        row.temperature = float(preset.get("temperature", 0.2))

    async def seed_preset_agents(self, presets: list[dict[str, Any]]) -> None:
        await self.sync_preset_agents(presets, overwrite_customized=False)

    async def sync_preset_agents(
        self,
        presets: list[dict[str, Any]],
        *,
        overwrite_customized: bool = False,
    ) -> dict[str, Any]:
        inserted = 0
        updated = 0
        skipped_customized = 0
        unchanged = 0
        async with self._session_factory() as session:
            for p in presets:
                aid = p["agent_id"]
                target_version = int(p.get("preset_version", PRESET_TEMPLATE_VERSION))
                existing = await session.get(AgentProfileORM, aid)
                if existing is None:
                    row = AgentProfileORM(agent_id=aid, name=p["name"], is_preset=True)
                    self._apply_preset_to_row(row, p)
                    session.add(row)
                    inserted += 1
                elif existing.is_customized:
                    if overwrite_customized:
                        self._apply_preset_to_row(existing, p)
                        updated += 1
                    else:
                        skipped_customized += 1
                elif int(existing.preset_version or 0) < target_version:
                    self._apply_preset_to_row(existing, p)
                    updated += 1
                else:
                    unchanged += 1
            await session.commit()
        return {
            "inserted": inserted,
            "updated": updated,
            "skipped_customized": skipped_customized,
            "unchanged": unchanged,
            "total": len(presets),
            "overwrite_customized": overwrite_customized,
        }

    async def reset_preset_agent(self, agent_id: str, preset: dict[str, Any]) -> Optional[dict[str, Any]]:
        if preset.get("agent_id") != agent_id:
            return None
        async with self._session_factory() as session:
            row = await session.get(AgentProfileORM, agent_id)
            if row is None or not row.is_preset:
                return None
            self._apply_preset_to_row(row, preset)
            await session.commit()
            await session.refresh(row)
            return self._serialize_agent(row)

    async def list_agents(self) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(select(AgentProfileORM).order_by(AgentProfileORM.is_preset.desc(), AgentProfileORM.agent_id.asc()))
            ).scalars().all()
            return [self._serialize_agent(r) for r in rows]

    async def get_agent(self, agent_id: str) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(AgentProfileORM, agent_id)
            return self._serialize_agent(row) if row else None

    async def upsert_agent(self, payload: dict[str, Any]) -> dict[str, Any]:
        aid = str(payload.get("agent_id") or f"agent_{uuid.uuid4().hex[:8]}").strip()
        async with self._session_factory() as session:
            row = await session.get(AgentProfileORM, aid)
            if row is None:
                cat = str(payload.get("category") or "").strip() or "custom"
                stag = str(payload.get("style_tag") or "").strip()
                row = AgentProfileORM(
                    agent_id=aid,
                    name=str(payload.get("name") or aid).strip(),
                    is_preset=False,
                    category=cat,
                    style_tag=stag,
                    preset_version=0,
                    is_customized=False,
                )
                session.add(row)
            elif row.is_preset:
                row.is_customized = True
            for field_name in (
                "name", "mention_key", "description", "scene",
                "role_prompt", "rubric_prompt", "tool_protocol_prompt",
                "falsification_prompt", "output_contract_prompt",
            ):
                if field_name in payload and payload[field_name] is not None:
                    setattr(row, field_name, payload[field_name])
            if "category" in payload and payload["category"] is not None and not row.is_preset:
                cat_val = str(payload["category"]).strip()
                if cat_val:
                    row.category = cat_val
            if "style_tag" in payload and payload["style_tag"] is not None:
                row.style_tag = str(payload["style_tag"]).strip()
            for nullable_field in ("provider_id", "model"):
                if nullable_field in payload:
                    val = payload[nullable_field]
                    setattr(row, nullable_field, val.strip() if isinstance(val, str) and val.strip() else None)
            if "tools" in payload and payload["tools"] is not None:
                row.tools_json = json.dumps(sorted(set(payload["tools"])), ensure_ascii=False)
            if "max_steps" in payload and payload["max_steps"] is not None:
                row.max_steps = max(1, min(12, int(payload["max_steps"])))
            if "timeout_seconds" in payload and payload["timeout_seconds"] is not None:
                row.timeout_seconds = max(15, min(300, int(payload["timeout_seconds"])))
            if "temperature" in payload and payload["temperature"] is not None:
                row.temperature = float(payload["temperature"])
            await session.commit()
            await session.refresh(row)
            return self._serialize_agent(row)

    async def delete_agent(self, agent_id: str) -> int:
        async with self._session_factory() as session:
            row = await session.get(AgentProfileORM, agent_id)
            if row is None or row.is_preset:
                return 0
            await session.delete(row)
            await session.commit()
            return 1

    @staticmethod
    def _serialize_agent(r: AgentProfileORM) -> dict[str, Any]:
        preset_def = PRESET_AGENT_MAP.get(r.agent_id)
        latest_version = int(preset_def.get("preset_version", PRESET_TEMPLATE_VERSION)) if preset_def else PRESET_TEMPLATE_VERSION
        has_preset_update = bool(r.is_preset and int(r.preset_version or 0) < latest_version)
        fallback_cat = preset_def.get("category", "specialist") if (r.is_preset and preset_def) else "custom"
        return {
            "agent_id": r.agent_id,
            "name": r.name,
            "mention_key": r.mention_key,
            "description": r.description,
            "is_preset": r.is_preset,
            "category": r.category or fallback_cat,
            "style_tag": r.style_tag or "",
            "preset_version": int(r.preset_version or 0),
            "is_customized": bool(r.is_customized),
            "has_preset_update": has_preset_update,
            "scene": r.scene,
            "provider_id": r.provider_id,
            "model": r.model,
            "role_prompt": r.role_prompt,
            "rubric_prompt": r.rubric_prompt,
            "tool_protocol_prompt": r.tool_protocol_prompt,
            "falsification_prompt": r.falsification_prompt,
            "output_contract_prompt": r.output_contract_prompt,
            "tools": json.loads(r.tools_json or "[]"),
            "max_steps": r.max_steps,
            "timeout_seconds": r.timeout_seconds,
            "temperature": r.temperature,
        }

    # ---------- Chat Sessions, Messages & Tool Artifacts ----------
    async def create_chat_session(
        self,
        *,
        title: str = "新投研会话",
        agent_id: str = "master",
        compaction_anchor: str = "",
    ) -> dict[str, Any]:
        sid = f"sess_{uuid.uuid4().hex[:12]}"
        async with self._session_factory() as session:
            row = ChatSessionORM(
                session_id=sid,
                title=title.strip() or "新投研会话",
                agent_id=agent_id,
                compaction_anchor=compaction_anchor,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return self._serialize_chat_session(row)

    async def list_chat_sessions(self, *, search: str = "", limit: int = 50) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            stmt = select(ChatSessionORM).order_by(ChatSessionORM.updated_at.desc()).limit(limit)
            rows = (await session.execute(stmt)).scalars().all()
            q = search.strip().lower()
            out = []
            for r in rows:
                if q and q not in r.title.lower():
                    continue
                out.append(self._serialize_chat_session(r))
            return out

    async def get_chat_session(self, session_id: str) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(ChatSessionORM, session_id)
            return self._serialize_chat_session(row) if row else None

    async def update_chat_session(
        self,
        session_id: str,
        *,
        title: Optional[str] = None,
        agent_id: Optional[str] = None,
        compaction_anchor: Optional[str] = None,
        compacted_count: Optional[int] = None,
        last_prompt_tokens: Optional[int] = None,
        last_cached_tokens: Optional[int] = None,
        last_cache_hit_rate: Optional[float] = None,
        last_ttft_ms: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(ChatSessionORM, session_id)
            if row is None:
                return None
            if title is not None:
                row.title = title.strip() or row.title
            if agent_id is not None and agent_id.strip():
                row.agent_id = agent_id.strip()
            if compaction_anchor is not None:
                row.compaction_anchor = compaction_anchor
            if compacted_count is not None:
                row.compacted_count = compacted_count
            if last_prompt_tokens is not None:
                row.last_prompt_tokens = last_prompt_tokens
            if last_cached_tokens is not None:
                row.last_cached_tokens = last_cached_tokens
            if last_cache_hit_rate is not None:
                row.last_cache_hit_rate = last_cache_hit_rate
            if last_ttft_ms is not None:
                row.last_ttft_ms = last_ttft_ms
            row.updated_at = _utcnow()
            await session.commit()
            await session.refresh(row)
            return self._serialize_chat_session(row)

    async def delete_chat_session(self, session_id: str) -> int:
        async with self._session_factory() as session:
            await session.execute(delete(ChatMessageORM).where(ChatMessageORM.session_id == session_id))
            await session.execute(delete(ToolArtifactORM).where(ToolArtifactORM.session_id == session_id))
            res = await session.execute(delete(ChatSessionORM).where(ChatSessionORM.session_id == session_id))
            await session.commit()
            return res.rowcount or 0

    async def append_chat_message(
        self,
        *,
        session_id: str,
        role: str,
        content: str,
        agent_id: Optional[str] = None,
        tool_trace: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        async with self._session_factory() as session:
            msg = ChatMessageORM(
                session_id=session_id,
                role=role,
                content=content,
                agent_id=agent_id,
                tool_trace_json=json.dumps(tool_trace or [], ensure_ascii=False),
            )
            session.add(msg)
            sess = await session.get(ChatSessionORM, session_id)
            if sess is not None:
                sess.updated_at = _utcnow()
            await session.commit()
            await session.refresh(msg)
            return self._serialize_chat_message(msg)

    async def list_chat_messages(self, session_id: str, *, active_only: bool = False) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            stmt = select(ChatMessageORM).where(ChatMessageORM.session_id == session_id)
            if active_only:
                stmt = stmt.where(ChatMessageORM.is_compacted.is_(False))
            stmt = stmt.order_by(ChatMessageORM.id.asc())
            rows = (await session.execute(stmt)).scalars().all()
            return [self._serialize_chat_message(r) for r in rows]

    async def mark_messages_compacted(self, message_ids: list[int]) -> None:
        if not message_ids:
            return
        async with self._session_factory() as session:
            rows = (
                await session.execute(select(ChatMessageORM).where(ChatMessageORM.id.in_(message_ids)))
            ).scalars().all()
            for r in rows:
                r.is_compacted = True
            await session.commit()

    async def delete_chat_message(self, message_id: int) -> int:
        async with self._session_factory() as session:
            res = await session.execute(delete(ChatMessageORM).where(ChatMessageORM.id == message_id))
            await session.commit()
            return res.rowcount or 0

    async def save_tool_artifact(self, *, session_id: Optional[str], tool_name: str, payload: Any) -> str:
        aid = f"art_{uuid.uuid4().hex[:12]}"
        async with self._session_factory() as session:
            session.add(
                ToolArtifactORM(
                    artifact_id=aid,
                    session_id=session_id,
                    tool_name=tool_name,
                    payload_json=json.dumps(payload, ensure_ascii=False, default=str),
                )
            )
            await session.commit()
        return aid

    async def get_tool_artifact(self, artifact_id: str) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(ToolArtifactORM, artifact_id)
            if row is None:
                return None
            return {
                "artifact_id": row.artifact_id,
                "session_id": row.session_id,
                "tool_name": row.tool_name,
                "payload": json.loads(row.payload_json or "{}"),
                "created_at": row.created_at.isoformat(),
            }

    async def save_agent_run(
        self,
        *,
        run_id: str,
        agent_id: str,
        session_id: Optional[str],
        prompt: str,
        output: str,
        status: str,
        steps_used: int,
        tool_trace: list[dict[str, Any]],
        usage: dict[str, Any],
        error: str = "",
    ) -> None:
        async with self._session_factory() as session:
            session.add(
                AgentRunORM(
                    run_id=run_id,
                    agent_id=agent_id,
                    session_id=session_id,
                    prompt=prompt[:2000],
                    output=output,
                    status=status,
                    steps_used=steps_used,
                    tool_trace_json=json.dumps(tool_trace, ensure_ascii=False, default=str),
                    usage_json=json.dumps(usage, ensure_ascii=False),
                    error=error[:500],
                )
            )
            await session.commit()

    async def list_agent_runs(self, *, agent_id: Optional[str] = None, limit: int = 20) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            stmt = select(AgentRunORM).order_by(AgentRunORM.created_at.desc()).limit(limit)
            if agent_id:
                stmt = stmt.where(AgentRunORM.agent_id == agent_id)
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    "run_id": r.run_id,
                    "agent_id": r.agent_id,
                    "session_id": r.session_id,
                    "prompt": r.prompt,
                    "output": r.output,
                    "status": r.status,
                    "steps_used": r.steps_used,
                    "tool_trace": json.loads(r.tool_trace_json or "[]"),
                    "usage": json.loads(r.usage_json or "{}"),
                    "error": r.error,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]

    @staticmethod
    def _serialize_chat_session(r: ChatSessionORM) -> dict[str, Any]:
        return {
            "session_id": r.session_id,
            "title": r.title,
            "agent_id": r.agent_id,
            "compaction_anchor": r.compaction_anchor,
            "compacted_count": r.compacted_count,
            "last_prompt_tokens": r.last_prompt_tokens,
            "last_cached_tokens": r.last_cached_tokens,
            "last_cache_hit_rate": r.last_cache_hit_rate,
            "last_ttft_ms": r.last_ttft_ms,
            "created_at": r.created_at.isoformat(),
            "updated_at": r.updated_at.isoformat(),
        }

    @staticmethod
    def _serialize_chat_message(r: ChatMessageORM) -> dict[str, Any]:
        return {
            "id": r.id,
            "session_id": r.session_id,
            "role": r.role,
            "content": r.content,
            "agent_id": r.agent_id,
            "tool_trace": json.loads(r.tool_trace_json or "[]"),
            "is_compacted": r.is_compacted,
            "created_at": r.created_at.isoformat(),
        }
