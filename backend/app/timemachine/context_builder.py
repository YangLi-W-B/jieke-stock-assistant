from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, time, timedelta
from typing import Any, Optional

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.rules import normalize_ts_code, split_ts_code
from app.domain.models import Capability, DailyBar, NewsItem
from app.providers.router import DataRouter
from app.storage.duckdb_store import DuckDBWarehouse
from app.timemachine.classic_scenarios import ClassicScenarioSpec
from app.timemachine.models import (
    DrillAnnouncementItem,
    DrillContextPack,
    DrillIndexSnapshot,
    DrillMarketBreadth,
)

logger = logging.getLogger(__name__)

_ANNOUNCEMENT_UNAVAILABLE_NOTE = "历史公告暂不可用，不影响 K 线与大盘复盘"
_MAJOR_INDICES: tuple[tuple[str, str], ...] = (
    ("000001.SH", "上证指数"),
    ("399006.SZ", "创业板指"),
)
_ST_PREFIX_RE = re.compile(r"^(?:[*＊]?\s*[Ss]\s*[Tt]\s*)+")
_DUP_REDACT_PAREN_RE = re.compile(r"【标的】\s*[（(]\s*【标的】\s*[）)]")
_DUP_REDACT_RE = re.compile(r"【标的】(?:\s*【标的】)+")
_BLIND_DATE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:19|20)\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"), "【某日】"),
    (re.compile(r"(?<!\d)(?:19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)"), "【某日】"),
    (re.compile(r"(?:19|20)\d{2}\s*年\s*\d{1,2}\s*月"), "【某月】"),
    (re.compile(r"(?:19|20)\d{2}\s*年"), "【某年】"),
    (re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)"), "【某年】"),
)


def _mask_blind_dates(text: str) -> str:
    """Mask explicit calendar dates and 19xx/20xx year tokens in blind-mode text."""
    if not text:
        return ""
    result = text
    for pattern, repl in _BLIND_DATE_PATTERNS:
        result = pattern.sub(repl, result)
    return result


def _extract_symbol_and_canon(ts_code: str) -> tuple[str, str]:
    text = str(ts_code or "").strip()
    if not text:
        return "", ""
    try:
        canon = normalize_ts_code(text)
        symbol, _ = split_ts_code(canon)
        return canon, symbol
    except ValueError:
        m = re.search(r"(\d{6})", text)
        return text, (m.group(1) if m else "")


def redact_blind_text(text: str, stock_name: str, ts_code: str) -> str:
    """Strip stock name (including ST/*ST/whitespace variants), 6-digit symbol, and ts_code."""
    if not text:
        return ""
    result = text
    canon, symbol = _extract_symbol_and_canon(ts_code)

    # 1. Strip full ts_code and exchange-prefixed variants first
    if canon and "." in canon:
        sym, ex = canon.split(".", 1)
        code_patterns = [
            re.escape(canon),
            rf"(?<![A-Za-z0-9]){re.escape(ex)}[._-]?{re.escape(sym)}(?!\d)",
        ]
        for pat in code_patterns:
            result = re.sub(pat, "【标的】", result, flags=re.IGNORECASE)

    # 2. Strip stock_name (with optional ST/*ST prefix and internal whitespace)
    raw_name = str(stock_name or "").strip()
    if raw_name:
        core_name = _ST_PREFIX_RE.sub("", raw_name)
        core_chars = re.sub(r"\s+", "", core_name)
        if core_chars:
            spaced_core = r"\s*".join(re.escape(ch) for ch in core_chars)
            name_pat = rf"(?:[*＊]?\s*[Ss]\s*[Tt]\s*)?{spaced_core}"
            result = re.sub(name_pat, "【标的】", result)
        else:
            spaced_raw = r"\s*".join(re.escape(ch) for ch in re.sub(r"\s+", "", raw_name))
            if spaced_raw:
                result = re.sub(spaced_raw, "【标的】", result)

    # 3. Strip standalone 6-digit symbol
    if symbol:
        result = re.sub(rf"(?<!\d){re.escape(symbol)}(?!\d)", "【标的】", result)

    # 4. Collapse adjacent 【标的】(【标的】) / 【标的】 【标的】
    result = _DUP_REDACT_PAREN_RE.sub("【标的】", result)
    result = _DUP_REDACT_RE.sub("【标的】", result)
    return result


