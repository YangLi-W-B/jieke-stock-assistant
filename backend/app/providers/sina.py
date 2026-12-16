from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

import httpx

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.rules import calc_limit_prices, get_limit_ratio, infer_board, normalize_ts_code, split_ts_code
from app.domain.models import Capability, DailyBar, DragonTigerRecord, IndexQuote, NewsItem, QuarterlyFinancial, RealtimeQuote, Stock, StockFinancialReport
from app.providers.akshare_adapter import akshare_daily_bars, finite_number, parse_date
from app.providers.base import BaseDataProvider, ProviderProbeResult


def _to_sina_code(ts_code: str) -> str:
    symbol, ex = split_ts_code(ts_code)
    return f"{ex.lower()}{symbol}"


class SinaQuoteProvider(BaseDataProvider):
    """Independent hot-standby provider using Sina Finance batch quote & 7x24 flash APIs."""

    provider_id = "sina"
    display_name = "新浪行情"
    description = "与腾讯独立的跨厂商热备源，支持批量实时盘口与 7×24 财经快讯"
    is_free = True
    requires_token = False
    default_enabled = True
    capabilities = {
        Capability.STOCK_BASIC, Capability.REALTIME_QUOTE, Capability.NEWS_FLASH, Capability.DAILY_BAR,
        Capability.FINANCIAL_SUMMARY,
        Capability.DRAGON_TIGER,
    }

    def upstream_key(self, capability: Capability) -> str:
        if capability == Capability.DAILY_BAR:
            return "sina:history"
        return super().upstream_key(capability)

    async def fetch_daily_bars(self, ts_code: str, start_date: date, end_date: date) -> list[DailyBar]:
        import akshare as ak  # type: ignore[import-untyped]

        canon = normalize_ts_code(ts_code)
        frame = await asyncio.to_thread(
            ak.stock_zh_a_hist_sina, symbol=_to_sina_code(canon), period="daily",
            start_date=start_date.strftime("%Y%m%d"), end_date=end_date.strftime("%Y%m%d"), adjust="qfq",
        )
        return akshare_daily_bars(canon, frame.to_dict("records"), start_date, end_date)

    async def fetch_financial_history(self, ts_code: str) -> list[StockFinancialReport]:
        import akshare as ak  # type: ignore[import-untyped]

        canon = normalize_ts_code(ts_code)
        frame = await asyncio.to_thread(
            ak.stock_financial_report_sina, symbol=_to_sina_code(canon), indicator="利润表",
        )
        reports = []
        for row in frame.to_dict("records"):
            period = parse_date(row.get("报告日"))
            announced = parse_date(row.get("公告日期"))
            revenue = finite_number(row.get("营业总收入"))
            if revenue is None:
                revenue = finite_number(row.get("营业收入"))
            profit = finite_number(row.get("归属于母公司股东的净利润"))
            if profit is None:
                profit = finite_number(row.get("归属于母公司所有者的净利润"))
            if period is None or revenue is None or profit is None:
                continue
            reports.append(StockFinancialReport(
                ts_code=canon, report_period=period.isoformat(),
                announcement_date=announced if announced and announced >= period else None,
                revenue=revenue, net_profit=profit,
            ))
        return sorted(reports, key=lambda report: report.report_period, reverse=True)

    async def fetch_financial_report(self, ts_code: str) -> StockFinancialReport | None:
        reports = await self.fetch_financial_history(ts_code)
        if not reports:
            return None
        return reports[0].model_copy(update={"quarters": [
            QuarterlyFinancial(period=r.report_period, revenue=r.revenue, net_profit=r.net_profit)
            for r in reports[:6]
        ]})

    async def fetch_dragon_tiger(self, trade_date: date | None = None) -> list[DragonTigerRecord]:
        import akshare as ak  # type: ignore[import-untyped]

        day = trade_date or TradingCalendar().market_data_day(datetime.now(SHANGHAI_TZ))
        frame = await asyncio.to_thread(ak.stock_lhb_detail_daily_sina, date=day.strftime("%Y%m%d"))
        records: dict[str, DragonTigerRecord] = {}
        for row in frame.to_dict("records"):
            try:
                code = normalize_ts_code(str(row.get("股票代码") or ""))
            except ValueError:
                continue
            close = finite_number(row.get("收盘价"))
            if close is not None and close > 0 and str(row.get("股票名称") or "").strip():
                records.setdefault(code, DragonTigerRecord(
                    ts_code=code, name=str(row["股票名称"]), trade_date=day, close=close,
                    reason=str(row.get("指标") or ""),
                ))
        return list(records.values())

    _HEADERS = {
        "Referer": "https://finance.sina.com.cn",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }

    def __init__(self, timeout: float = 8.0, *, batch_size: int = 300, max_concurrency: int = 6) -> None:
        self._timeout = timeout
        self._batch_size = max(1, min(500, int(batch_size)))
        self._max_concurrency = max(1, min(12, int(max_concurrency)))
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_http_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or getattr(self._client, "is_closed", False) or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                headers=self._HEADERS,
                follow_redirects=True,
                limits=httpx.Limits(
                    max_connections=max(16, self._max_concurrency + 4),
                    max_keepalive_connections=max(8, self._max_concurrency),
                ),
            )
            self._client_loop = loop
        return self._client

    def _get_client(self) -> httpx.AsyncClient:
        return self._get_http_client()

    async def aclose(self) -> None:
        if self._client is not None and not getattr(self._client, "is_closed", False):
            aclose_fn = getattr(self._client, "aclose", None)
            if aclose_fn is not None:
                await aclose_fn()
        self._client = None
        self._client_loop = None

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        t0 = time.perf_counter()
        try:
            if capability in (Capability.DAILY_BAR, Capability.FINANCIAL_SUMMARY, Capability.DRAGON_TIGER):
                day = TradingCalendar().market_data_day(datetime.now(SHANGHAI_TZ))
                if capability == Capability.DAILY_BAR:
                    values = await self.fetch_daily_bars("600519.SH", day - timedelta(days=7), day)
                elif capability == Capability.FINANCIAL_SUMMARY:
                    values = await self.fetch_financial_history("600519.SH")
                else:
                    values = await self.fetch_dragon_tiger(day)
                return ProviderProbeResult(
                    capability=capability, ok=bool(values), latency_ms=int((time.perf_counter() - t0) * 1000),
                    message=f"已读取 {len(values)} 条", sample_count=len(values),
                )
            if capability == Capability.NEWS_FLASH:
                news = await self.fetch_news(limit=3)
                return ProviderProbeResult(
                    capability=capability, ok=bool(news), latency_ms=int((time.perf_counter() - t0) * 1000),
                    message=f"返回 {len(news)} 条快讯", sample_count=len(news),
                )
            quotes = await self.fetch_realtime_quotes(["600519.SH"])
            return ProviderProbeResult(
                capability=capability, ok=bool(quotes), latency_ms=int((time.perf_counter() - t0) * 1000),
                message=f"贵州茅台现价 {quotes[0].price}" if quotes else "空返回", sample_count=len(quotes),
            )
        except Exception as exc:
            return ProviderProbeResult(
                capability=capability, ok=False, latency_ms=int((time.perf_counter() - t0) * 1000), message=str(exc)
            )

    async def fetch_stock_basic(self) -> list[Stock]:
        snap = await self.fetch_market_spot_snapshot()
        return [s for s, _ in snap]

    async def fetch_market_spot_snapshot(self) -> list[tuple[Stock, RealtimeQuote]]:
        page_size = 100
        max_pages = 70
        batch_size = 8
        now = datetime.now(SHANGHAI_TZ)
        seen: set[str] = set()
        out: list[tuple[Stock, RealtimeQuote]] = []

        client = self._get_http_client()

        async def _fetch_page(pn: int) -> list[dict[str, Any]]:
            url = (
                "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                f"Market_Center.getHQNodeData?page={pn}&num={page_size}&sort=symbol&asc=1&node=hs_a"
            )
            resp = await client.get(url, timeout=max(12.0, self._timeout))
            resp.raise_for_status()
            payload = resp.json()
            return payload if isinstance(payload, list) else []

        page = 1
        attempted_pages = 0
        failed_pages = 0
        while page <= max_pages:
            batch_pages = list(range(page, min(max_pages + 1, page + batch_size)))
            attempted_pages += len(batch_pages)
            results = await asyncio.gather(*[_fetch_page(p) for p in batch_pages], return_exceptions=True)
            reached_end = False
            any_ok = False
            for res in results:
                if isinstance(res, Exception):
                    failed_pages += 1
                    continue
                any_ok = True
                if len(res) < page_size:
                    reached_end = True
                for r in res:
                    raw_sym = str(r.get("symbol") or r.get("code") or "").strip()
                    if not raw_sym:
                        continue
                    try:
                        canon = normalize_ts_code(raw_sym)
                    except ValueError:
                        continue
                    if canon in seen:
                        continue
                    seen.add(canon)
                    symbol, ex = split_ts_code(canon)
                    name = str(r.get("name") or symbol)
                    board = infer_board(canon)
                    is_st = "ST" in name.upper()
                    mktcap = self._opt_float(r.get("mktcap"))
                    nmc = self._opt_float(r.get("nmc"))
                    stock = Stock(
                        ts_code=canon,
                        symbol=symbol,
                        name=name,
                        exchange=ex,
                        board=board,
                        is_st=is_st,
                        total_mv=round(mktcap * 10000.0, 2) if mktcap is not None else None,
                        circ_mv=round(nmc * 10000.0, 2) if nmc is not None else None,
                        pe_ttm=self._opt_float(r.get("per")),
                        pb=self._opt_float(r.get("pb")),
                    )
                    price = self._float(r.get("trade"))
                    pre_close = self._float(r.get("settlement"))
                    ratio = get_limit_ratio(board, is_st, now.date())
                    up, dn = calc_limit_prices(pre_close, ratio)
                    quote = RealtimeQuote(
                        ts_code=canon,
                        name=name,
                        trade_time=now,
                        trade_time_verified=False,
                        price=price,
                        pre_close=pre_close,
                        open=self._float(r.get("open")),
                        high=self._float(r.get("high")),
                        low=self._float(r.get("low")),
                        change_pct=round(self._float(r.get("changepercent")), 2),
                        volume=self._float(r.get("volume")),
                        amount=self._float(r.get("amount")),
                        turnover_rate=self._opt_float(r.get("turnoverratio")),
                        limit_up_price=up,
                        limit_down_price=dn,
                        is_limit_up=bool(up and price >= up - 1e-4 and price > 0),
                        is_limit_down=bool(dn and price <= dn + 1e-4 and price > 0),
                    )
                    out.append((stock, quote))
            if not any_ok:
                raise RuntimeError(f"新浪全 A 行情批次抓取失败（第 {page} 页起整批异常）")
            if failed_pages > max(1, int(attempted_pages * 0.1)):
                raise RuntimeError(f"新浪全 A 行情分页抓取不完整：失败 {failed_pages}/{attempted_pages} 页")
            if reached_end:
                break
            page += batch_size
        return out

    @staticmethod
    def _opt_float(val: object) -> Optional[float]:
        if val is None or val == "" or val == "-":
            return None
        try:
            return float(val)
        except (ValueError, TypeError):
            return None

    @classmethod
    def _float(cls, val: object, default: float = 0.0) -> float:
        parsed = cls._opt_float(val)
        return parsed if parsed is not None else default

    async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
        if not ts_codes:
            return []
        batches = [ts_codes[i : i + self._batch_size] for i in range(0, len(ts_codes), self._batch_size)]
        now = datetime.now(SHANGHAI_TZ)
        sem = asyncio.Semaphore(self._max_concurrency)
        client = self._get_client()

        async def _fetch_batch(batch: list[str]) -> list[RealtimeQuote]:
            async with sem:
                list_param = ",".join(_to_sina_code(c) for c in batch)
                resp = await client.get(f"https://hq.sinajs.cn/list={list_param}")
                resp.raise_for_status()
                text = resp.content.decode("gbk", errors="ignore")
                parsed: list[RealtimeQuote] = []
                for line in text.strip().splitlines():
                    q = self._parse_line(line, now)
                    if q is not None:
                        parsed.append(q)
                return parsed

        batch_results = await asyncio.gather(*[_fetch_batch(b) for b in batches], return_exceptions=True)

        results: list[RealtimeQuote] = []
        first_err: Optional[Exception] = None
        any_ok = False
        for item in batch_results:
            if isinstance(item, Exception):
                if first_err is None:
                    first_err = item
                continue
            any_ok = True
            results.extend(item)
        if not any_ok and first_err is not None:
            raise first_err
        return results

    async def fetch_index_quotes(self, index_codes: list[str]) -> list[IndexQuote]:
        quotes = await self.fetch_realtime_quotes(index_codes)
        return [
            IndexQuote(
                code=q.ts_code, name=q.name, price=q.price, pre_close=q.pre_close,
                change_pct=q.change_pct, volume=q.volume, amount=q.amount,
                trade_time=q.trade_time if q.trade_time_verified else None,
            )
            for q in quotes
        ]

    async def fetch_news(self, ts_code: Optional[str] = None, limit: int = 20) -> list[NewsItem]:
        url = f"https://zhibo.sina.com.cn/api/zhibo/feed?page=1&page_size={limit}&zhibo_id=152&type=0"
        client = self._get_http_client()
        resp = await client.get(url)
        resp.raise_for_status()
        data = resp.json()
        canon = normalize_ts_code(ts_code) if ts_code else None
        target_sym = split_ts_code(canon)[0] if canon else None
        feed = data.get("result", {}).get("data", {}).get("feed", {}).get("list", [])
        items: list[NewsItem] = []
        for entry in feed:
            content = str(entry.get("rich_text", "")).strip()
            if not content:
                continue
            if target_sym and target_sym not in content:
                continue
            pub_str = entry.get("create_time", "")
            try:
                pub = datetime.strptime(pub_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SHANGHAI_TZ)
            except ValueError:
                pub = datetime.now(SHANGHAI_TZ)
            nid = f"sina_{entry.get('id') or hashlib.md5(content.encode()).hexdigest()[:12]}"
            items.append(
                NewsItem(
                    news_id=nid,
                    news_type="FLASH",
                    source="新浪财经",
                    published_at=pub,
                    title=content[:60] + ("..." if len(content) > 60 else ""),
                    content=content,
                    related_codes=[canon] if canon else [],
                )
            )
        return items

    def _parse_line(self, line: str, fallback: datetime) -> Optional[RealtimeQuote]:
        if '="' not in line:
            return None
        left, right = line.split('="', 1)
        raw_code = left.replace("var hq_str_", "").strip()
        parts = right.rstrip('";').split(",")
        if len(parts) < 32 or not parts[3]:
            return None
        try:
            canon = normalize_ts_code(raw_code)
        except ValueError:
            return None
        name = parts[0]
        op = float(parts[1] or 0)
        pre_close = float(parts[2] or 0)
        price = float(parts[3] or 0)
        high = float(parts[4] or 0)
        low = float(parts[5] or 0)
        bid1 = float(parts[6] or 0) or None
        ask1 = float(parts[7] or 0) or None
        volume = float(parts[8] or 0)
        amount = float(parts[9] or 0)
        pct = round((price - pre_close) / pre_close * 100, 2) if pre_close > 0 else 0.0
        try:
            trade_time = datetime.strptime(f"{parts[30]} {parts[31]}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=SHANGHAI_TZ)
        except ValueError:
            trade_time = fallback

        ratio = get_limit_ratio(infer_board(canon), "ST" in name.upper(), trade_time.date())
        up, dn = calc_limit_prices(pre_close, ratio)
        return RealtimeQuote(
            ts_code=canon, name=name, trade_time=trade_time, price=price, pre_close=pre_close,
            trade_time_verified=trade_time is not fallback,
            open=op, high=high, low=low, change_pct=pct, volume=volume, amount=amount,
            bid1_price=bid1, ask1_price=ask1, limit_up_price=up, limit_down_price=dn,
            is_limit_up=bool(up and price >= up - 1e-4 and price > 0),
            is_limit_down=bool(dn and price <= dn + 1e-4 and price > 0),
        )
