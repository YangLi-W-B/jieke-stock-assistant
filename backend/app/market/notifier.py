from __future__ import annotations

import asyncio
import logging
import re
import smtplib
import time
from email.mime.text import MIMEText
from typing import Any, Optional

import httpx

from app.domain.models import AnomalyEvent
from app.storage.sqlite import SQLiteStore

logger = logging.getLogger(__name__)
_URL_RE = re.compile(r"https?://\S+")


def _redact_secret_err(msg: str, secrets: list[str]) -> str:
    clean = msg
    for s in secrets:
        if s:
            clean = clean.replace(s, "[redacted]")
    return _URL_RE.sub("[redacted-url]", clean)[:220]


class NotifierService:
    """Dispatches alerts and workflow reports to Feishu, WeCom, DingTalk, Webhook, Telegram, and Email SMTP."""

    def __init__(self, sqlite: SQLiteStore, timeout: float = 8.0) -> None:
        self.sqlite = sqlite
        self._timeout = timeout

    @staticmethod
    def _build_payload(channel_type: str, title: str, text: str) -> dict[str, Any]:
        if channel_type == "feishu":
            return {"msg_type": "text", "content": {"text": f"[{title}]\n{text}"}}
        if channel_type == "wecom":
            return {"msgtype": "text", "text": {"content": f"[{title}]\n{text}"}}
        if channel_type == "dingtalk":
            return {"msgtype": "text", "text": {"content": f"[{title}]\n{text}"}}
        return {"title": title, "text": text}

    async def _send_telegram(self, ch: dict[str, Any], title: str, text: str) -> tuple[bool, int, str]:
        extra = ch.get("extra") or {}
        bot_token = str(extra.get("bot_token") or "").strip()
        chat_id = str(extra.get("chat_id") or "").strip()
        if not bot_token or not chat_id:
            return False, 0, "Telegram Bot Token 或 Chat ID 未配置"
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        payload = {"chat_id": chat_id, "text": f"{title}\n\n{text}"[:4000]}
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(url, json=payload)
                elapsed = int((time.perf_counter() - t0) * 1000)
                if 200 <= resp.status_code < 300:
                    return True, elapsed, f"HTTP {resp.status_code}"
                return False, elapsed, f"HTTP {resp.status_code}: {_redact_secret_err(resp.text, [bot_token, url])}"
        except Exception as exc:
            return False, int((time.perf_counter() - t0) * 1000), _redact_secret_err(str(exc), [bot_token, url])

    async def _send_email(self, ch: dict[str, Any], title: str, text: str) -> tuple[bool, int, str]:
        extra = ch.get("extra") or {}
        host = str(extra.get("smtp_host") or "").strip()
        try:
            port = int(extra.get("smtp_port") or 465)
            if port <= 0 or port > 65535:
                raise ValueError("out of range")
        except (TypeError, ValueError):
            return False, 0, "SMTP 端口必须为 1-65535 的有效整数"
        user = str(extra.get("smtp_user") or "").strip()
        password = str(extra.get("smtp_pass") or "").strip()
        to_addr = str(extra.get("smtp_to") or user).strip()
        recipients = [addr.strip() for addr in re.split(r"[,;]", to_addr) if addr.strip()]
        if not host or not user or not password or not recipients:
            return False, 0, "SMTP 主机、账号、密码或收件人未配置完整"

        t0 = time.perf_counter()

        def _deliver() -> None:
            msg = MIMEText(text, "plain", "utf-8")
            msg["Subject"] = title
            msg["From"] = user
            msg["To"] = ", ".join(recipients)
            if port == 465:
                with smtplib.SMTP_SSL(host, port, timeout=self._timeout) as smtp:
                    smtp.login(user, password)
                    smtp.sendmail(user, recipients, msg.as_string())
            else:
                with smtplib.SMTP(host, port, timeout=self._timeout) as smtp:
                    smtp.starttls()
                    smtp.login(user, password)
                    smtp.sendmail(user, recipients, msg.as_string())

        try:
            await asyncio.to_thread(_deliver)
            return True, int((time.perf_counter() - t0) * 1000), "SMTP 发送成功"
        except Exception as exc:
            return False, int((time.perf_counter() - t0) * 1000), _redact_secret_err(str(exc), [password, user])

    async def _send_to_channel(self, ch: dict[str, Any], title: str, text: str) -> tuple[bool, int, str]:
        ctype = str(ch.get("channel_type") or "webhook")
        if ctype == "telegram":
            return await self._send_telegram(ch, title, text)
        if ctype == "email":
            return await self._send_email(ch, title, text)

        url = str(ch.get("webhook_url") or "").strip()
        if not url:
            return False, 0, "Webhook URL 未配置"
        payload = self._build_payload(ctype, title, text)
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(url, json=payload)
                elapsed = int((time.perf_counter() - t0) * 1000)
                if 200 <= resp.status_code < 300:
                    return True, elapsed, f"HTTP {resp.status_code}"
                return False, elapsed, f"HTTP {resp.status_code}: {_redact_secret_err(resp.text, [url])}"
        except Exception as exc:
            return False, int((time.perf_counter() - t0) * 1000), _redact_secret_err(str(exc), [url])

    async def dispatch_message(
        self,
        title: str,
        text: str,
        *,
        channel_ids: Optional[list[str]] = None,
    ) -> list[dict[str, Any]]:
        channels = await self.sqlite.list_notification_channels(decrypt=True)
        enabled = [c for c in channels if c.get("enabled")]
        if channel_ids:
            allowed = set(channel_ids)
            enabled = [c for c in enabled if c["channel_id"] in allowed]
        results: list[dict[str, Any]] = []
        for ch in enabled:
            ok, latency, msg = await self._send_to_channel(ch, title, text)
            if not ok:
                logger.warning("Notification delivery failed for %s: %s", ch["name"], msg)
            results.append({"channel_id": ch["channel_id"], "name": ch["name"], "ok": ok, "latency_ms": latency, "message": msg})
        return results

    async def dispatch_anomaly(self, event: AnomalyEvent) -> None:
        title = f"Alpha·A 盘中异动 · {event.name}"
        text = f"{event.summary}\n时间：{event.triggered_at.strftime('%H:%M:%S')} · 级别：{event.severity}"
        await self.dispatch_message(title, text)

    async def test_channel(self, channel_id: str) -> dict[str, Any]:
        ch = await self.sqlite.get_notification_channel(channel_id, decrypt=True)
        if ch is None:
            raise KeyError(f"Channel {channel_id} not found")
        ok, latency, msg = await self._send_to_channel(
            ch,
            "Alpha·A 推送连通测试",
            "这是一条来自 Alpha·A 投研工作台的测试消息，配置生效。",
        )
        return {"channel_id": channel_id, "ok": ok, "latency_ms": latency, "message": msg}