def _parse_iso_date(val: Any) -> Optional[date]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.astimezone(SHANGHAI_TZ).date() if val.tzinfo else val.date()
    if isinstance(val, date):
        return val
    text = str(val).strip()
    if not text:
        return None
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _relative_day_for_date(
    target_date: date,
    sorted_bars: list[date],
    calendar: Optional[TradingCalendar] = None,
) -> tuple[Optional[date], str]:
    """Map target_date <= as_of_date to (pin_trade_date, relative_day like 'T-5' or 'T0')."""
    if not sorted_bars:
        return None, "T0"
    if target_date < sorted_bars[0]:
        cal = calendar or TradingCalendar()
        extra_days = 0
        cur = target_date
        while cur < sorted_bars[0]:
            if cal.is_trading_day(cur):
                extra_days += 1
            cur += timedelta(days=1)
        idx_from_end = (len(sorted_bars) - 1) + max(1, extra_days)
        return None, f"T-{idx_from_end}"

    pin_idx = len(sorted_bars) - 1
    for i, bar_d in enumerate(sorted_bars):
        if bar_d >= target_date:
            pin_idx = i
            break
    pin_date = sorted_bars[pin_idx]
    idx_from_end = len(sorted_bars) - 1 - pin_idx
    rel_label = "T0" if idx_from_end == 0 else f"T-{idx_from_end}"
    return pin_date, rel_label


def _mask_report_period(period: Any) -> str:
    text = str(period or "").strip()
    if not text:
        return "最近一期"
    if m := re.match(r"^\d{4}(Q[1-4]|H1)$", text, re.IGNORECASE):
        return f"当期{m.group(1).upper()}"
    if m := re.match(r"^\d{4}-(\d{2})-\d{2}$", text):
        month = m.group(1)
        return {"03": "一季报", "06": "中报", "09": "三季报", "12": "年报"}.get(month, "近期财报")
    return re.sub(r"\d{4}", "当期", text)


def _mask_financial_summary(
    fin: dict[str, Any],
    *,
    stock_name: str,
    ts_code: str,
    sorted_bars: list[date],
) -> dict[str, Any]:
    masked = dict(fin)
    masked["ts_code"] = "【标的】"
    masked["report_period"] = _mask_report_period(masked.get("report_period"))

    for date_key in ("announcement_date", "effective_disclosure_date"):
        parsed = _parse_iso_date(masked.get(date_key))
        if parsed is not None:
            _, rel = _relative_day_for_date(parsed, sorted_bars)
            masked[date_key] = rel

    if masked.get("guidance_summary"):
        masked["guidance_summary"] = _mask_blind_dates(
            redact_blind_text(str(masked["guidance_summary"]), stock_name, ts_code)
        )

    if isinstance(masked.get("quarters"), list):
        masked_quarters: list[dict[str, Any]] = []
        for q in masked["quarters"]:
            if not isinstance(q, dict):
                continue
            qd = dict(q)
            if "period" in qd:
                qd["period"] = _mask_report_period(qd["period"])
            for k in ("announcement_date", "announce_date", "notice_date", "pub_date"):
                if k in qd and qd[k] is not None:
                    qd[k] = None
            masked_quarters.append(qd)
        masked["quarters"] = masked_quarters

    return masked


