"""
Automatic Breakout & Invalidation Alert Evaluator (Read-Only Advisory).

Zero manual locking required: automatically monitors high-conviction Pre-Breakout
setups (VCP, Darvas Box, Cup & Handle, Double Bottom, Inverse H&S, etc.) against
latest cached/live quotes and emits actionable notifications when:
  - BREAKOUT_TRIGGERED: live LTP >= entry_trigger (pivot confirmed)
  - NEAR_PIVOT: live LTP is within `near_pivot_pct` (default 1.5%) below entry_trigger
  - INVALIDATED: live LTP <= stop_loss (setup invalidated)
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def evaluate_auto_breakout_alerts(
    picks: List[Dict[str, Any]],
    quotes_by_symbol: Optional[Dict[str, Dict[str, Any]]] = None,
    near_pivot_pct: float = 1.5,
) -> Dict[str, Any]:
    """
    Pure deterministic evaluator comparing pre-breakout setups against latest quotes.
    """
    quotes = quotes_by_symbol or {}
    alerts: List[Dict[str, Any]] = []
    triggered_count = 0
    near_pivot_count = 0
    invalidated_count = 0

    for p in picks or []:
        sym = str(p.get("symbol") or "").upper().strip()
        if not sym:
            continue

        entry = _to_float(p.get("entry_trigger"))
        sl = _to_float(p.get("stop_loss"))
        target = _to_float(p.get("week4_target") or p.get("target_price"))
        q = quotes.get(sym) or {}
        ltp = _to_float(q.get("price") or q.get("ltp") or p.get("last_price"))

        if ltp is None or ltp <= 0 or entry is None or entry <= 0:
            continue

        pattern_name = str(p.get("pattern_name") or "Pre-Breakout Setup")
        dist_pct = round(((ltp - entry) / entry) * 100.0, 2)

        event: Optional[str] = None
        severity = "info"
        message = ""

        if ltp >= entry:
            event = "BREAKOUT_TRIGGERED"
            severity = "high"
            triggered_count += 1
            message = (
                f"{sym} broke above {pattern_name} pivot Rs.{entry:.2f} "
                f"(LTP Rs.{ltp:.2f}, {dist_pct:+.2f}%)"
            )
        elif sl is not None and sl > 0 and ltp <= sl:
            event = "INVALIDATED"
            severity = "warning"
            invalidated_count += 1
            message = (
                f"{sym} breached {pattern_name} invalidation Rs.{sl:.2f} "
                f"(LTP Rs.{ltp:.2f})"
            )
        else:
            gap_below_pct = ((entry - ltp) / entry) * 100.0
            if 0.0 < gap_below_pct <= near_pivot_pct:
                event = "NEAR_PIVOT"
                severity = "medium"
                near_pivot_count += 1
                message = (
                    f"{sym} is {gap_below_pct:.2f}% below {pattern_name} pivot "
                    f"Rs.{entry:.2f} (LTP Rs.{ltp:.2f})"
                )

        if event:
            alerts.append({
                "id": f"{sym}:{event}:{datetime.now().strftime('%Y-%m-%d')}",
                "symbol": sym,
                "name": str(p.get("name") or sym),
                "sector": str(p.get("sector") or ""),
                "event": event,
                "severity": severity,
                "pattern_name": pattern_name,
                "ltp": round(ltp, 2),
                "entry_trigger": round(entry, 2),
                "stop_loss": round(sl, 2) if sl is not None else None,
                "target_price": round(target, 2) if target is not None else None,
                "distance_to_pivot_pct": dist_pct,
                "risk_reward": _to_float(p.get("risk_reward")),
                "message": message,
            })

    # Sort: BREAKOUT_TRIGGERED first, then NEAR_PIVOT, then INVALIDATED
    order = {"BREAKOUT_TRIGGERED": 0, "NEAR_PIVOT": 1, "INVALIDATED": 2}
    alerts.sort(key=lambda a: (order.get(a["event"], 9), -abs(a.get("distance_to_pivot_pct") or 0.0)))

    return {
        "checked_at": datetime.now().isoformat(),
        "total": len(alerts),
        "triggered_count": triggered_count,
        "near_pivot_count": near_pivot_count,
        "invalidated_count": invalidated_count,
        "alerts": alerts,
    }


def get_auto_breakout_alerts(
    cache_mgr: Any,
    tech_engine: Any,
    universe: str = "monitored",
    limit: int = 80,
) -> Dict[str, Any]:
    """Loads high-conviction pre-breakout setups and evaluates them against latest cached quotes."""
    from api.services import get_pre_breakout_projections

    payload = get_pre_breakout_projections(
        cache_mgr,
        tech_engine,
        universe=universe,
        include_fresh=True,
        limit=limit,
        high_conviction_only=True,
    )
    picks = payload.get("picks", []) if isinstance(payload, dict) else []

    quotes_by_sym: Dict[str, Dict[str, Any]] = {}
    if cache_mgr and hasattr(cache_mgr, "get_all_cached_quotes"):
        try:
            quotes_by_sym = cache_mgr.get_all_cached_quotes() or {}
        except Exception:
            quotes_by_sym = {}

    return evaluate_auto_breakout_alerts(picks, quotes_by_sym)
