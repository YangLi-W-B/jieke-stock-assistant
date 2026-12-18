from __future__ import annotations

import asyncio
import time
from datetime import date, datetime
from typing import Optional

import httpx

from app.core.calendar import SHANGHAI_TZ
from app.core.rules import calc_limit_prices, get_limit_ratio, infer_board, normalize_ts_code, split_ts_code
from app.domain.models import Capability, DailyBar, IndexQuote, IntradayPoint, RealtimeQuote
from app.providers.base import BaseDataProvider, ProviderProbeResult


def _to_tencent_code(ts_code: str) -> str:
    symbol, ex = split_ts_code(ts_code)
    return f"{ex.lower()}{symbol}"


def _safe_float(val: str, default: float = 0.0) -> float:
    try:
        return float(val) if val else default
    except ValueError:
        return default


def _opt_float(val: str) -> Optional[float]:
    try:
        return float(val) if val and val != "-" else None
    except ValueError:
        return None


class TencentQuoteProvider(BaseDataProvider):
    """High-throughput free provider using Tencent qt/ifzq endpoints (default primary for quotes)."""

    provider_id = "tencent"
    display_name = "腾讯行情"
    description = "盘中高频批量主力，单次查 300 只并复用长连接池，同时支持分时与前复权日线"
    is_free = True
    requires_token = False
    default_enabled = True
    capabilities = {Capability.REALTIME_QUOTE, Capability.INTRADAY_MINUTE, Capability.DAILY_BAR}

    def upstream_key(self, capability: Capability) -> str:
        if capability in (Capability.DAILY_BAR, Capability.INTRADAY_MINUTE):
            return "tencent:history"
        return super().upstream_key(capability)

    def __init__(self, timeout: float = 8.0, *, batch_size: int = 300, max_concurrency: int = 8) -> None:
        self._timeout = timeout
        self._batch_size = max(1, min(500, int(batch_size)))
        self._max_concurrency = max(1, min(16, int(max_concurrency)))
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_http_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or getattr(self._client, "is_closed", False) or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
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
            if capability == Capability.DAILY_BAR:
                today = datetime.now(SHANGHAI_TZ).date()
                bars = await self.fetch_daily_bars("600519.SH", date(today.year, 1, 1), today)
                ok, cnt, msg = bool(bars), len(bars), f"返回 {len(bars)} 条日线"
            elif capability == Capability.INTRADAY_MINUTE:
                pts = await self.fetch_intraday_minutes("600519.SH")
                ok, cnt, msg = True, len(pts), f"返回 {len(pts)} 个分时点"
            else:
                quotes = await self.fetch_realtime_quotes(["600519.SH"])
                ok, cnt, msg = bool(quotes), len(quotes), f"贵州茅台现价 {quotes[0].price}" if quotes else "空返回"
            return ProviderProbeResult(
                capability=capability, ok=ok, latency_ms=int((time.perf_counter() - t0) * 1000),
                message=msg, sample_count=cnt,
            )
        except Exception as exc:
            return ProviderProbeResult(
                capability=capability, ok=False, latency_ms=int((time.perf_counter() - t0) * 1000),
                message=str(exc),
            )

    async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
        if not ts_codes:
            return []
        batches = [ts_codes[i : i + self._batch_size] for i in range(0, len(ts_codes), self._batch_size)]
        now = datetime.now(SHANGHAI_TZ)
        sem = asyncio.Semaphore(self._max_concurrency)
        client = self._get_client()

        async def _fetch_batch(batch: list[str]) -> list[RealtimeQuote]:
            async with sem:
                q_param = ",".join(_to_tencent_code(c) for c in batch)
                resp = await client.get(f"https://qt.gtimg.cn/q={q_param}")
                resp.raise_for_status()
                text = resp.content.decode("gbk", errors="ignore")
                parsed: list[RealtimeQuote] = []
                for line in text.strip().splitlines():
                    q = self._parse_quote_line(line, now)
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
        if not index_codes:
            return []
        q_param = ",".join(_to_tencent_code(c) for c in index_codes)
        client = self._get_client()
        resp = await client.get(f"https://qt.gtimg.cn/q={q_param}")
        resp.raise_for_status()
        text = resp.content.decode("gbk", errors="ignore")
        results: list[IndexQuote] = []
        for line in text.strip().splitlines():
            if '="' not in line:
                continue
            key, rest = line.split('="', 1)
            raw_code = key.replace("v_", "").strip()
            parts = rest.rstrip('";').split("~")
            if len(parts) < 38:
                continue
            canon = normalize_ts_code(raw_code)
            results.append(
                IndexQuote(
                    code=canon,
                    name=parts[1],
                    price=_safe_float(parts[3]),
                    pre_close=_safe_float(parts[4]),
                    change_pct=_safe_float(parts[32]),
                    volume=_safe_float(parts[6]),
                    amount=_safe_float(parts[37]) * 10000.0,
                    trade_time=self._quote_trade_time(parts[30]),
                )
            )
        return results

    async def fetch_intraday_minutes(self, ts_code: str) -> list[IntradayPoint]:
        tcode = _to_tencent_code(ts_code)
        url = f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={tcode}"
        client = self._get_http_client()
        resp = await client.get(url)
        resp.raise_for_status()
        payload = resp.json()
        raw_data = payload.get("data")
        if not isinstance(raw_data, dict):
            return []
        node = raw_data.get(tcode)
        raw_list = node.get("data", {}).get("data", []) if isinstance(node, dict) else []
        points: list[IntradayPoint] = []
        for item in raw_list:
            tokens = str(item).split()
            if len(tokens) < 3:
                continue
            hhmm = tokens[0]
            fmt_t = f"{hhmm[:2]}:{hhmm[2:]}" if len(hhmm) == 4 else hhmm
            price = _safe_float(tokens[1])
            vol = _safe_float(tokens[2])
            amt = _safe_float(tokens[3]) if len(tokens) > 3 else 0.0
            points.append(IntradayPoint(time=fmt_t, price=price, volume=vol, amount=amt))
        return points

    async def fetch_daily_bars(
        self, ts_code: str, start_date: date, end_date: date
    ) -> list[DailyBar]:
        canon = normalize_ts_code(ts_code)
        tcode = _to_tencent_code(canon)
        rows = []
        client = self._get_client()
        for year in range(start_date.year, end_date.year + 1, 2):
            begin = max(start_date, date(year, 1, 1))
            end = min(end_date, date(year + 1, 12, 31))
            resp = await client.get(
                "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                f"?param={tcode},day,{begin.isoformat()},{end.isoformat()},640,qfq"
            )
            resp.raise_for_status()
            node = (resp.json().get("data") or {}).get(tcode) or {}
            rows.extend(node.get("qfqday") or node.get("day") or [])
        bars: list[DailyBar] = []
        prev_close = 0.0
        multiplier = 1 if tcode.startswith(("sh688", "sh689")) else 100
        seen: set[date] = set()
        for row in sorted(rows, key=lambda item: item[0] if item else ""):
            if len(row) < 6:
                continue
            td = date.fromisoformat(row[0])
            if td in seen or not start_date <= td <= end_date:
                continue
            seen.add(td)
            op, cl, hi, lo, vol = map(float, row[1:6])
            amount = _opt_float(row[8]) if len(row) > 8 else None
            pc = prev_close if prev_close > 0 else op
            pct = round((cl - pc) / pc * 100, 2) if pc > 0 else 0.0
            bars.append(
                DailyBar(
                    ts_code=canon,
                    trade_date=td,
                    open=op,
                    high=hi,
                    low=lo,
                    close=cl,
                    pre_close=pc,
                    change_pct=pct,
                    volume=round(vol * multiplier, 2),
                    amount=amount * 10000 if amount is not None else None,
                    adj_factor=1.0,
                )
            )
            prev_close = cl
        return bars

    @staticmethod
    def _quote_trade_time(value: str) -> datetime | None:
        if len(value) == 14 and value.isdigit():
            try:
                return datetime.strptime(value, "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI_TZ)
            except ValueError:
                pass
        return None

    def _parse_quote_line(self, line: str, fallback_time: datetime) -> Optional[RealtimeQuote]:
        if '="' not in line:
            return None
        key, rest = line.split('="', 1)
        raw_code = key.replace("v_", "").strip()
        parts = rest.rstrip('";').split("~")
        if len(parts) < 40 or not parts[3]:
            return None
        try:
            canon = normalize_ts_code(raw_code)
        except ValueError:
            return None

        name = parts[1]
        price = _safe_float(parts[3])
        pre_close = _safe_float(parts[4])
        op = _safe_float(parts[5])
        vol_lots = _safe_float(parts[6])
        change_pct = _safe_float(parts[32])
        high = _safe_float(parts[33])
        low = _safe_float(parts[34])
        amount_yuan = _safe_float(parts[37]) * 10000.0
        turnover = _opt_float(parts[38]) if len(parts) > 38 else None
        limit_up = _opt_float(parts[47]) if len(parts) > 47 else None
        limit_down = _opt_float(parts[48]) if len(parts) > 48 else None
        vol_ratio = _opt_float(parts[49]) if len(parts) > 49 else None

        source_time = self._quote_trade_time(parts[30])
        trade_time = source_time or fallback_time

        if limit_up is None or limit_down is None:
            is_st = "ST" in name.upper()
            ratio = get_limit_ratio(infer_board(canon), is_st, trade_time.date())
            calc_up, calc_dn = calc_limit_prices(pre_close, ratio)
            limit_up = limit_up or calc_up
            limit_down = limit_down or calc_dn

        # STAR board (688/689) quotes report volume directly in shares, whereas main/ChiNext report lots (x100)
        vol_multiplier = 1.0 if canon.startswith(("688", "689")) else 100.0
        return RealtimeQuote(
            ts_code=canon,
            name=name,
            trade_time=trade_time,
            trade_time_verified=source_time is not None,
            price=price,
            pre_close=pre_close,
            open=op,
            high=high,
            low=low,
            change_pct=change_pct,
            volume=vol_lots * vol_multiplier,
            amount=amount_yuan,
            turnover_rate=turnover,
            volume_ratio=vol_ratio,
            bid1_price=_opt_float(parts[9]),
            ask1_price=_opt_float(parts[19]),
            limit_up_price=limit_up,
            limit_down_price=limit_down,
            is_limit_up=bool(limit_up and price >= limit_up - 1e-4 and price > 0),
            is_limit_down=bool(limit_down and price <= limit_down + 1e-4 and price > 0),
        )
