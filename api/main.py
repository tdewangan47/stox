"""
Starlette ASGI application factory for the NSE Stock Predictor.

Replaces the stdlib http.server handler with a modern async framework:
  - Same REST routes and responses as the legacy handler
  - WebSocket endpoint for real-time updates
  - Security middleware (Host, CSRF, Origin checks)
  - SPA serving with deep-link fallback (placeholder, built Angular app goes here)
  - Lifespan context to start QuotePoller and Scheduler threads
"""

import os
import sys
import asyncio
import threading
from datetime import datetime
from typing import Callable, Any

from starlette.applications import Starlette
from starlette.routing import Route, Mount, WebSocketRoute
from starlette.responses import JSONResponse, FileResponse, HTMLResponse
from starlette.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.logging_utils import redirect_null_streams_to_rotating_log
redirect_null_streams_to_rotating_log(os.path.join(PROJECT_ROOT, "storage", "server.log"))

from config import (
    CACHE_DB_PATH, ENGINE_LABEL, SYMBOLS_PARQUET_PATH, DASHBOARD_HOST,
    QUOTE_SOURCES, QUOTE_POLL_ENABLED, QUOTE_POLL_SECONDS, AUTO_SCHEDULE, MAX_SYMBOL_WORKERS
)
from storage.cache_manager import CacheManager
from storage.queue_manager import QueueManager
from graph import MultiAgentWorkflow
from tools.historical_data_tools import HistoricalDataEngine
from tools.tech_tools import TechnicalAnalysisEngine
from tools.events_tools import EventsEngine
from tools.long_term_strategy import long_term_engine
from agents.macro_sentinel import BackgroundMacroSentinel
from tools.quote_tools import QuoteService, QuotePoller
from tools.scheduler import Scheduler
from tools import events_bus
from api.observability import ObservabilityMiddleware
from api.routes import routes, set_managers
from api.services import load_active_monitored_symbols, invalidate_stocks_cache, start_background_cache_warmer
from api.security import SecurityMiddleware, WebSocketSecurityMiddleware
from api.ws import websocket_endpoint, manager as ws_manager


# ===================================================================================== Singletons

cache_mgr = CacheManager()
queue_mgr = QueueManager()
hist_engine = HistoricalDataEngine(cache_manager=cache_mgr)
tech_engine = TechnicalAnalysisEngine(rag_engine=hist_engine, cache_manager=cache_mgr)
events_engine = EventsEngine(cache_manager=cache_mgr)
quote_service = QuoteService(cache_mgr, sources=QUOTE_SOURCES)
quote_poller = QuotePoller(
    quote_service,
    symbols_loader=lambda: [x["symbol"] for x in load_active_monitored_symbols()],
    poll_seconds=QUOTE_POLL_SECONDS,
)
_workflow_instance = None
_scheduler_instance = None
_sentinel_instance = None


def get_workflow():
    """Lazy-load workflow instance."""
    global _workflow_instance
    if _workflow_instance is None:
        _workflow_instance = MultiAgentWorkflow(cache_mgr)
    return _workflow_instance


# ===================================================================================== Lifespan


