from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.ai.chat_service import ChatService
from app.ai.context_manager import ContextManager
from app.ai.llm_gateway import LlmGateway
from app.ai.panel_service import MultiStylePanelService
from app.ai.presets import PRESET_AGENTS
from app.ai.prompt_builder import PromptBuilder
from app.ai.runner import AgentRunner
from app.ai.tools.base import ToolRegistry
from app.ai.tools.builtin_provider import BuiltinResearchToolProvider
from app.api import (
    agents,
    anomalies,
    backtest,
    chat,
    health,
    lhb,
    llm,
    market,
    notifications,
    preferences,
    providers,
    scheduler,
    screener,
    stocks,
    sync,
    timemachine,
    watchlist,
    workflow,
    ws_router,
)
from app.api.deps import AppContainer
from app.core.calendar import TradingCalendar
from app.core.config import Settings, get_settings
from app.core.crypto import SecretBox
from app.market.aggregator import MarketAggregator
from app.market.anomaly_engine import AnomalyEngine
from app.market.lhb_service import LhbService
from app.market.notifier import NotifierService
from app.market.poller import IntradayPoller
from app.market.stock_list_service import StockListService
from app.market.sync_service import SyncService
from app.market.watchlist_service import WatchlistService
from app.providers.registry import DEFAULT_CAPABILITY_PRIORITIES, build_default_providers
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
from app.timemachine.context_builder import HistoricalContextBuilder
from app.timemachine.drill_service import DrillService
from app.timemachine.feature_cache import KlineFeatureCache
from app.timemachine.peer_resolver import PeerResolver
from app.timemachine.store import TimeMachineStore
from app.workflow.engine import WorkflowEngine
from app.workflow.store import WorkflowStore
from app.workflow.templates import PRESET_WORKFLOW_TEMPLATES
from app.ws.hub import WebSocketHub


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        cfg.ensure_dirs()
        secret_box = SecretBox(cfg.resolve_secret_key())
        calendar = TradingCalendar()
        sqlite = SQLiteStore(cfg.sqlite_path, secret_box)
        await sqlite.init_db()
        await sqlite.seed_default_priorities(DEFAULT_CAPABILITY_PRIORITIES)
        await sqlite.migrate_legacy_capability_priorities(DEFAULT_CAPABILITY_PRIORITIES)
        await sqlite.seed_preset_agents(PRESET_AGENTS)

        warehouse = DuckDBWarehouse(cfg.duckdb_path, calendar=calendar)
        warehouse.init_schema()

        provider_map = build_default_providers()
        router = DataRouter(provider_map, sqlite, cooldown_seconds=cfg.provider_cooldown_seconds)
        ws_hub = WebSocketHub()
        aggregator = MarketAggregator(router, warehouse, calendar, sqlite=sqlite)
        stock_list_svc = StockListService(
            router,
            warehouse,
            aggregator,
            cache_ttl_seconds=float(cfg.intraday_full_snapshot_interval_seconds),
            calendar=calendar,
            ws_hub=ws_hub,
        )
        aggregator.stock_list_service = stock_list_svc
        lhb_svc = LhbService(router, warehouse, sqlite, calendar)
        notifier_svc = NotifierService(sqlite)
        anomaly_engine = AnomalyEngine(sqlite, ws_hub, notifier_svc)
        llm_gateway = LlmGateway(sqlite)
        watchlist_svc = WatchlistService(sqlite, router, warehouse)
        quant_store = QuantStore(sqlite.session_factory)
        subprocess_runner = SubprocessRunner(cfg.data_dir / "tmp_slices", max_concurrency=2)
        screener_svc = ScreenerService(quant_store, warehouse, subprocess_runner, llm_gateway, calendar)
        await screener_svc.seed_presets()
        backtest_svc = BacktestService(quant_store, warehouse, subprocess_runner, ws_hub)

        tool_registry = ToolRegistry()
        builtin_provider = BuiltinResearchToolProvider(
            aggregator,
            lhb_svc,
            watchlist_svc,
            router,
            warehouse,
            screener=screener_svc,
            backtest=backtest_svc,
        )
        tool_registry.register_provider(builtin_provider)
        prompt_builder = PromptBuilder(tool_registry)
        context_manager = ContextManager(sqlite)
        agent_runner = AgentRunner(
            llm_gateway,
            tool_registry,
            prompt_builder,
            context_manager,
            sqlite,
            ws_hub,
            calendar,
        )
        chat_service = ChatService(
            agent_runner,
            context_manager,
            llm_gateway,
            sqlite,
            warehouse,
            calendar,
        )
        panel_service = MultiStylePanelService(
            llm_gateway,
            tool_registry,
            prompt_builder,
            sqlite,
            warehouse,
            ws_hub,
            calendar,
            builtin_provider=builtin_provider,
        )
        workflow_store = WorkflowStore(sqlite.session_factory)
        await workflow_store.seed_templates(PRESET_WORKFLOW_TEMPLATES)
        workflow_engine = WorkflowEngine(
            store=workflow_store,
            sqlite=sqlite,
            warehouse=warehouse,
            aggregator=aggregator,
            lhb=lhb_svc,
            watchlist=watchlist_svc,
            screener=screener_svc,
            agent_runner=agent_runner,
            subprocess_runner=subprocess_runner,
            notifier=notifier_svc,
            ws_hub=ws_hub,
            calendar=calendar,
        )

        async def _cancel_agent(_cid: str, payload: dict) -> None:
            agent_runner.cancel_run(
                run_id=payload.get("run_id"),
                session_id=payload.get("session_id"),
            )
            panel_service.cancel_run(
                run_id=payload.get("run_id"),
                session_id=payload.get("session_id"),
            )

        async def _cancel_panel(_cid: str, payload: dict) -> None:
            panel_service.cancel_run(
                run_id=payload.get("run_id"),
                session_id=payload.get("session_id"),
            )

        ws_hub.register_cancel_handler("agent", _cancel_agent)
        ws_hub.register_cancel_handler("chat", _cancel_agent)
        ws_hub.register_cancel_handler("panel", _cancel_panel)

        async def _cancel_backtest(_cid: str, payload: dict) -> None:
            backtest_svc.cancel_run(payload.get("run_id"))

        ws_hub.register_cancel_handler("backtest", _cancel_backtest)

        async def _cancel_workflow(_cid: str, payload: dict) -> None:
            workflow_engine.cancel_run(payload.get("run_id"))

        ws_hub.register_cancel_handler("workflow", _cancel_workflow)

        async def _broadcast_sync(payload: dict) -> None:
            await ws_hub.broadcast("sync.progress", "sync_progress", payload)

        sync_svc = SyncService(router, warehouse, sqlite, calendar, on_progress=_broadcast_sync)
        await sync_svc.ensure_starter_seed()

        async def _cancel_sync(_cid: str, _payload: dict) -> None:
            sync_svc.cancel()

        ws_hub.register_cancel_handler("sync", _cancel_sync)

        poller = IntradayPoller(
            aggregator,
            ws_hub,
            calendar,
            quote_interval_seconds=cfg.intraday_quote_interval_seconds,
            full_snapshot_interval_seconds=cfg.intraday_full_snapshot_interval_seconds,
            overview_interval_seconds=cfg.intraday_overview_interval_seconds,
            anomaly_engine=anomaly_engine,
            stock_list=stock_list_svc,
        )
        if cfg.enable_poller:
            poller.start()

        scheduler_store = SchedulerStore(sqlite.session_factory)
        await scheduler_store.seed_presets()
        scheduler_engine = TradingCalendarScheduler(
            store=scheduler_store,
            calendar=calendar,
            sync_service=sync_svc,
            lhb_service=lhb_svc,
            screener_service=screener_svc,
            workflow_engine=workflow_engine,
            market_aggregator=aggregator,
        )
        if cfg.enable_scheduler:
            scheduler_engine.start()

        timemachine_store = TimeMachineStore(sqlite.session_factory)
        kline_feature_cache = KlineFeatureCache(warehouse)
        analog_engine = AnalogEngine(warehouse, kline_feature_cache)
        peer_resolver = PeerResolver(warehouse, sqlite, kline_feature_cache)
        context_builder = HistoricalContextBuilder(warehouse, router, calendar)
        drill_service = DrillService(
            timemachine_store,
            warehouse,
            kline_feature_cache,
            analog_engine,
            context_builder,
            router,
            sqlite,
            calendar,
        )
        coach_service = CoachService(llm_gateway, sqlite, timemachine_store)

        app.state.container = AppContainer(
            settings=cfg,
            calendar=calendar,
            sqlite=sqlite,
            warehouse=warehouse,
            router=router,
            aggregator=aggregator,
            stock_list=stock_list_svc,
            lhb=lhb_svc,
            notifier=notifier_svc,
            anomalies=anomaly_engine,
            watchlist=watchlist_svc,
            sync=sync_svc,
            ws_hub=ws_hub,
            poller=poller,
            llm_gateway=llm_gateway,
            tool_registry=tool_registry,
            prompt_builder=prompt_builder,
            context_manager=context_manager,
            agent_runner=agent_runner,
            chat_service=chat_service,
            panel_service=panel_service,
            quant_store=quant_store,
            subprocess_runner=subprocess_runner,
            screener=screener_svc,
            backtest=backtest_svc,
            workflow_store=workflow_store,
            workflow_engine=workflow_engine,
            scheduler_store=scheduler_store,
            scheduler=scheduler_engine,
            timemachine_store=timemachine_store,
            analog_engine=analog_engine,
            peer_resolver=peer_resolver,
            drill_service=drill_service,
            coach_service=coach_service,
        )
        try:
            yield
        finally:
            await scheduler_engine.stop()
            await workflow_engine.shutdown()
            await backtest_svc.shutdown()
            await poller.stop()
            await stock_list_svc.shutdown()
            await sync_svc.shutdown()
            await router.aclose()
            warehouse.close()
            await sqlite.close()

    app = FastAPI(title="A-Share AI Research Workbench API", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(providers.router)
    app.include_router(market.router)
    app.include_router(lhb.router)
    app.include_router(anomalies.router)
    app.include_router(notifications.router)
    app.include_router(llm.router)
    app.include_router(agents.router)
    app.include_router(chat.router)
    app.include_router(screener.router)
    app.include_router(backtest.router)
    app.include_router(workflow.router)
    app.include_router(scheduler.router)
    app.include_router(stocks.router)
    app.include_router(watchlist.router)
    app.include_router(preferences.router)
    app.include_router(sync.router)
    app.include_router(timemachine.router)
    app.include_router(ws_router.router)
    return app


app = create_app()
