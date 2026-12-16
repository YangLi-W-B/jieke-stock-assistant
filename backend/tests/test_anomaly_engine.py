from datetime import datetime, timedelta

import pytest

from app.core.calendar import SHANGHAI_TZ
from app.core.crypto import SecretBox
from app.domain.models import RealtimeQuote
from app.market.anomaly_engine import AnomalyEngine
from app.market.notifier import NotifierService
from app.storage.sqlite import SQLiteStore
from app.ws.hub import WebSocketHub


class _FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def accept(self) -> None:
        pass

    async def send_json(self, data: dict) -> None:
        self.sent.append(data)


@pytest.mark.asyncio
async def test_anomaly_detectors_cooldown_and_encrypted_webhook(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("anomaly-secret-key"))
    await sqlite.init_db()
    hub = WebSocketHub()
    ws = _FakeWS()
    cid = await hub.connect(ws)
    await hub.handle_message(cid, {"type": "subscribe", "channel": "anomaly.alert"})

    try:
        # Custom rule: 300308.SZ price >= 165.0
        await sqlite.create_anomaly_rule(
            name="中际突破165",
            rule_type="price_above",
            ts_code="300308.SZ",
            threshold=165.0,
            severity="HIGH",
        )

        # Encrypted notification channel: plaintext webhook URL must never appear in masked listing
        ch = await sqlite.upsert_notification_channel(
            channel_id=None,
            name="飞书盘中提醒",
            channel_type="feishu",
            webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/super-secret-hook-9988",
            enabled=False,
        )
        assert "super-secret-hook-9988" not in ch["webhook_url_masked"]
        assert ch["webhook_url_masked"].endswith("9988")

        notifier = NotifierService(sqlite)
        engine = AnomalyEngine(sqlite, hub, notifier, cooldown_seconds=300)

        t0 = datetime(2026, 12, 11, 10, 0, tzinfo=SHANGHAI_TZ)
        # First snapshot: baseline at 160.0 (limit_up = 170.0) and 002261.SZ sealed at limit up
        q1 = [
            RealtimeQuote(
                ts_code="300308.SZ", name="中际旭创", trade_time=t0,
                price=160.0, pre_close=150.0, open=152.0, high=160.0, low=151.0,
                change_pct=6.67, volume=1e6, amount=1.6e8, limit_up_price=180.0, is_limit_up=False,
            ),
            RealtimeQuote(
                ts_code="002261.SZ", name="拓维信息", trade_time=t0,
                price=33.0, pre_close=30.0, open=31.0, high=33.0, low=31.0,
                change_pct=10.0, volume=2e6, amount=6.6e7, limit_up_price=33.0, is_limit_up=True,
            ),
        ]
        await engine.evaluate_quotes(q1, now=t0)

        # Second snapshot 2 minutes later: 300308.SZ surges +3.75% to 166.0 (triggers 5min_surge AND custom price_above),
        # 002261.SZ drops off limit-up (triggers broken_board)
        t1 = t0 + timedelta(minutes=2)
        q2 = [
            RealtimeQuote(
                ts_code="300308.SZ", name="中际旭创", trade_time=t1,
                price=166.0, pre_close=150.0, open=152.0, high=166.0, low=151.0,
                change_pct=10.67, volume=1.5e6, amount=2.4e8, limit_up_price=180.0, is_limit_up=False,
            ),
            RealtimeQuote(
                ts_code="002261.SZ", name="拓维信息", trade_time=t1,
                price=32.4, pre_close=30.0, open=31.0, high=33.0, low=31.0,
                change_pct=8.0, volume=2.2e6, amount=7.2e7, limit_up_price=33.0, is_limit_up=False,
            ),
        ]
        events = await engine.evaluate_quotes(q2, now=t1)
        rule_types = {(e.ts_code, e.rule_type) for e in events}
        assert ("300308.SZ", "5min_surge") in rule_types
        assert ("300308.SZ", "price_above") in rule_types
        assert ("002261.SZ", "broken_board") in rule_types

        # Verify WS broadcast delivered
        ws_alerts = [m for m in ws.sent if m["channel"] == "anomaly.alert"]
        assert len(ws_alerts) >= 3

        # Third snapshot 30 seconds later: cooldown deduplication suppresses duplicate firing
        t2 = t1 + timedelta(seconds=30)
        dup_events = await engine.evaluate_quotes(q2, now=t2)
        assert len(dup_events) == 0

        # Events persisted in SQLite
        stored = await sqlite.list_anomaly_events(limit=20)
        assert len(stored) >= 3
    finally:
        await sqlite.close()
