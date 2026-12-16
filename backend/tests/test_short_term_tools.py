from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.ai.context_manager import ContextManager
from app.ai.llm_gateway import LlmCompletionResult, LlmUsage
from app.ai.presets import PRESET_AGENTS
from app.ai.prompt_builder import PromptBuilder
from app.ai.runner import AgentRunner
from app.ai.tools.base import BaseToolProvider, ToolRegistry, ToolResult, ToolSpec
from app.ai.tools.builtin_provider import BUILTIN_TOOL_NAMES, BuiltinResearchToolProvider
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import (
    Capability,
    DailyBar,
    DailyValuationSnapshot,
    DataEnvelope,
    DragonTigerRecord,
    DragonTigerSeat,
    IntradayPoint,
    LimitUpItem,
    NewsItem,
    RealtimeQuote,
    Stock,
    StockFinancialReport,
)
from app.market.aggregator import MarketAggregator
from app.market.lhb_service import LhbService
from app.market.watchlist_service import WatchlistService
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.router import DataRouter
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.ws.hub import WebSocketHub


def _trading_days_ending(end_day: date, count: int) -> list[date]:
    cal = TradingCalendar()
    days: list[date] = []
    cur = end_day
    while len(days) < count:
        if cal.is_trading_day(cur):
            days.append(cur)
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _make_bar(
    ts_code: str,
    trade_date: date,
    close: float,
    pre_close: float,
    *,
    high: float | None = None,
    low: float | None = None,
    volume: float = 2_000_000.0,
    amount: float | None = None,
) -> DailyBar:
    hi = high if high is not None else round(close * 1.015, 2)
    lo = low if low is not None else round(close * 0.985, 2)
    op = round((close + pre_close) / 2.0, 2)
    pct = round((close - pre_close) / pre_close * 100.0, 2) if pre_close > 0 else 0.0
    return DailyBar(
        ts_code=ts_code,
        trade_date=trade_date,
        open=op,
        high=hi,
        low=lo,
        close=close,
        pre_close=pre_close,
        change_pct=pct,
        volume=volume,
        amount=amount if amount is not None else round(close * volume, 2),
    )


def _build_vcp_bars(ts_code: str, days: list[date]) -> list[DailyBar]:
    total = len(days)
    base_len = total - 60
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    vols: list[float] = []

    for i in range(base_len):
        c = 50.0 + (50.0 * i) / max(1, base_len - 1)
        closes.append(round(c, 2))
        highs.append(round(c * 1.01, 2))
        lows.append(round(c * 0.99, 2))
        vols.append(3_000_000.0)

    leg1 = [100.0 - (16.0 * k / 10.0) for k in range(11)] + [84.0 + (15.0 * k / 10.0) for k in range(1, 12)]
    leg2 = [99.0 - (9.0 * k / 9.0) for k in range(1, 10)] + [90.0 + (8.5 * k / 10.0) for k in range(1, 12)]
    leg3 = [98.5 - (4.0 * k / 7.0) for k in range(1, 8)] + [94.5 + (4.7 * k / 10.0) for k in range(1, 12)]
    vcp_closes = leg1 + leg2 + leg3
    for idx, c in enumerate(vcp_closes):
        closes.append(round(c, 2))
        if idx == 0:
            highs.append(100.0)
            lows.append(99.0)
        elif idx == 10:
            highs.append(85.0)
            lows.append(84.0)
        elif idx == 21:
            highs.append(99.0)
            lows.append(97.8)
        elif idx == 30:
            highs.append(91.0)
            lows.append(90.0)
        elif idx == 41:
            highs.append(98.5)
            lows.append(97.5)
        elif idx == 48:
            highs.append(95.2)
            lows.append(94.5)
        else:
            highs.append(round(c * 1.005, 2))
            lows.append(round(c * 0.995, 2))
        vols.append(1_200_000.0 if idx >= 55 else 3_000_000.0)

    bars: list[DailyBar] = []
    for i, d in enumerate(days):
        pc = closes[i - 1] if i > 0 else round(closes[0] * 0.99, 2)
        bars.append(_make_bar(ts_code, d, closes[i], pc, high=highs[i], low=lows[i], volume=vols[i]))
    return bars


def _build_trend_bars(ts_code: str, days: list[date], *, start_px: float, slope: float, volume: float) -> list[DailyBar]:
    bars: list[DailyBar] = []
    prev = start_px
    for i, d in enumerate(days):
        close = round(max(5.0, start_px + i * slope), 2)
        bars.append(_make_bar(ts_code, d, close, prev, volume=volume))
        prev = close
    return bars


