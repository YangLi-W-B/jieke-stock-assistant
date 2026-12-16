from __future__ import annotations

import time
from datetime import date
from typing import Any, Optional

import httpx

from app.core.rules import infer_board, normalize_ts_code, split_ts_code
from app.domain.models import Capability, DailyBar, Stock, StockFinancialReport
from app.providers.base import BaseDataProvider, ProviderProbeResult


class TushareProProvider(BaseDataProvider):
    """Optional paid-tier Tushare Pro provider slot (disabled until user supplies Token)."""

    provider_id = "tushare"
    display_name = "Tushare Pro（付费插槽）"
    description = "配置 Token 后可启用并拖至首位，提供高稳定性历史日线、估值、财务与龙虎榜"
    is_free = False
    requires_token = True
    default_enabled = False
    capabilities = {
        Capability.STOCK_BASIC,
        Capability.DAILY_BAR,
        Capability.FINANCIAL_SUMMARY,
    }

    _API_URL = "https://api.tushare.pro"

    def __init__(self, timeout: float = 10.0) -> None:
        self._timeout = timeout
        self._config: dict[str, Any] = {}

    def _token(self) -> str:
        tok = str(self._config.get("token", "")).strip()
        if not tok:
            raise ValueError("Tushare Pro token 未配置")
        return tok

    async def _call(self, api_name: str, params: dict[str, Any], fields: str = "") -> list[dict[str, Any]]:
        body = {"api_name": api_name, "token": self._token(), "params": params, "fields": fields}
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(self._API_URL, json=body)
            resp.raise_for_status()
            payload = resp.json()
        if payload.get("code") != 0:
            raise RuntimeError(f"Tushare error {payload.get('code')}: {payload.get('msg')}")
        data = payload.get("data") or {}
        cols = data.get("fields") or []
        items = data.get("items") or []
        return [dict(zip(cols, row)) for row in items]

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        t0 = time.perf_counter()
        try:
            rows = await self._call("trade_cal", {"exchange": "SSE", "limit": 1}, "cal_date,is_open")
            return ProviderProbeResult(
                capability=capability, ok=bool(rows), latency_ms=int((time.perf_counter() - t0) * 1000),
                message="Tushare Pro Token 验证通过", sample_count=len(rows),
            )
        except Exception as exc:
            return ProviderProbeResult(
                capability=capability, ok=False, latency_ms=int((time.perf_counter() - t0) * 1000), message=str(exc)
            )

    async def fetch_stock_basic(self) -> list[Stock]:
        rows = await self._call(
            "stock_basic",
            {"exchange": "", "list_status": "L"},
            "ts_code,symbol,name,industry,list_date",
        )
        out: list[Stock] = []
        for r in rows:
            canon = normalize_ts_code(r["ts_code"])
            sym, ex = split_ts_code(canon)
            ld = r.get("list_date")
            list_dt = date(int(ld[:4]), int(ld[4:6]), int(ld[6:8])) if ld and len(ld) == 8 else None
            name = str(r.get("name", ""))
            out.append(
                Stock(
                    ts_code=canon, symbol=sym, name=name, exchange=ex,
                    board=infer_board(canon), industry=str(r.get("industry") or ""),
                    list_date=list_dt, is_st="ST" in name.upper(),
                )
            )
        return out

    async def fetch_daily_bars(self, ts_code: str, start_date: date, end_date: date) -> list[DailyBar]:
        canon = normalize_ts_code(ts_code)
        rows = await self._call(
            "daily",
            {"ts_code": canon, "start_date": start_date.strftime("%Y%m%d"), "end_date": end_date.strftime("%Y%m%d")},
        )
        bars: list[DailyBar] = []
        for r in reversed(rows):
            td_s = str(r["trade_date"])
            bars.append(
                DailyBar(
                    ts_code=canon,
                    trade_date=date(int(td_s[:4]), int(td_s[4:6]), int(td_s[6:8])),
                    open=float(r["open"]),
                    high=float(r["high"]),
                    low=float(r["low"]),
                    close=float(r["close"]),
                    pre_close=float(r["pre_close"]),
                    change_pct=float(r["pct_chg"]),
                    volume=float(r["vol"]) * 100.0,
                    amount=float(r["amount"]) * 1000.0,
                    adj_factor=1.0,
                )
            )
        return bars

    async def fetch_financial_report(self, ts_code: str) -> Optional[StockFinancialReport]:
        canon = normalize_ts_code(ts_code)
        income_rows = await self._call("income", {"ts_code": canon, "limit": 1}, "end_date,revenue,n_income_attr_p")
        if not income_rows:
            return None
        inc = income_rows[0]
        revenue = float(inc.get("revenue") or 0)
        net_profit = float(inc.get("n_income_attr_p") or 0)
        if revenue <= 0 and net_profit == 0:
            return None
        ind_rows = await self._call("fina_indicator", {"ts_code": canon, "limit": 1})
        r = ind_rows[0] if ind_rows else {}
        return StockFinancialReport(
            ts_code=canon,
            report_period=str(inc.get("end_date") or r.get("end_date") or ""),
            revenue=revenue,
            net_profit=net_profit,
            gross_margin=r.get("grossprofit_margin"),
            net_margin=r.get("netprofit_margin"),
            roe=r.get("roe"),
            debt_ratio=r.get("debt_to_assets"),
        )
