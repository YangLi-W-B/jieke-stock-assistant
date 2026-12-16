from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.ai.llm_gateway import LLM_SCENES
from app.api.deps import AppContainer, get_container, verify_access_token

router = APIRouter(prefix="/api/llm", tags=["llm"], dependencies=[Depends(verify_access_token)])


class LlmProviderCreateRequest(BaseModel):
    provider_id: Optional[str] = None
    name: str
    protocol: Literal["openai_compatible", "anthropic", "gemini"] = "openai_compatible"
    base_url: str
    api_key: Optional[str] = None
    models: list[str] = []
    default_model: Optional[str] = None
    supports_tools: bool = True
    supports_prompt_cache: bool = True
    context_window: int = 64000
    enabled: bool = True
    priority: int = 10


class LlmProviderUpdateRequest(BaseModel):
    name: Optional[str] = None
    protocol: Optional[Literal["openai_compatible", "anthropic", "gemini"]] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    models: Optional[list[str]] = None
    default_model: Optional[str] = None
    supports_tools: Optional[bool] = None
    supports_prompt_cache: Optional[bool] = None
    context_window: Optional[int] = None
    enabled: Optional[bool] = None
    priority: Optional[int] = None


class SceneRouteUpdateRequest(BaseModel):
    ordered_provider_ids: list[str]


@router.get("/providers")
async def list_llm_providers(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    providers = await c.sqlite.list_llm_providers(decrypt=False)
    routes = await c.sqlite.get_llm_scene_routes()
    return {"providers": providers, "routes": routes, "scenes": LLM_SCENES}


@router.post("/providers")
async def create_llm_provider(
    body: LlmProviderCreateRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        return await c.sqlite.upsert_llm_provider(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/providers/{provider_id}")
async def update_llm_provider(
    provider_id: str,
    body: LlmProviderUpdateRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    existing = await c.sqlite.get_llm_provider(provider_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"LLM provider {provider_id} not found")
    return await c.sqlite.upsert_llm_provider(provider_id=provider_id, **body.model_dump())


@router.delete("/providers/{provider_id}")
async def delete_llm_provider(provider_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = await c.sqlite.delete_llm_provider(provider_id)
    return {"deleted": deleted}


@router.post("/providers/{provider_id}/test")
async def test_llm_provider(provider_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        return await c.llm_gateway.test_provider(provider_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/routes")
async def get_llm_routes(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return {"routes": await c.sqlite.get_llm_scene_routes(), "scenes": LLM_SCENES}


@router.put("/routes/{scene}")
async def set_llm_route(
    scene: str,
    body: SceneRouteUpdateRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    ordered = await c.sqlite.set_llm_scene_route(scene, body.ordered_provider_ids)
    return {"scene": scene, "ordered_provider_ids": ordered}


@router.get("/audits")
async def list_llm_audits(
    limit: int = Query(default=30, ge=1, le=200),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"items": await c.sqlite.list_llm_call_audits(limit=limit)}
