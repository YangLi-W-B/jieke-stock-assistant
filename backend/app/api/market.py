from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import AppContainer, get_container, verify_access_token

router = APIRouter(prefix="/api/market", tags=["market"], dependencies=[Depends(verify_access_token)])


@router.get("/overview")
async def market_overview(
    force_refresh: bool = Query(default=False),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    env = await c.aggregator.get_market_overview(prefer_archive=not force_refresh, force_refresh=force_refresh)
    return env.model_dump(mode="json")


@router.get("/sectors")
async def market_sectors(
    type: Literal["CONCEPT", "INDUSTRY"] = Query(default="CONCEPT"),
    force_refresh: bool = Query(default=False),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    env = await c.aggregator.get_sectors(type, prefer_archive=not force_refresh, force_refresh=force_refresh)
    return env.model_dump(mode="json")


@router.get("/rotation")
async def market_rotation(
    type: Literal["CONCEPT", "INDUSTRY"] = Query(default="CONCEPT"),
    days: int = Query(default=5, ge=1, le=20),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await c.aggregator.get_sector_rotation(type, days=days)


@router.get("/fund-flow")
async def market_fund_flow(
    force_refresh: bool = Query(default=False),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    env = await c.aggregator.get_market_fund_flow(prefer_archive=not force_refresh, force_refresh=force_refresh)
    return env.model_dump(mode="json")


@router.get("/limit-ups")
async def market_limit_ups(
    force_refresh: bool = Query(default=False),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    env = await c.aggregator.get_limit_up_ladder(prefer_archive=not force_refresh, force_refresh=force_refresh)
    return env.model_dump(mode="json")
