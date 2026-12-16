from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.quant.models import (
    BacktestConfig,
    BacktestMetrics,
    BacktestRunRecord,
    BacktestStatus,
    BacktestTrade,
    ConditionGroup,
    EquityPoint,
    MonthlyReturnCell,
    SortSpec,
    StrategyRecord,
    StrategyType,
    StrategyVersionRecord,
)
from app.storage.sqlite import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class StrategyORM(Base):
    __tablename__ = "screener_strategies"

    strategy_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    strategy_type: Mapped[str] = mapped_column(String(16), default="condition", nullable=False)
    is_preset: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    condition_group_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    python_code: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sort_spec_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    max_candidates: Mapped[int] = mapped_column(Integer, default=50, nullable=False)
    live_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    live_only_reasons_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class StrategyVersionORM(Base):
    __tablename__ = "screener_strategy_versions"

    version_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    strategy_type: Mapped[str] = mapped_column(String(16), default="condition", nullable=False)
    condition_group_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    python_code: Mapped[str] = mapped_column(Text, default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class BacktestRunORM(Base):
    __tablename__ = "backtest_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    strategy_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", nullable=False)
    progress_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    progress_message: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    benchmark_is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    equity_curve_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    monthly_returns_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    trades_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class QuantStore:
    """Async SQLite repository for Phase 3 screener strategies, versions, and backtest runs."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def seed_preset_strategies(self, presets: list[dict[str, Any]]) -> None:
        async with self._session_factory() as session:
            for item in presets:
                sid = str(item["strategy_id"])
                existing = await session.get(StrategyORM, sid)
                if existing is not None:
                    continue
                cg = item.get("condition_group") or ConditionGroup()
                if isinstance(cg, dict):
                    cg = ConditionGroup.model_validate(cg)
                ss = item.get("sort_spec") or SortSpec()
                if isinstance(ss, dict):
                    ss = SortSpec.model_validate(ss)
                now = _utcnow()
                row = StrategyORM(
                    strategy_id=sid,
                    name=str(item["name"]),
                    description=str(item.get("description", "")),
                    strategy_type=str(item.get("strategy_type", "condition")),
                    is_preset=True,
                    condition_group_json=cg.model_dump_json(),
                    python_code=str(item.get("python_code", "")),
                    sort_spec_json=ss.model_dump_json(),
                    max_candidates=int(item.get("max_candidates", 50)),
                    live_only=bool(item.get("live_only", False)),
                    live_only_reasons_json=json.dumps(item.get("live_only_reasons", []), ensure_ascii=False),
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                session.add(
                    StrategyVersionORM(
                        strategy_id=sid,
                        version=1,
                        strategy_type=row.strategy_type,
                        condition_group_json=row.condition_group_json,
                        python_code=row.python_code,
                        note="内置预设模板",
                        created_at=now,
                    )
                )
            await session.commit()

    async def list_strategies(self) -> list[StrategyRecord]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(StrategyORM).order_by(StrategyORM.is_preset.desc(), StrategyORM.updated_at.desc())
                )
            ).scalars().all()
            return [self._to_strategy(r) for r in rows]

    async def get_strategy(self, strategy_id: str) -> Optional[StrategyRecord]:
        async with self._session_factory() as session:
            row = await session.get(StrategyORM, strategy_id)
            return self._to_strategy(row) if row else None

    async def upsert_strategy(
        self,
        *,
        strategy_id: Optional[str] = None,
        name: str,
        description: str = "",
        strategy_type: StrategyType = "condition",
        condition_group: Optional[ConditionGroup] = None,
        python_code: str = "",
        sort_spec: Optional[SortSpec] = None,
        max_candidates: int = 50,
        live_only: bool = False,
        live_only_reasons: Optional[list[str]] = None,
        is_preset: Optional[bool] = None,
        note: str = "",
    ) -> StrategyRecord:
        sid = (strategy_id or "").strip() or f"strat_{uuid.uuid4().hex[:10]}"
        cg = condition_group or ConditionGroup()
        ss = sort_spec or SortSpec()
        reasons = list(live_only_reasons or [])
        now = _utcnow()

        async with self._session_factory() as session:
            row = await session.get(StrategyORM, sid)
            if row is None:
                row = StrategyORM(
                    strategy_id=sid,
                    name=name.strip(),
                    description=description.strip(),
                    strategy_type=strategy_type,
                    is_preset=bool(is_preset) if is_preset is not None else False,
                    condition_group_json=cg.model_dump_json(),
                    python_code=python_code,
                    sort_spec_json=ss.model_dump_json(),
                    max_candidates=max(1, min(200, int(max_candidates))),
                    live_only=live_only,
                    live_only_reasons_json=json.dumps(reasons, ensure_ascii=False),
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
            else:
                row.name = name.strip()
                row.description = description.strip()
                row.strategy_type = strategy_type
                row.condition_group_json = cg.model_dump_json()
                row.python_code = python_code
                row.sort_spec_json = ss.model_dump_json()
                row.max_candidates = max(1, min(200, int(max_candidates)))
                row.live_only = live_only
                row.live_only_reasons_json = json.dumps(reasons, ensure_ascii=False)
                row.version = int(row.version) + 1
                row.updated_at = now

            session.add(
                StrategyVersionORM(
                    strategy_id=sid,
                    version=row.version,
                    strategy_type=row.strategy_type,
                    condition_group_json=row.condition_group_json,
                    python_code=row.python_code,
                    note=note.strip() or f"v{row.version} 保存",
                    created_at=now,
                )
            )
            await session.commit()
            await session.refresh(row)
            return self._to_strategy(row)

    async def list_strategy_versions(self, strategy_id: str, limit: int = 30) -> list[StrategyVersionRecord]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(StrategyVersionORM)
                    .where(StrategyVersionORM.strategy_id == strategy_id)
                    .order_by(StrategyVersionORM.version.desc())
                    .limit(limit)
                )
            ).scalars().all()
            return [
                StrategyVersionRecord(
                    version_id=r.version_id,
                    strategy_id=r.strategy_id,
                    version=r.version,
                    strategy_type=r.strategy_type,  # type: ignore[arg-type]
                    condition_group=ConditionGroup.model_validate_json(r.condition_group_json or "{}"),
                    python_code=r.python_code or "",
                    note=r.note or "",
                    created_at=r.created_at,
                )
                for r in rows
            ]

    async def delete_strategy(self, strategy_id: str) -> bool:
        async with self._session_factory() as session:
            row = await session.get(StrategyORM, strategy_id)
            if row is None or row.is_preset:
                return False
            await session.execute(delete(StrategyVersionORM).where(StrategyVersionORM.strategy_id == strategy_id))
            await session.delete(row)
            await session.commit()
            return True

    # ---------- Backtest Runs ----------
    async def create_backtest_run(
        self,
        *,
        run_id: Optional[str] = None,
        strategy_id: str,
        strategy_name: str,
        config: BacktestConfig,
    ) -> BacktestRunRecord:
        rid = (run_id or "").strip() or f"bt_{uuid.uuid4().hex[:12]}"
        now = _utcnow()
        row = BacktestRunORM(
            run_id=rid,
            strategy_id=strategy_id,
            strategy_name=strategy_name,
            status="PENDING",
            progress_pct=0.0,
            progress_message="准备导出历史数据切片...",
            benchmark_is_synthetic=False,
            config_json=config.model_dump_json(),
            metrics_json=BacktestMetrics().model_dump_json(),
            equity_curve_json="[]",
            monthly_returns_json="[]",
            trades_json="[]",
            error="",
            created_at=now,
            completed_at=None,
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return self._to_backtest_run(row)

    async def update_backtest_run(
        self,
        run_id: str,
        *,
        status: Optional[BacktestStatus] = None,
        progress_pct: Optional[float] = None,
        progress_message: Optional[str] = None,
        benchmark_is_synthetic: Optional[bool] = None,
        metrics: Optional[dict[str, Any]] = None,
        equity_curve: Optional[list[dict[str, Any]]] = None,
        monthly_returns: Optional[list[dict[str, Any]]] = None,
        trades: Optional[list[dict[str, Any]]] = None,
        error: Optional[str] = None,
        completed: bool = False,
    ) -> Optional[BacktestRunRecord]:
        async with self._session_factory() as session:
            row = await session.get(BacktestRunORM, run_id)
            if row is None:
                return None
            if status is not None:
                row.status = status
            if progress_pct is not None:
                row.progress_pct = round(max(0.0, min(100.0, float(progress_pct))), 1)
            if progress_message is not None:
                row.progress_message = progress_message[:250]
            if benchmark_is_synthetic is not None:
                row.benchmark_is_synthetic = benchmark_is_synthetic
            if metrics is not None:
                row.metrics_json = json.dumps(metrics, ensure_ascii=False)
            if equity_curve is not None:
                row.equity_curve_json = json.dumps(equity_curve, ensure_ascii=False)
            if monthly_returns is not None:
                row.monthly_returns_json = json.dumps(monthly_returns, ensure_ascii=False)
            if trades is not None:
                row.trades_json = json.dumps(trades, ensure_ascii=False)
            if error is not None:
                row.error = error[:1000]
            if completed:
                row.completed_at = _utcnow()
            await session.commit()
            await session.refresh(row)
            return self._to_backtest_run(row)

    async def get_backtest_run(self, run_id: str) -> Optional[BacktestRunRecord]:
        async with self._session_factory() as session:
            row = await session.get(BacktestRunORM, run_id)
            return self._to_backtest_run(row) if row else None

    async def list_backtest_runs(
        self,
        *,
        strategy_id: Optional[str] = None,
        limit: int = 30,
    ) -> list[BacktestRunRecord]:
        async with self._session_factory() as session:
            stmt = select(BacktestRunORM)
            if strategy_id:
                stmt = stmt.where(BacktestRunORM.strategy_id == strategy_id)
            stmt = stmt.order_by(BacktestRunORM.created_at.desc()).limit(max(1, min(100, limit)))
            rows = (await session.execute(stmt)).scalars().all()
            return [self._to_backtest_run(r) for r in rows]

    async def delete_backtest_run(self, run_id: str) -> bool:
        async with self._session_factory() as session:
            row = await session.get(BacktestRunORM, run_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    @staticmethod
    def _to_strategy(r: StrategyORM) -> StrategyRecord:
        return StrategyRecord(
            strategy_id=r.strategy_id,
            name=r.name,
            description=r.description or "",
            strategy_type=r.strategy_type,  # type: ignore[arg-type]
            is_preset=bool(r.is_preset),
            condition_group=ConditionGroup.model_validate_json(r.condition_group_json or "{}"),
            python_code=r.python_code or "",
            sort_spec=SortSpec.model_validate_json(r.sort_spec_json or "{}"),
            max_candidates=int(r.max_candidates or 50),
            live_only=bool(r.live_only),
            live_only_reasons=json.loads(r.live_only_reasons_json or "[]"),
            version=int(r.version or 1),
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    @staticmethod
    def _to_backtest_run(r: BacktestRunORM) -> BacktestRunRecord:
        return BacktestRunRecord(
            run_id=r.run_id,
            strategy_id=r.strategy_id,
            strategy_name=r.strategy_name or "",
            status=r.status,  # type: ignore[arg-type]
            progress_pct=float(r.progress_pct or 0.0),
            progress_message=r.progress_message or "",
            benchmark_is_synthetic=bool(r.benchmark_is_synthetic),
            config=BacktestConfig.model_validate_json(r.config_json or "{}"),
            metrics=BacktestMetrics.model_validate_json(r.metrics_json or "{}"),
            equity_curve=[EquityPoint(**pt) for pt in json.loads(r.equity_curve_json or "[]")],
            monthly_returns=[MonthlyReturnCell(**m) for m in json.loads(r.monthly_returns_json or "[]")],
            trades=[BacktestTrade(**t) for t in json.loads(r.trades_json or "[]")],
            error=r.error or "",
            created_at=r.created_at,
            completed_at=r.completed_at,
        )
