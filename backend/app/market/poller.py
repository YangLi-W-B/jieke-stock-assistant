from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from app.core.calendar import TradingCalendar
from app.market.aggregator import MarketAggregator
from app.market.anomaly_engine import AnomalyEngine
from app.market.stock_list_service import StockListService
from app.ws.hub import WebSocketHub

logger = logging.getLogger(__name__)


class IntradayPoller:
    """Hybrid tiered background poller active only during A-share auction/intraday sessions.

    - Fast tier (default 3s): refreshes subscribed visible-page / watchlist / anomaly codes in 1 batch,
      overlays them into the shared StockListService snapshot, and pushes WS quote_update frames.
    - Full-market tier (default 10s): proactively refreshes the full A-share snapshot in the background
      when a stock-list listener or recent API visitor is active, pushing WS snapshot_updated notifications.
    """

    def __init__(
        self,
        aggregator: MarketAggregator,
        hub: WebSocketHub,
        calendar: TradingCalendar,
        *,
        quote_interval_seconds: int = 3,
        full_snapshot_interval_seconds: int = 10,
        overview_interval_seconds: int = 15,
        anomaly_engine: Optional[AnomalyEngine] = None,
        stock_list: Optional[StockListService] = None,
    ) -> None:
        self.aggregator = aggregator
        self.hub = hub
        self.calendar = calendar
        self.anomaly_engine = anomaly_engine
        self.stock_list = stock_list
        self.quote_interval = max(2, quote_interval_seconds)
        self.full_snapshot_interval = max(5, full_snapshot_interval_seconds)
        self.overview_interval = max(5, overview_interval_seconds)
        self._task: Optional[asyncio.Task[None]] = None
        self._snapshot_task: Optional[asyncio.Task[bool]] = None
        self._stop_event = asyncio.Event()
        self._tick = 0
        self._last_snapshot_ts: float = 0.0
        self._last_overview_ts: float = 0.0

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name="intraday-poller")

    async def stop(self) -> None:
        self._stop_event.set()
        for task_attr in ("_snapshot_task", "_task"):
            task = getattr(self, task_attr)
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
                setattr(self, task_attr, None)

    async def poll_once(self) -> None:
        code_set = set(self.hub.get_subscribed_codes())
        if self.anomaly_engine is not None:
            try:
                rules = await self.anomaly_engine.sqlite.list_anomaly_rules(enabled_only=True)
                for r in rules:
                    if r.get("ts_code"):
                        code_set.add(str(r["ts_code"]))
            except Exception:
                pass
        codes = sorted(code_set)
        if codes and (self.hub.has_channel_subscribers("market.quotes") or self.anomaly_engine is not None):
            try:
                env = await self.aggregator.refresh_quotes(codes)
                if self.stock_list is not None and env.data:
                    self.stock_list.apply_quote_overlay(env.data, provider_id=env.provider_id)
                if self.hub.has_channel_subscribers("market.quotes"):
                    for q in env.data:
                        await self.hub.broadcast(
                            "market.quotes",
                            "quote_update",
                            q.model_dump(mode="json"),
                            ts_code=q.ts_code,
                        )
                if self.anomaly_engine is not None and env.data:
                    await self.anomaly_engine.evaluate_quotes(env.data)
            except Exception as exc:
                logger.debug("Intraday quote poll error: %s", exc)

        now_mono = time.monotonic()
        if (
            self.stock_list is not None
            and (self.hub.has_channel_subscribers("market.stock_list") or self.stock_list.has_recent_activity(60.0))
            and (self._last_snapshot_ts == 0.0 or (now_mono - self._last_snapshot_ts) >= self.full_snapshot_interval)
            and (self._snapshot_task is None or self._snapshot_task.done())
        ):
            self._last_snapshot_ts = now_mono
            self._snapshot_task = asyncio.create_task(
                self.stock_list.refresh_full_snapshot_if_due(),
                name="intraday-full-snapshot",
            )

        if self.hub.has_channel_subscribers("market.overview") and (
            self._last_overview_ts == 0.0 or (now_mono - self._last_overview_ts) >= self.overview_interval
        ):
            try:
                ov = await self.aggregator.get_market_overview()
                self._last_overview_ts = now_mono
                await self.hub.broadcast("market.overview", "overview_update", ov.model_dump(mode="json"))
            except Exception as exc:
                logger.debug("Intraday overview poll error: %s", exc)

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                has_active_viewer = self.hub.client_count() > 0 or (
                    self.stock_list is not None and self.stock_list.has_recent_activity(60.0)
                )
                if has_active_viewer and self.calendar.is_live_polling_session():
                    self._tick += 1
                    await self.poll_once()
            except Exception as exc:
                logger.warning("IntradayPoller loop error: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.quote_interval)
            except asyncio.TimeoutError:
                continue
