from __future__ import annotations

import asyncio
import time
from typing import Any

from app.domain.models import Capability, NewsItem
from app.providers.router import DataRouter, ProviderUnavailableError
from app.storage.duckdb_store import DuckDBWarehouse

_NEWS_REFRESH_MONO: dict[tuple[Any, ...], float] = {}
_MAX_NEWS_CACHE_SIZE = 512


async def load_stock_news(
    router: DataRouter,
    warehouse: DuckDBWarehouse,
    code: str,
    *,
    news_type: str = "ALL",
    limit: int = 20,
    ttl_seconds: float = 120.0,
    force_refresh: bool = False,
) -> tuple[list[NewsItem], str, bool]:
    cache_key = (str(getattr(warehouse, "db_path", "")), id(warehouse), code, news_type)
    now_mono = time.monotonic()
    last_mono = _NEWS_REFRESH_MONO.get(cache_key)
    cache_hit = not force_refresh and ttl_seconds > 0 and last_mono is not None and (now_mono - last_mono) <= ttl_seconds

    results: list[Any] = []
    providers: set[str] = set()
    if not cache_hit:
        sources = []
        if news_type != "NOTICE":
            sources.append((Capability.STOCK_NEWS, "fetch_stock_news"))
        if news_type in ("ALL", "NOTICE"):
            sources.append((Capability.STOCK_ANNOUNCEMENTS, "fetch_stock_announcements"))

        async def load(capability: Capability, method: str):
            try:
                return await asyncio.wait_for(
                    router.fetch(
                        capability,
                        method,
                        code,
                        limit,
                        cache_key=f"{capability.value}:{code}:{limit}",
                        ttl_seconds=ttl_seconds,
                        force_refresh=force_refresh,
                        accept=bool,
                    ),
                    timeout=4.0,
                )
            except (ProviderUnavailableError, asyncio.TimeoutError):
                return None

        results = await asyncio.gather(*(load(capability, method) for capability, method in sources))
        providers = {env.provider_id for env in results if env is not None}
        fresh = [item for env in results if env is not None for item in env.data if code in item.related_codes]
        if fresh:
            await warehouse.upsert_news(fresh)
        if results and all(env is not None and not env.is_degraded for env in results):
            if cache_key in _NEWS_REFRESH_MONO:
                _NEWS_REFRESH_MONO.pop(cache_key)
            elif len(_NEWS_REFRESH_MONO) >= _MAX_NEWS_CACHE_SIZE:
                _NEWS_REFRESH_MONO.pop(next(iter(_NEWS_REFRESH_MONO)))
            _NEWS_REFRESH_MONO[cache_key] = time.monotonic()

    rows = await warehouse.query_news(ts_code=code, news_type=news_type, limit=limit * 2)
    unique: dict[tuple[str, str, str], NewsItem] = {}
    for row in rows:
        key = (row.news_type, row.published_at.date().isoformat(), "".join(row.title.split()))
        prior = unique.get(key)
        if prior is None or (row.news_type == "NOTICE" and row.source == "巨潮资讯"):
            unique[key] = row
    degraded = False if cache_hit else any(env is None or env.is_degraded for env in results)
    return list(unique.values())[:limit], "+".join(sorted(providers)) or "duckdb", degraded
