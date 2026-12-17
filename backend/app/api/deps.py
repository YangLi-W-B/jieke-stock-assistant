from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request

from app.ai.chat_service import ChatService
from app.ai.context_manager import ContextManager
from app.ai.llm_gateway import LlmGateway
from app.ai.panel_service import MultiStylePanelService
from app.ai.prompt_builder import PromptBuilder
from app.ai.runner import AgentRunner
from app.ai.tools.base import ToolRegistry
from app.core.calendar import TradingCalendar
from app.core.config import Settings
from app.market.aggregator import MarketAggregator
from app.market.anomaly_engine import AnomalyEngine
from app.market.lhb_service import LhbService
from app.market.notifier import NotifierService
from app.market.poller import IntradayPoller
from app.market.stock_list_service import StockListService
from app.market.sync_service import SyncService
from app.market.watchlist_service import WatchlistService
from app.providers.router import DataRouter
from app.quant.backtest_service import BacktestService
from app.quant.screener_service import ScreenerService
from app.quant.store import QuantStore
from app.quant.subprocess_runner import SubprocessRunner
from app.scheduler.engine import TradingCalendarScheduler
from app.scheduler.store import SchedulerStore
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.timemachine.analog_engine import AnalogEngine
from app.timemachine.coach_service import CoachService
from app.timemachine.drill_service import DrillService
from app.timemachine.peer_resolver import PeerResolver
from app.timemachine.store import TimeMachineStore
from app.workflow.engine import WorkflowEngine
from app.workflow.store import WorkflowStore
from app.ws.hub import WebSocketHub


@dataclass
class AppContainer:
    settings: Settings
    calendar: TradingCalendar
    sqlite: SQLiteStore
    warehouse: DuckDBWarehouse
    router: DataRouter
    aggregator: MarketAggregator
    stock_list: StockListService
    lhb: LhbService
    notifier: NotifierService
    anomalies: AnomalyEngine
    watchlist: WatchlistService
    sync: SyncService
    ws_hub: WebSocketHub
    poller: IntradayPoller
    llm_gateway: LlmGateway
    tool_registry: ToolRegistry
    prompt_builder: PromptBuilder
    context_manager: ContextManager
    agent_runner: AgentRunner
    chat_service: ChatService
    panel_service: MultiStylePanelService
    quant_store: QuantStore
    subprocess_runner: SubprocessRunner
    screener: ScreenerService
    backtest: BacktestService
    workflow_store: WorkflowStore
    workflow_engine: WorkflowEngine
    scheduler_store: SchedulerStore
    scheduler: TradingCalendarScheduler
    timemachine_store: TimeMachineStore
    analog_engine: AnalogEngine
    peer_resolver: PeerResolver
    drill_service: DrillService
    coach_service: CoachService


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def verify_access_token(
    container: AppContainer = Depends(get_container),
    x_access_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
) -> None:
    expected = container.settings.access_token
    if not expected:
        return
    token = x_access_token
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing access token")
