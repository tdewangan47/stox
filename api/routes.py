"""
REST API routes for the Starlette app.

These are thin wrappers around service functions in api/services.py.
The actual logic is handler-independent and can be reused by any HTTP framework.
"""

import asyncio
import os
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from typing import Dict, Any
from starlette.routing import Route
from starlette.responses import Response
from starlette.requests import Request

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from config import SYMBOLS_PARQUET_PATH, ENGINE_LABEL, MAX_CONCURRENT_TRIGGERS
from tools.web_security import valid_symbol, resolve_within
from tools.quote_tools import build_quotes_response
from tools.outcome_tracker import compute_accuracy
from tools.symbol_search_tools import search_internet_symbols, add_symbol_to_json, remove_symbol_from_json
from tools.macro_tools import sort_macro_indicators
from api.observability import metrics_endpoint
from api.services import (
    safe_json_dumps, get_stocks_response_body, get_single_stock_data, get_history_response_body,
    get_top_pattern_picks, get_pre_breakout_projections, _load_symbols_list,
)
from tools import events_bus

_trigger_slots = threading.BoundedSemaphore(MAX_CONCURRENT_TRIGGERS)
_running_symbols = set()
_running_lock = threading.Lock()


def _json_response(data: Any, status_code: int = 200) -> Response:
    """Emit NaN/Infinity-safe JSON with consistent HTTP status code and no-store caching."""
    return Response(
        content=safe_json_dumps(data),
        status_code=status_code,
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


# Injected by app factory; these are set during app startup
_managers: Dict[str, Any] = {}

# Thread-safe single-flight TTL response cache for expensive read endpoints
_route_cache: Dict[str, tuple] = {}
_route_cache_meta_lock = threading.Lock()
_route_cache_key_locks: Dict[str, threading.Lock] = {}


def _ttl_cache_call(key: str, ttl_seconds: float, fn, force_refresh: bool = False):
    """Single-flight TTL cache: only one thread computes a given key at a time."""
    now = time.monotonic()
    if not force_refresh:
        cached = _route_cache.get(key)
        if cached is not None and (now - cached[0]) < ttl_seconds:
            return cached[1]

    with _route_cache_meta_lock:
        key_lock = _route_cache_key_locks.get(key)
        if key_lock is None:
            key_lock = threading.Lock()
            _route_cache_key_locks[key] = key_lock

    with key_lock:
        now = time.monotonic()
        if not force_refresh:
            cached = _route_cache.get(key)
            if cached is not None and (now - cached[0]) < ttl_seconds:
                return cached[1]
        val = fn()
        _route_cache[key] = (time.monotonic(), val)
        return val


def set_managers(cache_mgr, queue_mgr, hist_engine, tech_engine, events_engine, quote_poller, quote_service, get_workflow):
    """Called by the app factory to inject dependencies."""
    global _managers
    _managers = {
        "cache_mgr": cache_mgr,
        "queue_mgr": queue_mgr,
        "hist_engine": hist_engine,
        "tech_engine": tech_engine,
        "events_engine": events_engine,
        "quote_poller": quote_poller,
        "quote_service": quote_service,
        "get_workflow": get_workflow,
    }


def _get_manager(request: Request, name: str) -> Any:
    """Resolve a runtime dependency from request.app.state first, falling back to _managers."""
    app = getattr(request, "app", None)
    state = getattr(app, "state", None) if app is not None else None
    if state is not None and hasattr(state, name):
        val = getattr(state, name)
        if val is not None:
            return val
    return _managers.get(name)


# ===================================================================================== Routes

async def healthz(request: Request) -> Response:
    """GET /healthz: Lightweight liveness probe."""
    return _json_response({
        "status": "ok",
        "engine": ENGINE_LABEL,
        "timestamp": datetime.now().isoformat(),
    })


async def readyz(request: Request) -> Response:
    """GET /readyz: Readiness probe verifying SQLite connectivity and symbols parquet."""
    sqlite_ok = False
    cache_mgr = _get_manager(request, "cache_mgr")
    if cache_mgr is not None:
        try:
            with cache_mgr._get_connection() as conn:
                row = conn.execute("SELECT 1").fetchone()
                sqlite_ok = bool(row and row[0] == 1)
        except Exception:
            sqlite_ok = False

    symbols_ok = bool(SYMBOLS_PARQUET_PATH and os.path.isfile(SYMBOLS_PARQUET_PATH))
    is_ready = sqlite_ok and symbols_ok
    payload = {
        "status": "ready" if is_ready else "not_ready",
        "checks": {
            "sqlite": sqlite_ok,
            "symbols_parquet": symbols_ok,
        },
        "timestamp": datetime.now().isoformat(),
    }
    return _json_response(payload, status_code=200 if is_ready else 503)


async def status(request: Request) -> Response:
    """GET /api/status: Server status, queue, and macro indicators."""
    try:
        cache_mgr = _get_manager(request, "cache_mgr")
        queue_mgr = _get_manager(request, "queue_mgr")

        def _compute():
            q_status = queue_mgr.get_queue_status()
            shared_bulletin = cache_mgr.get_latest_market_bulletin()
            raw_macro = cache_mgr.get_cached_macro(max_age_hours=24) or cache_mgr.get_cached_macro(max_age_hours=72)
            macro_items = sort_macro_indicators(raw_macro)

            with _running_lock:
                running_syms = sorted(_running_symbols)
            sched = _managers.get("scheduler")
            sched_status = sched.get_status() if sched is not None and hasattr(sched, "get_status") else None

            return {
                "model": ENGINE_LABEL,
                "timestamp": datetime.now().isoformat(),
                "ws_enabled": True,
                "queue_status": q_status,
                "scheduler": sched_status,
                "running_symbols": running_syms,
                "bulletin": shared_bulletin,
                "macro_items": macro_items
            }

        resp_data = await asyncio.to_thread(_ttl_cache_call, "status", 3.0, _compute)
        return _json_response(resp_data)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def stocks(request: Request) -> Response:
    """GET /api/stocks: All stocks with latest analysis and live quotes. Supports ?universe=curated|midcap250|all_nse"""
    try:
        cache_mgr = _managers["cache_mgr"]
        queue_mgr = _managers["queue_mgr"]
        hist_engine = _managers["hist_engine"]
        tech_engine = _managers["tech_engine"]
        events_engine = _managers["events_engine"]

        universe = request.query_params.get("universe", "curated").lower().strip()
        if universe not in ("curated", "midcap250", "all_nse", "catalog"):
            universe = "curated"
        full = request.query_params.get("full", "").lower() in ("1", "true", "yes")

        body = await asyncio.to_thread(
            get_stocks_response_body,
            cache_mgr,
            queue_mgr,
            hist_engine,
            tech_engine,
            events_engine,
            universe=universe,
            summary_only=not full,
        )
        return Response(content=body, media_type="application/json", headers={"Cache-Control": "no-store"})
    except Exception as e:
        return _json_response({"error": str(e), "stocks": []}, status_code=500)


async def stock_detail(request: Request) -> Response:
    """GET /api/stock/{symbol}: Full detailed payload for a single stock."""
    try:
        sym = str(request.path_params.get("symbol") or "").upper().strip()
        if not sym or not valid_symbol(sym):
            return _json_response({"error": "Invalid symbol"}, status_code=400)
        item = await asyncio.to_thread(
            get_single_stock_data,
            sym,
            _managers["cache_mgr"],
            _managers["queue_mgr"],
            _managers["hist_engine"],
            _managers["tech_engine"],
            _managers["events_engine"],
        )
        if item is None:
            return _json_response({"error": f"Stock {sym} not found"}, status_code=404)
        return _json_response(item)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def quotes(request: Request) -> Response:
    """GET /api/quotes: Current live quotes for all symbols."""
    try:
        cache_mgr = _managers["cache_mgr"]
        quote_poller = _managers["quote_poller"]

        resp = await asyncio.to_thread(build_quotes_response, cache_mgr, quote_poller)
        return _json_response(resp)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def accuracy(request: Request) -> Response:
    """GET /api/accuracy: Prediction accuracy report."""
    try:
        cache_mgr = _managers["cache_mgr"]
        resp = await asyncio.to_thread(compute_accuracy, cache_mgr)
        return _json_response(resp)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def history(request: Request) -> Response:
    """GET /api/history?symbol=XXX&days=365&interval=1d: Chart data for a symbol."""
    try:
        cache_mgr = _managers["cache_mgr"]
        tech_engine = _managers["tech_engine"]

        query_params = request.query_params
        sym = query_params.get("symbol", "").upper().strip()
        if not sym:
            return _json_response({"error": "Missing symbol", "candles": []}, status_code=400)
        if not valid_symbol(sym):
            return _json_response({"error": "Invalid symbol", "candles": []}, status_code=400)

        raw_days = query_params.get("days", "365")
        try:
            days = int(''.join(c for c in str(raw_days) if c.isdigit())) or 365
        except Exception:
            days = 365

        interval = query_params.get("interval", "1d").strip() or "1d"
        body = await asyncio.to_thread(get_history_response_body, sym, days, cache_mgr, tech_engine, interval=interval)
        return Response(content=body, media_type="application/json", headers={"Cache-Control": "no-store"})
    except Exception as e:
        print(f"Error fetching chart data: {e}", flush=True)
        return _json_response({"error": str(e), "candles": []}, status_code=500)


async def valuation_chart(request: Request) -> Response:
    """GET /api/valuation-chart?symbol=XXX&type=pe&days=1825: Screener-style valuation & sales/margin charts."""
    try:
        cache_mgr = _managers.get("cache_mgr")
        hist_engine = _managers.get("hist_engine")
        query_params = request.query_params
        sym = query_params.get("symbol", "").upper().strip()
        if not sym:
            return _json_response({"error": "Missing symbol", "points": []}, status_code=400)
        if not valid_symbol(sym):
            return _json_response({"error": "Invalid symbol", "points": []}, status_code=400)
        chart_type = query_params.get("type", "pe").lower().strip() or "pe"
        raw_days = query_params.get("days", "365")
        try:
            days = int(''.join(c for c in str(raw_days) if c.isdigit())) or 365
        except Exception:
            days = 365
        from tools.valuation_chart_engine import get_valuation_chart_data
        data = await asyncio.to_thread(
            get_valuation_chart_data,
            sym,
            chart_type=chart_type,
            limit_days=days,
            hist_engine=hist_engine,
            cache_mgr=cache_mgr,
        )
        return _json_response(data)
    except Exception as e:
        print(f"Error fetching valuation chart: {e}", flush=True)
        return _json_response({"error": str(e), "points": []}, status_code=500)


async def events(request: Request) -> Response:
    """GET /api/events?symbol=XXX: Stock events and macro catalysts."""
    try:
        events_engine = _managers["events_engine"]

        query_params = request.query_params
        sym = query_params.get("symbol", "").upper().strip()
        if sym and not valid_symbol(sym):
            return _json_response({"error": "Invalid symbol"}, status_code=400)

        if sym:
            events_data = await asyncio.to_thread(events_engine.fetch_stock_events, sym)
        else:
            events_data = {
                "upcoming_macro_catalysts": await asyncio.to_thread(events_engine.get_upcoming_macro_events)
            }

        return _json_response(events_data)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def search_symbol(request: Request) -> Response:
    """GET /api/search-symbol?q=ABC: Search for symbols by partial ticker, company name, or sector."""
    try:
        query_params = request.query_params
        q_str = query_params.get("q", "").strip()
        matches = await asyncio.to_thread(search_internet_symbols, q_str)
        return _json_response({"query": q_str, "results": matches})
    except Exception as e:
        return _json_response({"error": str(e), "results": []}, status_code=500)


async def trigger(request: Request) -> Response:
    """POST /api/trigger: Manually trigger re-analysis of a single stock (semaphore-bounded)."""
    try:
        cache_mgr = _managers["cache_mgr"]
        queue_mgr = _managers["queue_mgr"]
        get_workflow = _managers["get_workflow"]

        data = await request.json()
        symbol = str(data.get("symbol", "")).upper().strip()

        if not symbol:
            return _json_response({"status": "error", "message": "Missing symbol"}, status_code=400)
        if not valid_symbol(symbol):
            return _json_response({"status": "error", "message": "Invalid symbol"}, status_code=400)

        c_name, c_sec = "", ""
        for univ in ("curated", "midcap250", "all_nse"):
            for s_item in _load_symbols_list(universe=univ):
                if s_item.get("symbol", "").upper() == symbol:
                    c_name = s_item.get("name", "")
                    c_sec = s_item.get("sector", "")
                    break
            if c_name:
                break

        with _running_lock:
            if symbol in _running_symbols:
                return _json_response({
                    "status": "already_running",
                    "symbol": symbol,
                    "message": f"{symbol} is already being analyzed.",
                })
            if not _trigger_slots.acquire(blocking=False):
                return _json_response({
                    "status": "busy",
                    "symbol": symbol,
                    "message": f"{MAX_CONCURRENT_TRIGGERS} analyses are already running. Try again shortly.",
                }, status_code=429)
            _running_symbols.add(symbol)

        def run_single():
            try:
                with cache_mgr._get_connection() as conn:
                    conn.execute("UPDATE persistent_stock_queue SET status = 'in_progress' WHERE symbol = ?", (symbol,))
                try:
                    get_workflow().run_analysis(symbol, company_name=c_name, sector=c_sec, force_refresh=True)
                    queue_mgr.mark_completed(symbol)
                    events_bus.publish(events_bus.ANALYSIS_DONE, {
                        "symbol": symbol,
                        "timestamp": datetime.now().isoformat(),
                    })
                except Exception as e:
                    print(f"⚠️ Error in single stock analysis for {symbol}: {e}")
                    with cache_mgr._get_connection() as conn:
                        conn.execute("UPDATE persistent_stock_queue SET status = 'pending' WHERE symbol = ?", (symbol,))
            finally:
                with _running_lock:
                    _running_symbols.discard(symbol)
                _trigger_slots.release()

        threading.Thread(target=run_single, daemon=True).start()
        return _json_response({"status": "triggered", "symbol": symbol})
    except Exception as e:
        return _json_response({"status": "error", "message": str(e)}, status_code=500)


async def trigger_bulk(request: Request) -> Response:
    """POST /api/trigger-bulk: Refresh candles & re-analyze a list of selected symbols in background."""
    try:
        cache_mgr = _managers["cache_mgr"]
        queue_mgr = _managers["queue_mgr"]
        get_workflow = _managers["get_workflow"]

        data = await request.json()
        raw_syms = data.get("symbols") or []
        if not isinstance(raw_syms, list) or not raw_syms:
            return _json_response({"status": "error", "message": "Missing symbols list"}, status_code=400)

        symbols = []
        seen = set()
        for s in raw_syms[:500]:
            su = str(s or "").upper().strip()
            if su and su not in seen and valid_symbol(su):
                seen.add(su)
                symbols.append(su)
        if not symbols:
            return _json_response({"status": "error", "message": "No valid symbols provided"}, status_code=400)

        from storage.symbol_store import get_symbol_store
        store = get_symbol_store()
        meta_map = {
            str(r.get("symbol") or "").upper(): (r.get("name", ""), r.get("sector", ""))
            for r in store.list_symbols(universe="catalog", active_only=False)
        }

        def _run_bulk():
            try:
                from tools.historical_data import HistoricalDataEngine
                hist = HistoricalDataEngine(cache_manager=cache_mgr)
                try:
                    hist.sync_all_symbols(symbols, force_refresh=True)
                except Exception as sync_err:
                    print(f"⚠️ Bulk candle sync warning: {sync_err}")

                wf = get_workflow()
                for sym in symbols:
                    c_name, c_sec = meta_map.get(sym, ("", ""))
                    try:
                        with cache_mgr._get_connection() as conn:
                            conn.execute("UPDATE persistent_stock_queue SET status = 'in_progress' WHERE symbol = ?", (sym,))
                        wf.run_analysis(sym, company_name=c_name, sector=c_sec, force_refresh=True)
                        queue_mgr.mark_completed(sym)
                        events_bus.publish(events_bus.ANALYSIS_DONE, {
                            "symbol": sym,
                            "timestamp": datetime.now().isoformat(),
                        })
                    except Exception as e:
                        print(f"⚠️ Bulk refresh error for {sym}: {e}")
            except Exception as outer_err:
                print(f"⚠️ Bulk refresh worker failed: {outer_err}")

        threading.Thread(target=_run_bulk, daemon=True).start()
        return _json_response({
            "status": "triggered",
            "count": len(symbols),
            "symbols": symbols,
            "message": f"Queued candle sync & re-analysis for {len(symbols)} stock(s).",
        })
    except Exception as e:
        return _json_response({"status": "error", "message": str(e)}, status_code=500)


async def analyze_preview(request: Request) -> Response:
    """POST /api/analyze-preview: Run full multi-agent analysis on any symbol WITHOUT adding it to the catalog."""
    try:
        cache_mgr = _get_manager(request, "cache_mgr")
        queue_mgr = _get_manager(request, "queue_mgr")
        hist_engine = _get_manager(request, "hist_engine")
        tech_engine = _get_manager(request, "tech_engine")
        events_engine = _get_manager(request, "events_engine")
        get_workflow = _get_manager(request, "get_workflow")

        data = await request.json()
        symbol = str(data.get("symbol", "")).upper().strip()
        c_name = str(data.get("name", "")).strip()[:120]
        c_sec = str(data.get("sector", "")).strip()[:80]

        if not symbol:
            return _json_response({"status": "error", "message": "Missing symbol"}, status_code=400)
        if not valid_symbol(symbol):
            return _json_response({"status": "error", "message": "Invalid symbol"}, status_code=400)

        # Check whether the symbol is already in the catalog (read-only lookup, never mutates catalog)
        catalog_syms = {str(s.get("symbol", "")).upper() for s in _load_symbols_list(universe="catalog")}
        in_catalog = symbol in catalog_syms

        if not c_name:
            for univ in ("catalog", "curated", "midcap250", "all_nse"):
                for s_item in _load_symbols_list(universe=univ):
                    if s_item.get("symbol", "").upper() == symbol:
                        c_name = s_item.get("name", "")
                        c_sec = c_sec or s_item.get("sector", "")
                        break
                if c_name:
                    break

        with _running_lock:
            if symbol in _running_symbols:
                return _json_response({
                    "status": "already_running",
                    "symbol": symbol,
                    "message": f"{symbol} is already being analyzed.",
                }, status_code=409)
            if not _trigger_slots.acquire(blocking=False):
                return _json_response({
                    "status": "busy",
                    "symbol": symbol,
                    "message": f"{MAX_CONCURRENT_TRIGGERS} analyses are already running. Try again shortly.",
                }, status_code=429)
            _running_symbols.add(symbol)

        def _run_preview():
            try:
                get_workflow().run_analysis(
                    symbol,
                    company_name=c_name or symbol,
                    sector=c_sec or "NSE",
                    force_refresh=True,
                )
                return get_single_stock_data(
                    symbol, cache_mgr, queue_mgr, hist_engine, tech_engine, events_engine
                )
            finally:
                with _running_lock:
                    _running_symbols.discard(symbol)
                _trigger_slots.release()

        payload = await asyncio.to_thread(_run_preview)
        if not payload:
            return _json_response({
                "status": "error",
                "symbol": symbol,
                "message": f"Unable to produce analysis for {symbol}. Verify the NSE ticker.",
            }, status_code=404)

        return _json_response({
            "status": "ok",
            "symbol": symbol,
            "in_catalog": in_catalog,
            "stock": payload,
        })
    except Exception as e:
        return _json_response({"status": "error", "message": str(e)}, status_code=500)


async def kite_status(request: Request) -> Response:
    """GET /api/kite/status: Non-secret Kite Connect read-only session status."""
    try:
        import json as _json
        from tools.quote_tools import KITE_TOKEN_PATH

        api_key = os.getenv("KITE_API_KEY", "").strip()
        has_secret = bool(os.getenv("KITE_API_SECRET", "").strip())
        has_token = False
        token_created = None
        token_user = None
        token_valid_today = False

        if os.path.exists(KITE_TOKEN_PATH):
            try:
                with open(KITE_TOKEN_PATH, "r", encoding="utf-8") as fh:
                    tdata = _json.load(fh)
                if isinstance(tdata, dict):
                    has_token = bool(str(tdata.get("access_token", "")).strip())
                    token_created = tdata.get("created")
                    token_user = tdata.get("user_id")
                    if not api_key and tdata.get("api_key"):
                        api_key = str(tdata["api_key"]).strip()
                    if has_token and isinstance(token_created, str):
                        token_valid_today = token_created.startswith(datetime.now().strftime("%Y-%m-%d"))
            except Exception:
                pass

        login_url = f"https://kite.zerodha.com/connect/login?api_key={urllib.parse.quote(api_key)}&v=3" if api_key else None
        return _json_response({
            "configured": bool(api_key and has_secret),
            "has_api_key": bool(api_key),
            "has_api_secret": has_secret,
            "has_token": has_token,
            "token_created": token_created,
            "token_user": token_user,
            "token_valid_today": token_valid_today,
            "login_url": login_url,
            "mode": "READ_ONLY_ADVISORY",
        })
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def kite_session_exchange(request: Request) -> Response:
    """POST /api/kite/session: Exchange Zerodha request_token for daily read-only access_token.
    API secret is read from env (or one-time request body) and is NEVER written to disk or logged.
    """
    try:
        import json as _json
        from tools.quote_tools import KITE_TOKEN_PATH

        data = await request.json()
        raw_token = str(data.get("request_token", "")).strip()
        if not raw_token:
            return _json_response({"status": "error", "message": "Missing request_token or redirect URL."}, status_code=400)

        # Allow pasting either raw request_token or full Zerodha redirect URL
        if "request_token=" in raw_token:
            parsed = urllib.parse.urlparse(raw_token)
            qs = urllib.parse.parse_qs(parsed.query)
            raw_token = (qs.get("request_token") or [""])[0].strip()
        if not raw_token or len(raw_token) > 128:
            return _json_response({"status": "error", "message": "Could not extract a valid request_token."}, status_code=400)

        api_key = str(data.get("api_key", "")).strip() or os.getenv("KITE_API_KEY", "").strip()
        api_secret = str(data.get("api_secret", "")).strip() or os.getenv("KITE_API_SECRET", "").strip()
        if not api_key or not api_secret:
            return _json_response({
                "status": "error",
                "message": "KITE_API_KEY and KITE_API_SECRET are required (set in .env or provide once below).",
            }, status_code=400)

        def _exchange():
            from kiteconnect import KiteConnect
            kite = KiteConnect(api_key=api_key)
            session = kite.generate_session(raw_token, api_secret=api_secret)
            access_token = session.get("access_token")
            if not access_token:
                raise RuntimeError("Kite did not return an access_token")
            os.makedirs(os.path.dirname(os.path.abspath(KITE_TOKEN_PATH)), exist_ok=True)
            tmp_path = f"{KITE_TOKEN_PATH}.{os.getpid()}.tmp"
            payload = {
                "access_token": access_token,
                "api_key": api_key,
                "user_id": session.get("user_id", ""),
                "created": datetime.now().isoformat(),
            }
            with open(tmp_path, "w", encoding="utf-8") as fh:
                _json.dump(payload, fh)
            os.replace(tmp_path, KITE_TOKEN_PATH)
            return payload["user_id"], payload["created"]

        user_id, created = await asyncio.to_thread(_exchange)
        return _json_response({
            "status": "ok",
            "message": "Kite read-only session activated for today.",
            "token_user": user_id,
            "token_created": created,
            "token_valid_today": True,
        })
    except ImportError:
        return _json_response({"status": "error", "message": "kiteconnect package is not installed."}, status_code=500)
    except Exception as e:
        return _json_response({"status": "error", "message": f"Kite session exchange failed: {e}"}, status_code=400)


async def add_symbol(request: Request) -> Response:
    """POST /api/add-symbol: Add a symbol to the watchlist."""
    try:
        data = await request.json()
        sym = str(data.get("symbol", "")).upper().strip()
        name = str(data.get("name", "")).strip()[:120]
        sector = str(data.get("sector", "")).strip()[:80]
        sub_sector = str(data.get("sub_sector", "")).strip()[:120]
        raw_tags = data.get("tags")
        tags = [str(t).strip()[:48] for t in raw_tags if str(t).strip()] if isinstance(raw_tags, list) else None
        exchange = str(data.get("exchange", "NSE")).strip()[:10]

        if not valid_symbol(sym):
            return _json_response({"status": "error", "message": "Invalid symbol"}, status_code=400)

        result = add_symbol_to_json(
            symbol=sym,
            name=name,
            sector=sector,
            exchange=exchange,
            queue_manager=_managers.get("queue_mgr"),
            sub_sector=sub_sector,
            tags=tags or None,
        )
        # Auto-start background analysis immediately after adding a new symbol
        if isinstance(result, dict) and result.get("status") in ("added", "success", "exists"):
            cache_mgr = _managers.get("cache_mgr")
            queue_mgr = _managers.get("queue_mgr")
            get_workflow = _managers.get("get_workflow")
            started = False
            with _running_lock:
                if sym not in _running_symbols and _trigger_slots.acquire(blocking=False):
                    _running_symbols.add(sym)
                    started = True
            if started and get_workflow and cache_mgr and queue_mgr:
                def _run_added():
                    try:
                        with cache_mgr._get_connection() as conn:
                            conn.execute("UPDATE persistent_stock_queue SET status = 'in_progress' WHERE symbol = ?", (sym,))
                        try:
                            get_workflow().run_analysis(sym, company_name=name, sector=sector, force_refresh=True)
                            queue_mgr.mark_completed(sym)
                            events_bus.publish(events_bus.ANALYSIS_DONE, {
                                "symbol": sym,
                                "timestamp": datetime.now().isoformat()
                            })
                        except Exception as e:
                            print(f"⚠️ Error in auto-analysis for newly added {sym}: {e}")
                            with cache_mgr._get_connection() as conn:
                                conn.execute("UPDATE persistent_stock_queue SET status = 'pending' WHERE symbol = ?", (sym,))
                    finally:
                        with _running_lock:
                            _running_symbols.discard(sym)
                        _trigger_slots.release()
                threading.Thread(target=_run_added, daemon=True).start()
                result["analysis_triggered"] = True
        return _json_response(result)
    except Exception as e:
        return _json_response({"status": "error", "message": str(e)}, status_code=500)


async def remove_symbol(request: Request) -> Response:
    """POST /api/remove-symbol: Remove a symbol from the watchlist."""
    try:
        data = await request.json()
        sym = str(data.get("symbol", "")).upper().strip()

        if not valid_symbol(sym):
            return _json_response({"status": "error", "message": "Invalid symbol"}, status_code=400)

        result = remove_symbol_from_json(symbol=sym)
        return _json_response(result)
    except Exception as e:
        return _json_response({"status": "error", "message": str(e)}, status_code=500)


async def portfolio(request: Request) -> Response:
    """GET /api/portfolio: User's portfolio holdings with multi-agent long-term & swing diagnostics."""
    try:
        from tools.kite_portfolio import KitePortfolioEngine
        cache_mgr = _managers.get("cache_mgr")
        engine = KitePortfolioEngine(cache_manager=cache_mgr)
        data = await asyncio.to_thread(engine.evaluate_portfolio)
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e), "summary": {}, "holdings": []}, status_code=500)


