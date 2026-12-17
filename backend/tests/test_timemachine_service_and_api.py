from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app.ai.llm_gateway import LlmCompletionResult, LlmUsage
from app.core.calendar import SHANGHAI_TZ
from app.core.config import Settings
from app.domain.models import Capability, DailyBar, DataEnvelope, NewsItem, Stock
from app.main import create_app


def _make_bars(
    ts_code: str,
    start: date,
    count: int,
    *,
    base_price: float = 20.0,
    drift: float = 0.004,
    spike_at: int = -1,
    post_drift: float = 0.015,
    post_start_idx: int = 9999,
) -> list[DailyBar]:
    bars: list[DailyBar] = []
    cur = start
    price = base_price
    while len(bars) < count:
        if cur.weekday() < 5:
            idx = len(bars)
            step = post_drift if idx >= post_start_idx else drift
            if spike_at >= 0 and abs(idx - spike_at) <= 2:
                step = 0.045
                vol = 600_000.0
            else:
                vol = 150_000.0 + (idx % 5) * 10_000.0
            pre = price
            close = round(pre * (1.0 + step), 2)
            open_p = round(pre * (1.0 + step * 0.25), 2)
            high = round(max(open_p, close) * 1.015, 2)
            low = round(min(open_p, close) * 0.985, 2)
            chg = round((close / pre - 1.0) * 100.0, 2)
            bars.append(
                DailyBar(
                    ts_code=ts_code,
                    trade_date=cur,
                    open=open_p,
                    high=high,
                    low=low,
                    close=close,
                    pre_close=pre,
                    change_pct=chg,
                    volume=vol,
                    amount=round(close * vol, 2),
                    turnover_rate=2.5,
                    adj_factor=1.0,
                )
            )
            price = close
        cur += timedelta(days=1)
    return bars


def _seed_app_bars(app, *, extra_stocks: bool = True) -> None:
    c = app.state.container

    async def _run() -> None:
        stocks = [
            Stock(
                ts_code="300308.SZ",
                symbol="300308",
                name="中际旭创",
                exchange="SZ",
                board="CHINEXT",
                industry="光模块",
                concepts=["CPO概念", "AI算力"],
            ),
            Stock(
                ts_code="300502.SZ",
                symbol="300502",
                name="新易盛",
                exchange="SZ",
                board="CHINEXT",
                industry="光模块",
                concepts=["CPO概念", "AI算力"],
            ),
        ]
        if extra_stocks:
            stocks.append(
                Stock(
                    ts_code="002371.SZ",
                    symbol="002371",
                    name="北方华创",
                    exchange="SZ",
                    board="MAIN",
                    industry="半导体",
                    concepts=["半导体设备"],
                )
            )
        await c.warehouse.upsert_stocks(stocks)
        b1 = _make_bars("300308.SZ", date(2023, 1, 3), 260, base_price=40.0, spike_at=180, post_start_idx=181, post_drift=0.012)
        b2 = _make_bars("300502.SZ", date(2023, 1, 3), 260, base_price=35.0, spike_at=75, post_start_idx=76, post_drift=0.011)
        await c.warehouse.upsert_daily_bars(b1 + b2)
        if extra_stocks:
            b3 = _make_bars("002371.SZ", date(2023, 1, 3), 260, base_price=240.0, spike_at=65, post_start_idx=66, post_drift=-0.008)
            await c.warehouse.upsert_daily_bars(b3)
        c.analog_engine.cache.invalidate()

    asyncio.run(_run())


