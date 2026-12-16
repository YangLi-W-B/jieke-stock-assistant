from __future__ import annotations

import hmac

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.deps import AppContainer

router = APIRouter(tags=["websocket"])


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    container: AppContainer = websocket.app.state.container
    expected = container.settings.access_token
    if expected:
        token = websocket.query_params.get("token") or websocket.headers.get("x-access-token")
        if not token or not hmac.compare_digest(token, expected):
            await websocket.close(code=4401)
            return

    cid = await container.ws_hub.connect(websocket)
    try:
        while True:
            payload = await websocket.receive_json()
            if isinstance(payload, dict):
                await container.ws_hub.handle_message(cid, payload)
    except WebSocketDisconnect:
        container.ws_hub.disconnect(cid)
    except Exception:
        container.ws_hub.disconnect(cid)