@pytest.mark.asyncio
async def test_all_7_new_tools_happy_path_and_lexicographical_25(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("tools-25-secret"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()

    cal = TradingCalendar()
    today = datetime.now(SHANGHAI_TZ).date()
    days = _trading_days_ending(cal.previous_trading_day(today), 260)
    latest_bar_day = days[-1]

    class _FakeMarketProvider(BaseDataProvider):
        provider_id = "tencent"
        display_name = "Tencent Mock"
        capabilities = {Capability.REALTIME_QUOTE, Capability.INTRADAY_MINUTE, Capability.STOCK_NEWS}

        def __init__(self) -> None:
            self.quote_calls = 0

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=2)

        async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
            self.quote_calls += 1
            q_dt = datetime(today.year, today.month, today.day, 10, 30, tzinfo=SHANGHAI_TZ)
            price_map = {
                "300308.SZ": (101.2, 5.2, 6.4, 2.1, 25e8),
                "002281.SZ": (88.5, 2.4, 3.1, 1.3, 40e8),
                "300502.SZ": (72.0, 3.8, 4.5, 1.6, 15e8),
                "000063.SZ": (31.2, 0.4, 1.1, 0.9, 12e8),
                "600498.SH": (18.4, -2.1, 1.4, 0.8, 6e8),
            }
            out: list[RealtimeQuote] = []
            for code in ts_codes:
                px, pct, tr, vr, amt = price_map.get(code, (20.0, 0.5, 1.0, 1.0, 5e8))
                out.append(
                    RealtimeQuote(
                        ts_code=code,
                        name=code,
                        trade_time=q_dt,
                        price=px,
                        pre_close=round(px / (1.0 + pct / 100.0), 2),
                        open=round(px * 0.99, 2),
                        high=round(px * 1.01, 2),
                        low=round(px * 0.985, 2),
                        change_pct=pct,
                        volume=round(amt / max(px, 1.0), 2),
                        amount=amt,
                        turnover_rate=tr,
                        volume_ratio=vr,
                        limit_up_price=round(px * 1.2, 2),
                        limit_down_price=round(px * 0.8, 2),
                    )
                )
            return out

        async def fetch_intraday_minutes(self, ts_code: str) -> list[IntradayPoint]:
            return [IntradayPoint(time="09:35", price=99.8, volume=1000, amount=1e5)]

        async def fetch_stock_news(self, ts_code: str, limit: int = 20) -> list[NewsItem]:
            return [
                NewsItem(
                    news_id=f"mock_flash_{ts_code}",
                    news_type="FLASH",
                    source="财联社",
                    published_at=datetime(today.year, today.month, today.day, 9, 0, tzinfo=SHANGHAI_TZ) - timedelta(days=1),
                    title="800G光模块需求持续景气",
                    content="订单排产饱满",
                    related_codes=[ts_code],
                )
            ]

    prov = _FakeMarketProvider()
    router = DataRouter({"tencent": prov}, sqlite)
    agg = MarketAggregator(router, wh, cal, sqlite=sqlite)
    lhb = LhbService(router, wh, sqlite, cal)
    wl = WatchlistService(sqlite, router, wh)

    try:
        # 5 stocks in same industry "通信设备"
        await wh.upsert_stocks([
            Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="通信设备", concepts=["算力CPO"], total_mv=1824e8, circ_mv=1700e8, pe_ttm=34.2, pb=5.1),
            Stock(ts_code="002281.SZ", symbol="002281", name="光迅科技", exchange="SZ", board="MAIN", industry="通信设备", concepts=["算力CPO"], total_mv=2600e8, circ_mv=2400e8, pe_ttm=41.0, pb=4.8),
            Stock(ts_code="300502.SZ", symbol="300502", name="新易盛", exchange="SZ", board="CHINEXT", industry="通信设备", concepts=["算力CPO"], total_mv=1100e8, circ_mv=1000e8, pe_ttm=38.0, pb=6.0),
            Stock(ts_code="000063.SZ", symbol="000063", name="中兴通讯", exchange="SZ", board="MAIN", industry="通信设备", concepts=["5G"], total_mv=1500e8, circ_mv=1400e8, pe_ttm=18.0, pb=2.2),
            Stock(ts_code="600498.SH", symbol="600498", name="烽火通信", exchange="SH", board="MAIN", industry="通信设备", concepts=["光通信"], total_mv=300e8, circ_mv=280e8, pe_ttm=28.0, pb=2.5),
        ])

        all_bars: list[DailyBar] = []
        all_bars.extend(_build_vcp_bars("300308.SZ", days))  # Leader + Stage-2 + VCP
        all_bars.extend(_build_trend_bars("002281.SZ", days, start_px=45.0, slope=0.16, volume=8_000_000.0))  # Core (highest amount)
        all_bars.extend(_build_trend_bars("300502.SZ", days, start_px=35.0, slope=0.14, volume=4_000_000.0))
        all_bars.extend(_build_trend_bars("000063.SZ", days, start_px=30.0, slope=0.01, volume=5_000_000.0))
        all_bars.extend(_build_trend_bars("600498.SH", days, start_px=32.0, slope=-0.05, volume=7_000_000.0))

        # Ensure 300308 has highest 5d/60d gain among the 5 so leader rank is unambiguous
        d0, d1, d2 = days[-3], days[-2], days[-1]
        all_bars = [
            b for b in all_bars
            if not (b.ts_code in ("300308.SZ", "002281.SZ", "300502.SZ", "000063.SZ", "600498.SH") and b.trade_date in (d1, d2))
        ]
        all_bars.extend([
            _make_bar("300308.SZ", d1, 102.0, 96.0, high=102.5, low=95.5, volume=1_200_000.0),
            _make_bar("300308.SZ", d2, 118.0, 102.0, high=118.5, low=101.5, volume=1_200_000.0),  # +15.69%
            _make_bar("002281.SZ", d1, 86.0, 84.0, volume=8_000_000.0),
            _make_bar("002281.SZ", d2, 87.5, 86.0, volume=8_000_000.0),
            _make_bar("300502.SZ", d1, 71.0, 69.0, volume=4_000_000.0),
            _make_bar("300502.SZ", d2, 72.5, 71.0, volume=4_000_000.0),
            _make_bar("000063.SZ", d1, 31.0, 31.2, volume=5_000_000.0),
            _make_bar("000063.SZ", d2, 31.1, 31.0, volume=5_000_000.0),
            _make_bar("600498.SH", d1, 19.8, 20.5, volume=7_000_000.0),
            _make_bar("600498.SH", d2, 18.6, 19.8, volume=7_000_000.0),
        ])
        await wh.upsert_daily_bars(all_bars)

        await wh.upsert_valuation_snapshots([
            DailyValuationSnapshot(ts_code="300308.SZ", trade_date=latest_bar_day - timedelta(days=400), pe_ttm=55.0, pb=7.5, total_mv=2000e8, circ_mv=1850e8),
            DailyValuationSnapshot(ts_code="300308.SZ", trade_date=latest_bar_day - timedelta(days=200), pe_ttm=25.0, pb=3.5, total_mv=1600e8, circ_mv=1500e8),
            DailyValuationSnapshot(ts_code="300308.SZ", trade_date=latest_bar_day - timedelta(days=90), pe_ttm=42.0, pb=6.0, total_mv=1900e8, circ_mv=1750e8),
            DailyValuationSnapshot(ts_code="300308.SZ", trade_date=latest_bar_day, pe_ttm=34.2, pb=5.1, total_mv=1824e8, circ_mv=1700e8),
        ])
        await wh.upsert_financial_report(
            StockFinancialReport(
                ts_code="300308.SZ",
                report_period="2026-09-30",
                announcement_date=latest_bar_day - timedelta(days=20),
                revenue=189.4e8,
                revenue_yoy=114.2,
                net_profit=39.8e8,
                net_profit_yoy=142.6,
                deducted_net_profit=38.5e8,
                gross_margin=33.4,
                net_margin=21.0,
                roe=24.6,
                ocf_to_net_profit=1.12,
                debt_ratio=36.5,
            )
        )
        await wh.upsert_limit_ups([
            LimitUpItem(ts_code="300308.SZ", name="中际旭创", trade_date=d0, date_basis="upstream", price=96.0, change_pct=20.0, consecutive_days=1, status="SEALED"),
            LimitUpItem(ts_code="600498.SH", name="烽火通信", trade_date=d0, date_basis="upstream", price=20.5, change_pct=10.0, consecutive_days=1, status="SEALED"),
            LimitUpItem(ts_code="300308.SZ", name="中际旭创", trade_date=d1, date_basis="upstream", price=102.0, change_pct=20.0, consecutive_days=2, status="SEALED"),
            LimitUpItem(ts_code="300502.SZ", name="新易盛", trade_date=d1, date_basis="upstream", price=71.0, change_pct=20.0, consecutive_days=1, status="SEALED"),
            LimitUpItem(ts_code="300308.SZ", name="中际旭创", trade_date=d2, date_basis="upstream", price=118.0, change_pct=15.69, consecutive_days=3, status="SEALED"),
            LimitUpItem(ts_code="000063.SZ", name="中兴通讯", trade_date=d2, date_basis="upstream", price=31.1, change_pct=10.0, consecutive_days=1, status="SEALED"),
        ], source="test")
        await wh.upsert_dragon_tiger([
            DragonTigerRecord(
                ts_code="300308.SZ",
                name="中际旭创",
                trade_date=d1,
                close=102.0,
                change_pct=6.25,
                reason="日涨幅偏离值达7%",
                buy_total=4.2e8,
                sell_total=1.8e8,
                net_buy=2.4e8,
                inst_net_buy=1.5e8,
                seats=[DragonTigerSeat(direction="BUY", seat_name="机构专用", seat_tag="机构", buy_amount=1.5e8, net_amount=1.5e8)],
            )
        ])
        pub_recent = datetime(today.year, today.month, today.day, 9, 0, tzinfo=SHANGHAI_TZ) - timedelta(days=3)
        await wh.upsert_news([
            NewsItem(
                news_id="n_notice_risk_1",
                news_type="NOTICE",
                source="巨潮资讯",
                published_at=pub_recent,
                title="关于控股股东及一致行动人股东减持计划公告",
                content="拟减持不超过1%",
                related_codes=["300308.SZ"],
            ),
            NewsItem(
                news_id="n_flash_1",
                news_type="FLASH",
                source="财联社",
                published_at=pub_recent + timedelta(days=1),
                title="800G光模块需求持续景气",
                content="订单排产饱满",
                related_codes=["300308.SZ"],
            ),
        ])

        provider = BuiltinResearchToolProvider(agg, lhb, wl, router, wh)
        reg = ToolRegistry()
        reg.register_provider(provider)

        assert len(BUILTIN_TOOL_NAMES) == 25
        assert len(set(BUILTIN_TOOL_NAMES)) == 25
        schemas = reg.list_openai_schemas()
        names = [s["function"]["name"] for s in schemas]
        assert len(names) == 25
        assert set(names) == set(BUILTIN_TOOL_NAMES)
        assert names == sorted(names)
        assert reg.get_spec("get_stock_short_term_snapshot").max_result_chars == 5200
        assert reg.get_spec("get_batch_stock_snapshots").max_result_chars == 5200

        # Wrap query_market_rps_frame before any tool call to verify 10-minute RPS cache across calls
        orig_rps_query = wh.query_market_rps_frame
        rps_query_calls = 0

        async def _counted_rps_frame(*args, **kwargs):
            nonlocal rps_query_calls
            rps_query_calls += 1
            return await orig_rps_query(*args, **kwargs)

        wh.query_market_rps_frame = _counted_rps_frame  # type: ignore[method-assign]

        # 3) get_market_rps_leaders + 10m memory cache hit
        rps_res1 = await reg.execute("get_market_rps_leaders", {"window_days": 60})
        assert rps_res1.is_degraded is False
        assert rps_res1.data["cache_hit"] is False
        assert rps_query_calls == 1
        assert rps_res1.data["items"][0]["ts_code"] == "300308.SZ"
        assert rps_res1.data["items"][0]["rps_60"] == pytest.approx(100.0)
        assert rps_res1.data["items"][0]["stage2_passed"] is True

        rps_res2 = await reg.execute("get_market_rps_leaders", {"window_days": 60, "ts_codes": ["300308.SZ", "600498.SH"]})
        assert rps_query_calls == 1  # Hit 10-minute memory cache!
        assert rps_res2.data["cache_hit"] is True
        assert [x["ts_code"] for x in rps_res2.data["items"]] == ["300308.SZ", "600498.SH"]
        assert rps_res2.data["items"][1]["rps_60"] == pytest.approx(0.0)

        # 1) get_stock_short_term_snapshot (also reuses 10m RPS cache -> rps_query_calls stays 1!)
        snap_res = await reg.execute("get_stock_short_term_snapshot", {"ts_code": "300308"})
        assert snap_res.is_degraded is False
        assert snap_res.data["profile"]["name"] == "中际旭创"
        assert snap_res.data["quote"]["price"] == pytest.approx(101.2)
        assert snap_res.data["technical"]["atr14"] > 0
        assert snap_res.data["pivot_and_vcp"]["vcp"]["is_dryup"] is True
        assert snap_res.data["rps"]["rps_60"] == pytest.approx(100.0)
        assert snap_res.data["valuation_and_risk"]["announcements_coverage"] == "local_fresh"
        assert "减持" in snap_res.data["valuation_and_risk"]["risk_tags"]
        assert snap_res.data["lhb_recent_30d"]["count"] == 1
        assert len(snap_res.data["news"]) >= 1
        compact_snap = snap_res.to_compact_json(max_chars=5200)
        assert len(compact_snap) <= 5200
        assert '"truncated": true' not in compact_snap

        # 2) get_batch_stock_snapshots (3 codes + >12 cap)
        batch_res = await reg.execute("get_batch_stock_snapshots", {"ts_codes": ["300308.SZ", "002281.SZ", "300502.SZ"]})
        assert batch_res.is_degraded is False
        assert len(batch_res.data["items"]) == 3
        assert batch_res.data["items"][0]["rps_60"] is not None
        capped_codes = [f"3003{i:02d}.SZ" for i in range(15)]
        capped_res = await reg.execute("get_batch_stock_snapshots", {"ts_codes": capped_codes})
        assert len(capped_res.data["items"]) == 12
        assert capped_res.data["truncated_count"] == 3
        assert rps_query_calls == 1

        # 4) get_stock_pivot_and_vcp
        vcp_res = await reg.execute("get_stock_pivot_and_vcp", {"ts_code": "300308.SZ"})
        assert vcp_res.data["has_data"] is True
        assert "trend_template" in vcp_res.data
        assert "vcp" in vcp_res.data
        assert "pivots" in vcp_res.data
        assert vcp_res.data["risk_plan"]["stop_loss_price"] < vcp_res.data["reference_price"] < vcp_res.data["risk_plan"]["target_2r"]

        # 5) get_sector_leader_and_sisters (both ts_code and sector_name-only modes)
        sec_res = await reg.execute("get_sector_leader_and_sisters", {"ts_code": "300308.SZ"})
        assert sec_res.is_degraded is False
        assert sec_res.data["sector_coverage"] == "local"
        assert sec_res.data["leader"]["ts_code"] == "300308.SZ"
        assert sec_res.data["core"]["ts_code"] == "002281.SZ"
        assert sec_res.data["sister_confirmation"]["status"] in {"强共振", "分化", "孤军奋战"}
        assert sec_res.data["target_role"] == "真龙头"

        sec_by_name = await reg.execute("get_sector_leader_and_sisters", {"sector_name": "通信设备"})
        assert sec_by_name.is_degraded is False
        assert sec_by_name.data["sector_coverage"] == "local"
        assert sec_by_name.data["leader"]["ts_code"] == "300308.SZ"
        assert sec_by_name.data["target_role"] is None

        # 6) get_emotion_cycle_metrics
        emo_res = await reg.execute("get_emotion_cycle_metrics", {"days": 5})
        assert emo_res.is_degraded is False
        assert emo_res.data["promotion_1_to_2_pct"] is not None
        assert emo_res.data["promotion_2plus_pct"] is not None
        assert emo_res.data["prev_limit_up_avg_pct"] is not None
        assert emo_res.data["cycle_stage"] in {"冰点防守", "冰点修复", "主升发酵", "高位分歧", "退潮期", "高潮过热"}

        # 7) get_stock_valuation_and_risk_check
        risk_res = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "300308.SZ"})
        assert risk_res.is_degraded is False
        assert risk_res.data["announcements_coverage"] == "local_fresh"
        assert risk_res.data["financial_coverage"] == "local"
        assert "减持" in risk_res.data["risk_tags"]
        assert 0.0 <= risk_res.data["valuation"]["pe_pct_1y"] <= 100.0
        assert 0.0 <= risk_res.data["valuation"]["pb_pct_1y"] <= 100.0

        # 8) build_stock_snapshot_bundle(ts_code) -> (snapshot_text, trace_items, meta) <= 6500 chars
        snap_text, trace_items, meta = await provider.build_stock_snapshot_bundle("300308.SZ")
        assert isinstance(snap_text, str)
        assert 200 < len(snap_text) <= 6500
        assert meta["stock_name"] == "中际旭创"
        assert meta["degraded_count"] == 0
        assert meta["price_basis"] == "intraday_quote"
        assert "101.2" in snap_text
        assert "intraday_quote" in snap_text
        assert len(trace_items) >= 4
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_cold_stock_on_demand_write_through_and_missing_coverage_transparency(tmp_path: Path) -> None:
    # Review Focus #4: Cold-stock write-through & upstream failure transparency
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("cold-stock-secret"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    cal = TradingCalendar()
    today = datetime.now(SHANGHAI_TZ).date()
    days = _trading_days_ending(cal.previous_trading_day(today), 30)

    class _ColdUpstreamProvider(BaseDataProvider):
        provider_id = "cninfo"
        display_name = "Cold Mock"
        capabilities = {Capability.STOCK_ANNOUNCEMENTS, Capability.FINANCIAL_SUMMARY, Capability.REALTIME_QUOTE}

        def __init__(self) -> None:
            self.ann_calls: list[str] = []
            self.fin_calls: list[str] = []
            self.fail_codes: set[str] = {"002888.SZ"}

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=2)

        async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
            now_dt = datetime.now(SHANGHAI_TZ)
            return [
                RealtimeQuote(
                    ts_code=c,
                    name=c,
                    trade_time=now_dt,
                    price=25.0,
                    pre_close=24.0,
                    open=24.2,
                    high=25.4,
                    low=24.1,
                    change_pct=4.17,
                    volume=1_000_000.0,
                    amount=2.5e7,
                )
                for c in ts_codes
                if c not in self.fail_codes
            ]

        async def fetch_stock_announcements(self, ts_code: str, limit: int = 20) -> list[NewsItem]:
            self.ann_calls.append(ts_code)
            if ts_code in self.fail_codes:
                raise RuntimeError("cninfo connection timeout")
            return [
                NewsItem(
                    news_id=f"ann_{ts_code}",
                    news_type="NOTICE",
                    source="巨潮资讯",
                    published_at=datetime.now(SHANGHAI_TZ) - timedelta(days=5),
                    title="关于收到证监局警示函的公告",
                    content="内部控制存在缺陷",
                    related_codes=[ts_code],
                )
            ]

        async def fetch_financial_report(self, ts_code: str) -> StockFinancialReport:
            self.fin_calls.append(ts_code)
            if ts_code in self.fail_codes:
                raise RuntimeError("financial upstream error")
            return StockFinancialReport(
                ts_code=ts_code,
                report_period="2026-09-30",
                revenue=12.5e8,
                revenue_yoy=18.2,
                net_profit=1.4e8,
                net_profit_yoy=22.1,
                roe=11.5,
            )

    sector_fetch_calls: list[str] = []

    async def _mock_sector_fetcher(ts_code: str, sector_name: str = "") -> dict | None:
        sector_fetch_calls.append(ts_code or sector_name)
        if ts_code == "002888.SZ":
            await asyncio.sleep(0.2)  # Exceeds 0.05s test timeout -> simulates upstream timeout
            return None
        return {
            "industry": "光伏设备",
            "concepts": ["BC电池"],
            "peers": [
                {"ts_code": "601012.SH", "name": "隆基绿能", "industry": "光伏设备"},
                {"ts_code": "300274.SZ", "name": "阳光电源", "industry": "光伏设备"},
                {"ts_code": "688599.SH", "name": "天合光能", "industry": "光伏设备"},
            ],
        }

    prov = _ColdUpstreamProvider()
    router = DataRouter({"cninfo": prov}, sqlite)
    agg = MarketAggregator(router, wh, cal, sqlite=sqlite)
    lhb = LhbService(router, wh, sqlite, cal)
    wl = WatchlistService(sqlite, router, wh)

    try:
        # Cold stock 1: 002999.SZ (empty industry, 0 notices, 0 financial report)
        # Cold stock 2: 002888.SZ (empty industry, 0 notices, failing/timed-out upstream)
        await wh.upsert_stocks([
            Stock(ts_code="002999.SZ", symbol="002999", name="冷门科技", exchange="SZ", board="MAIN", industry=""),
            Stock(ts_code="002888.SZ", symbol="002888", name="失联冷股", exchange="SZ", board="MAIN", industry=""),
        ])
        bars = _build_trend_bars("002999.SZ", days, start_px=20.0, slope=0.1, volume=2_000_000.0)
        bars += _build_trend_bars("601012.SH", days, start_px=15.0, slope=0.15, volume=5_000_000.0)
        bars += _build_trend_bars("300274.SZ", days, start_px=80.0, slope=0.2, volume=4_000_000.0)
        bars += _build_trend_bars("688599.SH", days, start_px=22.0, slope=0.05, volume=3_000_000.0)
        await wh.upsert_daily_bars(bars)

        tool_provider = BuiltinResearchToolProvider(
            agg,
            lhb,
            wl,
            router,
            wh,
            sector_metadata_fetcher=_mock_sector_fetcher,
            on_demand_sector_timeout=0.05,
            on_demand_risk_timeout=0.05,
        )
        reg = ToolRegistry()
        reg.register_provider(tool_provider)

        # 1) Cold stock write-through succeeds
        sec1 = await reg.execute("get_sector_leader_and_sisters", {"ts_code": "002999.SZ"})
        assert sec1.data["sector_coverage"] == "fetched"
        assert sec1.data["sector_name"] == "光伏设备"
        assert sec1.data["peer_count"] >= 4
        assert sector_fetch_calls == ["002999.SZ"]

        persisted = await wh.get_stock("002999.SZ")
        assert persisted is not None and persisted.industry == "光伏设备"

        # 2nd call hits local DuckDB with 0 external fetcher calls
        sec2 = await reg.execute("get_sector_leader_and_sisters", {"ts_code": "002999.SZ"})
        assert sec2.data["sector_coverage"] == "local"
        assert sector_fetch_calls == ["002999.SZ"]

        risk1 = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "002999.SZ"})
        assert risk1.data["announcements_coverage"] == "fetched"
        assert risk1.data["financial_coverage"] == "fetched"
        assert risk1.is_degraded is False
        assert "警示函" in risk1.data["risk_tags"]
        assert prov.ann_calls == ["002999.SZ"]

        risk2 = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "002999.SZ"})
        assert risk2.data["announcements_coverage"] == "local_fresh"
        assert risk2.data["financial_coverage"] == "local"
        assert prov.ann_calls == ["002999.SZ"]  # Written through to DuckDB

        # 2) Cold stock upstream failure/timeout transparency + 24h negative cache
        fail_sec1 = await reg.execute("get_sector_leader_and_sisters", {"ts_code": "002888.SZ"})
        assert fail_sec1.is_degraded is True
        assert fail_sec1.data["sector_coverage"] == "missing"
        assert fail_sec1.data["peers"] == []
        assert fail_sec1.data["leader"] is None
        assert fail_sec1.data["core"] is None
        assert sector_fetch_calls.count("002888.SZ") == 1

        # Immediate retry must hit 24h negative cache (no re-hit to dead upstream)
        fail_sec2 = await reg.execute("get_sector_leader_and_sisters", {"ts_code": "002888.SZ"})
        assert fail_sec2.is_degraded is True
        assert fail_sec2.data["sector_coverage"] == "missing"
        assert sector_fetch_calls.count("002888.SZ") == 1

        fail_risk1 = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "002888.SZ"})
        assert fail_risk1.is_degraded is True
        assert fail_risk1.data["announcements_coverage"] == "missing"
        assert fail_risk1.data["financial_coverage"] == "missing"
        assert fail_risk1.data["risk_status"] == "unverified_announcements_missing"
        assert prov.ann_calls.count("002888.SZ") == 1

        # Immediate retry within 30m check window does not spam dead upstream
        fail_risk2 = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "002888.SZ"})
        assert fail_risk2.is_degraded is True
        assert fail_risk2.data["announcements_coverage"] == "missing"
        assert prov.ann_calls.count("002888.SZ") == 1
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_runner_max_result_chars_prefer_archive_and_parallel_intraday(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("runner-chars-secret"))
    await sqlite.init_db()
    await sqlite.seed_preset_agents(PRESET_AGENTS)
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    cal = TradingCalendar()

    class _LargePayloadProvider(BaseToolProvider):
        def get_specs(self) -> list[ToolSpec]:
            return [
                ToolSpec("big_snap", "test", "Big", "big snapshot", {"type": "object", "properties": {}}, max_result_chars=5200),
                ToolSpec("normal_tool", "test", "Norm", "normal tool", {"type": "object", "properties": {}}),
            ]

        async def call_tool(self, name: str, arguments: dict) -> ToolResult:
            return ToolResult(
                tool_name=name,
                data={"blob": "x" * 4100},
                as_of="2026-12-15",
                source_provider="mock",
                is_degraded=False,
                summary_line=f"{name} ok",
            )

    class _CapturingGateway:
        def __init__(self) -> None:
            self.step = 0
            self.tool_messages: list[dict] = []

        async def complete_chat(self, *, messages, **kwargs) -> LlmCompletionResult:
            self.step += 1
            if self.step == 1:
                return LlmCompletionResult(
                    provider_id="mock",
                    model="m1",
                    content="",
                    tool_calls=[
                        {"id": "c1", "name": "big_snap", "arguments": {}},
                        {"id": "c2", "name": "normal_tool", "arguments": {}},
                    ],
                    usage=LlmUsage(prompt_tokens=100, cached_tokens=50, completion_tokens=10, ttft_ms=10),
                )
            self.tool_messages = [m for m in messages if m.get("role") == "tool"]
            return LlmCompletionResult(
                provider_id="mock",
                model="m1",
                content="分析完成",
                tool_calls=[],
                usage=LlmUsage(prompt_tokens=200, cached_tokens=100, completion_tokens=20, ttft_ms=10),
            )

    try:
        reg = ToolRegistry()
        reg.register_provider(_LargePayloadProvider())
        gw = _CapturingGateway()
        runner = AgentRunner(gw, reg, PromptBuilder(reg), ContextManager(sqlite), sqlite, WebSocketHub(), cal)  # type: ignore[arg-type]
        agent = {
            "agent_id": "test_chars",
            "name": "CharsTest",
            "scene": "master_chat",
            "role_prompt": "Test",
            "tools": ["big_snap", "normal_tool"],
            "max_steps": 3,
            "timeout_seconds": 20,
        }
        await runner.run(agent=agent, user_input="测试截断上限")
        by_name = {m["name"]: json.loads(m["content"]) for m in gw.tool_messages}
        assert "truncated" not in by_name["big_snap"]
        assert len(by_name["big_snap"]["data"]["blob"]) == 4100
        assert by_name["normal_tool"].get("truncated") is True

        # Verify prefer_archive=True forwarding & parallel quote+intraday
        agg_mock = SimpleNamespace(
            get_market_overview=AsyncMock(return_value=DataEnvelope(data=SimpleNamespace(model_dump=lambda mode="json": {}, breadth_status=None, amount_status=None, pool_status={}, up_count=10, down_count=5), provider_id="archive:duckdb", fetched_at=datetime.now(SHANGHAI_TZ))),
            get_limit_up_ladder=AsyncMock(return_value=DataEnvelope(data=[], pool_status={}, provider_id="archive:duckdb", fetched_at=datetime.now(SHANGHAI_TZ))),
            get_market_fund_flow=AsyncMock(return_value=DataEnvelope(data={"flow_status": {}}, provider_id="archive:duckdb", fetched_at=datetime.now(SHANGHAI_TZ))),
            get_sectors=AsyncMock(return_value=DataEnvelope(data=[], market_status=None, provider_id="archive:duckdb", fetched_at=datetime.now(SHANGHAI_TZ))),
            refresh_quotes=AsyncMock(),
        )
        lhb_mock = SimpleNamespace(
            get_daily=AsyncMock(return_value=DataEnvelope(data=[], provider_id="archive:duckdb", fetched_at=datetime.now(SHANGHAI_TZ)))
        )

        async def _slow_quotes(codes):
            await asyncio.sleep(0.12)
            return DataEnvelope(
                data=[RealtimeQuote(ts_code="300308.SZ", name="中际旭创", trade_time=datetime.now(SHANGHAI_TZ), price=100.0, pre_close=98.0, open=99.0, high=101.0, low=98.5, change_pct=2.04, volume=1000, amount=1e5)],
                provider_id="tencent",
                fetched_at=datetime.now(SHANGHAI_TZ),
            )

        async def _slow_minutes(*args, **kwargs):
            await asyncio.sleep(0.12)
            return DataEnvelope(
                data=[IntradayPoint(time="09:35", price=99.5)],
                provider_id="tencent",
                fetched_at=datetime.now(SHANGHAI_TZ),
            )

        agg_mock.refresh_quotes = AsyncMock(side_effect=_slow_quotes)
        router_mock = SimpleNamespace(fetch=AsyncMock(side_effect=_slow_minutes))
        builtin = BuiltinResearchToolProvider(agg_mock, lhb_mock, WatchlistService(sqlite, router_mock, wh), router_mock, wh)  # type: ignore[arg-type]

        await builtin.call_tool("get_market_overview", {})
        await builtin.call_tool("get_limit_up_ladder", {})
        await builtin.call_tool("get_market_fund_flow", {})
        await builtin.call_tool("get_sector_rankings", {"sector_type": "CONCEPT"})
        await builtin.call_tool("get_dragon_tiger_daily", {})
        agg_mock.get_market_overview.assert_awaited_once_with(prefer_archive=True)
        agg_mock.get_limit_up_ladder.assert_awaited_once_with(prefer_archive=True)
        agg_mock.get_market_fund_flow.assert_awaited_once_with(prefer_archive=True)
        agg_mock.get_sectors.assert_awaited_once_with("CONCEPT", prefer_archive=True)
        lhb_mock.get_daily.assert_awaited_once_with(None, prefer_archive=True)

        t0 = time.perf_counter()
        q_res = await builtin.call_tool("get_stock_quote_and_intraday", {"ts_code": "300308.SZ"})
        elapsed = time.perf_counter() - t0
        assert elapsed < 0.22
        assert q_res.data["quote"]["price"] == pytest.approx(100.0)
        assert q_res.data["intraday"]["points_count"] == 1
    finally:
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_technical_summary_loads_250_bars_for_ma250(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("tech-250-secret"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    cal = TradingCalendar()
    days = _trading_days_ending(cal.previous_trading_day(datetime.now(SHANGHAI_TZ).date()), 260)

    try:
        await wh.upsert_stocks([
            Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="通信设备"),
        ])
        await wh.upsert_daily_bars(_build_trend_bars("300308.SZ", days, start_px=40.0, slope=0.3, volume=2_000_000.0))

        router = DataRouter({}, sqlite)
        agg = MarketAggregator(router, wh, cal, sqlite=sqlite)
        lhb = LhbService(router, wh, sqlite, cal)
        wl = WatchlistService(sqlite, router, wh)
        reg = ToolRegistry()
        reg.register_provider(BuiltinResearchToolProvider(agg, lhb, wl, router, wh))

        res = await reg.execute("get_stock_technical_summary", {"ts_code": "300308.SZ"})
        assert res.is_degraded is False
        assert res.data["bars_count"] == 250
        assert res.data["ma250"] is not None and res.data["ma250"] > 0
        assert res.data["atr14"] is not None and res.data["atr14"] > 0
        assert res.data["dist_250d_high_pct"] is not None
    finally:
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_concept_board_fallback_preserves_existing_industry_and_writes_concepts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("concept-fb-secret"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    cal = TradingCalendar()
    days = _trading_days_ending(cal.previous_trading_day(datetime.now(SHANGHAI_TZ).date()), 25)

    class _QuoteProvider(BaseDataProvider):
        provider_id = "tencent"
        display_name = "Tencent Mock"
        capabilities = {Capability.REALTIME_QUOTE}

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=2)

        async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
            now_dt = datetime.now(SHANGHAI_TZ)
            return [
                RealtimeQuote(
                    ts_code=c,
                    name=c,
                    trade_time=now_dt,
                    price=50.0,
                    pre_close=48.0,
                    open=48.5,
                    high=50.5,
                    low=48.0,
                    change_pct=4.17,
                    volume=2_000_000.0,
                    amount=1e8,
                )
                for c in ts_codes
            ]

    concept_calls: list[str] = []

    class _FakeFrame:
        def __init__(self, rows: list[dict]) -> None:
            self._rows = rows

        def __len__(self) -> int:
            return len(self._rows)

        def to_dict(self, orient: str = "records") -> list[dict]:
            return list(self._rows)

    fake_ak = ModuleType("akshare")
    fake_ak.stock_board_industry_cons_em = lambda symbol: _FakeFrame([])  # type: ignore[attr-defined]

    def _concept_cons(symbol: str) -> _FakeFrame:
        concept_calls.append(symbol)
        return _FakeFrame([
            {"代码": "300308", "名称": "中际旭创"},
            {"代码": "002281", "名称": "光迅科技"},
            {"代码": "300502", "名称": "新易盛"},
        ])

    fake_ak.stock_board_concept_cons_em = _concept_cons  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)

    router = DataRouter({"tencent": _QuoteProvider()}, sqlite)
    agg = MarketAggregator(router, wh, cal, sqlite=sqlite)
    lhb = LhbService(router, wh, sqlite, cal)
    wl = WatchlistService(sqlite, router, wh)

    try:
        await wh.upsert_stocks([
            Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="通信设备", concepts=["光模块"]),
            Stock(ts_code="002281.SZ", symbol="002281", name="光迅科技", exchange="SZ", board="MAIN", industry="光电子器件", concepts=[]),
        ])
        bars = (
            _build_trend_bars("300308.SZ", days, start_px=80.0, slope=0.8, volume=3_000_000.0)
            + _build_trend_bars("002281.SZ", days, start_px=40.0, slope=0.3, volume=4_000_000.0)
            + _build_trend_bars("300502.SZ", days, start_px=60.0, slope=0.5, volume=2_500_000.0)
        )
        await wh.upsert_daily_bars(bars)

        reg = ToolRegistry()
        reg.register_provider(BuiltinResearchToolProvider(agg, lhb, wl, router, wh))

        res1 = await reg.execute("get_sector_leader_and_sisters", {"sector_name": "算力CPO"})
        assert res1.is_degraded is False
        assert res1.data["sector_coverage"] == "fetched"
        assert res1.data["peer_count"] == 3
        assert concept_calls == ["算力CPO"]

        st1 = await wh.get_stock("300308.SZ")
        st2 = await wh.get_stock("002281.SZ")
        st3 = await wh.get_stock("300502.SZ")
        assert st1 is not None and st1.industry == "通信设备"
        assert st1.concepts == ["光模块", "算力CPO"]
        assert st2 is not None and st2.industry == "光电子器件"
        assert st2.concepts == ["算力CPO"]
        assert st3 is not None and st3.industry == ""
        assert st3.concepts == ["算力CPO"]

        # 2nd call hits local DuckDB concepts without re-calling akshare
        res2 = await reg.execute("get_sector_leader_and_sisters", {"sector_name": "算力CPO"})
        assert res2.is_degraded is False
        assert res2.data["sector_coverage"] == "local"
        assert res2.data["peer_count"] == 3
        assert concept_calls == ["算力CPO"]
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_snapshot_and_bundle_align_quote_with_bars_on_last_close_basis(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("last-close-align-secret"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    cal = TradingCalendar()
    days = _trading_days_ending(cal.previous_trading_day(datetime.now(SHANGHAI_TZ).date()), 30)
    prev_day = days[-2]
    latest_day = days[-1]

    class _StaleQuoteProvider(BaseDataProvider):
        provider_id = "tencent"
        display_name = "Stale Quote Mock"
        capabilities = {
            Capability.REALTIME_QUOTE,
            Capability.STOCK_NEWS,
            Capability.STOCK_ANNOUNCEMENTS,
            Capability.FINANCIAL_SUMMARY,
        }

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=2)

        async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
            stale_dt = datetime(prev_day.year, prev_day.month, prev_day.day, 14, 30, tzinfo=SHANGHAI_TZ)
            return [
                RealtimeQuote(
                    ts_code=c,
                    name="中际旭创",
                    trade_time=stale_dt,
                    price=111.0,
                    pre_close=110.56,
                    open=110.8,
                    high=112.0,
                    low=110.0,
                    change_pct=0.4,
                    volume=1_000_000.0,
                    amount=1.11e8,
                    turnover_rate=3.1,
                    volume_ratio=0.9,
                )
                for c in ts_codes
            ]

        async def fetch_stock_news(self, ts_code: str, limit: int = 20) -> list[NewsItem]:
            return []

        async def fetch_stock_announcements(self, ts_code: str, limit: int = 20) -> list[NewsItem]:
            return []

        async def fetch_financial_report(self, ts_code: str):
            return None

    router = DataRouter({"tencent": _StaleQuoteProvider()}, sqlite)
    agg = MarketAggregator(router, wh, cal, sqlite=sqlite)
    lhb = LhbService(router, wh, sqlite, cal)
    wl = WatchlistService(sqlite, router, wh)

    try:
        await wh.upsert_stocks([
            Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="通信设备"),
            Stock(ts_code="002281.SZ", symbol="002281", name="光迅科技", exchange="SZ", board="MAIN", industry="通信设备"),
            Stock(ts_code="300502.SZ", symbol="300502", name="新易盛", exchange="SZ", board="CHINEXT", industry="通信设备"),
        ])
        bars = _build_trend_bars("300308.SZ", days[:-1], start_px=95.0, slope=0.5, volume=2_000_000.0)
        bars.append(
            DailyBar(
                ts_code="300308.SZ",
                trade_date=latest_day,
                open=112.0,
                high=121.0,
                low=111.5,
                close=120.0,
                pre_close=110.6,
                change_pct=8.5,
                volume=3_000_000.0,
                amount=3.6e8,
                turnover_rate=6.2,
            )
        )
        bars += _build_trend_bars("002281.SZ", days, start_px=50.0, slope=0.2, volume=2_000_000.0)
        await wh.upsert_daily_bars(bars)

        provider = BuiltinResearchToolProvider(agg, lhb, wl, router, wh)
        reg = ToolRegistry()
        reg.register_provider(provider)

        snap_res = await reg.execute("get_stock_short_term_snapshot", {"ts_code": "300308.SZ"})
        assert snap_res.data["pivot_and_vcp"]["price_basis"] == "last_close"
        assert snap_res.data["pivot_and_vcp"]["reference_price"] == pytest.approx(120.0)
        assert snap_res.data["quote"]["price_basis"] == "last_close"
        assert snap_res.data["quote"]["price"] == pytest.approx(120.0)
        assert snap_res.data["quote"]["change_pct"] == pytest.approx(8.5)
        assert snap_res.data["quote"]["trade_time"] == latest_day.isoformat()

        snap_text, _trace, meta = await provider.build_stock_snapshot_bundle("300308.SZ")
        assert meta["price_basis"] == "last_close"
        assert meta["reference_price"] == pytest.approx(120.0)
        assert "现价/基准=120.0" in snap_text
        assert "涨跌幅=8.5%" in snap_text
        assert "111.0" not in snap_text
        assert "涨跌幅=0.4%" not in snap_text
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_risk_check_avoids_english_st_false_positives_and_catches_real_st_signals(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("st-risk-secret"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    cal = TradingCalendar()
    now_dt = datetime.now(SHANGHAI_TZ)

    try:
        await wh.upsert_stocks([
            Stock(ts_code="600100.SH", symbol="600100", name="EAST科技", exchange="SH", board="MAIN", industry="软件", is_st=False),
            Stock(ts_code="600101.SH", symbol="600101", name="中某电子", exchange="SH", board="MAIN", industry="电子", is_st=False),
            Stock(ts_code="600102.SH", symbol="600102", name="华某科技", exchange="SH", board="MAIN", industry="电子", is_st=False),
            Stock(ts_code="600103.SH", symbol="600103", name="稳健股份", exchange="SH", board="MAIN", industry="制造", is_st=True),
            Stock(ts_code="600104.SH", symbol="600104", name="测试ST风险", exchange="SH", board="MAIN", industry="制造", is_st=False),
        ])
        for code, guidance, title, content in [
            (
                "600100.SH",
                "Company STOCK option INVEST SYSTEM TEST EAST",
                "关于STOCK激励及INVEST投资SYSTEM建设进展的公告",
                "Testing EAST platform deployment in TEST environment.",
            ),
            (
                "600101.SH",
                "经营正常",
                "关于公司股票可能被实施退市风险警示的提示性公告",
                "存在触及退市风险警示的情形",
            ),
            (
                "600102.SH",
                "经营正常",
                "关于公司股票被实施*ST处理的公告",
                "股票简称变更为*ST华某",
            ),
            (
                "600103.SH",
                "经营正常",
                "日常经营公告",
                "常规披露",
            ),
            (
                "600104.SH",
                "公司提示存在ST风险，请投资者注意",
                "日常经营公告",
                "常规披露",
            ),
        ]:
            await wh.upsert_financial_report(
                StockFinancialReport(
                    ts_code=code,
                    report_period="2026-09-30",
                    announcement_date=now_dt.date() - timedelta(days=5),
                    revenue=10e8,
                    net_profit=1e8,
                    guidance_summary=guidance,
                )
            )
            await wh.upsert_news([
                NewsItem(
                    news_id=f"notice_{code}",
                    news_type="NOTICE",
                    source="巨潮资讯",
                    published_at=now_dt - timedelta(days=2),
                    title=title,
                    content=content,
                    related_codes=[code],
                )
            ])

        router = DataRouter({}, sqlite)
        agg = MarketAggregator(router, wh, cal, sqlite=sqlite)
        lhb = LhbService(router, wh, sqlite, cal)
        wl = WatchlistService(sqlite, router, wh)
        reg = ToolRegistry()
        reg.register_provider(BuiltinResearchToolProvider(agg, lhb, wl, router, wh))

        healthy_res = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "600100.SH"})
        assert "ST" not in healthy_res.data["risk_tags"]
        assert healthy_res.data["risk_status"] == "clear"

        warn_res = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "600101.SH"})
        assert "ST" in warn_res.data["risk_tags"]

        star_st_res = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "600102.SH"})
        assert "ST" in star_st_res.data["risk_tags"]

        is_st_res = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "600103.SH"})
        assert "ST" in is_st_res.data["risk_tags"]

        guidance_st_res = await reg.execute("get_stock_valuation_and_risk_check", {"ts_code": "600104.SH"})
        assert "ST" in guidance_st_res.data["risk_tags"]
    finally:
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_batch_stock_snapshots_aligns_stale_zero_quotes_and_propagates_degraded(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("batch-align-secret"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    cal = TradingCalendar()
    today = datetime.now(SHANGHAI_TZ).date()
    days = _trading_days_ending(cal.previous_trading_day(today), 65)
    prev_day = days[-2]
    latest_day = days[-1]

    class _MixedBatchQuoteProvider(BaseDataProvider):
        provider_id = "tencent"
        display_name = "Mixed Batch Mock"
        capabilities = {Capability.REALTIME_QUOTE}

        def __init__(self) -> None:
            self.fail = False

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=not self.fail, latency_ms=2)

        async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
            if self.fail:
                raise RuntimeError("quote upstream unavailable")
            out: list[RealtimeQuote] = []
            for c in ts_codes:
                if c == "300308.SZ":
                    # Stale quote from prev_day while bars already have latest_day
                    out.append(
                        RealtimeQuote(
                            ts_code=c,
                            name="中际旭创",
                            trade_time=datetime(prev_day.year, prev_day.month, prev_day.day, 14, 30, tzinfo=SHANGHAI_TZ),
                            price=111.0,
                            pre_close=110.56,
                            open=110.8,
                            high=112.0,
                            low=110.0,
                            change_pct=0.4,
                            volume=1_000_000.0,
                            amount=1.11e8,
                            turnover_rate=3.1,
                        )
                    )
                elif c == "002281.SZ":
                    # Zero-price quote on newer day (e.g. unquoted/halted): must NOT mix bars[-1].close with q.change_pct
                    out.append(
                        RealtimeQuote(
                            ts_code=c,
                            name="光迅科技",
                            trade_time=datetime(today.year, today.month, today.day, 10, 30, tzinfo=SHANGHAI_TZ),
                            price=0.0,
                            pre_close=52.0,
                            open=0.0,
                            high=0.0,
                            low=0.0,
                            change_pct=-100.0,
                            volume=0.0,
                            amount=0.0,
                            turnover_rate=9.9,
                        )
                    )
                elif c == "300502.SZ":
                    # Same-day post-close (15:00) quote when bars[-1] already has latest_day: aligns to bar
                    out.append(
                        RealtimeQuote(
                            ts_code=c,
                            name="新易盛",
                            trade_time=datetime(latest_day.year, latest_day.month, latest_day.day, 15, 0, tzinfo=SHANGHAI_TZ),
                            price=71.0,
                            pre_close=70.0,
                            open=70.5,
                            high=72.0,
                            low=70.0,
                            change_pct=1.43,
                            volume=1_000_000.0,
                            amount=7.1e7,
                            turnover_rate=1.8,
                        )
                    )
            return out

    prov = _MixedBatchQuoteProvider()
    router = DataRouter({"tencent": prov}, sqlite)
    agg = MarketAggregator(router, wh, cal, sqlite=sqlite)
    lhb = LhbService(router, wh, sqlite, cal)
    wl = WatchlistService(sqlite, router, wh)

    try:
        await wh.upsert_stocks([
            Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="通信设备"),
            Stock(ts_code="002281.SZ", symbol="002281", name="光迅科技", exchange="SZ", board="MAIN", industry="通信设备"),
            Stock(ts_code="300502.SZ", symbol="300502", name="新易盛", exchange="SZ", board="CHINEXT", industry="通信设备"),
        ])
        bars = _build_trend_bars("300308.SZ", days[:-1], start_px=95.0, slope=0.3, volume=2_000_000.0)
        bars.append(
            DailyBar(
                ts_code="300308.SZ",
                trade_date=latest_day,
                open=112.0,
                high=121.0,
                low=111.5,
                close=120.0,
                pre_close=110.6,
                change_pct=8.5,
                volume=3_000_000.0,
                amount=3.6e8,
                turnover_rate=6.2,
            )
        )
        bars += _build_trend_bars("002281.SZ", days[:-1], start_px=45.0, slope=0.1, volume=2_000_000.0)
        bars.append(
            DailyBar(
                ts_code="002281.SZ",
                trade_date=latest_day,
                open=52.5,
                high=53.0,
                low=51.5,
                close=52.0,
                pre_close=52.66,
                change_pct=-1.25,
                volume=1_500_000.0,
                amount=7.8e7,
                turnover_rate=2.4,
            )
        )
        bars += _build_trend_bars("300502.SZ", days[:-1], start_px=65.0, slope=0.1, volume=2_000_000.0)
        bars.append(
            DailyBar(
                ts_code="300502.SZ",
                trade_date=latest_day,
                open=73.0,
                high=75.0,
                low=72.5,
                close=74.0,
                pre_close=71.5,
                change_pct=3.5,
                volume=1_800_000.0,
                amount=1.33e8,
                turnover_rate=4.1,
            )
        )
        await wh.upsert_daily_bars(bars)

        reg = ToolRegistry()
        reg.register_provider(BuiltinResearchToolProvider(agg, lhb, wl, router, wh))

        res = await reg.execute("get_batch_stock_snapshots", {"ts_codes": ["300308.SZ", "002281.SZ", "300502.SZ"]})
        assert res.is_degraded is False
        by_code = {it["ts_code"]: it for it in res.data["items"]}

        # Stale quote aligned to bars[-1]
        assert by_code["300308.SZ"]["price"] == pytest.approx(120.0)
        assert by_code["300308.SZ"]["change_pct"] == pytest.approx(8.5)
        assert by_code["300308.SZ"]["turnover_rate"] == pytest.approx(6.2)

        # Zero-price quote falls back cleanly to bars[-1] for ALL quote fields
        assert by_code["002281.SZ"]["price"] == pytest.approx(52.0)
        assert by_code["002281.SZ"]["change_pct"] == pytest.approx(-1.25)
        assert by_code["002281.SZ"]["turnover_rate"] == pytest.approx(2.4)

        # Same-day post-close quote aligns to bars[-1]
        assert by_code["300502.SZ"]["price"] == pytest.approx(74.0)
        assert by_code["300502.SZ"]["change_pct"] == pytest.approx(3.5)
        assert by_code["300502.SZ"]["turnover_rate"] == pytest.approx(4.1)

        # Live-quote failure (q_degraded=True) must propagate is_degraded=True even though bars exist
        router._cache.clear()
        prov.fail = True
        degraded_res = await reg.execute("get_batch_stock_snapshots", {"ts_codes": ["300308.SZ", "002281.SZ", "300502.SZ"]})
        assert degraded_res.is_degraded is True
        assert degraded_res.data["items"][0]["price"] == pytest.approx(120.0)
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()


