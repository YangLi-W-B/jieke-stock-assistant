from __future__ import annotations

import asyncio
import time
from datetime import date
from typing import Any

from app.core.rules import infer_board, normalize_ts_code, split_ts_code
from app.domain.models import Capability, DailyBar, Stock
from app.providers.base import BaseDataProvider, ProviderProbeResult


class BaoStockProvider(BaseDataProvider):
    """Stable free historical daily-bar & stock-list provider via optional baostock library."""

    provider_id = "baostock"
    display_name = "BaoStock 证券宝"
    description = "全 A 多年历史日线与复权因子主力源，独立接口不触发东财封禁"
    is_free = True
    requires_token = False
    default_enabled = True
    capabilities = {Capability.STOCK_BASIC, Capability.DAILY_BAR}

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        t0 = time.perf_counter()
        try:
            import baostock as bs  # type: ignore[import-untyped]
        except ImportError:
            return ProviderProbeResult(
                capability=capability,
                ok=False,
                latency_ms=int((time.perf_counter() - t0) * 1000),
                message="可选依赖 baostock 未安装（可运行 pip install baostock 启用）",
            )
        try:
            def _ping() -> str:
                lg = bs.login()
                try:
                    return lg.error_code
                finally:
                    bs.logout()

            code = await asyncio.to_thread(_ping)
            return ProviderProbeResult(
                capability=capability,
                ok=code == "0",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                message="BaoStock 登录探针成功" if code == "0" else f"error_code={code}",
            )
        except Exception as exc:
            return ProviderProbeResult(
                capability=capability, ok=False, latency_ms=int((time.perf_counter() - t0) * 1000), message=str(exc)
            )

    async def fetch_stock_basic(self) -> list[Stock]:
        import baostock as bs  # type: ignore[import-untyped]

        def _fetch() -> list[Stock]:
            lg = bs.login()
            if lg.error_code != "0":
                raise RuntimeError(f"baostock login failed: {lg.error_msg}")
            try:
                rs = bs.query_stock_basic()
                out: list[Stock] = []
                while rs.error_code == "0" and rs.next():
                    row = rs.get_row_data()
                    if len(row) < 6 or row[4] != "1":  # type == 1 (A-share equity)
                        continue
                    try:
                        canon = normalize_ts_code(row[0].replace(".", ""))
                    except ValueError:
                        continue
                    symbol, ex = split_ts_code(canon)
                    name = row[1]
                    list_dt = date.fromisoformat(row[2]) if row[2] else None
                    status: Any = "LISTED" if row[5] == "1" else "DELISTED"
                    out.append(
                        Stock(
                            ts_code=canon, symbol=symbol, name=name, exchange=ex,
                            board=infer_board(canon), list_date=list_dt,
                            is_st="ST" in name.upper(), status=status,
                        )
                    )
                return out
            finally:
                bs.logout()

        return await asyncio.to_thread(_fetch)

    async def fetch_daily_bars(self, ts_code: str, start_date: date, end_date: date) -> list[DailyBar]:
        import baostock as bs  # type: ignore[import-untyped]

        canon = normalize_ts_code(ts_code)
        symbol, ex = split_ts_code(canon)
        bs_code = f"{ex.lower()}.{symbol}"

        def _fetch() -> list[DailyBar]:
            lg = bs.login()
            if lg.error_code != "0":
                raise RuntimeError(f"baostock login failed: {lg.error_msg}")
            try:
                rs = bs.query_history_k_data_plus(
                    bs_code,
                    "date,open,high,low,close,preclose,pctChg,volume,amount,turn",
                    start_date=start_date.isoformat(),
                    end_date=end_date.isoformat(),
                    frequency="d",
                    adjustflag="2",  # forward adjusted
                )
                bars: list[DailyBar] = []
                while rs.error_code == "0" and rs.next():
                    r = rs.get_row_data()
                    if not r[4]:
                        continue
                    bars.append(
                        DailyBar(
                            ts_code=canon,
                            trade_date=date.fromisoformat(r[0]),
                            open=float(r[1]),
                            high=float(r[2]),
                            low=float(r[3]),
                            close=float(r[4]),
                            pre_close=float(r[5] or r[1]),
                            change_pct=float(r[6] or 0),
                            volume=float(r[7] or 0),
                            amount=float(r[8] or 0),
                            turnover_rate=float(r[9]) if r[9] else None,
                            adj_factor=1.0,
                        )
                    )
                return bars
            finally:
                bs.logout()

        return await asyncio.to_thread(_fetch)