async def fundamental_picks(request: Request) -> Response:
    """GET /api/fundamental-picks: Top 10 fundamentally sound stocks at the right technical entry."""
    try:
        from api.services import get_fundamental_picks_data
        cache_mgr = _managers.get("cache_mgr")
        universe = request.query_params.get("universe", "curated").lower().strip()
        refresh = request.query_params.get("refresh", "") in ("1", "true", "yes") or request.query_params.get("force", "") in ("1", "true", "yes")
        data = await asyncio.to_thread(get_fundamental_picks_data, cache_mgr, universe=universe, force_refresh=refresh)
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e), "picks": [], "count": 0}, status_code=500)


async def macro_risk_shield(request: Request) -> Response:
    """GET /api/macro-risk-shield: Multi-tier macro risk level and portfolio safeguarding playbook."""
    try:
        from tools.macro_tools import GlobalMacroEngine, compute_macro_sentiment
        from tools.macro_risk_shield import build_macro_risk_shield
        from tools.kite_portfolio import KitePortfolioEngine

        cache_mgr = _managers.get("cache_mgr")

        def _compute():
            macro_engine = GlobalMacroEngine(cache_mgr)
            macro_res = macro_engine.fetch_macro_indicators(max_age_hours=12)
            indicators = macro_res.get("indicators", [])
            sentiment = compute_macro_sentiment(indicators)

            holdings = []
            try:
                port_engine = KitePortfolioEngine(cache_manager=cache_mgr)
                port_data = port_engine.evaluate_portfolio()
                holdings = port_data.get("holdings", [])
            except Exception:
                pass

            return build_macro_risk_shield(sentiment, holdings)

        shield_data = await asyncio.to_thread(_ttl_cache_call, "macro_risk_shield", 120.0, _compute)
        return _json_response(shield_data)
    except Exception as e:
        return _json_response({"error": str(e), "risk_key": "UNAVAILABLE", "risk_label": "⚪ UNAVAILABLE"}, status_code=500)


