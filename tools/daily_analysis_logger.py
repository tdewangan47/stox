"""
Daily per-stock analysis logger.

Creates one log file per calendar day at `logs/analysis_YYYY-MM-DD.log`
and appends a structured entry with full analysis information for every stock
as soon as it completes, fails, or times out.
"""

from __future__ import annotations

import os
import threading
from datetime import date, datetime
from typing import Any, Dict, Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAILY_LOGS_DIR = os.path.join(PROJECT_ROOT, "logs")

_LOG_LOCK = threading.Lock()


def get_daily_log_path(
    for_date: Optional[date] = None,
    log_dir: Optional[str] = None,
) -> str:
    """Returns the daily analysis log path: `logs/analysis_YYYY-MM-DD.log`."""
    target_dir = log_dir or DAILY_LOGS_DIR
    d = for_date or datetime.now().date()
    return os.path.join(target_dir, f"analysis_{d.strftime('%Y-%m-%d')}.log")


def _clean(val: Any, default: str = "N/A") -> str:
    if val is None:
        return default
    s = " ".join(str(val).split()).strip()
    return s if s else default


def log_stock_analysis(
    symbol: str,
    company_name: str = "",
    sector: str = "",
    result: Optional[Dict[str, Any]] = None,
    elapsed_seconds: Optional[float] = None,
    status: str = "COMPLETED",
    error: Optional[str] = None,
    log_dir: Optional[str] = None,
) -> str:
    """
    Appends a single stock's analysis summary to today's daily log file.
    Returns the path to the daily log file.
    """
    now = datetime.now()
    log_path = get_daily_log_path(for_date=now.date(), log_dir=log_dir)
    os.makedirs(os.path.dirname(log_path), exist_ok=True)

    sym_u = str(symbol or "").upper().strip() or "UNKNOWN"
    sig = (result or {}).get("structured_signal", {}) if isinstance(result, dict) else {}
    last_price = _clean((result or {}).get("last_price") if isinstance(result, dict) else None)
    verdict = _clean(sig.get("action_verdict"))
    confidence = _clean(sig.get("confidence_rating"))
    entry = _clean(sig.get("when_to_buy_entry"))
    target = _clean(sig.get("when_to_sell_target"))
    stop_loss = _clean(sig.get("stop_loss"))
    horizon = _clean(sig.get("holding_horizon"))
    pattern = _clean(sig.get("chart_patterns"), default="None")
    events = _clean(sig.get("upcoming_events_note"), default="None")
    elapsed_str = f"{elapsed_seconds:.2f}s" if elapsed_seconds is not None else "N/A"

    ts = now.strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"[{ts}] [{status.upper()}] {sym_u}"
        + (f" ({company_name})" if company_name else "")
        + (f" | Sector: {sector}" if sector else "")
        + f" | Elapsed: {elapsed_str}",
    ]
    if status.upper() == "COMPLETED":
        lines.append(
            f"    Price: {last_price} | Verdict: {verdict} ({confidence}) | "
            f"Entry: {entry} | Target: {target} | Stop Loss: {stop_loss} | Horizon: {horizon}"
        )
        lines.append(f"    Pattern: {pattern} | Events: {events}")
    else:
        lines.append(f"    Error: {_clean(error, default='Unknown error')}")

    entry_text = "\n".join(lines) + "\n"

    with _LOG_LOCK:
        is_new = not os.path.exists(log_path) or os.path.getsize(log_path) == 0
        with open(log_path, "a", encoding="utf-8") as f:
            if is_new:
                f.write("=" * 88 + "\n")
                f.write(f"STOX DAILY STOCK ANALYSIS LOG — {now.strftime('%Y-%m-%d')}\n")
                f.write("=" * 88 + "\n")
            f.write(entry_text)

    return log_path