def _stub_offline_router(
    app,
    *,
    daily_bars_by_code: dict[str, list[DailyBar]] | None = None,
    notices: list[NewsItem] | None = None,
    fail_notices: bool = False,
) -> None:
    c = app.state.container
    bar_map = daily_bars_by_code or {}
    notice_list = notices or []

    async def _fake_fetch(cap: Capability, method_name: str, *args: Any, **kwargs: Any) -> DataEnvelope[Any]:
        if cap == Capability.STOCK_ANNOUNCEMENTS:
            if fail_notices:
                raise TimeoutError("cninfo timeout")
            return DataEnvelope(data=notice_list, provider_id="mock_cninfo", fetched_at=datetime.now(SHANGHAI_TZ))
        if cap == Capability.DAILY_BAR:
            code = str(args[0]) if args else ""
            if code in bar_map:
                return DataEnvelope(data=bar_map[code], provider_id="mock_daily", fetched_at=datetime.now(SHANGHAI_TZ))
        raise RuntimeError(f"offline stub: {cap}:{method_name}")

    c.router.fetch = AsyncMock(side_effect=_fake_fetch)  # type: ignore[method-assign]


def test_blind_drill_zero_leakage_before_reveal_and_cutoff_analog_on_reveal(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, access_token=None, enable_poller=False, enable_scheduler=False)
    app = create_app(settings)
    with TestClient(app) as client:
        _seed_app_bars(app)
        _stub_offline_router(
            app,
            notices=[
                NewsItem(
                    news_id="n1",
                    news_type="NOTICE",
                    source="巨潮资讯",
                    published_at=datetime(2023, 9, 15, 18, 0, tzinfo=SHANGHAI_TZ),
                    title="中际旭创(300308)：2023年业绩预告",
                    content="https://static.cninfo.com.cn/finalpage/2023-09-15/1.PDF",
                    related_codes=["300308.SZ"],
                )
            ],
        )

        # Public scenarios expose zero spoilers
        sc_resp = client.get("/api/timemachine/drills/scenarios")
        assert sc_resp.status_code == 200
        scenarios = sc_resp.json()["items"]
        assert len(scenarios) == 8
        assert "300308" not in sc_resp.text and "2024" not in sc_resp.text

        # Start a blind random drill
        start_resp = client.post("/api/timemachine/drills/start", json={"mode": "random", "blind_mode": True, "window_size": 20})
        assert start_resp.status_code == 200
        d = start_resp.json()
        assert d["status"] == "pending"
        assert d["blind_mode"] is True
        assert d["counts_for_stats"] is True
        assert d["ts_code"] is None
        assert d["stock_name"] is None
        assert d["as_of_date"] is None
        assert d["future_bars"] is None
        assert d["actual_return_pct"] is None
        assert d["analog_summary"] is None
        assert d["price_scaled"] is True
        assert d["display_name"].startswith("盲测标的 #")
        assert d["bars"][-1]["close"] == 100.0
        assert d["bars"][-1]["display_date"] == "T0"
        assert d["bars"][-1]["trade_date"] is None

        # Reveal drill
        drill_id = d["drill_id"]
        rev_resp = client.post(
            f"/api/timemachine/drills/{drill_id}/reveal",
            json={
                "horizon": 10,
                "prediction": "BULLISH",
                "rationale": "放量站上均线",
                "setup_tags": ["放量突破"],
            },
        )
        assert rev_resp.status_code == 200
        rev = rev_resp.json()
        assert rev["status"] == "revealed"
        assert rev["price_scaled"] is False
        assert rev["ts_code"] is not None
        assert rev["stock_name"] is not None
        assert rev["as_of_date"] is not None
        assert rev["future_bars"] is not None and len(rev["future_bars"]) >= 10
        assert rev["note_id"] is not None

        # Strict cutoff_date check on revealed analog summary
        analog = rev["analog_summary"]
        if analog and analog.get("available"):
            for case in analog.get("cases", []):
                assert case["forward_end_date"] <= rev["as_of_date"]

        # Linked review note created
        notes_resp = client.get("/api/timemachine/notes?note_type=drill")
        assert notes_resp.status_code == 200
        assert notes_resp.json()["total"] == 1


