from __future__ import annotations

import asyncio
import math
import time
from datetime import date, datetime
from typing import Optional

import httpx

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.rules import infer_board, normalize_ts_code, split_ts_code
from app.domain.models import Capability, DailyBar, DailyValuationSnapshot, DragonTigerRecord, LimitUpItem, Stock, StockCatalog
from app.providers.base import BaseDataProvider, ProviderProbeResult


def finite_number(value: object) -> float | None:
    try:
        number = float(str(value).replace(",", "").rstrip("%"))
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def parse_date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def akshare_daily_bars(code: str, rows: list[dict], start: date, end: date) -> list[DailyBar]:
    bars: dict[date, DailyBar] = {}
    previous = None
    for row in sorted(rows, key=lambda item: str(item.get("date"))):
        day = parse_date(row.get("date"))
        op, high, low, close, volume = (finite_number(row.get(key)) for key in ("open", "high", "low", "close", "volume"))
        if day is None or not start <= day <= end or any(value is None for value in (op, high, low, close, volume)):
            continue
        if min(op, high, low, close) <= 0 or volume < 0:
            continue
        pc = previous or op
        bars[day] = DailyBar(
            ts_code=code, trade_date=day, open=op, high=high, low=low, close=close, pre_close=pc,
            change_pct=round((close / pc - 1) * 100, 2), volume=volume,
            amount=finite_number(row.get("amount")), turnover_rate=finite_number(row.get("turnover")),
        )
        previous = close
    return list(bars.values())