async def market_scanner(request: Request) -> Response:
    """GET /api/market-scanner: Returns latest market scan results of strong non-symbols.json stocks."""
    try:
        from tools.market_scanner import get_latest_cached_scan, run_market_scan
        cached = get_latest_cached_scan()
        if cached.get("stocks"):
            return _json_response(cached)

        threading.Thread(target=run_market_scan, kwargs={"max_scan_count": 25, "top_n": 10}, daemon=True).start()
        return _json_response({"status": "scanning", "stocks": [], "message": "Initial market scan in progress..."})
    except Exception as e:
        return _json_response({"error": str(e), "stocks": []}, status_code=500)


async def market_scanner_trigger(request: Request) -> Response:
    """POST /api/market-scanner/scan: Triggers a fresh scan of non-watchlist stocks."""
    try:
        from tools.market_scanner import run_market_scan
        threading.Thread(target=run_market_scan, kwargs={"max_scan_count": 50, "top_n": 15}, daemon=True).start()
        return _json_response({"status": "triggered", "message": "Market scan started in background"})
    except Exception as e:
        return _json_response({"status": "error", "message": str(e)}, status_code=500)


async def auto_breakout_alerts(request: Request) -> Response:
    """GET /api/alerts/auto: Automatic breakout, near-pivot, and invalidation alerts for high-conviction setups."""
    try:
        from tools.auto_alerts import get_auto_breakout_alerts
        cache_mgr = _managers["cache_mgr"]
        tech_engine = _managers["tech_engine"]
        payload = await asyncio.to_thread(
            _ttl_cache_call,
            "auto_breakout_alerts",
            60.0,
            lambda: get_auto_breakout_alerts(cache_mgr, tech_engine),
        )
        return _json_response(payload)
    except Exception as e:
        return _json_response({"error": str(e), "alerts": [], "total": 0}, status_code=500)


