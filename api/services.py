"""
Service functions extracted from dashboard_server.py: handler-independent logic for both
the legacy http.server handler and the new Starlette app.

These functions:
  - Have no dependency on HTTP request/response objects
  - Can be called from any HTTP framework
  - Are testable via direct calls
  - Publish events to tools/events_bus when data changes
"""

import gc
import json
import math
import os
import queue
import re
import sys
import time
from collections import OrderedDict
from datetime import datetime, timedelta
from typing import Any, Optional, Dict, List
import threading

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from config import ENGINE_LABEL, SYMBOLS_PARQUET_PATH
from storage.symbol_store import get_symbol_store
from tools.quote_tools import build_price_info
from tools.long_term_strategy import long_term_engine
from tools.forensic_financial_engine import ForensicFinancialEngine, _is_bfsi_sector
from tools.pattern_engine import compute_pattern_projection, HIGH_CONVICTION_PRE_BREAKOUT_PATTERNS

_forensic_recalc_engine = ForensicFinancialEngine()


# ===================================================================================== Constants

SYNTH_AGENT = "Master Prediction Synthesizer Agent"
TECH_AGENT = "Technical Analysis Agent"
HIST_AGENT = "Historical Data RAG Agent"
NEWS_AGENT = "News & Sentiment Agent"
RISK_AGENT = "Risk & Volatility Agent"
FUND_AGENT = "Fundamental Analyst Agent"

STALE_SYNTH_HOURS = 72          # older synthesizer output is still shown, flagged as "previous run"
STOCKS_CACHE_SECONDS = int(os.getenv("STOCKS_CACHE_SECONDS", "180"))
BACKGROUND_CACHE_REFRESH_SECONDS = int(os.getenv("DASHBOARD_CACHE_REFRESH_SECONDS", "300"))
MAX_PATTERN_MEMO = 3000
_stocks_lock = threading.Lock()
_stocks_cache = {}
_stocks_build_locks: Dict[str, threading.Lock] = {}
_cc_cache: Dict[str, Any] = {"ts": 0.0, "data": None}
_CC_CACHE_TTL_SECONDS = 20.0


def invalidate_stocks_cache() -> None:
    """Clear in-memory serialized /api/stocks and /api/command-center responses."""
    with _stocks_lock:
        _stocks_cache.clear()
        _cc_cache["ts"] = 0.0
        _cc_cache["data"] = None
_pattern_memo: OrderedDict = OrderedDict()  # (symbol, newest candle date) -> detected patterns (bounded LRU)
_pattern_memo_lock = threading.Lock()
_symbols_cache: Dict[str, Dict[str, Any]] = {}
_symbols_cache_lock = threading.Lock()
_bg_refresh_lock = threading.Lock()
_bg_refreshing: set = set()
_bg_queue: "queue.Queue[tuple]" = queue.Queue()
_bg_worker_started = False


def _evict_pattern_memo_locked() -> None:
    """Evict oldest entries while _pattern_memo exceeds MAX_PATTERN_MEMO (caller holds _pattern_memo_lock)."""
    while len(_pattern_memo) > MAX_PATTERN_MEMO:
        _pattern_memo.popitem(last=False)


def _bg_queue_worker() -> None:
    """Single serialized background worker: runs one cache-refresh job at a time and runs gc.collect()."""
    while True:
        task_key, fn = _bg_queue.get()
        try:
            fn()
        except Exception as e:
            print(f"⚠️ [CacheWarmer] Background refresh failed for {task_key}: {e}", flush=True)
        finally:
            gc.collect()
            with _bg_refresh_lock:
                _bg_refreshing.discard(task_key)
            _bg_queue.task_done()
            # Yield briefly between background jobs so the Uvicorn event loop stays responsive
            time.sleep(0.25)


def _ensure_bg_worker() -> None:
    """Start the single background queue worker thread once (caller holds _bg_refresh_lock)."""
    global _bg_worker_started
    if not _bg_worker_started:
        _bg_worker_started = True
        threading.Thread(target=_bg_queue_worker, daemon=True, name="dashboard-bg-queue-worker").start()


def _trigger_bg_refresh(task_key: str, fn) -> None:
    """Enqueue a deduplicated cache-refresh job on the single serialized background worker."""
    with _bg_refresh_lock:
        if task_key in _bg_refreshing:
            return
        _bg_refreshing.add(task_key)
        _ensure_bg_worker()
        _bg_queue.put((task_key, fn))


# ===================================================================================== Utilities
# Re-exported from api.services_pkg for backwards compatibility.

from api.services_pkg.serialization import NaNSafeEncoder, safe_json_dumps
from api.services_pkg.universe import _load_symbols_list, load_active_monitored_symbols


# ===================================================================================== Service Functions

def _patterns_from_cached_candles(sym, cache_mgr, tech_engine):
    """
    Chart patterns for a symbol that has no stored analysis yet. Uses stored candles only (never the network)
    and is computed at most once per symbol per new candle (thread-safe).
    """
    last_date = cache_mgr.get_latest_candle_date(sym)
    if not last_date:
        return []
    key = (sym, last_date)
    with _pattern_memo_lock:
        if key in _pattern_memo:
            return _pattern_memo[key]
    try:
        rag = getattr(tech_engine, "rag_engine", None)
        df = rag._load_cached_df(sym).tail(120).reset_index(drop=True) if rag else None
        if df is not None and not df.empty and len(df) >= 20:
            df = tech_engine._compute_indicators(df)
            patterns = tech_engine.detect_chart_patterns(df)
        else:
            patterns = []
    except Exception:
        patterns = []
    with _pattern_memo_lock:
        for stale_key in [k for k in _pattern_memo if k[0] == sym]:
            del _pattern_memo[stale_key]
        _pattern_memo[key] = patterns
        _pattern_memo.move_to_end(key)
        _evict_pattern_memo_locked()
    return patterns


def _refresh_peg_and_forensic(
    sym: str,
    sector: str,
    last_price: Optional[float],
    raw_fund: Dict[str, Any],
    forensic_d: Optional[Dict[str, Any]],
    fund_output: Optional[Dict[str, Any]],
    synth_output: Optional[Dict[str, Any]],
) -> None:
    """
    Normalizes sustainable PEG ratio and recalculates forensic intrinsic valuation & margin of safety
    against the latest market price in-place.
    """
    if isinstance(raw_fund, dict):
        pe_v = raw_fund.get("pe_ratio")
        eg_v = raw_fund.get("earnings_growth_pct")
        sec_l = str(sector or raw_fund.get("sector") or "").lower()
        if isinstance(eg_v, (int, float)) and eg_v <= 0:
            raw_fund["peg_ratio"] = "N/A (Negative Growth)"
        elif isinstance(pe_v, (int, float)) and isinstance(eg_v, (int, float)) and pe_v > 0 and eg_v > 2.0:
            max_g = 24.0 if any(k in sec_l for k in ("financial", "bank", "nbfc", "insurance")) else 32.0
            sust_g = min(float(eg_v), max_g)
            norm_peg = round(float(pe_v) / sust_g, 2)
            cur_peg = raw_fund.get("peg_ratio")
            if not isinstance(cur_peg, (int, float)) or cur_peg <= 0 or cur_peg < norm_peg * 0.75 or cur_peg < 0.35:
                raw_fund["peg_ratio"] = norm_peg
        if synth_output and "peg_ratio" in synth_output and raw_fund.get("peg_ratio") is not None:
            synth_output["peg_ratio"] = raw_fund["peg_ratio"]
        if synth_output and isinstance(synth_output.get("agent_outputs"), dict):
            f_sub = synth_output["agent_outputs"].get("fundamental")
            if isinstance(f_sub, dict) and raw_fund.get("peg_ratio") is not None:
                f_sub["peg_ratio"] = raw_fund["peg_ratio"]

    if isinstance(forensic_d, dict) and forensic_d.get("verdict") not in (None, "UNAUDITED") and last_price and last_price > 0:
        try:
            eq = forensic_d.get("earnings_quality") or {}
            cf = forensic_d.get("cash_conversion") or {}
            solv = forensic_d.get("solvency_health") or {}
            sub = forensic_d.get("subsidiary_attribution") or {}
            gov = forensic_d.get("governance_telemetry") or {}
            peer_b = forensic_d.get("peer_benchmarks")
            f_sc = forensic_d.get("piotroski_f_score_details")
            ben = forensic_d.get("beneish_m_score")
            fresh = forensic_d.get("filing_freshness")
            eff_sec = sector or forensic_d.get("sector") or raw_fund.get("sector") or ""
            is_bfsi = _is_bfsi_sector(eff_sec, sym)
            bfsi_h = forensic_d.get("bfsi_health") if is_bfsi else None
            old_mb = (forensic_d.get("valuation_metrics") or {}).get("method_breakdown") or {}
            stmts_proxy = {
                "symbol": sym,
                "shares_outstanding_cr": old_mb.get("shares_cr"),
                "roe_pct": raw_fund.get("roe_pct") if raw_fund.get("roe_pct") != "N/A" else old_mb.get("roe_pct"),
                "book_value_per_share": raw_fund.get("book_value") if raw_fund.get("book_value") != "N/A" else old_mb.get("bvps"),
            }
            val = _forensic_recalc_engine._calculate_sustainable_valuation(
                eq, cf, solv, raw_fund, float(last_price), stmts=stmts_proxy, sector=eff_sec, bfsi_health=bfsi_h
            )
            wc_proxy = {"debtor_days": forensic_d.get("debtor_days")}
            r_flags, cats = _forensic_recalc_engine._compile_forensic_signals(
                eq, cf, sub, solv, val, gov, peer_b, f_sc, wc_proxy,
                is_bfsi=is_bfsi, bfsi_health=bfsi_h, beneish=ben, filing_freshness=fresh,
            )
            rec = _forensic_recalc_engine._synthesize_recommendation(
                eq, cf, solv, val, r_flags, cats, float(last_price), gov, f_sc,
                is_bfsi=is_bfsi, bfsi_health=bfsi_h, beneish=ben,
            )
            forensic_d["sector"] = eff_sec or forensic_d.get("sector")
            forensic_d["market_price"] = float(last_price)
            forensic_d["fair_value"] = val["intrinsic_fair_value"]
            forensic_d["margin_of_safety_pct"] = val["margin_of_safety_pct"]
            forensic_d["valuation_metrics"] = val
            forensic_d["bfsi_health"] = bfsi_h
            forensic_d["red_flags"] = r_flags
            forensic_d["positive_catalysts"] = cats
            forensic_d["verdict"] = rec["verdict"]
            forensic_d["verdict_badge"] = rec["verdict_badge"]
            forensic_d["confidence_score"] = rec["confidence_score"]
            forensic_d["investment_thesis"] = rec["investment_thesis"]
            if fund_output:
                fund_output["forensic_verdict"] = rec["verdict"]
                fund_output["forensic_badge"] = rec["verdict_badge"]
                fund_output["forensic_red_flags"] = r_flags
        except Exception:
            pass


