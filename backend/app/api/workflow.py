from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import AppContainer, get_container, verify_access_token
from app.workflow.dag import validate_workflow_graph
from app.workflow.models import WorkflowGraph

router = APIRouter(prefix="/api/workflows", tags=["workflows"], dependencies=[Depends(verify_access_token)])


class WorkflowUpsertRequest(BaseModel):
    workflow_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    category: str = "custom"
    graph: WorkflowGraph


class WorkflowRunRequest(BaseModel):
    trigger_input: dict[str, Any] = Field(default_factory=dict)
    trigger_source: str = "manual"
    run_id: Optional[str] = None


@router.get("")
async def list_workflows(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    items = await c.workflow_store.list_workflows()
    return {"items": [w.model_dump(mode="json") for w in items]}


@router.post("")
async def save_workflow(body: WorkflowUpsertRequest, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        layers = validate_workflow_graph(body.graph)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    rec = await c.workflow_store.upsert_workflow(
        workflow_id=body.workflow_id,
        name=body.name,
        description=body.description,
        category=body.category,
        graph=body.graph,
    )
    return {"workflow": rec.model_dump(mode="json"), "layers": layers}


@router.get("/runs")
async def list_workflow_runs(
    workflow_id: Optional[str] = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    items = await c.workflow_store.list_runs(workflow_id=workflow_id, limit=limit)
    return {"items": [r.model_dump(mode="json") for r in items]}


@router.get("/runs/{run_id}")
async def get_workflow_run(run_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    rec = await c.workflow_store.get_run(run_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="工作流执行记录不存在")
    return rec.model_dump(mode="json")


@router.post("/runs/{run_id}/cancel")
async def cancel_workflow_run(run_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    cancelled = c.workflow_engine.cancel_run(run_id)
    return {"run_id": run_id, "cancelled": cancelled}


@router.get("/reports")
async def list_workflow_reports(
    limit: int = Query(default=30, ge=1, le=100),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    items = await c.workflow_store.list_reports(limit=limit)
    return {"items": [r.model_dump(mode="json") for r in items]}


@router.get("/reports/{report_id}")
async def get_workflow_report(report_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    rep = await c.workflow_store.get_report(report_id)
    if rep is None:
        raise HTTPException(status_code=404, detail="研报不存在")
    return rep.model_dump(mode="json")


@router.get("/{workflow_id}")
async def get_workflow(workflow_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    rec = await c.workflow_store.get_workflow(workflow_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="工作流不存在")
    return rec.model_dump(mode="json")


@router.delete("/{workflow_id}")
async def delete_workflow(workflow_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = await c.workflow_store.delete_workflow(workflow_id)
    if not deleted:
        raise HTTPException(status_code=400, detail="内置工作流模板不可删除或工作流不存在")
    return {"deleted": True}


@router.post("/{workflow_id}/run")
async def run_workflow(
    workflow_id: str,
    body: WorkflowRunRequest,
    wait: bool = Query(default=False),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        rec = await c.workflow_engine.submit_run(
            workflow_id,
            trigger_input=body.trigger_input,
            trigger_source=body.trigger_source,
            run_id=body.run_id,
            wait=wait,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return rec.model_dump(mode="json")
