from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import AppContainer, get_container, verify_access_token
from app.scheduler.cron import validate_cron_expr
from app.scheduler.models import CalendarMode, JobType

router = APIRouter(prefix="/api/scheduler", tags=["scheduler"], dependencies=[Depends(verify_access_token)])


class ScheduledJobUpsertRequest(BaseModel):
    job_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    job_type: JobType
    cron_expr: str = Field(min_length=5, max_length=64)
    calendar_mode: CalendarMode = "TRADING_DAY_ONLY"
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    max_retries: int = Field(default=1, ge=0, le=5)


@router.get("/calendar-status")
async def get_calendar_status(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return c.scheduler.get_calendar_status()


@router.get("/jobs")
async def list_jobs(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    items = await c.scheduler.list_jobs_enriched()
    return {"items": [j.model_dump(mode="json") for j in items]}


@router.post("/jobs")
async def create_or_update_job(
    body: ScheduledJobUpsertRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        validate_cron_expr(body.cron_expr)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    rec = await c.scheduler_store.upsert_job(
        job_id=body.job_id,
        name=body.name,
        description=body.description,
        job_type=body.job_type,
        cron_expr=body.cron_expr,
        calendar_mode=body.calendar_mode,
        config=body.config,
        enabled=body.enabled,
        max_retries=body.max_retries,
    )
    return c.scheduler.enrich_job_next_run(rec).model_dump(mode="json")


@router.put("/jobs/{job_id}")
async def update_job(
    job_id: str,
    body: ScheduledJobUpsertRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if await c.scheduler_store.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    try:
        validate_cron_expr(body.cron_expr)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    rec = await c.scheduler_store.upsert_job(
        job_id=job_id,
        name=body.name,
        description=body.description,
        job_type=body.job_type,
        cron_expr=body.cron_expr,
        calendar_mode=body.calendar_mode,
        config=body.config,
        enabled=body.enabled,
        max_retries=body.max_retries,
    )
    return c.scheduler.enrich_job_next_run(rec).model_dump(mode="json")


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = await c.scheduler_store.delete_job(job_id)
    if not deleted:
        raise HTTPException(status_code=400, detail="内置预置任务不可删除或任务不存在")
    return {"deleted": True}


@router.post("/jobs/{job_id}/run")
async def trigger_job_now(job_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        run = await c.scheduler.trigger_now(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return run.model_dump(mode="json")


@router.get("/runs")
async def list_scheduler_runs(
    job_id: Optional[str] = Query(default=None),
    limit: int = Query(default=40, ge=1, le=100),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    items = await c.scheduler_store.list_runs(job_id=job_id, limit=limit)
    return {"items": [r.model_dump(mode="json") for r in items]}


@router.get("/screener-snapshots")
async def list_screener_snapshots(
    limit: int = Query(default=30, ge=1, le=100),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    items = await c.scheduler_store.list_screener_snapshots(limit=limit)
    return {"items": [s.model_dump(mode="json") for s in items]}
