from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import AppContainer, get_container, verify_access_token

router = APIRouter(prefix="/api/notifications", tags=["notifications"], dependencies=[Depends(verify_access_token)])


class ChannelUpsertRequest(BaseModel):
    name: str
    channel_type: Literal["feishu", "wecom", "dingtalk", "webhook", "telegram", "email"]
    webhook_url: Optional[str] = None
    secret: Optional[str] = None
    extra: Optional[dict[str, Any]] = None
    enabled: bool = True


@router.get("/channels")
async def list_channels(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    items = await c.sqlite.list_notification_channels(decrypt=False)
    return {"items": items}


@router.post("/channels")
async def create_channel(
    body: ChannelUpsertRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Channel name is required")
    return await c.sqlite.upsert_notification_channel(
        channel_id=None,
        name=body.name,
        channel_type=body.channel_type,
        webhook_url=body.webhook_url,
        secret=body.secret,
        extra=body.extra,
        enabled=body.enabled,
    )


@router.put("/channels/{channel_id}")
async def update_channel(
    channel_id: str,
    body: ChannelUpsertRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    existing = await c.sqlite.get_notification_channel(channel_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Channel {channel_id} not found")
    return await c.sqlite.upsert_notification_channel(
        channel_id=channel_id,
        name=body.name,
        channel_type=body.channel_type,
        webhook_url=body.webhook_url,
        secret=body.secret,
        extra=body.extra,
        enabled=body.enabled,
    )


@router.delete("/channels/{channel_id}")
async def delete_channel(channel_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = await c.sqlite.delete_notification_channel(channel_id)
    return {"deleted": deleted}


@router.post("/channels/{channel_id}/test")
async def test_channel(channel_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        return await c.notifier.test_channel(channel_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
