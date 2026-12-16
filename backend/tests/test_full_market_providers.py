import re

import httpx
import pytest
import respx

from app.domain.models import Capability
from app.providers.eastmoney import EastMoneyDirectProvider
from app.providers.sina import SinaQuoteProvider
from app.providers.tencent import TencentQuoteProvider


@pytest.mark.asyncio
@respx.mock
async def test_eastmoney_follows_302_redirect_and_paginates_spot_snapshot() -> None:
    p1_rows = [
        {
            "f12": "600519",
            "f14": "贵州茅台",
            "f2": 1520.0,
            "f3": 1.33,
            "f5": 35000,
            "f6": 5320000000.0,
            "f8": 0.28,
            "f10": 1.15,
            "f15": 1530.0,
            "f16": 1505.0,
            "f17": 1510.0,
            "f18": 1500.0,
            "f20": 1906000000000.0,
            "f21": 1906000000000.0,
            "f9": 22.1,
            "f23": 8.2,
            "f100": "酿酒行业",
        }
    ]
    p2_rows = [
        {
            "f12": "300308",
            "f14": "中际旭创",
            "f2": 180.0,
            "f3": 20.0,
            "f5": 120000,
            "f6": 2160000000.0,
            "f8": 4.5,
            "f10": 2.4,
            "f15": 180.0,
            "f16": 155.0,
            "f17": 156.0,
            "f18": 150.0,
            "f20": 200000000000.0,
            "f21": 195000000000.0,
            "f9": 34.2,
            "f23": 10.4,
            "f100": "通信设备",
        }
    ]

    def _redirect_handler(request: httpx.Request) -> httpx.Response:
        loc = str(request.url).replace("https://push2.eastmoney.com", "//push2delay.eastmoney.com")
        return httpx.Response(302, headers={"location": loc})

    def _delay_handler(request: httpx.Request) -> httpx.Response:
        pn = int(request.url.params.get("pn", "1"))
        if pn == 1:
            return httpx.Response(200, json={"data": {"total": 150, "diff": p1_rows}})
        if pn == 2:
            return httpx.Response(200, json={"data": {"total": 150, "diff": p2_rows}})
        return httpx.Response(200, json={"data": {"total": 150, "diff": []}})

    respx.get(re.compile(r"https://push2\.eastmoney\.com/api/qt/clist/get.*")).mock(side_effect=_redirect_handler)
    respx.get(re.compile(r"https://push2delay\.eastmoney\.com/api/qt/clist/get.*")).mock(side_effect=_delay_handler)

    prov = EastMoneyDirectProvider()
    snap = await prov.fetch_market_spot_snapshot()
    assert len(snap) == 2
    by_code = {s.ts_code: (s, q) for s, q in snap}
    assert "600519.SH" in by_code and "300308.SZ" in by_code
    s_mt, q_mt = by_code["600519.SH"]
    assert s_mt.industry == "酿酒行业"
    assert s_mt.total_mv == 1906000000000.0
    assert q_mt.price == 1520.0
    assert q_mt.turnover_rate == 0.28
    assert by_code["300308.SZ"][1].is_limit_up is True