def test_reveal_idempotent_no_duplicate_notes_or_stat_inflation(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, access_token=None, enable_poller=False, enable_scheduler=False)
    app = create_app(settings)
    with TestClient(app) as client:
        # Provide classic scenario bars via on-demand stub
        classic_bars = _make_bars("300059.SZ", date(2024, 3, 1), 220, base_price=12.0, spike_at=135, post_start_idx=136, post_drift=0.03)
        _stub_offline_router(app, daily_bars_by_code={"300059.SZ": classic_bars}, fail_notices=True)

        s1 = client.post(
            "/api/timemachine/drills/start",
            json={"mode": "classic", "scenario_id": "classic_policy_reversal", "blind_mode": True},
        )
        assert s1.status_code == 200
        d1 = s1.json()
        assert d1["is_repeat"] is False
        assert d1["counts_for_stats"] is True

        r1 = client.post(
            f"/api/timemachine/drills/{d1['drill_id']}/reveal",
            json={"horizon": 10, "prediction": "BULLISH", "rationale": "政策反转", "setup_tags": ["政策反转"]},
        )
        assert r1.status_code == 200
        first_note_id = r1.json()["note_id"]

        # Double-reveal same drill_id must be idempotent
        r2 = client.post(
            f"/api/timemachine/drills/{d1['drill_id']}/reveal",
            json={"horizon": 10, "prediction": "BEARISH", "rationale": "改口", "setup_tags": ["误判"]},
        )
        assert r2.status_code == 200
        assert r2.json()["prediction"] == "BULLISH"
        assert r2.json()["note_id"] == first_note_id

        # Only 1 note and 1 drill counted
        assert client.get("/api/timemachine/notes").json()["total"] == 1
        st = client.get("/api/timemachine/stats?blind_only=true").json()
        assert st["total_drills"] == 1

        # Replaying the same classic scenario must mark is_repeat=True & counts_for_stats=False
        s2 = client.post(
            "/api/timemachine/drills/start",
            json={"mode": "classic", "scenario_id": "classic_policy_reversal", "blind_mode": True},
        )
        assert s2.status_code == 200
        d2 = s2.json()
        assert d2["is_repeat"] is True
        assert d2["counts_for_stats"] is False
        client.post(
            f"/api/timemachine/drills/{d2['drill_id']}/reveal",
            json={"horizon": 10, "prediction": "BULLISH", "rationale": "二刷"},
        )
        assert client.get("/api/timemachine/stats?blind_only=true").json()["total_drills"] == 1
        assert client.get("/api/timemachine/stats?blind_only=false").json()["total_drills"] == 2


