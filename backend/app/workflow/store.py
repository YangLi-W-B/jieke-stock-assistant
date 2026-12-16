from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, Integer, String, Text, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.storage.sqlite import Base
from app.workflow.models import (
    NodeExecutionState,
    WorkflowGraph,
    WorkflowRecord,
    WorkflowReportRecord,
    WorkflowRunRecord,
    WorkflowRunStatus,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WorkflowORM(Base):
    __tablename__ = "workflows"

    workflow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="custom", nullable=False)
    is_template: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    graph_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class WorkflowRunORM(Base):
    __tablename__ = "workflow_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    trigger_source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    trigger_input_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", nullable=False)
    node_states_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    final_output: Mapped[str] = mapped_column(Text, default="", nullable=False)
    report_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowReportORM(Base):
    __tablename__ = "workflow_reports"

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="research", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    content_markdown: Mapped[str] = mapped_column(Text, default="", nullable=False)
    related_codes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class WorkflowStore:
    """Async SQLite repository for DAG workflows, execution runs, and archived AI reports."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def seed_templates(self, templates: list[dict[str, Any]]) -> None:
        async with self._session_factory() as session:
            for tpl in templates:
                wid = str(tpl["workflow_id"])
                g = WorkflowGraph.model_validate(tpl["graph"])
                existing = await session.get(WorkflowORM, wid)
                if existing is not None:
                    # Auto-migrate unmodified built-in templates if legacy agent_ids were seeded previously
                    if existing.is_template and int(existing.version) == 1:
                        legacy_markers = (
                            "market_sentiment_analyst",
                            "lhb_hotmoney_analyst",
                            "chief_research_editor",
                            "stock_technical_analyst",
                            "sector_rotation_analyst",
                        )
                        if any(m in (existing.graph_json or "") for m in legacy_markers):
                            existing.graph_json = g.model_dump_json()
                            existing.updated_at = _utcnow()
                    continue
                now = _utcnow()
                session.add(
                    WorkflowORM(
                        workflow_id=wid,
                        name=str(tpl["name"]),
                        description=str(tpl.get("description", "")),
                        category=str(tpl.get("category", "template")),
                        is_template=True,
                        graph_json=g.model_dump_json(),
                        version=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
            await session.commit()

    async def list_workflows(self) -> list[WorkflowRecord]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(WorkflowORM).order_by(WorkflowORM.is_template.desc(), WorkflowORM.updated_at.desc())
                )
            ).scalars().all()
            return [self._to_workflow(r) for r in rows]

    async def get_workflow(self, workflow_id: str) -> Optional[WorkflowRecord]:
        async with self._session_factory() as session:
            row = await session.get(WorkflowORM, workflow_id)
            return self._to_workflow(row) if row else None

    async def upsert_workflow(
        self,
        *,
        workflow_id: Optional[str] = None,
        name: str,
        description: str = "",
        category: str = "custom",
        graph: WorkflowGraph,
    ) -> WorkflowRecord:
        wid = (workflow_id or "").strip() or f"wf_{uuid.uuid4().hex[:10]}"
        now = _utcnow()
        async with self._session_factory() as session:
            row = await session.get(WorkflowORM, wid)
            if row is None:
                row = WorkflowORM(
                    workflow_id=wid,
                    name=name.strip(),
                    description=description.strip(),
                    category=category,
                    is_template=False,
                    graph_json=graph.model_dump_json(),
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
            else:
                row.name = name.strip()
                row.description = description.strip()
                row.category = category or row.category
                row.graph_json = graph.model_dump_json()
                row.version = int(row.version) + 1
                row.updated_at = now
            await session.commit()
            await session.refresh(row)
            return self._to_workflow(row)

    async def delete_workflow(self, workflow_id: str) -> bool:
        async with self._session_factory() as session:
            row = await session.get(WorkflowORM, workflow_id)
            if row is None or row.is_template:
                return False
            await session.delete(row)
            await session.commit()
            return True

    # ---------- Workflow Runs ----------
    async def create_run(
        self,
        *,
        run_id: Optional[str] = None,
        workflow_id: str,
        workflow_name: str,
        trigger_source: str = "manual",
        trigger_input: Optional[dict[str, Any]] = None,
        node_states: Optional[dict[str, NodeExecutionState]] = None,
    ) -> WorkflowRunRecord:
        rid = (run_id or "").strip() or f"wfr_{uuid.uuid4().hex[:12]}"
        now = _utcnow()
        serialized_states = {k: v.model_dump(mode="json") for k, v in (node_states or {}).items()}
        row = WorkflowRunORM(
            run_id=rid,
            workflow_id=workflow_id,
            workflow_name=workflow_name,
            trigger_source=trigger_source,
            trigger_input_json=json.dumps(trigger_input or {}, ensure_ascii=False),
            status="PENDING",
            node_states_json=json.dumps(serialized_states, ensure_ascii=False),
            final_output="",
            report_id=None,
            error="",
            created_at=now,
            completed_at=None,
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return self._to_run(row)

    async def update_run(
        self,
        run_id: str,
        *,
        status: Optional[WorkflowRunStatus] = None,
        node_states: Optional[dict[str, NodeExecutionState]] = None,
        final_output: Optional[str] = None,
        report_id: Optional[str] = None,
        error: Optional[str] = None,
        completed: bool = False,
    ) -> Optional[WorkflowRunRecord]:
        async with self._session_factory() as session:
            row = await session.get(WorkflowRunORM, run_id)
            if row is None:
                return None
            if status is not None:
                row.status = status
            if node_states is not None:
                row.node_states_json = json.dumps(
                    {k: v.model_dump(mode="json") for k, v in node_states.items()},
                    ensure_ascii=False,
                )
            if final_output is not None:
                row.final_output = final_output
            if report_id is not None:
                row.report_id = report_id
            if error is not None:
                row.error = error[:1000]
            if completed:
                row.completed_at = _utcnow()
            await session.commit()
            await session.refresh(row)
            return self._to_run(row)

    async def get_run(self, run_id: str) -> Optional[WorkflowRunRecord]:
        async with self._session_factory() as session:
            row = await session.get(WorkflowRunORM, run_id)
            return self._to_run(row) if row else None

    async def list_runs(self, *, workflow_id: Optional[str] = None, limit: int = 30) -> list[WorkflowRunRecord]:
        async with self._session_factory() as session:
            stmt = select(WorkflowRunORM)
            if workflow_id:
                stmt = stmt.where(WorkflowRunORM.workflow_id == workflow_id)
            stmt = stmt.order_by(WorkflowRunORM.created_at.desc()).limit(max(1, min(100, limit)))
            rows = (await session.execute(stmt)).scalars().all()
            return [self._to_run(r) for r in rows]

    # ---------- Archived Workflow Reports ----------
    async def create_report(
        self,
        *,
        workflow_id: str,
        run_id: str,
        title: str,
        category: str = "research",
        summary: str = "",
        content_markdown: str = "",
        related_codes: Optional[list[str]] = None,
    ) -> WorkflowReportRecord:
        rep_id = f"rep_{uuid.uuid4().hex[:12]}"
        now = _utcnow()
        row = WorkflowReportORM(
            report_id=rep_id,
            workflow_id=workflow_id,
            run_id=run_id,
            title=title[:200],
            category=category,
            summary=summary[:1000],
            content_markdown=content_markdown,
            related_codes_json=json.dumps(list(related_codes or []), ensure_ascii=False),
            created_at=now,
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return self._to_report(row)

    async def list_reports(self, *, limit: int = 30) -> list[WorkflowReportRecord]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(WorkflowReportORM)
                    .order_by(WorkflowReportORM.created_at.desc())
                    .limit(max(1, min(100, limit)))
                )
            ).scalars().all()
            return [self._to_report(r) for r in rows]

    async def get_report(self, report_id: str) -> Optional[WorkflowReportRecord]:
        async with self._session_factory() as session:
            row = await session.get(WorkflowReportORM, report_id)
            return self._to_report(row) if row else None

    @staticmethod
    def _to_workflow(r: WorkflowORM) -> WorkflowRecord:
        return WorkflowRecord(
            workflow_id=r.workflow_id,
            name=r.name,
            description=r.description or "",
            category=r.category or "custom",
            is_template=bool(r.is_template),
            graph=WorkflowGraph.model_validate_json(r.graph_json or "{}"),
            version=int(r.version or 1),
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    @staticmethod
    def _to_run(r: WorkflowRunORM) -> WorkflowRunRecord:
        raw_states = json.loads(r.node_states_json or "{}")
        return WorkflowRunRecord(
            run_id=r.run_id,
            workflow_id=r.workflow_id,
            workflow_name=r.workflow_name or "",
            trigger_source=r.trigger_source or "manual",
            trigger_input=json.loads(r.trigger_input_json or "{}"),
            status=r.status,  # type: ignore[arg-type]
            node_states={k: NodeExecutionState.model_validate(v) for k, v in raw_states.items()},
            final_output=r.final_output or "",
            report_id=r.report_id,
            error=r.error or "",
            created_at=r.created_at,
            completed_at=r.completed_at,
        )

    @staticmethod
    def _to_report(r: WorkflowReportORM) -> WorkflowReportRecord:
        return WorkflowReportRecord(
            report_id=r.report_id,
            workflow_id=r.workflow_id,
            run_id=r.run_id,
            title=r.title,
            category=r.category or "research",
            summary=r.summary or "",
            content_markdown=r.content_markdown or "",
            related_codes=json.loads(r.related_codes_json or "[]"),
            created_at=r.created_at,
        )
