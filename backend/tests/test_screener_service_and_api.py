from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.ai.llm_gateway import LlmCompletionResult, LlmUsage
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import DailyBar, Stock
from app.quant.screener_service import ScreenerService
from app.quant.store import QuantStore
from app.quant.subprocess_runner import SubprocessRunner
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


class _FakeGateway:
    async def complete_chat(self, **kwargs):
        if "Python" in str(kwargs.get("messages", "")):
            return LlmCompletionResult(
                provider_id="mock",
                model="mock-1",
                content='{"name":"AI脚本草稿","explanation":"筛选涨幅>=2%的非ST标的","python_code":"def select(ctx):\\n    df = ctx.features_frame().filter(ctx.pl.col(\'change_pct\') >= 2.0)\\n    return [{\'ts_code\': r[\'ts_code\'], \'score\': float(r[\'change_pct\'])} for r in df.to_dicts()]"}',
                usage=LlmUsage(prompt_tokens=100, completion_tokens=60),
            )
        return LlmCompletionResult(
            provider_id="mock",
            model="mock-1",
            content='{"name":"AI策略","explanation":"筛选涨幅大于2%且非ST标的","condition_group":{"logic":"AND","rules":[{"field":"change_pct","op":">=","value":2.0},{"field":"is_st","op":"==","value":false}]}}',
            usage=LlmUsage(prompt_tokens=100, completion_tokens=50),
        )


@pytest.mark.asyncio
async def test_screener_python_subprocess_and_nl_translate_no_auto_exec(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret"))
    await sqlite.init_db()
    store = QuantStore(sqlite.session_factory)
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    await wh.upsert_stocks(
        [
            Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="光模块"),
            Stock(ts_code="600519.SH", symbol="600519", name="贵州茅台", exchange="SH", board="MAIN", industry="白酒"),
        ]
    )
    base = date(2026, 1, 5)
    bars = []
    for i in range(6):
        d = base + timedelta(days=i)
        bars.append(
            DailyBar(
                ts_code="300308.SZ",
                trade_date=d,
                open=100 + i,
                high=102 + i,
                low=99 + i,
                close=101 + i,
                pre_close=100 + i,
                change_pct=3.2,
                volume=2000,
                amount=2e8,
            )
        )
        bars.append(
            DailyBar(
                ts_code="600519.SH",
                trade_date=d,
                open=1500,
                high=1505,
                low=1495,
                close=1500,
                pre_close=1500,
                change_pct=0.0,
                volume=800,
                amount=1.2e8,
            )
        )
    await wh.upsert_daily_bars(bars)

    runner = SubprocessRunner(tmp_path / "tmp_slices")
    svc = ScreenerService(store, wh, runner, _FakeGateway(), TradingCalendar())
    await svc.seed_presets()
    assert len(await svc.list_strategies()) >= 6

    # Run Python strategy inside isolated subprocess
    py_code = (
        "def select(ctx):\n"
        "    df = ctx.features_frame().filter(ctx.pl.col('change_pct') >= 2.0)\n"
        "    return [{'ts_code': r['ts_code'], 'score': float(r['change_pct']), 'matched_reasons': ['涨幅>=2%']} for r in df.to_dicts()]\n"
    )
    res = await svc.run_strategy(draft={"strategy_type": "python", "python_code": py_code, "name": "PY测试"})
    assert [c.ts_code for c in res.candidates] == ["300308.SZ"]
    assert res.candidates[0].name == "中际旭创"
    assert res.validation.live_only is False

    # NL translate returns structured condition without auto-executing
    nl = await svc.translate_natural_language("找涨幅大于2%的非ST股票", target_mode="condition")
    assert nl.auto_executed is False
    assert nl.condition_group is not None
    assert len(nl.condition_group.rules) == 2

    # NL translate in python mode returns draft without auto-executing
    nl_py = await svc.translate_natural_language("写Python脚本找涨幅大于2%", target_mode="python")
    assert nl_py.auto_executed is False
    assert "def select" in nl_py.python_code

    wh.close()
    await sqlite.close()


