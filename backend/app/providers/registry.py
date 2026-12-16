from __future__ import annotations

from app.domain.models import Capability
from app.providers.akshare_adapter import AkShareProvider
from app.providers.baostock import BaoStockProvider
from app.providers.base import BaseDataProvider
from app.providers.cls_news import ClsNewsProvider
from app.providers.cninfo import CninfoProvider
from app.providers.eastmoney import EastMoneyDirectProvider
from app.providers.sina import SinaQuoteProvider
from app.providers.tencent import TencentQuoteProvider
from app.providers.ths import ThsProvider
from app.providers.tushare_pro import TushareProProvider

# Anti-ban default priorities: Tencent / Sina / BaoStock / CLS first; EastMoney fallback / low-frequency only
DEFAULT_CAPABILITY_PRIORITIES: dict[Capability, list[str]] = {
    Capability.REALTIME_QUOTE: ["tencent", "sina", "eastmoney"],
    Capability.INTRADAY_MINUTE: ["tencent"],
    Capability.DAILY_BAR: ["akshare", "sina", "baostock", "tencent", "tushare"],
    Capability.NEWS_FLASH: ["cls", "sina", "eastmoney"],
    Capability.STOCK_NEWS: ["eastmoney"],
    Capability.STOCK_ANNOUNCEMENTS: ["cninfo", "eastmoney"],
    Capability.STOCK_BASIC: ["akshare", "sina", "eastmoney", "baostock", "tushare"],
    Capability.SECTOR_AND_HEATMAP: ["ths", "eastmoney"],
    Capability.SECTOR_HISTORY: ["ths"],
    Capability.FUND_FLOW: ["ths", "eastmoney"],
    Capability.LIMIT_UP_POOL: ["eastmoney"],
    Capability.DRAGON_TIGER: ["eastmoney", "sina", "akshare"],
    Capability.DRAGON_TIGER_SEATS: ["eastmoney"],
    Capability.FINANCIAL_SUMMARY: ["sina", "eastmoney", "tushare"],
    Capability.STOCK_VALUATION: ["akshare"],
}


def build_default_providers() -> dict[str, BaseDataProvider]:
    instances: list[BaseDataProvider] = [
        TencentQuoteProvider(),
        SinaQuoteProvider(),
        BaoStockProvider(),
        ClsNewsProvider(),
        EastMoneyDirectProvider(),
        AkShareProvider(),
        ThsProvider(),
        CninfoProvider(),
        TushareProProvider(),
    ]
    return {p.provider_id: p for p in instances}