async def top_patterns(request: Request) -> Response:
    """GET /api/patterns/top: High-conviction technical chart patterns across all analyzed stocks."""
    try:
        cache_mgr = _managers["cache_mgr"]
        tech_engine = _managers["tech_engine"]
        min_upside = float(request.query_params.get("min_upside", 0.0))
        picks = await asyncio.to_thread(
            _ttl_cache_call,
            f"top_patterns:{min_upside}",
            60.0,
            lambda: get_top_pattern_picks(cache_mgr, tech_engine, min_upside=min_upside),
        )
        return _json_response({"count": len(picks), "picks": picks})
    except Exception as e:
        return _json_response({"error": str(e), "picks": []}, status_code=500)


async def pre_breakout_patterns(request: Request) -> Response:
    """GET /api/patterns/pre-breakout: Forming bullish setups about to break out with 4-week projections."""
    try:
        cache_mgr = _managers["cache_mgr"]
        tech_engine = _managers["tech_engine"]
        universe = request.query_params.get("universe", "monitored").lower().strip()
        if universe not in ("monitored", "curated", "midcap250", "all_nse", "all"):
            universe = "monitored"
        include_fresh = request.query_params.get("include_fresh", "1").strip() not in ("0", "false", "no")
        high_conviction = request.query_params.get("high_conviction", "1").strip() not in ("0", "false", "no")
        try:
            limit = max(1, min(int(request.query_params.get("limit", "60")), 200))
        except (ValueError, TypeError):
            limit = 60
        payload = await asyncio.to_thread(
            _ttl_cache_call,
            f"pre_breakout:{universe}:{include_fresh}:{high_conviction}:{limit}",
            60.0,
            lambda: get_pre_breakout_projections(
                cache_mgr,
                tech_engine,
                universe=universe,
                include_fresh=include_fresh,
                limit=limit,
                high_conviction_only=high_conviction,
            ),
        )
        return _json_response(payload)
    except Exception as e:
        return _json_response({"error": str(e), "count": 0, "picks": []}, status_code=500)


