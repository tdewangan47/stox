"""
Standardized Technical Indicators, Relative Strength & NSE Price Helpers.

Provides canonical Wilder-smoothed RSI, ATR, and ADX, Mansfield Relative Strength
vs Nifty 50 (^NSEI), weekly multi-timeframe EMA trend classification, and NSE
equity tick-size snapping. Pure NumPy/Pandas with zero external I/O.
"""

import math
from typing import Dict, Any

import numpy as np
import pandas as pd


def wilder_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """
    Relative Strength Index with Wilder's smoothing: the first average is the simple mean of the first `period`
    changes, then avg = (previous_avg * (period - 1) + current) / period. NaN until `period` changes exist.
    A series with no losses is 100, and one with no movement at all is 50.
    """
    values = close.astype(float).to_numpy()
    out = np.full(len(values), np.nan)
    if len(values) <= period:
        return pd.Series(out, index=close.index)
    delta = np.diff(values)
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_gain = gain[:period].mean()
    avg_loss = loss[:period].mean()

    def _rsi(g: float, l: float) -> float:
        if l == 0:
            return 50.0 if g == 0 else 100.0
        return 100.0 - 100.0 / (1.0 + g / l)

    out[period] = _rsi(avg_gain, avg_loss)
    for i in range(period, len(delta)):
        avg_gain = (avg_gain * (period - 1) + gain[i]) / period
        avg_loss = (avg_loss * (period - 1) + loss[i]) / period
        out[i + 1] = _rsi(avg_gain, avg_loss)
    return pd.Series(out, index=close.index)


def wilder_atr(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 14,
) -> pd.Series:
    """
    True Range smoothed via Wilder's RMA:
    atr[period - 1] = mean(tr[:period]), then atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period.
    NaN before `period - 1`.
    """
    n = len(close)
    out = np.full(n, np.nan)
    if n < period or period <= 0:
        return pd.Series(out, index=close.index)

    h = high.astype(float)
    l = low.astype(float)
    c = close.astype(float)
    prev_close = c.shift(1)
    tr_vals = pd.concat(
        [h - l, (h - prev_close).abs(), (l - prev_close).abs()],
        axis=1,
    ).max(axis=1).to_numpy()

    atr = float(np.nanmean(tr_vals[:period]))
    out[period - 1] = atr
    for i in range(period, n):
        cur = tr_vals[i]
        if np.isfinite(cur):
            atr = (atr * (period - 1) + cur) / period
        out[i] = atr
    return pd.Series(out, index=close.index)


def wilder_adx(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 14,
) -> pd.DataFrame:
    """
    Average Directional Index (ADX), +DI, and -DI using Wilder's smoothing.
    Returns DataFrame with columns ['ADX_14', 'PLUS_DI_14', 'MINUS_DI_14'] indexed like `close`.
    """
    n = len(close)
    adx = np.full(n, np.nan)
    plus_di = np.full(n, np.nan)
    minus_di = np.full(n, np.nan)
    if n <= period or period <= 0:
        return pd.DataFrame(
            {"ADX_14": adx, "PLUS_DI_14": plus_di, "MINUS_DI_14": minus_di},
            index=close.index,
        )

    h = high.astype(float).to_numpy()
    l = low.astype(float).to_numpy()
    c = close.astype(float).to_numpy()

    tr = np.zeros(n)
    pdm = np.zeros(n)
    ndm = np.zeros(n)
    for i in range(1, n):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        up_move = h[i] - h[i - 1]
        down_move = l[i - 1] - l[i]
        pdm[i] = up_move if (up_move > down_move and up_move > 0) else 0.0
        ndm[i] = down_move if (down_move > up_move and down_move > 0) else 0.0

    dx = np.full(n, np.nan)
    sm_tr = float(np.sum(tr[1:period + 1]))
    sm_pdm = float(np.sum(pdm[1:period + 1]))
    sm_ndm = float(np.sum(ndm[1:period + 1]))

    for i in range(period, n):
        if i > period:
            sm_tr = sm_tr - (sm_tr / period) + tr[i]
            sm_pdm = sm_pdm - (sm_pdm / period) + pdm[i]
            sm_ndm = sm_ndm - (sm_ndm / period) + ndm[i]

        pdi = (100.0 * sm_pdm / sm_tr) if sm_tr > 0 else 0.0
        ndi = (100.0 * sm_ndm / sm_tr) if sm_tr > 0 else 0.0
        plus_di[i] = pdi
        minus_di[i] = ndi
        di_sum = pdi + ndi
        dx[i] = (100.0 * abs(pdi - ndi) / di_sum) if di_sum > 0 else 0.0

    if n >= 2 * period:
        adx_val = float(np.nanmean(dx[period:2 * period]))
        adx[2 * period - 1] = adx_val
        for i in range(2 * period, n):
            if np.isfinite(dx[i]):
                adx_val = (adx_val * (period - 1) + dx[i]) / period
            adx[i] = adx_val

    return pd.DataFrame(
        {"ADX_14": adx, "PLUS_DI_14": plus_di, "MINUS_DI_14": minus_di},
        index=close.index,
    )


