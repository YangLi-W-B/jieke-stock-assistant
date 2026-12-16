from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import AppContainer, get_container
from app.core.calendar import SHANGHAI_TZ

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
async def health_check(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    now = datetime.now(SHANGHAI_TZ)
    return {
        "status": "ok",
        "timestamp": now.isoformat(),
        "session": c.calendar.get_session(now),
        "is_trading_day": c.calendar.is_trading_day(now.date()),
        "ws_clients": c.ws_hub.client_count(),
    }
