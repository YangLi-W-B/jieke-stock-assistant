from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, Integer, String, Text, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.scheduler.models import (
    CalendarMode,
    JobType,
    ScheduledJobRecord,
    SchedulerRunRecord,
    SchedulerRunStatus,
    ScreenerSnapshotRecord,
)
from app.storage.sqlite import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


PRESET_SCHEDULED_JOBS: list[dict[str, Any]] = [
    {
        "job_id": "job_pre_sync_basics",
        "name": "盘前证券列表与日历更新",
        "description": "每个交易日 08:45 自动更新全 A 证券基础资料与交易日历，休市日自动跳过。",
        "job_type": "DATA_SYNC",
        "cron_expr": "45 8 * * 1-5",
        "calendar_mode": "TRADING_DAY_ONLY",
        "config": {"sync_action": "stock_basic"},
        "enabled": True,
        "max_retries": 1,
    },
    {
        "job_id": "job_pre_market_brief",
        "name": "盘前 AI 早报自动推送",
        "description": "每个交易日 08:50 触发「盘前早报流」DAG 工作流并归档/推送。",
        "job_type": "WORKFLOW_RUN",
        "cron_expr": "50 8 * * 1-5",
        "calendar_mode": "TRADING_DAY_ONLY",
        "config": {"workflow_id": "tpl_pre_market_brief"},
        "enabled": True,
        "max_retries": 1,
    },
    {
        "job_id": "job_close_daily_sync",
        "name": "收盘全量日线/估值/资金落库",
        "description": "每个交易日 15:15 收盘后增量同步最新日线、日度估值快照与资金流。",
        "job_type": "DATA_SYNC",
        "cron_expr": "15 15 * * 1-5",
        "calendar_mode": "TRADING_DAY_ONLY",
        "config": {"sync_action": "daily_close_sync"},
        "enabled": True,
        "max_retries": 2,
    },
    {
        "job_id": "job_post_screener_scan",
        "name": "收盘策略选股巡检",
        "description": "每个交易日 15:30 自动执行「放量突破 20 日新高」选股并留存每日候选快照。",
        "job_type": "SCREENER_SCAN",
        "cron_expr": "30 15 * * 1-5",
        "calendar_mode": "TRADING_DAY_ONLY",
        "config": {"strategy_id": "preset_vol_breakout_20d"},
        "enabled": True,
        "max_retries": 1,
    },
    {
        "job_id": "job_post_initial_review",
        "name": "盘后初复盘工作流",
        "description": "每个交易日 15:40 运行「盘后全维复盘与选股流」，生成初版复盘研报。",
        "job_type": "WORKFLOW_RUN",
        "cron_expr": "40 15 * * 1-5",
        "calendar_mode": "TRADING_DAY_ONLY",
        "config": {"workflow_id": "tpl_post_market_review"},
        "enabled": True,
        "max_retries": 1,
    },
    {
        "job_id": "job_lhb_sync_1730",
        "name": "龙虎榜与连板盘后补抓",
        "description": "每个交易日 17:30 错峰补抓当日披露的龙虎榜席位与连板梯队数据。",
        "job_type": "DATA_SYNC",
        "cron_expr": "30 17 * * 1-5",
        "calendar_mode": "TRADING_DAY_ONLY",
        "config": {"sync_action": "lhb_and_limit_up"},
        "enabled": True,
        "max_retries": 2,
    },
    {
        "job_id": "job_lhb_deep_review_1845",
        "name": "18:45 含龙虎榜深度复盘",
        "description": "每个交易日 18:45 待龙虎榜披露完整后，触发最终版盘后深度复盘并推送。",
        "job_type": "WORKFLOW_RUN",
        "cron_expr": "45 18 * * 1-5",
        "calendar_mode": "TRADING_DAY_ONLY",
        "config": {"workflow_id": "tpl_post_market_review"},
        "enabled": True,
        "max_retries": 1,
    },
]


