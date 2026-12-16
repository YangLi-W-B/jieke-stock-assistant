from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import AppContainer, get_container, verify_access_token

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"], dependencies=[Depends(verify_access_token)])


class WatchlistAddRequest(BaseModel):
    ts_code: str
    group_name: str = "核心主线"
    note: str = ""
    tags: list[str] = []


@router.get("")
async def get_watchlist(
    group: Optional[str] = Query(default=None),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    items = await c.watchlist.list_enriched(group_name=group)
    groups = sorted({it["group_name"] for it in items} | {"核心主线", "打板观察", "波段持仓"})
    return {"groups": groups, "items": items}


@router.post("")
async def add_watchlist(
    body: WatchlistAddRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        return await c.watchlist.add(body.ts_code, group_name=body.group_name, note=body.note, tags=body.tags)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{ts_code}")
async def delete_watchlist(
    ts_code: str,
    group: Optional[str] = Query(default=None),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        deleted = await c.watchlist.remove(ts_code, group_name=group)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"deleted": deleted}