def test_zero_llm_calls_on_core_flow_and_unconfigured_coach_returns_400(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, access_token=None, enable_poller=False, enable_scheduler=False)
    app = create_app(settings)
    with TestClient(app) as client:
        _seed_app_bars(app)
        _stub_offline_router(app)
        c = app.state.container

        orig_complete = c.llm_gateway.complete_chat
        spy = AsyncMock(side_effect=orig_complete)
        c.llm_gateway.complete_chat = spy  # type: ignore[method-assign]

        # Run entire core flow: scopes, analog search, scenarios, start, reveal, notes CRUD, export, stats
        assert client.get("/api/timemachine/analog/scopes").status_code == 200
        analog_resp = client.post(
            "/api/timemachine/analog/search",
            json={"ts_code": "300308.SZ", "window_size": 20, "scope": "all", "horizon": 10, "top_k": 10},
        )
        assert analog_resp.status_code == 200
        analog_data = analog_resp.json()
        assert len(analog_data["cases"]) >= 1

        assert client.get("/api/timemachine/drills/scenarios").status_code == 200
        d = client.post("/api/timemachine/drills/start", json={"mode": "random", "blind_mode": True}).json()
        rev = client.post(
            f"/api/timemachine/drills/{d['drill_id']}/reveal",
            json={"horizon": 10, "prediction": "BULLISH", "rationale": "放量突破", "setup_tags": ["放量突破"]},
        ).json()

        manual = client.post(
            "/api/timemachine/notes",
            json={"note_type": "manual", "title": "今日复盘", "content_md": "严守纪律", "tags": ["纪律"]},
        )
        assert manual.status_code == 200
        nid = manual.json()["note_id"]
        assert client.put(f"/api/timemachine/notes/{nid}", json={"content_md": "更新内容"}).status_code == 200
        exp = client.get("/api/timemachine/notes/export")
        assert exp.status_code == 200
        assert "text/markdown" in exp.headers["content-type"]
        assert "---" in exp.text
        assert client.delete(f"/api/timemachine/notes/{nid}").status_code == 200
        assert client.get("/api/timemachine/stats").status_code == 200

        # ZERO LLM calls across all core endpoints!
        assert spy.call_count == 0

        # Explicit AI explain with no configured LLM -> clean HTTP 400 LLM_UNCONFIGURED
        unconf_analog = client.post(
            "/api/timemachine/analog/explain",
            json={
                "ts_code": "300308.SZ",
                "stock_name": "中际旭创",
                "end_date": analog_data["end_date"],
                "window_size": 20,
                "horizon": 10,
                "agent_id": "livermore_trend",
                "horizon_stats": analog_data["horizon_stats"],
                "cases": analog_data["cases"],
            },
        )
        assert unconf_analog.status_code == 400
        assert unconf_analog.json()["detail"]["code"] == "LLM_UNCONFIGURED"

        unconf_drill = client.post(
            f"/api/timemachine/drills/{rev['drill_id']}/explain",
            json={"agent_id": "livermore_trend"},
        )
        assert unconf_drill.status_code == 400
        assert unconf_drill.json()["detail"]["code"] == "LLM_UNCONFIGURED"

        # Now stub fake LLM gateway and verify single-shot low-token call & persistence
        fake_llm = AsyncMock(
            return_value=LlmCompletionResult(
                provider_id="mock",
                model="deepseek-chat",
                content="### 利弗莫尔点评\n- 关键点突破有效，注意放量滞涨证伪。",
                usage=LlmUsage(prompt_tokens=620, completion_tokens=180),
            )
        )
        c.llm_gateway.complete_chat = fake_llm  # type: ignore[method-assign]

        ok_drill = client.post(
            f"/api/timemachine/drills/{rev['drill_id']}/explain",
            json={"agent_id": "livermore_trend"},
        )
        assert ok_drill.status_code == 200
        body = ok_drill.json()
        assert body["agent_id"] == "livermore_trend"
        assert "利弗莫尔" in body["content"]
        assert body["prompt_tokens"] == 620
        assert fake_llm.call_count == 1
        call_kwargs = fake_llm.call_args.kwargs
        assert call_kwargs["scene"] == "fast_attribution"
        assert call_kwargs["max_tokens"] == 1200
        assert call_kwargs["tool_choice_none"] is True

        # Critique saved back into linked review note
        note_list = client.get("/api/timemachine/notes?note_type=drill").json()["items"]
        assert len(note_list) == 1
        assert "利弗莫尔" in note_list[0]["ai_summary"]


def test_classic_drill_cold_start_fetches_bars_on_demand(tmp_path: Path) -> None:
    """Review Focus #2: empty local DuckDB starting a classic scenario auto-fetches daily bars and succeeds."""
    settings = Settings(data_dir=tmp_path, access_token=None, enable_poller=False, enable_scheduler=False)
    app = create_app(settings)
    with TestClient(app) as client:
        # DuckDB has zero daily_bars initially; stub free DAILY_BAR for 300059.SZ (classic_policy_reversal)
        classic_bars = _make_bars("300059.SZ", date(2024, 3, 1), 220, base_price=12.0, spike_at=135, post_start_idx=136, post_drift=0.025)
        _stub_offline_router(app, daily_bars_by_code={"300059.SZ": classic_bars}, fail_notices=True)

        resp = client.post(
            "/api/timemachine/drills/start",
            json={"mode": "classic", "scenario_id": "classic_policy_reversal", "blind_mode": True},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "pending"
        assert len(data["bars"]) == 60
        assert data["bars"][-1]["close"] == 100.0
        # Even though cninfo stub threw offline error, drill degraded cleanly!
        assert data["context"]["announcements"] == []
        assert "暂不可用" in data["context"]["announcements_status"]