class ScheduledJobORM(Base):
    __tablename__ = "scheduled_jobs"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    job_type: Mapped[str] = mapped_column(String(32), nullable=False)
    cron_expr: Mapped[str] = mapped_column(String(64), nullable=False)
    calendar_mode: Mapped[str] = mapped_column(String(32), default="TRADING_DAY_ONLY", nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_preset: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    last_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class SchedulerRunORM(Base):
    __tablename__ = "scheduler_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    job_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    job_type: Mapped[str] = mapped_column(String(32), nullable=False)
    trigger_mode: Mapped[str] = mapped_column(String(16), default="schedule", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="RUNNING", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ScreenerSnapshotORM(Base):
    __tablename__ = "screener_snapshots"

    snapshot_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    trade_date: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    strategy_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    candidates_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class SchedulerStore:
    """Async SQLite repository for trading-calendar scheduled jobs, execution logs, and daily screener snapshots."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def seed_presets(self) -> None:
        async with self._session_factory() as session:
            for p in PRESET_SCHEDULED_JOBS:
                jid = str(p["job_id"])
                if await session.get(ScheduledJobORM, jid) is not None:
                    continue
                now = _utcnow()
                session.add(
                    ScheduledJobORM(
                        job_id=jid,
                        name=str(p["name"]),
                        description=str(p.get("description", "")),
                        job_type=str(p["job_type"]),
                        cron_expr=str(p["cron_expr"]),
                        calendar_mode=str(p.get("calendar_mode", "TRADING_DAY_ONLY")),
                        config_json=json.dumps(p.get("config") or {}, ensure_ascii=False),
                        enabled=bool(p.get("enabled", True)),
                        is_preset=True,
                        max_retries=int(p.get("max_retries", 1)),
                        created_at=now,
                        updated_at=now,
                    )
                )
            await session.commit()

    async def list_jobs(self) -> list[ScheduledJobRecord]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(ScheduledJobORM).order_by(ScheduledJobORM.is_preset.desc(), ScheduledJobORM.cron_expr.asc())
                )
            ).scalars().all()
            return [self._to_job(r) for r in rows]

    async def get_job(self, job_id: str) -> Optional[ScheduledJobRecord]:
        async with self._session_factory() as session:
            row = await session.get(ScheduledJobORM, job_id)
            return self._to_job(row) if row else None

    async def upsert_job(
        self,
        *,
        job_id: Optional[str] = None,
        name: str,
        description: str = "",
        job_type: JobType,
        cron_expr: str,
        calendar_mode: CalendarMode = "TRADING_DAY_ONLY",
        config: Optional[dict[str, Any]] = None,
        enabled: bool = True,
        max_retries: int = 1,
    ) -> ScheduledJobRecord:
        jid = (job_id or "").strip() or f"job_{uuid.uuid4().hex[:10]}"
        now = _utcnow()
        async with self._session_factory() as session:
            row = await session.get(ScheduledJobORM, jid)
            if row is None:
                row = ScheduledJobORM(
                    job_id=jid,
                    name=name.strip(),
                    description=description.strip(),
                    job_type=job_type,
                    cron_expr=cron_expr.strip(),
                    calendar_mode=calendar_mode,
                    config_json=json.dumps(config or {}, ensure_ascii=False),
                    enabled=enabled,
                    is_preset=False,
                    max_retries=max(0, min(5, int(max_retries))),
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
            else:
                row.name = name.strip()
                row.description = description.strip()
                row.job_type = job_type
                row.cron_expr = cron_expr.strip()
                row.calendar_mode = calendar_mode
                row.config_json = json.dumps(config or {}, ensure_ascii=False)
                row.enabled = enabled
                row.max_retries = max(0, min(5, int(max_retries)))
                row.updated_at = now
            await session.commit()
            await session.refresh(row)
            return self._to_job(row)

    async def update_job_last_run(self, job_id: str, *, status: str, summary: str) -> None:
        async with self._session_factory() as session:
            row = await session.get(ScheduledJobORM, job_id)
            if row is not None:
                row.last_run_at = _utcnow()
                row.last_status = status
                row.last_summary = summary[:400]
                await session.commit()

    async def delete_job(self, job_id: str) -> bool:
        async with self._session_factory() as session:
            row = await session.get(ScheduledJobORM, job_id)
            if row is None or row.is_preset:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def record_run(
        self,
        *,
        job_id: str,
        job_name: str,
        job_type: JobType,
        trigger_mode: str,
        status: SchedulerRunStatus,
        attempts: int,
        duration_ms: int,
        summary: str = "",
        error: str = "",
    ) -> SchedulerRunRecord:
        rid = f"srun_{uuid.uuid4().hex[:12]}"
        now = _utcnow()
        row = SchedulerRunORM(
            run_id=rid,
            job_id=job_id,
            job_name=job_name,
            job_type=job_type,
            trigger_mode=trigger_mode,
            status=status,
            attempts=attempts,
            duration_ms=duration_ms,
            summary=summary[:600],
            error=error[:600],
            started_at=now,
            finished_at=now,
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return self._to_run(row)

    async def list_runs(self, *, job_id: Optional[str] = None, limit: int = 40) -> list[SchedulerRunRecord]:
        async with self._session_factory() as session:
            stmt = select(SchedulerRunORM)
            if job_id:
                stmt = stmt.where(SchedulerRunORM.job_id == job_id)
            stmt = stmt.order_by(SchedulerRunORM.started_at.desc()).limit(max(1, min(100, limit)))
            rows = (await session.execute(stmt)).scalars().all()
            return [self._to_run(r) for r in rows]

    async def save_screener_snapshot(
        self,
        *,
        trade_date: str,
        strategy_id: str,
        strategy_name: str,
        candidates: list[dict[str, Any]],
    ) -> ScreenerSnapshotRecord:
        sid = f"snap_{uuid.uuid4().hex[:12]}"
        now = _utcnow()
        row = ScreenerSnapshotORM(
            snapshot_id=sid,
            trade_date=trade_date,
            strategy_id=strategy_id,
            strategy_name=strategy_name,
            candidate_count=len(candidates),
            candidates_json=json.dumps(candidates[:30], ensure_ascii=False),
            created_at=now,
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return self._to_snapshot(row)

    async def list_screener_snapshots(self, *, limit: int = 30) -> list[ScreenerSnapshotRecord]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(ScreenerSnapshotORM).order_by(ScreenerSnapshotORM.created_at.desc()).limit(max(1, min(100, limit)))
                )
            ).scalars().all()
            return [self._to_snapshot(r) for r in rows]

    @staticmethod
    def _to_job(r: ScheduledJobORM) -> ScheduledJobRecord:
        return ScheduledJobRecord(
            job_id=r.job_id,
            name=r.name,
            description=r.description or "",
            job_type=r.job_type,  # type: ignore[arg-type]
            cron_expr=r.cron_expr,
            calendar_mode=r.calendar_mode,  # type: ignore[arg-type]
            config=json.loads(r.config_json or "{}"),
            enabled=bool(r.enabled),
            is_preset=bool(r.is_preset),
            max_retries=int(r.max_retries) if r.max_retries is not None else 1,
            last_run_at=r.last_run_at.isoformat() if r.last_run_at else None,
            last_status=r.last_status,
            last_summary=r.last_summary or "",
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    @staticmethod
    def _to_run(r: SchedulerRunORM) -> SchedulerRunRecord:
        return SchedulerRunRecord(
            run_id=r.run_id,
            job_id=r.job_id,
            job_name=r.job_name or "",
            job_type=r.job_type,  # type: ignore[arg-type]
            trigger_mode=r.trigger_mode,  # type: ignore[arg-type]
            status=r.status,  # type: ignore[arg-type]
            attempts=int(r.attempts or 1),
            duration_ms=int(r.duration_ms or 0),
            summary=r.summary or "",
            error=r.error or "",
            started_at=r.started_at,
            finished_at=r.finished_at,
        )

    @staticmethod
    def _to_snapshot(r: ScreenerSnapshotORM) -> ScreenerSnapshotRecord:
        return ScreenerSnapshotRecord(
            snapshot_id=r.snapshot_id,
            trade_date=r.trade_date,
            strategy_id=r.strategy_id,
            strategy_name=r.strategy_name or "",
            candidate_count=int(r.candidate_count or 0),
            candidates=json.loads(r.candidates_json or "[]"),
            created_at=r.created_at,
        )
