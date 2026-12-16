from datetime import datetime
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
import pytest

from app.core.calendar import SHANGHAI_TZ
from app.core.config import Settings
from app.domain.models import DataEnvelope
from app.main import create_app


def test_health_providers_masking_preferences_and_watchlist(tmp_path) -> None:
    # Review Focus #4: plaintext token never returned in GET /api/providers
    app = create_app(Settings(data_dir=tmp_path, access_token=None, enable_poller=False))
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

        r = client.put("/api/providers/tushare", json={"enabled": True, "config": {"token": "ts-secret-token-7788"}})
        assert r.status_code == 200
        providers_resp = client.get("/api/providers").json()
        ts = next(p for p in providers_resp["providers"] if p["provider_id"] == "tushare")
        assert "ts-secret-token-7788" not in str(ts)
        assert ts["config_masked"]["token"].endswith("7788")

        pref = client.put("/api/preferences", json={"theme": "charcoal", "layout": "compact", "sidebar_collapsed": True}).json()
        assert pref["theme"] == "charcoal" and pref["sidebar_collapsed"] is True

        c = app.state.container
        c.stock_list._fetch_full_snapshot = AsyncMock(side_effect=RuntimeError("offline test"))  # type: ignore[method-assign]
        c.aggregator.refresh_quotes = AsyncMock(
            return_value=DataEnvelope(data=[], provider_id="mock", fetched_at=datetime.now(SHANGHAI_TZ))
        )  # type: ignore[method-assign]
        stocks = client.get("/api/stocks?limit=5").json()
        assert stocks["total"] >= 10 and len(stocks["items"]) == 5

        bad_wl = client.post("/api/watchlist", json={"ts_code": "INVALID_CODE", "group_name": "核心主线"})
        assert bad_wl.status_code == 400


def test_empty_watchlist_stays_empty_after_restart(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path, access_token=None, enable_poller=False, enable_scheduler=False)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/watchlist").json()["items"] == []

        added = client.post("/api/watchlist", json={"ts_code": "300308.SZ"})
        assert added.status_code == 200
        deleted = client.delete("/api/watchlist/300308.SZ", params={"group": added.json()["group_name"]})
        assert deleted.json() == {"deleted": 1}

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/watchlist").json()["items"] == []


def test_access_token_gates_rest_and_ws(tmp_path) -> None:
    # Review Focus #5: optional APP_ACCESS_TOKEN protects both REST and /ws handshake
    app = create_app(Settings(data_dir=tmp_path, access_token="top-secret", enable_poller=False))
    with TestClient(app) as client:
        assert client.get("/api/providers").status_code == 401
        assert client.get("/api/providers", headers={"X-Access-Token": "top-secret"}).status_code == 200

        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws?token=wrong"):
                pass
        assert exc_info.value.code == 4401

        with client.websocket_connect("/ws?token=top-secret") as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"