async def favicon(request: Request) -> Response:
    """GET /favicon.ico: Empty response."""
    return Response(status_code=204)


async def company_profile(request: Request) -> Response:
    """GET /api/company/{ticker}: Full company profile including forensic analysis, governance, and peers."""
    try:
        ticker = request.path_params.get("ticker", "").upper().strip()
        if not ticker or not valid_symbol(ticker):
            return _json_response({"error": "Invalid ticker"}, status_code=400)

        cache_mgr = _managers.get("cache_mgr")
        from tools.forensic_financial_engine import ForensicFinancialEngine
        forensic_engine = ForensicFinancialEngine(cache_manager=cache_mgr)
        analysis = await asyncio.to_thread(forensic_engine.analyze_company, ticker)

        gov = analysis.get("governance_telemetry", {})
        eq = analysis.get("earnings_quality", {})

        exc_amt = eq.get("exceptional_items")
        exc_items = [
            {
                "description": "Exceptional Items",
                "amount": exc_amt,
                "type": "income" if exc_amt >= 0 else "expense",
                "category": "Other",
            }
        ] if (exc_amt is not None and exc_amt != 0.0) else []

        company_data = {
            "ticker": ticker,
            "exchange": "NSE",
            "name": analysis.get("company_name", ticker),
            "sector": analysis.get("sector", "N/A"),
            "promoterHoldingPct": gov.get("promoter_holding_pct"),
            "promoterPledgePct": gov.get("promoter_pledge_pct"),
            "auditRiskScore": gov.get("audit_risk_score"),
            "governanceGrade": gov.get("governance_grade", "UNAUDITED"),
            "earningsQuality": {
                "reportedPAT": eq.get("reported_pat"),
                "adjustedPAT": eq.get("adjusted_pat"),
                "sustainablePAT": eq.get("sustainable_pat"),
                "exceptionalItems": exc_items,
                "redFlag": eq.get("quality_grade") in ("SEVERELY_DISTORTED", "MODERATELY_DISTORTED")
            },
            "forensicAnalysis": analysis
        }
        return _json_response(company_data)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def earnings_profile(request: Request) -> Response:
    """GET /api/earnings/{ticker}: Earnings quality and exceptional items breakdown."""
    try:
        ticker = request.path_params.get("ticker", "").upper().strip()
        if not ticker or not valid_symbol(ticker):
            return _json_response({"error": "Invalid ticker"}, status_code=400)

        cache_mgr = _managers.get("cache_mgr")
        from tools.forensic_financial_engine import ForensicFinancialEngine
        forensic_engine = ForensicFinancialEngine(cache_manager=cache_mgr)
        analysis = await asyncio.to_thread(forensic_engine.analyze_company, ticker)
        eq = analysis.get("earnings_quality", {})
        exc_amt = eq.get("exceptional_items")

        return _json_response({
            "reportedPAT": eq.get("reported_pat"),
            "adjustedPAT": eq.get("adjusted_pat"),
            "sustainablePAT": eq.get("sustainable_pat"),
            "exceptionalItems": [
                {
                    "description": "Exceptional Items",
                    "amount": exc_amt,
                    "type": "income" if exc_amt >= 0 else "expense",
                    "category": "Other"
                }
            ] if (exc_amt is not None and exc_amt != 0.0) else []
        })
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def financial_income(request: Request) -> Response:
    """GET /api/financial/{ticker}/income: Income statements."""
    try:
        ticker = request.path_params.get("ticker", "").upper().strip()
        if not ticker or not valid_symbol(ticker):
            return _json_response({"error": "Invalid ticker"}, status_code=400)

        cache_mgr = _managers.get("cache_mgr")
        from tools.forensic_financial_engine import ForensicFinancialEngine
        forensic_engine = ForensicFinancialEngine(cache_manager=cache_mgr)
        analysis = await asyncio.to_thread(forensic_engine.analyze_company, ticker)
        eq = analysis.get("earnings_quality", {})
        cf = analysis.get("cash_conversion", {})

        statements = [
            {
                "period": "LTM",
                "revenue": eq.get("revenue"),
                "revenueGrowthPct": cf.get("revenue_growth_pct"),
                "reportedPAT": eq.get("reported_pat"),
                "exceptionalItems": eq.get("exceptional_items"),
                "sustainablePAT": eq.get("sustainable_pat")
            }
        ]
        return _json_response(statements)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def financial_balance(request: Request) -> Response:
    """GET /api/financial/{ticker}/balance: Balance sheet telemetry."""
    try:
        ticker = request.path_params.get("ticker", "").upper().strip()
        if not ticker or not valid_symbol(ticker):
            return _json_response({"error": "Invalid ticker"}, status_code=400)

        cache_mgr = _managers.get("cache_mgr")
        from tools.forensic_financial_engine import ForensicFinancialEngine
        forensic_engine = ForensicFinancialEngine(cache_manager=cache_mgr)
        analysis = await asyncio.to_thread(forensic_engine.analyze_company, ticker)
        solv = analysis.get("solvency_health", {})

        statements = [
            {
                "period": "LTM",
                "totalDebt": solv.get("total_debt"),
                "totalCash": solv.get("total_cash"),
                "netDebt": solv.get("net_debt"),
                "currentRatio": solv.get("current_ratio"),
                "debtToEquity": solv.get("debt_to_equity")
            }
        ]
        return _json_response(statements)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def financial_cashflow(request: Request) -> Response:
    """GET /api/financial/{ticker}/cashflow: Cash flow statements."""
    try:
        ticker = request.path_params.get("ticker", "").upper().strip()
        if not ticker or not valid_symbol(ticker):
            return _json_response({"error": "Invalid ticker"}, status_code=400)

        cache_mgr = _managers.get("cache_mgr")
        from tools.forensic_financial_engine import ForensicFinancialEngine
        forensic_engine = ForensicFinancialEngine(cache_manager=cache_mgr)
        analysis = await asyncio.to_thread(forensic_engine.analyze_company, ticker)
        cf = analysis.get("cash_conversion", {})

        statements = [
            {
                "period": "LTM",
                "cashFromOperations": cf.get("cfo"),
                "capitalExpenditure": cf.get("capex"),
                "freeCashFlow": cf.get("fcf"),
                "cfoToPatRatio": cf.get("cfo_to_pat_ratio")
            }
        ]
        return _json_response(statements)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def sector_cycles_get(request: Request) -> Response:
    """GET /api/sector-cycles: Deterministic sector quality, trend, 100Y cycle & Fibonacci timing."""
    try:
        refresh = str(request.query_params.get("refresh", "0")).strip().lower() in ("1", "true", "yes")
        from tools.sector_cycle_engine import get_sector_cycles_report
        payload = await asyncio.to_thread(
            _ttl_cache_call,
            "sector_cycles",
            120.0,
            lambda: get_sector_cycles_report(refresh),
            refresh,
        )
        return _json_response(payload)
    except Exception as e:
        return _json_response({"error": str(e), "sectors": []}, status_code=500)


async def sector_research_list(request: Request) -> Response:
    """GET /api/sector-research: List saved LLM sector research runs from SQLite."""
    try:
        cache_mgr = _managers["cache_mgr"]
        runs = cache_mgr.list_sector_research_runs()
        return _json_response({"runs": runs})
    except Exception as e:
        return _json_response({"error": str(e), "runs": []}, status_code=500)


