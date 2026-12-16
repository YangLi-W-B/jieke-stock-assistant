from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Literal, NamedTuple, Optional

import httpx

from app.core.calendar import SHANGHAI_TZ
from app.domain.models import Capability, FundFlow, SectorQuote
from app.providers.akshare_adapter import finite_number, parse_date
from app.providers.base import BaseDataProvider, ProviderProbeResult


class SectorIdentity(NamedTuple):
    sector_code: str
    name: str


_THS_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://q.10jqka.com.cn/",
}
_IND_LINK_RE = re.compile(r'href="[^"]*?/thshy/detail/code/(\d+)/?"[^>]*>([^<]+)<')
_CON_LINK_RE = re.compile(r'href="[^"]*?/gn/detail/code/(\d+)/?"[^>]*>([^<]+)<')
_CLID_RE = re.compile(r'<input[^>]*id=["\']clid["\'][^>]*value=["\'](\d+)["\']', re.IGNORECASE)
_CLID_ALT_RE = re.compile(r'<input[^>]*value=["\'](\d+)["\'][^>]*id=["\']clid["\']', re.IGNORECASE)


def _parse_ths_jsonp_bars(text: str) -> list[tuple[date, float, Optional[float]]]:
    left = text.find("{")
    right = text.rfind("}")
    if left < 0 or right <= left:
        return []
    try:
        payload = json.loads(text[left : right + 1])
    except json.JSONDecodeError:
        return []
    raw_data = payload.get("data")
    if not isinstance(raw_data, str) or not raw_data.strip():
        return []
    out: list[tuple[date, float, Optional[float]]] = []
    for entry in raw_data.split(";"):
        parts = entry.split(",")
        if len(parts) < 7:
            continue
        raw_day = parts[0].strip()
        if len(raw_day) == 8 and raw_day.isdigit():
            raw_day = f"{raw_day[:4]}-{raw_day[4:6]}-{raw_day[6:8]}"
        day = parse_date(raw_day)
        close = finite_number(parts[4])
        if day is None or close is None or close <= 0:
            continue
        amount = finite_number(parts[6])
        out.append((day, close, amount))
    return out