class AkShareProvider(BaseDataProvider):
    """Optional secondary fallback provider backed by AkShare when installed."""

    provider_id = "akshare"
    display_name = "AkShare（可选备用）"
    description = "开源财经库次级兜底适配器，安装 akshare 后自动激活"
    is_free = True
    requires_token = False
    default_enabled = True
    capabilities = {Capability.STOCK_BASIC, Capability.DAILY_BAR, Capability.DRAGON_TIGER, Capability.STOCK_VALUATION}
    _VALUATION_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
    _VALUATION_COLUMNS = "SECURITY_CODE,TRADE_DATE,TOTAL_MARKET_CAP,NOTLIMITED_MARKETCAP_A,PE_TTM,PB_MRQ"

    def __init__(self, timeout: float = 20.0) -> None:
        self._timeout = timeout
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or self._client.is_closed or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                follow_redirects=True,
                limits=httpx.Limits(max_connections=12, max_keepalive_connections=8),
            )
            self._client_loop = loop
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None
        self._client_loop = None

    def upstream_key(self, capability: Capability) -> str:
        return {
            Capability.STOCK_BASIC: "exchanges:listing",
            Capability.DAILY_BAR: "tencent:history",
            Capability.DRAGON_TIGER: "eastmoney:datacenter",
            Capability.STOCK_VALUATION: "eastmoney:datacenter",
        }.get(capability, super().upstream_key(capability))

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        t0 = time.perf_counter()
        try:
            from datetime import timedelta

            day = TradingCalendar().market_data_day(datetime.now(SHANGHAI_TZ))
            if capability == Capability.STOCK_BASIC:
                count = len(await self._catalog_partition("SH", "主板A股"))
            elif capability == Capability.DRAGON_TIGER:
                count = len(await self.fetch_dragon_tiger(day))
            elif capability == Capability.STOCK_VALUATION:
                count = len(await self.fetch_stock_valuations("600519.SH", day - timedelta(days=7), day))
            else:
                count = len(await self.fetch_daily_bars("600519.SH", day - timedelta(days=7), day))
            return ProviderProbeResult(
                capability=capability, ok=bool(count), latency_ms=int((time.perf_counter() - t0) * 1000),
                message=f"已读取 {count} 条" if count else "上游未返回有效数据", sample_count=count,
            )
        except Exception as exc:
            return ProviderProbeResult(
                capability=capability, ok=False, latency_ms=int((time.perf_counter() - t0) * 1000),
                message=str(exc)[:200],
            )

    async def fetch_daily_bars(self, ts_code: str, start_date: date, end_date: date) -> list[DailyBar]:
        import akshare as ak  # type: ignore[import-untyped]

        canon = normalize_ts_code(ts_code)
        sym, exchange = split_ts_code(canon)

        def _fetch() -> list[DailyBar]:
            df = ak.stock_zh_a_hist_tx(
                symbol=f"{exchange.lower()}{sym}",
                start_date=start_date.strftime("%Y%m%d"),
                end_date=end_date.strftime("%Y%m%d"),
                adjust="qfq",
            )
            return akshare_daily_bars(canon, df.to_dict("records"), start_date, end_date)

        return await asyncio.to_thread(_fetch)

    async def _catalog_partition(self, exchange: str, segment: str) -> list[Stock]:
        import akshare as ak  # type: ignore[import-untyped]

        if exchange == "SH":
            frame = await asyncio.to_thread(ak.stock_info_sh_name_code, symbol=segment)
        elif exchange == "SZ":
            frame = await asyncio.to_thread(ak.stock_info_sz_name_code, symbol="A股列表")
        else:
            frame = await asyncio.to_thread(ak.stock_info_bj_name_code)
        rows = frame.to_dict("records")
        stocks = []
        for row in rows:
            raw = row.get("A股代码") if exchange == "SZ" else row.get("证券代码")
            raw_code = str(raw).split(".")[0]
            if not raw_code.isascii() or not raw_code.isdigit() or len(raw_code) > 6:
                continue
            code = raw_code.zfill(6)
            prefix = ("60", "688") if exchange == "SH" else ("00", "30") if exchange == "SZ" else ("4", "8", "92")
            if not code.startswith(prefix):
                continue
            name = str(row.get("A股简称" if exchange == "SZ" else "证券简称") or "").strip()
            if not name or name.lower() == "nan":
                continue
            canon = normalize_ts_code(f"{code}.{exchange}")
            industry = str(row.get("所属行业") or "").strip()
            stocks.append(Stock(
                ts_code=canon, symbol=code, name=name, exchange=exchange, board=infer_board(canon),
                list_date=parse_date(row.get("A股上市日期" if exchange == "SZ" else "上市日期")),
                industry="" if industry.lower() == "nan" else industry, is_st="ST" in name.upper(),
            ))
        return stocks

    async def fetch_stock_catalog(self) -> StockCatalog:
        partitions = (("SH", "主板A股"), ("SH", "科创板"), ("SZ", "A股列表"), ("BJ", "股票列表"))
        results = await asyncio.gather(*(
            asyncio.wait_for(self._catalog_partition(exchange, segment), timeout=100)
            for exchange, segment in partitions
        ), return_exceptions=True)
        stocks, failed = [], {}
        for (exchange, segment), result in zip(partitions, results, strict=True):
            if isinstance(result, BaseException) or not result:
                failed[f"{exchange}:{segment}"] = str(result)[:160] or "上游未返回有效名录"
            else:
                stocks.extend(result)
        return StockCatalog(stocks=stocks, failed_partitions=failed)

    async def fetch_stock_basic(self) -> list[Stock]:
        return (await self.fetch_stock_catalog()).stocks

    @staticmethod
    def _parse_valuation_rows(
        rows: list[dict],
        code_by_symbol: dict[str, str],
        start_date: date,
        end_date: date,
    ) -> dict[str, list[DailyValuationSnapshot]]:
        grouped: dict[str, list[DailyValuationSnapshot]] = {code: [] for code in code_by_symbol.values()}
        for row in rows:
            sym = str(row.get("SECURITY_CODE") or "").strip()
            code = code_by_symbol.get(sym)
            if not code:
                continue
            day = parse_date(row.get("TRADE_DATE"))
            if day is None or not start_date <= day <= end_date:
                continue
            total_mv = finite_number(row.get("TOTAL_MARKET_CAP"))
            circ_mv = finite_number(row.get("NOTLIMITED_MARKETCAP_A"))
            pe = finite_number(row.get("PE_TTM"))
            pb = finite_number(row.get("PB_MRQ"))
            if any(value is not None for value in (total_mv, circ_mv, pe, pb)):
                grouped[code].append(DailyValuationSnapshot(
                    ts_code=code, trade_date=day, total_mv=total_mv, circ_mv=circ_mv, pe_ttm=pe, pb=pb,
                ))
        return grouped

    async def _query_valuation_filter(self, filter_expr: str, *, page_size: int = 5000) -> list[dict]:
        client = self._get_client()
        all_rows: list[dict] = []
        page = 1
        while True:
            resp = await client.get(
                self._VALUATION_URL,
                params={
                    "reportName": "RPT_VALUEANALYSIS_DET",
                    "columns": self._VALUATION_COLUMNS,
                    "sortColumns": "SECURITY_CODE,TRADE_DATE",
                    "sortTypes": "1,-1",
                    "pageSize": str(page_size),
                    "pageNumber": str(page),
                    "source": "WEB",
                    "client": "WEB",
                    "filter": filter_expr,
                },
            )
            resp.raise_for_status()
            result = resp.json().get("result") or {}
            rows = result.get("data") or []
            if not rows:
                break
            all_rows.extend(rows)
            pages = int(result.get("pages") or 1)
            if page >= pages:
                break
            page += 1
        return all_rows

    async def fetch_stock_valuations(
        self, ts_code: str, start_date: date, end_date: date,
    ) -> list[DailyValuationSnapshot]:
        code = normalize_ts_code(ts_code)
        symbol, _ = split_ts_code(code)
        filter_expr = (
            f'(SECURITY_CODE="{symbol}")'
            f"(TRADE_DATE>='{start_date.isoformat()}')"
            f"(TRADE_DATE<='{end_date.isoformat()}')"
        )
        rows = await self._query_valuation_filter(filter_expr, page_size=1500)
        return self._parse_valuation_rows(rows, {symbol: code}, start_date, end_date)[code]

    async def fetch_stock_valuations_batch(
        self, ts_codes: list[str], start_date: date, end_date: date,
    ) -> dict[str, list[DailyValuationSnapshot]]:
        if not ts_codes:
            return {}
        code_by_symbol: dict[str, str] = {}
        for raw in ts_codes:
            code = normalize_ts_code(raw)
            symbol, _ = split_ts_code(code)
            code_by_symbol[symbol] = code
        in_clause = ",".join(f'"{sym}"' for sym in code_by_symbol)
        filter_expr = (
            f"(SECURITY_CODE in ({in_clause}))"
            f"(TRADE_DATE>='{start_date.isoformat()}')"
            f"(TRADE_DATE<='{end_date.isoformat()}')"
        )
        rows = await self._query_valuation_filter(filter_expr, page_size=5000)
        return self._parse_valuation_rows(rows, code_by_symbol, start_date, end_date)

    async def fetch_market_valuations_by_date(self, trade_date: date) -> list[DailyValuationSnapshot]:
        filter_expr = f"(TRADE_DATE='{trade_date.isoformat()}')"
        rows = await self._query_valuation_filter(filter_expr, page_size=2000)
        out: list[DailyValuationSnapshot] = []
        for row in rows:
            sym = str(row.get("SECURITY_CODE") or "").strip()
            if len(sym) != 6 or not sym.isdigit():
                continue
            try:
                code = normalize_ts_code(sym)
            except ValueError:
                continue
            day = parse_date(row.get("TRADE_DATE"))
            if day != trade_date:
                continue
            total_mv = finite_number(row.get("TOTAL_MARKET_CAP"))
            circ_mv = finite_number(row.get("NOTLIMITED_MARKETCAP_A"))
            pe = finite_number(row.get("PE_TTM"))
            pb = finite_number(row.get("PB_MRQ"))
            if any(value is not None for value in (total_mv, circ_mv, pe, pb)):
                out.append(DailyValuationSnapshot(
                    ts_code=code, trade_date=day, total_mv=total_mv, circ_mv=circ_mv, pe_ttm=pe, pb=pb,
                ))
        return out

    async def fetch_limit_up_pool(self, trade_date: Optional[date] = None) -> list[LimitUpItem]:
        import akshare as ak  # type: ignore[import-untyped]

        td = trade_date or datetime.now(SHANGHAI_TZ).date()

        def _fetch() -> list[LimitUpItem]:
            df = ak.stock_zt_pool_em(date=td.strftime("%Y%m%d"))
            out: list[LimitUpItem] = []
            for r in df.to_dict("records"):
                try:
                    canon = normalize_ts_code(str(r["代码"]))
                except ValueError:
                    continue
                out.append(
                    LimitUpItem(
                        ts_code=canon,
                        name=str(r["名称"]),
                        price=float(r.get("最新价", 0)),
                        change_pct=float(r.get("涨跌幅", 0)),
                        consecutive_days=int(r.get("连板数") or 0) or None,
                        open_times=int(r.get("炸板次数", 0)),
                        reason_tags=[str(r["所属行业"])] if r.get("所属行业") else [],
                        status="SEALED",
                    )
                )
            return out

        return await asyncio.to_thread(_fetch)

    async def fetch_dragon_tiger(self, trade_date: Optional[date] = None) -> list[DragonTigerRecord]:
        import akshare as ak  # type: ignore[import-untyped]

        td = trade_date or datetime.now(SHANGHAI_TZ).date()
        dstr = td.strftime("%Y%m%d")

        def _fetch() -> list[DragonTigerRecord]:
            df = ak.stock_lhb_detail_em(start_date=dstr, end_date=dstr)
            out: list[DragonTigerRecord] = []
            seen: set[str] = set()
            for r in df.to_dict("records"):
                if parse_date(r.get("上榜日")) != td:
                    continue
                try:
                    canon = normalize_ts_code(str(r.get("代码", "")))
                except ValueError:
                    continue
                if canon in seen:
                    continue
                seen.add(canon)
                out.append(
                    DragonTigerRecord(
                        ts_code=canon,
                        name=str(r.get("名称", canon)),
                        trade_date=td,
                        close=float(r.get("收盘价", 0) or 0),
                        change_pct=round(float(r.get("涨跌幅", 0) or 0), 2),
                        reason=str(r.get("上榜原因", "") or ""),
                        buy_total=finite_number(r.get("龙虎榜买入额")),
                        sell_total=finite_number(r.get("龙虎榜卖出额")),
                        net_buy=finite_number(r.get("龙虎榜净买额")),
                        seats=[],
                    )
                )
            return out

        return await asyncio.to_thread(_fetch)
