from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import AppContainer, get_container, verify_access_token
from app.providers.router import ProviderUnavailableError

router = APIRouter(prefix="/api/anomalies", tags=["anomalies"], dependencies=[Depends(verify_access_token)])


class AnomalyRuleCreateRequest(BaseModel):
    name: str
    rule_type: Literal[
        "price_above",
        "price_below",
        "change_pct_above",
        "change_pct_below",
        "volume_ratio_above",
    ]
    threshold: float
    ts_code: Optional[str] = None
    severity: Literal["INFO", "WARN", "HIGH"] = "WARN"
    enabled: bool = True


class AnomalyRuleUpdateRequest(BaseModel):
    name: Optional[str] = None
    threshold: Optional[float] = None
    enabled: Optional[bool] = None


@router.get("")
async def list_anomalies(
    scope: Literal["ALL", "WATCHLIST"] = Query(default="ALL"),
    limit: int = Query(default=40, ge=1, le=200),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    filter_codes: Optional[set[str]] = None
    if scope == "WATCHLIST":
        wl = await c.sqlite.list_watchlist()
        filter_codes = {item["ts_code"] for item in wl}
    items = await c.sqlite.list_anomaly_events(limit=limit, ts_codes=filter_codes)
    return {"scope": scope, "items": items}


@router.post("/evaluate")
async def evaluate_now(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    """Run an immediate anomaly scan over watchlist + starter sample stocks."""
    wl = await c.sqlite.list_watchlist()
    codes = list({item["ts_code"] for item in wl})
    if not codes:
        stocks = await c.warehouse.query_stocks(limit=20, offset=0)
        codes = [s.ts_code for s in stocks]
    if not codes:
        return {"evaluated": 0, "triggered": []}
    try:
        env = await c.aggregator.refresh_quotes(codes)
    except ProviderUnavailableError as exc:
        return {"evaluated": 0, "triggered": [], "warning": str(exc)}
    events = await c.anomalies.evaluate_quotes(env.data)
    return {"evaluated": len(env.data), "triggered": [e.model_dump(mode="json") for e in events]}


@router.get("/rules")
async def list_rules(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    rules = await c.sqlite.list_anomaly_rules()
    return {"items": rules}


@router.post("/rules")
async def create_rule(
    body: AnomalyRuleCreateRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Rule name is required")
    try:
        return await c.sqlite.create_anomaly_rule(
            name=body.name,
            rule_type=body.rule_type,
            threshold=body.threshold,
            ts_code=body.ts_code,
            severity=body.severity,
            enabled=body.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/rules/{rule_id}")
async def update_rule(
    rule_id: str,
    body: AnomalyRuleUpdateRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    updated = await c.sqlite.update_anomaly_rule(
        rule_id,
        enabled=body.enabled,
        threshold=body.threshold,
        name=body.name,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Rule {rule_id} not found")
    return updated


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = await c.sqlite.delete_anomaly_rule(rule_id)
    return {"deleted": deleted}
