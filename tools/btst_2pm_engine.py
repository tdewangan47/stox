"""
2:00 PM Next-Day Momentum (BTST — Buy Today, Sell Tomorrow) Scanner Engine.

Deterministic, rule-based quantitative screener designed to run at 2:00 PM IST
(and usable after-hours for next-day pre-open planning) to identify stocks with
strong afternoon buying pressure, high Close Location Value (CLV), volume surge,
and trend alignment that statistically favor next-session continuation.

Strictly read-only advisory. No order placement or automated execution.
"""

import math
from datetime import datetime, time as dtime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from storage.cache_manager import CacheManager
from tools import market_calendar
from tools.indicators import snap_nse_tick, wilder_atr, wilder_rsi
from tools.swing_5d_engine import _load_universe_symbols


def _safe_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _get_2pm_window_info() -> Dict[str, str]:
    """Return current IST timestamp and 2:00 PM BTST window status."""
    now_ist = market_calendar.now_ist() if hasattr(market_calendar, "now_ist") else datetime.now()
    t = now_ist.time()
    is_trading = (
        market_calendar.is_trading_day(now_ist.date())
        if hasattr(market_calendar, "is_trading_day")
        else now_ist.weekday() < 5
    )

    if is_trading and dtime(14, 0) <= t <= dtime(15, 30):
        status = "ACTIVE_2PM_WINDOW"
        label = "LIVE 2:00–3:30 PM IST Window (Buy Before Close / Next-Day Continuation)"
    elif is_trading and dtime(9, 15) <= t < dtime(14, 0):
        status = "PRE_2PM_PREVIEW"
        label = "Pre-2:00 PM Preview (Auto-refreshes at 2:00 PM IST)"
    else:
        status = "AFTER_HOURS_NEXT_DAY"
        label = "Next-Day Pre-Open Watchlist (Latest Session Close / 2:00 PM Scan)"

    return {
        "scan_time_ist": now_ist.strftime("%Y-%m-%d %H:%M IST"),
        "window_status": status,
        "window_label": label,
    }


def _load_live_quotes_map(cache_mgr: CacheManager) -> Dict[str, Dict[str, Any]]:
    """Best-effort read of cached live quotes (no network calls)."""
    if not hasattr(cache_mgr, "get_all_quotes"):
        return {}
    try:
        raw = cache_mgr.get_all_quotes() or {}
        if isinstance(raw, dict):
            return {str(k).upper(): v for k, v in raw.items() if isinstance(v, dict)}
    except Exception:
        pass
    return {}