def _slim_stock_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Return a lightweight summary dict for /api/stocks (strips heavy markdown, agent_outputs, news, risk, hist)."""
    synth_src = entry.get("synth_output")
    slim_synth = None
    if isinstance(synth_src, dict):
        slim_synth = {
            "structured_signal": synth_src.get("structured_signal"),
            "last_price": synth_src.get("last_price"),
            "timestamp": synth_src.get("timestamp"),
            "as_of_date": synth_src.get("as_of_date"),
        }

    fund_src = entry.get("fund_output")
    slim_fund = None
    if isinstance(fund_src, dict):
        fa = fund_src.get("forensic_analysis")
        slim_fa = (
            {
                "fair_value": fa.get("fair_value"),
                "margin_of_safety_pct": fa.get("margin_of_safety_pct"),
            }
            if isinstance(fa, dict)
            else None
        )
        slim_fund = {
            "forensic_badge": fund_src.get("forensic_badge"),
            "forensic_analysis": slim_fa,
        }

    patterns = entry.get("patterns")
    slim_patterns = patterns[:2] if isinstance(patterns, list) else []

    events = entry.get("events")
    slim_events = events[:2] if isinstance(events, list) else events

    return {
        "long_term_signal": entry.get("long_term_signal"),
        "symbol": entry.get("symbol"),
        "name": entry.get("name"),
        "sector": entry.get("sector"),
        "sub_sector": entry.get("sub_sector", ""),
        "tags": entry.get("tags") or [],
        "queue_status": entry.get("queue_status"),
        "is_stale": entry.get("is_stale"),
        "has_analysis": entry.get("has_analysis"),
        "synth_output": slim_synth,
        "tech_output": None,
        "hist_output": None,
        "news_output": None,
        "risk_output": None,
        "fund_output": slim_fund,
        "patterns": slim_patterns,
        "events": slim_events,
        "sparkline": entry.get("sparkline"),
        "price_info": entry.get("price_info"),
    }


def get_all_stock_data(
    cache_mgr,
    queue_mgr,
    hist_engine,
    tech_engine,
    events_engine,
    universe: str = "catalog",
    summary_only: bool = False,
    symbols_override: Optional[List[Dict[str, Any]]] = None,
):
    """
    Assemble the complete stock data for all symbols: latest analysis, queue status, patterns, events, sparklines.
    Uses single-pass bulk queries instead of N+1 queries.
    """
    symbols_list = list(symbols_override) if symbols_override is not None else _load_symbols_list(universe=universe)
    sym_names = [s.get("symbol", "").upper() for s in symbols_list if s.get("symbol")]

    queue_statuses = queue_mgr.get_symbol_statuses()
    bulk_outputs = cache_mgr.get_latest_agent_outputs_bulk(symbols=sym_names)
    quotes = cache_mgr.get_all_quotes()
    candle_summaries = (
        cache_mgr.get_candles_bulk_summary(sym_names, limit_days=260, sparkline_days=25)
        if hasattr(cache_mgr, "get_candles_bulk_summary")
        else {}
    )
    events_bulk = cache_mgr.get_cached_events_bulk() if hasattr(cache_mgr, "get_cached_events_bulk") else {}
    stale_cutoff = datetime.now() - timedelta(hours=STALE_SYNTH_HOURS)

    results = []
    for s in symbols_list:
        sym = s.get("symbol", "").upper()
        name = s.get("name", "")
        sector = s.get("sector", "")
        q_status = queue_statuses.get(sym, "pending")
        agents = bulk_outputs.get(sym, {})

        def _out(agent_name):
            rec = agents.get(agent_name)
            return rec["output"] if rec else None

        synth_output = _out(SYNTH_AGENT)
        is_stale = False
        if synth_output:
            synth_ts = (agents.get(SYNTH_AGENT) or {}).get("timestamp")
            if isinstance(synth_output, dict) and synth_ts and not synth_output.get("timestamp"):
                synth_output["timestamp"] = synth_ts
            try:
                is_stale = datetime.fromisoformat(agents[SYNTH_AGENT]["timestamp"]) < stale_cutoff
            except Exception:
                is_stale = False
        if synth_output is not None and not is_stale and q_status == "pending":
            q_status = "completed"

        tech_output = _out(TECH_AGENT)
        hist_output = _out(HIST_AGENT)
        news_output = _out(NEWS_AGENT)
        risk_output = _out(RISK_AGENT)
        fund_output = _out(FUND_AGENT)

        if tech_output and "detected_patterns" in tech_output:
            patterns = tech_output.get("detected_patterns", [])
        elif tech_output and "raw_indicators" in tech_output and "detected_patterns" in tech_output["raw_indicators"]:
            patterns = tech_output["raw_indicators"].get("detected_patterns", [])
        else:
            patterns = _patterns_from_cached_candles(sym, cache_mgr, tech_engine)

        if fund_output and "upcoming_events" in fund_output:
            events = fund_output.get("upcoming_events", {})
        elif sym in events_bulk:
            events = events_bulk[sym]
        else:
            events = {}

        c_sum = candle_summaries.get(sym)
        if c_sum is None and not hasattr(cache_mgr, "get_candles_bulk_summary"):
            try:
                full_candles = cache_mgr.get_cached_candles(sym, limit_days=260)
            except Exception:
                full_candles = []
            if full_candles:
                c_sum = {
                    "sparkline": [round(float(c.get("CLOSE_PRICE", 0)), 2) for c in full_candles[-25:]],
                    "latest_close": round(float(full_candles[-1].get("CLOSE_PRICE") or 0.0), 2),
                    "latest_date": str(full_candles[-1]["DATE"])[:10],
                    "prev_close": round(float(full_candles[-2].get("CLOSE_PRICE") or full_candles[-1].get("CLOSE_PRICE") or 0.0), 2) if len(full_candles) > 1 else None,
                    "high_52w": round(max(float(c.get("HIGH_PRICE") or c.get("CLOSE_PRICE") or 0.0) for c in full_candles), 2),
                    "low_52w": round(min(float(c.get("LOW_PRICE") or c.get("CLOSE_PRICE") or 1e9) for c in full_candles), 2),
                }

        sparkline = c_sum["sparkline"] if c_sum else []
        latest_close = c_sum["latest_close"] if c_sum else None
        latest_close_date = c_sum["latest_date"] if c_sum else None
        prev_close_candle = c_sum.get("prev_close") if c_sum else None

        analysis_price = None
        if tech_output and "raw_indicators" in tech_output and tech_output["raw_indicators"].get("last_price"):
            try:
                analysis_price = float(tech_output["raw_indicators"]["last_price"])
            except (TypeError, ValueError):
                analysis_price = None
        price_info = build_price_info(
            quotes.get(sym), latest_close, latest_close_date, analysis_price,
            (synth_output or {}).get("as_of_date"),
            prev_close_from_candle=prev_close_candle,
        )
        last_price = price_info["price"]

        if patterns and last_price and last_price > 0:
            raw_ind_p = (tech_output or {}).get("raw_indicators") or {}
            ret_10d_p = None
            if len(sparkline) >= 11 and sparkline[-11] > 0:
                ret_10d_p = ((float(last_price) - float(sparkline[-11])) / float(sparkline[-11])) * 100.0
            enriched_patterns = []
            for p in patterns:
                if isinstance(p, dict):
                    p_copy = dict(p)
                    if "setup_stage" not in p_copy:
                        p_copy.update(compute_pattern_projection(
                            p_copy,
                            curr_close=float(last_price),
                            atr_14=_extract_numeric_val(raw_ind_p.get("atr_14")),
                            rsi_14=_extract_numeric_val(raw_ind_p.get("rsi_14")),
                            rvol=_extract_numeric_val(raw_ind_p.get("rvol")),
                            ud_ratio=_extract_numeric_val(raw_ind_p.get("up_down_vol_ratio")),
                            ret_10d=ret_10d_p,
                            sma_50=_extract_numeric_val(raw_ind_p.get("sma_50")),
                            symbol=sym,
                        ))
                    elif not str(p_copy.get("projection_summary", "")).startswith(sym):
                        p_copy.update(compute_pattern_projection(
                            p_copy,
                            curr_close=float(last_price),
                            atr_14=_extract_numeric_val(raw_ind_p.get("atr_14")),
                            rsi_14=_extract_numeric_val(raw_ind_p.get("rsi_14")),
                            rvol=_extract_numeric_val(raw_ind_p.get("rvol")),
                            ud_ratio=_extract_numeric_val(raw_ind_p.get("up_down_vol_ratio")),
                            ret_10d=ret_10d_p,
                            sma_50=_extract_numeric_val(raw_ind_p.get("sma_50")),
                            symbol=sym,
                        ))
                    enriched_patterns.append(p_copy)
            patterns = enriched_patterns

        if c_sum and c_sum.get("high_52w"):
            try:
                h_52w_val = float(c_sum["high_52w"])
                l_52w_val = float(c_sum.get("low_52w") or 0.0)
                eff_p = last_price or latest_close or 0.0
                pct_52w_val = round((eff_p - h_52w_val) / h_52w_val * 100, 2) if h_52w_val > 0 else 0.0

                if tech_output is not None:
                    raw_ind = tech_output.setdefault("raw_indicators", {})
                    if raw_ind.get("high_52w") is None or raw_ind.get("high_52w") == 0:
                        raw_ind["high_52w"] = round(h_52w_val, 2)
                    if raw_ind.get("low_52w") is None or raw_ind.get("low_52w") == 0:
                        raw_ind["low_52w"] = round(l_52w_val, 2)
                    if raw_ind.get("pct_from_52w_high") is None:
                        raw_ind["pct_from_52w_high"] = pct_52w_val
                else:
                    tech_output = {
                        "agent_name": "Technical Analysis Agent",
                        "symbol": sym,
                        "raw_indicators": {
                            "high_52w": round(h_52w_val, 2),
                            "low_52w": round(l_52w_val, 2),
                            "pct_from_52w_high": pct_52w_val,
                            "last_price": eff_p,
                        },
                    }
            except Exception:
                pass

        short_verdict = "HOLD"
        if synth_output and "structured_signal" in synth_output:
            short_verdict = synth_output["structured_signal"].get("action_verdict", "HOLD")

        raw_fund = (fund_output or {}).get("raw_fundamentals") or {}
        forensic_d = (fund_output or {}).get("forensic_analysis")
        _refresh_peg_and_forensic(sym, sector, last_price, raw_fund, forensic_d, fund_output, synth_output)

        long_term_signal = long_term_engine.evaluate_long_term_stock(
            symbol=sym,
            name=name,
            sector=sector,
            last_price=last_price,
            short_verdict=short_verdict,
            fund_data=raw_fund,
            forensic_data=forensic_d,
        )

        if synth_output and "structured_signal" in synth_output:
            sig_d = synth_output["structured_signal"]
            sig_d["long_term_signal"] = long_term_signal
            sig_d["long_term_target"] = long_term_signal["long_term_target"]
            sig_d["long_term_verdict"] = long_term_signal["long_term_verdict"]
            sig_d["long_term_horizon"] = long_term_signal["long_term_horizon"]
            sig_d["suggested_long_term_peers"] = long_term_signal["suggested_long_term_peers"]
            if isinstance(forensic_d, dict) and forensic_d.get("fair_value") is not None:
                sig_d["intrinsic_fair_value"] = forensic_d["fair_value"]
                sig_d["margin_of_safety_pct"] = forensic_d["margin_of_safety_pct"]

            # Ensure non-SELL stocks always expose a valid Rs. Floor - Ceiling entry range and upside target
            if short_verdict != "SELL" and last_price and last_price > 0:
                cur_entry = str(sig_d.get("when_to_buy_entry") or "")
                cur_tgt = _extract_numeric_val(sig_d.get("when_to_sell_target"))
                cur_sl = _extract_numeric_val(sig_d.get("stop_loss"))
                if cur_entry.startswith("Hold existing") or not cur_tgt or cur_tgt <= last_price or not cur_sl or cur_sl >= last_price:
                    from tools.indicators import snap_nse_tick
                    lp_f = float(last_price)
                    tick = 0.01 if lp_f < 250.0 else 0.05
                    fair_v = _extract_numeric_val((forensic_d or {}).get("fair_value"))
                    swing_l20 = _extract_numeric_val(((tech_output or {}).get("raw_indicators") or {}).get("swing_low_20"))
                    new_tgt = snap_nse_tick(lp_f * 1.08, direction="up")
                    if new_tgt <= lp_f:
                        new_tgt = round(lp_f + tick, 2)
                    new_sl = snap_nse_tick(lp_f * 0.95, direction="down")
                    if new_sl >= lp_f:
                        new_sl = round(max(0.05, lp_f - tick), 2)
                    if fair_v and fair_v > lp_f:
                        dip_fl = swing_l20 if (swing_l20 and 0.93 * lp_f <= swing_l20 < lp_f) else (lp_f * 0.965)
                        raw_ceil = lp_f * 1.005
                        raw_fl = min(dip_fl, raw_ceil * 0.98)
                    elif fair_v and fair_v < lp_f:
                        val_anc = max(lp_f * 0.92, min(fair_v, swing_l20 or (lp_f * 0.95)))
                        raw_ceil = min(lp_f * 0.99, max(val_anc * 1.025, lp_f * 0.965))
                        raw_fl = min(val_anc, raw_ceil * 0.975)
                    else:
                        dip_fl = swing_l20 if (swing_l20 and 0.94 * lp_f <= swing_l20 < lp_f) else (lp_f * 0.975)
                        raw_ceil = lp_f * 1.01
                        raw_fl = min(dip_fl, raw_ceil * 0.985)
                    e_ceil = snap_nse_tick(min(raw_ceil, new_tgt * 0.96), direction="down")
                    e_fl = snap_nse_tick(min(raw_fl, e_ceil * 0.985), direction="down")
                    sig_d["when_to_buy_entry"] = f"Rs. {e_fl:.2f} - {e_ceil:.2f}"
                    sig_d["when_to_sell_target"] = f"Rs. {new_tgt}"
                    sig_d["short_term_target"] = f"Rs. {new_tgt}"
                    sig_d["stop_loss"] = f"Rs. {new_sl}"
                    rr_v = round((new_tgt - lp_f) / max(0.01, lp_f - new_sl), 2)
                    sig_d["risk_reward_ratio"] = f"1:{rr_v:.2f}"

        results.append({
            "long_term_signal": long_term_signal,
            "symbol": sym,
            "name": name,
            "sector": sector,
            "sub_sector": s.get("sub_sector", ""),
            "tags": s.get("tags") or [],
            "queue_status": q_status,
            "is_stale": is_stale,
            "has_analysis": synth_output is not None,
            "synth_output": synth_output,
            "tech_output": tech_output,
            "hist_output": hist_output,
            "news_output": news_output,
            "risk_output": risk_output,
            "fund_output": fund_output,
            "patterns": patterns,
            "events": events,
            "sparkline": sparkline,
            "price_info": price_info,
        })
    if summary_only:
        return [_slim_stock_entry(r) for r in results]
    return results


def get_single_stock_data(
    symbol: str,
    cache_mgr,
    queue_mgr,
    hist_engine,
    tech_engine,
    events_engine,
) -> Optional[Dict[str, Any]]:
    """Assemble full detail payload (all agents, markdown report, company profile, forensic details) for a single symbol."""
    sym = str(symbol or "").upper().strip()
    if not sym:
        return None

    # Look up full symbol record from SQLite stocks table (covers all 2,400+ NSE stocks)
    entry = None
    try:
        entry = get_symbol_store().get_symbol(sym)
    except Exception:
        entry = None
    if entry is None:
        entry = {"symbol": sym, "name": sym, "sector": "Indian Equities", "tags": []}

    # Enrich/load monthly-cached company profile from SQLite stocks table
    company_profile = None
    try:
        from tools.company_profile import fetch_and_cache_company_profile
        company_profile = fetch_and_cache_company_profile(sym)
        if company_profile:
            if company_profile.get("name") and (not entry.get("name") or entry.get("name") == sym):
                entry["name"] = company_profile["name"]
            if company_profile.get("sector") and entry.get("sector") in ("", "Indian Equities"):
                entry["sector"] = company_profile["sector"]
            if company_profile.get("industry") and not entry.get("sub_sector"):
                entry["sub_sector"] = company_profile["industry"]
    except Exception:
        company_profile = None

    rows = get_all_stock_data(
        cache_mgr,
        queue_mgr,
        hist_engine,
        tech_engine,
        events_engine,
        universe="catalog",
        summary_only=False,
        symbols_override=[entry],
    )
    if not rows:
        return None
    row = rows[0]
    row["company_profile"] = company_profile
    return row


def get_stocks_response_body(
    cache_mgr,
    queue_mgr,
    hist_engine,
    tech_engine,
    events_engine,
    universe: str = "catalog",
    summary_only: bool = True,
) -> bytes:
    """
    JSON body for /api/stocks with Stale-While-Revalidate (SWR):
    - If a fresh cached body exists, return it immediately.
    - If a stale cached body exists (e.g. TTL expired), return it immediately and refresh in background.
    - Only on a cold cache does it compute synchronously.
    """
    target_path = SYMBOLS_PARQUET_PATH

    try:
        symbols_mtime = os.path.getmtime(target_path)
    except OSError:
        symbols_mtime = 0
    mode_tag = "slim" if summary_only else "full"
    cache_slot = f"{universe}:{mode_tag}"
    key = (
        universe,
        mode_tag,
        cache_mgr.get_agent_runs_marker(),
        tuple(sorted(queue_mgr.get_symbol_statuses().items())),
        symbols_mtime,
        int(time.time() // STOCKS_CACHE_SECONDS),
    )

    def _rebuild():
        if summary_only:
            try:
                from storage.summary_store import get_summary_store
                s_store = get_summary_store()
                if s_store.ready:
                    active_list = _load_symbols_list(universe=universe, active_only=True)
                    active_meta = {
                        str(s.get("symbol") or "").upper().strip(): s
                        for s in active_list
                        if s.get("symbol")
                    }
                    rows = []
                    for r in s_store.query_summaries(universe=universe):
                        sym_u = str(r.get("symbol") or "").upper().strip()
                        if sym_u not in active_meta:
                            continue
                        meta = active_meta[sym_u]
                        merged_r = dict(r)
                        if meta.get("sector"):
                            merged_r["sector"] = meta["sector"]
                        if meta.get("sub_sector") is not None:
                            merged_r["sub_sector"] = meta["sub_sector"]
                        if "tags" in meta:
                            merged_r["tags"] = meta["tags"] or []
                        rows.append(merged_r)
                    expected_count = len(active_meta)
                    # Only use the parquet summary fast-path when it covers the full active universe
                    if rows and expected_count > 0 and len(rows) >= expected_count:
                        q_statuses = queue_mgr.get_symbol_statuses() if queue_mgr else {}
                        c_sums = (
                            cache_mgr.get_candles_bulk_summary([r["symbol"] for r in rows], limit_days=30, sparkline_days=25)
                            if (cache_mgr and hasattr(cache_mgr, "get_candles_bulk_summary"))
                            else {}
                        )
                        fast_items = [summary_row_to_stock_payload(r, q_statuses, c_sums.get(r["symbol"])) for r in rows]
                        body = safe_json_dumps(fast_items)
                        with _stocks_lock:
                            _stocks_cache[cache_slot] = {"key": key, "body": body}
                        return body
            except Exception:
                pass
        body = safe_json_dumps(
            get_all_stock_data(
                cache_mgr,
                queue_mgr,
                hist_engine,
                tech_engine,
                events_engine,
                universe=universe,
                summary_only=summary_only,
            )
        )
        with _stocks_lock:
            _stocks_cache[cache_slot] = {"key": key, "body": body}
        return body

    with _stocks_lock:
        cached_entry = _stocks_cache.get(cache_slot)
        if cached_entry:
            if cached_entry.get("key") != key:
                _trigger_bg_refresh(f"stocks:{cache_slot}", _rebuild)
            return cached_entry["body"]
        slot_lock = _stocks_build_locks.setdefault(cache_slot, threading.Lock())

    # Cold cache: single-flight per cache_slot so concurrent startup warmer & UI request don't double-build
    with slot_lock:
        with _stocks_lock:
            cached_entry = _stocks_cache.get(cache_slot)
            if cached_entry:
                return cached_entry["body"]
        return _rebuild()


# /api/history: computed indicators + patterns memoized per (symbol, days, newest candle date)
_HISTORY_MEMO_MAX = 128
_history_memo = OrderedDict()
_history_lock = threading.Lock()


def get_history_response_body(sym: str, days: int, cache_mgr, tech_engine, interval: str = "1d") -> bytes:
    """Get cached or compute chart data (candles + indicators) for a symbol and tick interval."""
    norm_interval = tech_engine.normalize_chart_interval(interval) if hasattr(tech_engine, "normalize_chart_interval") else (interval or "1d")
    is_intraday = norm_interval in ("15m", "30m", "1h")
    freshness = str(int(time.time() // 300)) if is_intraday else (cache_mgr.get_latest_candle_date(sym) or "")
    key = (sym, days, norm_interval, freshness)
    with _history_lock:
        if key in _history_memo:
            _history_memo.move_to_end(key)
            return _history_memo[key]
    chart_data = tech_engine.get_chart_data(sym, limit_days=days, interval=norm_interval)
    body = safe_json_dumps(chart_data)
    if chart_data.get("candles"):
        freshness = str(int(time.time() // 300)) if is_intraday else (cache_mgr.get_latest_candle_date(sym) or "")
        key = (sym, days, norm_interval, freshness)
        with _history_lock:
            _history_memo[key] = body
            while len(_history_memo) > _HISTORY_MEMO_MAX:
                _history_memo.popitem(last=False)
    return body


# ===================================================================================== Pattern Screener
def _extract_numeric_val(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val) if not (isinstance(val, float) and (val != val or val == float('inf') or val == float('-inf'))) else None
    import re
    match = re.search(r'([0-9]+\.?[0-9]*)', str(val).replace(',', ''))
    return float(match.group(1)) if match else None


_picks_cache: Dict[str, Any] = {}
_picks_lock = threading.Lock()
PICKS_CACHE_SECONDS = 45
TABLE_MAX_STALE_SECONDS = 1800  # 30 min max stale ceiling so old stock data is never too stale to be useful
_pre_breakout_cache: Dict[str, Any] = {}
_pre_breakout_lock = threading.Lock()


def _save_bounded_disk_cache(cache_mgr, kv_key: str, data: Any) -> None:
    """Persist a snapshot with a timestamp so SWR never serves overly old stock data."""
    try:
        envelope = {"_cached_at": time.time(), "data": data}
        cache_mgr.set_kv(kv_key, safe_json_dumps(envelope).decode("utf-8"))
    except Exception:
        pass


def _load_bounded_disk_cache(cache_mgr, kv_key: str, max_stale_seconds: float = TABLE_MAX_STALE_SECONDS):
    """Load persisted snapshot if and only if its age is within max_stale_seconds."""
    try:
        raw_disk = cache_mgr.get_kv(kv_key)
        if not raw_disk:
            return None
        parsed = json.loads(raw_disk)
        if isinstance(parsed, dict) and "_cached_at" in parsed and "data" in parsed:
            age = time.time() - float(parsed.get("_cached_at") or 0.0)
            if 0.0 <= age < max_stale_seconds:
                return parsed["data"], float(parsed["_cached_at"])
    except Exception:
        pass
    return None


def get_pre_breakout_projections(
    cache_mgr,
    tech_engine,
    universe: str = "monitored",
    include_fresh: bool = True,
    limit: int = 60,
    high_conviction_only: bool = True,
) -> Dict[str, Any]:
    """
    Scans cached OHLCV history + live quotes for stocks forming bullish technical patterns
    that are about to break out (pre-breakout or fresh at pivot), strictly excluding extended/late runs.
    """
    try:
        marker = cache_mgr.get_agent_runs_marker()
    except Exception:
        marker = None
    eff_limit = max(1, min(int(limit or 60), 200))
    now = time.time()
    cache_key = (universe, bool(include_fresh), bool(high_conviction_only), eff_limit, marker, int(now // PICKS_CACHE_SECONDS))
    bucket_key = (universe, bool(include_fresh), bool(high_conviction_only), eff_limit)

    kv_key = f"cache:pre_breakout:{universe}:{int(bool(include_fresh))}:{int(bool(high_conviction_only))}:{eff_limit}"

    def _rebuild():
        res = _compute_pre_breakout_projections(
            cache_mgr,
            tech_engine,
            universe=universe,
            include_fresh=include_fresh,
            limit=eff_limit,
            high_conviction_only=high_conviction_only,
        )
        with _pre_breakout_lock:
            _pre_breakout_cache[bucket_key] = {"key": cache_key, "ts": time.time(), "data": res}
        _save_bounded_disk_cache(cache_mgr, kv_key, res)
        return res

    with _pre_breakout_lock:
        hit = _pre_breakout_cache.get(bucket_key)
        if hit:
            age = now - float(hit.get("ts") or 0.0)
            if age < TABLE_MAX_STALE_SECONDS:
                if hit.get("key") != cache_key:
                    _trigger_bg_refresh(f"pre_breakout:{bucket_key}", _rebuild)
                return hit["data"]

    # Disk-backed bounded SWR: serve persisted snapshot immediately (<10ms) if < 30m old, and refresh in background
    disk_hit = _load_bounded_disk_cache(cache_mgr, kv_key, TABLE_MAX_STALE_SECONDS)
    if disk_hit is not None:
        disk_data, disk_ts = disk_hit
        with _pre_breakout_lock:
            _pre_breakout_cache[bucket_key] = {"key": None, "ts": disk_ts, "data": disk_data}
        _trigger_bg_refresh(f"pre_breakout:{bucket_key}", _rebuild)
        return disk_data

    return _rebuild()


def _compute_pre_breakout_projections(
    cache_mgr,
    tech_engine,
    universe: str = "monitored",
    include_fresh: bool = True,
    limit: int = 60,
    high_conviction_only: bool = True,
) -> Dict[str, Any]:
    sym_meta: Dict[str, Dict[str, str]] = {}
    if universe in ("curated", "midcap250", "all_nse", "catalog"):
        symbols_list = _load_symbols_list(universe=universe)
    else:
        symbols_list = load_active_monitored_symbols()

    for item in symbols_list:
        k = str(item.get("symbol") or "").upper().strip()
        if k and k not in sym_meta:
            sym_meta[k] = {
                "symbol": k,
                "name": item.get("name") or k,
                "sector": item.get("sector") or "Indian Equities",
            }

    bulk_outputs = cache_mgr.get_latest_agent_outputs_bulk(symbols=None if universe == "all" else list(sym_meta.keys()))
    if universe == "all":
        for sym in bulk_outputs.keys():
            k = str(sym or "").upper().strip()
            if k and k not in sym_meta:
                sym_meta[k] = {"symbol": k, "name": k, "sector": "Indian Equities"}

    sym_names = list(sym_meta.keys())
    quotes = cache_mgr.get_all_quotes()
    candle_summaries = (
        cache_mgr.get_candles_bulk_summary(sym_names, limit_days=60, sparkline_days=25)
        if hasattr(cache_mgr, "get_candles_bulk_summary")
        else {}
    )

    allowed_stages = {"IMMINENT_BREAKOUT", "FORMING_PRE_BREAKOUT"}
    if include_fresh:
        allowed_stages.add("FRESH_BREAKOUT")

    stage_rank_map = {
        "IMMINENT_BREAKOUT": 3,
        "FORMING_PRE_BREAKOUT": 2,
        "FRESH_BREAKOUT": 1,
    }

    # Bulk-resolve patterns using _pattern_memo + single batched Parquet/SQLite OHLCV fetch
    patterns_by_sym: Dict[str, List[Dict[str, Any]]] = {}
    missing_syms: List[str] = []
    latest_dates: Dict[str, str] = {}
    for sym_clean in sym_names:
        c_sum = candle_summaries.get(sym_clean)
        last_date = (c_sum or {}).get("latest_date") or ""
        latest_dates[sym_clean] = last_date
        if last_date:
            with _pattern_memo_lock:
                hit = _pattern_memo.get((sym_clean, last_date))
            if hit is not None:
                patterns_by_sym[sym_clean] = hit
                continue
        # Fast path: reuse pre-computed chart_patterns from technical_agent cache
        tech_out = (bulk_outputs.get(sym_clean, {}).get(TECH_AGENT) or {}).get("output") or {}
        cached_pats = tech_out.get("chart_patterns")
        if isinstance(cached_pats, list):
            patterns_by_sym[sym_clean] = cached_pats
            if last_date:
                with _pattern_memo_lock:
                    _pattern_memo[(sym_clean, last_date)] = cached_pats
            continue
        if candle_summaries.get(sym_clean):
            missing_syms.append(sym_clean)

    # Cap synchronous fallback pattern scans so cold requests never time out
    if len(missing_syms) > 60:
        missing_syms = missing_syms[:60]

    if missing_syms:
        if hasattr(cache_mgr, "get_candles_bulk_ohlcv"):
            import pandas as pd
            bulk_ohlcv = cache_mgr.get_candles_bulk_ohlcv(missing_syms, limit_days=120)
            pat_engine = getattr(tech_engine, "pattern_engine", None)
            new_memo_entries: Dict[tuple, List[Dict[str, Any]]] = {}
            for sym_clean in missing_syms:
                rows = bulk_ohlcv.get(sym_clean) or []
                if len(rows) >= 20:
                    try:
                        df_b = pd.DataFrame(rows)
                        if pat_engine is not None:
                            pats = pat_engine.scan_all_patterns(df_b)
                        else:
                            pats = tech_engine.detect_chart_patterns(tech_engine._compute_indicators(df_b))
                    except Exception:
                        pats = []
                else:
                    pats = []
                patterns_by_sym[sym_clean] = pats
                ld = latest_dates.get(sym_clean) or (str(rows[-1].get("DATE", ""))[:10] if rows else "")
                if ld:
                    new_memo_entries[(sym_clean, ld)] = pats
            if new_memo_entries:
                with _pattern_memo_lock:
                    target_syms_set = {k[0] for k in new_memo_entries}
                    for stale_k in [k for k in _pattern_memo if k[0] in target_syms_set]:
                        del _pattern_memo[stale_k]
                    _pattern_memo.update(new_memo_entries)
                    _evict_pattern_memo_locked()
        else:
            for sym_clean in missing_syms:
                patterns_by_sym[sym_clean] = _patterns_from_cached_candles(sym_clean, cache_mgr, tech_engine)

    # Compute deterministic market & sector breadth regime from cached candles/SMA50
    _mkt_total = 0
    _mkt_healthy = 0
    _sec_stats: Dict[str, List[int]] = {}  # sector -> [healthy, total]
    for s_k, s_meta in sym_meta.items():
        cs = candle_summaries.get(s_k)
        sp = cs["sparkline"] if cs else []
        if not sp:
            continue
        lp_s = _extract_numeric_val((quotes.get(s_k) or {}).get("ltp")) or _extract_numeric_val(cs.get("latest_close"))
        if not lp_s:
            continue
        ri = ((bulk_outputs.get(s_k, {}).get(TECH_AGENT) or {}).get("output") or {}).get("raw_indicators") or {}
        s50 = _extract_numeric_val(ri.get("sma_50"))
        healthy = (lp_s >= s50 * 0.98) if (s50 and s50 > 0) else (len(sp) >= 11 and lp_s >= sp[-11])
        _mkt_total += 1
        if healthy:
            _mkt_healthy += 1
        sec_name = s_meta.get("sector") or "Indian Equities"
        st = _sec_stats.setdefault(sec_name, [0, 0])
        st[1] += 1
        if healthy:
            st[0] += 1

    market_ok = (_mkt_healthy / _mkt_total >= 0.45) if _mkt_total >= 10 else None
    sector_ok_map = {
        sec: (vals[0] / vals[1] >= 0.45) if vals[1] >= 3 else None
        for sec, vals in _sec_stats.items()
    }

    picks: List[Dict[str, Any]] = []
    for sym_clean, meta in sym_meta.items():
        c_sum = candle_summaries.get(sym_clean)
        sparkline = c_sum["sparkline"] if c_sum else []
        quote_lp = _extract_numeric_val((quotes.get(sym_clean) or {}).get("ltp"))
        close_lp = _extract_numeric_val((c_sum or {}).get("latest_close"))
        last_price = quote_lp or close_lp
        if not last_price or last_price <= 0:
            continue

        agents = bulk_outputs.get(sym_clean, {})
        tech_out = (agents.get(TECH_AGENT) or {}).get("output") or {}
        raw_ind = tech_out.get("raw_indicators") or {}
        # Walk-forward validated Stage-2 & Relative Strength gate for Today's Quick Picks
        qp_sma50 = _extract_numeric_val(raw_ind.get("sma_50"))
        qp_sma200 = _extract_numeric_val(raw_ind.get("sma_200"))
        qp_rs63 = _extract_numeric_val(raw_ind.get("rs_63d_alpha_pct"))
        if qp_sma50 is not None and float(last_price) < qp_sma50:
            continue
        if qp_sma50 is not None and qp_sma200 is not None and qp_sma50 < qp_sma200:
            continue
        if qp_rs63 is not None and qp_rs63 < 0.0:
            continue
        synth_out = (agents.get(SYNTH_AGENT) or {}).get("output") or {}
        synth_sig = synth_out.get("structured_signal") or {}
        ts = (agents.get(SYNTH_AGENT) or {}).get("timestamp") or (c_sum or {}).get("latest_date") or ""

        patterns = patterns_by_sym.get(sym_clean, [])
        if not patterns:
            continue

        ret_10d = None
        if len(sparkline) >= 11 and sparkline[-11] > 0:
            ret_10d = ((float(last_price) - float(sparkline[-11])) / float(sparkline[-11])) * 100.0

        atr_14 = _extract_numeric_val(raw_ind.get("atr_14"))
        rsi_14 = _extract_numeric_val(raw_ind.get("rsi_14"))
        rvol = _extract_numeric_val(raw_ind.get("rvol"))
        ud_ratio = _extract_numeric_val(raw_ind.get("up_down_vol_ratio"))
        sma_50 = _extract_numeric_val(raw_ind.get("sma_50"))
        sma_200 = _extract_numeric_val(raw_ind.get("sma_200"))
        rs_63 = _extract_numeric_val(raw_ind.get("rs_63d_alpha_pct"))
        # Walk-forward validated Stage-2 & RS gate for high-conviction pre-breakout setups
        if high_conviction_only:
            if sma_50 is not None and float(last_price) < sma_50:
                continue
            if sma_50 is not None and sma_200 is not None and sma_50 < sma_200:
                continue
            if rs_63 is not None and rs_63 < 0.0:
                continue
        daily_close = float(sparkline[-1]) if len(sparkline) >= 1 else None
        prev_close = float(sparkline[-2]) if len(sparkline) >= 2 else None
        sector_ok = sector_ok_map.get(meta["sector"])

        best_candidate = None
        best_sort_tuple = (-1, -1, -1.0)
        for p in patterns:
            if not isinstance(p, dict):
                continue
            if "bullish" not in str(p.get("direction", "")).lower():
                continue
            if high_conviction_only and p.get("name") not in HIGH_CONVICTION_PRE_BREAKOUT_PATTERNS:
                continue
            proj = compute_pattern_projection(
                p,
                curr_close=float(last_price),
                atr_14=atr_14,
                rsi_14=rsi_14,
                rvol=rvol,
                ud_ratio=ud_ratio,
                ret_10d=ret_10d,
                sma_50=sma_50,
                symbol=sym_clean,
                daily_close=daily_close,
                prev_close=prev_close,
                market_ok=market_ok,
                sector_ok=sector_ok,
            )
            stage = proj.get("setup_stage")
            if stage not in allowed_stages or proj.get("is_late_entry"):
                continue
            w4_tgt = proj.get("week4_target")
            if not w4_tgt or w4_tgt <= float(last_price):
                continue

            cand_tuple = (
                stage_rank_map.get(stage, 0),
                int(proj.get("readiness_score") or 0),
                float(proj.get("projected_rr") or 0.0),
            )
            if cand_tuple > best_sort_tuple:
                best_sort_tuple = cand_tuple
                best_candidate = (p, proj)

        if not best_candidate:
            continue

        top_p, proj = best_candidate
        bear_conflicts = [
            bp for bp in patterns
            if isinstance(bp, dict)
            and "bearish" in str(bp.get("direction", "")).lower()
            and float(bp.get("quality_score") or 0) >= 75
        ]
        if bear_conflicts:
            b_name = bear_conflicts[0].get("name", "Bearish Pattern")
            proj["projection_summary"] = f"{proj['projection_summary']} Caution: conflicting {b_name} overhead."
            proj["forming_evidence"] = (list(proj.get("forming_evidence") or []) + [f"Caution: {b_name}"])[:4]
        trigger = float(proj["breakout_trigger"])
        w4_tgt = float(proj["week4_target"])
        stop_loss = float(proj["projected_stop_loss"])
        upside_pct = float(proj["week4_upside_pct"] or 0.0)
        downside_pct = round(max(0.5, ((trigger - stop_loss) / max(trigger, 1e-6)) * 100.0), 2)
        rr_ratio = float(proj.get("projected_rr") or round(upside_pct / max(downside_pct, 0.5), 2))
        verdict = str(synth_sig.get("action_verdict") or ("BUY" if proj["readiness_score"] >= 72 else "ACCUMULATE")).upper()
        conf_score = _extract_numeric_val(synth_sig.get("confidence_score") or synth_sig.get("confidence_percentage")) or float(proj["readiness_score"])

        picks.append({
            "symbol": sym_clean,
            "name": meta["name"],
            "sector": meta["sector"],
            "last_price": round(float(last_price), 2),
            "pattern_name": top_p.get("name", "Bullish Setup"),
            "pattern_category": top_p.get("category", "Pre-Breakout"),
            "pattern_status": top_p.get("status", ""),
            "direction": "Bullish",
            "setup_stage": proj["setup_stage"],
            "is_pre_breakout": proj["is_pre_breakout"],
            "is_late_entry": proj["is_late_entry"],
            "entry_window": proj["entry_window"],
            "breakout_trigger": trigger,
            "distance_to_breakout_pct": proj["distance_to_breakout_pct"],
            "week4_target": w4_tgt,
            "week4_target_low": proj["week4_target_low"],
            "week4_upside_pct": upside_pct,
            "week4_upside_from_ltp_pct": proj["week4_upside_from_ltp_pct"],
            "full_pattern_target": proj["full_pattern_target"],
            "stop_loss": stop_loss,
            "risk_reward": rr_ratio,
            "readiness_score": proj["readiness_score"],
            "quality_score": int(top_p.get("quality_score") or 80),
            "rsi_14": round(rsi_14, 1) if rsi_14 is not None else None,
            "rvol": round(rvol, 2) if rvol is not None else None,
            "up_down_vol_ratio": round(ud_ratio, 2) if ud_ratio is not None else None,
            "confirmation_status": proj.get("confirmation_status"),
            "daily_close_confirmed": proj.get("daily_close_confirmed"),
            "volume_confirmed": proj.get("volume_confirmed"),
            "retest_hold_confirmed": proj.get("retest_hold_confirmed"),
            "regime_ok": proj.get("regime_ok"),
            "action_verdict": verdict,
            "confidence_score": conf_score,
            "ml_win_prob": synth_sig.get("ml_win_prob"),
            "ml_tier": synth_sig.get("ml_tier"),
            "entry_range": f"Buy above Rs. {trigger:.2f}",
            "target_price": w4_tgt,
            "upside_pct": upside_pct,
            "downside_pct": downside_pct,
            "projection_summary": proj["projection_summary"],
            "forming_evidence": proj["forming_evidence"],
            "sparkline": sparkline,
            "timestamp": str(ts)[:10] if ts else "",
        })

    picks.sort(
        key=lambda x: (
            stage_rank_map.get(x["setup_stage"], 0),
            float(x.get("ml_win_prob") or 0.0),
            x["readiness_score"],
            x["risk_reward"],
            x["week4_upside_pct"],
        ),
        reverse=True,
    )
    limited = picks[:limit]
    return {
        "count": len(limited),
        "total_matches": len(picks),
        "universe": universe,
        "scanned_symbols": len(sym_meta),
        "as_of": datetime.now().isoformat(),
        "advisory_note": (
            "Educational & research projection only — not SEBI-registered investment advice. "
            "Wait for breakout confirmation above the trigger level and observe stop loss."
        ),
        "picks": limited,
    }


def get_top_pattern_picks(cache_mgr, tech_engine, min_upside: float = 0.0) -> List[Dict[str, Any]]:
    """
    Cached wrapper: the full ranked list is rebuilt only when new analyses land (agent-runs marker changes)
    or after PICKS_CACHE_SECONDS (live quotes); min_upside is applied as a cheap post-filter.
    """
    try:
        marker = cache_mgr.get_agent_runs_marker()
    except Exception:
        marker = None
    key = (marker, int(time.time() // PICKS_CACHE_SECONDS))

    def _rebuild():
        res = _compute_top_pattern_picks(cache_mgr, tech_engine, 0.0)
        with _picks_lock:
            _picks_cache["data"] = res
            _picks_cache["key"] = key
        return res

    with _picks_lock:
        if "data" in _picks_cache:
            if _picks_cache.get("key") != key:
                _trigger_bg_refresh("top_pattern_picks", _rebuild)
            data = _picks_cache["data"]
        else:
            data = None

    if data is None:
        data = _rebuild()

    if min_upside and min_upside > 0:
        return [p for p in data if p["upside_pct"] >= min_upside]
    return list(data)


def _compute_top_pattern_picks(cache_mgr, tech_engine, min_upside: float = 0.0) -> List[Dict[str, Any]]:
    """
    Extracts and ranks confirmed chart pattern picks across analyzed stocks using bulk SQLite queries.
    """
    sym_meta: Dict[str, Dict[str, str]] = {}
    for univ in ("all_nse", "midcap250", "curated"):
        for item in _load_symbols_list(universe=univ):
            k = (item.get("symbol") or "").upper().strip()
            if k and (k not in sym_meta or item.get("sector") != "Indian Equities"):
                sym_meta[k] = {
                    "name": item.get("name") or k,
                    "sector": item.get("sector") or "Indian Equities",
                }

    quotes = cache_mgr.get_all_quotes()
    bulk_outputs = cache_mgr.get_latest_agent_outputs_bulk()
    candle_summaries = (
        cache_mgr.get_candles_bulk_summary(list(bulk_outputs.keys()), limit_days=60, sparkline_days=25)
        if hasattr(cache_mgr, "get_candles_bulk_summary")
        else {}
    )

    # Compute deterministic market & sector breadth regime from cached candles/SMA50
    _mkt_total = 0
    _mkt_healthy = 0
    _sec_stats: Dict[str, List[int]] = {}  # sector -> [healthy, total]
    for s_k, s_meta in sym_meta.items():
        cs = candle_summaries.get(s_k)
        sp = cs["sparkline"] if cs else []
        if not sp:
            continue
        lp_s = _extract_numeric_val((quotes.get(s_k) or {}).get("ltp")) or _extract_numeric_val(cs.get("latest_close"))
        if not lp_s:
            continue
        ri = ((bulk_outputs.get(s_k, {}).get(TECH_AGENT) or {}).get("output") or {}).get("raw_indicators") or {}
        s50 = _extract_numeric_val(ri.get("sma_50"))
        healthy = (lp_s >= s50 * 0.98) if (s50 and s50 > 0) else (len(sp) >= 11 and lp_s >= sp[-11])
        _mkt_total += 1
        if healthy:
            _mkt_healthy += 1
        sec_name = s_meta.get("sector") or "Indian Equities"
        st = _sec_stats.setdefault(sec_name, [0, 0])
        st[1] += 1
        if healthy:
            st[0] += 1

    market_ok = (_mkt_healthy / _mkt_total >= 0.45) if _mkt_total >= 10 else None
    sector_ok_map = {
        sec: (vals[0] / vals[1] >= 0.45) if vals[1] >= 3 else None
        for sec, vals in _sec_stats.items()
    }

    picks: List[Dict[str, Any]] = []
    for sym, agents in bulk_outputs.items():
        synth_rec = agents.get(SYNTH_AGENT)
        if not synth_rec:
            continue
        sym_clean = sym.upper().strip()
        data = synth_rec.get("output") or {}
        ts = synth_rec.get("timestamp") or ""

        sig = data.get("structured_signal", {})
        pattern_str = sig.get("chart_patterns") or ""
        if not pattern_str or pattern_str in ("N/A", "Consolidation Range"):
            continue

        verdict = str(sig.get("action_verdict", "HOLD")).upper()
        conf_score = _extract_numeric_val(sig.get("confidence_score") or sig.get("confidence_percentage")) or 70.0

        raw_lp = _extract_numeric_val(data.get("last_price"))
        quote_lp = quotes.get(sym_clean, {}).get("ltp")
        last_price = quote_lp or raw_lp

        target_price = _extract_numeric_val(sig.get("when_to_sell_target")) or _extract_numeric_val(sig.get("target_num"))
        entry_raw = sig.get("when_to_buy_entry") or "Near current levels"
        stop_loss = _extract_numeric_val(sig.get("stop_loss")) or _extract_numeric_val(sig.get("stop_num"))

        c_sum = candle_summaries.get(sym_clean)
        sparkline = c_sum["sparkline"] if c_sum else []
        if not last_price and c_sum:
            last_price = c_sum.get("latest_close")

        if not last_price or last_price <= 0:
            continue

        tech_out = (agents.get(TECH_AGENT) or {}).get("output") or {}
        raw_ind = tech_out.get("raw_indicators") or {}
        # Walk-forward validated Stage-2 & Relative Strength gate for Today's Quick Picks
        qp_sma50 = _extract_numeric_val(raw_ind.get("sma_50"))
        qp_sma200 = _extract_numeric_val(raw_ind.get("sma_200"))
        qp_rs63 = _extract_numeric_val(raw_ind.get("rs_63d_alpha_pct"))
        if qp_sma50 is not None and float(last_price) < qp_sma50:
            continue
        if qp_sma50 is not None and qp_sma200 is not None and qp_sma50 < qp_sma200:
            continue
        if qp_rs63 is not None and qp_rs63 < 0.0:
            continue
        det_pats = tech_out.get("detected_patterns") or raw_ind.get("detected_patterns") or []
        p_lower = pattern_str.lower()
        inferred_dir = (
            "Bullish"
            if ("bull" in p_lower or "golden" in p_lower or "inverse" in p_lower or "bottom" in p_lower or "spring" in p_lower or "saucer" in p_lower or "cup" in p_lower or "ascending" in p_lower or "vcp" in p_lower)
            else ("Bearish" if ("bear" in p_lower or "death" in p_lower or "top" in p_lower or "descending" in p_lower or "evening" in p_lower or "utad" in p_lower) else "Neutral")
        )
        top_p = det_pats[0] if det_pats else {
            "name": pattern_str,
            "direction": inferred_dir,
            "entry_trigger": _extract_numeric_val(entry_raw),
            "target_price": target_price,
            "stop_loss": stop_loss,
            "quality_score": conf_score,
        }
        ret_10d = None
        if len(sparkline) >= 11 and sparkline[-11] > 0:
            ret_10d = ((float(last_price) - float(sparkline[-11])) / float(sparkline[-11])) * 100.0
        rvol_val = _extract_numeric_val(raw_ind.get("rvol"))
        rsi_val = _extract_numeric_val(raw_ind.get("rsi_14"))
        ud_val = _extract_numeric_val(raw_ind.get("up_down_vol_ratio"))
        proj = compute_pattern_projection(
            top_p,
            curr_close=float(last_price),
            atr_14=_extract_numeric_val(raw_ind.get("atr_14")),
            rsi_14=rsi_val,
            rvol=rvol_val,
            ud_ratio=ud_val,
            ret_10d=ret_10d,
            sma_50=_extract_numeric_val(raw_ind.get("sma_50")),
            symbol=sym_clean,
            daily_close=float(sparkline[-1]) if len(sparkline) >= 1 else None,
            prev_close=float(sparkline[-2]) if len(sparkline) >= 2 else None,
        )

        upside_pct = round(((target_price - last_price) / last_price) * 100, 2) if (target_price and target_price > last_price) else 0.0
        downside_pct = round(((last_price - stop_loss) / last_price) * 100, 2) if (stop_loss and stop_loss < last_price) else 4.0
        rr_ratio = round(upside_pct / downside_pct, 2) if (downside_pct > 0 and upside_pct > 0) else (_extract_numeric_val(sig.get("reward_to_risk_ratio")) or 1.5)

        if upside_pct < min_upside and min_upside > 0:
            continue

        meta = sym_meta.get(sym_clean, {"name": sym_clean, "sector": "Indian Equities"})
        if "cross" in p_lower or "moving average" in p_lower:
            category = "Moving Average"
        elif "saucer" in p_lower or "rounding bottom" in p_lower or "cup" in p_lower or "vcp" in p_lower:
            category = "Accumulation & Cup"
        elif "head" in p_lower or "shoulder" in p_lower or "wyckoff" in p_lower or "double" in p_lower:
            category = "Reversal"
        elif "flag" in p_lower or "pennant" in p_lower or "triangle" in p_lower or "squeeze" in p_lower:
            category = "Breakout & Continuation"
        elif "star" in p_lower or "engulfing" in p_lower or "candle" in p_lower:
            category = "Candlestick"
        else:
            category = "Classical Chart"

        picks.append({
            "symbol": sym_clean,
            "name": meta["name"],
            "sector": meta["sector"],
            "last_price": round(last_price, 2),
            "pattern_name": pattern_str,
            "pattern_category": category,
            "direction": "Bullish" if (inferred_dir == "Bullish" or upside_pct > 0) else "Bearish",
            "action_verdict": verdict,
            "confidence_score": conf_score,
            "ml_win_prob": sig.get("ml_win_prob"),
            "ml_tier": sig.get("ml_tier"),
            "entry_range": entry_raw,
            "target_price": round(target_price, 2) if target_price else None,
            "stop_loss": round(stop_loss, 2) if stop_loss else None,
            "upside_pct": upside_pct,
            "downside_pct": round(downside_pct, 2),
            "risk_reward": rr_ratio,
            "setup_stage": proj["setup_stage"],
            "is_pre_breakout": proj["is_pre_breakout"],
            "is_late_entry": proj["is_late_entry"],
            "entry_window": proj["entry_window"],
            "breakout_trigger": proj["breakout_trigger"],
            "distance_to_breakout_pct": proj["distance_to_breakout_pct"],
            "week4_target": proj["week4_target"],
            "week4_target_low": proj["week4_target_low"],
            "week4_upside_pct": proj["week4_upside_pct"],
            "readiness_score": proj["readiness_score"],
            "rsi_14": round(rsi_val, 1) if rsi_val is not None else None,
            "rvol": round(rvol_val, 2) if rvol_val is not None else None,
            "up_down_vol_ratio": round(ud_val, 2) if ud_val is not None else None,
            "confirmation_status": proj.get("confirmation_status"),
            "daily_close_confirmed": proj.get("daily_close_confirmed"),
            "volume_confirmed": proj.get("volume_confirmed"),
            "retest_hold_confirmed": proj.get("retest_hold_confirmed"),
            "regime_ok": proj.get("regime_ok"),
            "projection_summary": proj["projection_summary"],
            "forming_evidence": proj["forming_evidence"],
            "sparkline": sparkline,
            "timestamp": ts[:10] if ts else "",
        })

    picks.sort(key=lambda x: (
        bool(x.get("is_pre_breakout", False)),
        x["action_verdict"] in ("BUY", "ACCUMULATE"),
        x["upside_pct"] > 0,
        float(x.get("ml_win_prob") or 0.0),
        x.get("readiness_score", 0),
        x["risk_reward"],
        x["upside_pct"],
    ), reverse=True)
    return picks


def get_signal_history_data(
    cache_mgr,
    days: int = 60,
    category: str = "all",
    symbol: Optional[str] = None,
) -> Dict[str, Any]:
    """Daily history of what the system said per stock, scored against what the price did afterwards."""
    from tools.signal_history import build_history

    if category not in ("all", "pre_breakout", "buy", "fundamental"):
        category = "all"
    meta: Dict[str, Dict[str, Any]] = {}
    for item in _load_symbols_list(universe="curated"):
        k = str(item.get("symbol") or "").upper().strip()
        if k:
            meta[k] = {"name": item.get("name") or k, "sector": item.get("sector") or "", "tags": item.get("tags") or []}
    data = build_history(cache_mgr, meta, days=days, category=category, symbol=symbol)
    for s in data["stocks"]:
        s["tags"] = (meta.get(s["symbol"]) or {}).get("tags", [])
    return data


_fund_bt_cache: Dict[str, Dict[str, Any]] = {}


def get_fundamental_picks_data(cache_mgr, universe: str = "curated", force_refresh: bool = False) -> Dict[str, Any]:
    """
    Compute Top 10 Fundamental Picks for the requested universe using single bulk SQLite queries
    with bounded disk-backed SWR (30 min max-stale ceiling).
    """
    if universe not in ("curated", "midcap250", "all_nse", "catalog"):
        universe = "curated"

    try:
        marker = cache_mgr.get_agent_runs_marker()
    except Exception:
        marker = None
    now = time.time()
    fkey = (universe, marker, int(now // PICKS_CACHE_SECONDS))
    kv_key = f"cache:fundamental_picks:{universe}"

    def _rebuild():
        res = _compute_fundamental_picks(cache_mgr, universe, force_refresh=force_refresh)
        with _picks_lock:
            _picks_cache["fund_" + universe] = {"key": fkey, "ts": time.time(), "data": res}
        _save_bounded_disk_cache(cache_mgr, kv_key, res)
        return res

    if not force_refresh:
        with _picks_lock:
            hit = _picks_cache.get("fund_" + universe)
            if hit:
                age = now - float(hit.get("ts") or 0.0)
                if age < TABLE_MAX_STALE_SECONDS:
                    if hit.get("key") != fkey:
                        _trigger_bg_refresh(f"fund_picks:{universe}", _rebuild)
                    return hit["data"]

        disk_hit = _load_bounded_disk_cache(cache_mgr, kv_key, TABLE_MAX_STALE_SECONDS)
        if disk_hit is not None:
            disk_data, disk_ts = disk_hit
            with _picks_lock:
                _picks_cache["fund_" + universe] = {"key": None, "ts": disk_ts, "data": disk_data}
            _trigger_bg_refresh(f"fund_picks:{universe}", _rebuild)
            return disk_data

    return _rebuild()


def _compute_fundamental_picks(cache_mgr, universe: str, force_refresh: bool = False) -> Dict[str, Any]:
    from tools.fundamental_picks import (
        score_fundamental_pick,
        apply_sector_relative_ranking,
        run_fundamental_picks_backtest,
    )

    symbols_list = _load_symbols_list(universe=universe)
    sym_meta: Dict[str, Dict[str, str]] = {}
    for s in symbols_list:
        k = str(s.get("symbol") or "").upper().strip()
        if k and k not in sym_meta:
            sym_meta[k] = {
                "name": s.get("name") or k,
                "sector": s.get("sector") or "Indian Equities",
            }
    sym_names = list(sym_meta.keys())
    bulk_outputs = cache_mgr.get_latest_agent_outputs_bulk(symbols=sym_names)
    # Only query DuckDB/Parquet candles for symbols that actually have synth_res but are missing pct_from_52w_high
    missing_52w_syms = [
        sym for sym in sym_names
        if (bulk_outputs.get(sym, {}).get(SYNTH_AGENT) or {}).get("output")
        and (((bulk_outputs.get(sym, {}).get(TECH_AGENT) or {}).get("output") or {}).get("raw_indicators") or {}).get("pct_from_52w_high") is None
    ]
    candle_summaries = (
        cache_mgr.get_candles_bulk_summary(missing_52w_syms, limit_days=260, sparkline_days=5)
        if missing_52w_syms and hasattr(cache_mgr, "get_candles_bulk_summary")
        else {}
    )

    picks: List[Dict[str, Any]] = []

    for item in symbols_list:
        sym = str(item.get("symbol", "")).upper().strip()
        if not sym:
            continue
        cname = item.get("name", "")
        sec = item.get("sector", "")

        agents = bulk_outputs.get(sym, {})
        synth_res = agents.get(SYNTH_AGENT, {}).get("output")
        if not synth_res:
            continue

        tech_res = agents.get(TECH_AGENT, {}).get("output")
        fund_res = agents.get(FUND_AGENT, {}).get("output")

        raw_tech = (tech_res or {}).get("raw_indicators", {})
        c_sum = candle_summaries.get(sym)
        if raw_tech.get("pct_from_52w_high") is None:
            if c_sum and c_sum.get("high_52w") and c_sum.get("latest_close"):
                h_max = float(c_sum["high_52w"])
                p_now = float(c_sum["latest_close"])
                if h_max > 0 and p_now > 0:
                    tech_res = dict(tech_res or {"raw_indicators": {}})
                    tech_res["raw_indicators"] = dict(tech_res.get("raw_indicators", {}))
                    tech_res["raw_indicators"]["pct_from_52w_high"] = round((p_now - h_max) / h_max * 100, 2)
                    tech_res["raw_indicators"]["high_52w"] = round(h_max, 2)
                    tech_res["raw_indicators"]["last_price"] = p_now

        raw_fund = (fund_res or {}).get("raw_fundamentals") or {}
        last_price = float(
            _extract_numeric_val((synth_res or {}).get("last_price"))
            or _extract_numeric_val(((tech_res or {}).get("raw_indicators") or {}).get("last_price"))
            or _extract_numeric_val((c_sum or {}).get("latest_close"))
            or 0.0
        )
        forensic_d = (fund_res or {}).get("forensic_analysis")
        _refresh_peg_and_forensic(sym, sec, last_price, raw_fund, forensic_d, fund_res, synth_res)

        pick = score_fundamental_pick(sym, synth_res, tech_res, fund_res=fund_res, sector=sec)
        if pick is None or (pick.get("score") or 0) < 35 or not pick.get("last_price"):
            continue
        pick["company"] = cname
        pick["sector"] = sec
        pick["_meta"] = (sym, cname, sec, last_price, synth_res, raw_fund, forensic_d)
        picks.append(pick)

    picks = apply_sector_relative_ranking(picks)
    picks.sort(key=lambda x: x["score"], reverse=True)
    top10 = picks[:10]

    # Refresh live long-term rating only for the Top 10 winners (avoids 2,400x per-symbol overhead)
    for pick in top10:
        meta = pick.pop("_meta", None)
        if not meta:
            continue
        sym, cname, sec, last_price, synth_res, raw_fund, forensic_d = meta
        if last_price > 0 and synth_res and isinstance(synth_res.get("structured_signal"), dict):
            short_verdict = synth_res["structured_signal"].get("action_verdict", "HOLD")
            lt_sig = long_term_engine.evaluate_long_term_stock(
                symbol=sym,
                name=cname,
                sector=sec,
                last_price=last_price,
                short_verdict=short_verdict,
                fund_data=raw_fund,
                forensic_data=forensic_d,
            )
            pick["lt_verdict"] = lt_sig["long_term_verdict"]
            synth_res["structured_signal"]["long_term_verdict"] = lt_sig["long_term_verdict"]
            synth_res["structured_signal"]["long_term_target"] = lt_sig["long_term_target"]
    for p in picks[10:]:
        p.pop("_meta", None)

    bt_kv_key = f"cache:fund_bt:{universe}"
    with _picks_lock:
        bt_hit = None if force_refresh else _fund_bt_cache.get(universe)
    if bt_hit is None and not force_refresh:
        disk_bt = _load_bounded_disk_cache(cache_mgr, bt_kv_key, max_stale_seconds=86400.0)
        if disk_bt is not None:
            bt_hit = disk_bt[0]
            with _picks_lock:
                _fund_bt_cache[universe] = bt_hit
    if force_refresh:
        def _compute_bt(cm=cache_mgr, syms=list(symbols_list), u=universe, kv=bt_kv_key):
            bt_res = run_fundamental_picks_backtest(cm, syms)
            with _picks_lock:
                _fund_bt_cache[u] = bt_res
            _save_bounded_disk_cache(cm, kv, bt_res)
        _trigger_bg_refresh(f"fund_bt:{universe}", _compute_bt)

    return {"picks": top10, "count": len(top10), "universe": len(symbols_list), "backtest": bt_hit}


_swing_5d_lock = threading.Lock()
_swing_5d_scan_cache: Dict[tuple, Dict[str, Any]] = {}
_swing_5d_bt_cache: Dict[tuple, Dict[str, Any]] = {}
SWING_5D_RESEARCH_MIN_SECONDS = 900  # 15-minute minimum cadence for catalyst/news re-checks


def _swing_5d_markers(cache_mgr) -> tuple:
    candle_date = ""
    cat_marker = ""
    agent_marker = ""
    try:
        if callable(getattr(cache_mgr, "get_global_candle_date_marker", None)):
            candle_date = str(cache_mgr.get_global_candle_date_marker() or "")
    except Exception:
        pass
    try:
        if callable(getattr(cache_mgr, "get_catalyst_marker", None)):
            cat_marker = str(cache_mgr.get_catalyst_marker() or "")
    except Exception:
        pass
    try:
        if callable(getattr(cache_mgr, "get_agent_runs_marker", None)):
            agent_marker = str(cache_mgr.get_agent_runs_marker() or "")
    except Exception:
        pass
    return candle_date, f"{cat_marker}|{agent_marker}"


def _read_kv_json(cache_mgr, key: str) -> Optional[Dict[str, Any]]:
    if not callable(getattr(cache_mgr, "get_state", None)):
        return None
    try:
        raw = cache_mgr.get_state(key)
        if isinstance(raw, str) and raw:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and "data" in parsed:
                return parsed
    except Exception:
        pass
    return None


def _write_kv_json(cache_mgr, key: str, payload: Dict[str, Any]) -> None:
    if not callable(getattr(cache_mgr, "set_state", None)):
        return
    try:
        cache_mgr.set_state(key, safe_json_dumps(payload).decode("utf-8"))
    except Exception:
        pass


def get_swing_5d_response(
    cache_mgr,
    universe: str = "midcap250",
    max_picks: int = 5,
    include_backtest: bool = False,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Returns top 5 daily 5-session momentum setups with Stage-2 deep research verification,
    plus optional 180D walk-forward backtest stats.
    Uses marker-keyed SQLite kv_state persistence + stale-while-revalidate caching:
      - Stage-1 & 180D backtest key off latest completed daily candle date.
      - Stage-2 research refreshes in background when new catalysts/agent outputs arrive (min 15m cadence).
    """
    u = str(universe or "midcap250").lower().strip()
    if u not in ("curated", "midcap250", "all_nse", "largecap", "nifty100"):
        u = "midcap250"
    mp = max(1, min(int(max_picks or 5), 20))
    inc_bt = bool(include_backtest)
    key = (u, mp)
    scan_kv_key = f"swing5d:scan:{u}:{mp}"
    bt_kv_key = f"swing5d:bt:{u}:{mp}"

    candle_date, research_marker = _swing_5d_markers(cache_mgr)
    now = time.time()

    def _rebuild_scan() -> Dict[str, Any]:
        from tools.swing_5d_engine import scan_top_5d_picks
        c_dt, r_mk = _swing_5d_markers(cache_mgr)
        scan_res = scan_top_5d_picks(cache_mgr, universe=u, max_picks=mp, min_score=65)
        entry = {
            "candle_date": c_dt,
            "research_marker": r_mk,
            "ts": time.time(),
            "data": scan_res,
        }
        with _swing_5d_lock:
            _swing_5d_scan_cache[key] = entry
        _write_kv_json(cache_mgr, scan_kv_key, entry)
        return scan_res

    def _rebuild_bt() -> Dict[str, Any]:
        from tools.swing_5d_engine import backtest_swing_5d
        c_dt, _ = _swing_5d_markers(cache_mgr)
        bt_res = backtest_swing_5d(cache_mgr, universe=u, lookback_days=180, max_picks_per_day=mp, min_score=75)
        entry = {
            "candle_date": c_dt,
            "ts": time.time(),
            "data": bt_res,
        }
        with _swing_5d_lock:
            _swing_5d_bt_cache[key] = entry
        _write_kv_json(cache_mgr, bt_kv_key, entry)
        return bt_res

    # 1. Resolve Top-5 Scan (RAM -> SQLite kv_state -> synchronous compute)
    scan_data: Optional[Dict[str, Any]] = None
    if not force_refresh:
        with _swing_5d_lock:
            scan_hit = _swing_5d_scan_cache.get(key)
        if scan_hit is None:
            kv_hit = _read_kv_json(cache_mgr, scan_kv_key)
            if kv_hit:
                scan_hit = kv_hit
                with _swing_5d_lock:
                    _swing_5d_scan_cache[key] = kv_hit
        if scan_hit is not None:
            scan_data = scan_hit.get("data")
            same_candle = scan_hit.get("candle_date") == candle_date
            same_research = scan_hit.get("research_marker") == research_marker
            age_ok = (now - float(scan_hit.get("ts") or 0.0)) < SWING_5D_RESEARCH_MIN_SECONDS
            if not (same_candle and (same_research or age_ok)):
                _trigger_bg_refresh(f"swing5d:scan:{u}:{mp}", _rebuild_scan)

    if scan_data is None:
        scan_data = _rebuild_scan()

    res = dict(scan_data)

    # 2. Resolve 180D Backtest (keyed strictly by candle_date)
    if inc_bt:
        bt_data: Optional[Dict[str, Any]] = None
        if not force_refresh:
            with _swing_5d_lock:
                bt_hit = _swing_5d_bt_cache.get(key)
            if bt_hit is None:
                kv_bt = _read_kv_json(cache_mgr, bt_kv_key)
                if kv_bt:
                    bt_hit = kv_bt
                    with _swing_5d_lock:
                        _swing_5d_bt_cache[key] = kv_bt
            if bt_hit is not None:
                bt_data = bt_hit.get("data")
                if bt_hit.get("candle_date") != candle_date:
                    _trigger_bg_refresh(f"swing5d:bt:{u}:{mp}", _rebuild_bt)
        if bt_data is None:
            bt_data = _rebuild_bt()
        res["backtest"] = bt_data

    return res