def mansfield_relative_strength(
    stock_df: pd.DataFrame,
    bench_df: pd.DataFrame,
) -> Dict[str, Any]:
    """
    Computes Mansfield Relative Strength vs a benchmark index (e.g. Nifty 50 ^NSEI):
      RP = (Stock Close / Benchmark Close) * 100
      Mansfield RS = ((RP / SMA_N(RP)) - 1) * 100
    where N is 252 (1Y) if >=252 aligned bars, else 126 (6M) if >=126, else 60 (~3M).
    Returns None fields cleanly if fewer than 60 aligned trading days exist.
    """
    empty = {
        "mansfield_rs": None,
        "rs_63d_alpha_pct": None,
        "rs_rating": None,
        "benchmark_bars": 0,
    }
    if (
        stock_df is None
        or bench_df is None
        or stock_df.empty
        or bench_df.empty
        or "DATE" not in stock_df.columns
        or "CLOSE_PRICE" not in stock_df.columns
        or "DATE" not in bench_df.columns
        or "CLOSE_PRICE" not in bench_df.columns
    ):
        return empty

    s_df = stock_df[["DATE", "CLOSE_PRICE"]].copy()
    b_df = bench_df[["DATE", "CLOSE_PRICE"]].copy()
    s_df["_d"] = pd.to_datetime(s_df["DATE"], errors="coerce").dt.strftime("%Y-%m-%d")
    b_df["_d"] = pd.to_datetime(b_df["DATE"], errors="coerce").dt.strftime("%Y-%m-%d")
    s_df["_s"] = pd.to_numeric(s_df["CLOSE_PRICE"], errors="coerce")
    b_df["_b"] = pd.to_numeric(b_df["CLOSE_PRICE"], errors="coerce")

    s_df = s_df.dropna(subset=["_d", "_s"]).drop_duplicates(subset=["_d"], keep="last")
    b_df = b_df.dropna(subset=["_d", "_b"]).drop_duplicates(subset=["_d"], keep="last")

    merged = pd.merge(s_df[["_d", "_s"]], b_df[["_d", "_b"]], on="_d", how="inner")
    merged = merged[(merged["_s"] > 0) & (merged["_b"] > 0)].sort_values("_d").reset_index(drop=True)
    n_bars = len(merged)
    if n_bars < 60:
        return {**empty, "benchmark_bars": n_bars}

    rp = (merged["_s"] / merged["_b"]) * 100.0
    window = 252 if n_bars >= 252 else (126 if n_bars >= 126 else 60)
    sma_rp = float(rp.tail(window).mean())
    if sma_rp <= 0 or not np.isfinite(sma_rp):
        return {**empty, "benchmark_bars": n_bars}

    mrs = round(((float(rp.iloc[-1]) / sma_rp) - 1.0) * 100.0, 2)

    alpha_63d = None
    if n_bars >= 64:
        s_ret = (float(merged["_s"].iloc[-1]) / float(merged["_s"].iloc[-64]) - 1.0) * 100.0
        b_ret = (float(merged["_b"].iloc[-1]) / float(merged["_b"].iloc[-64]) - 1.0) * 100.0
        if np.isfinite(s_ret) and np.isfinite(b_ret):
            alpha_63d = round(s_ret - b_ret, 2)

    if mrs >= 8.0:
        rating = "Market Leader"
    elif mrs >= 2.0:
        rating = "Outperforming"
    elif mrs > -2.0:
        rating = "Inline"
    else:
        rating = "Lagging"

    return {
        "mansfield_rs": mrs,
        "rs_63d_alpha_pct": alpha_63d,
        "rs_rating": rating,
        "benchmark_bars": n_bars,
    }


