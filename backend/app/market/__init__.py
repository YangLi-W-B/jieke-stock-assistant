"""Market aggregation, local quote derivation fallback, watchlists, and data sync."""

from app.market.aggregator import CORE_INDICES, MarketAggregator
from app.market.sync_service import SyncService
from app.market.watchlist_service import WatchlistService

__all__ = ["CORE_INDICES", "MarketAggregator", "SyncService", "WatchlistService"]
