import asyncio
from datetime import date

import pytest

from app.core.crypto import SecretBox
from app.domain.models import DailyBar, Stock
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


@pytest.mark.asyncio
async def test_sqlite_provider_encryption_and_watchlist(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "app.db", SecretBox("test-key"))
    await store.init_db()
    await store.upsert_provider_config("tushare", enabled=True, secret_config={"token": "raw-secret-9999"})
    raw_cipher = await store.get_raw_encrypted_secret("tushare")
    assert "raw-secret-9999" not in raw_cipher

    decrypted = await store.get_provider_config("tushare", decrypt=True)
    assert decrypted is not None and decrypted["config"]["token"] == "raw-secret-9999"
    assert decrypted["config_masked"]["token"].endswith("9999")

    await store.add_watchlist_item("sz300308", group_name="核心主线", note="突破20日线")
    items = await store.list_watchlist("核心主线")
    assert len(items) == 1 and items[0]["ts_code"] == "300308.SZ"
    await store.close()


@pytest.mark.asyncio
async def test_duckdb_concurrent_reads_and_serialized_writes(tmp_path) -> None:
    # Review Focus #3: concurrent reads & writes serialize cleanly with zero DuckDB lock conflicts
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    await wh.upsert_stocks([
        Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="光模块")
    ])
    bars1 = [
        DailyBar(
            ts_code="300308.SZ", trade_date=date(2026, 12, d), open=150, high=160, low=149,
            close=155 + d, pre_close=150, change_pct=2.0, volume=1000, amount=155000, adj_factor=1.0,
        )
        for d in range(1, 6)
    ]
    bars2 = [
        DailyBar(
            ts_code="300308.SZ", trade_date=date(2026, 12, d), open=160, high=165, low=158,
            close=160 + d, pre_close=158, change_pct=1.5, volume=1200, amount=190000, adj_factor=1.0,
        )
        for d in range(6, 11)
    ]
    await asyncio.gather(
        wh.upsert_daily_bars(bars1),
        wh.upsert_daily_bars(bars2),
        wh.query_daily_bars("300308.SZ"),
        wh.query_stocks(search="旭创"),
    )
    res = await wh.query_daily_bars("300308.SZ")
    assert len(res) == 10
    stats = await wh.get_coverage_stats()
    assert stats["daily_bars"]["rows"] == 10
    wh.close()
