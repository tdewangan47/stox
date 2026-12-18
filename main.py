"""
Main Entrypoint for NSE Multi-Agent RAG & Stock Prediction System.
Features real-time progress bar, live ETA telemetry, persistent SQLite task queueing,
and high-speed single-LLM synthesis per stock.
"""

import json
import sys
import os
import signal
import time
import argparse
from datetime import datetime

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

if sys.stdout is None or sys.stderr is None:
    _log_dir = os.path.join(PROJECT_ROOT, "storage")
    os.makedirs(_log_dir, exist_ok=True)
    _log_fp = open(os.path.join(_log_dir, "analysis.log"), "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = _log_fp
    if sys.stderr is None:
        sys.stderr = _log_fp

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Thread-safe null-safe stream wrapper — prevents "lost sys.stderr" crashes
# when parallel worker threads try to print after the main thread has exited
# or when Python is running without an attached terminal (e.g. nohup / service).
class _SafeStream:
    """Wraps sys.stdout/stderr so writes never raise, even if the underlying
    stream is closed or None (common in detached/parallel contexts on Windows)."""
    def __init__(self, stream, encoding="utf-8"):
        self._stream = stream
        self.encoding = encoding
        self.errors = "replace"
    def write(self, s):
        try:
            if self._stream and not getattr(self._stream, "closed", False):
                self._stream.write(s)
        except Exception:
            pass
    def flush(self):
        try:
            if self._stream and not getattr(self._stream, "closed", False):
                self._stream.flush()
        except Exception:
            pass
    def fileno(self):
        try:
            return self._stream.fileno()
        except Exception:
            return -1
    def isatty(self):
        try:
            return self._stream.isatty()
        except Exception:
            return False

if sys.stdout is None or getattr(sys.stdout, "closed", False):
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None or getattr(sys.stderr, "closed", False):
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

sys.stdout = _SafeStream(sys.stdout)
sys.stderr = _SafeStream(sys.stderr)

from config import (
    SYMBOLS_PARQUET_PATH,
    ENGINE_LABEL,
    VERBOSE_LOGGING,
    MAX_PARALLEL_WORKERS,
    MAX_SYMBOL_WORKERS,
    WORKER_RECYCLE_AFTER,
    SYMBOL_TIMEOUT_SECONDS,
)
from storage.symbol_store import get_symbol_store
from storage.queue_manager import QueueManager
from storage.cache_manager import CacheManager
from agents.macro_sentinel import BackgroundMacroSentinel
from graph import MultiAgentWorkflow
from tools.nse_universe import ensure_nse_universe
from tools.worker_pool import RecycledProcessPool

_WORKER_WORKFLOW = None


def _analyze_symbol_in_worker(task: dict) -> dict:
    """Worker-process entrypoint: reuses one MultiAgentWorkflow per recycled process.
    Redirects verbose agent stdout to the daily run log file so the main console stays minimal.
    """
    global _WORKER_WORKFLOW
    log_path = task.get("_log_path")
    orig_stdout = sys.stdout
    log_fh = None
    try:
        if log_path:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            log_fh = open(log_path, "a", encoding="utf-8", errors="replace")
            sys.stdout = log_fh
        if _WORKER_WORKFLOW is None:
            _WORKER_WORKFLOW = MultiAgentWorkflow()

        symbol = task.get("symbol", "")
        company_name = task.get("name", "")
        sector = task.get("sector", "")
        force_refresh = bool(task.get("force_refresh", False))

        res = _WORKER_WORKFLOW.run_analysis(symbol, company_name, sector, force_refresh=force_refresh)
    finally:
        sys.stdout = orig_stdout
        if log_fh is not None:
            try:
                log_fh.close()
            except Exception:
                pass

    signal_data = res.get("structured_signal", {}) if isinstance(res, dict) else {}
    return {
        "verdict": signal_data.get("action_verdict", "HOLD"),
        "confidence": signal_data.get("confidence_rating", "MEDIUM"),
        "target": signal_data.get("when_to_sell_target", "N/A"),
        "sl": signal_data.get("stop_loss", "N/A"),
        "pattern": signal_data.get("chart_patterns", ""),
        "events": signal_data.get("upcoming_events_note", ""),
    }

def safe_print(*args, **kwargs):
    try:
        print(*args, **kwargs)
        if hasattr(sys.stdout, "flush"):
            sys.stdout.flush()
    except Exception:
        pass

def load_symbols(universe: str = "catalog", active_only: bool = True):
    return get_symbol_store().list_symbols(universe=universe, active_only=active_only)

def render_progress_bar(current: int, total: int, items_this_run: int, elapsed_this_run: float):
    """Renders an intuitive visual progress bar with percentage and accurate ETA."""
    pct = min(100, max(0, int((current / max(1, total)) * 100)))
    bar_length = 25
    filled_length = min(bar_length, max(0, int(bar_length * current // max(1, total))))
    bar = '█' * filled_length + '░' * (bar_length - filled_length)
    
    if items_this_run > 0:
        avg_time_per_item = elapsed_this_run / items_this_run
        remaining_items = max(0, total - current)
        eta_seconds = max(0, int(avg_time_per_item * remaining_items))
        if eta_seconds < 120:
            eta_str = f"ETA: ~{eta_seconds}s remaining"
        else:
            eta_str = f"ETA: ~{eta_seconds // 60}m {eta_seconds % 60}s remaining"
    else:
        eta_str = "ETA: calculating..."
    
    return f"Progress: [{bar}] {pct}% ({current}/{total}) | Elapsed: {int(elapsed_this_run)}s | {eta_str}"

def build_quick_picks_section(symbols_list: list, results_dict: dict, cache_mgr) -> str:
    """
    Builds a compact 'Today's Quick Picks' section — HIGH-confidence BUY/ACCUMULATE
    stocks ranked by Reward:Risk ratio. Designed to be scannable in under 30 seconds
    on days when you don't have time to read the full report.
    """
    picks = []

    for item in symbols_list:
        sym   = item.get("symbol", "").upper()
        cname = item.get("name", "")
        sec   = item.get("sector", "")

        # Resolve synthesis result (same cascade as main report)
        synth_res = None
        if sym in results_dict:
            synth_res = results_dict[sym]["result"]
        if not synth_res:
            synth_res = cache_mgr.get_latest_agent_output(sym, "Master Prediction Synthesizer Agent", max_age_hours=168)
        if not synth_res:
            synth_res = cache_mgr.get_latest_agent_output(sym, "Master Prediction Synthesizer Agent", max_age_hours=None)
        if not synth_res:
            continue

        sig      = synth_res.get("structured_signal", {})
        verdict  = str(sig.get("action_verdict", "HOLD")).upper()
        conf_raw = str(sig.get("confidence_rating", "")).upper()
        entry    = sig.get("when_to_buy_entry", "N/A")
        target   = sig.get("when_to_sell_target", "N/A")
        sl       = sig.get("stop_loss", "N/A")
        pattern  = sig.get("chart_patterns", "")
        horizon  = sig.get("holding_horizon", "")
        lp       = synth_res.get("last_price", "N/A")

        # Only HIGH-confidence BUY or ACCUMULATE
        if verdict not in ("BUY", "ACCUMULATE", "STRONG BUY"):
            continue
        if "HIGH" not in conf_raw:
            continue

        # Compute Reward:Risk ratio for ranking
        rr = 0.0
        upside = "N/A"
        try:
            _lp  = float(lp)
            _sl  = float(str(sl).replace("Rs.", "").replace(",", "").strip())
            _tgt = float(str(target).split("-")[0].replace("Rs.", "").replace(",", "").strip())

            # Directional sanity: skip stocks with inverted stop loss
            if _sl >= _lp:   # stop loss must be BELOW price for BUY
                continue
            if _tgt <= _lp:  # target must be ABOVE price for BUY
                continue

            risk   = _lp - _sl          # always positive after guard above
            reward = _tgt - _lp
            risk_pct = risk / _lp
            reward_pct = reward / _lp

            # Hardened Quick Picks Risk Management (ATR-adaptive swing stop range):
            if risk_pct < 0.014 or risk_pct > 0.125:
                continue
            # 2. Reject insufficient upside (< 3.5%)
            if reward_pct < 0.035:
                continue

            rr     = round(reward / risk, 2)
            # 3. Enforce verified minimum 1:1.8 Reward:Risk ratio
            if rr < 1.8:
                continue

            upside = f"+{round(reward_pct * 100, 1)}%"

            # Cap absurd R:R — indicates bad data
            if rr > 10.0:
                continue
        except Exception:
            continue

        # Check institutional flow if available
        flow_str = "Neutral"
        tech_out = None
        if sym in results_dict and "technical" in results_dict[sym]["result"].get("agent_outputs", {}):
            tech_out = results_dict[sym]["result"]["agent_outputs"]["technical"]
        elif cache_mgr:
            tech_out = cache_mgr.get_latest_agent_output(sym, "Technical Analysis Agent", max_age_hours=168)

        if tech_out and "raw_indicators" in tech_out:
            ud_val = tech_out["raw_indicators"].get("up_down_vol_ratio")
            if ud_val is not None:
                try:
                    ud_f = float(ud_val)
                    if ud_f >= 1.25:
                        flow_str = f"Accumulation ({ud_f:.1f}x)"
                    elif ud_f <= 0.75:
                        flow_str = f"Distribution ({ud_f:.1f}x)"
                except Exception:
                    pass

        picks.append({
            "sym":     sym,
            "cname":   cname,
            "sec":     sec,
            "verdict": verdict,
            "entry":   entry,
            "target":  target,
            "sl":      sl,
            "lp":      lp,
            "upside":  upside,
            "rr":      rr,
            "flow":    flow_str,
            "pattern": pattern,
            "horizon": horizon,
        })

    # Rank by Reward:Risk descending, cap at top 7
    picks.sort(key=lambda x: x["rr"], reverse=True)
    top_picks = picks[:7]

    if not top_picks:
        return "\n## ⚡ Today's Quick Picks\n> No HIGH-confidence BUY signals found in this run.\n\n---\n"

    lines = []
    lines.append("\n## ⚡ Today's Quick Picks")
    lines.append("> **For busy days** — HIGH-confidence BUY signals only, ranked by Reward:Risk ratio.")
    lines.append("> Entry, target and stop-loss are all you need. No need to read individual stock sections.\n")
    lines.append("| # | Symbol | Company | Sector | Last Price | Entry Range | Target | Stop Loss | Upside | R:R | Inst. Flow | Pattern |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")

    for i, p in enumerate(top_picks, 1):
        rr_disp = f"{p['rr']:.1f}x" if p["rr"] else "N/A"
        lines.append(
            f"| {i} | **{p['sym']}** | {p['cname']} | {p['sec']} "
            f"| Rs. {p['lp']} | {p['entry']} | {p['target']} "
            f"| {p['sl']} | {p['upside']} | {rr_disp} | {p['flow']} | {p['pattern']} |"
        )

    lines.append("")
    lines.append("> [!TIP]")
    lines.append("> **How to use**: Place limit orders at the lower end of the Entry Range. Stop loss is non-negotiable.")
    lines.append("> Stocks are sorted best Reward:Risk first — if you can only act on 1–2, start from the top.\n")
    lines.append("---\n")

    return "\n".join(lines)


def build_pre_breakout_section(symbols_list: list, cache_mgr, tech_engine) -> str:
    """
    Builds a markdown section listing stocks currently forming bullish patterns
    (pre-breakout or fresh at pivot) with buy-above trigger, entry timing, and 4-week projection.
    """
    try:
        from tools.pattern_engine import compute_pattern_projection
        target_syms = {str(s.get("symbol") or "").upper().strip() for s in symbols_list if s.get("symbol")}
        if not target_syms:
            return ""
        quotes = cache_mgr.get_all_quotes()
        bulk_outputs = cache_mgr.get_latest_agent_outputs_bulk()
        picks = []
        for s in symbols_list:
            sym = str(s.get("symbol") or "").upper().strip()
            if not sym:
                continue
            df = tech_engine.rag_engine._load_cached_df(sym).tail(120).reset_index(drop=True)
            if df.empty or len(df) < 20:
                continue
            df_calc = tech_engine._compute_indicators(df)
            pats = tech_engine.detect_chart_patterns(df_calc)
            if not pats:
                continue
            last_price = float((quotes.get(sym) or {}).get("ltp") or df_calc["CLOSE_PRICE"].iloc[-1])
            tech_ind = ((bulk_outputs.get(sym, {}).get("Technical Analysis Agent") or {}).get("output") or {}).get("raw_indicators") or {}
            best = None
            for p in pats:
                if "bullish" not in str(p.get("direction", "")).lower():
                    continue
                proj = compute_pattern_projection(
                    p,
                    curr_close=last_price,
                    atr_14=float(df_calc["ATR_14"].iloc[-1]) if "ATR_14" in df_calc and df_calc["ATR_14"].notna().iloc[-1] else None,
                    rsi_14=float(df_calc["RSI_14"].iloc[-1]) if "RSI_14" in df_calc and df_calc["RSI_14"].notna().iloc[-1] else None,
                    ud_ratio=tech_ind.get("up_down_vol_ratio"),
                    symbol=sym,
                )
                if proj["setup_stage"] in ("IMMINENT_BREAKOUT", "FORMING_PRE_BREAKOUT", "FRESH_BREAKOUT") and not proj["is_late_entry"]:
                    best = (p, proj)
                    break
            if best:
                p, proj = best
                picks.append({
                    "sym": sym,
                    "ltp": round(last_price, 2),
                    "pattern": p.get("name", "Bullish Setup"),
                    "stage": proj["setup_stage"],
                    "window": proj["entry_window"],
                    "trigger": proj["breakout_trigger"],
                    "w4": proj["week4_target"],
                    "upside": proj["week4_upside_pct"],
                    "sl": proj["projected_stop_loss"],
                    "readiness": proj["readiness_score"],
                    "summary": proj["projection_summary"],
                })
        if not picks:
            return "\n## 🚀 Pre-Breakout Bullish Radar (4-Week Projections)\n> No unextended pre-breakout setups detected right now.\n\n---\n"
        picks.sort(key=lambda x: (x["stage"] == "IMMINENT_BREAKOUT", x["readiness"], x["upside"]), reverse=True)
        lines = [
            "\n## 🚀 Pre-Breakout Bullish Radar (4-Week Projections)",
            "> Stocks **forming** bullish patterns *before* breakout (extended/late entries excluded).",
            "",
            "| # | Symbol | LTP | Forming Pattern | Timing | Close Above | 4W Target | Stop Loss | Projection |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for i, item in enumerate(picks[:15], 1):
            lines.append(
                f"| {i} | **{item['sym']}** | Rs. {item['ltp']:.2f} | {item['pattern']} | {item['window']} "
                f"| Rs. {item['trigger']:.2f} | Rs. {item['w4']:.2f} (+{item['upside']:.1f}%) | Rs. {item['sl']:.2f} | {item['summary']} |"
            )
        lines.append("\n---\n")
        return "\n".join(lines)
    except Exception:
        return ""


def parse_args():
    parser = argparse.ArgumentParser(description="NSE Multi-Agent RAG & Stock Prediction System")
    parser.add_argument("--force", "-f", action="store_true", help="Force fresh re-analysis of symbols (resets queue and cache)")
    parser.add_argument("--reset", action="store_true", help="Reset persistent queue status to pending and exit")
    parser.add_argument("--symbol", "-s", type=str, default="", help="Comma-separated stock symbol(s) to analyze (e.g. RELIANCE,TCS)")
    parser.add_argument("--all-nse", action="store_true", help="Analyze Nifty 100 / All NSE universe from Parquet")
    parser.add_argument("--catalog", action="store_true", help="Analyze all 2,400+ NSE catalog stocks from Parquet")
    parser.add_argument("--midcap-250", action="store_true", help="Analyze Midcap universe from Parquet")
    parser.add_argument("--symbols-file", type=str, default="", help="Path to custom symbols JSON file")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of symbols to analyze from the list")
    parser.add_argument("--fast", action="store_true", help=argparse.SUPPRESS)  # legacy no-op: the engine is always rule-based
    return parser.parse_args()

def main():
    args = parse_args()

    print("=" * 80)
    print("  📈 NSE MULTI-AGENT RAG & STOCK PREDICTION SYSTEM")
    print(f"  Engine: {ENGINE_LABEL}")
    print(
        f"  Execution Mode: Recycled Process Pool "
        f"({MAX_SYMBOL_WORKERS} workers, recycle every {WORKER_RECYCLE_AFTER}, {SYMBOL_TIMEOUT_SECONDS}s timeout)"
    )
    print(f"  Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 80)

    # Determine which symbol universe to load from Parquet (`storage/symbols.parquet`)
    if args.catalog:
        print("🌐 Mode: Full NSE Catalog Analysis (storage/symbols.parquet)")
        universe = "catalog"
        is_all_nse_run = True
    elif args.midcap_250:
        print("🏛️ Mode: Midcap Universe Analysis (Parquet)")
        universe = "midcap250"
        is_all_nse_run = False
    elif args.all_nse:
        print("🌐 Mode: All NSE / Nifty 100 Universe Analysis (Parquet)")
        universe = "all_nse"
        is_all_nse_run = True
    else:
        universe = "catalog"
        is_all_nse_run = True
        print("📋 Mode: Active DB Stocks (SQLite 'stocks' table, active=1)")

    symbols_list = load_symbols(universe=universe, active_only=True)
    if not symbols_list:
        print(f"No active stock symbols found in database for universe '{universe}'.")
        return

    # Filter target symbols if specified
    if args.symbol:
        target_syms = {s.strip().upper() for s in args.symbol.split(",") if s.strip()}
        symbols_list = [s for s in symbols_list if s.get("symbol", "").upper() in target_syms]
        if not symbols_list:
            # Also check all DB stocks (including disabled) when explicitly requested via --symbol
            all_cat = load_symbols(universe="catalog", active_only=False)
            symbols_list = [s for s in all_cat if s.get("symbol", "").upper() in target_syms]
        if not symbols_list:
            print(f"Error: Specified symbol(s) '{args.symbol}' not found in database.")
            return
        print(f"🎯 Filtered Targets ({len(symbols_list)}): {[s.get('symbol') for s in symbols_list]}")

    # Optional limit (e.g. analyze top N)
    if args.limit and args.limit > 0:
        symbols_list = symbols_list[:args.limit]
        print(f"⏱️ Limit Applied: Analyzing first {len(symbols_list)} symbol(s)")

    if args.reset:
        queue_mgr = QueueManager()
        queue_mgr.reset_queue(symbols_list)
        print(f"✅ Reset queue to 'pending' for {len(symbols_list)} symbol(s). Exiting.")
        return

    # Start Background Market Sentinel Thread (Common Macro Monitor)
    sentinel = BackgroundMacroSentinel()
    sentinel.start()

    pool_ref = None

    def graceful_exit(signum=None, frame=None):
        print("\n\n🛑 Process interrupted by user (Ctrl+C). Cleaning up workers & threads...")
        try:
            sentinel.stop()
        except Exception:
            pass
        if pool_ref:
            try:
                pool_ref.shutdown()
            except Exception:
                pass
        print("👋 Execution terminated cleanly.")
        sys.exit(0)

    # Register signal handlers for graceful interrupt
    try:
        signal.signal(signal.SIGINT, graceful_exit)
        signal.signal(signal.SIGTERM, graceful_exit)
    except Exception:
        pass

    try:
        # Initialize Persistent SQLite Queue Manager
        queue_mgr = QueueManager()
        cache_mgr = CacheManager()

        # Check existing queue status to determine whether to reset or resume
        q_status = queue_mgr.get_queue_status()
        pending_count = q_status.get('pending', 0)
        in_progress_count = q_status.get('in_progress', 0)

        if args.force or args.symbol:
            safe_print(f"⚡ Initializing fresh queue for {len(symbols_list)} target symbol(s)...")
            queue_mgr.reset_queue(symbols_list)
        elif pending_count == 0 and in_progress_count == 0:
            safe_print("🔄 Previous batch completed 100%. Initializing fresh queue for all target symbols...")
            queue_mgr.reset_queue(symbols_list)
        else:
            safe_print(f"⏯️ Resuming previous interrupted run ({pending_count} pending items remaining)...")
            queue_mgr.enqueue_symbols(symbols_list, force=False)
        
        q_status = queue_mgr.get_queue_status()
        total_symbols = len(symbols_list)
        completed_already = q_status.get('completed', 0)
        pending_count = q_status.get('pending', 0)

        print(f"\n📦 QUEUE STATUS: {q_status.get('engine')}")
        mode_label = "FORCE RE-ANALYSIS (--force)" if args.force else "INCREMENTAL (pending only)"
        print(f"   • Run Mode: {mode_label}")
        print(f"   • 🎯 Picked for this analysis: {pending_count} / {total_symbols} symbols (Already completed/skipped: {completed_already})")
        if pending_count == 0:
            print(f"   • ℹ️ 0 symbols picked — all {total_symbols} symbols are already completed. Run with --force to re-analyze all.")
        print()

        reports_dir = os.path.join(PROJECT_ROOT, "reports")
        os.makedirs(reports_dir, exist_ok=True)

        # Daily report management: if second (or subsequent) analysis of the day,
        # reuse and update today's existing file instead of creating a new report md file.
        report_base_name = "NSE_All_Stocks_Predictions" if is_all_nse_run else "NSE_Stock_Predictions"
        today_str = datetime.now().strftime('%Y%m%d')
        today_prefix = f"{report_base_name}_{today_str}"
        today_files = sorted([
            f for f in os.listdir(reports_dir)
            if f.startswith(today_prefix) and f.endswith(".md") and not f.endswith("_latest.md")
        ])

        if today_files:
            is_second_run_of_day = True
            report_filepath = os.path.join(reports_dir, today_files[-1])
            safe_print(f"📄 [Report Engine] Existing report for today found ({today_files[-1]}). Reusing and updating existing file (no new file created).")
        else:
            is_second_run_of_day = False
            timestamp_str = datetime.now().strftime('%Y%m%d_%H%M%S')
            report_filepath = os.path.join(reports_dir, f"{report_base_name}_{timestamp_str}.md")
            safe_print(f"📄 [Report Engine] First run of day. Creating daily report: {os.path.basename(report_filepath)}")

        latest_report_filepath = os.path.join(reports_dir, f"{report_base_name}_latest.md")

        report_markdown = []
        report_title = "NSE Complete Market Universe Stock Analysis Report" if is_all_nse_run else "NSE Multi-Agent Stock Analysis & Prediction Report"
        report_markdown.append(f"# {report_title}")
        report_markdown.append(f"**Generated At**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  ")
        report_markdown.append(f"**Engine**: {ENGINE_LABEL}  ")
        report_markdown.append(f"**Scope**: {'All NSE Equities (symbols_nse_all.json)' if is_all_nse_run else 'Curated Watchlist (symbols.json)'}  ")
        report_markdown.append(f"**Total Symbols**: {total_symbols}\n")
        report_markdown.append("---")

        results_dict = {}
        completed_counter = completed_already
        items_this_run = 0
        ok_count = 0
        timeout_count = 0
        error_count = 0
        pipeline_start_time = time.time()

        logs_dir = os.path.join(PROJECT_ROOT, "logs")
        os.makedirs(logs_dir, exist_ok=True)
        run_log_path = os.path.join(logs_dir, f"analysis_run_{today_str}.log")
        safe_print(f"📝 Detailed logs: {run_log_path}")

        def _write_run_log(line: str) -> None:
            try:
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                with open(run_log_path, "a", encoding="utf-8", errors="replace") as lf:
                    lf.write(f"[{ts}] {line}\n")
            except Exception:
                pass

        def _render_console_bar(action_label: str, symbol: str) -> None:
            import shutil
            term_cols = max(60, shutil.get_terminal_size((100, 24)).columns - 1)
            pct = min(100, max(0, int((completed_counter / max(1, total_symbols)) * 100)))
            bar_len = 16 if term_cols >= 95 else 10
            filled = min(bar_len, max(0, int(bar_len * completed_counter // max(1, total_symbols))))
            bar = "█" * filled + "░" * (bar_len - filled)
            elapsed_total = time.time() - pipeline_start_time
            if items_this_run > 0:
                rem = max(0, total_symbols - completed_counter)
                eta_s = max(0, int((elapsed_total / items_this_run) * rem))
                eta_str = f"{eta_s}s" if eta_s < 120 else f"{eta_s // 60}m{eta_s % 60:02d}s"
            else:
                eta_str = "..."
            body = (
                f"[{bar}] {pct:3d}% ({completed_counter}/{total_symbols}) | "
                f"{action_label:<10} {symbol:<10} | "
                f"OK:{ok_count} TO:{timeout_count} ERR:{error_count} | ETA:{eta_str}"
            )
            if len(body) > term_cols:
                body = body[:term_cols]
            line = "\r" + body.ljust(term_cols)
            try:
                sys.stdout.write(line)
                sys.stdout.flush()
            except Exception:
                pass

        def on_task_start(task):
            symbol = task.get("symbol", "")
            company_name = task.get("name", "")
            _write_run_log(f"STARTED  {symbol:<12} ({company_name})")
            _render_console_bar("Analyzing", symbol)

        def on_task_complete(task, summary, elapsed):
            nonlocal completed_counter, items_this_run, ok_count
            symbol = task.get("symbol", "")
            task_id = task.get("_task_id")
            queue_mgr.mark_completed(symbol, task_id)

            completed_counter += 1
            items_this_run += 1
            ok_count += 1

            summary = summary or {}
            verdict = summary.get("verdict", "HOLD")
            target = summary.get("target", "N/A")
            sl = summary.get("sl", "N/A")
            pattern_str = summary.get("pattern", "")
            events_str = summary.get("events", "")

            _write_run_log(
                f"DONE     [{completed_counter}/{total_symbols}] {symbol:<12} | "
                f"VERDICT: {verdict:<10} | Target: {target:<12} | SL: {sl:<10} | ({elapsed:.2f}s)"
            )
            if pattern_str:
                _write_run_log(f"         Pattern: {pattern_str}")
            if events_str:
                _write_run_log(f"         Catalyst: {events_str}")
            _render_console_bar(f"Done:{verdict[:5]}", symbol)

        def on_task_timeout(task, elapsed):
            nonlocal completed_counter, items_this_run, timeout_count
            symbol = task.get("symbol", "")
            task_id = task.get("_task_id")
            queue_mgr.mark_failed(symbol, task_id)
            try:
                from tools.daily_analysis_logger import log_stock_analysis
                log_stock_analysis(
                    symbol=symbol,
                    company_name=task.get("name", ""),
                    sector=task.get("sector", ""),
                    elapsed_seconds=elapsed,
                    status="TIMEOUT",
                    error=f"Exceeded {SYMBOL_TIMEOUT_SECONDS}s wall-clock timeout",
                )
            except Exception:
                pass
            completed_counter += 1
            items_this_run += 1
            timeout_count += 1
            _write_run_log(f"TIMEOUT  [{completed_counter}/{total_symbols}] {symbol:<12} exceeded {SYMBOL_TIMEOUT_SECONDS}s ({elapsed:.1f}s)")
            _render_console_bar("Timeout", symbol)

        def on_task_error(task, err, elapsed):
            nonlocal completed_counter, items_this_run, error_count
            symbol = task.get("symbol", "")
            task_id = task.get("_task_id")
            queue_mgr.mark_failed(symbol, task_id)
            completed_counter += 1
            items_this_run += 1
            error_count += 1
            _write_run_log(f"ERROR    [{completed_counter}/{total_symbols}] {symbol:<12} ({elapsed:.1f}s): {err}")
            _render_console_bar("Error", symbol)

        # Process each stock separately (dequeue -> fetch & analyze -> mark completed one by one)
        target_filter = [s["symbol"] for s in symbols_list] if args.symbol else None
        processed_any = False
        if MAX_SYMBOL_WORKERS <= 1:
            while True:
                task = queue_mgr.dequeue_symbol(symbols_filter=target_filter)
                if not task:
                    break
                processed_any = True
                task["force_refresh"] = bool(args.force)
                task["_log_path"] = run_log_path
                on_task_start(task)
                t0 = time.time()
                try:
                    summary = _analyze_symbol_in_worker(task)
                    on_task_complete(task, summary, time.time() - t0)
                except Exception as exc:
                    on_task_error(task, exc, time.time() - t0)
            if processed_any:
                safe_print("")
        else:
            pending_tasks = queue_mgr.dequeue_all(symbols_filter=target_filter)
            for t in pending_tasks:
                t["force_refresh"] = bool(args.force)
                t["_log_path"] = run_log_path

            if pending_tasks:
                processed_any = True
                safe_print(f"⚡ Running {len(pending_tasks)} symbol(s) across {MAX_SYMBOL_WORKERS} workers...")
                pool_ref = RecycledProcessPool(
                    max_workers=MAX_SYMBOL_WORKERS,
                    recycle_after=WORKER_RECYCLE_AFTER,
                    task_timeout=SYMBOL_TIMEOUT_SECONDS,
                    worker_fn=_analyze_symbol_in_worker,
                )
                pool_ref.run(
                    pending_tasks,
                    on_start=on_task_start,
                    on_complete=on_task_complete,
                    on_timeout=on_task_timeout,
                    on_error=on_task_error,
                )
                pool_ref = None
                safe_print("")
        if not processed_any:
            print(f"\n✨ All {total_symbols} queued stock tasks are already completed!")

        # Always format and save full report from cache/Parquet
        safe_print("📋 Building final report sections (Quick Picks, Pre-Breakout, Fundamentals, Macro Shield)...")
        _t_rep = time.time()
        # --- Build Quick Picks section first (top of report, after header) ---
        quick_picks_md = build_quick_picks_section(symbols_list, results_dict, cache_mgr)
        report_markdown.append(quick_picks_md)
        safe_print(f"   ✓ Quick Picks ready ({time.time() - _t_rep:.1f}s)")

        # --- Build Pre-Breakout Bullish Radar section (forming patterns + 4W projections) ---
        _t_step = time.time()
        from tools.historical_data_tools import HistoricalDataEngine
        from tools.tech_tools import TechnicalAnalysisEngine
        _report_tech_engine = TechnicalAnalysisEngine(
            rag_engine=HistoricalDataEngine(cache_manager=cache_mgr),
            cache_manager=cache_mgr,
        )
        pre_breakout_md = build_pre_breakout_section(symbols_list, cache_mgr, _report_tech_engine)
        if pre_breakout_md:
            report_markdown.append(pre_breakout_md)
        safe_print(f"   ✓ Pre-Breakout Radar ready ({time.time() - _t_step:.1f}s)")

        # --- Build Top 10 Fundamental Picks section ---
        _t_step = time.time()
        from tools.fundamental_picks import build_fundamental_picks_section
        fundamental_picks_md = build_fundamental_picks_section(symbols_list, results_dict, cache_mgr)
        report_markdown.append(fundamental_picks_md)
        safe_print(f"   ✓ Fundamental Picks ready ({time.time() - _t_step:.1f}s)")

        # --- Build Macro Risk Shield & Safeguarding Playbook section ---
        _t_step = time.time()
        try:
            from tools.macro_tools import GlobalMacroEngine, compute_macro_sentiment
            from tools.macro_risk_shield import build_macro_risk_shield, build_macro_risk_shield_markdown
            from tools.kite_portfolio import KitePortfolioEngine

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

            shield_data = build_macro_risk_shield(sentiment, holdings)
            shield_md = build_macro_risk_shield_markdown(shield_data)
            report_markdown.append(shield_md)
            safe_print(f"   ✓ Macro Risk Shield ready ({time.time() - _t_step:.1f}s)")
        except Exception as e:
            safe_print(f"⚠️ [Macro Risk Shield Notice] Could not build shield section: {e}")

        _t_step = time.time()
        safe_print(f"📝 Assembling full markdown report for {len(symbols_list)} symbols...")

        for item in symbols_list:
            sym = item.get("symbol", "").upper()
            c_name = item.get("name", "")
            sec = item.get("sector", "")
            
            # 1. First check if we just generated results in this run
            synth_res = None
            if sym in results_dict:
                synth_res = results_dict[sym]["result"]
            
            # 2. Check fresh cache (< 7 days)
            if not synth_res:
                synth_res = cache_mgr.get_latest_agent_output(sym, "Master Prediction Synthesizer Agent", max_age_hours=168)
            
            # 3. Fallback to any latest cached prediction so report is never empty
            if not synth_res:
                synth_res = cache_mgr.get_latest_agent_output(sym, "Master Prediction Synthesizer Agent", max_age_hours=None)

            if synth_res:
                report_text = synth_res.get("final_report", "No report text returned.")
                last_price = synth_res.get("last_price")
                if not last_price or last_price == "N/A":
                    candles = cache_mgr.get_cached_candles(sym, limit_days=1)
                    if candles:
                        last_price = round(float(candles[-1].get("CLOSE_PRICE", 0)), 2)
                    else:
                        last_price = "N/A"

                report_markdown.append(f"\n## {sym} - {c_name}")
                report_markdown.append(f"**Sector**: {sec}  | **Last Price**: Rs. {last_price}\n")
                report_markdown.append(report_text)
                report_markdown.append("\n---\n")
            else:
                report_markdown.append(f"\n## {sym} - {c_name}")
                report_markdown.append(f"**Sector**: {sec}  | **Status**: Analysis In Progress\n")
                report_markdown.append("*Analysis in queue or calculating prediction.*\n")
                report_markdown.append("\n---\n")

        full_report_content = "\n".join(report_markdown)
        with open(report_filepath, "w", encoding="utf-8") as f:
            f.write(full_report_content)
        with open(latest_report_filepath, "w", encoding="utf-8") as f:
            f.write(full_report_content)
        safe_print(f"   ✓ Markdown report written ({time.time() - _t_step:.1f}s)")

        # Generate multi-source news markdown reports in date-named folder (2 files: general and stock-specific)
        _t_step = time.time()
        safe_print("📰 Generating multi-source news reports...")
        try:
            from tools.news_tools import NewsSentimentEngine
            news_engine = NewsSentimentEngine(cache_manager=cache_mgr)
            news_res = news_engine.generate_both_reports(symbols=symbols_list)
            news_path = f"{news_res.get('general_market_news')} & {news_res.get('stock_specific_news')}"
            safe_print(f"   ✓ News reports written ({time.time() - _t_step:.1f}s)")
        except Exception as e:
            news_path = "N/A"
            print(f"⚠️ [News Report Notice] Could not generate news markdown reports: {e}")

        print("\n" + "═" * 80)
        print("🎉 REPORT GENERATION COMPLETE!")
        print(f"   • Total Pipeline Time: {int(time.time() - pipeline_start_time)} seconds")
        if is_second_run_of_day:
            print(f"   • Daily Report (Updated today's file, no new file created): {report_filepath}")
        else:
            print(f"   • Daily Report (First run of day, created): {report_filepath}")
        print(f"   • Latest Pointer: {latest_report_filepath}")
        print(f"   • Multi-Source News Reports: {news_path}")
        print("═" * 80 + "\n")
    except KeyboardInterrupt:
        graceful_exit()
    finally:
        sentinel.stop()

if __name__ == "__main__":
    main()
