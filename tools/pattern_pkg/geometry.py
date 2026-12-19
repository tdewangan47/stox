"""Pure geometry, swing-extraction, channel, and projection helpers for pattern recognition."""

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from tools.indicators import snap_nse_tick, wilder_adx, wilder_atr, wilder_rsi

HIGH_CONVICTION_PRE_BREAKOUT_PATTERNS = frozenset({
    "Darvas Box / Flat Base",
    "Double Bottom (W-Pattern)",
    "Falling Wedge (Bullish)",
    "Volatility Contraction Coil (VCP)",
    "Inverse Head and Shoulders (Forming)",
    "Saucer Pattern (Rounding Bottom)",
})


def compute_pattern_projection(
    pattern: Dict[str, Any],
    curr_close: float,
    atr_14: Optional[float] = None,
    rsi_14: Optional[float] = None,
    rvol: Optional[float] = None,
    ud_ratio: Optional[float] = None,
    ret_10d: Optional[float] = None,
    sma_50: Optional[float] = None,
    symbol: str = "",
    daily_close: Optional[float] = None,
    prev_close: Optional[float] = None,
    curr_low: Optional[float] = None,
    market_ok: Optional[bool] = None,
    sector_ok: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Computes deterministic pre-breakout lifecycle stage, anti-chasing flags,
    actionable breakout trigger, entry timing window, and 4-week price projection.
    """
    direction = str(pattern.get("direction", "Neutral"))
    dir_l = direction.lower()
    if "bullish" not in dir_l:
        return {
            "setup_stage": "BEARISH_SETUP" if "bearish" in dir_l else "NEUTRAL_SETUP",
            "is_pre_breakout": False,
            "is_late_entry": False,
            "entry_window": "N/A",
            "breakout_trigger": pattern.get("entry_trigger"),
            "distance_to_breakout_pct": None,
            "week4_target": pattern.get("target_price"),
            "week4_target_low": None,
            "week4_upside_pct": None,
            "week4_upside_from_ltp_pct": None,
            "full_pattern_target": pattern.get("target_price"),
            "readiness_score": 0,
            "projection_summary": "",
            "forming_evidence": [],
            "confirmation_status": "N/A",
            "daily_close_confirmed": False,
            "volume_confirmed": False,
            "retest_hold_confirmed": False,
            "regime_ok": None,
        }

    p_name = str(pattern.get("name", "Bullish Pattern"))
    eff_atr = float(atr_14) if (atr_14 is not None and atr_14 > 0) else curr_close * 0.022
    raw_trigger = pattern.get("entry_trigger") or curr_close
    trigger = snap_nse_tick(max(0.05, float(raw_trigger)), direction="up")
    if trigger <= 0:
        trigger = snap_nse_tick(max(0.05, float(curr_close)), direction="up")

    dist_pct = round(((trigger - curr_close) / max(curr_close, 1e-6)) * 100.0, 2)

    raw_sl = pattern.get("stop_loss")
    min_atr_sl = trigger - max(1.8 * eff_atr, trigger * 0.045)
    if raw_sl is None or float(raw_sl) <= 0 or float(raw_sl) >= trigger * 0.99:
        sl_candidate = min_atr_sl
    else:
        # Respect structural stop, but enforce a noise buffer of at least 1.5*ATR / 3.5%
        sl_candidate = min(float(raw_sl), trigger - max(1.5 * eff_atr, trigger * 0.035))
    sl_clamped = max(trigger * 0.88, min(trigger * 0.965, sl_candidate))
    stop_loss = snap_nse_tick(max(0.05, sl_clamped), direction="down")
    if curr_close <= trigger * 1.03 and stop_loss >= min(curr_close, trigger):
        stop_loss = snap_nse_tick(max(0.05, min(curr_close, trigger) * 0.96), direction="down")

    raw_target = float(pattern["target_price"]) if pattern.get("target_price") else None
    vol_reach_cap = trigger + min(trigger * 0.14, 3.4 * eff_atr)
    risk_unit = max(0.01, trigger - stop_loss)

    if raw_target is not None and raw_target > trigger:
        w4_raw = min(raw_target, vol_reach_cap)
        if w4_raw < trigger + max(trigger * 0.03, 1.2 * risk_unit):
            w4_raw = min(vol_reach_cap, max(raw_target, trigger + 1.5 * risk_unit))
    else:
        w4_raw = trigger + min(trigger * 0.11, 3.0 * eff_atr)

    week4_target = snap_nse_tick(max(w4_raw, trigger * 1.025), direction="nearest")
    week4_target_low = snap_nse_tick(trigger + (week4_target - trigger) * 0.70, direction="nearest")
    if week4_target_low >= week4_target:
        week4_target_low = snap_nse_tick(max(trigger * 1.01, week4_target * 0.985), direction="down")

    full_pattern_target = round(raw_target, 2) if (raw_target is not None and raw_target > week4_target) else week4_target
    week4_upside_pct = round(((week4_target - trigger) / max(trigger, 1e-6)) * 100.0, 2)
    week4_upside_from_ltp_pct = round(((week4_target - curr_close) / max(curr_close, 1e-6)) * 100.0, 2)
    projected_rr = round((week4_target - trigger) / max(0.01, trigger - stop_loss), 2)

    progress = (curr_close - trigger) / max(0.01, week4_target - trigger) if curr_close > trigger else 0.0
    name_l = p_name.lower()
    is_lagging = any(k in name_l for k in ("ma crossover", "golden cross", "band walk"))
    is_non_breakout_reversal = any(
        k in name_l for k in ("wyckoff", "rsi momentum divergence", "morning star", "engulfing", "lower band piercing")
    )
    below_sma50 = sma_50 is not None and sma_50 > 0 and curr_close < sma_50 * 0.985
    is_overbought = rsi_14 is not None and rsi_14 >= 73.0
    is_already_surged = ret_10d is not None and ret_10d >= 12.0
    is_past_pivot = dist_pct < -2.5
    is_too_far_along = progress >= 0.35

    if is_past_pivot or is_too_far_along or is_overbought or is_already_surged:
        setup_stage = "EXTENDED_LATE"
        is_pre_breakout = False
        is_late_entry = True
        entry_window = "Extended / Late"
    elif is_non_breakout_reversal:
        setup_stage = "REVERSAL_SIGNAL"
        is_pre_breakout = False
        is_late_entry = False
        entry_window = "Reversal Watch"
    elif below_sma50 and not is_lagging:
        setup_stage = "COUNTER_TREND_BASE"
        is_pre_breakout = False
        is_late_entry = False
        entry_window = "Below 50-DMA (Watch)"
    elif 0.0 < dist_pct <= 3.5 and not is_lagging:
        setup_stage = "IMMINENT_BREAKOUT"
        is_pre_breakout = True
        is_late_entry = False
        entry_window = "Near Pivot (Watch Close)"
    elif 3.5 < dist_pct <= 8.5 and not is_lagging:
        setup_stage = "FORMING_PRE_BREAKOUT"
        is_pre_breakout = True
        is_late_entry = False
        entry_window = "Forming Setup (2–5d)"
    elif -2.5 <= dist_pct <= 0.0 and not is_lagging:
        setup_stage = "FRESH_BREAKOUT"
        is_pre_breakout = True
        is_late_entry = False
        entry_window = "Confirmed Close > Pivot"
    elif dist_pct > 8.5 and not is_lagging:
        setup_stage = "EARLY_BASE"
        is_pre_breakout = False
        is_late_entry = False
        entry_window = "Early Watch"
    else:
        setup_stage = "EXTENDED_LATE"
        is_pre_breakout = False
        is_late_entry = True
        entry_window = "Extended / Late"

    readiness = int(round((pattern.get("quality_score") or 75) * 0.45))
    stage_bonus = {
        "IMMINENT_BREAKOUT": 28,
        "FRESH_BREAKOUT": 20,
        "FORMING_PRE_BREAKOUT": 18,
        "EARLY_BASE": 5,
        "EXTENDED_LATE": -30,
    }
    readiness += stage_bonus.get(setup_stage, 0)

    if 0.3 <= dist_pct <= 3.0:
        readiness += 10
    elif 3.0 < dist_pct <= 5.5:
        readiness += 6

    if rsi_14 is not None:
        if 46.0 <= rsi_14 <= 64.0:
            readiness += 8
        elif 38.0 <= rsi_14 < 46.0 or 64.0 < rsi_14 <= 68.0:
            readiness += 4
        elif rsi_14 > 70.0:
            readiness -= 15

    if ud_ratio is not None and ud_ratio >= 1.20:
        readiness += 6
    if sma_50 is not None and sma_50 > 0 and curr_close >= sma_50 * 0.98:
        readiness += 5
    if projected_rr >= 2.0:
        readiness += 6
    elif projected_rr < 1.3:
        readiness -= 10

    # 4-Condition Breakout Confirmation Checks:
    # 1) Daily candle close above trigger (vs intraday cross)
    eff_daily_close = float(daily_close) if (daily_close is not None and daily_close > 0) else float(curr_close)
    daily_close_confirmed = eff_daily_close >= trigger
    intraday_only_cross = (curr_close >= trigger) and (not daily_close_confirmed)
    if intraday_only_cross and setup_stage == "FRESH_BREAKOUT":
        entry_window = "Await Daily Close"

    # 2) Volume >= 1.5x 20-day average
    volume_confirmed = (rvol is not None and rvol >= 1.5)
    if setup_stage == "FRESH_BREAKOUT":
        if volume_confirmed:
            readiness += 6
        elif rvol is not None and rvol < 1.2:
            readiness -= 6
    elif volume_confirmed:
        readiness += 4

    # 3) Next-session hold above trigger or successful retest
    prev_broke = prev_close is not None and prev_close > trigger
    held_above = curr_close >= trigger
    retested_pivot = prev_broke and curr_low is not None and curr_low <= trigger * 1.015 and held_above
    two_day_hold = prev_broke and held_above
    retest_hold_confirmed = bool(retested_pivot or two_day_hold)
    if retest_hold_confirmed:
        readiness += 6

    if retested_pivot:
        confirmation_status = "RETEST_HOLD"
    elif two_day_hold:
        confirmation_status = "TWO_DAY_HOLD"
    elif daily_close_confirmed and volume_confirmed:
        confirmation_status = "CLOSE_VOL_CONFIRMED"
    elif daily_close_confirmed:
        confirmation_status = "CLOSE_ONLY"
    elif intraday_only_cross:
        confirmation_status = "INTRADAY_CROSS"
    else:
        confirmation_status = "PRE_BREAKOUT"

    # 4) Broader market & sector regime
    if market_ok is None and sector_ok is None:
        regime_ok: Optional[bool] = None
    else:
        regime_ok = (market_ok is not False) and (sector_ok is not False)
        if not regime_ok:
            readiness -= 6

    readiness = max(0, min(100, readiness))

    forming_evidence: List[str] = []
    if dist_pct > 0:
        forming_evidence.append(f"{dist_pct:.1f}% below trigger Rs.{trigger:.2f}")
    elif intraday_only_cross:
        forming_evidence.append(f"Intraday > Rs.{trigger:.2f} (await close)")
    elif dist_pct >= -2.5:
        forming_evidence.append(f"At pivot Rs.{trigger:.2f} ({abs(dist_pct):.1f}% above)")
    else:
        forming_evidence.append(f"Extended {abs(dist_pct):.1f}% above trigger Rs.{trigger:.2f}")

    if rsi_14 is not None:
        if rsi_14 <= 65.0:
            forming_evidence.append(f"RSI {rsi_14:.1f} (room to run)")
        else:
            forming_evidence.append(f"RSI {rsi_14:.1f} (stretched)")
    if volume_confirmed and rvol is not None:
        forming_evidence.append(f"Vol {rvol:.2f}x (>=1.5x)")
    elif ud_ratio is not None and ud_ratio >= 1.15:
        forming_evidence.append(f"20D U/D vol {ud_ratio:.2f}x accumulation")
    elif rvol is not None and rvol >= 1.2:
        forming_evidence.append(f"RVOL {rvol:.2f}x")
    if retested_pivot:
        forming_evidence.append("Retest & hold > pivot")
    elif two_day_hold:
        forming_evidence.append("2D hold > pivot")
    if regime_ok is False:
        forming_evidence.append("Weak market/sector")
    forming_evidence.append(f"R:R {projected_rr:.1f}x")

    sym_lbl = f"{symbol} is " if symbol else "Stock is "
    if setup_stage == "IMMINENT_BREAKOUT":
        summary = (
            f"{sym_lbl}forming {p_name} ({dist_pct:.1f}% below pivot). "
            f"Bullish confirmation on a daily close above Rs.{trigger:.2f} with volume; "
            f"invalidation below Rs.{stop_loss:.2f}. 4W projected target: Rs.{week4_target:.2f} (+{week4_upside_pct:.1f}%)."
        )
    elif setup_stage == "FORMING_PRE_BREAKOUT":
        summary = (
            f"{sym_lbl}forming {p_name} ({dist_pct:.1f}% below pivot). "
            f"Monitor for a daily close above Rs.{trigger:.2f}; "
            f"invalidation below Rs.{stop_loss:.2f}. 4W projected target: Rs.{week4_target:.2f} (+{week4_upside_pct:.1f}%)."
        )
    elif setup_stage == "FRESH_BREAKOUT":
        summary = (
            f"{sym_lbl}closed above {p_name} pivot Rs.{trigger:.2f} (+{abs(dist_pct):.1f}%). "
            f"Setup valid while holding above Rs.{stop_loss:.2f} (avoid chasing >3%); "
            f"4W projected target: Rs.{week4_target:.2f} (+{week4_upside_pct:.1f}%)."
        )
    elif setup_stage == "EXTENDED_LATE":
        summary = (
            f"{sym_lbl}extended past {p_name} trigger Rs.{trigger:.2f} — "
            f"late for fresh entry; wait for pullback toward Rs.{trigger:.2f}."
        )
    else:
        summary = (
            f"{sym_lbl}building early {p_name} base ({dist_pct:.1f}% below trigger Rs.{trigger:.2f}); "
            f"monitor before breakout."
        )

    return {
        "setup_stage": setup_stage,
        "is_pre_breakout": is_pre_breakout,
        "is_late_entry": is_late_entry,
        "entry_window": entry_window,
        "breakout_trigger": trigger,
        "distance_to_breakout_pct": dist_pct,
        "week4_target": week4_target,
        "week4_target_low": week4_target_low,
        "week4_upside_pct": week4_upside_pct,
        "week4_upside_from_ltp_pct": week4_upside_from_ltp_pct,
        "full_pattern_target": full_pattern_target,
        "projected_stop_loss": stop_loss,
        "projected_rr": projected_rr,
        "readiness_score": readiness,
        "projection_summary": summary,
        "forming_evidence": forming_evidence[:5],
        "confirmation_status": confirmation_status,
        "daily_close_confirmed": daily_close_confirmed,
        "volume_confirmed": volume_confirmed,
        "retest_hold_confirmed": retest_hold_confirmed,
        "regime_ok": regime_ok,
    }


def enrich_patterns_with_projections(
    df: pd.DataFrame,
    patterns: List[Dict[str, Any]],
    symbol: str = "",
    live_price: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Attaches pre-breakout projection metadata to each detected pattern in-place."""
    if not patterns or df is None or df.empty:
        return patterns

    closes = df["CLOSE_PRICE"].astype(float)
    curr_close = float(live_price) if (live_price is not None and live_price > 0) else float(closes.iloc[-1])

    atr_14 = None
    if "ATR_14" in df and pd.notna(df["ATR_14"].iloc[-1]):
        atr_14 = float(df["ATR_14"].iloc[-1])

    rsi_14 = None
    if "RSI_14" in df and pd.notna(df["RSI_14"].iloc[-1]):
        rsi_14 = float(df["RSI_14"].iloc[-1])

    sma_50 = None
    if "SMA_50" in df and pd.notna(df["SMA_50"].iloc[-1]):
        sma_50 = float(df["SMA_50"].iloc[-1])
    elif len(closes) >= 50:
        sma_50 = float(closes.tail(50).mean())

    rvol = None
    ud_ratio = None
    if "VOLUME" in df and len(df) >= 20:
        vols = df["VOLUME"].astype(float)
        v20 = float(vols.tail(20).mean())
        if v20 > 0:
            rvol = float(vols.iloc[-1]) / v20
        diff_c = closes.diff()
        up_v = float(vols.where(diff_c > 0, 0.0).tail(20).sum())
        dn_v = float(vols.where(diff_c < 0, 0.0).tail(20).sum())
        if dn_v > 0:
            ud_ratio = up_v / dn_v

    ret_10d = None
    if len(closes) >= 11 and float(closes.iloc[-11]) > 0:
        ret_10d = ((curr_close - float(closes.iloc[-11])) / float(closes.iloc[-11])) * 100.0

    daily_close = float(closes.iloc[-1]) if len(closes) >= 1 else None
    prev_close = float(closes.iloc[-2]) if len(closes) >= 2 else None
    curr_low = float(df["LOW_PRICE"].iloc[-1]) if ("LOW_PRICE" in df and len(df) >= 1 and pd.notna(df["LOW_PRICE"].iloc[-1])) else None

    for p in patterns:
        proj = compute_pattern_projection(
            p,
            curr_close=curr_close,
            atr_14=atr_14,
            rsi_14=rsi_14,
            rvol=rvol,
            ud_ratio=ud_ratio,
            ret_10d=ret_10d,
            sma_50=sma_50,
            symbol=symbol,
            daily_close=daily_close,
            prev_close=prev_close,
            curr_low=curr_low,
        )
        p.update(proj)
    return patterns


def compute_atr_and_keltner(df: pd.DataFrame, period: int = 20) -> pd.DataFrame:
    """Computes True Range, ATR, Keltner Channels, RSI, and TTM Momentum."""
    df = df.copy()
    high = df['HIGH_PRICE']
    low = df['LOW_PRICE']
    close = df['CLOSE_PRICE']

    # True Range
    prev_close = close.shift(1).fillna(close)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    df['TR'] = tr
    df['ATR_14'] = wilder_atr(high, low, close, 14).fillna(tr)
    df['ATR_20'] = wilder_atr(high, low, close, period).fillna(tr)

    # 20 SMA & Bollinger Bands
    df['SMA_20'] = close.rolling(window=period).mean().fillna(close)
    std_20 = close.rolling(window=period).std().fillna(0)
    df['BB_UPPER'] = df['SMA_20'] + (std_20 * 2.0)
    df['BB_LOWER'] = df['SMA_20'] - (std_20 * 2.0)
    df['BB_WIDTH'] = (df['BB_UPPER'] - df['BB_LOWER']) / np.where(df['SMA_20'] > 0, df['SMA_20'], 1.0)
    denom = np.where((df['BB_UPPER'] - df['BB_LOWER']) > 0, (df['BB_UPPER'] - df['BB_LOWER']), 1e-6)
    df['BB_PCT_B'] = (close - df['BB_LOWER']) / denom

    # Keltner Channels (20 SMA, 1.5 * ATR_20)
    df['KC_UPPER'] = df['SMA_20'] + (df['ATR_20'] * 1.5)
    df['KC_LOWER'] = df['SMA_20'] - (df['ATR_20'] * 1.5)

    # TTM Squeeze Condition: Bollinger Bands strictly inside Keltner Channels
    df['IN_SQUEEZE'] = (df['BB_UPPER'] < df['KC_UPPER']) & (df['BB_LOWER'] > df['KC_LOWER'])

    # Momentum Oscillator for Squeeze Direction
    highest_20 = high.rolling(window=period).max()
    lowest_20 = low.rolling(window=period).min()
    donchian_mid = (highest_20 + lowest_20) / 2.0
    delta = close - ((donchian_mid + df['SMA_20']) / 2.0)
    df['TTM_MOMENTUM'] = delta.rolling(window=12).mean().fillna(0)

    # Standardized Wilder RSI (14) and ADX (14)
    if 'RSI_14' not in df:
        df['RSI_14'] = wilder_rsi(close, 14)
    if 'ADX_14' not in df:
        df['ADX_14'] = wilder_adx(high, low, close, 14)['ADX_14']

    return df


def extract_zigzag_swings(df: pd.DataFrame, delta_pct: float = 0.035) -> List[Dict[str, Any]]:
    """
    Extracts structural swing highs and lows using an ATR-adaptive ZigZag filter.
    Eliminates minor bar-to-bar noise and preserves major structural turning points.
    """
    if len(df) < 15:
        return []

    highs = df['HIGH_PRICE'].values
    lows = df['LOW_PRICE'].values
    closes = df['CLOSE_PRICE'].values
    volumes = df['VOLUME'].values if 'VOLUME' in df else np.zeros(len(df))
    dates = df['DATE'].astype(str).values if 'DATE' in df else [str(i) for i in range(len(df))]
    rsi_series = df['RSI_14'].values if 'RSI_14' in df else np.zeros(len(df))
    n = len(closes)

    atr_series = df['ATR_14'].values if 'ATR_14' in df else closes * 0.02
    swings = []

    trend = 0
    curr_high = highs[0]
    curr_high_idx = 0
    curr_low = lows[0]
    curr_low_idx = 0

    for i in range(1, n):
        threshold = max(closes[i] * delta_pct, atr_series[i] * 1.4)

        if trend >= 0:
            if highs[i] > curr_high:
                curr_high = highs[i]
                curr_high_idx = i
            elif curr_high - lows[i] >= threshold:
                swings.append({
                    "type": "high",
                    "idx": curr_high_idx,
                    "date": dates[curr_high_idx],
                    "price": float(curr_high),
                    "volume": float(volumes[curr_high_idx]),
                    "rsi": float(rsi_series[curr_high_idx]) if not np.isnan(rsi_series[curr_high_idx]) else 50.0
                })
                curr_low = lows[i]
                curr_low_idx = i
                trend = -1
        else:
            if lows[i] < curr_low:
                curr_low = lows[i]
                curr_low_idx = i
            elif highs[i] - curr_low >= threshold:
                swings.append({
                    "type": "low",
                    "idx": curr_low_idx,
                    "date": dates[curr_low_idx],
                    "price": float(curr_low),
                    "volume": float(volumes[curr_low_idx]),
                    "rsi": float(rsi_series[curr_low_idx]) if not np.isnan(rsi_series[curr_low_idx]) else 50.0
                })
                curr_high = highs[i]
                curr_high_idx = i
                trend = 1

    if trend == 1 and curr_high_idx > (swings[-1]["idx"] if swings else -1):
        swings.append({
            "type": "high",
            "idx": curr_high_idx,
            "date": dates[curr_high_idx],
            "price": float(curr_high),
            "volume": float(volumes[curr_high_idx]),
            "rsi": float(rsi_series[curr_high_idx]) if not np.isnan(rsi_series[curr_high_idx]) else 50.0
        })
    elif trend == -1 and curr_low_idx > (swings[-1]["idx"] if swings else -1):
        swings.append({
            "type": "low",
            "idx": curr_low_idx,
            "date": dates[curr_low_idx],
            "price": float(curr_low),
            "volume": float(volumes[curr_low_idx]),
            "rsi": float(rsi_series[curr_low_idx]) if not np.isnan(rsi_series[curr_low_idx]) else 50.0
        })

    return swings