def mask_context_for_blind(
    pack: DrillContextPack,
    *,
    stock_name: str,
    ts_code: str,
    bar_dates: list[date],
    scenario: Optional[ClassicScenarioSpec] = None,
) -> DrillContextPack:
    """Return a deep copy of DrillContextPack with all identity and date spoilers removed."""
    masked = pack.model_copy(deep=True)
    sorted_bars = sorted(bar_dates)

    def _mask_items(items: list[DrillAnnouncementItem]) -> None:
        for item in items:
            item.title = _mask_blind_dates(redact_blind_text(item.title, stock_name, ts_code))
            item.display_date = item.relative_day
            if item.pin_trade_date is not None:
                parsed_pin = _parse_iso_date(item.pin_trade_date)
                if parsed_pin is not None and sorted_bars:
                    _, pin_rel = _relative_day_for_date(parsed_pin, sorted_bars)
                    item.pin_display_date = pin_rel
                else:
                    item.pin_display_date = item.relative_day
            else:
                item.pin_display_date = None
            item.pin_trade_date = None
            item.url = ""

    _mask_items(masked.announcements)
    _mask_items(masked.local_news)

    masked_lhb: list[dict[str, Any]] = []
    for rec in masked.lhb_records:
        item = dict(rec)
        item["ts_code"] = "【标的】"
        item["close"] = None
        if "name" in item and item["name"] is not None:
            item["name"] = redact_blind_text(str(item["name"]), stock_name, ts_code)
        if "reason" in item and item["reason"] is not None:
            item["reason"] = _mask_blind_dates(
                redact_blind_text(str(item["reason"]), stock_name, ts_code)
            )
        parsed_td = _parse_iso_date(item.get("trade_date"))
        if parsed_td is not None:
            _, rel = _relative_day_for_date(parsed_td, sorted_bars)
            item["trade_date"] = rel
        masked_lhb.append(item)
    masked.lhb_records = masked_lhb

    if masked.financial_summary is not None:
        masked.financial_summary = _mask_financial_summary(
            masked.financial_summary,
            stock_name=stock_name,
            ts_code=ts_code,
            sorted_bars=sorted_bars,
        )

    if scenario is not None:
        masked.campaign_card = {
            "title": scenario.blind_title,
            "body": scenario.blind_background,
        }
    elif masked.campaign_card is not None:
        masked.campaign_card = {
            k: _mask_blind_dates(redact_blind_text(str(v), stock_name, ts_code))
            for k, v in masked.campaign_card.items()
        }

    return masked


