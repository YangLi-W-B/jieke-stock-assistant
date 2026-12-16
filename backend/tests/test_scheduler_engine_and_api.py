import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.config import Settings
from app.domain.models import DailyBar, Stock
from app.main import create_app
from app.scheduler.cron import compute_next_run, should_fire_at


def test_trading_calendar_cron_skips_national_day_and_weekends() -> None:
    cal = TradingCalendar()
    # 2026-10-01 to 2026-10-07 is National Day holiday; 2026-10-08 (Thu) is the next trading day!
    holiday_morning = datetime(2026, 10, 1, 8, 50, tzinfo=SHANGHAI_TZ)
    assert should_fire_at("50 8 * * 1-5", "TRADING_DAY_ONLY", cal, holiday_morning) is False

    # Natural day job DOES fire on Oct 1
    assert should_fire_at("50 8 * * *", "CALENDAR_DAY", cal, holiday_morning) is True

    # Next trading-day run after 2026-10-01 08:00 must skip all of Oct 1-7 and land on Oct 8 08:50
    nxt = compute_next_run("50 8 * * 1-5", "TRADING_DAY_ONLY", cal, datetime(2026, 10, 1, 8, 0, tzinfo=SHANGHAI_TZ))
    assert nxt is not None
    assert nxt.date() == date(2026, 10, 8)
    assert (nxt.hour, nxt.minute) == (8, 50)

    # Saturday weekend skip
    sat = datetime(2026, 10, 10, 8, 50, tzinfo=SHANGHAI_TZ)
    assert should_fire_at("50 8 * * *", "TRADING_DAY_ONLY", cal, sat) is False


def test_scheduler_api_presets_manual_screener_snapshot_and_runs(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, enable_poller=False, enable_scheduler=False)
    app = create_app(cfg)
    with TestClient(app) as client:
        c = app.state.container
        base = date(2026, 1, 5)
        asyncio.run(
            c.warehouse.upsert_stocks(
                [Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="光模块")]
            )
        )
        asyncio.run(
            c.warehouse.upsert_daily_bars(
                [
                    DailyBar(
                        ts_code="300308.SZ",
                        trade_date=base + timedelta(days=i),
                        open=100 + i,
                        high=102 + i,
                        low=99 + i,
                        close=101 + i,
                        pre_close=100 + i,
                        change_pct=3.5,
                        volume=4000 + i * 300,
                        amount=4e8,
                    )
                    for i in range(10)
                    if (base + timedelta(days=i)).weekday() < 5
                ]
            )
        )

        # 1. Calendar status endpoint
        r_cal = client.get("/api/scheduler/calendar-status")
        assert r_cal.status_code == 200
        assert "is_trading_day" in r_cal.json() and "next_trading_day" in r_cal.json()

        # 2. 7 preset jobs seeded with computed next_run_at
        r_jobs = client.get("/api/scheduler/jobs")
        assert r_jobs.status_code == 200
        jobs = r_jobs.json()["items"]
        assert len(jobs) == 7
        assert all(j["next_run_at"] for j in jobs if j["enabled"])

        # 3. Manual trigger of SCREENER_SCAN archives daily snapshot & scheduler run log
        r_run = client.post("/api/scheduler/jobs/job_post_screener_scan/run")
        assert r_run.status_code == 200
        run_rec = r_run.json()
        assert run_rec["status"] == "COMPLETED"

        r_snaps = client.get("/api/scheduler/screener-snapshots")
        assert r_snaps.status_code == 200
        assert len(r_snaps.json()["items"]) >= 1

        r_logs = client.get("/api/scheduler/runs")
        assert r_logs.status_code == 200
        assert r_logs.json()["items"][0]["job_id"] == "job_post_screener_scan"

        # 4. Create & delete custom job
        r_create = client.post(
            "/api/scheduler/jobs",
            json={
                "name": "自定义周末复盘",
                "job_type": "WORKFLOW_RUN",
                "cron_expr": "0 10 * * 6",
                "calendar_mode": "WEEKLY_REVIEW",
                "config": {"workflow_id": "tpl_post_market_review"},
                "enabled": True,
            },
        )
        assert r_create.status_code == 200
        jid = r_create.json()["job_id"]
        assert client.delete(f"/api/scheduler/jobs/{jid}").status_code == 200
