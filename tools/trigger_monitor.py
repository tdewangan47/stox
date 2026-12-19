"""
Automated Breakout Trigger Monitor & Next-Day Follow-Through Quality Engine.

Eliminates manual watching of "monitor for daily close above Rs. X" levels by:
  1. Collecting known breakout triggers across cached synthesizer projections,
     recent signal_snapshots (IMMINENT_BREAKOUT / FORMING_PRE_BREAKOUT), and
     detected bullish chart patterns.
  2. Evaluating whether today's daily close or live quote has crossed above
     each stock's trigger (within an anti-chasing window).
  3. Scoring next-day follow-through quality (0-100) using Close Location Value (CLV),
     volume surge (RVOL), fresh proximity to trigger, EMA (5 > 13 > 26) momentum
     alignment, and institutional flow (20D U/D volume & NSE delivery %).
  4. Publishing deduplicated `trigger_crossed` alerts to tools/events_bus.

Strictly read-only advisory. No order placement or execution.
"""

from __future__ import annotations

import math
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from tools import events_bus
from tools.indicators import snap_nse_tick

_PUBLISHED_LOCK = threading.Lock()
_PUBLISHED_KEYS: set = set()


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(str(val).replace(",", "")) if isinstance(val, str) else float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _ema_last(closes: List[float], span: int) -> Optional[float]:
    if not closes:
        return None
    k = 2.0 / (span + 1.0)
    ema = closes[0]
    for c in closes[1:]:
        ema = c * k + ema * (1.0 - k)
    return ema


def _publish_trigger_event_once(alert: Dict[str, Any]) -> bool:
    key = (alert["symbol"], alert.get("as_of_date") or "", alert.get("status") or "")
    with _PUBLISHED_LOCK:
        if key in _PUBLISHED_KEYS:
            return False
        _PUBLISHED_KEYS.add(key)
        if len(_PUBLISHED_KEYS) > 2000:
            _PUBLISHED_KEYS.clear()
            _PUBLISHED_KEYS.add(key)
    try:
        events_bus.publish("trigger_crossed", {
            "symbol": alert["symbol"],
            "status": alert["status"],
            "action_flag": alert["action_flag"],
            "trigger_price": alert["trigger_price"],
            "current_price": alert["current_price"],
            "target_price": alert["target_price"],
            "stop_loss": alert["stop_loss"],
            "profit_potential_pct": alert["profit_potential_pct"],
            "follow_through_score": alert["follow_through_score"],
            "follow_through_grade": alert["follow_through_grade"],
            "message": alert["summary"],
        })
        return True
    except Exception:
        return False


