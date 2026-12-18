from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import AppContainer, get_container, verify_access_token
from app.core.calendar import SHANGHAI_TZ
from app.core.rules import normalize_ts_code
from app.domain.models import Capability, RealtimeQuote
from app.market.stock_news import load_stock_news
from app.providers.router import ProviderUnavailableError

router = APIRouter(prefix="/api/stocks", tags=["stocks"], dependencies=[Depends(verify_access_token)])


@router.get("")
async def list_stocks(
    search: str = Query(default=""),
    industry: str = Query(default=""),
    board: str = Query(default="ALL"),
    quick_filter: str = Query(default="ALL"),
    sort_by: str = Query(default="change_pct"),
    sort_dir: Literal["asc", "desc"] = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    limit: Optional[int] = Query(default=None, ge=1, le=200),
    offset: Optional[int] = Query(default=None, ge=0),
    force_refresh: bool = Query(default=False),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    eff_size = limit if limit is not None else page_size
    return await c.stock_list.query_page(
        search=search,
        industry=industry,
        board=board,
        quick_filter=quick_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=eff_size,
        offset_override=offset,
        force_refresh=force_refresh,
    )


@router.get("/{ts_code}/detail")
async def stock_detail(ts_code: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        canon = normalize_ts_code(ts_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    stock = await c.warehouse.get_stock(canon)
    quote = None
    provider_id = "local"
    try:
        q_env = await c.aggregator.refresh_quotes([canon])
        if q_env.data:
            quote = q_env.data[0]
            provider_id = q_env.provider_id
    except ProviderUnavailableError:
        pass
    if quote is None:
        cached_item = c.stock_list.get_cached_quote_item(canon)
        if cached_item is not None and cached_item.get("price") is not None:
            price_val = float(cached_item["price"])
            chg_val = float(cached_item.get("change_pct") or 0.0)
            pre_close = round(price_val / (1.0 + chg_val / 100.0), 4) if chg_val != -100.0 else price_val
            raw_tt = cached_item.get("trade_time")
            try:
                trade_dt = datetime.fromisoformat(str(raw_tt)) if raw_tt else datetime.now(SHANGHAI_TZ)
            except ValueError:
                trade_dt = datetime.now(SHANGHAI_TZ)
            quote = RealtimeQuote(
                ts_code=canon,
                name=str(cached_item.get("name") or (stock.name if stock else canon)),
                price=price_val,
                pre_close=pre_close,
                open=price_val,
                high=price_val,
                low=price_val,
                change_pct=chg_val,
                volume=0.0,
                amount=float(cached_item.get("amount") or 0.0),
                turnover_rate=cached_item.get("turnover_rate"),
                volume_ratio=cached_item.get("volume_ratio"),
                is_limit_up=bool(cached_item.get("is_limit_up")),
                is_limit_down=bool(cached_item.get("is_limit_down")),
                trade_time=trade_dt,
                trade_time_verified=bool(raw_tt),
            )
            provider_id = f"cache:{c.stock_list.snapshot_source}"
    if quote is None:
        latest_bars = await c.warehouse.query_daily_bars(canon, adjust="none", limit=1)
        if latest_bars:
            b = latest_bars[-1]
            quote = RealtimeQuote(
                ts_code=canon,
                name=stock.name if stock else canon,
                price=b.close,
                pre_close=b.pre_close,
                open=b.open,
                high=b.high,
                low=b.low,
                change_pct=b.change_pct,
                volume=b.volume,
                amount=b.amount or 0.0,
                turnover_rate=b.turnover_rate,
                trade_time=datetime(b.trade_date.year, b.trade_date.month, b.trade_date.day, 15, 0, tzinfo=SHANGHAI_TZ),
                trade_time_verified=True,
            )
            provider_id = "duckdb"
    if stock is None and quote is None:
        raise HTTPException(status_code=404, detail=f"Stock {canon} not found")
    return {
        "ts_code": canon,
        "stock": stock.model_dump(mode="json") if stock else None,
        "quote": quote.model_dump(mode="json") if quote else None,
        "provider_id": provider_id,
    }


@router.get("/{ts_code}/bars")
async def stock_bars(
    ts_code: str,
    period: Literal["daily", "intraday"] = Query(default="daily"),
    adjust: Literal["qfq", "none"] = Query(default="qfq"),
    limit: int = Query(default=120, ge=10, le=500),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        canon = normalize_ts_code(ts_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if period == "intraday":
        try:
            env = await c.router.fetch(
                Capability.INTRADAY_MINUTE, "fetch_intraday_minutes", canon, cache_key=f"min:{canon}"
            )
            return {"ts_code": canon, "period": "intraday", "provider_id": env.provider_id, "points": [p.model_dump() for p in env.data]}
        except ProviderUnavailableError:
            return {"ts_code": canon, "period": "intraday", "provider_id": "none", "points": []}

    bars = await c.warehouse.query_daily_bars(canon, adjust=adjust, limit=limit)
    provider_id = "duckdb"
    end_dt = c.calendar.completed_session_day(datetime.now(SHANGHAI_TZ))
    if len(bars) < 5 or bars[-1].trade_date < end_dt:
        start_dt = end_dt - timedelta(days=365)
        try:
            env = await c.router.fetch(
                Capability.DAILY_BAR,
                "fetch_daily_bars",
                canon,
                start_dt,
                end_dt,
                per_attempt_timeout=6.0,
                accept=bool,
            )
            if env.data:
                await c.warehouse.upsert_daily_bars(env.data)
                bars = await c.warehouse.query_daily_bars(canon, adjust=adjust, limit=limit)
                provider_id = env.provider_id
        except ProviderUnavailableError:
            pass
    return {
        "ts_code": canon,
        "period": "daily",
        "adjust": adjust,
        "provider_id": provider_id,
        "bars": [b.model_dump(mode="json") for b in bars],
    }


@router.get("/{ts_code}/financials")
async def stock_financials(ts_code: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        canon = normalize_ts_code(ts_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    report = await c.warehouse.query_latest_financial(canon)
    provider_id = "duckdb"
    is_degraded = False
    if report is None:
        try:
            env = await c.router.fetch(
                Capability.FINANCIAL_SUMMARY, "fetch_financial_report", canon, cache_key=f"fin:{canon}",
                accept=lambda item: item is not None,
            )
            if env.data is not None:
                await c.warehouse.upsert_financial_report(env.data)
                report = env.data
                provider_id = env.provider_id
                is_degraded = env.is_degraded
        except ProviderUnavailableError:
            is_degraded = True
    if report is not None and report.net_margin is None and report.revenue and report.revenue > 0:
        report = report.model_copy(update={"net_margin": round((report.net_profit / report.revenue) * 100.0, 2)})
    return {
        "ts_code": canon,
        "provider_id": provider_id,
        "is_degraded": is_degraded,
        "report": report.model_dump(mode="json") if report else None,
    }


@router.get("/{ts_code}/news")
async def stock_news(
    ts_code: str,
    type: Optional[str] = Query(default="ALL"),
    limit: int = Query(default=20, ge=1, le=60),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        canon = normalize_ts_code(ts_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    items, provider, degraded = await load_stock_news(
        c.router, c.warehouse, canon, news_type=(type or "ALL").upper(), limit=limit,
    )
    return {
        "ts_code": canon, "items": [n.model_dump(mode="json") for n in items],
        "provider_id": provider, "is_degraded": degraded,
    }
