from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional

from app.core.calendar import SHANGHAI_TZ
from app.core.rules import normalize_ts_code

logger = logging.getLogger(__name__)

CancelHandler = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass
class _ClientConn:
    client_id: str
    websocket: Any
    channels: set[str] = field(default_factory=set)
    codes: set[str] = field(default_factory=set)


class WebSocketHub:
    """Manages bidirectional WS clients, dynamic channel/ticker subscriptions, heartbeat, and cancel routing."""

    def __init__(self) -> None:
        self._clients: dict[str, _ClientConn] = {}
        self._cancel_handlers: dict[str, CancelHandler] = {}

    def register_cancel_handler(self, target: str, handler: CancelHandler) -> None:
        self._cancel_handlers[target] = handler

    async def connect(self, websocket: Any) -> str:
        await websocket.accept()
        cid = uuid.uuid4().hex[:12]
        self._clients[cid] = _ClientConn(client_id=cid, websocket=websocket)
        return cid

    def disconnect(self, client_id: str) -> None:
        self._clients.pop(client_id, None)

    def client_count(self) -> int:
        return len(self._clients)

    def get_subscribed_codes(self) -> set[str]:
        codes: set[str] = set()
        for conn in self._clients.values():
            codes.update(conn.codes)
        return codes

    def has_channel_subscribers(self, channel: str) -> bool:
        return any(channel in conn.channels for conn in self._clients.values())

    async def handle_message(self, client_id: str, payload: dict[str, Any]) -> None:
        conn = self._clients.get(client_id)
        if conn is None:
            return
        msg_type = str(payload.get("type", "")).lower()

        if msg_type == "ping":
            await self._safe_send(
                conn,
                {"channel": "system", "type": "pong", "payload": {}, "ts": datetime.now(SHANGHAI_TZ).isoformat()},
            )
            return

        if msg_type == "subscribe":
            channel = str(payload.get("channel", "")).strip()
            if channel:
                conn.channels.add(channel)
            for raw in payload.get("codes") or []:
                try:
                    conn.codes.add(normalize_ts_code(str(raw)))
                except ValueError:
                    pass
            await self._safe_send(
                conn,
                {
                    "channel": "system",
                    "type": "subscribed",
                    "payload": {"channels": sorted(conn.channels), "codes": sorted(conn.codes)},
                    "ts": datetime.now(SHANGHAI_TZ).isoformat(),
                },
            )
            return

        if msg_type == "unsubscribe":
            channel = str(payload.get("channel", "")).strip()
            codes = payload.get("codes") or []
            if codes:
                for raw in codes:
                    try:
                        conn.codes.discard(normalize_ts_code(str(raw)))
                    except ValueError:
                        pass
            elif channel:
                conn.channels.discard(channel)
                if channel == "market.quotes":
                    conn.codes.clear()
            return

        if msg_type == "cancel":
            target = str(payload.get("target", "")).strip()
            handler = self._cancel_handlers.get(target)
            if handler:
                await handler(client_id, payload)
            await self._safe_send(
                conn,
                {
                    "channel": "system",
                    "type": "cancelled",
                    "payload": {"target": target},
                    "ts": datetime.now(SHANGHAI_TZ).isoformat(),
                },
            )

    async def broadcast(
        self,
        channel: str,
        msg_type: str,
        payload: dict[str, Any],
        *,
        ts_code: Optional[str] = None,
    ) -> None:
        envelope = {
            "channel": channel,
            "type": msg_type,
            "payload": payload,
            "ts": datetime.now(SHANGHAI_TZ).isoformat(),
        }
        dead: list[str] = []
        for cid, conn in list(self._clients.items()):
            if channel not in conn.channels:
                continue
            if ts_code:
                if channel == "market.quotes":
                    if ts_code not in conn.codes:
                        continue
                elif conn.codes and ts_code not in conn.codes:
                    continue
            ok = await self._safe_send(conn, envelope)
            if not ok:
                dead.append(cid)
        for cid in dead:
            self.disconnect(cid)

    async def _safe_send(self, conn: _ClientConn, data: dict[str, Any]) -> bool:
        try:
            await conn.websocket.send_json(data)
            return True
        except Exception as exc:
            logger.debug("WS send failed for %s: %s", conn.client_id, exc)
            return False
