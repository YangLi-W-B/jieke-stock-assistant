from datetime import date
from pathlib import Path

import polars as pl
import pytest

from app.core.crypto import SecretBox
from app.domain.models import DailyBar, Stock
from app.quant.models import ConditionGroup, ConditionRule
from app.quant.store import QuantStore
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


@pytest.mark.asyncio
async def test_quant_store_versioning_and_parquet_slice_cutoff(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-secret-key"))
    await sqlite.init_db()
    store = QuantStore(sqlite.session_factory)

    saved = await store.upsert_strategy(
        strategy_id="strat_breakout",
        name="放量突破",
        description="测试策略",
        strategy_type="condition",
        condition_group=ConditionGroup(
            logic="AND",
            rules=[ConditionRule(field="change_pct", op=">=", value=3.0)],
        ),
        python_code="",
        live_only=False,
        live_only_reasons=[],
        note="v1 init",
    )
    assert saved.version == 1
    updated = await store.upsert_strategy(
        strategy_id="strat_breakout",
        name="放量突破 v2",
        description="调整阈值",
        strategy_type="condition",
        condition_group=ConditionGroup(
            logic="AND",
            rules=[ConditionRule(field="change_pct", op=">=", value=5.0)],
        ),
        python_code="",
        live_only=False,
        live_only_reasons=[],
        note="raise threshold",
    )
    assert updated.version == 2
    versions = await store.list_strategy_versions("strat_breakout")
    assert [v.version for v in versions] == [2, 1]

    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    await wh.upsert_stocks(
        [Stock(ts_code="600519.SH", symbol="600519", name="贵州茅台", exchange="SH", board="MAIN")]
    )
    await wh.upsert_daily_bars(
        [
            DailyBar(
                ts_code="600519.SH",
                trade_date=date(2026, 1, 5),
                open=1500,
                high=1520,
                low=1490,
                close=1510,
                pre_close=1500,
                change_pct=0.67,
                volume=1000,
                amount=1.5e8,
            ),
            DailyBar(
                ts_code="600519.SH",
                trade_date=date(2026, 1, 6),
                open=1515,
                high=1550,
                low=1510,
                close=1545,
                pre_close=1510,
                change_pct=2.32,
                volume=1500,
                amount=2.3e8,
            ),
        ]
    )
    slice_dir = tmp_path / "slice_1"
    paths = await wh.export_quant_slice(slice_dir, end_date=date(2026, 1, 5), tables=("stocks", "daily_bars"))
    bars_df = pl.read_parquet(paths["daily_bars"])
    assert bars_df.height == 1
    assert bars_df["trade_date"].max() == date(2026, 1, 5)

    cov = await wh.get_coverage_stats()
    assert cov["daily_bars"]["max_date"] == "2026-01-06"
    assert "dragon_tiger_records" in cov and "daily_valuation_snapshots" in cov

    wh.close()
    await sqlite.close()
