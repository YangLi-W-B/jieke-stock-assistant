from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import AppContainer, get_container, verify_access_token

router = APIRouter(prefix="/api/preferences", tags=["preferences"], dependencies=[Depends(verify_access_token)])


class PreferencesUpdateRequest(BaseModel):
    theme: Optional[Literal["graphite", "charcoal", "paper"]] = None
    layout: Optional[Literal["compact", "editorial"]] = None
    sidebar_collapsed: Optional[bool] = None


@router.get("")
async def get_preferences(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return await c.sqlite.get_preferences()


@router.put("")
async def update_preferences(
    body: PreferencesUpdateRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await c.sqlite.update_preferences(
        theme=body.theme,
        layout=body.layout,
        sidebar_collapsed=body.sidebar_collapsed,
    )