def compute_weekly_trend(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Resamples daily OHLCV to W-FRI closing bars and computes 10-week & 30-week EMA
    (falling back to 20-week span if 20 <= weeks < 30, or `weeks` if 12 <= weeks < 20).
    Returns None fields if fewer than 12 weekly bars are available.
    """
    empty = {
        "weekly_trend": None,
        "weekly_ema_10": None,
        "weekly_ema_30": None,
        "weekly_bars": 0,
    }
    if df is None or df.empty or "DATE" not in df.columns or "CLOSE_PRICE" not in df.columns:
        return empty

    wdf = df[["DATE", "CLOSE_PRICE"]].copy()
    wdf["DATE"] = pd.to_datetime(wdf["DATE"], errors="coerce")
    wdf["CLOSE_PRICE"] = pd.to_numeric(wdf["CLOSE_PRICE"], errors="coerce")
    wdf = wdf.dropna(subset=["DATE", "CLOSE_PRICE"]).sort_values("DATE").set_index("DATE")
    if wdf.empty:
        return empty

    weekly = wdf["CLOSE_PRICE"].resample("W-FRI").last().dropna()
    n_weeks = len(weekly)
    if n_weeks < 12:
        return {**empty, "weekly_bars": n_weeks}

    ema_10 = float(weekly.ewm(span=10, adjust=False).mean().iloc[-1])
    slow_span = 30 if n_weeks >= 30 else (20 if n_weeks >= 20 else n_weeks)
    ema_30 = float(weekly.ewm(span=slow_span, adjust=False).mean().iloc[-1])
    last_w = float(weekly.iloc[-1])

    if last_w > ema_10 and ema_10 > ema_30:
        trend = "Bullish"
    elif last_w < ema_10 and ema_10 < ema_30:
        trend = "Bearish"
    else:
        trend = "Neutral"

    return {
        "weekly_trend": trend,
        "weekly_ema_10": round(ema_10, 2),
        "weekly_ema_30": round(ema_30, 2),
        "weekly_bars": n_weeks,
    }


def snap_nse_tick(price: float, direction: str = "nearest") -> float:
    """
    Snaps an NSE equity price to exchange tick size:
    Rs. 0.01 below Rs. 250.00, and Rs. 0.05 at/above Rs. 250.00.
    direction: "nearest" | "down" | "up".
    """
    val = float(price)
    if not math.isfinite(val) or val <= 0:
        return 0.0
    tick = 0.01 if val < 250.0 else 0.05
    if direction == "down":
        snapped = math.floor(val / tick + 1e-9) * tick
    elif direction == "up":
        snapped = math.ceil(val / tick - 1e-9) * tick
    else:
        snapped = round(val / tick) * tick
    return round(snapped, 2)


# ---------------------------------------------------------------------------
# Institutional & Smart Money Concepts (SMC) Indicators:
# EMA Stack, Rolling VWAP, Volume Profile, Order Flow, Fair Value Gap (FVG),
# Liquidity Sweep, and Supply & Demand Zones.
# ---------------------------------------------------------------------------


def compute_ema_stack(close: pd.Series) -> Dict[str, Any]:
    """Computes EMA 9, 21, 50, 200 and classifies institutional EMA stack alignment."""
    c = close.astype(float).dropna()
    if len(c) < 10:
        return {
            "ema_9": None, "ema_21": None, "ema_50": None, "ema_200": None,
            "alignment": "INSUFFICIENT_DATA", "above_ema_21": None, "above_ema_50": None,
        }

    ema9 = float(c.ewm(span=9, adjust=False).mean().iloc[-1])
    ema21 = float(c.ewm(span=21, adjust=False).mean().iloc[-1])
    ema50 = float(c.ewm(span=50, adjust=False).mean().iloc[-1]) if len(c) >= 50 else None
    ema200 = float(c.ewm(span=200, adjust=False).mean().iloc[-1]) if len(c) >= 200 else None
    last_c = float(c.iloc[-1])

    if ema50 is not None and ema200 is not None:
        if last_c > ema9 > ema21 > ema50 > ema200:
            alignment = "PERFECT_BULLISH_STACK"
        elif last_c > ema21 > ema50 and ema50 > ema200:
            alignment = "BULLISH_STACK"
        elif last_c < ema9 < ema21 < ema50 < ema200:
            alignment = "PERFECT_BEARISH_STACK"
        elif last_c < ema21 < ema50 and ema50 < ema200:
            alignment = "BEARISH_STACK"
        else:
            alignment = "MIXED"
    else:
        alignment = "BULLISH_STACK" if last_c > ema9 > ema21 else ("BEARISH_STACK" if last_c < ema9 < ema21 else "MIXED")

    return {
        "ema_9": round(ema9, 2),
        "ema_21": round(ema21, 2),
        "ema_50": round(ema50, 2) if ema50 is not None else None,
        "ema_200": round(ema200, 2) if ema200 is not None else None,
        "alignment": alignment,
        "above_ema_21": last_c > ema21,
        "above_ema_50": (last_c > ema50) if ema50 is not None else None,
    }


def compute_vwap(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    window: int = 20,
) -> Dict[str, Any]:
    """Computes rolling institutional VWAP (default 20 sessions) with ±1σ and ±2σ bands."""
    n = len(close)
    if n < 5:
        return {"vwap": None, "upper_1sd": None, "lower_1sd": None, "pct_diff": None, "position": "UNKNOWN"}

    w = min(window, n)
    tp = ((high.astype(float) + low.astype(float) + close.astype(float)) / 3.0).iloc[-w:].to_numpy()
    vol = volume.astype(float).fillna(0.0).clip(lower=0.0).iloc[-w:].to_numpy()
    total_vol = float(np.sum(vol))
    if total_vol <= 0:
        vwap_val = float(np.mean(tp))
        std_val = float(np.std(tp))
    else:
        vwap_val = float(np.sum(tp * vol) / total_vol)
        var_val = float(np.sum(vol * (tp - vwap_val) ** 2) / total_vol)
        std_val = math.sqrt(max(0.0, var_val))

    last_c = float(close.astype(float).iloc[-1])
    pct_diff = ((last_c - vwap_val) / vwap_val * 100.0) if vwap_val > 0 else 0.0

    if last_c > vwap_val + std_val:
        pos = "EXTENDED_ABOVE_VWAP"
    elif last_c >= vwap_val:
        pos = "ABOVE_VWAP"
    elif last_c < vwap_val - std_val:
        pos = "EXTENDED_BELOW_VWAP"
    else:
        pos = "BELOW_VWAP"

    return {
        "window": w,
        "vwap": round(vwap_val, 2),
        "upper_1sd": round(vwap_val + std_val, 2),
        "lower_1sd": round(vwap_val - std_val, 2),
        "upper_2sd": round(vwap_val + 2.0 * std_val, 2),
        "lower_2sd": round(vwap_val - 2.0 * std_val, 2),
        "pct_diff": round(pct_diff, 2),
        "position": pos,
    }


def compute_volume_profile(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    lookback: int = 60,
    bins: int = 24,
) -> Dict[str, Any]:
    """
    Computes Volume Profile over the last `lookback` sessions:
    Point of Control (POC), 70% Value Area High/Low (VAH/VAL), and top High-Volume Nodes (HVN).
    """
    n = len(close)
    if n < 10:
        return {"poc": None, "vah": None, "val": None, "position": "UNKNOWN", "hvn_levels": []}

    w = min(lookback, n)
    h = high.astype(float).iloc[-w:].to_numpy()
    l = low.astype(float).iloc[-w:].to_numpy()
    c = close.astype(float).iloc[-w:].to_numpy()
    v = volume.astype(float).fillna(0.0).clip(lower=0.0).iloc[-w:].to_numpy()

    p_min = float(np.nanmin(l))
    p_max = float(np.nanmax(h))
    if not (math.isfinite(p_min) and math.isfinite(p_max)) or p_max <= p_min:
        return {"poc": round(float(c[-1]), 2), "vah": None, "val": None, "position": "INSIDE_VA", "hvn_levels": []}

    edges = np.linspace(p_min, p_max, bins + 1)
    centers = 0.5 * (edges[:-1] + edges[1:])
    tp = (h + l + c) / 3.0
    bin_idx = np.clip(np.digitize(tp, edges) - 1, 0, bins - 1)
    vol_by_bin = np.zeros(bins, dtype=float)
    np.add.at(vol_by_bin, bin_idx, v)

    total_vol = float(np.sum(vol_by_bin))
    if total_vol <= 0:
        return {"poc": round(float(c[-1]), 2), "vah": None, "val": None, "position": "INSIDE_VA", "hvn_levels": []}

    poc_idx = int(np.argmax(vol_by_bin))
    poc_price = float(centers[poc_idx])

    # Expand outward from POC until 70% of total volume is captured (Value Area)
    target_vol = 0.70 * total_vol
    acc_vol = float(vol_by_bin[poc_idx])
    lo_idx = poc_idx
    hi_idx = poc_idx
    while acc_vol < target_vol and (lo_idx > 0 or hi_idx < bins - 1):
        left_v = vol_by_bin[lo_idx - 1] if lo_idx > 0 else -1.0
        right_v = vol_by_bin[hi_idx + 1] if hi_idx < bins - 1 else -1.0
        if right_v >= left_v:
            hi_idx += 1
            acc_vol += float(vol_by_bin[hi_idx])
        else:
            lo_idx -= 1
            acc_vol += float(vol_by_bin[lo_idx])

    val_price = float(edges[lo_idx])
    vah_price = float(edges[hi_idx + 1])
    last_c = float(c[-1])

    if last_c > vah_price:
        pos = "ABOVE_VA"
    elif last_c < val_price:
        pos = "BELOW_VA"
    else:
        pos = "INSIDE_VA"

    top_bins = np.argsort(vol_by_bin)[::-1][:3]
    hvn_levels = [round(float(centers[i]), 2) for i in top_bins if vol_by_bin[i] > 0]

    return {
        "lookback": w,
        "poc": round(poc_price, 2),
        "vah": round(vah_price, 2),
        "val": round(val_price, 2),
        "position": pos,
        "hvn_levels": hvn_levels,
    }


def compute_order_flow(
    open_: pd.Series,
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    window: int = 20,
) -> Dict[str, Any]:
    """
    Computes daily OHLCV Order Flow proxy:
    - Bar Delta = ((close - open) / max(high - low, eps)) * volume
    - Cumulative Volume Delta (CVD) over 5D & 20D
    - Buy Pressure % and Absorption detection (high volume + small body near lows/highs).
    """
    n = len(close)
    if n < 10:
        return {"buy_pressure_pct": 50.0, "cvd_trend": "NEUTRAL", "absorption": "NONE"}

    w = min(window, n)
    o = open_.astype(float).iloc[-w:].to_numpy()
    h = high.astype(float).iloc[-w:].to_numpy()
    l = low.astype(float).iloc[-w:].to_numpy()
    c = close.astype(float).iloc[-w:].to_numpy()
    v = volume.astype(float).fillna(0.0).clip(lower=0.0).iloc[-w:].to_numpy()

    rng = np.maximum(h - l, 1e-9)
    delta = ((c - o) / rng) * v
    buy_vol = np.where(delta > 0, delta, 0.0)
    sell_vol = np.where(delta < 0, -delta, 0.0)

    total_abs = float(np.sum(buy_vol) + np.sum(sell_vol))
    buy_pressure = (float(np.sum(buy_vol)) / total_abs * 100.0) if total_abs > 0 else 50.0

    net_5d = float(np.sum(delta[-5:]))
    net_20d = float(np.sum(delta))

    if buy_pressure >= 58.0 and net_5d > 0:
        cvd_trend = "ACCUMULATION"
    elif buy_pressure <= 42.0 and net_5d < 0:
        cvd_trend = "DISTRIBUTION"
    else:
        cvd_trend = "NEUTRAL"

    # Absorption check on last 3 bars: volume >= 1.4x avg with close in upper/lower 35% of range
    avg_v = float(np.mean(v[:-1])) if len(v) > 1 else float(np.mean(v))
    absorption = "NONE"
    if avg_v > 0:
        for idx in (-1, -2, -3):
            if abs(idx) > len(v):
                continue
            if v[idx] >= 1.4 * avg_v:
                close_pos = (c[idx] - l[idx]) / rng[idx]
                body_ratio = abs(c[idx] - o[idx]) / rng[idx]
                if close_pos >= 0.65 and body_ratio <= 0.45:
                    absorption = "BULLISH_ABSORPTION"
                    break
                if close_pos <= 0.35 and body_ratio <= 0.45:
                    absorption = "BEARISH_ABSORPTION"
                    break

    return {
        "buy_pressure_pct": round(buy_pressure, 1),
        "net_delta_5d": round(net_5d, 0),
        "net_delta_20d": round(net_20d, 0),
        "cvd_trend": cvd_trend,
        "absorption": absorption,
    }


def detect_fair_value_gaps(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    lookback: int = 40,
) -> Dict[str, Any]:
    """
    Detects active (unfilled) 3-candle Fair Value Gaps (FVGs) over the last `lookback` bars:
    - Bullish FVG: low[i] > high[i-2] (unfilled if subsequent bars haven't traded below high[i-2])
    - Bearish FVG: high[i] < low[i-2] (unfilled if subsequent bars haven't traded above low[i-2])
    """
    n = len(close)
    if n < 5:
        return {"active_bullish_count": 0, "active_bearish_count": 0, "nearest_bullish": None, "nearest_bearish": None}

    w = min(lookback, n)
    h = high.astype(float).iloc[-w:].to_numpy()
    l = low.astype(float).iloc[-w:].to_numpy()
    last_c = float(close.astype(float).iloc[-1])

    bull_fvgs = []
    bear_fvgs = []
    for i in range(2, w):
        # Bullish FVG
        if l[i] > h[i - 2]:
            gap_low = float(h[i - 2])
            gap_high = float(l[i])
            gap_pct = (gap_high - gap_low) / max(gap_low, 1e-9) * 100.0
            if gap_pct >= 0.25:
                subsequent_min = float(np.min(l[i + 1 :])) if i + 1 < w else last_c
                if subsequent_min > gap_low:  # still at least partially unfilled
                    bull_fvgs.append({"low": round(gap_low, 2), "high": round(gap_high, 2), "bars_ago": w - 1 - i})
        # Bearish FVG
        elif h[i] < l[i - 2]:
            gap_low = float(h[i])
            gap_high = float(l[i - 2])
            gap_pct = (gap_high - gap_low) / max(gap_low, 1e-9) * 100.0
            if gap_pct >= 0.25:
                subsequent_max = float(np.max(h[i + 1 :])) if i + 1 < w else last_c
                if subsequent_max < gap_high:  # still at least partially unfilled
                    bear_fvgs.append({"low": round(gap_low, 2), "high": round(gap_high, 2), "bars_ago": w - 1 - i})

    nearest_bull = min(bull_fvgs, key=lambda g: abs(last_c - g["high"])) if bull_fvgs else None
    nearest_bear = min(bear_fvgs, key=lambda g: abs(last_c - g["low"])) if bear_fvgs else None

    return {
        "active_bullish_count": len(bull_fvgs),
        "active_bearish_count": len(bear_fvgs),
        "nearest_bullish": nearest_bull,
        "nearest_bearish": nearest_bear,
    }


def detect_liquidity_sweeps(
    open_: pd.Series,
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    lookback: int = 20,
    recent_bars: int = 5,
) -> Dict[str, Any]:
    """
    Detects recent Liquidity Sweeps (stop hunts) within the last `recent_bars` sessions:
    - Bullish Sweep: bar low pierces prior `lookback`-bar swing low, then closes back above it.
    - Bearish Sweep: bar high pierces prior `lookback`-bar swing high, then closes back below it.
    """
    n = len(close)
    if n < lookback + recent_bars + 2:
        return {"signal": "NONE", "swept_level": None, "bars_ago": None}

    h = high.astype(float).to_numpy()
    l = low.astype(float).to_numpy()
    c = close.astype(float).to_numpy()

    for offset in range(1, recent_bars + 1):
        idx = n - offset
        prior_low = float(np.min(l[idx - lookback : idx]))
        prior_high = float(np.max(h[idx - lookback : idx]))
        if l[idx] < prior_low and c[idx] > prior_low:
            return {"signal": "BULLISH_LIQUIDITY_SWEEP", "swept_level": round(prior_low, 2), "bars_ago": offset - 1}
        if h[idx] > prior_high and c[idx] < prior_high:
            return {"signal": "BEARISH_LIQUIDITY_SWEEP", "swept_level": round(prior_high, 2), "bars_ago": offset - 1}

    return {"signal": "NONE", "swept_level": None, "bars_ago": None}


def detect_supply_demand_zones(
    open_: pd.Series,
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    lookback: int = 60,
) -> Dict[str, Any]:
    """
    Detects institutional Supply & Demand zones (origin base candles before strong
    >= 1.8x ATR impulse moves with >= 1.2x avg volume) over the last `lookback` sessions.
    """
    n = len(close)
    if n < 25:
        return {"nearest_demand": None, "nearest_supply": None, "in_zone": "NONE"}

    atr_s = wilder_atr(high, low, close, period=14)
    w = min(lookback, n - 1)
    o = open_.astype(float).iloc[-w:].to_numpy()
    h = high.astype(float).iloc[-w:].to_numpy()
    l = low.astype(float).iloc[-w:].to_numpy()
    c = close.astype(float).iloc[-w:].to_numpy()
    v = volume.astype(float).fillna(0.0).iloc[-w:].to_numpy()
    atr = atr_s.iloc[-w:].to_numpy()
    avg_v = float(np.nanmean(v)) if len(v) else 0.0
    last_c = float(c[-1])

    demand_zones = []
    supply_zones = []

    for i in range(1, w - 1):
        cur_atr = float(atr[i]) if np.isfinite(atr[i]) and atr[i] > 0 else None
        if cur_atr is None:
            continue
        move = c[i] - o[i]
        vol_ok = avg_v <= 0 or v[i] >= 1.2 * avg_v
        if move >= 1.8 * cur_atr and vol_ok:
            z_low = round(float(l[i - 1]), 2)
            z_high = round(float(max(o[i - 1], c[i - 1])), 2)
            if z_high >= z_low:
                demand_zones.append({"low": z_low, "high": z_high, "bars_ago": w - 1 - i})
        elif move <= -1.8 * cur_atr and vol_ok:
            z_low = round(float(min(o[i - 1], c[i - 1])), 2)
            z_high = round(float(h[i - 1]), 2)
            if z_high >= z_low:
                supply_zones.append({"low": z_low, "high": z_high, "bars_ago": w - 1 - i})

    below_demands = [z for z in demand_zones if z["low"] <= last_c * 1.02]
    above_supplies = [z for z in supply_zones if z["high"] >= last_c * 0.98]

    nearest_demand = min(below_demands, key=lambda z: abs(last_c - z["high"])) if below_demands else None
    nearest_supply = min(above_supplies, key=lambda z: abs(last_c - z["low"])) if above_supplies else None

    in_zone = "NONE"
    if nearest_demand and nearest_demand["low"] <= last_c <= nearest_demand["high"] * 1.015:
        in_zone = "AT_DEMAND_ZONE"
    elif nearest_supply and nearest_supply["low"] * 0.985 <= last_c <= nearest_supply["high"]:
        in_zone = "AT_SUPPLY_ZONE"

    return {
        "nearest_demand": nearest_demand,
        "nearest_supply": nearest_supply,
        "in_zone": in_zone,
    }


def compute_smc_bundle(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Computes all 7 institutional / SMC indicators from an OHLCV DataFrame
    (supports uppercase `OPEN_PRICE`/`CLOSE_PRICE` or lowercase `open`/`close`).
    """
    o = df["OPEN_PRICE"] if "OPEN_PRICE" in df.columns else df["open"]
    h = df["HIGH_PRICE"] if "HIGH_PRICE" in df.columns else df["high"]
    l = df["LOW_PRICE"] if "LOW_PRICE" in df.columns else df["low"]
    c = df["CLOSE_PRICE"] if "CLOSE_PRICE" in df.columns else df["close"]
    v = df["VOLUME"] if "VOLUME" in df.columns else (df["volume"] if "volume" in df.columns else pd.Series(0.0, index=df.index))

    ema = compute_ema_stack(c)
    vwap = compute_vwap(h, l, c, v)
    vp = compute_volume_profile(h, l, c, v)
    of = compute_order_flow(o, h, l, c, v)
    fvg = detect_fair_value_gaps(h, l, c)
    sweep = detect_liquidity_sweeps(o, h, l, c, v)
    sd = detect_supply_demand_zones(o, h, l, c, v)

    # Deterministic SMC Confluence Score (0-100)
    score = 50.0
    if "BULLISH" in ema["alignment"]:
        score += 12.0
    elif "BEARISH" in ema["alignment"]:
        score -= 12.0

    if vwap["position"] in ("ABOVE_VWAP", "EXTENDED_ABOVE_VWAP"):
        score += 8.0
    elif vwap["position"] in ("BELOW_VWAP", "EXTENDED_BELOW_VWAP"):
        score -= 8.0

    if vp["position"] == "ABOVE_VA":
        score += 7.0
    elif vp["position"] == "BELOW_VA":
        score -= 7.0

    if of["cvd_trend"] == "ACCUMULATION":
        score += 10.0
    elif of["cvd_trend"] == "DISTRIBUTION":
        score -= 10.0

    if sweep["signal"] == "BULLISH_LIQUIDITY_SWEEP":
        score += 10.0
    elif sweep["signal"] == "BEARISH_LIQUIDITY_SWEEP":
        score -= 10.0

    if sd["in_zone"] == "AT_DEMAND_ZONE":
        score += 8.0
    elif sd["in_zone"] == "AT_SUPPLY_ZONE":
        score -= 8.0

    if fvg["active_bullish_count"] > fvg["active_bearish_count"]:
        score += 5.0
    elif fvg["active_bearish_count"] > fvg["active_bullish_count"]:
        score -= 5.0

    score = round(min(100.0, max(0.0, score)), 1)
    bias = "BULLISH" if score >= 62.0 else ("BEARISH" if score <= 38.0 else "NEUTRAL")

    return {
        "smc_score": score,
        "smc_bias": bias,
        "ema_stack": ema,
        "vwap": vwap,
        "volume_profile": vp,
        "order_flow": of,
        "fair_value_gaps": fvg,
        "liquidity_sweep": sweep,
        "supply_demand": sd,
    }