_btst_2pm_lock = threading.Lock()
_btst_2pm_cache: Dict[tuple, Dict[str, Any]] = {}
BTST_2PM_CACHE_SECONDS = 180  # 3-minute cache so 2:00 PM IST live window stays fresh


def get_btst_2pm_response(
    cache_mgr,
    universe: str = "midcap250",
    max_picks: int = 12,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Bounded disk-backed SWR wrapper around tools.btst_2pm_engine.scan_btst_2pm_picks."""
    u = str(universe or "midcap250").lower().strip()
    mp = max(1, min(int(max_picks or 12), 25))
    key = (u, mp)
    kv_key = f"cache:btst_2pm:{u}:{mp}"
    now = time.time()

    def _rebuild():
        from tools.btst_2pm_engine import scan_btst_2pm_picks
        data = scan_btst_2pm_picks(cache_mgr, universe=u, max_picks=mp)
        with _btst_2pm_lock:
            _btst_2pm_cache[key] = {"ts": time.time(), "data": data}
        _save_bounded_disk_cache(cache_mgr, kv_key, data)
        return dict(data)

    if not force_refresh:
        with _btst_2pm_lock:
            hit = _btst_2pm_cache.get(key)
        if hit:
            age = now - float(hit.get("ts") or 0.0)
            if age < BTST_2PM_CACHE_SECONDS:
                return dict(hit["data"])
            if age < TABLE_MAX_STALE_SECONDS:
                _trigger_bg_refresh(f"btst_2pm:{u}:{mp}", _rebuild)
                return dict(hit["data"])

        disk_hit = _load_bounded_disk_cache(cache_mgr, kv_key, TABLE_MAX_STALE_SECONDS)
        if disk_hit is not None:
            disk_data, disk_ts = disk_hit
            with _btst_2pm_lock:
                _btst_2pm_cache[key] = {"ts": disk_ts, "data": disk_data}
            if (now - disk_ts) >= BTST_2PM_CACHE_SECONDS:
                _trigger_bg_refresh(f"btst_2pm:{u}:{mp}", _rebuild)
            return dict(disk_data)

    return _rebuild()


_trigger_cross_lock = threading.Lock()
_trigger_cross_cache: Dict[str, Dict[str, Any]] = {}
TRIGGER_CROSS_CACHE_SECONDS = 300


def get_triggered_breakouts_response(
    cache_mgr,
    tech_engine=None,
    universe: str = "monitored",
) -> Dict[str, Any]:
    """Bounded disk-backed SWR cached wrapper around tools.trigger_monitor.scan_triggered_breakouts."""
    u = str(universe or "monitored").lower().strip()
    kv_key = f"cache:triggered_breakouts:{u}"
    now = time.time()
    try:
        marker = cache_mgr.get_agent_runs_marker()
    except Exception:
        marker = None

    def _rebuild():
        from tools.trigger_monitor import scan_triggered_breakouts
        res = scan_triggered_breakouts(cache_mgr, tech_engine=tech_engine, universe=u, publish_alerts=True)
        with _trigger_cross_lock:
            _trigger_cross_cache[u] = {"ts": time.time(), "marker": marker, "data": res}
        _save_bounded_disk_cache(cache_mgr, kv_key, res)
        return res

    with _trigger_cross_lock:
        hit = _trigger_cross_cache.get(u)
        if hit:
            age = now - float(hit.get("ts") or 0.0)
            if age < TABLE_MAX_STALE_SECONDS:
                if hit.get("marker") != marker or age >= TRIGGER_CROSS_CACHE_SECONDS:
                    _trigger_bg_refresh(f"triggered:{u}", _rebuild)
                return hit["data"]

    # Disk-backed bounded SWR: serve persisted snapshot immediately (<10ms) if < 30m old, and refresh in background
    disk_hit = _load_bounded_disk_cache(cache_mgr, kv_key, TABLE_MAX_STALE_SECONDS)
    if disk_hit is not None:
        disk_data, disk_ts = disk_hit
        with _trigger_cross_lock:
            _trigger_cross_cache[u] = {"ts": disk_ts, "marker": None, "data": disk_data}
        _trigger_bg_refresh(f"triggered:{u}", _rebuild)
        return disk_data

    return _rebuild()


_warmer_started = False
_warmer_lock = threading.Lock()


def start_background_cache_warmer(
    cache_mgr,
    queue_mgr,
    hist_engine,
    tech_engine,
    events_engine,
    interval_seconds: int = BACKGROUND_CACHE_REFRESH_SECONDS,
) -> None:
    """
    Start a single daemon thread that immediately pre-warms all heavy non-realtime
    dashboard caches on server startup and keeps them fresh in the background.
    """
    global _warmer_started
    with _warmer_lock:
        if _warmer_started:
            return
        _warmer_started = True

    def _enqueue_warm_cycle(include_startup_bt: bool = False):
        import gc

        def _warm_catalog():
            try:
                return get_stocks_response_body(
                    cache_mgr, queue_mgr, hist_engine, tech_engine, events_engine, universe="catalog"
                )
            finally:
                gc.collect()

        def _warm_patterns():
            try:
                return get_top_pattern_picks(cache_mgr, tech_engine, min_upside=0.0)
            finally:
                gc.collect()

        # Pre-warm only the 2 core views; secondary tables compute lazily on-demand and cache cleanly.
        _trigger_bg_refresh("warm:stocks:catalog", _warm_catalog)
        _trigger_bg_refresh("warm:patterns:top", _warm_patterns)

    def _loop():
        # Brief delay so HTTP server is immediately responsive on startup
        time.sleep(5)
        _enqueue_warm_cycle(include_startup_bt=False)
        refresh_sec = max(300, int(interval_seconds))
        print(f"⚡ [CacheWarmer] Queued lean core warmups (catalog + patterns, refresh every {refresh_sec}s).", flush=True)
        while True:
            time.sleep(refresh_sec)
            _enqueue_warm_cycle(include_startup_bt=False)

    threading.Thread(target=_loop, daemon=True, name="dashboard-cache-warmer").start()


def get_system_statistics(cache_mgr, queue_mgr) -> Dict[str, Any]:
    """
    Returns live database, analysis coverage, queue, and daily log statistics
    for the Statistics & Logs UI page.
    """
    store = get_symbol_store()
    curated_syms = {s["symbol"] for s in store.list_symbols(universe="curated")}
    midcap_syms = {s["symbol"] for s in store.list_symbols(universe="midcap250")}
    all_nse_syms = {s["symbol"] for s in store.list_symbols(universe="all_nse")}
    catalog_syms = {s["symbol"] for s in store.list_symbols(universe="catalog")}

    analyzed_syms = set()
    latest_run_ts = None
    try:
        with cache_mgr._get_connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT UPPER(symbol) FROM agent_runs_cache "
                "WHERE agent_name = 'Master Prediction Synthesizer Agent'"
            ).fetchall()
            analyzed_syms = {str(r[0]).strip() for r in rows if r and r[0]}
            ts_row = conn.execute(
                "SELECT MAX(timestamp) FROM agent_runs_cache "
                "WHERE agent_name = 'Master Prediction Synthesizer Agent'"
            ).fetchone()
            latest_run_ts = ts_row[0] if ts_row else None
    except Exception:
        pass

    analyzed_curated = len(curated_syms & analyzed_syms)
    analyzed_midcap = len(midcap_syms & analyzed_syms)
    analyzed_all_nse = len(all_nse_syms & analyzed_syms)
    analyzed_catalog = len(catalog_syms & analyzed_syms)

    q_status = queue_mgr.get_queue_status() if queue_mgr else {}

    candles_dir = os.path.join(os.path.dirname(SYMBOLS_PARQUET_PATH), "candles")
    candles_count = 0
    if os.path.isdir(candles_dir):
        try:
            with os.scandir(candles_dir) as it:
                candles_count = sum(1 for e in it if e.name.endswith(".parquet"))
        except OSError:
            pass

    from tools.daily_analysis_logger import DAILY_LOGS_DIR
    logs_list = []
    if os.path.isdir(DAILY_LOGS_DIR):
        try:
            entries = sorted(
                (e for e in os.scandir(DAILY_LOGS_DIR) if e.name.endswith(".log") and e.is_file()),
                key=lambda e: e.name,
                reverse=True,
            )
            for e in entries[:30]:
                st = e.stat()
                logs_list.append({
                    "filename": e.name,
                    "size_kb": round(st.st_size / 1024.0, 1),
                    "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                    "url": f"/api/logs?file={e.name}",
                })
        except OSError:
            pass

    return {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "latest_analysis_at": latest_run_ts,
        "symbols": {
            "catalog": len(catalog_syms),
            "curated": len(curated_syms),
            "midcap250": len(midcap_syms),
            "all_nse": len(all_nse_syms),
        },
        "analysis": {
            "total_analyzed": len(analyzed_syms),
            "catalog_analyzed": analyzed_catalog,
            "catalog_pending": max(0, len(catalog_syms) - analyzed_catalog),
            "curated_analyzed": analyzed_curated,
            "curated_pending": max(0, len(curated_syms) - analyzed_curated),
            "midcap250_analyzed": analyzed_midcap,
            "midcap250_pending": max(0, len(midcap_syms) - analyzed_midcap),
            "all_nse_analyzed": analyzed_all_nse,
            "all_nse_pending": max(0, len(all_nse_syms) - analyzed_all_nse),
        },
        "queue": q_status,
        "storage": {
            "symbols_parquet": SYMBOLS_PARQUET_PATH,
            "candles_dir": candles_dir,
            "candles_partitioned_count": candles_count,
            "cache_db": cache_mgr.db_path,
            "logs_dir": DAILY_LOGS_DIR,
        },
        "logs": logs_list,
    }


def get_daily_log_content(filename: Optional[str] = None, tail_lines: int = 300) -> Dict[str, Any]:
    """Safely reads a daily analysis log file from `logs/`."""
    from tools.daily_analysis_logger import DAILY_LOGS_DIR
    if not os.path.isdir(DAILY_LOGS_DIR):
        return {"filename": None, "total_lines": 0, "content": "No daily analysis logs generated yet."}

    if filename:
        safe_name = os.path.basename(filename)
        if not safe_name.endswith(".log"):
            return {"filename": safe_name, "total_lines": 0, "content": "Invalid log filename."}
        target = os.path.join(DAILY_LOGS_DIR, safe_name)
    else:
        files = sorted(
            (f for f in os.listdir(DAILY_LOGS_DIR) if f.endswith(".log")),
            reverse=True,
        )
        if not files:
            return {"filename": None, "total_lines": 0, "content": "No daily analysis logs generated yet."}
        safe_name = files[0]
        target = os.path.join(DAILY_LOGS_DIR, safe_name)

    if not os.path.exists(target):
        return {"filename": safe_name, "total_lines": 0, "content": f"Log file not found: {safe_name}"}

    with open(target, "r", encoding="utf-8", errors="replace") as f:
        all_lines = f.readlines()
    lim = max(10, min(2000, int(tail_lines or 300)))
    tail = all_lines[-lim:]
    return {
        "filename": safe_name,
        "path": target,
        "total_lines": len(all_lines),
        "showing_lines": len(tail),
        "content": "".join(tail),
    }


_MACRO_SHIELD_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_MACRO_SHIELD_LOCK = threading.Lock()


def get_macro_risk_shield_cached(cache_mgr, ttl_seconds: int = 300) -> Dict[str, Any]:
    """
    Non-blocking Stale-While-Revalidate wrapper for `/api/macro-risk-shield`.
    Never blocks the HTTP thread on live Yahoo Finance calls: uses cached macro indicators
    immediately and refreshes in a background thread when stale.
    """
    now = time.time()
    with _MACRO_SHIELD_LOCK:
        cached = _MACRO_SHIELD_CACHE.get("data")
        age = now - float(_MACRO_SHIELD_CACHE.get("ts") or 0.0)
        if cached is not None:
            if age > ttl_seconds:
                _trigger_bg_refresh("macro:shield", lambda: _compute_macro_shield(cache_mgr, allow_network=True))
            return cached

    # Cold cache: compute immediately from local cache ONLY (no Yahoo network wait)
    data = _compute_macro_shield(cache_mgr, allow_network=False)
    _trigger_bg_refresh("macro:shield", lambda: _compute_macro_shield(cache_mgr, allow_network=True))
    return data


def _compute_macro_shield(cache_mgr, allow_network: bool = False) -> Dict[str, Any]:
    from tools.macro_tools import GlobalMacroEngine, compute_macro_sentiment
    from tools.macro_risk_shield import build_macro_risk_shield
    from tools.kite_portfolio import KitePortfolioEngine

    if allow_network:
        macro_engine = GlobalMacroEngine(cache_mgr)
        macro_res = macro_engine.fetch_macro_indicators(max_age_hours=12)
        indicators = macro_res.get("indicators", [])
    else:
        indicators = cache_mgr.get_cached_macro(max_age_hours=168) or []

    sentiment = compute_macro_sentiment(indicators)
    holdings = []
    if allow_network:
        try:
            port_engine = KitePortfolioEngine(cache_manager=cache_mgr)
            port_data = port_engine.evaluate_portfolio()
            holdings = port_data.get("holdings", [])
        except Exception:
            pass
    else:
        holdings_path = os.path.join(PROJECT_ROOT, "storage", "my_holdings.json")
        if os.path.exists(holdings_path):
            try:
                with open(holdings_path, "r", encoding="utf-8") as f:
                    h_data = json.load(f)
                holdings = h_data.get("holdings", []) if isinstance(h_data, dict) else []
            except Exception:
                pass

    shield_data = build_macro_risk_shield(sentiment, holdings)
    with _MACRO_SHIELD_LOCK:
        _MACRO_SHIELD_CACHE["data"] = shield_data
        _MACRO_SHIELD_CACHE["ts"] = time.time()
    return shield_data


def summary_row_to_stock_payload(
    r: Dict[str, Any],
    q_statuses: Optional[Dict[str, str]] = None,
    candle_summary: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Maps a `stock_summaries.parquet` row to the exact Angular `Stock` interface contract."""
    sym = r["symbol"]
    analyzed_at = str(r.get("analyzed_at") or "")
    verdict = str(r.get("verdict") or "HOLD").upper()
    has_analysis = bool(analyzed_at) and verdict != "PENDING"
    lp = r.get("last_price")
    if lp is None and candle_summary:
        lp = candle_summary.get("latest_close")
    q_stat = (q_statuses or {}).get(sym, "completed" if has_analysis else "pending")
    # A stale queue reset (e.g. an interrupted run) must not hide stocks that already have analysis
    if has_analysis and q_stat == "pending":
        q_stat = "completed"

    conf_rating = str(r.get("confidence_rating") or "")
    conf_pct = None
    if r.get("confidence_percentage") is not None:
        try:
            conf_pct = int(round(float(r["confidence_percentage"])))
        except (TypeError, ValueError):
            conf_pct = None
    if conf_pct is None and conf_rating:
        m_conf = re.search(r"\((\d+(?:\.\d+)?)%\)", conf_rating)
        if m_conf:
            conf_pct = int(round(float(m_conf.group(1))))

    change_pct = r.get("change_pct")
    if change_pct is None and candle_summary and lp is not None:
        prev_c = candle_summary.get("prev_close")
        if prev_c and float(prev_c) > 0:
            change_pct = round(((float(lp) - float(prev_c)) / float(prev_c)) * 100.0, 2)

    synth_output = None
    if has_analysis:
        sig_payload: Dict[str, Any] = {
            "action_verdict": verdict,
            "confidence_percentage": conf_pct,
            "confidence_score": (conf_pct / 100.0) if conf_pct is not None else None,
            "confidence_rating": conf_rating,
            "when_to_buy_entry": r.get("entry_zone") or "N/A",
            "when_to_sell_target": r.get("target") or "N/A",
            "stop_loss": r.get("stop_loss") or "N/A",
            "holding_horizon": r.get("holding_horizon") or "",
            "chart_patterns": r.get("chart_pattern") or "",
            "upcoming_events_note": r.get("upcoming_event") or "",
        }
        if r.get("ml_win_prob") is not None:
            sig_payload["ml_win_prob"] = r.get("ml_win_prob")
        if r.get("ml_tier"):
            sig_payload["ml_tier"] = r.get("ml_tier")
        synth_output = {
            "as_of_date": analyzed_at[:10],
            "timestamp": analyzed_at,
            "structured_signal": sig_payload,
        }

    return {
        "symbol": sym,
        "name": r.get("name") or sym,
        "sector": r.get("sector") or "Indian Equities",
        "sub_sector": r.get("sub_sector") or "",
        "tags": r.get("tags") or [],
        "queue_status": q_stat,
        "is_stale": False,
        "has_analysis": has_analysis,
        "synth_output": synth_output,
        "tech_output": None,
        "patterns": ([{"name": r["chart_pattern"]}] if r.get("chart_pattern") else []),
        "events": ({"summary": r["upcoming_event"]} if r.get("upcoming_event") else {}),
        "sparkline": (candle_summary.get("sparkline") if candle_summary else None) or [],
        "price_info": {
            "price": lp,
            "last_price": lp,
            "close": lp,
            "ltp": lp,
            "change_pct": change_pct,
        },
        "long_term_signal": {},
    }


def get_command_center_summary(cache_mgr) -> Dict[str, Any]:
    """
    Fast, single-call daily Command Center & Global Data Health summary.
    Aggregates:
      - data_health: quotes freshness, today's analysis coverage, catalyst scan freshness
      - market_pulse: Nifty 50, Sensex, Bank Nifty & top/bottom sectors (from cached sector cycles)
      - fresh_catalysts: latest high-score corporate filings
      - verdict_changes: stocks whose verdict upgraded/changed vs previous snapshot
      - top_movers: biggest daily % gainers/losers from quotes table
    """
    now_mono = time.monotonic()
    with _stocks_lock:
        if _cc_cache["data"] is not None and (now_mono - _cc_cache["ts"]) < _CC_CACHE_TTL_SECONDS:
            return _cc_cache["data"]

    today_iso = datetime.now().strftime("%Y-%m-%d")
    data_health: Dict[str, Any] = {
        "total_active_stocks": 0,
        "analyzed_today_count": 0,
        "latest_analysis_at": None,
        "quotes_total": 0,
        "quotes_fresh_today": 0,
        "latest_quote_at": None,
        "catalyst_count": 0,
        "latest_catalyst_at": None,
    }
    fresh_catalysts: List[Dict[str, Any]] = []
    verdict_changes: List[Dict[str, Any]] = []
    top_gainers: List[Dict[str, Any]] = []
    top_losers: List[Dict[str, Any]] = []

    try:
        with cache_mgr._get_connection() as conn:
            cur = conn.cursor()
            # 1. Active stocks & analysis coverage
            row = cur.execute("SELECT COUNT(*) FROM stocks WHERE active = 1").fetchone()
            data_health["total_active_stocks"] = int(row[0]) if row and row[0] else 0

            row = cur.execute(
                "SELECT COUNT(DISTINCT symbol), MAX(timestamp) FROM agent_runs_cache "
                "WHERE agent_name = 'Master Prediction Synthesizer Agent' AND timestamp >= ?",
                (today_iso,),
            ).fetchone()
            if row:
                data_health["analyzed_today_count"] = int(row[0] or 0)
                data_health["latest_analysis_at"] = row[1]
            if not data_health["latest_analysis_at"]:
                r2 = cur.execute("SELECT MAX(timestamp) FROM agent_runs_cache").fetchone()
                data_health["latest_analysis_at"] = r2[0] if r2 else None

            # 2. Quotes freshness & Top Movers
            row = cur.execute("SELECT COUNT(*), MAX(fetched_at) FROM quotes WHERE ltp > 0").fetchone()
            if row:
                data_health["quotes_total"] = int(row[0] or 0)
                data_health["latest_quote_at"] = row[1]
            row = cur.execute("SELECT COUNT(*) FROM quotes WHERE ltp > 0 AND fetched_at >= ?", (today_iso,)).fetchone()
            data_health["quotes_fresh_today"] = int(row[0] or 0) if row else 0

            mover_rows = cur.execute(
                """
                SELECT q.symbol, COALESCE(s.name, q.symbol), q.ltp, q.prev_close,
                       ROUND(((q.ltp - q.prev_close) / q.prev_close) * 100.0, 2) AS chg_pct,
                       q.fetched_at
                FROM quotes q
                LEFT JOIN stocks s ON s.symbol = q.symbol
                WHERE q.ltp > 0 AND q.prev_close > 0
                ORDER BY chg_pct DESC
                LIMIT 8
                """
            ).fetchall()
            for sym, name, ltp, prev_c, chg, ts in mover_rows:
                top_gainers.append({
                    "symbol": sym, "name": name, "ltp": round(float(ltp), 2),
                    "prev_close": round(float(prev_c), 2), "change_pct": float(chg), "fetched_at": ts,
                })

            loser_rows = cur.execute(
                """
                SELECT q.symbol, COALESCE(s.name, q.symbol), q.ltp, q.prev_close,
                       ROUND(((q.ltp - q.prev_close) / q.prev_close) * 100.0, 2) AS chg_pct,
                       q.fetched_at
                FROM quotes q
                LEFT JOIN stocks s ON s.symbol = q.symbol
                WHERE q.ltp > 0 AND q.prev_close > 0
                ORDER BY chg_pct ASC
                LIMIT 6
                """
            ).fetchall()
            for sym, name, ltp, prev_c, chg, ts in loser_rows:
                top_losers.append({
                    "symbol": sym, "name": name, "ltp": round(float(ltp), 2),
                    "prev_close": round(float(prev_c), 2), "change_pct": float(chg), "fetched_at": ts,
                })

            # 3. Fresh Catalysts
            row = cur.execute("SELECT COUNT(*), MAX(created_at) FROM catalyst_events").fetchone()
            if row:
                data_health["catalyst_count"] = int(row[0] or 0)
                data_health["latest_catalyst_at"] = row[1]

            cat_rows = cur.execute(
                """
                SELECT symbol, company_name, title, category, tier, total_score, announced_at
                FROM catalyst_events
                ORDER BY created_at DESC, total_score DESC
                LIMIT 8
                """
            ).fetchall()
            for sym, cname, title, cat, tier, score, ann in cat_rows:
                fresh_catalysts.append({
                    "symbol": sym, "company_name": cname, "title": title,
                    "category": cat, "tier": tier, "total_score": score, "announced_at": ann,
                })

            # 4. Verdict Changes (latest signal_snapshot vs previous snapshot per symbol)
            snap_rows = cur.execute(
                """
                WITH ranked AS (
                    SELECT symbol, as_of_date, verdict, confidence_pct, price, chart_pattern,
                           ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY as_of_date DESC, recorded_at DESC) AS rn
                    FROM signal_snapshots
                    WHERE verdict IS NOT NULL AND TRIM(verdict) != ''
                )
                SELECT cur.symbol, cur.verdict, prev.verdict, cur.confidence_pct, prev.confidence_pct,
                       cur.price, cur.as_of_date, cur.chart_pattern
                FROM ranked cur
                INNER JOIN ranked prev ON cur.symbol = prev.symbol AND cur.rn = 1 AND prev.rn = 2
                WHERE UPPER(cur.verdict) != UPPER(prev.verdict)
                ORDER BY cur.as_of_date DESC, cur.confidence_pct DESC
                LIMIT 12
                """
            ).fetchall()
            for sym, new_v, old_v, new_c, old_c, px, dt, pat in snap_rows:
                verdict_changes.append({
                    "symbol": sym,
                    "old_verdict": old_v,
                    "new_verdict": new_v,
                    "confidence_pct": new_c,
                    "prev_confidence_pct": old_c,
                    "price": round(float(px), 2) if px else None,
                    "as_of_date": dt,
                    "chart_pattern": pat,
                })
    except Exception:
        pass

    # 5. Market Pulse (instant read from sector_cycles_cache.json, never blocks on network)
    market_pulse: Dict[str, Any] = {}
    try:
        candidate_paths = [
            os.path.join(os.path.dirname(os.path.abspath(cache_mgr.db_path)), "sector_cycles_cache.json"),
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "storage", "sector_cycles_cache.json"),
        ]
        sc_cache_path = next((p for p in candidate_paths if os.path.exists(p)), None)
        if sc_cache_path:
            with open(sc_cache_path, "r", encoding="utf-8") as fh:
                sc = json.load(fh)
            mi = sc.get("market_indices") or {}
            sec_list = mi.get("sector_indices") or []
            sorted_by_pct = sorted(
                [x for x in sec_list if x.get("day_change_pct") is not None],
                key=lambda x: float(x["day_change_pct"]),
                reverse=True,
            )
            market_pulse = {
                "nifty_50": mi.get("nifty_50"),
                "sensex": mi.get("sensex"),
                "bank_nifty": mi.get("bank_nifty"),
                "net_derived_nifty_pts": mi.get("net_derived_nifty_pts"),
                "advancing_sectors": mi.get("advancing_sectors", 0),
                "declining_sectors": mi.get("declining_sectors", 0),
                "top_sectors": sorted_by_pct[:3],
                "bottom_sectors": sorted_by_pct[-3:] if len(sorted_by_pct) >= 3 else [],
                "sector_indices": sorted_by_pct,
            }
    except Exception:
        pass

    verdict_breakdown: Dict[str, int] = {"buy": 0, "accumulate": 0, "hold": 0, "sell": 0, "total": 0}
    top_conviction_picks: List[Dict[str, Any]] = []
    market_bulletin: Optional[str] = None
    try:
        raw_bul = cache_mgr.get_latest_market_bulletin()
        if isinstance(raw_bul, dict):
            summary = str(raw_bul.get("macro_summary") or "").strip()
            sent = str(raw_bul.get("sentiment_label") or "").strip()
            market_bulletin = f"[{sent}] {summary}" if (sent and summary) else (summary or None)
        elif isinstance(raw_bul, str) and raw_bul.strip():
            market_bulletin = raw_bul.strip()
    except Exception:
        market_bulletin = None

    try:
        with cache_mgr._get_connection() as conn:
            cur = conn.cursor()
            # 6. Latest verdict distribution & top conviction BUY/ACCUMULATE setups
            latest_rows = cur.execute(
                """
                WITH latest AS (
                    SELECT s.symbol, s.verdict, s.confidence_pct, s.price, s.as_of_date, s.chart_pattern,
                           ROW_NUMBER() OVER (PARTITION BY s.symbol ORDER BY s.as_of_date DESC, s.id DESC) AS rn
                    FROM signal_snapshots s
                    INNER JOIN stocks st ON st.symbol = s.symbol AND st.active = 1
                )
                SELECT symbol, verdict, confidence_pct, price, as_of_date, chart_pattern
                FROM latest
                WHERE rn = 1
                ORDER BY confidence_pct DESC
                """
            ).fetchall()
            for sym, verd, conf, px, dt, pat in latest_rows:
                v_up = str(verd or "").upper()
                verdict_breakdown["total"] += 1
                if "BUY" in v_up:
                    verdict_breakdown["buy"] += 1
                elif "ACCUMULATE" in v_up:
                    verdict_breakdown["accumulate"] += 1
                elif "SELL" in v_up or "AVOID" in v_up:
                    verdict_breakdown["sell"] += 1
                else:
                    verdict_breakdown["hold"] += 1

                if ("BUY" in v_up or "ACCUMULATE" in v_up) and len(top_conviction_picks) < 6:
                    top_conviction_picks.append({
                        "symbol": sym,
                        "verdict": verd,
                        "confidence_pct": round(float(conf), 1) if conf is not None else None,
                        "price": round(float(px), 2) if px is not None else None,
                        "as_of_date": dt,
                        "chart_pattern": pat,
                    })
    except Exception:
        pass

    result = {
        "generated_at": datetime.now().isoformat(),
        "data_health": data_health,
        "market_pulse": market_pulse,
        "market_bulletin": market_bulletin,
        "verdict_breakdown": verdict_breakdown,
        "top_conviction_picks": top_conviction_picks,
        "fresh_catalysts": fresh_catalysts,
        "verdict_changes": verdict_changes,
        "top_gainers": top_gainers,
        "top_losers": top_losers,
    }
    with _stocks_lock:
        _cc_cache["ts"] = time.monotonic()
        _cc_cache["data"] = result
    return result