def test_compute_fund_flow_20d_guards_missing_amounts_and_lot_units() -> None:
    days = _trading_days_ending(date(2026, 12, 14), 20)

    # Case 1: 19 bars missing amount, 1 bar with real amount (exact live bug that gave vwap=13.66 on 445 stock)
    partial_bars: list[DailyBar] = []
    for idx, d in enumerate(days):
        px = 435.0 + idx * 0.5
        vol = 30_000_000.0
        amt = round(px * vol, 2) if idx == len(days) - 1 else None
        partial_bars.append(
            DailyBar(
                ts_code="300308.SZ",
                trade_date=d,
                open=px - 2.0,
                high=px + 5.0,
                low=px - 5.0,
                close=px,
                pre_close=px - 1.0,
                change_pct=0.2,
                volume=vol,
                amount=amt,
            )
        )
    ff_partial = BuiltinResearchToolProvider._compute_fund_flow_20d(partial_bars)
    assert ff_partial["has_data"] is True
    assert ff_partial["vwap_method"] == "typical_price_vwap"
    assert ff_partial["amount_coverage_days"] == 1
    assert 430.0 <= ff_partial["vwap_20d"] <= 450.0
    # avg_daily_amount_20d uses valid_amts average, NOT dividing 1 day's amount by 20
    assert ff_partial["avg_daily_amount_20d"] == pytest.approx(partial_bars[-1].amount)

    # Case 2: All 20 bars complete with volume in hands (100 shares/lot) -> auto-adjusted by /100
    lot_bars: list[DailyBar] = []
    for idx, d in enumerate(days):
        px = 100.0 + idx * 0.2
        lots = 50_000.0  # 50,000 hands = 5,000,000 shares
        amt = round(px * lots * 100.0, 2)
        lot_bars.append(
            DailyBar(
                ts_code="000001.SZ",
                trade_date=d,
                open=px,
                high=px + 1.0,
                low=px - 1.0,
                close=px,
                pre_close=px,
                change_pct=0.0,
                volume=lots,
                amount=amt,
            )
        )
    ff_lot = BuiltinResearchToolProvider._compute_fund_flow_20d(lot_bars)
    assert ff_lot["vwap_method"] == "amount_volume_lot_adjusted"
    assert 100.0 <= ff_lot["vwap_20d"] <= 105.0

    # Case 3: All 20 bars complete in matching share units -> exact amount/volume VWAP
    clean_bars = [
        DailyBar(
            ts_code="600519.SH",
            trade_date=d,
            open=440.0,
            high=445.0,
            low=435.0,
            close=441.54,
            pre_close=440.0,
            change_pct=0.35,
            volume=1_000_000.0,
            amount=441_540_000.0,
        )
        for d in days
    ]
    ff_clean = BuiltinResearchToolProvider._compute_fund_flow_20d(clean_bars)
    assert ff_clean["vwap_method"] == "amount_volume"
    assert ff_clean["vwap_20d"] == pytest.approx(441.54)