async def sector_research_create(request: Request) -> Response:
    """POST /api/sector-research: Run Gemini sector decomposition + existing Stox stock analysis."""
    try:
        cache_mgr = _managers["cache_mgr"]
        data = await request.json()
        if not isinstance(data, dict):
            return _json_response({"error": "Invalid JSON body"}, status_code=400)
        sector_query = str(data.get("sector", "")).strip()
        if not sector_query or len(sector_query) > 200:
            return _json_response({"error": "Provide a valid sector query (1-200 chars)"}, status_code=400)
        use_search = bool(data.get("use_search", False))
        force_refresh = bool(data.get("force_refresh", False))

        from tools.sector_research_engine import SectorResearchEngine
        engine = SectorResearchEngine(cache_manager=cache_mgr)
        result = await asyncio.to_thread(
            engine.run_research,
            sector_query,
            use_search=use_search,
            force_refresh=force_refresh,
        )
        return _json_response(result)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def sector_research_detail(request: Request) -> Response:
    """GET /api/sector-research/{run_id}: Get full value-chain & ranked stocks for a run."""
    try:
        cache_mgr = _managers["cache_mgr"]
        run_id = int(request.path_params.get("run_id", 0))
        run = cache_mgr.get_sector_research_run(run_id)
        if not run:
            return _json_response({"error": "Sector research run not found"}, status_code=404)
        return _json_response(run)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def sector_research_rescore(request: Request) -> Response:
    """POST /api/sector-research/{run_id}/rescore: Re-score stored stocks using existing Stox tools."""
    try:
        cache_mgr = _managers["cache_mgr"]
        run_id = int(request.path_params.get("run_id", 0))
        from tools.sector_research_engine import SectorResearchEngine
        engine = SectorResearchEngine(cache_manager=cache_mgr)
        result = await asyncio.to_thread(engine.rescore_run, run_id)
        if not result:
            return _json_response({"error": "Sector research run not found"}, status_code=404)
        return _json_response(result)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def sector_research_delete(request: Request) -> Response:
    """DELETE / POST /api/sector-research/{run_id}/delete: Remove a saved run."""
    try:
        cache_mgr = _managers["cache_mgr"]
        run_id = int(request.path_params.get("run_id", 0))
        deleted = cache_mgr.delete_sector_research_run(run_id)
        if not deleted:
            return _json_response({"error": "Sector research run not found"}, status_code=404)
        return _json_response({"status": "deleted", "id": run_id})
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def catalyst_early_warning(request: Request) -> Response:
    """GET /api/catalysts/early-warning?tier=&symbol=&limit=: Scored corporate catalysts."""
    try:
        cache_mgr = _managers["cache_mgr"]
        qp = request.query_params
        tier = qp.get("tier", "").strip() or None
        symbol = qp.get("symbol", "").strip() or None
        limit = int(qp.get("limit", "100") or 100)
        events = cache_mgr.get_catalyst_events(symbol=symbol, tier=tier, limit=limit)
        return _json_response({"events": events, "count": len(events)})
    except Exception as e:
        return _json_response({"error": str(e), "events": []}, status_code=500)


async def catalyst_scan(request: Request) -> Response:
    """POST /api/catalysts/scan: Ingest NSE/BSE/PIB catalysts, score them, and fuse pre-breakout signals."""
    try:
        cache_mgr = _managers["cache_mgr"]
        from tools.catalyst_scanner import CatalystScannerEngine
        engine = CatalystScannerEngine(cache_manager=cache_mgr)
        res = await asyncio.to_thread(engine.run_live_scan)
        return _json_response(res)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def catalyst_analyze(request: Request) -> Response:
    """POST /api/catalysts/analyze: Score a specific announcement deterministically and save to SQLite."""
    try:
        cache_mgr = _managers["cache_mgr"]
        data = await request.json()
        sym = str(data.get("symbol", "")).upper().strip()
        title = str(data.get("title", "")).strip()
        if not sym or not valid_symbol(sym) or not title:
            return _json_response({"error": "Valid symbol and title are required"}, status_code=400)
        from tools.catalyst_scanner import CatalystScannerEngine
        engine = CatalystScannerEngine(cache_manager=cache_mgr)
        ev = await asyncio.to_thread(
            engine.analyze_and_save_event,
            symbol=sym,
            title=title,
            summary=str(data.get("summary", "")),
            source=str(data.get("source", "NSE")),
            company_name=str(data.get("company_name", "")),
            announced_at=str(data.get("announced_at", "")),
            deal_value_cr=data.get("deal_value_cr"),
            annual_revenue_cr=data.get("annual_revenue_cr"),
        )
        return _json_response(ev)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def catalyst_backtest(request: Request) -> Response:
    """GET /api/catalysts/backtest: Historical catalyst backtest summary over stored events."""
    try:
        cache_mgr = _managers["cache_mgr"]
        from tools.catalyst_backtest import run_catalyst_backtest
        res = await asyncio.to_thread(run_catalyst_backtest, cache_manager=cache_mgr)
        return _json_response(res)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def btst_2pm(request: Request) -> Response:
    """GET /api/btst-2pm: 2:00 PM IST Next-Day Momentum (BTST) scanner."""
    try:
        from api.services import get_btst_2pm_response
        cache_mgr = _managers["cache_mgr"]
        qp = request.query_params
        universe = qp.get("universe", "midcap250").lower().strip()
        try:
            max_picks = int(qp.get("limit", "12") or "12")
        except Exception:
            max_picks = 12
        refresh = str(qp.get("refresh", "0")).lower() in ("1", "true", "yes")
        data = await asyncio.to_thread(
            _ttl_cache_call,
            f"btst_2pm:{universe}:{max_picks}",
            60.0,
            lambda: get_btst_2pm_response(cache_mgr, universe, max_picks, refresh),
            refresh,
        )
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e), "picks": []}, status_code=500)


async def swing_5d(request: Request) -> Response:
    """GET /api/swing-5d: Top 5 daily 5-session momentum setups + optional walk-forward backtest."""
    try:
        from api.services import get_swing_5d_response
        cache_mgr = _managers["cache_mgr"]
        qp = request.query_params
        universe = qp.get("universe", "midcap250").lower().strip()
        try:
            max_picks = int(qp.get("limit", "5") or "5")
        except Exception:
            max_picks = 5
        inc_bt = str(qp.get("backtest", "0")).lower() in ("1", "true", "yes")
        data = await asyncio.to_thread(
            _ttl_cache_call,
            f"swing_5d:{universe}:{max_picks}:{inc_bt}",
            60.0,
            lambda: get_swing_5d_response(cache_mgr, universe, max_picks, inc_bt),
        )
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e), "picks": []}, status_code=500)


async def signal_history(request: Request) -> Response:
    """GET /api/signal-history: Per-stock daily history of system calls scored against later prices."""
    try:
        from api.services import get_signal_history_data
        cache_mgr = _managers["cache_mgr"]
        params = request.query_params
        days = int(params.get("days", "60") or "60")
        category = params.get("category", "all").lower().strip()
        sym = (params.get("symbol", "") or "").upper().strip() or None
        if sym and not valid_symbol(sym):
            return _json_response({"error": "Invalid symbol", "stocks": []}, status_code=400)
        data = await asyncio.to_thread(get_signal_history_data, cache_mgr, days, category, sym)
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e), "stocks": []}, status_code=500)


async def tags_update(request: Request) -> Response:
    """POST /api/tags/update: Add/remove/set tags on symbols in symbols.json."""
    try:
        data = await request.json()
        from tools.symbol_search_tools import update_symbol_tags
        res = await asyncio.to_thread(
            update_symbol_tags,
            symbols=data.get("symbols") or [],
            add_tags=data.get("add_tags"),
            remove_tags=data.get("remove_tags"),
            set_tags=data.get("set_tags"),
        )
        return _json_response(res, status_code=200 if res.get("status") == "ok" else 400)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def tags_delete(request: Request) -> Response:
    """POST /api/tags/delete: Remove a tag from all symbols in symbols.json."""
    try:
        data = await request.json()
        from tools.symbol_search_tools import delete_tag_globally
        res = await asyncio.to_thread(delete_tag_globally, tag=data.get("tag", ""))
        return _json_response(res, status_code=200 if res.get("status") == "ok" else 400)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def triggers_crossed(request: Request) -> Response:
    """GET /api/triggers/crossed?universe=...: Automated breakout trigger-crossed alerts & follow-through score."""
    try:
        from api.services import get_triggered_breakouts_response
        cache_mgr = _managers["cache_mgr"]
        tech_engine = _managers.get("tech_engine")
        universe = request.query_params.get("universe", "monitored").lower().strip()
        data = await asyncio.to_thread(
            _ttl_cache_call,
            f"triggers_crossed:{universe}",
            60.0,
            lambda: get_triggered_breakouts_response(cache_mgr, tech_engine, universe),
        )
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e), "alerts": []}, status_code=500)