async def lifespan(app: Starlette):
    """Startup and shutdown context for the app."""
    global _scheduler_instance, _sentinel_instance

    # Startup
    print("🚀 [Starlette] Starting up...", flush=True)

    # Attach runtime services to app.state for lifespan DI
    app.state.cache_mgr = cache_mgr
    app.state.queue_mgr = queue_mgr
    app.state.hist_engine = hist_engine
    app.state.tech_engine = tech_engine
    app.state.events_engine = events_engine
    app.state.quote_service = quote_service
    app.state.quote_poller = quote_poller

    # Enable optional cross-process Redis events bridge (no-op when REDIS_URL is unset)
    events_bus.enable_redis_bridge()

    # Pre-warm heavy dashboard & table caches in background so first page loads don't stall
    start_background_cache_warmer(cache_mgr, queue_mgr, hist_engine, tech_engine, events_engine)

    # Start quote poller only when enabled (disable on API when dedicated worker polls)
    if QUOTE_POLL_ENABLED:
        quote_poller.start()
        print(f"📊 [QuotePoller] Started (polls every {QUOTE_POLL_SECONDS}s while market is open)", flush=True)
    else:
        print("📊 [QuotePoller] Disabled on API (delegated to worker)", flush=True)

    # Start scheduler & market-hours aware macro sentinel if enabled
    if AUTO_SCHEDULE:
        _scheduler_instance = Scheduler(
            cache_mgr,
            workflow_getter=get_workflow,
            symbols_loader=load_active_monitored_symbols,
            max_workers=MAX_SYMBOL_WORKERS,
            on_symbol_done=queue_mgr.mark_completed,
        )
        _scheduler_instance.start()
        _sentinel_instance = BackgroundMacroSentinel(cache_mgr)
        _sentinel_instance.start()
        print("🗓️ [Scheduler] Auto-schedule ON (pre-market 08:45 IST, post-close 16:00 IST) + MacroSentinel", flush=True)

    # Subscribe to events_bus for WebSocket broadcast
    event_loop = asyncio.get_event_loop()

    _CACHE_INVALIDATION_EVENTS = {
        "analysis_done", "symbol_done", "batch_done",
        "symbol_added", "symbol_removed", "cache_invalidated",
    }

    def event_handler(event_type: str, payload: dict):
        """Broadcast events from backend threads/Redis to WebSocket clients & invalidate stale cache."""
        if event_type in _CACHE_INVALIDATION_EVENTS:
            invalidate_stocks_cache()

        async def broadcast():
            await ws_manager.broadcast({
                "type": event_type,
                "payload": payload,
                "timestamp": datetime.now().isoformat()
            })

        # Schedule the coroutine on the event loop (safe from threads)
        if event_loop.is_running():
            asyncio.run_coroutine_threadsafe(broadcast(), event_loop)

    events_bus.subscribe(event_handler)

    yield

    # Shutdown
    print("🛑 [Starlette] Shutting down...", flush=True)
    events_bus.disable_redis_bridge()
    if QUOTE_POLL_ENABLED:
        quote_poller.stop()
    if _scheduler_instance:
        _scheduler_instance.stop()
    if _sentinel_instance:
        _sentinel_instance.stop()


# ===================================================================================== App Factory


def create_app() -> Starlette:
    """Create and configure the Starlette app."""

    # Pass managers to routes so they can use them
    set_managers(
        cache_mgr, queue_mgr, hist_engine, tech_engine, events_engine,
        quote_poller, quote_service, get_workflow
    )

    # WebSocket route
    ws_routes = [
        WebSocketRoute("/ws", endpoint=websocket_endpoint),
    ]

    # API routes
    api_routes = routes

    # Merged routes
    all_routes = list(api_routes) + ws_routes

    # Serve built Angular SPA if present (with deep-link fallback to index.html)
    spa_dir = os.path.join(PROJECT_ROOT, "frontend", "dist", "stox", "browser")
    if os.path.isdir(spa_dir):
        from tools.web_security import resolve_within

        index_html = os.path.join(spa_dir, "index.html")

        async def serve_spa(request: Request):
            full_path = request.path_params.get("full_path", "").lstrip("/")
            if full_path.startswith("api/") or full_path == "api":
                return JSONResponse({"error": "Not found"}, status_code=404)
            if full_path:
                candidate = resolve_within(spa_dir, full_path)
                if candidate and os.path.isfile(candidate):
                    return FileResponse(candidate)
            if os.path.isfile(index_html):
                return FileResponse(index_html)
            return JSONResponse({"error": "SPA index.html not found"}, status_code=404)

        all_routes.append(Route("/", endpoint=serve_spa, methods=["GET"]))
        all_routes.append(Route("/{full_path:path}", endpoint=serve_spa, methods=["GET"]))

    # Create app with lifespan
    app = Starlette(
        routes=all_routes,
        lifespan=lifespan,
        debug=False
    )

    # Populate app.state eagerly so DI works both with and without lifespan
    app.state.cache_mgr = cache_mgr
    app.state.queue_mgr = queue_mgr
    app.state.hist_engine = hist_engine
    app.state.tech_engine = tech_engine
    app.state.events_engine = events_engine
    app.state.quote_service = quote_service
    app.state.quote_poller = quote_poller
    app.state.get_workflow = get_workflow

    # Add middleware (observability + loopback Host check and POST CSRF/Content-Type guard)
    app.add_middleware(ObservabilityMiddleware)
    app.add_middleware(SecurityMiddleware)

    # WebSocket security
    app = WebSocketSecurityMiddleware(app)

    return app


# For uvicorn: "uvicorn api.main:app"
app = create_app()