@pytest.mark.asyncio
@respx.mock
async def test_sina_stock_basic_and_spot_snapshot_pagination() -> None:
    assert Capability.STOCK_BASIC in SinaQuoteProvider.capabilities

    page1 = [
        {
            "symbol": "sh600519",
            "code": "600519",
            "name": "贵州茅台",
            "trade": "1520.00",
            "changepercent": 1.33,
            "settlement": "1500.00",
            "open": "1510.00",
            "high": "1530.00",
            "low": "1505.00",
            "volume": 3500000,
            "amount": 5320000000,
            "per": 22.1,
            "pb": 8.2,
            "mktcap": 190600000.0,  # 万元
            "nmc": 190600000.0,
            "turnoverratio": 0.28,
        },
        {
            "symbol": "bj920113",
            "code": "920113",
            "name": "N邦泽",
            "trade": "44.07",
            "changepercent": 35.52,
            "settlement": "32.52",
            "open": "47.44",
            "high": "50.12",
            "low": "44.02",
            "volume": 8121388,
            "amount": 387186975,
            "per": 14.4,
            "pb": 3.8,
            "mktcap": 276224.46,
            "nmc": 37459.5,
            "turnoverratio": 95.55,
        },
    ]

    respx.get(re.compile(r"https://vip\.stock\.finance\.sina\.com\.cn/quotes_service/api/json_v2\.php/Market_Center\.getHQNodeData.*")).mock(
        return_value=httpx.Response(200, json=page1)
    )

    prov = SinaQuoteProvider()
    snap = await prov.fetch_market_spot_snapshot()
    assert len(snap) == 2
    by_code = {s.ts_code: (s, q) for s, q in snap}
    assert by_code["600519.SH"][0].total_mv == pytest.approx(190600000.0 * 10000.0)
    assert by_code["600519.SH"][1].price == 1520.0
    assert by_code["920113.BJ"][0].board == "BSE"

    basics = await prov.fetch_stock_basic()
    assert {s.ts_code for s in basics} == {"600519.SH", "920113.BJ"}


@pytest.mark.asyncio
@respx.mock
async def test_tencent_concurrent_batches_tolerate_single_batch_failure() -> None:
    codes = [f"{600000 + i:06d}.SH" for i in range(610)]  # 3 batches: 300 + 300 + 10
    seen_calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_calls
        seen_calls += 1
        q_val = str(request.url).split("/q=", 1)[1] if "/q=" in str(request.url) else ""
        syms = [s for s in q_val.split(",") if s]
        if len(syms) == 10:
            return httpx.Response(502, text="bad gateway")
        lines = []
        for s in syms:
            parts = [""] * 52
            parts[1] = f"股{s[-4:]}"
            parts[3] = "12.34"
            parts[4] = "12.00"
            parts[5] = "12.10"
            parts[6] = "1000"
            parts[32] = "2.83"
            parts[33] = "12.50"
            parts[34] = "12.00"
            parts[37] = "1234"
            parts[38] = "1.5"
            lines.append(f'v_{s}="{"~".join(parts)}";')
        return httpx.Response(200, content="\n".join(lines).encode("gbk"))

    respx.get(re.compile(r"https://qt\.gtimg\.cn/q=.*")).mock(side_effect=_handler)
    prov = TencentQuoteProvider()
    try:
        quotes = await prov.fetch_realtime_quotes(codes)
        assert seen_calls == 3
        assert len(quotes) == 600
    finally:
        await prov.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_sina_concurrent_batches_tolerate_single_batch_failure() -> None:
    codes = [f"{600000 + i:06d}.SH" for i in range(610)]  # 3 batches: 300 + 300 + 10
    seen_calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_calls
        seen_calls += 1
        q_val = str(request.url).split("/list=", 1)[1] if "/list=" in str(request.url) else ""
        syms = [s for s in q_val.split(",") if s]
        if len(syms) == 10:
            return httpx.Response(502, text="bad gateway")
        lines = []
        for s in syms:
            parts = ["0"] * 33
            parts[0] = f"股{s[-4:]}"
            parts[1] = "12.10"
            parts[2] = "12.00"
            parts[3] = "12.34"
            parts[4] = "12.50"
            parts[5] = "12.00"
            parts[8] = "100000"
            parts[9] = "12340000"
            parts[30] = "2026-12-12"
            parts[31] = "10:15:00"
            lines.append(f'var hq_str_{s}="{",".join(parts)}";')
        return httpx.Response(200, content="\n".join(lines).encode("gbk"))

    respx.get(re.compile(r"https://hq\.sinajs\.cn/list=.*")).mock(side_effect=_handler)
    prov = SinaQuoteProvider()
    try:
        quotes = await prov.fetch_realtime_quotes(codes)
        assert seen_calls == 3
        assert len(quotes) == 600
    finally:
        await prov.aclose()