class HistoricalContextBuilder:
    """Assembles strictly leak-free (<= as_of_date) historical context for a drill."""

    def __init__(
        self,
        warehouse: DuckDBWarehouse,
        router: DataRouter,
        calendar: TradingCalendar,
        *,
        cninfo_timeout: float = 3.0,
    ) -> None:
        self.warehouse = warehouse
        self.router = router
        self.calendar = calendar
        self.cninfo_timeout = cninfo_timeout

    @staticmethod
    def _pub_date(item: NewsItem) -> date:
        dt = item.published_at
        if dt.tzinfo is not None:
            return dt.astimezone(SHANGHAI_TZ).date()
        return dt.date()

    def _to_drill_item(
        self,
        item: NewsItem,
        sorted_bars: list[date],
    ) -> DrillAnnouncementItem:
        pub_d = self._pub_date(item)
        pin_d, rel_day = _relative_day_for_date(pub_d, sorted_bars, self.calendar)
        url = item.content if item.content.startswith("http") else ""
        return DrillAnnouncementItem(
            news_id=item.news_id,
            title=item.title,
            source=item.source,
            display_date=pub_d.isoformat(),
            relative_day=rel_day,
            pin_trade_date=pin_d.isoformat() if pin_d is not None else None,
            pin_display_date=pin_d.isoformat() if pin_d is not None else None,
            url=url,
        )

    async def _load_announcements(
        self,
        canon: str,
        as_of_date: date,
        sorted_bars: list[date],
    ) -> tuple[list[DrillAnnouncementItem], str]:
        start_45d = as_of_date - timedelta(days=45)
        start_dt = datetime.combine(start_45d, time.min, tzinfo=SHANGHAI_TZ)
        end_dt = datetime.combine(as_of_date, time.max, tzinfo=SHANGHAI_TZ)

        cached = await self.warehouse.query_news_in_range(
            start_dt,
            end_dt,
            ts_code=canon,
            news_type="NOTICE",
            limit=30,
        )
        valid_cached = [
            item for item in cached
            if start_45d <= self._pub_date(item) <= as_of_date
        ]
        if valid_cached:
            return [self._to_drill_item(it, sorted_bars) for it in valid_cached[:15]], "ok"

        try:
            envelope = await asyncio.wait_for(
                self.router.fetch(
                    Capability.STOCK_ANNOUNCEMENTS,
                    "fetch_stock_announcements",
                    canon,
                    limit=15,
                    start_date=start_45d,
                    end_date=as_of_date,
                ),
                timeout=self.cninfo_timeout,
            )
            fetched = [
                item for item in (envelope.data or [])
                if start_45d <= self._pub_date(item) <= as_of_date
            ]
            if fetched:
                upsert_fn = getattr(self.warehouse, "upsert_news", None) or getattr(
                    self.warehouse, "upsert_news_items", None
                )
                if upsert_fn is not None:
                    await upsert_fn(fetched)
            return [self._to_drill_item(it, sorted_bars) for it in fetched[:15]], "ok"
        except Exception as exc:
            logger.debug("Historical announcements fetch failed for %s: %s", canon, exc)
            return [], _ANNOUNCEMENT_UNAVAILABLE_NOTE

    async def _load_index_snapshot(
        self,
        index_code: str,
        index_name: str,
        as_of_date: date,
    ) -> DrillIndexSnapshot:
        bars = await self.warehouse.query_daily_bars(
            index_code, end_date=as_of_date, limit=30
        )
        bars = sorted((b for b in bars if b.trade_date <= as_of_date), key=lambda b: b.trade_date)

        if len(bars) < 21:
            try:
                env = await asyncio.wait_for(
                    self.router.fetch(
                        Capability.DAILY_BAR,
                        "fetch_daily_bars",
                        index_code,
                        as_of_date - timedelta(days=90),
                        as_of_date,
                    ),
                    timeout=self.cninfo_timeout,
                )
                fetched = [
                    b for b in (env.data or [])
                    if isinstance(b, DailyBar) and b.trade_date <= as_of_date
                ]
                if fetched:
                    await self.warehouse.upsert_daily_bars(fetched)
                    re_queried = await self.warehouse.query_daily_bars(
                        index_code, end_date=as_of_date, limit=30
                    )
                    bars = sorted(
                        (b for b in (re_queried or fetched) if b.trade_date <= as_of_date),
                        key=lambda b: b.trade_date,
                    )[-30:]
            except Exception as exc:
                logger.debug("On-demand index bars fetch failed for %s: %s", index_code, exc)

        if len(bars) < 21:
            proxy_fn = getattr(self.warehouse, "query_market_index_proxy", None)
            if proxy_fn is not None:
                try:
                    proxy_rows = await proxy_fn(index_code, as_of_date, limit=25, min_stocks=20)
                except Exception:
                    proxy_rows = []
                if len(proxy_rows) >= 21:
                    levels: list[float] = [100.0]
                    for _, chg in proxy_rows:
                        levels.append(levels[-1] * (1.0 + chg / 100.0))
                    # levels[1:] aligns 1-to-1 with proxy_rows
                    series = levels[1:]
                    latest_level = series[-1]
                    change_1d = round(float(proxy_rows[-1][1]), 2)
                    change_20d = round((latest_level / series[-21] - 1.0) * 100.0, 2)
                    ma20 = sum(series[-20:]) / 20.0
                    above_ma20 = latest_level >= ma20 if ma20 > 0 else None
                    ma20_bias_pct = (
                        round((latest_level / ma20 - 1.0) * 100.0, 2) if ma20 > 0 else None
                    )
                    return DrillIndexSnapshot(
                        index_code=index_code,
                        name=f"{index_name}(等权估)",
                        change_1d=change_1d,
                        change_20d=change_20d,
                        above_ma20=above_ma20,
                        ma20_bias_pct=ma20_bias_pct,
                    )

        if not bars:
            return DrillIndexSnapshot(index_code=index_code, name=index_name)

        latest = bars[-1]
        if latest.change_pct != 0.0 or len(bars) < 2:
            change_1d = round(float(latest.change_pct), 2)
        elif bars[-2].close > 0:
            change_1d = round((latest.close / bars[-2].close - 1.0) * 100.0, 2)
        else:
            change_1d = None

        change_20d: Optional[float] = None
        if len(bars) >= 21 and bars[-21].close > 0:
            change_20d = round((latest.close / bars[-21].close - 1.0) * 100.0, 2)

        above_ma20: Optional[bool] = None
        ma20_bias_pct: Optional[float] = None
        if len(bars) >= 20:
            ma20 = sum(b.close for b in bars[-20:]) / 20.0
            if ma20 > 0:
                above_ma20 = latest.close >= ma20
                ma20_bias_pct = round((latest.close / ma20 - 1.0) * 100.0, 2)

        return DrillIndexSnapshot(
            index_code=index_code,
            name=index_name,
            change_1d=change_1d,
            change_20d=change_20d,
            above_ma20=above_ma20,
            ma20_bias_pct=ma20_bias_pct,
        )

    async def build(
        self,
        ts_code: str,
        stock_name: str,  # kept in signature for caller symmetry / future logging
        as_of_date: date,
        bar_dates: list[date],
        *,
        scenario: Optional[ClassicScenarioSpec] = None,
    ) -> DrillContextPack:
        canon = normalize_ts_code(ts_code)
        sorted_bars = sorted(d for d in bar_dates if d <= as_of_date)

        # 1. Announcements [as_of_date - 45d, as_of_date]
        announcements, announcements_status = await self._load_announcements(
            canon, as_of_date, sorted_bars
        )

        # 2. Market breadth on as_of_date
        breadth_raw = await self.warehouse.get_market_day_breadth(as_of_date)
        market_breadth = DrillMarketBreadth(**breadth_raw)

        # 3. Major indices (000001.SH, 399006.SZ)
        indices = await asyncio.gather(
            *(self._load_index_snapshot(code, name, as_of_date) for code, name in _MAJOR_INDICES)
        )

        # 4. LHB & Financials & Local News (all strictly <= as_of_date)
        lhb_start = as_of_date - timedelta(days=15)
        raw_lhb = await self.warehouse.query_lhb_in_range(canon, lhb_start, as_of_date)
        lhb_records: list[dict[str, Any]] = []
        for rec in raw_lhb:
            td = _parse_iso_date(rec.get("trade_date"))
            if td is not None and lhb_start <= td <= as_of_date:
                lhb_records.append(rec)

        financial_summary = await self.warehouse.query_latest_financial_before(canon, as_of_date)

        news_start_date = as_of_date - timedelta(days=10)
        news_start_dt = datetime.combine(news_start_date, time.min, tzinfo=SHANGHAI_TZ)
        news_end_dt = datetime.combine(as_of_date, time.max, tzinfo=SHANGHAI_TZ)
        raw_news = await self.warehouse.query_news_in_range(
            news_start_dt, news_end_dt, ts_code=canon, limit=20
        )
        local_news = [
            self._to_drill_item(item, sorted_bars)
            for item in raw_news
            if item.news_type != "NOTICE" and news_start_date <= self._pub_date(item) <= as_of_date
        ]

        # 5. Campaign card (raw unmasked copy; mask_context_for_blind swaps to blind copy)
        campaign_card = (
            {"title": scenario.revealed_title, "body": scenario.revealed_background}
            if scenario is not None
            else None
        )

        return DrillContextPack(
            market_breadth=market_breadth,
            indices=list(indices),
            announcements=announcements,
            announcements_status=announcements_status,
            lhb_records=lhb_records,
            financial_summary=financial_summary,
            local_news=local_news,
            campaign_card=campaign_card,
        )
