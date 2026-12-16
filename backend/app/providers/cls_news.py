from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Optional

import httpx

from app.core.calendar import SHANGHAI_TZ
from app.core.rules import normalize_ts_code
from app.domain.models import Capability, NewsItem
from app.providers.base import BaseDataProvider, ProviderProbeResult


class ClsNewsProvider(BaseDataProvider):
    """Cailianpress (财联社) real-time telegraph flash news provider."""

    provider_id = "cls"
    display_name = "财联社电报"
    description = "盘中快讯主路径，异动归因与个股催化核心语料源"
    is_free = True
    requires_token = False
    default_enabled = True
    capabilities = {Capability.NEWS_FLASH}

    _HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    def __init__(self, timeout: float = 8.0) -> None:
        self._timeout = timeout
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_http_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or getattr(self._client, "is_closed", False) or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                headers=self._HEADERS,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            )
            self._client_loop = loop
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not getattr(self._client, "is_closed", False):
            aclose_fn = getattr(self._client, "aclose", None)
            if aclose_fn is not None:
                await aclose_fn()
        self._client = None
        self._client_loop = None

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        t0 = time.perf_counter()
        try:
            items = await self.fetch_news(limit=3)
            return ProviderProbeResult(
                capability=capability, ok=bool(items), latency_ms=int((time.perf_counter() - t0) * 1000),
                message=f"返回 {len(items)} 条电报", sample_count=len(items),
            )
        except Exception as exc:
            return ProviderProbeResult(
                capability=capability, ok=False, latency_ms=int((time.perf_counter() - t0) * 1000), message=str(exc)
            )

    async def fetch_news(self, ts_code: Optional[str] = None, limit: int = 20) -> list[NewsItem]:
        url = f"https://www.cls.cn/nodeapi/updateTelegraphList?app=CailianpressWeb&os=web&rn={limit}"
        client = self._get_http_client()
        resp = await client.get(url)
        resp.raise_for_status()
        payload = resp.json()
        raw_items = payload.get("data", {}).get("roll_data", [])
        target_code = normalize_ts_code(ts_code) if ts_code else None
        items: list[NewsItem] = []
        for r in raw_items:
            title = str(r.get("title") or "").strip()
            content = str(r.get("content") or r.get("brief") or "").strip()
            if not title and content:
                title = content[:55] + ("..." if len(content) > 55 else "")
            ctime = r.get("ctime")
            pub = datetime.fromtimestamp(int(ctime), tz=SHANGHAI_TZ) if ctime else datetime.now(SHANGHAI_TZ)
            stocks_meta = r.get("stock_list") or []
            codes: list[str] = []
            for sm in stocks_meta:
                raw_c = sm.get("StockID") or sm.get("code")
                if raw_c:
                    try:
                        codes.append(normalize_ts_code(str(raw_c)))
                    except ValueError:
                        pass
            if target_code and target_code not in codes and target_code.split(".")[0] not in content:
                continue
            level = str(r.get("level") or "")
            sentiment = "BULL" if any(k in content for k in ("上调", "增长", "突破", "中标", "利好")) else (
                "RISK" if any(k in content for k in ("风险", "减持", "下跌", "警示", "亏损")) else "NEUTRAL"
            )
            items.append(
                NewsItem(
                    news_id=f"cls_{r.get('id', len(items))}",
                    news_type="FLASH",
                    source="财联社",
                    published_at=pub,
                    title=title or "财联社电报",
                    content=content,
                    related_codes=codes,
                    sentiment_hint=sentiment if level or content else None,
                )
            )
        return items[:limit]
