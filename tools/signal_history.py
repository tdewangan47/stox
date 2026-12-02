"""
Daily signal history: records what the system said about each stock every session and scores it against
what the price actually did afterwards (deterministic, rule-based; advisory only).

  * record_snapshot(...)   -> called after every analysis (graph.py); one row per (symbol, session date)
  * build_history(...)     -> per-stock timelines with outcome since the call (green / red / neutral)
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from tools.outcome_tracker import parse_price

BULLISH = ("BUY", "ACCUMULATE")
BEARISH = ("SELL", "REDUCE")


def _num(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        return None if f != f else f
    except (TypeError, ValueError):
        return parse_price(val)


def build_snapshot(symbol: str, synth_output: Dict[str, Any], as_of_date: Optional[str]) -> Optional[Dict[str, Any]]:
    """Flatten a synthesizer output into a signal_snapshots row (None when there is nothing usable)."""
    sig = (synth_output or {}).get("structured_signal") or {}
    if not as_of_date or not sig.get("action_verdict"):
        return None
    pb = sig.get("pre_breakout_projection") or {}
    pattern = sig.get("chart_patterns")
    if pattern in (None, "", "None"):
        pattern = None
    target = _num(pb.get("week4_target")) if pb else None
    stop = _num(pb.get("stop_loss")) if pb else None
    if target is None:
        target = parse_price(sig.get("when_to_sell_target"))
    if stop is None:
        stop = parse_price(sig.get("stop_loss"))
    return {
        "symbol": symbol,
        "as_of_date": str(as_of_date)[:10],
        "price": _num((synth_output or {}).get("last_price")),
        "verdict": sig.get("action_verdict"),
        "confidence_pct": _num(sig.get("confidence_percentage")),
        "long_term_verdict": sig.get("long_term_verdict"),
        "chart_pattern": pattern,
        "setup_stage": pb.get("setup_stage") if pb else None,
        "breakout_trigger": _num(pb.get("breakout_trigger")) if pb else None,
        "target": target,
        "stop": stop,
        "upside_pct": _num(pb.get("week4_upside_pct")) if pb else None,
        "readiness_score": _num(pb.get("readiness_score")) if pb else None,
        "projection_summary": pb.get("projection_summary") if pb else None,
    }


def record_snapshot(cache_manager, symbol: str, synth_output: Dict[str, Any], as_of_date: Optional[str]) -> bool:
    rec = build_snapshot(symbol, synth_output, as_of_date)
    if not rec:
        return False
    cache_manager.upsert_signal_snapshot(rec)
    return True


def _direction(verdict: Optional[str]) -> int:
    v = str(verdict or "").upper()
    if any(k in v for k in BULLISH):
        return 1
    if any(k in v for k in BEARISH):
        return -1
    return 0


def _category_match(entry: Dict[str, Any], category: str) -> bool:
    if category == "pre_breakout":
        return bool(entry.get("setup_stage"))
    if category == "buy":
        return _direction(entry.get("verdict")) == 1
    if category == "fundamental":
        lt = str(entry.get("long_term_verdict") or "").upper()
        return any(k in lt for k in ("BUY", "ACCUM", "WEALTH", "STRONG"))
    return True


def score_entry(entry: Dict[str, Any], candles: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Attach outcome fields to one snapshot using candles strictly after its session date."""
    d = entry["as_of_date"]
    base = entry.get("price")
    idx = next((i for i, c in enumerate(candles) if c["date"] == d), None)
    prev_close = candles[idx - 1]["close"] if idx not in (None, 0) else None
    day_close = candles[idx]["close"] if idx is not None else None
    if base is None and day_close:
        base = day_close
    day_change = round((day_close - prev_close) / prev_close * 100, 2) if day_close and prev_close else None

    after = [c for c in candles if c["date"] > d]
    entry["day_change_pct"] = day_change
    entry["sessions_since"] = len(after)
    entry["latest_close"] = candles[-1]["close"] if candles else None
    entry["return_since_pct"] = None
    entry["next_day_pct"] = None
    entry["outcome"] = "NO_DATA"
    entry["outcome_date"] = None
    if not base or not after:
        entry["outcome"] = "OPEN" if base else "NO_DATA"
        entry["result"] = "pending"
        return entry

    entry["next_day_pct"] = round((after[0]["close"] - base) / base * 100, 2)
    entry["return_since_pct"] = round((after[-1]["close"] - base) / base * 100, 2)

    target, stop = entry.get("target"), entry.get("stop")
    direction = _direction(entry.get("verdict"))
    outcome, outcome_date = "OPEN", None
    if direction == 1 and target and stop and target > base > stop:
        for c in after:
            if c["low"] is not None and c["low"] <= stop:       # stop wins when both touch in one candle
                outcome, outcome_date = "HIT_STOP", c["date"]
                break
            if c["high"] is not None and c["high"] >= target:
                outcome, outcome_date = "HIT_TARGET", c["date"]
                break
    entry["outcome"] = outcome
    entry["outcome_date"] = outcome_date

    ret = entry["return_since_pct"]
    if outcome == "HIT_TARGET":
        entry["result"] = "green"
    elif outcome == "HIT_STOP":
        entry["result"] = "red"
    elif direction == 0:
        entry["result"] = "neutral"
    elif ret == 0:
        entry["result"] = "neutral"
    else:
        entry["result"] = "green" if (ret > 0) == (direction == 1) else "red"
    return entry


def build_history(
    cache_manager,
    symbols_meta: Dict[str, Dict[str, Any]],
    days: int = 60,
    category: str = "all",
    symbol: Optional[str] = None,
) -> Dict[str, Any]:
    """Per-stock timelines (newest first) over the last `days` calendar days, scored against later candles."""
    days = max(1, min(int(days or 60), 365))
    cutoff = (datetime.now() - timedelta(days=days)).date().isoformat()
    syms = [symbol.upper().strip()] if symbol else None
    rows = cache_manager.get_signal_snapshots(since_date=cutoff, symbols=syms)
    if not rows:
        return {"stocks": [], "dates": [], "summary": {"calls": 0, "green": 0, "red": 0, "neutral": 0, "pending": 0}}

    candles = cache_manager.get_closes_since(
        (datetime.now() - timedelta(days=days + 7)).date().isoformat(), syms
    )

    by_symbol: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        if not _category_match(r, category):
            continue
        by_symbol.setdefault(r["symbol"], []).append(score_entry(dict(r), candles.get(r["symbol"], [])))

    summary = {"calls": 0, "green": 0, "red": 0, "neutral": 0, "pending": 0}
    stocks: List[Dict[str, Any]] = []
    dates = set()
    for sym, entries in by_symbol.items():
        entries.sort(key=lambda e: e["as_of_date"], reverse=True)
        for e in entries:
            dates.add(e["as_of_date"])
            summary["calls"] += 1
            summary[e["result"] if e["result"] in summary else "pending"] += 1
        meta = symbols_meta.get(sym, {})
        stocks.append({
            "symbol": sym,
            "name": meta.get("name") or sym,
            "sector": meta.get("sector") or "",
            "latest_close": entries[0].get("latest_close"),
            "entries": entries,
        })
    stocks.sort(key=lambda s: (s["entries"][0]["as_of_date"], s["symbol"]), reverse=True)
    return {"stocks": stocks, "dates": sorted(dates, reverse=True), "summary": summary}