def evaluate_trigger_cross(
    symbol: str,
    trigger_price: Any,
    target_price: Any,
    stop_loss: Any,
    candles: List[Dict[str, Any]],
    live_quote: Optional[Dict[str, Any]] = None,
    pattern_name: str = "",
    sector: str = "",
    name: str = "",
    source: str = "PATTERN",
    include_watching: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Determines whether `symbol` has crossed its `trigger_price` (on daily close or live quote)
    and scores next-day follow-through quality (0-100).
    """
    sym = str(symbol or "").upper().strip()
    trig = _to_float(trigger_price)
    if not sym or trig is None or trig <= 0 or not candles:
        return None

    last = candles[-1]
    daily_open = _to_float(last.get("OPEN_PRICE") or last.get("open"))
    daily_high = _to_float(last.get("HIGH_PRICE") or last.get("high"))
    daily_low = _to_float(last.get("LOW_PRICE") or last.get("low"))
    daily_close = _to_float(last.get("CLOSE_PRICE") or last.get("close"))
    if daily_close is None or daily_close <= 0:
        return None

    if daily_high is None or daily_high < daily_close:
        daily_high = daily_close
    if daily_low is None or daily_low > daily_close or daily_low <= 0:
        daily_low = daily_close
    if daily_open is None or daily_open <= 0:
        daily_open = daily_close

    as_of_date = str(last.get("DATE") or last.get("date") or "")[:10]
    prev_close = (
        _to_float(candles[-2].get("CLOSE_PRICE") or candles[-2].get("close"))
        if len(candles) >= 2
        else None
    )

    live_ltp = _to_float((live_quote or {}).get("ltp"))
    if live_ltp is not None and live_ltp <= 0:
        live_ltp = None
    # Guard against stale live quotes older than the latest candle date
    if live_ltp is not None and isinstance(live_quote, dict):
        lq_ts = str(live_quote.get("timestamp") or live_quote.get("fetched_at") or live_quote.get("as_of") or "")[:10]
        if lq_ts and as_of_date and len(lq_ts) == 10 and lq_ts < as_of_date:
            live_ltp = None

    recent_closes = [
        _to_float(c.get("CLOSE_PRICE") or c.get("close"))
        for c in candles[-6:]
    ]
    recent_valid = [c for c in recent_closes if c is not None]

    daily_crossed = daily_close >= trig
    fresh_daily_cross = daily_crossed and (prev_close is None or prev_close < trig)
    recent_hold_cross = (
        daily_crossed
        and (not fresh_daily_cross)
        and len(recent_valid) >= 2
        and any(c < trig for c in recent_valid[:-1])
    )
    intraday_crossed = (not daily_crossed) and (live_ltp is not None and live_ltp >= trig)

    if not (fresh_daily_cross or recent_hold_cross or intraday_crossed):
        if include_watching:
            eff_w = live_ltp if live_ltp is not None else daily_close
            dist_pct = round(((trig - eff_w) / trig) * 100.0, 2)
            return {
                "symbol": sym,
                "status": "WATCHING",
                "trigger_price": round(trig, 2),
                "current_price": round(eff_w, 2),
                "distance_to_trigger_pct": dist_pct,
                "as_of_date": as_of_date,
            }
        return None

    eff_price = live_ltp if (live_ltp is not None and (intraday_crossed or live_ltp >= daily_close * 0.92)) else daily_close
    crossed_by_pct = round(((eff_price - trig) / trig) * 100.0, 2)

    # Anti-chasing guard: skip setups already extended > 5.5% past trigger
    if crossed_by_pct > 5.5:
        return None

    # ------------------------------------------------------------------
    # Next-Day Follow-Through Quality Score (0 - 100)
    # ------------------------------------------------------------------
    checklist: List[str] = []
    cautions: List[str] = []
    score = 0

    # 1. Close Location Value (CLV: 0-30 pts)
    if daily_crossed:
        bar_range = daily_high - daily_low
        clv = ((daily_close - daily_low) / bar_range) if bar_range > 1e-6 else (1.0 if daily_close >= daily_open else 0.5)
    else:
        lq_hi = _to_float((live_quote or {}).get("day_high") or (live_quote or {}).get("high"))
        lq_lo = _to_float((live_quote or {}).get("day_low") or (live_quote or {}).get("low"))
        day_hi = max(lq_hi, eff_price) if (lq_hi is not None and lq_hi > 0) else max(daily_high, eff_price)
        day_lo = min(lq_lo, eff_price) if (lq_lo is not None and lq_lo > 0) else min(daily_low, eff_price)
        bar_range = day_hi - day_lo
        clv = ((eff_price - day_lo) / bar_range) if bar_range > 1e-6 else 0.7
    clv = max(0.0, min(1.0, clv))
    clv_pct = int(round(clv * 100))

    if clv >= 0.75:
        score += 30
        checklist.append(f"Strong close ({clv_pct}% CLV)")
    elif clv >= 0.60:
        score += 20
        checklist.append(f"Upper-half close ({clv_pct}% CLV)")
    elif clv >= 0.45:
        score += 8
        checklist.append(f"Mid-range close ({clv_pct}% CLV)")
    else:
        cautions.append(f"Weak close ({clv_pct}% CLV — upper wick risk)")

    # 2. Volume Surge / RVOL (0-25 pts)
    vols = [_to_float(c.get("VOLUME") or c.get("volume")) or 0.0 for c in candles[-25:]]
    rvol = 1.0
    if len(vols) >= 6:
        avg_v = sum(vols[:-1]) / max(1, len(vols) - 1)
        if avg_v > 0:
            rvol = round(vols[-1] / avg_v, 2)
    if rvol >= 1.8:
        score += 25
        checklist.append(f"Volume surge {rvol:.2f}x")
    elif rvol >= 1.3:
        score += 18
        checklist.append(f"Elevated RVOL {rvol:.2f}x")
    elif rvol >= 1.0:
        score += 8
        checklist.append(f"Normal RVOL {rvol:.2f}x")
    else:
        cautions.append(f"Low breakout volume ({rvol:.2f}x RVOL)")

    # 3. Fresh Proximity to Trigger (0-20 pts)
    if 0.0 <= crossed_by_pct <= 2.5:
        score += 20
        checklist.append(f"Fresh entry (+{crossed_by_pct:.1f}% > trigger)")
    elif crossed_by_pct <= 4.5:
        score += 12
        checklist.append(f"Above trigger (+{crossed_by_pct:.1f}%)")
    else:
        cautions.append(f"Slightly extended (+{crossed_by_pct:.1f}% > trigger)")

    # 4. EMA (5, 13, 26) Momentum Alignment (0-15 pts)
    closes_all = [
        _to_float(c.get("CLOSE_PRICE") or c.get("close"))
        for c in candles
    ]
    closes_valid = [c for c in closes_all if c is not None and c > 0]
    ema5 = _ema_last(closes_valid, 5)
    ema13 = _ema_last(closes_valid, 13)
    ema26 = _ema_last(closes_valid, 26)
    ema_aligned = bool(ema5 and ema13 and ema26 and ema5 > ema13 > ema26)
    if ema_aligned:
        score += 15
        checklist.append("EMA 5>13>26 aligned")
    elif ema5 and ema13 and ema5 > ema13:
        score += 8
        checklist.append("EMA 5>13 bullish")

    # 5. Institutional Flow: 20D U/D volume & Delivery % (0-10 pts)
    ud_ratio = 1.0
    if len(candles) >= 10:
        tail = candles[-21:]
        up_v = 0.0
        dn_v = 0.0
        for idx in range(1, len(tail)):
            c_prev = _to_float(tail[idx - 1].get("CLOSE_PRICE") or tail[idx - 1].get("close"))
            c_curr = _to_float(tail[idx].get("CLOSE_PRICE") or tail[idx].get("close"))
            v_curr = _to_float(tail[idx].get("VOLUME") or tail[idx].get("volume")) or 0.0
            if c_prev is not None and c_curr is not None:
                if c_curr > c_prev:
                    up_v += v_curr
                elif c_curr < c_prev:
                    dn_v += v_curr
        ud_ratio = round(up_v / dn_v, 2) if dn_v > 0 else (2.0 if up_v > 0 else 1.0)
    if ud_ratio >= 1.25:
        score += 5
        checklist.append(f"U/D vol {ud_ratio:.2f}x")

    deliv_pct = _to_float(last.get("DELIVERY_PCT") or last.get("delivery_pct"))
    if deliv_pct is not None and deliv_pct >= 45.0:
        score += 5
        checklist.append(f"Delivery {deliv_pct:.0f}%")

    score = max(0, min(100, int(score)))
    status = "CONFIRMED_DAILY_CLOSE" if daily_crossed else "INTRADAY_TRIGGER_CROSSED"

    if daily_crossed and score >= 75 and clv >= 0.60 and crossed_by_pct <= 4.0:
        grade = "HIGH"
    elif score >= 55:
        grade = "MODERATE"
    else:
        grade = "LOW"

    if daily_crossed and grade == "HIGH":
        action_flag = "BUY CONFIRMED"
    elif daily_crossed and grade == "MODERATE":
        action_flag = "CONFIRMED — CHECK VOL"
    elif intraday_crossed and score >= 60:
        action_flag = "INTRADAY CROSS (VERIFY CLOSE)"
    else:
        action_flag = "WEAK CROSS (CAUTION)"

    # Target & Stop levels
    tgt = _to_float(target_price)
    if tgt is None or tgt <= eff_price:
        tgt = snap_nse_tick(eff_price * 1.10, direction="up")
    else:
        tgt = round(tgt, 2)

    sl = _to_float(stop_loss)
    if sl is None or sl <= 0 or sl >= eff_price:
        sl = snap_nse_tick(max(0.05, min(trig * 0.96, eff_price * 0.95)), direction="down")
    else:
        sl = round(sl, 2)

    profit_potential_pct = round(((tgt - eff_price) / eff_price) * 100.0, 2)
    risk_pct = round(((eff_price - sl) / eff_price) * 100.0, 2)
    rr_ratio = round(profit_potential_pct / max(risk_pct, 0.1), 2)
    est_profit_per_1lakh = int(round(100000.0 * (profit_potential_pct / 100.0)))

    verb = "Closed" if daily_crossed else "Trading"
    summary = (
        f"{sym} {verb} at Rs. {eff_price:.2f} (+{crossed_by_pct:.1f}% above Rs. {trig:.2f} trigger) • "
        f"Target Rs. {tgt:.2f} (+{profit_potential_pct:.1f}% profit) • "
        f"Stop Rs. {sl:.2f} (R:R {rr_ratio:.1f}x) • Follow-Through {score}/100 ({grade})."
    )

    return {
        "symbol": sym,
        "name": name or sym,
        "sector": sector or "",
        "pattern_name": pattern_name or "Breakout Trigger",
        "source": source,
        "status": status,
        "action_flag": action_flag,
        "as_of_date": as_of_date,
        "trigger_price": round(trig, 2),
        "daily_close": round(daily_close, 2),
        "current_price": round(eff_price, 2),
        "crossed_by_pct": crossed_by_pct,
        "target_price": tgt,
        "stop_loss": sl,
        "profit_potential_pct": profit_potential_pct,
        "risk_pct": risk_pct,
        "rr_ratio": rr_ratio,
        "est_profit_per_1lakh": est_profit_per_1lakh,
        "follow_through_score": score,
        "follow_through_grade": grade,
        "clv_pct": clv_pct,
        "rvol": rvol,
        "ud_ratio": ud_ratio,
        "delivery_pct": round(deliv_pct, 1) if deliv_pct is not None else None,
        "ema_aligned": ema_aligned,
        "checklist": checklist,
        "cautions": cautions,
        "summary": summary,
    }


def _collect_known_triggers(
    cache_mgr,
    target_symbols: Optional[List[str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Gathers each symbol's active breakout trigger from:
      1. Synthesizer pre_breakout_projection
      2. Recent signal_snapshots (last 10 days)
      3. Cached Technical Analysis detected_patterns
    """
    triggers: Dict[str, Dict[str, Any]] = {}
    bulk = cache_mgr.get_latest_agent_outputs_bulk(symbols=target_symbols) or {}

    for sym, agents in bulk.items():
        sym_u = str(sym or "").upper().strip()
        if not sym_u:
            continue
        synth_out = (agents.get("Master Prediction Synthesizer Agent") or {}).get("output") or {}
        sig = synth_out.get("structured_signal") or {}
        pb = sig.get("pre_breakout_projection") or {}
        trig = _to_float(pb.get("breakout_trigger"))
        if trig and trig > 0:
            triggers[sym_u] = {
                "trigger_price": trig,
                "target_price": _to_float(pb.get("week4_target")) or _to_float(sig.get("target_num")),
                "stop_loss": _to_float(pb.get("stop_loss")) or _to_float(sig.get("stop_num")),
                "pattern_name": sig.get("chart_patterns") or "Pre-Breakout Setup",
                "source": "SYNTHESIZER",
            }
            continue

        tech_out = (agents.get("Technical Analysis Agent") or {}).get("output") or {}
        pats = tech_out.get("detected_patterns") or (tech_out.get("raw_indicators") or {}).get("detected_patterns") or []
        for p in pats:
            if not isinstance(p, dict):
                continue
            if "bullish" not in str(p.get("direction", "")).lower():
                continue
            p_trig = _to_float(p.get("breakout_trigger") or p.get("entry_trigger"))
            if p_trig and p_trig > 0:
                triggers[sym_u] = {
                    "trigger_price": p_trig,
                    "target_price": _to_float(p.get("week4_target") or p.get("target_price")),
                    "stop_loss": _to_float(p.get("stop_loss")),
                    "pattern_name": p.get("name") or "Bullish Pattern",
                    "source": "PATTERN",
                }
                break

    # Supplement with recent signal_snapshots (catches triggers from prior sessions!)
    try:
        since = (datetime.now() - timedelta(days=10)).date().isoformat()
        snaps = cache_mgr.get_signal_snapshots(since_date=since, symbols=target_symbols) or []
        for sn in snaps:
            sym_u = str(sn.get("symbol") or "").upper().strip()
            trig = _to_float(sn.get("breakout_trigger"))
            if sym_u and trig and trig > 0 and sym_u not in triggers:
                triggers[sym_u] = {
                    "trigger_price": trig,
                    "target_price": _to_float(sn.get("target")),
                    "stop_loss": _to_float(sn.get("stop")),
                    "pattern_name": sn.get("chart_pattern") or "Snapshot Setup",
                    "source": "SNAPSHOT",
                }
    except Exception:
        pass

    return triggers


def scan_triggered_breakouts(
    cache_mgr,
    tech_engine=None,
    universe: str = "monitored",
    publish_alerts: bool = False,
) -> Dict[str, Any]:
    """
    Scans known triggers across the requested universe against stored daily candles
    and latest live quotes, returning sorted TriggerCrossAlert items.
    """
    from api.services import _load_symbols_list, load_active_monitored_symbols

    u = str(universe or "monitored").lower().strip()
    if u in ("curated", "midcap250", "all_nse"):
        sym_items = _load_symbols_list(universe=u)
    else:
        sym_items = load_active_monitored_symbols()

    meta_map: Dict[str, Dict[str, str]] = {}
    for item in sym_items:
        k = str(item.get("symbol") or "").upper().strip()
        if k and k not in meta_map:
            meta_map[k] = {
                "symbol": k,
                "name": item.get("name") or k,
                "sector": item.get("sector") or "",
            }

    target_syms = list(meta_map.keys()) if meta_map else None
    trigger_map = _collect_known_triggers(cache_mgr, target_symbols=target_syms)
    if not trigger_map:
        return {
            "universe": u,
            "as_of_date": None,
            "total_monitored": 0,
            "crossed_count": 0,
            "confirmed_count": 0,
            "intraday_count": 0,
            "high_quality_count": 0,
            "watching_near_count": 0,
            "alerts": [],
        }

    trig_syms = sorted(trigger_map.keys())
    candles_map = cache_mgr.get_candles_bulk_ohlcv(trig_syms, limit_days=60) or {}
    quotes_map = cache_mgr.get_all_quotes() or {}

    alerts: List[Dict[str, Any]] = []
    watching_near_count = 0
    latest_dates: List[str] = []

    for sym in trig_syms:
        cands = candles_map.get(sym) or []
        if not cands:
            continue
        dt_last = str(cands[-1].get("DATE") or cands[-1].get("date") or "")[:10]
        if dt_last:
            latest_dates.append(dt_last)

        t_info = trigger_map[sym]
        meta = meta_map.get(sym, {"name": sym, "sector": ""})
        live_q = quotes_map.get(sym)

        res = evaluate_trigger_cross(
            symbol=sym,
            trigger_price=t_info["trigger_price"],
            target_price=t_info.get("target_price"),
            stop_loss=t_info.get("stop_loss"),
            candles=cands,
            live_quote=live_q,
            pattern_name=t_info.get("pattern_name") or "",
            sector=meta.get("sector") or "",
            name=meta.get("name") or sym,
            source=t_info.get("source") or "PATTERN",
            include_watching=True,
        )
        if not res:
            continue
        if res["status"] == "WATCHING":
            dist = res.get("distance_to_trigger_pct")
            if dist is not None and 0.0 < dist <= 1.5:
                watching_near_count += 1
            continue

        alerts.append(res)
        if publish_alerts:
            _publish_trigger_event_once(res)

    alerts.sort(
        key=lambda a: (
            1 if a["status"] == "CONFIRMED_DAILY_CLOSE" else 0,
            a["follow_through_score"],
            a["profit_potential_pct"],
        ),
        reverse=True,
    )

    return {
        "universe": u,
        "as_of_date": max(latest_dates) if latest_dates else None,
        "total_monitored": len(trigger_map),
        "crossed_count": len(alerts),
        "confirmed_count": sum(1 for a in alerts if a["status"] == "CONFIRMED_DAILY_CLOSE"),
        "intraday_count": sum(1 for a in alerts if a["status"] == "INTRADAY_TRIGGER_CROSSED"),
        "high_quality_count": sum(1 for a in alerts if a["follow_through_grade"] == "HIGH"),
        "watching_near_count": watching_near_count,
        "alerts": alerts,
    }


def check_live_quote_trigger_crosses(cache_mgr, quotes_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Fast path called by QuoteService.refresh(): checks only symbols whose live LTP >= trigger,
    evaluates follow-through quality, and emits deduplicated `trigger_crossed` events.
    """
    if not quotes_list:
        return []
    q_by_sym: Dict[str, Dict[str, Any]] = {}
    for q in quotes_list:
        sym = str(q.get("symbol") or "").upper().strip()
        ltp = _to_float(q.get("ltp"))
        if sym and ltp and ltp > 0:
            q_by_sym[sym] = q
    if not q_by_sym:
        return []

    trigger_map = _collect_known_triggers(cache_mgr, target_symbols=list(q_by_sym.keys()))
    crossed_syms = [
        sym for sym, t_info in trigger_map.items()
        if (_to_float(q_by_sym[sym].get("ltp")) or 0.0) >= t_info["trigger_price"]
    ]
    if not crossed_syms:
        return []

    candles_map = cache_mgr.get_candles_bulk_ohlcv(crossed_syms, limit_days=60) or {}
    fired: List[Dict[str, Any]] = []
    for sym in crossed_syms:
        cands = candles_map.get(sym) or []
        if not cands:
            continue
        t_info = trigger_map[sym]
        res = evaluate_trigger_cross(
            symbol=sym,
            trigger_price=t_info["trigger_price"],
            target_price=t_info.get("target_price"),
            stop_loss=t_info.get("stop_loss"),
            candles=cands,
            live_quote=q_by_sym[sym],
            pattern_name=t_info.get("pattern_name") or "",
            source=t_info.get("source") or "LIVE_QUOTE",
        )
        if res:
            fired.append(res)
            _publish_trigger_event_once(res)
    return fired
