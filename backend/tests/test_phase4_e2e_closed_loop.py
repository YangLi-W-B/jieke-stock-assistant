import asyncio
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.models import DailyBar, Stock
from app.main import create_app


def _seed_breakout_bars(ts_code: str, start_day: date, count: int = 25) -> list[DailyBar]:
    bars: list[DailyBar] = []
    cur = start_day
    while len(bars) < count:
        if cur.weekday() < 5:
            idx = len(bars)
            if idx < count - 1:
                bars.append(
                    DailyBar(
                        ts_code=ts_code,
                        trade_date=cur,
                        open=99.0 + (idx % 3) * 0.3,
                        high=101.5,
                        low=98.5,
                        close=100.0 + (idx % 3) * 0.2,
                        pre_close=100.0,
                        change_pct=0.2,
                        volume=1000.0,
                        amount=1.0e8,
                    )
                )
            else:
                # Final bar breaks 20-day high on 3x volume with +6.5% gain
                bars.append(
                    DailyBar(
                        ts_code=ts_code,
                        trade_date=cur,
                        open=101.0,
                        high=108.5,
                        low=100.8,
                        close=107.2,
                        pre_close=100.65,
                        change_pct=6.51,
                        volume=3200.0,
                        amount=3.4e8,
                    )
                )
        cur += timedelta(days=1)
    return bars


