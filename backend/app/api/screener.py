from __future__ import annotations

from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import AppContainer, get_container, verify_access_token
from app.quant.models import ConditionGroup, SortSpec, StrategyType

router = APIRouter(prefix="/api/screener", tags=["screener"], dependencies=[Depends(verify_access_token)])


class SaveStrategyRequest(BaseModel):
    strategy_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    strategy_type: StrategyType = "condition"
    condition_group: Optional[ConditionGroup] = None
    python_code: str = ""
    sort_spec: Optional[SortSpec] = None
    max_candidates: int = Field(default=50, ge=1, le=200)
    note: str = ""


class ValidateStrategyRequest(BaseModel):
    strategy_type: StrategyType = "condition"
    condition_group: Optional[ConditionGroup] = None
    python_code: str = ""


class RunScreenerRequest(BaseModel):
    strategy_id: Optional[str] = None
    draft: Optional[dict[str, Any]] = None
    as_of_date: Optional[date] = None


class NlTranslateRequest(BaseModel):
    query: str = Field(min_length=1, max_length=600)
    target_mode: Literal["condition", "python"] = "condition"


@router.get("/fields")
async def get_screener_fields(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return await c.screener.get_field_catalog()


@router.get("/strategies")
async def list_strategies(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    items = await c.screener.list_strategies()
    return {"items": [s.model_dump(mode="json") for s in items]}


@router.post("/strategies")
async def save_strategy(body: SaveStrategyRequest, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        rec, report = await c.screener.save_strategy(
            strategy_id=body.strategy_id,
            name=body.name,
            description=body.description,
            strategy_type=body.strategy_type,
            condition_group=body.condition_group,
            python_code=body.python_code,
            sort_spec=body.sort_spec,
            max_candidates=body.max_candidates,
            note=body.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "strategy": rec.model_dump(mode="json"),
        "validation": report.model_dump(mode="json"),
    }


@router.get("/strategies/{strategy_id}/versions")
async def list_strategy_versions(strategy_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    items = await c.screener.list_versions(strategy_id)
    return {"items": [v.model_dump(mode="json") for v in items]}


@router.delete("/strategies/{strategy_id}")
async def delete_strategy(strategy_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = await c.screener.delete_strategy(strategy_id)
    if not deleted:
        raise HTTPException(status_code=400, detail="无法删除预设策略或策略不存在")
    return {"deleted": True}


@router.post("/validate")
async def validate_strategy_draft(
    body: ValidateStrategyRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    rep = await c.screener.validate_draft(body.strategy_type, body.condition_group, body.python_code)
    return rep.model_dump(mode="json")


@router.post("/run")
async def run_screener(body: RunScreenerRequest, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        res = await c.screener.run_strategy(
            strategy_id=body.strategy_id,
            draft=body.draft,
            as_of_date=body.as_of_date,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return res.model_dump(mode="json")


@router.post("/nl-translate")
async def nl_translate(body: NlTranslateRequest, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        res = await c.screener.translate_natural_language(body.query, target_mode=body.target_mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return res.model_dump(mode="json")
