from __future__ import annotations

import asyncio
import hashlib
import math
import time
from datetime import date, datetime
from typing import Any, Literal, Optional

import httpx

from app.core.calendar import SHANGHAI_TZ
from app.core.rules import calc_limit_prices, get_limit_ratio, infer_board, normalize_ts_code, split_ts_code
from app.domain.models import (
    Capability,
    DragonTigerRecord,
    DragonTigerSeat,
    FundFlow,
    IndexQuote,
    LimitUpItem,
    LimitUpPoolSnapshot,
    NewsItem,
    QuarterlyFinancial,
    RealtimeQuote,
    RevenueSegment,
    SectorQuote,
    Stock,
    StockFinancialReport,
)
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.akshare_adapter import finite_number, parse_date


def _response_trade_date(payload: dict[str, Any]) -> date | None:
    raw = payload.get("qdate") or payload.get("date")
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        return None


class EastMoneyDirectProvider(BaseDataProvider):
    """Low-frequency supplemental provider for sectors, fund flow, limit-ups, and stock financials."""

    provider_id = "eastmoney"
    display_name = "东方财富（低频/补齐）"
    description = "细分板块、主力资金流、连板、财报与公告补齐源；高频实时默认排末位可一键关闭"
    is_free = True
    requires_token = False
    default_enabled = True
    capabilities = {
        Capability.STOCK_BASIC,
        Capability.REALTIME_QUOTE,
        Capability.SECTOR_AND_HEATMAP,
        Capability.SECTOR_HISTORY,
        Capability.FUND_FLOW,
        Capability.LIMIT_UP_POOL,
        Capability.DRAGON_TIGER,
        Capability.DRAGON_TIGER_SEATS,
        Capability.FINANCIAL_SUMMARY,
        Capability.NEWS_FLASH,
        Capability.STOCK_NEWS,
        Capability.STOCK_ANNOUNCEMENTS,
    }

    _HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://quote.eastmoney.com/",
    }

    def __init__(self, timeout: float = 8.0) -> None:
        self._timeout = timeout
        self._http_client: Optional[httpx.AsyncClient] = None
        self._http_client_loop: Optional[asyncio.AbstractEventLoop] = None
        self._board_client: Optional[httpx.AsyncClient] = None
        self._board_client_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_http_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if (
            self._http_client is None
            or getattr(self._http_client, "is_closed", False)
            or self._http_client_loop is not loop
        ):
            self._http_client = httpx.AsyncClient(
                timeout=self._timeout,
                headers=self._HEADERS,
                follow_redirects=True,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            )
            self._http_client_loop = loop
        return self._http_client

    def _get_board_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if (
            self._board_client is None
            or getattr(self._board_client, "is_closed", False)
            or self._board_client_loop is not loop
        ):
            self._board_client = httpx.AsyncClient(
                timeout=25.0,
                follow_redirects=True,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            )
            self._board_client_loop = loop
        return self._board_client

    async def aclose(self) -> None:
        for client_attr, loop_attr in (("_http_client", "_http_client_loop"), ("_board_client", "_board_client_loop")):
            client = getattr(self, client_attr)
            if client is not None and not getattr(client, "is_closed", False):
                aclose_fn = getattr(client, "aclose", None)
                if aclose_fn is not None:
                    await aclose_fn()
            setattr(self, client_attr, None)
            setattr(self, loop_attr, None)

    def upstream_key(self, capability: Capability) -> str:
        if capability in (Capability.SECTOR_AND_HEATMAP, Capability.FUND_FLOW, Capability.STOCK_BASIC, Capability.REALTIME_QUOTE):
            return "eastmoney:push2"
        if capability == Capability.SECTOR_HISTORY:
            return "eastmoney:push2his"
        if capability == Capability.LIMIT_UP_POOL:
            return "eastmoney:push2ex"
        if capability in (Capability.FINANCIAL_SUMMARY, Capability.DRAGON_TIGER, Capability.DRAGON_TIGER_SEATS):
            return "eastmoney:datacenter"
        if capability in (Capability.STOCK_NEWS, Capability.STOCK_ANNOUNCEMENTS):
            return "eastmoney:news"
        return super().upstream_key(capability)

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        t0 = time.perf_counter()
        try:
            if capability == Capability.SECTOR_AND_HEATMAP:
                secs = await self.fetch_sectors("INDUSTRY")
                return ProviderProbeResult(
                    capability=capability, ok=bool(secs), latency_ms=int((time.perf_counter() - t0) * 1000),
                    message=f"返回 {len(secs)} 个行业板块", sample_count=len(secs),
                )
            client = self._get_http_client()
            r = await client.get("https://push2.eastmoney.com/api/qt/stock/get?secid=1.600519&fields=f43,f58")
            r.raise_for_status()
            d = r.json().get("data") or {}
            ok = bool(d.get("f58"))
            return ProviderProbeResult(
                capability=capability, ok=ok, latency_ms=int((time.perf_counter() - t0) * 1000),
                message=f"连通正常 ({d.get('f58', '')})" if ok else "空响应", sample_count=1 if ok else 0,
            )
        except Exception as exc:
            return ProviderProbeResult(
                capability=capability, ok=False, latency_ms=int((time.perf_counter() - t0) * 1000), message=str(exc)
            )

    async def _fetch_clist_pages(self, fields: str, *, page_size: int = 100, max_pages: int = 80) -> list[dict[str, Any]]:
        base_url = (
            "https://push2.eastmoney.com/api/qt/clist/get?"
            f"pz={page_size}&po=1&np=1&fltt=2&invt=2&fid=f20"
            "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
            f"&fields={fields}"
        )
        client = self._get_http_client()
        clist_timeout = max(15.0, self._timeout)
        r1 = await client.get(f"{base_url}&pn=1", timeout=clist_timeout)
        r1.raise_for_status()
        d1 = r1.json().get("data") or {}
        first_rows = d1.get("diff") or []
        total = int(d1.get("total") or len(first_rows))
        if not first_rows:
            return []
        total_pages = min(max_pages, max(1, math.ceil(total / page_size)))
        if total_pages <= 1:
            return list(first_rows)

        sem = asyncio.Semaphore(6)
        max_failed = int(total_pages * 0.1)
        failed_so_far = 0
        aborted = False

        async def _fetch_page(pn: int) -> Optional[list[dict[str, Any]]]:
            nonlocal failed_so_far, aborted
            if aborted:
                return None
            async with sem:
                if aborted:
                    return None
                try:
                    rp = await client.get(f"{base_url}&pn={pn}", timeout=clist_timeout)
                    rp.raise_for_status()
                    return list((rp.json().get("data") or {}).get("diff") or [])
                except Exception:
                    failed_so_far += 1
                    if failed_so_far > max_failed:
                        aborted = True
                    return None

        rest = await asyncio.gather(*[_fetch_page(p) for p in range(2, total_pages + 1)])
        rows = list(first_rows)
        failed_pages = 0
        for page_rows in rest:
            if page_rows is None:
                failed_pages += 1
            else:
                rows.extend(page_rows)
        if failed_pages > max_failed:
            raise RuntimeError(f"东财全量分页抓取不完整：成功 {total_pages - failed_pages}/{total_pages} 页（仅 {len(rows)}/{total} 条）")
        return rows

    async def fetch_stock_basic(self) -> list[Stock]:
        rows = await self._fetch_clist_pages("f12,f14,f100,f20,f21,f9,f23")
        seen: set[str] = set()
        out: list[Stock] = []
        for r in rows:
            sym = str(r.get("f12", ""))
            if len(sym) != 6:
                continue
            try:
                canon = normalize_ts_code(sym)
            except ValueError:
                continue
            if canon in seen:
                continue
            seen.add(canon)
            symbol, ex = split_ts_code(canon)
            name = str(r.get("f14", ""))
            out.append(
                Stock(
                    ts_code=canon, symbol=symbol, name=name, exchange=ex,
                    board=infer_board(canon), industry=str(r.get("f100") or ""),
                    is_st="ST" in name.upper(),
                    total_mv=self._num(r.get("f20")), circ_mv=self._num(r.get("f21")),
                    pe_ttm=self._num(r.get("f9")), pb=self._num(r.get("f23")),
                )
            )
        return out

    async def fetch_market_spot_snapshot(self) -> list[tuple[Stock, RealtimeQuote]]:
        rows = await self._fetch_clist_pages("f12,f14,f2,f3,f5,f6,f8,f10,f15,f16,f17,f18,f20,f21,f9,f23,f100")
        now = datetime.now(SHANGHAI_TZ)
        seen: set[str] = set()
        out: list[tuple[Stock, RealtimeQuote]] = []
        for r in rows:
            sym = str(r.get("f12", ""))
            if len(sym) != 6:
                continue
            try:
                canon = normalize_ts_code(sym)
            except ValueError:
                continue
            if canon in seen:
                continue
            seen.add(canon)
            symbol, ex = split_ts_code(canon)
            name = str(r.get("f14", ""))
            board = infer_board(canon)
            is_st = "ST" in name.upper()
            stock = Stock(
                ts_code=canon,
                symbol=symbol,
                name=name,
                exchange=ex,
                board=board,
                industry=str(r.get("f100") or ""),
                is_st=is_st,
                total_mv=self._num(r.get("f20")),
                circ_mv=self._num(r.get("f21")),
                pe_ttm=self._num(r.get("f9")),
                pb=self._num(r.get("f23")),
            )
            price = self._float(r.get("f2"))
            pre_close = self._float(r.get("f18"))
            ratio = get_limit_ratio(board, is_st, now.date())
            up, dn = calc_limit_prices(pre_close, ratio)
            quote = RealtimeQuote(
                ts_code=canon,
                name=name,
                trade_time=now,
                trade_time_verified=False,
                price=price,
                pre_close=pre_close,
                open=self._float(r.get("f17")),
                high=self._float(r.get("f15")),
                low=self._float(r.get("f16")),
                change_pct=round(self._float(r.get("f3")), 2),
                volume=self._float(r.get("f5")) * 100.0,
                amount=self._float(r.get("f6")),
                turnover_rate=self._num(r.get("f8")),
                volume_ratio=self._num(r.get("f10")),
                limit_up_price=up,
                limit_down_price=dn,
                is_limit_up=bool(up and price >= up - 1e-4 and price > 0),
                is_limit_down=bool(dn and price <= dn + 1e-4 and price > 0),
            )
            out.append((stock, quote))
        return out

    async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
        now = datetime.now(SHANGHAI_TZ)
        results: list[RealtimeQuote] = []
        client = self._get_http_client()
        for code in ts_codes[:30]:
            sym, ex = split_ts_code(code)
            secid = f"{'1' if ex == 'SH' else '0'}.{sym}"
            r = await client.get(
                f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid}"
                "&fields=f43,f44,f45,f46,f47,f48,f50,f58,f59,f60,f168,f170"
            )
            r.raise_for_status()
            d = r.json().get("data") or {}
            raw_price = self._num(d.get("f43"))
            if raw_price is None:
                continue
            dec = self._int(d.get("f59"), default=2)
            divisor = float(10 ** max(0, min(4, dec)))
            canon = normalize_ts_code(code)
            name = str(d.get("f58", ""))
            price = round(raw_price / divisor, dec)
            pre_close = round(self._float(d.get("f60")) / divisor, dec)
            ratio = get_limit_ratio(infer_board(canon), "ST" in name.upper(), now.date())
            up, dn = calc_limit_prices(pre_close, ratio)
            results.append(
                RealtimeQuote(
                    ts_code=canon,
                    name=name,
                    trade_time=now,
                    trade_time_verified=False,
                    price=price,
                    pre_close=pre_close,
                    open=round(self._float(d.get("f46")) / divisor, dec),
                    high=round(self._float(d.get("f44")) / divisor, dec),
                    low=round(self._float(d.get("f45")) / divisor, dec),
                    change_pct=round(self._float(d.get("f170")) / 100.0, 2),
                    volume=self._float(d.get("f47")) * 100.0,
                    amount=self._float(d.get("f48")),
                    turnover_rate=self._num(d.get("f168"), scale=0.01),
                    volume_ratio=self._num(d.get("f50"), scale=0.01),
                    limit_up_price=up,
                    limit_down_price=dn,
                    is_limit_up=bool(up and price >= up - 1e-4 and price > 0),
                    is_limit_down=bool(dn and price <= dn + 1e-4 and price > 0),
                )
            )
        return results

    async def fetch_index_quotes(self, index_codes: list[str]) -> list[IndexQuote]:
        quotes = await self.fetch_realtime_quotes(index_codes)
        return [
            IndexQuote(
                code=q.ts_code,
                name=q.name,
                price=q.price,
                pre_close=q.pre_close,
                change_pct=q.change_pct,
                volume=q.volume,
                amount=q.amount,
            )
            for q in quotes
        ]

    async def fetch_sectors(self, sector_type: Literal["INDUSTRY", "CONCEPT"]) -> list[SectorQuote]:
        fs = "m:90+t:2" if sector_type == "INDUSTRY" else "m:90+t:3"
        url = (
            f"https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=40&po=1&np=1&fltt=2&invt=2&fid=f3&fs={fs}"
            "&fields=f12,f14,f3,f6,f62,f104,f105,f128,f140,f136"
        )
        client = self._get_http_client()
        resp = await client.get(url)
        resp.raise_for_status()
        payload = resp.json().get("data") or {}
        rows = payload.get("diff") or []
        trade_date = _response_trade_date(payload)
        out: list[SectorQuote] = []
        for r in rows:
            leader_code = None
            if r.get("f140"):
                try:
                    leader_code = normalize_ts_code(str(r["f140"]))
                except ValueError:
                    pass
            out.append(
                SectorQuote(
                    sector_code=str(r.get("f12", "")),
                    name=str(r.get("f14", "")),
                    sector_type=sector_type,
                    trade_date=trade_date,
                    date_basis="upstream" if trade_date else None,
                    change_pct=self._float(r.get("f3")),
                    amount=self._float(r.get("f6")),
                    net_inflow=self._num(r.get("f62")),
                    up_count=self._int(r.get("f104")),
                    down_count=self._int(r.get("f105")),
                    leader_ts_code=leader_code,
                    leader_name=str(r.get("f128") or "") or None,
                    leader_change_pct=self._num(r.get("f136")),
                )
            )
        return out

    async def fetch_fund_flows(
        self, target_type: Literal["MARKET", "SECTOR", "STOCK", "ETF"], target_code: str = ""
    ) -> list[FundFlow]:
        now = datetime.now(SHANGHAI_TZ)
        if target_type == "SECTOR":
            secs = await self.fetch_sectors("INDUSTRY")
            return [
                FundFlow(
                    target_type="SECTOR", target_code=s.sector_code, target_name=s.name,
                    trade_date=s.trade_date, date_basis=s.date_basis, timestamp=now, main_net_inflow=s.net_inflow,
                )
                for s in secs[:20]
            ]
        return []

    async def fetch_limit_up_pool(self, trade_date: Optional[date] = None) -> list[LimitUpItem]:
        day = trade_date or datetime.now(SHANGHAI_TZ).date()
        client = self._get_http_client()
        snapshot = await self._fetch_topic_pool(client, day, "SEALED")
        return snapshot.items

    async def fetch_limit_up_pool_snapshot(self, trade_date: date) -> LimitUpPoolSnapshot:
        client = self._get_http_client()
        results = await asyncio.gather(*(
            self._fetch_topic_pool(client, trade_date, kind)
            for kind in ("SEALED", "BROKEN", "LIMIT_DOWN")
        ), return_exceptions=True)
        snapshots = [item for item in results if isinstance(item, LimitUpPoolSnapshot) and item.trade_date is not None]
        if not snapshots:
            error = next((item for item in results if isinstance(item, Exception)), None)
            if error is not None:
                raise error
            return LimitUpPoolSnapshot()
        latest = max(item.trade_date for item in snapshots if item.trade_date <= trade_date) if any(
            item.trade_date <= trade_date for item in snapshots
        ) else None
        same_day = [item for item in snapshots if item.trade_date == latest]
        return LimitUpPoolSnapshot(
            trade_date=latest, items=[entry for item in same_day for entry in item.items],
            complete_pools={kind for item in same_day for kind in item.complete_pools},
        )

    async def _fetch_topic_pool(
        self, client: httpx.AsyncClient, trade_date: date, kind: Literal["SEALED", "BROKEN", "LIMIT_DOWN"],
    ) -> LimitUpPoolSnapshot:
        endpoint, sort = {
            "SEALED": ("getTopicZTPool", "fbt:asc"),
            "BROKEN": ("getTopicZBPool", "fbt:asc"),
            "LIMIT_DOWN": ("getTopicDTPool", "fund:asc"),
        }[kind]
        dstr = trade_date.strftime("%Y%m%d")
        url = f"https://push2ex.eastmoney.com/{endpoint}?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt&Pageindex=0&pagesize=500&sort={sort}&date={dstr}"
        resp = await client.get(url)
        resp.raise_for_status()
        payload = resp.json().get("data") or {}
        pool = payload.get("pool")
        response_date = _response_trade_date(payload)
        items: list[LimitUpItem] = []
        for r in pool if isinstance(pool, list) else []:
            try:
                canon = normalize_ts_code(str(r.get("c", "")))
            except ValueError:
                continue
            raw_seal_time = r.get("fbt")
            first_t = None
            if raw_seal_time and str(raw_seal_time).isdigit():
                try:
                    first_t = datetime.strptime(str(raw_seal_time).zfill(6), "%H%M%S").strftime("%H:%M")
                except ValueError:
                    pass
            open_times = self._num(r.get("zbc"))
            hybk = str(r.get("hybk") or "")
            items.append(
                LimitUpItem(
                    ts_code=canon,
                    name=str(r.get("n", "")),
                    trade_date=response_date,
                    date_basis="upstream" if response_date else None,
                    price=self._float(r.get("p")) / 1000.0,
                    change_pct=round(self._float(r.get("zdp")), 2),
                    first_seal_time=first_t,
                    open_times=int(open_times) if open_times is not None else None,
                    consecutive_days=(self._int(r.get("lbc")) or None) if kind == "SEALED" else None,
                    seal_amount=self._num(r.get("fund")),
                    reason_tags=[hybk] if hybk else [],
                    status=kind,
                )
            )
        complete = (
            response_date is not None and isinstance(pool, list) and len(items) == len(pool)
            and self._int(payload.get("tc"), default=-1) == len(items)
        )
        return LimitUpPoolSnapshot(
            trade_date=response_date, items=items, complete_pools={kind} if complete else set(),
        )

    async def fetch_industry_codes(self, period: date, page: int) -> tuple[int, dict[str, str]]:
        params = {
            "sortColumns": "SECURITY_CODE", "sortTypes": "1", "pageSize": "500", "pageNumber": str(page),
            "reportName": "RPT_LICO_FN_CPD", "columns": "SECUCODE,BOARD_CODE,BOARD_NAME",
            "filter": f"(REPORTDATE='{period.isoformat()}')",
        }
        client = self._get_http_client()
        response = await client.get(
            "https://datacenter-web.eastmoney.com/api/data/v1/get",
            params=params,
            timeout=max(25.0, self._timeout),
        )
        response.raise_for_status()
        result = response.json().get("result") or {}
        return int(result.get("pages") or 0), {
            r["BOARD_CODE"]: r["BOARD_NAME"] for r in result.get("data") or []
            if str(r.get("SECUCODE")).endswith((".SH", ".SZ", ".BJ")) and r.get("BOARD_NAME")
            and str(r.get("BOARD_CODE")).startswith("BK")
        }

    async def fetch_sector_history(
        self, sector_type: Literal["INDUSTRY", "CONCEPT"], start_date: date, end_date: date, limit: int,
    ) -> list[SectorQuote]:
        sectors = await self.fetch_sectors(sector_type)
        rows = []
        for sector in sectors[:limit]:
            if rows:
                await asyncio.sleep(1)
            rows.extend(await self.fetch_board_bars(sector_type, sector.sector_code, start_date, end_date))
        return rows

    async def fetch_board_bars(self, sector_type: str, code: str, start: date, end: date) -> list[SectorQuote]:
        if not code.startswith("BK") or not code[2:].isdigit():
            raise ValueError("Invalid board code")
        url = (
            f"https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=90.{code}"
            "&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
            f"&klt=101&fqt=0&beg={start:%Y%m%d}&end={end:%Y%m%d}"
        )
        client = self._get_board_client()
        try:
            response = await client.get(url)
            response.raise_for_status()
            data = response.json().get("data") or {}
        except (httpx.ReadError, httpx.RemoteProtocolError, httpx.ConnectError):
            await asyncio.sleep(0.5)
            async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as fresh:
                response = await fresh.get(url)
                response.raise_for_status()
                data = response.json().get("data") or {}
        if data.get("code") != code or not data.get("name") or data.get("market") != 90:
            return []
        bars = []
        for line in data.get("klines") or []:
            parts = line.split(",")
            if len(parts) < 9:
                continue
            day, change = parse_date(parts[0]), finite_number(parts[8])
            if day and start <= day <= end and change is not None:
                bars.append(SectorQuote(
                    sector_type=sector_type, sector_code=code, name=data["name"], trade_date=day,
                    date_basis="upstream", change_pct=change, amount=finite_number(parts[6]),
                ))
        return bars

    async def fetch_financial_history(self, ts_code: str) -> list[StockFinancialReport]:
        code = normalize_ts_code(ts_code)
        params = {
            "sortColumns": "REPORTDATE", "sortTypes": "-1", "pageSize": "100", "pageNumber": "1",
            "reportName": "RPT_LICO_FN_CPD", "columns": "ALL", "filter": f'(SECUCODE="{code}")',
        }
        client = self._get_http_client()
        response = await client.get(
            "https://datacenter-web.eastmoney.com/api/data/v1/get",
            params=params,
            timeout=max(15.0, self._timeout),
        )
        response.raise_for_status()
        rows = (response.json().get("result") or {}).get("data") or []
        reports = []
        for row in rows:
            period = parse_date(row.get("REPORTDATE"))
            announced = parse_date(row.get("NOTICE_DATE"))
            revenue = finite_number(row.get("TOTAL_OPERATE_INCOME"))
            profit = finite_number(row.get("PARENT_NETPROFIT"))
            if row.get("SECUCODE") != code or not period or revenue is None or profit is None:
                continue
            rev = revenue
            prof = profit
            net_margin = finite_number(row.get("XSJLL"))
            if net_margin is None and rev and rev > 0:
                net_margin = round((prof / rev) * 100.0, 2)
            reports.append(StockFinancialReport(
                ts_code=code, report_period=period.isoformat(), revenue=rev, net_profit=prof,
                announcement_date=announced if announced and announced >= period else None,
                revenue_yoy=finite_number(row.get("YSTZ")), net_profit_yoy=finite_number(row.get("SJLTZ")),
                roe=finite_number(row.get("WEIGHTAVG_ROE")), gross_margin=finite_number(row.get("XSMLL")),
                net_margin=net_margin,
            ))
        return reports

    async def fetch_financial_report(self, ts_code: str) -> Optional[StockFinancialReport]:
        canon = normalize_ts_code(ts_code)
        sym, ex = split_ts_code(canon)
        url = (
            "https://datacenter.eastmoney.com/securities/api/data/v1/get"
            f"?reportName=RPT_LICO_FN_CPD&columns=REPORTDATE,NOTICE_DATE,TOTAL_OPERATE_INCOME,YSTZ,PARENT_NETPROFIT,SJLTZ,WEIGHTAVG_ROE,XSMLL,XSJLL"
            f"&filter=(SECURITY_CODE=%22{sym}%22)&pageNumber=1&pageSize=6&sortColumns=REPORTDATE&sortTypes=-1"
        )
        client = self._get_http_client()
        resp = await client.get(url)
        resp.raise_for_status()
        rows = (resp.json().get("result") or {}).get("data") or []
        if not rows:
            return None
        # Also try revenue composition
        seg_url = (
            "https://datacenter.eastmoney.com/securities/api/data/v1/get"
            f"?reportName=RPT_F10_FN_MAINOP&columns=ITEM_NAME,MAIN_BUSINESS_INCOME,MBI_RATIO,MBI_MLL,REPORT_DATE"
            f"&filter=(SECUCODE=%22{sym}.{ex}%22)(MAINOP_TYPE=%222%22)&pageNumber=1&pageSize=8&sortColumns=REPORT_DATE,MBI_RATIO&sortTypes=-1,-1"
        )
        seg_rows = []
        try:
            sr = await client.get(seg_url)
            if sr.status_code == 200:
                seg_rows = (sr.json().get("result") or {}).get("data") or []
        except Exception:
            pass

        latest = rows[0]
        quarters = [
            QuarterlyFinancial(
                period=str(r.get("REPORTDATE", ""))[:10],
                revenue=self._float(r.get("TOTAL_OPERATE_INCOME")),
                net_profit=self._float(r.get("PARENT_NETPROFIT")),
                revenue_yoy=self._num(r.get("YSTZ")),
                net_profit_yoy=self._num(r.get("SJLTZ")),
            )
            for r in reversed(rows[:5])
        ]
        latest_seg_date = seg_rows[0].get("REPORT_DATE") if seg_rows else None
        segments = [
            RevenueSegment(
                name=str(sr.get("ITEM_NAME", "")),
                share_pct=round(self._float(sr.get("MBI_RATIO")) * 100, 1),
                revenue=self._num(sr.get("MAIN_BUSINESS_INCOME")),
                gross_margin=round(mll * 100, 1) if (mll := self._num(sr.get("MBI_MLL"))) is not None else None,
            )
            for sr in seg_rows
            if sr.get("REPORT_DATE") == latest_seg_date and sr.get("ITEM_NAME")
        ][:6]

        rev_val = self._float(latest.get("TOTAL_OPERATE_INCOME"))
        prof_val = self._float(latest.get("PARENT_NETPROFIT"))
        net_margin_val = self._num(latest.get("XSJLL"))
        if net_margin_val is None and rev_val > 0:
            net_margin_val = round((prof_val / rev_val) * 100.0, 2)
        return StockFinancialReport(
            ts_code=canon,
            report_period=str(latest.get("REPORTDATE", ""))[:10],
            announcement_date=parse_date(latest.get("NOTICE_DATE")),
            revenue=rev_val,
            revenue_yoy=self._num(latest.get("YSTZ")),
            net_profit=prof_val,
            net_profit_yoy=self._num(latest.get("SJLTZ")),
            gross_margin=self._num(latest.get("XSMLL")),
            net_margin=net_margin_val,
            roe=self._num(latest.get("WEIGHTAVG_ROE")),
            quarters=quarters,
            revenue_segments=segments,
        )

    async def fetch_news(self, ts_code: Optional[str] = None, limit: int = 15) -> list[NewsItem]:
        if not ts_code:
            return []
        sym, _ = split_ts_code(ts_code)
        url = f"https://np-anotice-stock.eastmoney.com/api/security/ann?sr=-1&page_size={limit}&page_index=1&ann_type=A&stock_list={sym}"
        client = self._get_http_client()
        resp = await client.get(url)
        resp.raise_for_status()
        rows = (resp.json().get("data") or {}).get("list") or []
        out: list[NewsItem] = []
        canon = normalize_ts_code(ts_code)
        for r in rows:
            pub_str = str(r.get("notice_date") or "")[:19]
            try:
                pub = datetime.fromisoformat(pub_str).replace(tzinfo=SHANGHAI_TZ)
            except ValueError:
                continue
            out.append(
                NewsItem(
                    news_id=f"em_ann_{r.get('art_code', len(out))}",
                    news_type="NOTICE",
                    source="东方财富公告",
                    published_at=pub,
                    title=str(r.get("title") or ""),
                    content=str(r.get("title") or ""),
                    related_codes=[canon],
                    sentiment_hint="NEUTRAL",
                )
            )
        return out

    async def fetch_stock_news(self, ts_code: str, limit: int = 20) -> list[NewsItem]:
        import akshare as ak  # type: ignore[import-untyped]

        canon = normalize_ts_code(ts_code)
        symbol, _ = split_ts_code(canon)
        frame = await asyncio.to_thread(ak.stock_news_em, symbol=symbol)
        items = []
        for row in frame.to_dict("records")[:limit]:
            title = str(row.get("新闻标题") or "").strip()
            url = str(row.get("新闻链接") or "")
            if not title or not url.startswith(("https://", "http://")):
                continue
            try:
                published = datetime.fromisoformat(str(row["发布时间"])).replace(tzinfo=SHANGHAI_TZ)
            except (KeyError, ValueError):
                continue
            key = hashlib.sha256(url.encode()).hexdigest()[:24]
            items.append(NewsItem(
                news_id=f"em_news_{key}", news_type="FLASH", source=str(row.get("文章来源") or "东方财富资讯"),
                published_at=published, title=title, content=str(row.get("新闻内容") or ""), related_codes=[canon],
            ))
        return items

    async def fetch_dragon_tiger(self, trade_date: Optional[date] = None) -> list[DragonTigerRecord]:
        td = trade_date or datetime.now(SHANGHAI_TZ).date()
        td_str = td.isoformat()
        url = (
            "https://datacenter-web.eastmoney.com/api/data/v1/get"
            "?sortColumns=BILLBOARD_NET_AMT,SECURITY_CODE&sortTypes=-1,1&pageSize=50&pageNumber=1"
            "&reportName=RPT_DAILYBILLBOARD_DETAILSNEW&columns=ALL"
            f"&filter=(TRADE_DATE%3D%27{td_str}%27)"
        )
        client = self._get_http_client()
        resp = await client.get(url)
        resp.raise_for_status()
        rows = (resp.json().get("result") or {}).get("data") or []
        if not rows:
            return []

        dedup: dict[str, dict] = {}
        for r in rows:
            sec = str(r.get("SECURITY_CODE") or "")
            if parse_date(r.get("TRADE_DATE")) != td or len(sec) != 6 or sec in dedup:
                continue
            dedup[sec] = r

        records: list[DragonTigerRecord] = []
        for sym, r in dedup.items():
            try:
                canon = normalize_ts_code(sym)
            except ValueError:
                continue
            records.append(
                DragonTigerRecord(
                    ts_code=canon,
                    name=str(r.get("SECURITY_NAME_ABBR") or sym),
                    trade_date=td,
                    close=self._float(r.get("CLOSE_PRICE")),
                    change_pct=round(self._float(r.get("CHANGE_RATE")), 2),
                    reason=str(r.get("EXPLANATION") or ""),
                    buy_total=self._num(r.get("BILLBOARD_BUY_AMT")),
                    sell_total=self._num(r.get("BILLBOARD_SELL_AMT")),
                    net_buy=self._num(r.get("BILLBOARD_NET_AMT")),
                )
            )
        return records

    async def fetch_dragon_tiger_seats(self, ts_code: str, trade_date: date) -> list[DragonTigerSeat]:
        symbol, _ = split_ts_code(ts_code)
        date_filter = trade_date.isoformat()
        seats: list[DragonTigerSeat] = []
        client = self._get_http_client()
        for direction, report in (("BUY", "RPT_BILLBOARD_DAILYDETAILSBUY"), ("SELL", "RPT_BILLBOARD_DAILYDETAILSSELL")):
            response = await client.get(
                "https://datacenter-web.eastmoney.com/api/data/v1/get",
                params={
                    "reportName": report, "columns": "OPERATEDEPT_NAME,BUY,SELL,NET",
                    "filter": f"(TRADE_DATE='{date_filter}')(SECURITY_CODE=\"{symbol}\")",
                    "pageNumber": 1, "pageSize": 5,
                },
            )
            response.raise_for_status()
            for row in (response.json().get("result") or {}).get("data") or []:
                name = str(row.get("OPERATEDEPT_NAME") or "").strip()
                if name:
                    buy, sell = self._float(row.get("BUY")), self._float(row.get("SELL"))
                    seats.append(DragonTigerSeat(
                        direction=direction, seat_name=name, buy_amount=buy, sell_amount=sell,
                        net_amount=self._float(row.get("NET"), default=buy - sell),
                    ))
        return seats

    async def fetch_industry_map(self, max_pages: int = 15) -> dict[str, str]:
        """Fetch A-share industry classification mapping {ts_code: industry} from EastMoney datacenter."""
        import re as _re

        client = self._get_http_client()
        url = "https://datacenter-web.eastmoney.com/api/data/v1/get"
        mapping: dict[str, str] = {}
        for page in range(1, max_pages + 1):
            resp = await client.get(
                url,
                params={
                    "reportName": "RPT_LICO_FN_CPD",
                    "columns": "SECUCODE,PUBLISHNAME",
                    "sortColumns": "REPORTDATE,SECURITY_CODE",
                    "sortTypes": "-1,1",
                    "pageNumber": page,
                    "pageSize": 500,
                },
            )
            resp.raise_for_status()
            result = resp.json().get("result") or {}
            rows = result.get("data") or []
            if not rows:
                break
            for row in rows:
                code_raw = str(row.get("SECUCODE") or "").strip()
                ind_raw = str(row.get("PUBLISHNAME") or "").strip()
                if not code_raw or not ind_raw:
                    continue
                try:
                    canon = normalize_ts_code(code_raw)
                except ValueError:
                    continue
                if canon not in mapping:
                    cleaned = _re.sub(r"[ⅠⅡⅢⅣⅤ]+$", "", ind_raw).strip()
                    if cleaned:
                        mapping[canon] = cleaned
            total_pages = int(result.get("pages") or 1)
            if page >= total_pages:
                break
        return mapping

    @staticmethod
    def _num(val: object, scale: float = 1.0) -> Optional[float]:
        if val is None or val == "-" or val == "":
            return None
        try:
            return round(float(val) * scale, 4)
        except (ValueError, TypeError):
            return None

    @classmethod
    def _float(cls, val: object, default: float = 0.0) -> float:
        parsed = cls._num(val)
        return parsed if parsed is not None else default

    @classmethod
    def _int(cls, val: object, default: int = 0) -> int:
        parsed = cls._num(val)
        return int(parsed) if parsed is not None else default
