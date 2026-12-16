from __future__ import annotations

from typing import Any, Optional

from app.domain.models import Capability
from app.providers.router import DataRouter, ProviderUnavailableError
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


class WatchlistService:
    """Manages grouped watchlists enriched with live quotes and stock metadata."""

    def __init__(
        self,
        sqlite: SQLiteStore,
        router: DataRouter,
        warehouse: DuckDBWarehouse,
    ) -> None:
        self.sqlite = sqlite
        self.router = router
        self.warehouse = warehouse

    async def list_enriched(self, group_name: Optional[str] = None) -> list[dict[str, Any]]:
        rows = await self.sqlite.list_watchlist(group_name)
        if not rows:
            return []
        codes = list({r["ts_code"] for r in rows})
        quote_map: dict[str, Any] = {}
        try:
            env = await self.router.fetch(
                Capability.REALTIME_QUOTE,
                "fetch_realtime_quotes",
                codes,
                cache_key=f"watchlist:{','.join(sorted(codes))}",
            )
            quote_map = {q.ts_code: q for q in env.data}
        except ProviderUnavailableError:
            pass

        enriched: list[dict[str, Any]] = []
        for r in rows:
            code = r["ts_code"]
            stock = await self.warehouse.get_stock(code)
            q = quote_map.get(code)
            enriched.append(
                {
                    **r,
                    "name": (q.name if q and q.name else (stock.name if stock else code)),
                    "industry": stock.industry if stock else "",
                    "board": stock.board if stock else "MAIN",
                    "price": q.price if q else None,
                    "change_pct": q.change_pct if q else None,
                    "turnover_rate": q.turnover_rate if q else None,
                    "volume_ratio": q.volume_ratio if q else None,
                    "is_limit_up": q.is_limit_up if q else False,
                }
            )
        return enriched

    async def add(self, ts_code: str, group_name: str = "核心主线", note: str = "", tags: Optional[list[str]] = None) -> dict[str, Any]:
        return await self.sqlite.add_watchlist_item(ts_code, group_name=group_name, note=note, tags=tags)

    async def remove(self, ts_code: str, group_name: Optional[str] = None) -> int:
        return await self.sqlite.delete_watchlist_item(ts_code, group_name=group_name)
