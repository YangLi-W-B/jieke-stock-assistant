from __future__ import annotations

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import AppContainer, get_container, verify_access_token

router = APIRouter(prefix="/api/lhb", tags=["lhb"], dependencies=[Depends(verify_access_token)])


class SeatTagUpsertRequest(BaseModel):
    pattern: str
    tag_label: str
    note: str = ""


@router.get("/daily")
async def lhb_daily(
    background_tasks: BackgroundTasks,
    trade_date: Optional[str] = Query(default=None),
    force_refresh: bool = Query(default=False),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    td: Optional[date] = None
    if trade_date:
        try:
            td = date.fromisoformat(trade_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid trade_date: {trade_date}") from exc
    env = await c.lhb.get_daily(td, prefer_archive=not force_refresh, force_refresh=force_refresh)
    if env.data and not any(r.seats for r in env.data):
        background_tasks.add_task(c.lhb.backfill_top_seats_if_needed, list(env.data), 10)
    return env.model_dump(mode="json")


@router.get("/stock/{ts_code}/seats")
async def lhb_record_seats(
    ts_code: str,
    trade_date: str = Query(...),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        td = date.fromisoformat(trade_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid trade_date: {trade_date}") from exc
    rec = await c.lhb.refresh_record_seats(ts_code, td)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"No LHB record for {ts_code} on {trade_date}")
    return rec.model_dump(mode="json")


@router.get("/stock/{ts_code}")
async def lhb_stock_history(
    ts_code: str,
    days: int = Query(default=90, ge=7, le=365),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        items = await c.lhb.get_stock_history(ts_code, days=days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ts_code": ts_code, "days": days, "items": items}


@router.get("/seats/{seat_name:path}")
async def lhb_seat_activity(
    seat_name: str,
    days: int = Query(default=30, ge=5, le=180),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await c.lhb.get_seat_activity(seat_name, days=days)


@router.get("/stats/institutions")
async def lhb_inst_stats(
    days: int = Query(default=5, ge=1, le=30),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await c.lhb.get_institution_stats(days=days)


@router.get("/seat-tags")
async def list_seat_tags(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return await c.lhb.list_seat_tags()


@router.post("/seat-tags")
async def upsert_seat_tag(
    body: SeatTagUpsertRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if not body.pattern.strip() or not body.tag_label.strip():
        raise HTTPException(status_code=400, detail="pattern and tag_label are required")
    return await c.sqlite.upsert_seat_tag(body.pattern, body.tag_label, body.note)


@router.delete("/seat-tags/{pattern:path}")
async def delete_seat_tag(
    pattern: str,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    deleted = await c.sqlite.delete_seat_tag(pattern)
    return {"deleted": deleted}
