import asyncio
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.models import DailyBar, Stock
from app.main import create_app


def test_backtest_api_blocks_live_only_runs_isolated_job_and_powers_ai_tools(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, enable_poller=False)
    app = create_app(cfg)
    with TestClient(app) as client:
        c = app.state.container
        base = date(2026, 1, 5)
        bars = []
        for i in range(32):
            d = base + timedelta(days=i)
            if d.weekday() >= 5:
                continue
            bars.append(
                DailyBar(
                    ts_code="300308.SZ",
                    trade_date=d,
                    open=100 + i,
                    high=102 + i,
                    low=99 + i,
                    close=101 + i,
                    pre_close=100 + i,
                    change_pct=2.5,
                    volume=3000 + i * 50,
                    amount=3e8,
                )
            )
            bars.append(
                DailyBar(
                    ts_code="600519.SH",
                    trade_date=d,
                    open=1500,
                    high=1510,
                    low=1490,
                    close=1505,
                    pre_close=1500,
                    change_pct=0.3,
                    volume=1000,
                    amount=1.5e8,
                )
            )
        asyncio.run(
            c.warehouse.upsert_stocks(
                [
                    Stock(
                        ts_code="300308.SZ",
                        symbol="300308",
                        name="中际旭创",
                        exchange="SZ",
                        board="CHINEXT",
                        industry="光模块",
                        concepts=["算力CPO"],
                    ),
                    Stock(
                        ts_code="600519.SH",
                        symbol="600519",
                        name="贵州茅台",
                        exchange="SH",
                        board="MAIN",
                        industry="白酒",
                        concepts=["大消费"],
                    ),
                ]
            )
        )
        asyncio.run(c.warehouse.upsert_daily_bars(bars))

        # 1. live_only preset strategy MUST be rejected by /api/backtest/runs with HTTP 400
        resp_bad = client.post(
            "/api/backtest/runs",
            json={
                "strategy_id": "preset_hot_concept_momentum",
                "start_date": "2026-01-05",
                "end_date": "2026-02-05",
            },
        )
        assert resp_bad.status_code == 400
        detail = resp_bad.json()["detail"]
        assert "live_only" in detail or "不支持历史回测" in detail or "概念" in detail

        # 2. Backtestable strategy runs inside isolated subprocess and completes
        resp_ok = client.post(
            "/api/backtest/runs?wait=true",
            json={
                "strategy_id": "preset_vol_breakout_20d",
                "start_date": "2026-01-05",
                "end_date": "2026-02-05",
                "initial_cash": 500000,
            },
        )
        assert resp_ok.status_code == 200
        run = resp_ok.json()
        assert run["status"] == "COMPLETED"
        assert "total_return_pct" in run["metrics"]
        assert len(run["equity_curve"]) >= 5

        # 3. Screener REST endpoints work end-to-end
        resp_fields = client.get("/api/screener/fields")
        assert resp_fields.status_code == 200
        assert len(resp_fields.json()["fields"]) >= 15

        # 4. Phase 2 stubbed AI tools now return live Screener & Backtest data
        t_screen = asyncio.run(c.tool_registry.execute("run_saved_screener", {"strategy_name": "放量突破"}))
        assert t_screen.data.get("status") != "phase3_pending"
        assert t_screen.data["coverage"]["daily_bar_count"] == t_screen.data["total_scanned"]
        assert t_screen.is_degraded == t_screen.data["coverage"]["incomplete"]
        assert t_screen.as_of == t_screen.data["as_of_date"]

        t_bt = asyncio.run(c.tool_registry.execute("query_backtest_report", {"strategy_name": "放量突破"}))
        assert t_bt.data.get("status") != "phase3_pending"
        assert t_bt.data["run_id"] == run["run_id"]
        assert t_bt.is_degraded is False


def test_run_id_validation_slice_cleanup_and_strict_ai_tool_lookup(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, enable_poller=False)
    app = create_app(cfg)
    with TestClient(app) as client:
        c = app.state.container
        base = date(2026, 1, 5)
        bars = [
            DailyBar(
                ts_code="300308.SZ",
                trade_date=base + timedelta(days=i),
                open=100 + i,
                high=102 + i,
                low=99 + i,
                close=101 + i,
                pre_close=100 + i,
                change_pct=2.0,
                volume=3000,
                amount=3e8,
            )
            for i in range(10)
            if (base + timedelta(days=i)).weekday() < 5
        ]
        asyncio.run(
            c.warehouse.upsert_stocks(
                [Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT")]
            )
        )
        asyncio.run(c.warehouse.upsert_daily_bars(bars))

        # I2: Path traversal run_id rejected with 400
        resp_trav = client.post(
            "/api/backtest/runs",
            json={
                "run_id": "../escape",
                "strategy_id": "preset_vol_breakout_20d",
                "start_date": "2026-01-05",
                "end_date": "2026-01-14",
            },
        )
        assert resp_trav.status_code == 400

        # Duplicate run_id rejected with 400 instead of 500
        resp_1 = client.post(
            "/api/backtest/runs?wait=true",
            json={
                "run_id": "bt_unique_1",
                "strategy_id": "preset_vol_breakout_20d",
                "start_date": "2026-01-05",
                "end_date": "2026-01-14",
            },
        )
        assert resp_1.status_code == 200
        resp_dup = client.post(
            "/api/backtest/runs",
            json={
                "run_id": "bt_unique_1",
                "strategy_id": "preset_vol_breakout_20d",
                "start_date": "2026-01-05",
                "end_date": "2026-01-14",
            },
        )
        assert resp_dup.status_code == 400

        # I1: Non-matching strategy_name must return not_found, NOT silently return another strategy
        t_screen_miss = asyncio.run(
            c.tool_registry.execute("run_saved_screener", {"strategy_name": "完全不存在的策略XYZ"})
        )
        assert t_screen_miss.data.get("status") == "not_found"
        t_bt_miss = asyncio.run(
            c.tool_registry.execute("query_backtest_report", {"strategy_name": "完全不存在的策略XYZ"})
        )
        assert t_bt_miss.data.get("status") == "not_found"
