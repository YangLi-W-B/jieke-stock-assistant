from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_workflow_api_cycle_rejection_and_telegram_smtp_redaction(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, enable_poller=False)
    app = create_app(cfg)
    with TestClient(app) as client:
        # 1. All 3 preset workflow templates seeded and listed
        r_list = client.get("/api/workflows")
        assert r_list.status_code == 200
        ids = {w["workflow_id"] for w in r_list.json()["items"]}
        assert {"tpl_pre_market_brief", "tpl_intraday_anomaly_attr", "tpl_post_market_review"} <= ids

        # 2. Cyclic DAG rejected with HTTP 400
        r_cyc = client.post(
            "/api/workflows",
            json={
                "name": "非法环路",
                "graph": {
                    "nodes": [
                        {"id": "a", "type": "transform", "label": "A", "position": {"x": 0, "y": 0}, "config": {}},
                        {"id": "b", "type": "transform", "label": "B", "position": {"x": 100, "y": 0}, "config": {}},
                    ],
                    "edges": [
                        {"id": "e1", "source": "a", "target": "b"},
                        {"id": "e2", "source": "b", "target": "a"},
                    ],
                },
            },
        )
        assert r_cyc.status_code == 400
        assert "环" in r_cyc.json()["detail"]

        # 3. Telegram encrypted notification channel masks bot_token on GET and redacts token on failure
        secret_tok = "987654321:SUPER_SECRET_BOT_TOKEN_XYZ"
        r_tg = client.post(
            "/api/notifications/channels",
            json={
                "name": "盘后 Telegram",
                "channel_type": "telegram",
                "enabled": True,
                "extra": {"bot_token": secret_tok, "chat_id": "-100123456"},
            },
        )
        assert r_tg.status_code == 200
        ch = r_tg.json()
        assert secret_tok not in str(ch)
        assert ch["channel_type"] == "telegram"

        r_chs = client.get("/api/notifications/channels")
        assert secret_tok not in r_chs.text

        with respx.mock(assert_all_called=True) as mock_http:
            mock_http.post(f"https://api.telegram.org/bot{secret_tok}/sendMessage").mock(
                return_value=httpx.Response(401, text=f"Unauthorized for token {secret_tok}")
            )
            r_test = client.post(f"/api/notifications/channels/{ch['channel_id']}/test")
            assert r_test.status_code == 200
            body = r_test.json()
            assert body["ok"] is False
            assert secret_tok not in body["message"]

        # 4. SMTP email channel masks password on GET
        smtp_pass = "my-super-smtp-password-99"
        r_mail = client.post(
            "/api/notifications/channels",
            json={
                "name": "复盘邮箱",
                "channel_type": "email",
                "enabled": True,
                "extra": {
                    "smtp_host": "smtp.example.com",
                    "smtp_port": 465,
                    "smtp_user": "bot@example.com",
                    "smtp_pass": smtp_pass,
                    "smtp_to": "user@example.com",
                },
            },
        )
        assert r_mail.status_code == 200
        assert smtp_pass not in r_mail.text
