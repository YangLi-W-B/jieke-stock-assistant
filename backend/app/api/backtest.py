from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import AppContainer, get_container, verify_access_token
from app.quant.models import BacktestConfig

router = APIRouter(prefix="/api/backtest", tags=["backtest"], dependencies=[Depends(verify_access_token)])


class BacktestSubmitRequest(BacktestConfig):
    run_id: Optional[str] = None


@router.post("/runs")
async def create_backtest_run(
    body: BacktestSubmitRequest,
    wait: bool = Query(default=False),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    cfg_data = body.model_dump(exclude={"run_id"})
    config = BacktestConfig.model_validate(cfg_data)
    try:
        rec = await c.backtest.submit_run(config, run_id=body.run_id, wait=wait)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return rec.model_dump(mode="json")


@router.get("/runs")
async def list_backtest_runs(
    strategy_id: Optional[str] = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    items = await c.backtest.list_runs(strategy_id=strategy_id, limit=limit)
    return {"items": [r.model_dump(mode="json") for r in items]}


@router.get("/runs/{run_id}")
async def get_backtest_run(run_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    rec = await c.backtest.get_run(run_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="回测记录不存在")
    return rec.model_dump(mode="json")


@router.post("/runs/{run_id}/cancel")
async def cancel_backtest_run(run_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    cancelled = c.backtest.cancel_run(run_id)
    return {"run_id": run_id, "cancelled": cancelled}


@router.delete("/runs/{run_id}")
async def delete_backtest_run(run_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = await c.backtest.delete_run(run_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="回测记录不存在")
    return {"deleted": True}
