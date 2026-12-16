from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel

from app.ai.llm_gateway import LlmUnavailableError
from app.ai.presets import PRESET_AGENT_MAP, PRESET_AGENTS
from app.ai.prompt_builder import RuntimeContext
from app.api.deps import AppContainer, get_container, verify_access_token
from app.core.calendar import SHANGHAI_TZ
from app.core.rules import normalize_ts_code

router = APIRouter(prefix="/api/agents", tags=["agents"], dependencies=[Depends(verify_access_token)])


class AgentUpsertRequest(BaseModel):
    agent_id: Optional[str] = None
    name: str
    mention_key: str = ""
    description: str = ""
    category: Optional[str] = None
    style_tag: Optional[str] = None
    scene: str = "master_chat"
    provider_id: Optional[str] = None
    model: Optional[str] = None
    role_prompt: str = ""
    rubric_prompt: str = ""
    tool_protocol_prompt: str = ""
    falsification_prompt: str = ""
    output_contract_prompt: str = ""
    tools: list[str] = []
    max_steps: int = 6
    timeout_seconds: int = 120
    temperature: float = 0.2


class SyncPresetsRequest(BaseModel):
    overwrite_customized: bool = False


class AgentRunRequest(BaseModel):
    prompt: str
    active_stock_code: Optional[str] = None
    run_id: Optional[str] = None


@router.get("")
async def list_agents(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return {"items": await c.sqlite.list_agents()}


@router.get("/tools")
async def list_tools(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return {"items": c.tool_registry.list_catalog()}


@router.get("/runs")
async def list_runs(
    agent_id: Optional[str] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"items": await c.sqlite.list_agent_runs(agent_id=agent_id, limit=limit)}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    cnt = c.agent_runner.cancel_run(run_id=run_id)
    cnt += c.panel_service.cancel_run(run_id=run_id)
    return {"cancelled": cnt}


@router.post("/sync-presets")
async def sync_presets(
    body: Optional[SyncPresetsRequest] = Body(default=None),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    overwrite = bool(body.overwrite_customized) if body is not None else False
    return await c.sqlite.sync_preset_agents(PRESET_AGENTS, overwrite_customized=overwrite)


@router.post("")
async def create_agent(body: AgentUpsertRequest, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Agent name is required")
    return await c.sqlite.upsert_agent(body.model_dump())


@router.put("/{agent_id}")
async def update_agent(
    agent_id: str,
    body: AgentUpsertRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    existing = await c.sqlite.get_agent(agent_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Agent {agent_id} not found")
    data = body.model_dump()
    data["agent_id"] = agent_id
    return await c.sqlite.upsert_agent(data)


@router.delete("/{agent_id}")
async def delete_agent(agent_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = await c.sqlite.delete_agent(agent_id)
    if deleted == 0:
        raise HTTPException(status_code=400, detail="预置核心 Agent 不可删除或 Agent 不存在")
    return {"deleted": deleted}


@router.post("/{agent_id}/reset-preset")
async def reset_preset_agent(agent_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    preset = PRESET_AGENT_MAP.get(agent_id)
    if preset is None:
        raise HTTPException(status_code=404, detail=f"Preset agent {agent_id} not found")
    updated = await c.sqlite.reset_preset_agent(agent_id, preset)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Agent {agent_id} not found")
    return updated


@router.post("/{agent_id}/run")
async def run_agent(
    agent_id: str,
    body: AgentRunRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    agent = await c.sqlite.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail=f"Agent {agent_id} not found")
    rctx: Optional[RuntimeContext] = None
    if body.active_stock_code and body.active_stock_code.strip():
        try:
            canon = normalize_ts_code(body.active_stock_code)
            st = await c.warehouse.get_stock(canon)
            now = datetime.now(SHANGHAI_TZ)
            rctx = RuntimeContext(
                current_dt=now,
                market_session=c.calendar.get_session(now),
                page_title="Agent 工作室试运行",
                active_stock_code=canon,
                active_stock_name=st.name if st else None,
            )
        except ValueError:
            pass
    try:
        res = await c.agent_runner.run(agent=agent, user_input=body.prompt, runtime_ctx=rctx, run_id=body.run_id)
        return {
            "run_id": res.run_id,
            "agent_id": res.agent_id,
            "status": res.status,
            "output": res.output,
            "steps_used": res.steps_used,
            "tool_trace": res.tool_trace,
            "usage": res.usage,
            "truncated": res.truncated,
            "error": res.error,
        }
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