async def activity_feed(request: Request) -> Response:
    """GET /api/activity-feed?since_id=0&limit=60: Recent change-feed events."""
    try:
        qp = request.query_params
        since_id = int(qp.get("since_id", "0") or 0)
        limit = max(1, min(int(qp.get("limit", "60") or 60), 200))
        events = events_bus.get_recent_events(since_id=since_id, limit=limit)
        latest_id = events[-1]["id"] if events else since_id
        return _json_response({"events": events, "latest_id": latest_id})
    except Exception as e:
        return _json_response({"error": str(e), "events": []}, status_code=500)


async def manage_stocks_list(request: Request) -> Response:
    """GET /api/manage-stocks: Full linear list of all DB stocks with active/disabled and candle/analysis freshness."""
    try:
        import os
        import pandas as pd
        from storage.symbol_store import get_symbol_store
        from tools import market_calendar

        store = get_symbol_store()
        all_rows = store.list_symbols(universe="catalog", active_only=False)
        last_map = store.get_last_analyzed_map()

        last_sess_str = market_calendar.last_completed_session().isoformat()
        candle_latest_map: dict[str, str] = {}
        candle_mtime_map: dict[str, str] = {}
        from config import CACHE_DB_PATH as DB_PATH
        db_candles_dir = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "candles")
        candles_dir = db_candles_dir if os.path.isdir(db_candles_dir) else os.path.join("storage", "candles")
        candles_path = os.path.join("storage", "candles.parquet")
        if os.path.isdir(candles_dir):
            try:
                from datetime import datetime, timezone
                with os.scandir(candles_dir) as it:
                    for entry in it:
                        if entry.is_file() and entry.name.endswith(".parquet"):
                            sym_key = entry.name[:-8].upper()
                            try:
                                mtime = entry.stat().st_mtime
                                candle_mtime_map[sym_key] = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()
                            except OSError:
                                pass
            except Exception:
                pass
            try:
                import duckdb
                glob_expr = os.path.join(candles_dir, "*.parquet").replace("\\", "/")
                rows = duckdb.sql(
                    f"SELECT UPPER(CAST(symbol AS VARCHAR)) AS sym, MAX(SUBSTR(CAST(date AS VARCHAR), 1, 10)) AS max_dt "
                    f"FROM read_parquet('{glob_expr}', union_by_name=true) "
                    f"GROUP BY 1"
                ).fetchall()
                candle_latest_map = {str(r[0]): str(r[1] or "") for r in rows if r[0] and r[1]}
            except Exception:
                pass
        if not candle_latest_map and os.path.exists(candles_path):
            try:
                cdf = pd.read_parquet(candles_path, columns=["symbol", "date"])
                if not cdf.empty:
                    cdf["symbol"] = cdf["symbol"].astype(str).str.upper()
                    cdf["date"] = cdf["date"].astype(str).str.slice(0, 10)
                    candle_latest_map = cdf.groupby("symbol")["date"].max().to_dict()
            except Exception:
                pass

        for r in all_rows:
            sym_u = str(r.get("symbol") or "").upper()
            la = last_map.get(r["symbol"], "") or ""
            r["last_analyzed"] = la
            c_date = candle_latest_map.get(sym_u, "")
            r["candle_latest_date"] = c_date
            r["candle_updated_at"] = candle_mtime_map.get(sym_u, "")
            if not c_date:
                r["candle_status"] = "missing"
            elif c_date >= last_sess_str:
                r["candle_status"] = "fresh"
            else:
                r["candle_status"] = "stale"

            la_date = str(la)[:10] if la else ""
            if not la_date:
                r["analysis_status"] = "missing"
            elif la_date >= last_sess_str:
                r["analysis_status"] = "fresh"
            else:
                r["analysis_status"] = "stale"

        active_count = sum(1 for r in all_rows if r.get("active", True))
        total_count = len(all_rows)
        return _json_response({
            "stocks": all_rows,
            "total_count": total_count,
            "active_count": active_count,
            "disabled_count": total_count - active_count,
            "last_session": last_sess_str,
        })
    except Exception as e:
        return _json_response({"error": str(e), "stocks": []}, status_code=500)


