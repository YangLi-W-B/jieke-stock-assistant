from datetime import datetime
from zoneinfo import ZoneInfo

from app.domain.models import (
    DataEnvelope,
    NewsItem,
    QuarterlyFinancial,
    RealtimeQuote,
    RevenueSegment,
    Stock,
    StockFinancialReport,
)

TZ = ZoneInfo("Asia/Shanghai")


def test_canonical_models_normalize_and_serialize() -> None:
    stock = Stock(ts_code="sz300308", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT")
    assert stock.ts_code == "300308.SZ"

    q = RealtimeQuote(
        ts_code="sh600519",
        trade_time=datetime(2026, 12, 10, 14, 0, tzinfo=TZ),
        price=1518.0,
        pre_close=1527.47,
        open=1525.0,
        high=1529.0,
        low=1514.0,
        change_pct=-0.62,
        volume=10000,
        amount=15180000.0,
    )
    assert q.ts_code == "600519.SH" and q.turnover_rate is None
    env = DataEnvelope(data=q, provider_id="tencent", fetched_at=q.trade_time, is_degraded=True, degraded_reason="fallback")
    assert env.is_degraded is True

    rep = StockFinancialReport(
        ts_code="300308",
        report_period="2026Q3",
        revenue=189.4e8,
        revenue_yoy=114.2,
        net_profit=39.8e8,
        net_profit_yoy=168.5,
        quarters=[QuarterlyFinancial(period="2026Q3", revenue=67.5e8, net_profit=14.0e8)],
        revenue_segments=[RevenueSegment(name="800G/1.6T光模块", share_pct=68.0, revenue=128.8e8, gross_margin=38.2)],
    )
    news = NewsItem(
        news_id="n1",
        news_type="NOTICE",
        source="cninfo",
        published_at=datetime(2026, 12, 10, 19, 0, tzinfo=TZ),
        title="扩产公告",
        related_codes=["300308.SZ"],
    )
    assert rep.ts_code == "300308.SZ" and news.news_type == "NOTICE"
