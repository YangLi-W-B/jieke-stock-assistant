from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timedelta
from html import unescape
from re import sub
from typing import Optional

import httpx

from app.core.calendar import SHANGHAI_TZ
from app.core.rules import normalize_ts_code, split_ts_code
from app.domain.models import Capability, NewsItem
from app.providers.base import BaseDataProvider, ProviderProbeResult


class CninfoProvider(BaseDataProvider):
    provider_id = "cninfo"
    display_name = "巨潮资讯"
    description = "上市公司公告披露"
    capabilities = {Capability.STOCK_ANNOUNCEMENTS}
    _base = "https://www.cninfo.com.cn"

    def __init__(self, timeout: float = 8.0) -> None:
        self._timeout = timeout
        self._catalog_lock = asyncio.Lock()
        self._catalog_at = 0.0
        self._catalog: dict[str, str] = {}
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_http_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or getattr(self._client, "is_closed", False) or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                headers={"Referer": f"{self._base}/new/fulltextSearch"},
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

    async def _organizations(self, client: httpx.AsyncClient) -> dict[str, str]:
        async with self._catalog_lock:
            if self._catalog and time.monotonic() - self._catalog_at < 86_400:
                return self._catalog
            response = await client.get(f"{self._base}/new/data/szse_stock.json")
            response.raise_for_status()
            catalog = {
                str(row["code"]): str(row["orgId"]) for row in response.json().get("stockList", [])
                if row.get("code") and row.get("orgId")
            }
            if not catalog:
                raise ValueError("巨潮资讯证券名录为空")
            self._catalog = catalog
            self._catalog_at = time.monotonic()
            return catalog

    async def fetch_stock_announcements(
        self,
        ts_code: str,
        limit: int = 20,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> list[NewsItem]:
        canon = normalize_ts_code(ts_code)
        symbol, exchange = split_ts_code(canon)
        today = datetime.now(SHANGHAI_TZ).date()
        end = end_date if end_date is not None else today
        start = start_date if start_date is not None else (end - timedelta(days=180))
        if start > end:
            start, end = end, start
        client = self._get_http_client()
        org_id = (await self._organizations(client)).get(symbol)
        if not org_id:
            return []
        response = await client.post(
            f"{self._base}/new/hisAnnouncement/query",
            data={
                "stock": f"{symbol},{org_id}", "column": {"SH": "sse", "SZ": "szse", "BJ": "bse"}[exchange],
                "tabName": "fulltext", "pageSize": str(max(1, min(limit, 30))), "pageNum": "1",
                "seDate": f"{start.isoformat()}~{end.isoformat()}",
            },
        )
        response.raise_for_status()
        items = []
        for row in response.json().get("announcements") or []:
            if str(row.get("secCode")) != symbol or not row.get("announcementId"):
                continue
            try:
                published = datetime.fromtimestamp(int(row["announcementTime"]) / 1000, tz=SHANGHAI_TZ)
            except (KeyError, ValueError, TypeError, OverflowError, OSError):
                continue
            pub_date = published.astimezone(SHANGHAI_TZ).date()
            if pub_date > end or (start_date is not None and pub_date < start):
                continue
            title = unescape(sub(r"</?em[^>]*>", "", str(row.get("announcementTitle") or ""))).strip()
            url = str(row.get("adjunctUrl") or "").lstrip("/")
            if title:
                items.append(NewsItem(
                    news_id=f"cninfo_{row['announcementId']}", news_type="NOTICE", source="巨潮资讯",
                    published_at=published, title=title,
                    content=f"https://static.cninfo.com.cn/{url}" if url.startswith("finalpage/") else "",
                    related_codes=[canon],
                ))
        return items[:limit]

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        started = time.perf_counter()
        try:
            items = await self.fetch_stock_announcements("600519.SH", limit=1)
            count = len(items)
            message = "已读取公告" if count else "上游未返回代表性公告"
        except Exception as exc:
            count = 0
            message = str(exc)[:200]
        return ProviderProbeResult(
            capability=capability, ok=count > 0, latency_ms=int((time.perf_counter() - started) * 1000),
            message=message, sample_count=count,
        )
