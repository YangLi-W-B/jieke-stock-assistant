from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.storage.sqlite import Base
from app.timemachine.models import (
    AccuracyPoint,
    BucketWinRateItem,
    ReviewNoteCreateRequest,
    ReviewNoteRecord,
    ReviewNoteUpdateRequest,
    TagWinRateItem,
    TimeMachineStatsResponse,
)

_VERDICT_LABELS: dict[str, str] = {
    "BULLISH": "看涨 (BULLISH)",
    "NEUTRAL": "震荡 (NEUTRAL)",
    "BEARISH": "看跌 (BEARISH)",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.isoformat()


def _iso_opt(dt: Optional[datetime]) -> Optional[str]:
    return _iso(dt) if dt is not None else None


def _clean_tags(tags: list[str]) -> list[str]:
    return list(dict.fromkeys(str(t).strip() for t in tags if str(t).strip()))


def _yaml_str(value: str) -> str:
    """Serialize a string as a JSON-compatible double-quoted YAML 1.2 scalar."""
    return json.dumps(str(value), ensure_ascii=False)


def _yaml_num(value: Optional[float | int]) -> str:
    return "null" if value is None else str(value)


def _yaml_bool(value: Optional[bool]) -> str:
    if value is None:
        return "null"
    return "true" if value else "false"


class TimeMachineDrillORM(Base):
    __tablename__ = "timemachine_drills"

    drill_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ts_code: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    as_of_date: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    window_size: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    blind_mode: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    source_type: Mapped[str] = mapped_column(String(16), default="random", nullable=False)
    scenario_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    is_repeat: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    counts_for_stats: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True, nullable=False)
    context_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    future_bars_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    prediction: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    horizon: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    setup_tags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    actual_return_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    is_correct: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    analog_summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    ai_critique: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )
    revealed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )


class ReviewNoteORM(Base):
    __tablename__ = "review_notes"

    note_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    note_type: Mapped[str] = mapped_column(String(16), default="manual", index=True, nullable=False)
    drill_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    ts_code: Mapped[str] = mapped_column(String(16), default="", index=True, nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    trade_date: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content_md: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    verdict: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    horizon: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    outcome_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    is_correct: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    snapshot_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    ai_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, index=True
    )