def _score_btst_symbol(
    sym: str,
    meta: Dict[str, Any],
    df: pd.DataFrame,
    live_quote: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Evaluate a single symbol for 2:00 PM / next-day BTST continuation."""
    if df is None or len(df) < 25:
        return None

    close = df["Close"].astype(float).values
    high = df["High"].astype(float).values
    low = df["Low"].astype(float).values
    open_ = df["Open"].astype(float).values
    vol = df["Volume"].astype(float).values

    last_close = float(close[-1])
    prev_close = float(close[-2])
    last_high = float(high[-1])
    last_low = float(low[-1])
    last_open = float(open_[-1])
    last_vol = float(vol[-1])
    used_live = False

    # Overlay live intraday quote only if it is from the same or newer date than the latest candle
    if live_quote:
        candle_date_str = str(df.index[-1])[:10] if len(df.index) > 0 else ""
        q_ts = str(live_quote.get("quote_ts") or live_quote.get("fetched_at") or "")[:10]
        is_fresh = bool(q_ts and candle_date_str and q_ts >= candle_date_str)
        lq_price = _safe_float(live_quote.get("price") or live_quote.get("ltp"))
        lq_high = _safe_float(live_quote.get("day_high") or live_quote.get("high"))
        lq_low = _safe_float(live_quote.get("day_low") or live_quote.get("low"))
        lq_vol = _safe_float(live_quote.get("volume"))
        lq_prev = _safe_float(live_quote.get("prev_close") or live_quote.get("previous_close"))
        if is_fresh and lq_price and lq_price > 0 and lq_high and lq_low and lq_high >= lq_low:
            last_close = lq_price
            last_high = max(lq_high, lq_price)
            last_low = min(lq_low, lq_price)
            if lq_prev and lq_prev > 0:
                prev_close = lq_prev
            if lq_vol and lq_vol > 0:
                last_vol = lq_vol
            used_live = True

    if last_close < 20.0 or prev_close <= 0:
        return None

    # Liquidity check: 20-day avg daily turnover >= Rs. 5 Cr
    avg_vol_20 = float(np.mean(vol[-21:-1])) if len(vol) >= 21 else float(np.mean(vol[:-1]))
    if avg_vol_20 <= 0:
        return None
    avg_turnover_cr = (avg_vol_20 * last_close) / 1e7
    if avg_turnover_cr < 5.0:
        return None

    day_change_pct = ((last_close - prev_close) / prev_close) * 100.0
    # Must be green on the day and not overextended/circuit-locked
    if day_change_pct < 0.8 or day_change_pct > 11.0:
        return None

    # Close Location Value (CLV): where price sits in today's High-Low range
    day_range = last_high - last_low
    if day_range <= 0:
        clv_pct = 50.0
    else:
        clv_pct = max(0.0, min(100.0, ((last_close - last_low) / day_range) * 100.0))

    if clv_pct < 60.0:
        return None

    # Normalize partial-day live volume by elapsed NSE session fraction (09:15-15:30 IST = 375 min)
    effective_vol = last_vol
    if used_live:
        now_ist = datetime.now()
        mins_since_open = (now_ist.hour * 60 + now_ist.minute) - (9 * 60 + 15)
        if 15 <= mins_since_open < 375:
            elapsed_frac = max(0.25, min(1.0, mins_since_open / 375.0))
            effective_vol = last_vol / elapsed_frac
    rvol = effective_vol / avg_vol_20 if avg_vol_20 > 0 else 1.0

    # 20D Up/Down Volume Ratio
    diffs = np.diff(close[-21:])
    vols_20 = vol[-20:]
    up_vol = float(np.sum(vols_20[diffs > 0]))
    down_vol = float(np.sum(vols_20[diffs < 0]))
    ud_ratio = (up_vol / down_vol) if down_vol > 0 else (2.5 if up_vol > 0 else 1.0)

    # Trend & Momentum Indicators
    close_series = pd.Series(close)
    ema20 = float(close_series.ewm(span=20, adjust=False).mean().iloc[-1])
    sma50 = float(close_series.rolling(50).mean().iloc[-1]) if len(close) >= 50 else ema20
    rsi_series = wilder_rsi(close_series, period=14)
    rsi14 = float(rsi_series.iloc[-1]) if not pd.isna(rsi_series.iloc[-1]) else 55.0

    atr_series = wilder_atr(
        pd.Series(high), pd.Series(low), close_series, period=14
    )
    atr14 = float(atr_series.iloc[-1]) if not pd.isna(atr_series.iloc[-1]) else (last_close * 0.025)
    atr_pct = (atr14 / last_close) * 100.0

    # --- Deterministic BTST Score (0-100) ---
    reasons: List[str] = []

    # 1. Session Strength / CLV (0-30)
    if clv_pct >= 88.0:
        s_clv = 30
        reasons.append(f"Closing near day high ({clv_pct:.0f}% CLV)")
    elif clv_pct >= 78.0:
        s_clv = 24
        reasons.append(f"Strong afternoon close ({clv_pct:.0f}% CLV)")
    elif clv_pct >= 68.0:
        s_clv = 18
        reasons.append(f"Upper-range close ({clv_pct:.0f}% CLV)")
    else:
        s_clv = 12

    # 2. Day Momentum Sweet Spot (0-20)
    if 2.0 <= day_change_pct <= 6.5:
        s_mom = 20
        reasons.append(f"Ideal momentum (+{day_change_pct:.1f}%)")
    elif 1.2 <= day_change_pct < 2.0 or 6.5 < day_change_pct <= 8.5:
        s_mom = 15
        reasons.append(f"Positive thrust (+{day_change_pct:.1f}%)")
    else:
        s_mom = 10

    # 3. Volume Surge & Accumulation (0-25)
    if rvol >= 2.2:
        s_vol = 16
        reasons.append(f"Volume surge {rvol:.2f}x")
    elif rvol >= 1.5:
        s_vol = 12
        reasons.append(f"Above-avg vol {rvol:.2f}x")
    elif rvol >= 1.15:
        s_vol = 8
    else:
        s_vol = 3

    if ud_ratio >= 1.6:
        s_vol += 9
        reasons.append(f"20D U/D vol {ud_ratio:.2f}x")
    elif ud_ratio >= 1.2:
        s_vol += 6
    else:
        s_vol += 2

    # 4. Trend & RSI Alignment (0-25)
    s_trend = 0
    if last_close > ema20:
        s_trend += 8
    if ema20 > sma50:
        s_trend += 7
        reasons.append("Uptrend (Price>EMA20>SMA50)")
    if 55.0 <= rsi14 <= 75.0:
        s_trend += 10
        reasons.append(f"Healthy RSI ({rsi14:.1f})")
    elif 50.0 <= rsi14 < 55.0 or 75.0 < rsi14 <= 80.0:
        s_trend += 5

    btst_score = int(min(100, s_clv + s_mom + s_vol + s_trend))
    if btst_score < 60:
        return None

    # --- Next-Day Target & Stop Loss (Deterministic, Tick-Snapped) ---
    entry_price = snap_nse_tick(last_close)
    raw_upside = min(entry_price * 0.065, max(1.25 * atr14, entry_price * 0.03))
    target_price = snap_nse_tick(entry_price + raw_upside)

    # Stop loss: tighter of 0.85*ATR below entry or session midpoint/low support
    session_mid = (last_high + last_low) / 2.0
    raw_sl = min(entry_price * 0.982, max(last_low * 0.995, min(session_mid, entry_price - 0.85 * atr14)))
    stop_loss = snap_nse_tick(raw_sl)
    if stop_loss >= entry_price:
        stop_loss = snap_nse_tick(entry_price * 0.975)

    upside_pct = ((target_price - entry_price) / entry_price) * 100.0
    risk_pct = ((entry_price - stop_loss) / entry_price) * 100.0
    rr_ratio = round(upside_pct / risk_pct, 2) if risk_pct > 0 else 0.0

    if btst_score >= 72 and clv_pct >= 70.0 and rr_ratio >= 1.35 and day_change_pct >= 1.2:
        verdict = "BTST BUY"
    else:
        verdict = "BTST WATCH"

    return {
        "symbol": sym,
        "name": meta.get("name") or sym,
        "sector": meta.get("sector") or "Indian Equities",
        "verdict": verdict,
        "btst_score": btst_score,
        "entry_price": round(entry_price, 2),
        "target_price": round(target_price, 2),
        "stop_loss": round(stop_loss, 2),
        "expected_next_day_pct": round(upside_pct, 2),
        "risk_pct": round(risk_pct, 2),
        "rr_ratio": rr_ratio,
        "day_change_pct": round(day_change_pct, 2),
        "clv_pct": round(clv_pct, 1),
        "rvol": round(rvol, 2),
        "ud_ratio": round(ud_ratio, 2),
        "rsi_14": round(rsi14, 1),
        "atr_pct": round(atr_pct, 2),
        "avg_daily_turnover_cr": round(avg_turnover_cr, 1),
        "live_quote_used": used_live,
        "reasons": reasons[:4],
    }


def scan_btst_2pm_picks(
    cache_mgr: CacheManager,
    universe: str = "midcap250",
    max_picks: int = 12,
) -> Dict[str, Any]:
    """
    Scan the requested universe for 2:00 PM / Next-Day Momentum (BTST) candidates.
    Strictly read-only advisory.
    """
    u = str(universe or "midcap250").lower().strip()
    if u in ("all_nse", "all"):
        from storage.symbol_store import load_active_monitored_symbols
        meta_list = [
            {
                "symbol": str(s.get("symbol", "")).upper().strip(),
                "name": s.get("name") or s.get("symbol"),
                "sector": s.get("sector") or "Indian Equities",
            }
            for s in (load_active_monitored_symbols() or [])
            if s.get("symbol")
        ]
    else:
        meta_list = _load_universe_symbols(u)
    meta_map = {m["symbol"]: m for m in meta_list}
    syms = list(meta_map.keys())

    window_info = _get_2pm_window_info()
    live_quotes = _load_live_quotes_map(cache_mgr)

    ohlcv_bulk = cache_mgr.get_candles_bulk_ohlcv(syms, limit_days=65) if syms else {}
    as_of_date = None
    candidates: List[Dict[str, Any]] = []

    for sym in syms:
        raw_bars = ohlcv_bulk.get(sym)
        if raw_bars is None:
            continue
        if isinstance(raw_bars, list):
            if not raw_bars:
                continue
            df = pd.DataFrame(raw_bars).rename(
                columns={
                    "OPEN_PRICE": "Open",
                    "HIGH_PRICE": "High",
                    "LOW_PRICE": "Low",
                    "CLOSE_PRICE": "Close",
                    "VOLUME": "Volume",
                }
            )
            if "DATE" in df.columns:
                df.index = df["DATE"]
        elif isinstance(raw_bars, pd.DataFrame):
            df = raw_bars
            if df.empty:
                continue
        else:
            continue

        if as_of_date is None and len(df.index) > 0:
            try:
                as_of_date = str(df.index[-1])[:10]
            except Exception:
                pass
        scored = _score_btst_symbol(sym, meta_map[sym], df, live_quotes.get(sym))
        if scored:
            candidates.append(scored)

    # Sort: BTST BUY first, then btst_score desc, then rvol desc
    candidates.sort(
        key=lambda x: (
            1 if x["verdict"] == "BTST BUY" else 0,
            x["btst_score"],
            x["rvol"],
            x["clv_pct"],
        ),
        reverse=True,
    )

    buy_count = sum(1 for c in candidates if c["verdict"] == "BTST BUY")
    return {
        "universe": u,
        "as_of_date": as_of_date or datetime.now().strftime("%Y-%m-%d"),
        "scan_time_ist": window_info["scan_time_ist"],
        "window_status": window_info["window_status"],
        "window_label": window_info["window_label"],
        "scanned_count": len(syms),
        "qualified_count": len(candidates),
        "buy_count": buy_count,
        "picks": candidates[:max_picks],
    }
