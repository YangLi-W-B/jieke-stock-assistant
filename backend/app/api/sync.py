from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import AppContainer, get_container, verify_access_token

router = APIRouter(prefix="/api/sync", tags=["sync"], dependencies=[Depends(verify_access_token)])


class SyncTriggerRequest(BaseModel):
    mode: Literal["stock_basic", "backfill", "fundamentals", "sector_history"] = "backfill"
    years: int = Field(default=3, ge=1, le=20)
    limit_codes: int = Field(default=40, ge=0)
    workers: int = Field(default=1, ge=1, le=8)


@router.get("/status")
async def sync_status(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return await c.sync.get_status()


@router.post("/trigger")
async def trigger_sync(
    body: SyncTriggerRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    started = c.sync.start_task(body.mode, years=body.years, limit_codes=body.limit_codes, workers=body.workers)
    return {"accepted": started, "mode": body.mode}


@router.post("/cancel")
async def cancel_sync(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    c.sync.cancel()
    return {"cancelling": True}


Container = Annotated[AppContainer, Depends(get_container)]


@router.get("/extra")
async def extra_status(c: Container) -> dict[str, Any]:
    return {**await c.sync.extra.status(), "running": c.sync.extra.running}


@router.post("/extra")
async def start_extra(body: SyncTriggerRequest, c: Container) -> dict[str, bool]:
    return {"accepted": c.sync.extra.start(body.years, body.workers, body.limit_codes)}


@router.post("/extra/cancel")
async def cancel_extra(c: Container) -> dict[str, bool]:
    c.sync.extra.stop.set()
    return {"cancelling": c.sync.extra.running}
