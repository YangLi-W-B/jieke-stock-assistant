from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import AppContainer, get_container, verify_access_token
from app.domain.models import Capability

router = APIRouter(prefix="/api/providers", tags=["providers"], dependencies=[Depends(verify_access_token)])


class ProviderUpdateRequest(BaseModel):
    enabled: Optional[bool] = None
    config: Optional[dict[str, Any]] = None
    disabled_capabilities: Optional[list[str]] = None


class PriorityUpdateRequest(BaseModel):
    ordered_provider_ids: list[str]


@router.get("")
async def list_providers(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return await c.router.get_provider_statuses()


@router.put("/{provider_id}")
async def update_provider(
    provider_id: str,
    body: ProviderUpdateRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if provider_id not in c.router.providers:
        raise HTTPException(status_code=404, detail=f"Provider {provider_id} not found")
    return await c.sqlite.upsert_provider_config(
        provider_id,
        enabled=body.enabled,
        secret_config=body.config,
        disabled_capabilities=body.disabled_capabilities,
        default_enabled=c.router.providers[provider_id].default_enabled,
    )


@router.post("/{provider_id}/test")
async def test_provider(provider_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    if provider_id not in c.router.providers:
        raise HTTPException(status_code=404, detail=f"Provider {provider_id} not found")
    return await c.router.test_provider(provider_id)


@router.put("/priorities/{capability}")
async def update_priorities(
    capability: str,
    body: PriorityUpdateRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        cap = Capability(capability)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Unknown capability: {capability}") from exc
    ordered_ids = list(dict.fromkeys(body.ordered_provider_ids))
    for pid in ordered_ids:
        provider = c.router.providers.get(pid)
        if provider is None or cap not in provider.capabilities:
            raise HTTPException(status_code=400, detail=f"Provider {pid} does not support {cap.value}")
    ordered = await c.sqlite.update_capability_priorities(cap, ordered_ids)
    return {"capability": cap.value, "ordered_provider_ids": ordered}