async def manage_stocks_toggle(request: Request) -> Response:
    """POST /api/manage-stocks/toggle: Enable/disable one, many, or all stocks in SQLite."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            return _json_response({"error": "Invalid JSON body"}, status_code=400)

        from storage.symbol_store import get_symbol_store
        store = get_symbol_store()
        active = bool(body.get("active", True))

        if body.get("all") is True:
            updated = store.set_all_active(active)
        elif isinstance(body.get("symbols"), list):
            updated = store.set_active_bulk(body["symbols"], active)
        elif body.get("symbol"):
            ok = store.set_active(str(body["symbol"]), active)
            updated = 1 if ok else 0
        else:
            return _json_response({"error": "Provide 'symbol', 'symbols', or 'all': true"}, status_code=400)

        active_count = store.count(universe="catalog", active_only=True)
        total_count = store.count(universe="catalog", active_only=False)
        return _json_response({
            "ok": True,
            "updated": updated,
            "active": active,
            "total_count": total_count,
            "active_count": active_count,
            "disabled_count": total_count - active_count,
        })
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def system_stats(request: Request) -> Response:
    """GET /api/stats: Live database, analysis coverage, queue, and daily log statistics."""
    try:
        from api.services import get_system_statistics
        cache_mgr = _managers["cache_mgr"]
        queue_mgr = _managers["queue_mgr"]
        data = await asyncio.to_thread(
            _ttl_cache_call,
            "system_stats",
            15.0,
            lambda: get_system_statistics(cache_mgr, queue_mgr),
        )
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def daily_logs(request: Request) -> Response:
    """GET /api/logs?file=&tail=400: Read a daily analysis log file."""
    try:
        from api.services import get_daily_log_content
        filename = request.query_params.get("file") or None
        try:
            tail = max(10, min(int(request.query_params.get("tail", "400") or "400"), 2000))
        except (ValueError, TypeError):
            tail = 400
        data = await asyncio.to_thread(get_daily_log_content, filename, tail)
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def command_center(request: Request) -> Response:
    """GET /api/command-center: Aggregated command center summary."""
    try:
        from api.services import get_command_center_summary
        cache_mgr = _managers["cache_mgr"]
        data = await asyncio.to_thread(
            _ttl_cache_call,
            "command_center",
            60.0,
            lambda: get_command_center_summary(cache_mgr),
        )
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def forensic_recommendation(request: Request) -> Response:
    """GET /api/forensic-recommendation or /api/recommendation: Forensic analysis for a symbol."""
    sym = (request.query_params.get("symbol", "") or "").upper().strip()
    if not sym or not valid_symbol(sym):
        return _json_response({"error": "Missing or invalid symbol"}, status_code=400)

    price_str = (request.query_params.get("price", "") or "").strip()
    price_val = None
    try:
        if price_str:
            price_val = float(price_str)
    except Exception:
        pass

    try:
        from tools.forensic_financial_engine import ForensicFinancialEngine
        cache_mgr = _managers["cache_mgr"]
        forensic_engine = ForensicFinancialEngine(cache_manager=cache_mgr)
        data = await asyncio.to_thread(forensic_engine.analyze_company, sym, price_override=price_val)
        return _json_response(data)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def sector_taxonomy_get(request: Request) -> Response:
    """GET /api/sector-taxonomy?universe=all_nse_catalog|analyzed: Major Sector -> Sub-Sector -> Multi-Sub-Sector tree."""
    try:
        from tools.sector_taxonomy import build_sector_taxonomy
        from storage.symbol_store import get_symbol_store

        universe = (request.query_params.get("universe", "all_nse_catalog") or "all_nse_catalog").strip().lower()
        cache_mgr = _managers["cache_mgr"]

        # Fast path: read latest cached synthesizer outputs & quotes directly from SQLite (<50ms)
        def _build_fast() -> Dict[str, Any]:
            store = get_symbol_store()
            all_symbols = store.list_symbols(active_only=False)
            synth_bulk = cache_mgr.get_latest_agent_outputs_bulk("synthesizer") if hasattr(cache_mgr, "get_latest_agent_outputs_bulk") else {}
            quotes_bulk = cache_mgr.get_all_quotes() if hasattr(cache_mgr, "get_all_quotes") else {}

            stocks_list = []
            seen = set()
            for row in all_symbols:
                sym = str(row.get("symbol") or "").upper().strip()
                if not sym or sym in seen:
                    continue
                seen.add(sym)
                synth_out = synth_bulk.get(sym) if isinstance(synth_bulk, dict) else None
                has_analysis = bool(synth_out)
                if universe == "analyzed" and not has_analysis:
                    continue
                q_info = quotes_bulk.get(sym) if isinstance(quotes_bulk, dict) else None
                price_info = q_info if isinstance(q_info, dict) else {}
                stocks_list.append({
                    "symbol": sym,
                    "name": row.get("name") or sym,
                    "sector": row.get("sector") or "",
                    "sub_sector": row.get("sub_sector") or "",
                    "tags": row.get("tags") or [],
                    "has_analysis": has_analysis,
                    "price_info": price_info,
                    "synth_output": synth_out,
                })
            tax = build_sector_taxonomy(stocks_list)
            tax["universe"] = universe
            return tax

        taxonomy = await asyncio.to_thread(_build_fast)
        return _json_response(taxonomy)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def sector_taxonomy_enrich(request: Request) -> Response:
    """POST /api/sector-taxonomy/enrich: Start background NSE + Yahoo Finance sector enrichment."""
    try:
        from tools.sector_enricher import start_background_enrichment
        status_payload = await asyncio.to_thread(start_background_enrichment)
        return _json_response(status_payload)
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


async def sector_taxonomy_enrich_status(request: Request) -> Response:
    """GET /api/sector-taxonomy/enrich-status: Poll live sector enrichment progress."""
    try:
        from tools.sector_enricher import get_enrich_status
        return _json_response(get_enrich_status())
    except Exception as e:
        return _json_response({"error": str(e)}, status_code=500)


# Route definitions
routes = [
    Route("/healthz", endpoint=healthz, methods=["GET"]),
    Route("/readyz", endpoint=readyz, methods=["GET"]),
    Route("/metrics", metrics_endpoint, methods=["GET"]),
    Route("/api/status", endpoint=status, methods=["GET"]),
    Route("/api/stocks", endpoint=stocks, methods=["GET"]),
    Route("/api/manage-stocks", endpoint=manage_stocks_list, methods=["GET"]),
    Route("/api/manage-stocks/toggle", endpoint=manage_stocks_toggle, methods=["POST"]),
    Route("/api/stock/{symbol}", endpoint=stock_detail, methods=["GET"]),
    Route("/api/quotes", endpoint=quotes, methods=["GET"]),
    Route("/api/accuracy", endpoint=accuracy, methods=["GET"]),
    Route("/api/history", endpoint=history, methods=["GET"]),
    Route("/api/valuation-chart", endpoint=valuation_chart, methods=["GET"]),
    Route("/api/alerts/auto", endpoint=auto_breakout_alerts, methods=["GET"]),
    Route("/api/patterns/top", endpoint=top_patterns, methods=["GET"]),
    Route("/api/patterns/pre-breakout", endpoint=pre_breakout_patterns, methods=["GET"]),
    Route("/api/pattern-screener", endpoint=top_patterns, methods=["GET"]),
    Route("/api/events", endpoint=events, methods=["GET"]),
    Route("/api/search-symbol", endpoint=search_symbol, methods=["GET"]),
    Route("/api/portfolio", endpoint=portfolio, methods=["GET"]),
    Route("/api/fundamental-picks", endpoint=fundamental_picks, methods=["GET"]),
    Route("/api/btst-2pm", endpoint=btst_2pm, methods=["GET"]),
    Route("/api/swing-5d", endpoint=swing_5d, methods=["GET"]),
    Route("/api/signal-history", endpoint=signal_history, methods=["GET"]),
    Route("/api/macro-risk-shield", endpoint=macro_risk_shield, methods=["GET"]),
    Route("/api/market-scanner", endpoint=market_scanner, methods=["GET"]),
    Route("/api/market-scanner/scan", endpoint=market_scanner_trigger, methods=["POST"]),
    Route("/api/company/{ticker}", endpoint=company_profile, methods=["GET"]),
    Route("/api/earnings/{ticker}", endpoint=earnings_profile, methods=["GET"]),
    Route("/api/financial/{ticker}/income", endpoint=financial_income, methods=["GET"]),
    Route("/api/financial/{ticker}/balance", endpoint=financial_balance, methods=["GET"]),
    Route("/api/financial/{ticker}/cashflow", endpoint=financial_cashflow, methods=["GET"]),
    Route("/api/trigger", endpoint=trigger, methods=["POST"]),
    Route("/api/trigger-bulk", endpoint=trigger_bulk, methods=["POST"]),
    Route("/api/analyze-preview", endpoint=analyze_preview, methods=["POST"]),
    Route("/api/kite/status", endpoint=kite_status, methods=["GET"]),
    Route("/api/kite/session", endpoint=kite_session_exchange, methods=["POST"]),
    Route("/api/add-symbol", endpoint=add_symbol, methods=["POST"]),
    Route("/api/remove-symbol", endpoint=remove_symbol, methods=["POST"]),
    Route("/api/sector-cycles", endpoint=sector_cycles_get, methods=["GET"]),
    Route("/api/sector-taxonomy", endpoint=sector_taxonomy_get, methods=["GET"]),
    Route("/api/sector-taxonomy/enrich", endpoint=sector_taxonomy_enrich, methods=["POST"]),
    Route("/api/sector-taxonomy/enrich-status", endpoint=sector_taxonomy_enrich_status, methods=["GET"]),
    Route("/api/sector-research", endpoint=sector_research_list, methods=["GET"]),
    Route("/api/sector-research", endpoint=sector_research_create, methods=["POST"]),
    Route("/api/sector-research/{run_id:int}", endpoint=sector_research_detail, methods=["GET"]),
    Route("/api/sector-research/{run_id:int}", endpoint=sector_research_delete, methods=["DELETE"]),
    Route("/api/sector-research/{run_id:int}/rescore", endpoint=sector_research_rescore, methods=["POST"]),
    Route("/api/sector-research/{run_id:int}/delete", endpoint=sector_research_delete, methods=["POST"]),
    Route("/api/catalysts/early-warning", endpoint=catalyst_early_warning, methods=["GET"]),
    Route("/api/catalysts/scan", endpoint=catalyst_scan, methods=["POST"]),
    Route("/api/tags/update", endpoint=tags_update, methods=["POST"]),
    Route("/api/tags/delete", endpoint=tags_delete, methods=["POST"]),
    Route("/api/catalysts/analyze", endpoint=catalyst_analyze, methods=["POST"]),
    Route("/api/catalysts/backtest", endpoint=catalyst_backtest, methods=["GET"]),
    Route("/api/triggers/crossed", endpoint=triggers_crossed, methods=["GET"]),
    Route("/api/activity-feed", endpoint=activity_feed, methods=["GET"]),
    Route("/api/command-center", endpoint=command_center, methods=["GET"]),
    Route("/api/stats", endpoint=system_stats, methods=["GET"]),
    Route("/api/logs", endpoint=daily_logs, methods=["GET"]),
    Route("/api/forensic-recommendation", endpoint=forensic_recommendation, methods=["GET"]),
    Route("/api/recommendation", endpoint=forensic_recommendation, methods=["GET"]),
    Route("/favicon.ico", endpoint=favicon, methods=["GET"]),
]