@pytest.mark.asyncio
async def test_condition_coverage_distinguishes_missing_values_from_zero(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    try:
        calendar = TradingCalendar()
        day = calendar.market_data_day(datetime.now(SHANGHAI_TZ))
        catalog = [Stock(
            ts_code=f"{600000 + idx}.SH", symbol=str(600000 + idx), name=f"株{idx}",
            exchange="SH", board="MAIN",
        ) for idx in range(5582)]
        await wh.upsert_stocks(catalog)
        await wh.upsert_daily_bars([
            DailyBar(
                ts_code=stock.ts_code, trade_date=day, open=10, high=10, low=10,
                close=10, pre_close=10, change_pct=0, volume=1000, amount=10000,
                turnover_rate=0 if idx == 0 else None,
            )
            for idx, stock in enumerate(catalog[:19])
        ])
        svc = ScreenerService(
            QuantStore(sqlite.session_factory), wh, SubprocessRunner(tmp_path / "tmp_slices"),
            _FakeGateway(), calendar,
        )
        result = await svc.run_strategy(draft={
            "condition_group": {"logic": "AND", "rules": [{"field": "turnover_rate", "op": "==", "value": 0}]},
        })
        assert result.total_scanned == result.coverage.daily_bar_count == 19
        assert result.coverage.current_catalog_total == 5582
        assert result.coverage.daily_bar_date == day and result.coverage.incomplete
        assert result.coverage.fields["turnover_rate"] == 1
        assert [c.ts_code for c in result.candidates] == [catalog[0].ts_code]

        empty = await svc.run_strategy(draft={
            "condition_group": {"logic": "OR", "rules": [
                {"field": "main_net_inflow_yi", "op": "==", "value": 0},
                {"field": "change_pct", "op": ">", "value": 1},
            ]},
        })
        assert empty.candidates == [] and empty.coverage.fields["main_net_inflow_yi"] == 0
    finally:
        wh.close()
        await sqlite.close()


class _BadFieldGateway:
    async def complete_chat(self, **kwargs):
        return LlmCompletionResult(
            provider_id="mock",
            model="mock-1",
            content='{"name":"无效字段","explanation":"测试","condition_group":{"logic":"AND","rules":[{"field":"totally_nonexistent_field","op":">","value":1}]}}',
            usage=LlmUsage(prompt_tokens=10, completion_tokens=10),
        )


@pytest.mark.asyncio
async def test_nl_heuristic_20d_return_llm_invalid_fields_fallback_and_dynamic_live_only(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret"))
    await sqlite.init_db()
    store = QuantStore(sqlite.session_factory)
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    await wh.upsert_daily_bars(
        [
            DailyBar(
                ts_code="300308.SZ",
                trade_date=date(2026, 1, 5),
                open=100,
                high=102,
                low=99,
                close=101,
                pre_close=100,
                change_pct=1.0,
                volume=1000,
                amount=1e8,
            )
        ]
    )

    runner = SubprocessRunner(tmp_path / "tmp_slices")
    svc = ScreenerService(store, wh, runner, _BadFieldGateway(), TradingCalendar())
    await svc.seed_presets()

    # I3: preset_lhb_inst_net_buy must dynamically report live_only=True when dragon_tiger_records is empty
    strategies = {s.strategy_id: s for s in await svc.list_strategies()}
    assert strategies["preset_lhb_inst_net_buy"].live_only is True

    # I5: Bad LLM fields fall back cleanly, and "近20日涨幅大于5%" parses to return_20d >= 5.0 (not change_pct)
    nl = await svc.translate_natural_language(
        "筛选均线多头排列、MACD红柱、近20日涨幅大于5%的标的",
        target_mode="condition",
    )
    assert nl.condition_group is not None and len(nl.condition_group.rules) > 0
    fields_used = {r.field: r.value for r in nl.condition_group.rules}
    assert fields_used.get("return_20d") == 5.0
    assert "change_pct" not in fields_used

    wh.close()
    await sqlite.close()


@pytest.mark.asyncio
async def test_screener_ignores_single_stock_latest_date_skew(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret"))
    await sqlite.init_db()
    store = QuantStore(sqlite.session_factory)
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    try:
        stocks = [
            Stock(
                ts_code=f"300{300 + i:03d}.SZ",
                symbol=f"300{300 + i:03d}",
                name=f"测试股{i}",
                exchange="SZ",
                board="CHINEXT",
                industry="光模块",
            )
            for i in range(10)
        ]
        await wh.upsert_stocks(stocks)

        # Full market synced through 2026-01-08 (10 stocks), plus ONLY 1 stock fetched on 2026-01-09
        full_day = date(2026, 1, 8)
        skew_day = date(2026, 1, 9)
        bars: list[DailyBar] = []
        for s in stocks:
            for d in (date(2026, 1, 6), date(2026, 1, 7), full_day):
                bars.append(
                    DailyBar(
                        ts_code=s.ts_code,
                        trade_date=d,
                        open=100.0,
                        high=103.0,
                        low=99.0,
                        close=102.0,
                        pre_close=100.0,
                        change_pct=2.0,
                        volume=1_000_000.0,
                        amount=1e8,
                    )
                )
        bars.append(
            DailyBar(
                ts_code=stocks[0].ts_code,
                trade_date=skew_day,
                open=102.0,
                high=106.0,
                low=101.0,
                close=105.0,
                pre_close=102.0,
                change_pct=2.94,
                volume=1_200_000.0,
                amount=1.26e8,
            )
        )
        await wh.upsert_daily_bars(bars)

        cov = await wh.get_coverage_stats()
        assert cov["daily_bars"]["max_date"] == "2026-01-09"
        assert cov["daily_bars"]["full_market_max_date"] == "2026-01-08"
        assert cov["daily_bars"]["full_market_stock_count"] == 10

        runner = SubprocessRunner(tmp_path / "tmp_slices")
        svc = ScreenerService(store, wh, runner, _FakeGateway(), TradingCalendar())
        res = await svc.run_strategy(
            draft={
                "strategy_type": "condition",
                "name": "全市场防偏斜测试",
                "condition_group": {
                    "logic": "AND",
                    "rules": [{"field": "change_pct", "op": ">=", "value": 1.0}],
                },
            }
        )
        assert res.as_of_date == full_day
        assert res.total_scanned == 10
        assert len(res.candidates) == 10
    finally:
        wh.close()
        await sqlite.close()
