from datetime import date

import httpx
import pytest
import respx

from app.domain.models import Capability
from app.providers.cls_news import ClsNewsProvider
from app.providers.eastmoney import EastMoneyDirectProvider
from app.providers.registry import DEFAULT_CAPABILITY_PRIORITIES
from app.providers.sina import SinaQuoteProvider
from app.providers.tencent import TencentQuoteProvider


@pytest.mark.asyncio
@respx.mock
async def test_eastmoney_limit_pool_uses_payload_date_and_declared_total() -> None:
    for path in ("/getTopicZBPool", "/getTopicDTPool"):
        respx.get(host="push2ex.eastmoney.com", path=path).mock(return_value=httpx.Response(200, json={"data": None}))
    endpoint = respx.get(host="push2ex.eastmoney.com", path="/getTopicZTPool")
    endpoint.mock(side_effect=[
        httpx.Response(200, json={"data": {"pool": [], "tc": 0}}),
        httpx.Response(200, json={"data": {"qdate": "20261211", "pool": [], "tc": 0}}),
        httpx.Response(200, json={"data": {"qdate": "20261211", "pool": [{"c": "600519"}], "tc": 2}}),
    ])
    provider = EastMoneyDirectProvider()
    requested = date(2026, 12, 12)

    undated = await provider.fetch_limit_up_pool_snapshot(requested)
    assert undated.trade_date is None and not undated.complete_pools
    empty = await provider.fetch_limit_up_pool_snapshot(requested)
    assert empty.trade_date == date(2026, 12, 11) and empty.complete_pools == {"SEALED"}
    partial = await provider.fetch_limit_up_pool_snapshot(requested)
    assert not partial.complete_pools
    assert partial.items[0].trade_date == empty.trade_date and partial.items[0].first_seal_time is None


@pytest.mark.asyncio
@respx.mock
async def test_tencent_and_sina_parse_quotes_to_identical_canonical_model() -> None:
    tc_payload = (
        'v_sz300308="51~中际旭创~300308~162.80~149.85~151.20~384120~201000~183120~162.79~10~0~0~0~0~0~0~0~0'
        '~162.80~20~0~0~0~0~0~0~0~0~0~20261210142318~12.95~8.64~164.50~150.60~162.80/384120/6120000000'
        '~384120~612000~6.80~34.20~~164.50~150.60~9.28~1790.0~1824.0~10.40~179.82~119.88~2.15";'
    )
    respx.get("https://qt.gtimg.cn/q=sz300308").mock(
        return_value=httpx.Response(200, content=tc_payload.encode("gbk"))
    )
    q_tc = (await TencentQuoteProvider().fetch_realtime_quotes(["300308.SZ"]))[0]
    assert q_tc.ts_code == "300308.SZ" and q_tc.price == 162.80 and q_tc.change_pct == 8.64 and q_tc.volume_ratio == 2.15

    sina_payload = (
        'var hq_str_sz300308="中际旭创,151.20,149.85,162.80,164.50,150.60,162.79,162.80,38412000,6120000000,'
        '0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,2026-12-10,14:23:18,00";'
    )
    respx.get("https://hq.sinajs.cn/list=sz300308").mock(
        return_value=httpx.Response(200, content=sina_payload.encode("gbk"))
    )
    q_sina = (await SinaQuoteProvider().fetch_realtime_quotes(["300308.SZ"]))[0]
    assert q_sina.ts_code == q_tc.ts_code and q_sina.price == q_tc.price and q_sina.change_pct == q_tc.change_pct


@pytest.mark.asyncio
@respx.mock
async def test_cls_news_parser_and_default_priorities() -> None:
    respx.get("https://www.cls.cn/nodeapi/updateTelegraphList?app=CailianpressWeb&os=web&rn=5").mock(
        return_value=httpx.Response(
            200,
            json={"data": {"roll_data": [{"id": 101, "title": "光模块需求上调", "content": "1.6T 采购指引增长25%", "ctime": 1765347120, "stock_list": [{"StockID": "sz300308"}]}]}},
        )
    )
    items = await ClsNewsProvider().fetch_news(limit=5)
    assert len(items) == 1 and items[0].related_codes == ["300308.SZ"] and items[0].sentiment_hint == "BULL"

    rt = DEFAULT_CAPABILITY_PRIORITIES[Capability.REALTIME_QUOTE]
    assert rt.index("tencent") < rt.index("sina") < rt.index("eastmoney")
    bars = DEFAULT_CAPABILITY_PRIORITIES[Capability.DAILY_BAR]
    assert bars.index("baostock") < bars.index("tencent")