class ThsProvider(BaseDataProvider):
    provider_id = "ths"
    display_name = "同花顺"
    description = "独立行业/概念板块历史与行业资金榜（直连 JSONP 连接池）"
    capabilities = {Capability.SECTOR_AND_HEATMAP, Capability.SECTOR_HISTORY, Capability.FUND_FLOW}

    def __init__(self, timeout: float = 20.0) -> None:
        self._timeout = timeout
        self._cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._locks = {key: asyncio.Lock() for key in ("sectors", "concepts", "flows", "ind_codes", "con_codes")}
        self._industry_codes: dict[str, str] = {}
        self._concept_codes: dict[str, str] = {}
        self._concept_clids: dict[str, str] = {}
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None
        self._sem: Optional[asyncio.Semaphore] = None

    def _get_client(self) -> tuple[httpx.AsyncClient, asyncio.Semaphore]:
        loop = asyncio.get_running_loop()
        if self._client is None or self._client.is_closed or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                headers=_THS_HEADERS,
                follow_redirects=True,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            )
            self._sem = asyncio.Semaphore(4)
            self._client_loop = loop
        assert self._sem is not None
        return self._client, self._sem

    async def _get_with_retry(self, url: str) -> httpx.Response:
        client, sem = self._get_client()
        try:
            async with sem:
                return await client.get(url)
        except (httpx.RemoteProtocolError, httpx.ReadError, httpx.ConnectError):
            await asyncio.sleep(0.3)
            async with sem:
                async with httpx.AsyncClient(
                    timeout=self._timeout,
                    headers=_THS_HEADERS,
                    follow_redirects=True,
                ) as fresh:
                    return await fresh.get(url)

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None
        self._sem = None
        self._client_loop = None

    async def _rows(self, key: str, fn: Callable[[], Any]) -> list[dict[str, Any]]:
        async with self._locks[key]:
            saved = self._cache.get(key)
            if saved and time.monotonic() - saved[0] < 60:
                return saved[1]
            frame = await asyncio.to_thread(fn)
            rows = frame.to_dict("records")
            if rows:
                self._cache[key] = (time.monotonic(), rows)
            return rows

    async def _ensure_code_map(self, sector_type: Literal["INDUSTRY", "CONCEPT"]) -> dict[str, str]:
        industry = sector_type == "INDUSTRY"
        lock_key = "ind_codes" if industry else "con_codes"
        target = self._industry_codes if industry else self._concept_codes
        if target:
            return target
        async with self._locks[lock_key]:
            if target:
                return target
            url = "https://q.10jqka.com.cn/thshy/" if industry else "https://q.10jqka.com.cn/gn/"
            pattern = _IND_LINK_RE if industry else _CON_LINK_RE
            resp = await self._get_with_retry(url)
            resp.raise_for_status()
            html = resp.content.decode("gbk", errors="ignore")
            for code, raw_name in pattern.findall(html):
                name = raw_name.strip()
                if name and code:
                    target[name] = code
            return target

    async def _resolve_bk_code(self, sector_type: Literal["INDUSTRY", "CONCEPT"], name: str) -> Optional[str]:
        code_map = await self._ensure_code_map(sector_type)
        raw_code = code_map.get(name)
        if not raw_code:
            return None
        if sector_type == "INDUSTRY":
            return raw_code
        cached = self._concept_clids.get(raw_code)
        if cached:
            return cached
        resp = await self._get_with_retry(f"https://q.10jqka.com.cn/gn/detail/code/{raw_code}/")
        resp.raise_for_status()
        html = resp.content.decode("gbk", errors="ignore")
        match = _CLID_RE.search(html) or _CLID_ALT_RE.search(html)
        if not match:
            return None
        clid = match.group(1)
        self._concept_clids[raw_code] = clid
        return clid

    async def fetch_sectors(self, sector_type: Literal["INDUSTRY", "CONCEPT"]) -> list[SectorQuote]:
        import akshare as ak  # type: ignore[import-untyped]

        if sector_type == "CONCEPT":
            rows = await self._rows("concepts", ak.stock_fund_flow_concept_ths)
            return [
                SectorQuote(
                    sector_code=f"THS:CON:{name}", name=name, sector_type=sector_type, change_pct=change,
                    leader_name=str(row.get("领涨股") or "") or None,
                    leader_change_pct=finite_number(row.get("领涨股-涨跌幅")),
                )
                for row in rows if (name := str(row.get("行业") or "").strip())
                and (change := finite_number(row.get("行业-涨跌幅"))) is not None
            ]
        rows = await self._rows("sectors", ak.stock_board_industry_summary_ths)
        sectors = []
        for row in rows:
            name = str(row.get("板块") or "").strip()
            change = finite_number(row.get("涨跌幅"))
            amount = finite_number(row.get("总成交额"))
            if not name or change is None or amount is None:
                continue
            sectors.append(SectorQuote(
                sector_code=f"THS:IND:{name}", name=name, sector_type=sector_type, change_pct=change,
                amount=amount * 1e8, up_count=int(finite_number(row.get("上涨家数")) or 0),
                down_count=int(finite_number(row.get("下跌家数")) or 0),
                leader_name=str(row.get("领涨股") or "") or None,
                leader_change_pct=finite_number(row.get("领涨股-涨跌幅")),
            ))
        return sectors

    async def fetch_sector_catalog(self, sector_type: Literal["INDUSTRY", "CONCEPT"]) -> list[SectorIdentity]:
        prefix = "THS:IND:" if sector_type == "INDUSTRY" else "THS:CON:"
        code_map = await self._ensure_code_map(sector_type)
        return [SectorIdentity(prefix + name, name) for name in code_map]

    async def _fetch_bk_years(self, bk_code: str, begin_year: int, end_year: int) -> list[tuple[date, float, Optional[float]]]:
        years = list(range(begin_year, end_year + 1))

        async def _get_year(yr: int) -> list[tuple[date, float, Optional[float]]]:
            resp = await self._get_with_retry(f"https://d.10jqka.com.cn/v4/line/bk_{bk_code}/01/{yr}.js")
            if resp.status_code == 404:
                return []
            resp.raise_for_status()
            return _parse_ths_jsonp_bars(resp.text)

        responses = await asyncio.gather(*(_get_year(yr) for yr in years), return_exceptions=True)
        bars_by_day: dict[date, tuple[date, float, Optional[float]]] = {}
        latest_err: Optional[BaseException] = None
        any_ok = False
        for yr, res in zip(years, responses, strict=True):
            if isinstance(res, BaseException):
                if yr == end_year or latest_err is None:
                    latest_err = res
                continue
            any_ok = True
            for item in res:
                bars_by_day[item[0]] = item
        if not any_ok and latest_err is not None:
            raise latest_err
        return sorted(bars_by_day.values(), key=lambda item: item[0])

    async def fetch_sector_history(
        self, sector_type: Literal["INDUSTRY", "CONCEPT"], start_date: date, end_date: date, limit: int,
        *, sector: SectorIdentity | None = None,
    ) -> list[SectorQuote]:
        if sector is not None:
            ordered = [sector]
        else:
            current = await self.fetch_sectors(sector_type)
            ordered = sorted(current, key=lambda row: (-(row.amount or 0), -abs(row.change_pct), row.name))
        begin_year = (start_date - timedelta(days=10)).year
        end_year = end_date.year
        result = []
        for index, item in enumerate(ordered[:limit]):
            if index:
                await asyncio.sleep(0.3)
            bk_code = await self._resolve_bk_code(sector_type, item.name)
            if not bk_code:
                continue
            try:
                raw_bars = await self._fetch_bk_years(bk_code, begin_year, end_year)
            except Exception:
                if len(ordered) != 1:
                    continue
                raise
            prior: Optional[float] = None
            prior_day: Optional[date] = None
            for day, close, amount in raw_bars:
                if prior is not None and prior_day is not None and start_date <= day <= end_date and (day - prior_day).days <= 14:
                    result.append(SectorQuote(
                        sector_code=item.sector_code, name=item.name, sector_type=sector_type, trade_date=day,
                        date_basis="upstream", change_pct=round((close / prior - 1) * 100, 4),
                        amount=amount or 0.0,
                    ))
                prior, prior_day = close, day
        return result

    async def fetch_fund_flows(
        self, target_type: Literal["MARKET", "SECTOR", "STOCK", "ETF"], target_code: str = "",
    ) -> list[FundFlow]:
        if target_type != "SECTOR":
            return []
        import akshare as ak  # type: ignore[import-untyped]

        rows = await self._rows("flows", ak.stock_fund_flow_industry_ths)
        observed = datetime.now(SHANGHAI_TZ)
        result = []
        for row in rows:
            name = str(row.get("行业") or "").strip()
            net = finite_number(row.get("净额"))
            if name and net is not None:
                result.append(FundFlow(
                    target_type="SECTOR", target_code=f"THS:IND:{name}", target_name=name,
                    timestamp=observed, main_net_inflow=net * 1e8,
                ))
        return result

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        started = time.perf_counter()
        try:
            if capability == Capability.SECTOR_HISTORY:
                end = datetime.now(SHANGHAI_TZ).date()
                catalog = await self.fetch_sector_catalog("INDUSTRY")
                rows = await self.fetch_sector_history("INDUSTRY", end - timedelta(days=10), end, 1, sector=catalog[0] if catalog else None)
            elif capability == Capability.SECTOR_AND_HEATMAP:
                rows = await self.fetch_sectors("INDUSTRY")
            else:
                rows = await self.fetch_fund_flows("SECTOR")
            count = len(rows)
            message = f"读取 {count} 条" if count else "行业接口未返回有效数据"
        except Exception as exc:
            count = 0
            message = str(exc)[:200]
        return ProviderProbeResult(
            capability=capability, ok=count > 0, latency_ms=int((time.perf_counter() - started) * 1000),
            message=message, sample_count=count,
        )
