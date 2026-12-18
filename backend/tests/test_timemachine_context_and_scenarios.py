from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import (
    Capability,
    DailyBar,
    DragonTigerRecord,
    NewsItem,
    Stock,
    StockFinancialReport,
)
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.cninfo import CninfoProvider
from app.providers.router import DataRouter
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.timemachine.classic_scenarios import (
    CLASSIC_SCENARIOS,
    get_scenario,
    list_public_scenarios,
)
from app.timemachine.context_builder import (
    HistoricalContextBuilder,
    mask_context_for_blind,
    redact_blind_text,
)
from app.timemachine.models import DrillContextPack


def _make_trading_days(start: date, count: int) -> list[date]:
    cal = TradingCalendar()
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cal.is_trading_day(cur):
            days.append(cur)
        cur += timedelta(days=1)
    return days


class _MockAnnouncementsAndBarsProvider(BaseDataProvider):
    provider_id = "mock_cninfo_and_bars"
    display_name = "Mock"
    description = "Mock provider"
    capabilities = {Capability.STOCK_ANNOUNCEMENTS, Capability.DAILY_BAR}

    def __init__(
        self,
        *,
        announcements: Optional[list[NewsItem]] = None,
        bars_by_code: Optional[dict[str, list[DailyBar]]] = None,
        fail_announcements: Optional[Exception] = None,
        fail_bars: Optional[Exception] = None,
        sleep_seconds: float = 0.0,
    ) -> None:
        self._announcements = announcements or []
        self._bars_by_code = bars_by_code or {}
        self._fail_announcements = fail_announcements
        self._fail_bars = fail_bars
        self._sleep_seconds = sleep_seconds
        self.announcement_calls: list[dict[str, Any]] = []

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        return ProviderProbeResult(capability=capability, ok=True, latency_ms=1, message="ok")

    async def fetch_stock_announcements(
        self,
        ts_code: str,
        limit: int = 20,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> list[NewsItem]:
        self.announcement_calls.append(
            {
                "ts_code": ts_code,
                "limit": limit,
                "start_date": start_date,
                "end_date": end_date,
            }
        )
        if self._sleep_seconds > 0:
            await asyncio.sleep(self._sleep_seconds)
        if self._fail_announcements is not None:
            raise self._fail_announcements
        return list(self._announcements)

    async def fetch_daily_bars(
        self, ts_code: str, start_date: date, end_date: date
    ) -> list[DailyBar]:
        if self._sleep_seconds > 0:
            await asyncio.sleep(self._sleep_seconds)
        if self._fail_bars is not None:
            raise self._fail_bars
        return list(self._bars_by_code.get(ts_code, []))


def test_classic_scenarios_public_list_has_zero_spoilers() -> None:
    assert len(CLASSIC_SCENARIOS) == 8
    cal = TradingCalendar()
    for spec in CLASSIC_SCENARIOS:
        assert cal.is_trading_day(spec.as_of_date)
        assert spec.window_size in (15, 20, 30, 45)
        assert get_scenario(spec.scenario_id) is spec

    assert get_scenario("nonexistent_scenario_id") is None

    completed = {CLASSIC_SCENARIOS[0].scenario_id}
    public_list = list_public_scenarios(completed_ids=completed)
    assert len(public_list) == 8
    assert public_list[0].completed is True
    assert all(not item.completed for item in public_list[1:])

    payload_json = json.dumps([item.model_dump(mode="json") for item in public_list], ensure_ascii=False)

    # Zero 6-digit stock codes, zero exchange suffixes, zero 202x years, zero real stock names
    assert re.search(r"(?<!\d)\d{6}(?!\d)", payload_json) is None
    assert re.search(r"\.(SH|SZ|BJ)\b", payload_json, re.IGNORECASE) is None
    assert re.search(r"202\d", payload_json) is None

    known_names = {spec.stock_name for spec in CLASSIC_SCENARIOS} | {
        "中际旭创",
        "东方财富",
        "北方华创",
        "贵州茅台",
        "宁德时代",
        "比亚迪",
        "工业富联",
        "中兴通讯",
    }
    for name in known_names:
        assert name not in payload_json


@pytest.mark.asyncio
async def test_context_builder_redacts_stock_name_and_blocks_future_items(tmp_path: Path) -> None:
    # Verify redact_blind_text directly across ST / *ST / whitespace / code variants
    assert redact_blind_text("*ST 中际旭创(300308)发布回购公告", "中际旭创", "300308.SZ") == "【标的】发布回购公告"
    assert redact_blind_text("ST中 际 旭 创（300308.sz）异动", "*ST中际旭创", "300308.SZ") == "【标的】异动"

    cal = TradingCalendar()
    warehouse = DuckDBWarehouse(tmp_path / "duck.db", calendar=cal)
    warehouse.init_schema()
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()

    # Bar dates: 20 trading days ending on Wed 2023-05-10 (T0)
    bar_dates = _make_trading_days(date(2023, 4, 13), 20)
    as_of_date = bar_dates[-1]
    assert as_of_date == date(2023, 5, 10)  # Verify concrete T0

    # Ensure Saturday 2023-05-06 is between Fri 2023-05-05 and Mon 2023-05-08
    expected_mon_pin = date(2023, 5, 8)
    assert expected_mon_pin in bar_dates

    await warehouse.upsert_stocks(
        [
            Stock(
                ts_code="300308.SZ",
                symbol="300308",
                name="中际旭创",
                exchange="SZ",
                board="CHINEXT",
                industry="通信设备",
            ),
            Stock(
                ts_code="000001.SH",
                symbol="000001",
                name="上证指数",
                exchange="SH",
                board="MAIN",
            ),
        ]
    )

    # Seed 22 index bars for 000001.SH (up to as_of_date + 1 to test strict <= as_of_date filtering)
    idx_dates = _make_trading_days(date(2023, 4, 4), 23)
    sh_bars = [
        DailyBar(
            ts_code="000001.SH",
            trade_date=d,
            open=3200.0 + i,
            high=3210.0 + i,
            low=3190.0 + i,
            close=3200.0 + i * 2.0,
            pre_close=3200.0 + (i - 1) * 2.0,
            change_pct=0.5,
            volume=1_000_000.0,
        )
        for i, d in enumerate(idx_dates)
    ]
    await warehouse.upsert_daily_bars(sh_bars)

    # Seed stock breadth bar on T0 (2023-05-10)
    await warehouse.upsert_daily_bars(
        [
            DailyBar(
                ts_code="300308.SZ",
                trade_date=as_of_date,
                open=90.0,
                high=95.0,
                low=89.0,
                close=94.0,
                pre_close=88.0,
                change_pct=6.82,
                volume=500_000.0,
            )
        ]
    )

    # Seed local news (one on T-1, one future on as_of_date + 1)
    await warehouse.upsert_news(
        [
            NewsItem(
                news_id="local_valid",
                news_type="FLASH",
                source="财联社",
                published_at=datetime(2023, 5, 9, 14, 0, tzinfo=SHANGHAI_TZ),
                title="中际旭创(300308.SZ)获光模块大单",
                content="https://www.cls.cn/detail/12345",
                related_codes=["300308.SZ"],
            ),
            NewsItem(
                news_id="local_future",
                news_type="FLASH",
                source="财联社",
                published_at=datetime(2023, 5, 11, 9, 30, tzinfo=SHANGHAI_TZ),
                title="FUTURE_NEWS_LEAK 中际旭创",
                content="",
                related_codes=["300308.SZ"],
            ),
        ]
    )

    # Seed LHB records (one within window, one future on as_of_date + 1)
    await warehouse.upsert_dragon_tiger(
        [
            DragonTigerRecord(
                ts_code="300308.SZ",
                trade_date=date(2023, 5, 9),
                name="*ST 中际旭创",
                close=88.0,
                change_pct=12.5,
                reason="日涨幅达到15%的前5只证券",
                net_buy=12000.0,
            ),
            DragonTigerRecord(
                ts_code="300308.SZ",
                trade_date=date(2023, 5, 11),
                name="中际旭创",
                close=102.0,
                change_pct=9.0,
                reason="FUTURE_LHB_LEAK",
                net_buy=50000.0,
            ),
        ]
    )

    # Seed financial report disclosed before T0
    await warehouse.upsert_financial_report(
        StockFinancialReport(
            ts_code="300308.SZ",
            report_period="2023Q1",
            announcement_date=date(2023, 4, 25),
            revenue=18.38,
            revenue_yoy=2.3,
            net_profit=2.50,
            net_profit_yoy=15.0,
            guidance_summary="中际旭创 300308.SZ 算力需求提升",
        )
    )

    # Announcements from mocked Cninfo provider:
    # 1) Future announcement (as_of_date + 1) -> MUST BE BLOCKED
    # 2) Weekend announcement (2023-05-06 Saturday) -> MUST align to Mon 2023-05-08 (<= T0)
    # 3) T0 announcement (2023-05-10) -> MUST pin to T0
    provider = _MockAnnouncementsAndBarsProvider(
        announcements=[
            NewsItem(
                news_id="ann_future",
                news_type="NOTICE",
                source="巨潮资讯",
                published_at=datetime(2023, 5, 11, 8, 0, tzinfo=SHANGHAI_TZ),
                title="FUTURE_ANN_LEAK 中际旭创",
                content="https://static.cninfo.com.cn/finalpage/2023-05-11/future.PDF",
                related_codes=["300308.SZ"],
            ),
            NewsItem(
                news_id="ann_weekend",
                news_type="NOTICE",
                source="巨潮资讯",
                published_at=datetime(2023, 5, 6, 10, 0, tzinfo=SHANGHAI_TZ),
                title="*ST 中际旭创(300308)：关于股份回购进展的公告",
                content="https://static.cninfo.com.cn/finalpage/2023-05-06/1216000001.PDF",
                related_codes=["300308.SZ"],
            ),
            NewsItem(
                news_id="ann_t0",
                news_type="NOTICE",
                source="巨潮资讯",
                published_at=datetime(2023, 5, 10, 18, 0, tzinfo=SHANGHAI_TZ),
                title="中际旭创 300308.SZ：2023年半年度业绩预告(2023年5月10日)",
                content="https://static.cninfo.com.cn/finalpage/2023-05-10/1216000002.PDF",
                related_codes=["300308.SZ"],
            ),
        ],
        bars_by_code={
            "399006.SZ": [
                DailyBar(
                    ts_code="399006.SZ",
                    trade_date=d,
                    open=2200.0,
                    high=2220.0,
                    low=2180.0,
                    close=2200.0 + i,
                    pre_close=2200.0,
                    change_pct=0.2,
                    volume=500_000.0,
                )
                for i, d in enumerate(idx_dates)
            ]
        },
    )
    router = DataRouter({"cninfo": provider, "baostock": provider}, sqlite)
    builder = HistoricalContextBuilder(warehouse, router, cal, cninfo_timeout=2.0)

    spec = CLASSIC_SCENARIOS[0]
    raw_pack = await builder.build("300308.SZ", "中际旭创", as_of_date, bar_dates, scenario=spec)

    assert raw_pack.announcements_status == "ok"
    ann_ids = {a.news_id for a in raw_pack.announcements}
    assert "ann_future" not in ann_ids
    assert ann_ids == {"ann_weekend", "ann_t0"}

    by_id = {a.news_id: a for a in raw_pack.announcements}
    assert by_id["ann_weekend"].pin_trade_date == expected_mon_pin.isoformat()
    assert by_id["ann_weekend"].relative_day == "T-2"
    assert by_id["ann_t0"].pin_trade_date == as_of_date.isoformat()
    assert by_id["ann_t0"].relative_day == "T0"
    assert by_id["ann_t0"].url.startswith("https://static.cninfo.com.cn/")
    assert "中际旭创" in by_id["ann_t0"].title
    assert "2023年5月10日" in by_id["ann_t0"].title

    # Future local_news and LHB excluded
    assert [n.news_id for n in raw_pack.local_news] == ["local_valid"]
    assert len(raw_pack.lhb_records) == 1
    assert raw_pack.lhb_records[0]["trade_date"] == "2023-05-09"
    assert raw_pack.campaign_card == {"title": spec.revealed_title, "body": spec.revealed_background}

    # Indices strictly <= as_of_date (22 bars from 2023-04-04..2023-05-10, not 2023-05-11)
    sh_idx = next(idx for idx in raw_pack.indices if idx.index_code == "000001.SH")
    assert sh_idx.change_20d is not None
    assert sh_idx.above_ma20 is True

    # Mask for blind mode
    masked = mask_context_for_blind(
        raw_pack,
        stock_name="中际旭创",
        ts_code="300308.SZ",
        bar_dates=bar_dates,
        scenario=spec,
    )
    assert masked.campaign_card == {"title": spec.blind_title, "body": spec.blind_background}

    for item in masked.announcements + masked.local_news:
        assert "中际旭创" not in item.title
        assert "300308" not in item.title
        assert "【标的】" in item.title
        assert item.url == ""
        assert item.pin_trade_date is None
        assert item.display_date == item.relative_day
        assert re.match(r"^T(-\d+|0)$", item.display_date)
        if item.pin_display_date is not None:
            assert re.match(r"^T(-\d+|0)$", item.pin_display_date)

    # LHB masked in blind mode (close nulled so price doesn't spoil high-priced stocks)
    assert len(masked.lhb_records) == 1
    assert masked.lhb_records[0]["trade_date"] == "T-1"
    assert masked.lhb_records[0]["name"] == "【标的】"
    assert masked.lhb_records[0]["close"] is None
    assert "300308" not in json.dumps(masked.lhb_records, ensure_ascii=False)

    # Explicit title date/year masking verification (requested pattern)
    dated_pack = DrillContextPack(
        announcements=[
            by_id["ann_t0"].model_copy(
                update={"title": "中际旭创2024年半年度业绩预告(2024年7月15日)"}
            )
        ]
    )
    masked_dated = mask_context_for_blind(
        dated_pack,
        stock_name="中际旭创",
        ts_code="300308.SZ",
        bar_dates=bar_dates,
    )
    masked_dated_title = masked_dated.announcements[0].title
    assert "中际旭创" not in masked_dated_title
    assert "2024" not in masked_dated_title
    assert "7月15日" not in masked_dated_title
    assert "【标的】" in masked_dated_title
    assert "【某年】" in masked_dated_title and "【某日】" in masked_dated_title

    # Entire masked payload must have zero stock name / code / year leaks
    masked_json = json.dumps(masked.model_dump(mode="json"), ensure_ascii=False)
    assert "中际旭创" not in masked_json
    assert "300308" not in masked_json
    assert "2023" not in masked_json
    assert "5月10日" not in masked_json

    # Raw pack must remain unmutated (deep copy check)
    assert raw_pack.announcements[0].url != ""


@pytest.mark.asyncio
async def test_context_builder_degrades_gracefully_when_cninfo_fails(tmp_path: Path) -> None:
    cal = TradingCalendar()
    warehouse = DuckDBWarehouse(tmp_path / "duck.db", calendar=cal)
    warehouse.init_schema()
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()

    bar_dates = _make_trading_days(date(2024, 2, 1), 20)
    as_of_date = bar_dates[-1]

    provider = _MockAnnouncementsAndBarsProvider(
        fail_announcements=TimeoutError("cninfo timeout"),
        fail_bars=TimeoutError("index bars timeout"),
    )
    router = DataRouter({"cninfo": provider, "baostock": provider}, sqlite)
    builder = HistoricalContextBuilder(warehouse, router, cal, cninfo_timeout=0.5)

    pack = await builder.build("600519.SH", "贵州茅台", as_of_date, bar_dates)
    assert isinstance(pack, DrillContextPack)
    assert pack.announcements == []
    assert pack.announcements_status == "历史公告暂不可用，不影响 K 线与大盘复盘"
    assert len(pack.indices) == 2
    assert all(idx.change_1d is None and idx.change_20d is None for idx in pack.indices)


@pytest.mark.asyncio
@respx.mock
async def test_cninfo_provider_passes_custom_sedate_and_preserves_default() -> None:
    respx.get("https://www.cninfo.com.cn/new/data/szse_stock.json").mock(
        return_value=httpx.Response(
            200,
            json={"stockList": [{"code": "300308", "orgId": "9900023001"}]},
        )
    )
    captured_sedates: list[str] = []

    def _handle_query(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode("utf-8"))
        sedate = form.get("seDate", [""])[0]
        captured_sedates.append(sedate)
        return httpx.Response(
            200,
            json={
                "announcements": [
                    {
                        "secCode": "300308",
                        "announcementId": "1001",
                        "announcementTime": int(datetime(2023, 5, 8, 12, 0, tzinfo=SHANGHAI_TZ).timestamp() * 1000),
                        "announcementTitle": "<em>中际旭创</em>：历史公告",
                        "adjunctUrl": "finalpage/2023-05-08/1001.PDF",
                    },
                    {
                        "secCode": "300308",
                        "announcementId": "1002",
                        "announcementTime": int(datetime(2023, 5, 15, 12, 0, tzinfo=SHANGHAI_TZ).timestamp() * 1000),
                        "announcementTitle": "超出截止日期公告",
                        "adjunctUrl": "finalpage/2023-05-15/1002.PDF",
                    },
                ]
            },
        )

    respx.post("https://www.cninfo.com.cn/new/hisAnnouncement/query").mock(side_effect=_handle_query)

    provider = CninfoProvider()
    try:
        # 1. Custom date range
        custom_items = await provider.fetch_stock_announcements(
            "300308.SZ",
            limit=10,
            start_date=date(2023, 3, 25),
            end_date=date(2023, 5, 10),
        )
        assert captured_sedates[-1] == "2023-03-25~2023-05-10"
        assert [item.news_id for item in custom_items] == ["cninfo_1001"]

        # 2. Default omitted range -> today - 180d ~ today
        await provider.fetch_stock_announcements("300308.SZ", limit=10)
        today = datetime.now(SHANGHAI_TZ).date()
        expected_default = f"{(today - timedelta(days=180)).isoformat()}~{today.isoformat()}"
        assert captured_sedates[-1] == expected_default
    finally:
        await provider.aclose()


@pytest.mark.asyncio
async def test_context_builder_falls_back_to_local_equal_weight_index_proxy(tmp_path: Path) -> None:
    cal = TradingCalendar()
    warehouse = DuckDBWarehouse(tmp_path / "duck_proxy.db", calendar=cal)
    warehouse.init_schema()
    sqlite = SQLiteStore(tmp_path / "app_proxy.db", SecretBox("sec"))
    await sqlite.init_db()

    days = _make_trading_days(date(2024, 3, 1), 25)
    as_of_date = days[-1]

    # Seed 22 SH stocks + 22 ChiNext stocks with +0.5% daily returns (zero index bars for 000001.SH / 399006.SZ)
    stocks = [
        Stock(ts_code=f"600{i:03d}.SH", symbol=f"600{i:03d}", name=f"沪股{i}", exchange="SH", board="MAIN")
        for i in range(1, 23)
    ] + [
        Stock(ts_code=f"300{i:03d}.SZ", symbol=f"300{i:03d}", name=f"创股{i}", exchange="SZ", board="CHINEXT")
        for i in range(1, 23)
    ]
    await warehouse.upsert_stocks(stocks)

    bars: list[DailyBar] = []
    for st in stocks:
        price = 10.0
        for d in days:
            nxt = round(price * 1.005, 4)
            bars.append(
                DailyBar(
                    ts_code=st.ts_code,
                    trade_date=d,
                    open=price,
                    high=nxt,
                    low=price,
                    close=nxt,
                    pre_close=price,
                    change_pct=0.5,
                    volume=100_000.0,
                )
            )
            price = nxt
    await warehouse.upsert_daily_bars(bars)

    failing_prov = _MockAnnouncementsAndBarsProvider(
        fail_announcements=RuntimeError("offline"),
        fail_bars=RuntimeError("offline"),
    )
    router = DataRouter({failing_prov.provider_id: failing_prov}, sqlite)
    builder = HistoricalContextBuilder(warehouse, router, cal, cninfo_timeout=1.0)
    try:
        pack = await builder.build("600001.SH", "沪股1", as_of_date, days)
        assert len(pack.indices) == 2
        for idx in pack.indices:
            assert "等权估" in idx.name
            assert idx.change_1d == pytest.approx(0.5, abs=0.05)
            assert idx.change_20d is not None and idx.change_20d > 9.0
            assert idx.above_ma20 is True
    finally:
        warehouse.close()
        await sqlite.close()