def test_phase4_e2e_closed_loop_scheduler_screener_dag_report_watchlist(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, enable_poller=False, enable_scheduler=False)
    app = create_app(cfg)
    target_code = "688981.SH"

    with TestClient(app) as client:
        c = app.state.container
        asyncio.run(
            c.warehouse.upsert_stocks(
                [
                    Stock(
                        ts_code=target_code,
                        symbol="688981",
                        name="中芯国际",
                        exchange="SH",
                        board="STAR",
                        industry="半导体",
                    )
                ]
            )
        )
        asyncio.run(c.warehouse.upsert_daily_bars(_seed_breakout_bars(target_code, date(2026, 2, 2), count=25)))

        # Confirm target_code is not in watchlist before workflow runs
        wl_before = {item["ts_code"] for item in client.get("/api/watchlist").json()["items"]}
        assert target_code not in wl_before

        # 1. Trigger scheduled SCREENER_SCAN job -> archives daily screener snapshot containing 688981.SH
        r_scan = client.post("/api/scheduler/jobs/job_post_screener_scan/run")
        assert r_scan.status_code == 200
        assert r_scan.json()["status"] == "COMPLETED"

        snaps = client.get("/api/scheduler/screener-snapshots").json()["items"]
        assert len(snaps) >= 1
        snap_codes = {cand["ts_code"] for cand in snaps[0]["candidates"]}
        assert target_code in snap_codes

        # 2. Create full DAG workflow: trigger -> (data_fetch || screener) -> condition -> (python transform | skipped branch) -> output_notify
        graph = {
            "nodes": [
                {
                    "id": "trig",
                    "type": "trigger",
                    "label": "收盘触发",
                    "position": {"x": 0, "y": 100},
                    "config": {"default_ts_code": target_code},
                },
                {
                    "id": "fetch",
                    "type": "data_fetch",
                    "label": "拉取个股与快讯事实",
                    "position": {"x": 220, "y": 20},
                    "config": {"datasets": ["stock_bundle", "news"]},
                },
                {
                    "id": "scr",
                    "type": "screener",
                    "label": "20日突破选股",
                    "position": {"x": 220, "y": 200},
                    "config": {"strategy_id": "preset_vol_breakout_20d"},
                },
                {
                    "id": "cond",
                    "type": "condition",
                    "label": "检查候选股数量",
                    "position": {"x": 460, "y": 200},
                    "config": {"expression": "scr.candidate_count >= 1"},
                },
                {
                    "id": "tr_yes",
                    "type": "transform",
                    "label": "Python 汇总候选池",
                    "position": {"x": 700, "y": 120},
                    "config": {
                        "mode": "python",
                        "python_code": (
                            "def transform(inputs):\n"
                            "    codes = inputs.get('scr', {}).get('codes', [])\n"
                            "    return {'output': 'Python命中标的: ' + ', '.join(codes), 'data': {'count': len(codes)}}\n"
                        ),
                    },
                },
                {
                    "id": "tr_no",
                    "type": "transform",
                    "label": "空仓兜底分支",
                    "position": {"x": 700, "y": 290},
                    "config": {"mode": "template", "template": "今日无命中标的"},
                },
                {
                    "id": "out",
                    "type": "output_notify",
                    "label": "归档研报并入观察池",
                    "position": {"x": 960, "y": 120},
                    "config": {
                        "title_template": "E2E 收盘突破研报",
                        "category": "e2e_review",
                        "archive_report": True,
                        "add_to_watchlist": True,
                        "watchlist_group": "AI工作流精选",
                        "watchlist_top_n": 3,
                        "notify_external": False,
                    },
                },
            ],
            "edges": [
                {"id": "e1", "source": "trig", "target": "fetch"},
                {"id": "e2", "source": "trig", "target": "scr"},
                {"id": "e3", "source": "scr", "target": "cond"},
                {"id": "e4", "source": "cond", "target": "tr_yes", "source_handle": "true"},
                {"id": "e5", "source": "cond", "target": "tr_no", "source_handle": "false"},
                {"id": "e6", "source": "fetch", "target": "out"},
                {"id": "e7", "source": "tr_yes", "target": "out"},
            ],
        }

        r_create = client.post("/api/workflows", json={"name": "E2E 闭环测试流", "graph": graph})
        assert r_create.status_code == 200
        wf_id = r_create.json()["workflow"]["workflow_id"]

        # 3. Execute DAG synchronously via REST API
        r_exec = client.post(
            f"/api/workflows/{wf_id}/run?wait=true",
            json={"trigger_input": {"ts_code": target_code}},
        )
        assert r_exec.status_code == 200
        run = r_exec.json()
        assert run["status"] == "COMPLETED", f"run failed: {run.get('error')} | states={run.get('node_states')}"
        assert run["report_id"]

        states = run["node_states"]
        for nid in ("trig", "fetch", "scr", "cond", "tr_yes", "out"):
            assert states[nid]["status"] == "COMPLETED", f"Expected {nid} COMPLETED, got {states[nid]}"
        assert states["tr_no"]["status"] == "SKIPPED"

        # 4. Archived report is persisted and queryable via REST
        reports = client.get("/api/workflows/reports").json()["items"]
        matched_rep = next((r for r in reports if r["report_id"] == run["report_id"]), None)
        assert matched_rep is not None
        assert matched_rep["title"] == "E2E 收盘突破研报"
        assert target_code in matched_rep["related_codes"]
        assert f"Python命中标的: {target_code}" in matched_rep["content_markdown"]

        # 5. Watchlist received top screened candidate automatically
        wl_after = client.get("/api/watchlist").json()["items"]
        added_item = next((item for item in wl_after if item["ts_code"] == target_code), None)
        assert added_item is not None
        assert added_item["group_name"] == "AI工作流精选"

        # 6. Schedule & manually run the workflow via TradingCalendarScheduler (WORKFLOW_RUN)
        r_job = client.post(
            "/api/scheduler/jobs",
            json={
                "name": "定时触发E2E闭环流",
                "job_type": "WORKFLOW_RUN",
                "cron_expr": "0 16 * * 1-5",
                "calendar_mode": "TRADING_DAY_ONLY",
                "config": {"workflow_id": wf_id, "trigger_input": {"ts_code": target_code}},
                "enabled": True,
            },
        )
        assert r_job.status_code == 200
        jid = r_job.json()["job_id"]

        r_jrun = client.post(f"/api/scheduler/jobs/{jid}/run")
        assert r_jrun.status_code == 200
        assert r_jrun.json()["status"] == "COMPLETED"