class TimeMachineStore:
    """Async SQLite repository for TimeMachine drills, review notes, stats, and Markdown export."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    # ---------- Blind Drills ----------
    async def create_drill(
        self,
        *,
        ts_code: str,
        stock_name: str,
        as_of_date: str,
        window_size: int,
        blind_mode: bool,
        source_type: str,
        scenario_id: Optional[str],
        is_repeat: bool,
        counts_for_stats: bool,
        context_pack: dict[str, Any],
        future_bars: list[dict[str, Any]],
    ) -> dict[str, Any]:
        did = f"drill_{uuid.uuid4().hex[:12]}"
        now = _utcnow()
        row = TimeMachineDrillORM(
            drill_id=did,
            ts_code=ts_code,
            stock_name=stock_name,
            as_of_date=as_of_date,
            window_size=int(window_size),
            blind_mode=bool(blind_mode),
            source_type=source_type,
            scenario_id=scenario_id or None,
            is_repeat=bool(is_repeat),
            counts_for_stats=bool(counts_for_stats),
            status="pending",
            context_json=json.dumps(context_pack or {}, ensure_ascii=False),
            future_bars_json=json.dumps(future_bars or [], ensure_ascii=False),
            setup_tags_json="[]",
            analog_summary_json="{}",
            created_at=now,
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return self._to_drill_dict(row)

    async def get_drill(self, drill_id: str) -> Optional[dict[str, Any]]:
        async with self._session_factory() as session:
            row = await session.get(TimeMachineDrillORM, drill_id)
            return self._to_drill_dict(row) if row is not None else None

    async def has_revealed_drill_for(
        self,
        scenario_id: Optional[str],
        ts_code: str,
        as_of_date: str,
    ) -> bool:
        async with self._session_factory() as session:
            code_date_match = and_(
                TimeMachineDrillORM.ts_code == ts_code,
                TimeMachineDrillORM.as_of_date == as_of_date,
            )
            match_expr = (
                or_(TimeMachineDrillORM.scenario_id == scenario_id, code_date_match)
                if scenario_id
                else code_date_match
            )
            stmt = (
                select(TimeMachineDrillORM.drill_id)
                .where(TimeMachineDrillORM.status == "revealed", match_expr)
                .limit(1)
            )
            found = (await session.execute(stmt)).scalar_one_or_none()
            return found is not None

    async def list_completed_scenario_ids(self) -> set[str]:
        async with self._session_factory() as session:
            stmt = (
                select(TimeMachineDrillORM.scenario_id)
                .where(
                    TimeMachineDrillORM.status == "revealed",
                    TimeMachineDrillORM.scenario_id.isnot(None),
                )
                .distinct()
            )
            rows = (await session.execute(stmt)).scalars().all()
            return {str(sid) for sid in rows if sid}

    async def mark_drill_revealed(
        self,
        drill_id: str,
        *,
        prediction: str,
        horizon: int,
        rationale: str,
        setup_tags: list[str],
        actual_return_pct: float,
        is_correct: bool,
        analog_summary: dict[str, Any],
    ) -> dict[str, Any]:
        async with self._session_factory() as session:
            row = await session.get(TimeMachineDrillORM, drill_id)
            if row is None:
                raise ValueError(f"Drill not found: {drill_id}")
            if row.status == "revealed":
                return self._to_drill_dict(row)

            row.status = "revealed"
            row.prediction = prediction
            row.horizon = int(horizon)
            row.rationale = rationale
            row.setup_tags_json = json.dumps(_clean_tags(setup_tags), ensure_ascii=False)
            row.actual_return_pct = float(actual_return_pct)
            row.is_correct = bool(is_correct)
            row.analog_summary_json = json.dumps(analog_summary or {}, ensure_ascii=False)
            row.revealed_at = _utcnow()
            await session.commit()
            await session.refresh(row)
            return self._to_drill_dict(row)

    async def update_drill_ai_critique(self, drill_id: str, critique: str) -> None:
        async with self._session_factory() as session:
            row = await session.get(TimeMachineDrillORM, drill_id)
            if row is None:
                return
            row.ai_critique = critique
            await session.commit()

    # ---------- Review Notes ----------
    async def create_note(
        self,
        req: ReviewNoteCreateRequest,
        *,
        drill_id: Optional[str] = None,
    ) -> ReviewNoteRecord:
        async with self._session_factory() as session:
            if drill_id:
                existing = (
                    await session.execute(
                        select(ReviewNoteORM).where(ReviewNoteORM.drill_id == drill_id).limit(1)
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    return self._to_note(existing)

            nid = f"note_{uuid.uuid4().hex[:12]}"
            now = _utcnow()
            row = ReviewNoteORM(
                note_id=nid,
                note_type=req.note_type,
                drill_id=drill_id or None,
                ts_code=req.ts_code.strip(),
                stock_name=req.stock_name.strip(),
                trade_date=req.trade_date.strip(),
                title=req.title.strip()[:200],
                content_md=req.content_md,
                tags_json=json.dumps(_clean_tags(req.tags), ensure_ascii=False),
                verdict=req.verdict.strip(),
                horizon=req.horizon,
                outcome_pct=req.outcome_pct,
                is_correct=req.is_correct,
                snapshot_json=json.dumps(req.snapshot or {}, ensure_ascii=False),
                ai_summary=req.ai_summary,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return self._to_note(row)

    async def get_note_by_drill(self, drill_id: str) -> Optional[ReviewNoteRecord]:
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(ReviewNoteORM)
                    .where(ReviewNoteORM.drill_id == drill_id)
                    .order_by(ReviewNoteORM.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            return self._to_note(row) if row is not None else None

    async def get_note(self, note_id: str) -> Optional[ReviewNoteRecord]:
        async with self._session_factory() as session:
            row = await session.get(ReviewNoteORM, note_id)
            return self._to_note(row) if row is not None else None

    async def list_notes(
        self,
        *,
        note_type: str = "",
        tag: str = "",
        result: str = "",
        search: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[int, list[ReviewNoteRecord]]:
        lim = max(1, min(200, int(limit)))
        off = max(0, int(offset))
        nt = note_type.strip()
        tg = tag.strip()
        res = result.strip().lower()
        q = search.strip().lower()

        async with self._session_factory() as session:
            stmt = select(ReviewNoteORM).order_by(
                ReviewNoteORM.updated_at.desc(),
                ReviewNoteORM.created_at.desc(),
            )
            if nt:
                stmt = stmt.where(ReviewNoteORM.note_type == nt)
            if res == "hit":
                stmt = stmt.where(ReviewNoteORM.is_correct.is_(True))
            elif res == "miss":
                stmt = stmt.where(ReviewNoteORM.is_correct.is_(False))

            rows = (await session.execute(stmt)).scalars().all()
            records = [self._to_note(r) for r in rows]

            if tg:
                records = [n for n in records if tg in n.tags]
            if q:
                records = [
                    n
                    for n in records
                    if q in n.title.lower()
                    or q in n.content_md.lower()
                    or q in n.ts_code.lower()
                    or q in n.stock_name.lower()
                    or q in n.ai_summary.lower()
                    or any(q in t.lower() for t in n.tags)
                ]

            total = len(records)
            return total, records[off : off + lim]

    async def update_note(
        self,
        note_id: str,
        req: ReviewNoteUpdateRequest,
    ) -> Optional[ReviewNoteRecord]:
        async with self._session_factory() as session:
            row = await session.get(ReviewNoteORM, note_id)
            if row is None:
                return None
            if req.title is not None:
                cleaned_title = req.title.strip()[:200]
                if cleaned_title:
                    row.title = cleaned_title
            if req.content_md is not None:
                row.content_md = req.content_md
            if req.tags is not None:
                row.tags_json = json.dumps(_clean_tags(req.tags), ensure_ascii=False)
            if req.ai_summary is not None:
                row.ai_summary = req.ai_summary
            row.updated_at = _utcnow()
            await session.commit()
            await session.refresh(row)
            return self._to_note(row)

    async def delete_note(self, note_id: str) -> bool:
        async with self._session_factory() as session:
            row = await session.get(ReviewNoteORM, note_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    # ---------- Win-Rate Analytics ----------
    async def get_stats(self, *, blind_only: bool = True) -> TimeMachineStatsResponse:
        async with self._session_factory() as session:
            stmt = select(TimeMachineDrillORM).where(
                TimeMachineDrillORM.status == "revealed",
                TimeMachineDrillORM.is_correct.isnot(None),
            )
            if blind_only:
                stmt = stmt.where(
                    TimeMachineDrillORM.counts_for_stats.is_(True),
                    TimeMachineDrillORM.blind_mode.is_(True),
                    TimeMachineDrillORM.source_type.in_(("random", "classic")),
                    TimeMachineDrillORM.is_repeat.is_(False),
                )
            stmt = stmt.order_by(
                TimeMachineDrillORM.revealed_at.asc(),
                TimeMachineDrillORM.created_at.asc(),
            )
            rows = (await session.execute(stmt)).scalars().all()

        total_drills = len(rows)
        win_count = sum(1 for r in rows if r.is_correct)
        win_rate = round(win_count / total_drills * 100.0, 1) if total_drills > 0 else 0.0

        recent_rows = rows[-20:]
        recent_20_win_rate = (
            round(sum(1 for r in recent_rows if r.is_correct) / len(recent_rows) * 100.0, 1)
            if recent_rows
            else 0.0
        )

        running_streak = 0
        max_streak = 0
        cum_wins = 0
        accuracy_trend: list[AccuracyPoint] = []
        dir_totals: dict[str, list[int]] = {d: [0, 0] for d in ("BULLISH", "NEUTRAL", "BEARISH")}
        horizon_totals: dict[str, list[int]] = {str(h): [0, 0] for h in (5, 10, 20)}
        tag_agg: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"sample_count": 0, "win_count": 0, "returns": []}
        )

        for idx, r in enumerate(rows, start=1):
            correct = bool(r.is_correct)
            if correct:
                running_streak += 1
                max_streak = max(max_streak, running_streak)
                cum_wins += 1
            else:
                running_streak = 0

            accuracy_trend.append(
                AccuracyPoint(
                    index=idx,
                    revealed_at=_iso(r.revealed_at) or _iso(r.created_at),
                    cumulative_win_rate=round(cum_wins / idx * 100.0, 1),
                    is_correct=correct,
                )
            )

            if r.prediction in dir_totals:
                dir_totals[r.prediction][0] += 1
                if correct:
                    dir_totals[r.prediction][1] += 1

            h_key = str(r.horizon) if r.horizon is not None else ""
            if h_key in horizon_totals:
                horizon_totals[h_key][0] += 1
                if correct:
                    horizon_totals[h_key][1] += 1

            tags = _clean_tags(json.loads(r.setup_tags_json or "[]"))
            ret_val = float(r.actual_return_pct or 0.0)
            for tag in tags:
                bucket = tag_agg[tag]
                bucket["sample_count"] += 1
                if correct:
                    bucket["win_count"] += 1
                bucket["returns"].append(ret_val)

        by_direction = [
            BucketWinRateItem(
                bucket=key,
                sample_count=counts[0],
                win_count=counts[1],
                win_rate=round(counts[1] / counts[0] * 100.0, 1) if counts[0] > 0 else 0.0,
            )
            for key, counts in dir_totals.items()
        ]

        by_horizon = [
            BucketWinRateItem(
                bucket=key,
                sample_count=counts[0],
                win_count=counts[1],
                win_rate=round(counts[1] / counts[0] * 100.0, 1) if counts[0] > 0 else 0.0,
            )
            for key, counts in horizon_totals.items()
        ]

        setup_tag_stats = sorted(
            (
                TagWinRateItem(
                    tag=tag,
                    sample_count=agg["sample_count"],
                    win_count=agg["win_count"],
                    win_rate=round(agg["win_count"] / agg["sample_count"] * 100.0, 1),
                    avg_return_pct=round(sum(agg["returns"]) / len(agg["returns"]), 2),
                )
                for tag, agg in tag_agg.items()
                if agg["sample_count"] > 0
            ),
            key=lambda item: (-item.win_rate, -item.sample_count, -item.avg_return_pct, item.tag),
        )

        return TimeMachineStatsResponse(
            blind_only=blind_only,
            total_drills=total_drills,
            win_count=win_count,
            win_rate=win_rate,
            recent_20_win_rate=recent_20_win_rate,
            current_streak=running_streak,
            max_streak=max_streak,
            by_direction=by_direction,
            by_horizon=by_horizon,
            setup_tag_stats=setup_tag_stats,
            accuracy_trend=accuracy_trend,
        )

    # ---------- Obsidian Markdown Export ----------
    @staticmethod
    def render_notes_markdown(notes: list[ReviewNoteRecord]) -> str:
        if not notes:
            return "# Alpha·A 复盘笔记导出\n\n暂无匹配的复盘笔记。\n"
        return "\n\n".join(_render_single_note_markdown(note) for note in notes)

    # ---------- ORM Serializers ----------
    @staticmethod
    def _to_drill_dict(r: TimeMachineDrillORM) -> dict[str, Any]:
        return {
            "drill_id": r.drill_id,
            "ts_code": r.ts_code,
            "stock_name": r.stock_name or "",
            "as_of_date": r.as_of_date,
            "window_size": int(r.window_size or 20),
            "blind_mode": bool(r.blind_mode),
            "source_type": r.source_type,
            "scenario_id": r.scenario_id,
            "is_repeat": bool(r.is_repeat),
            "counts_for_stats": bool(r.counts_for_stats),
            "status": r.status,
            "context_pack": json.loads(r.context_json or "{}"),
            "future_bars": json.loads(r.future_bars_json or "[]"),
            "prediction": r.prediction,
            "horizon": r.horizon,
            "rationale": r.rationale or "",
            "setup_tags": json.loads(r.setup_tags_json or "[]"),
            "actual_return_pct": r.actual_return_pct,
            "is_correct": r.is_correct,
            "analog_summary": json.loads(r.analog_summary_json or "{}"),
            "ai_critique": r.ai_critique or "",
            "created_at": _iso(r.created_at),
            "revealed_at": _iso_opt(r.revealed_at),
        }

    @staticmethod
    def _to_note(r: ReviewNoteORM) -> ReviewNoteRecord:
        return ReviewNoteRecord(
            note_id=r.note_id,
            note_type=r.note_type,  # type: ignore[arg-type]
            drill_id=r.drill_id,
            ts_code=r.ts_code or "",
            stock_name=r.stock_name or "",
            trade_date=r.trade_date or "",
            title=r.title,
            content_md=r.content_md or "",
            tags=json.loads(r.tags_json or "[]"),
            verdict=r.verdict or "",
            horizon=r.horizon,
            outcome_pct=r.outcome_pct,
            is_correct=r.is_correct,
            snapshot=json.loads(r.snapshot_json or "{}"),
            ai_summary=r.ai_summary or "",
            created_at=_iso(r.created_at),
            updated_at=_iso(r.updated_at),
        )


def _render_single_note_markdown(note: ReviewNoteRecord) -> str:
    lines: list[str] = ["---"]
    lines.append(f"title: {_yaml_str(note.title)}")
    lines.append(f"note_id: {_yaml_str(note.note_id)}")
    lines.append(f"ts_code: {_yaml_str(note.ts_code)}")
    lines.append(f"stock_name: {_yaml_str(note.stock_name)}")
    lines.append(f"trade_date: {_yaml_str(note.trade_date)}")
    lines.append(f"note_type: {_yaml_str(note.note_type)}")
    if note.tags:
        lines.append("tags:")
        for tag in note.tags:
            lines.append(f"  - {_yaml_str(tag)}")
    else:
        lines.append("tags: []")
    lines.append(f"prediction: {_yaml_str(note.verdict)}")
    lines.append(f"horizon: {_yaml_num(note.horizon)}")
    lines.append(f"outcome_pct: {_yaml_num(note.outcome_pct)}")
    lines.append(f"is_correct: {_yaml_bool(note.is_correct)}")
    lines.append(f"created_at: {_yaml_str(note.created_at)}")
    lines.append(f"updated_at: {_yaml_str(note.updated_at)}")
    lines.append("---")
    lines.append("")
    lines.append(f"# {note.title.replace(chr(10), ' ')}")
    lines.append("")

    meta_parts: list[str] = []
    if note.ts_code or note.stock_name:
        meta_parts.append(f"标的: `{note.ts_code}` {note.stock_name}".strip())
    if note.trade_date:
        meta_parts.append(f"基准日: `{note.trade_date}`")
    if note.horizon is not None:
        meta_parts.append(f"观察周期: `{note.horizon}日`")
    if note.outcome_pct is not None:
        meta_parts.append(f"真实收益: `{note.outcome_pct:+.2f}%`")
    if note.is_correct is not None:
        meta_parts.append(f"判定: `{'命中' if note.is_correct else '失手'}`")
    if meta_parts:
        lines.append("> " + " | ".join(meta_parts))
        lines.append("")

    snap = note.snapshot if isinstance(note.snapshot, dict) else {}

    lines.append("## 判断依据")
    verdict_text = _VERDICT_LABELS.get(note.verdict, note.verdict or "未记录")
    lines.append(f"- **方向判断**: {verdict_text}")
    if note.horizon is not None:
        lines.append(f"- **观察周期**: {note.horizon} 个交易日")
    rationale = str(snap.get("rationale") or "").strip()
    if rationale:
        lines.append(f"- **逻辑依据**: {rationale}")
    if note.tags:
        lines.append(f"- **形态标签**: {', '.join(f'`{t}`' for t in note.tags)}")
    lines.append("")

    lines.append("## 历史背景")
    lines.extend(_format_snapshot_context(snap))
    lines.append("")

    lines.append("## 历史分身统计")
    lines.extend(_format_snapshot_analog(snap, preferred_horizon=note.horizon))
    lines.append("")

    lines.append("## 复盘笔记")
    lines.append(note.content_md.strip() if note.content_md.strip() else "暂无复盘正文。")
    lines.append("")

    lines.append("## AI 点评")
    lines.append(note.ai_summary.strip() if note.ai_summary.strip() else "暂无 AI 点评。")
    lines.append("")

    return "\n".join(lines)


def _format_snapshot_context(snap: dict[str, Any]) -> list[str]:
    ctx = snap.get("context") if isinstance(snap.get("context"), dict) else snap
    out: list[str] = []

    breadth = ctx.get("market_breadth")
    if isinstance(breadth, dict) and breadth:
        up = breadth.get("up_count", 0)
        down = breadth.get("down_count", 0)
        lu = breadth.get("limit_up_est", 0)
        ld = breadth.get("limit_down_est", 0)
        out.append(f"- **市场广度**: 上涨 {up} / 下跌 {down}（估算涨停 {lu} / 跌停 {ld}）")

    indices = ctx.get("indices")
    if isinstance(indices, list) and indices:
        idx_parts = []
        for idx in indices[:4]:
            if not isinstance(idx, dict):
                continue
            name = idx.get("name") or idx.get("index_code") or ""
            chg20 = idx.get("change_20d")
            chg20_str = f"{chg20:+.2f}%" if isinstance(chg20, (int, float)) else "N/A"
            ma_pos = "MA20上方" if idx.get("above_ma20") is True else (
                "MA20下方" if idx.get("above_ma20") is False else ""
            )
            idx_parts.append(f"{name} 20日{chg20_str} {ma_pos}".strip())
        if idx_parts:
            out.append(f"- **指数状态**: {'；'.join(idx_parts)}")

    campaign = ctx.get("campaign_card")
    if isinstance(campaign, dict):
        bg = (
            campaign.get("revealed_background")
            or campaign.get("background")
            or campaign.get("blind_background")
        )
        if bg:
            out.append(f"- **历史战役背景**: {bg}")

    announcements = ctx.get("announcements")
    if isinstance(announcements, list) and announcements:
        out.append("- **期间公告**:")
        for ann in announcements[:5]:
            if isinstance(ann, dict):
                day = ann.get("display_date") or ann.get("relative_day") or ""
                title = ann.get("title") or ""
                out.append(f"  - [{day}] {title}")

    return out or ["暂无历史背景快照。"]


def _format_snapshot_analog(
    snap: dict[str, Any],
    *,
    preferred_horizon: Optional[int] = None,
) -> list[str]:
    summary = snap.get("analog_summary") if isinstance(snap.get("analog_summary"), dict) else None
    if not summary and isinstance(snap.get("horizon_stats"), dict):
        stats_map = snap["horizon_stats"]
        h_key = str(snap.get("horizon") or preferred_horizon or 10)
        candidate = stats_map.get(h_key)
        summary = candidate if isinstance(candidate, dict) else next(
            (v for v in stats_map.values() if isinstance(v, dict)), None
        )
    if not summary and "sample_count" in snap:
        summary = snap

    out: list[str] = []
    if isinstance(summary, dict) and summary:
        parts: list[str] = []
        if summary.get("sample_count") is not None:
            parts.append(f"样本数 {summary['sample_count']}")
        if summary.get("win_rate") is not None:
            parts.append(f"胜率 {summary['win_rate']}%")
        if summary.get("median_return") is not None:
            parts.append(f"中位收益 {summary['median_return']}%")
        if summary.get("profit_loss_ratio") is not None:
            parts.append(f"盈亏比 {summary['profit_loss_ratio']}")
        if summary.get("median_max_drawdown") is not None:
            parts.append(f"中位最大回撤 {summary['median_max_drawdown']}%")
        if parts:
            out.append(f"- **分身概率统计**: {' | '.join(parts)}")

    cases = snap.get("cases")
    if not cases and isinstance(summary, dict):
        cases = summary.get("cases")
    if isinstance(cases, list) and cases:
        out.append("- **代表性历史分身**:")
        pref_key = f"return_{preferred_horizon}d" if preferred_horizon in (5, 10, 20) else "return_10d"
        for c in cases[:5]:
            if not isinstance(c, dict):
                continue
            code = c.get("ts_code", "")
            name = c.get("stock_name", "")
            end_d = c.get("end_date", "")
            sim = c.get("similarity", "")
            ret = c.get(pref_key)
            if ret is None:
                ret = c.get("return_10d") if c.get("return_10d") is not None else c.get("return_5d")
            ret_str = f"{ret:+.2f}%" if isinstance(ret, (int, float)) else "N/A"
            out.append(f"  - `{code}` {name} ({end_d}) 相似度 {sim}% · 后续收益 {ret_str}")

    return out or ["暂无历史分身统计快照。"]
