"""Leak-free, point-in-time feature generator for Stox ML Prediction Engine.

All features at date `t` strictly depend only on information available at `<= t`.
Designed for both fast batch training over `storage/candles.parquet` and
sub-5ms single-symbol inference with 100% train/serve parity.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import duckdb
import numpy as np
import pandas as pd

DEFAULT_CANDLES_PATH = Path("storage/candles.parquet")
DEFAULT_SYMBOLS_PATH = Path("storage/symbols.parquet")

# Default liquidity thresholds (Task 1.4)
MIN_AVG_TURNOVER_INR = 50_000_000.0  # ₹5 Cr daily turnover
MIN_CLOSE_PRICE = 20.0               # ₹20 minimum price
MIN_CANDLE_COUNT = 250               # >= 250 trading days (~1 year)

FEATURE_COLUMNS: list[str] = [
    # Trend (8)
    "close_sma20_ratio",
    "close_sma50_ratio",
    "close_sma200_ratio",
    "sma50_sma200_ratio",
    "sma20_sma50_ratio",
    "sma50_slope_20d",
    "dist_52w_high",
    "dist_52w_low",
    # Momentum (10)
    "ret_5d",
    "ret_10d",
    "ret_20d",
    "ret_63d",
    "ret_126d",
    "rsi_14",
    "macd_hist_pct",
    "adx_14",
    "di_diff_14",
    "di_ratio_14",
    # Relative Strength (4)
    "rs_20d_vs_mkt",
    "rs_63d_vs_mkt",
    "sector_rs_20d",
    "sector_rs_63d",
    # Volatility & Contraction (6)
    "atr_14_pct",
    "atr_contraction",
    "bb_width_20",
    "bb_pos_20",
    "range_contraction_10_20",
    "intraday_range_pct",
    # Volume & Delivery (5)
    "rvol_20",
    "vol_up_down_ratio_20",
    "turnover_log",
    "delivery_pct",
    "delivery_ratio_20",
    # Market Regime (5)
    "breadth_50",
    "breadth_20",
    "market_ret_20d",
    "market_ret_63d",
    "market_vol_20d",
]

_EPS = 1e-9


def _wilder_ewm(series: pd.Series, period: int) -> pd.Series:
    """Wilder's exponential smoothing (alpha = 1 / period), strictly causal."""
    return series.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def _compute_rsi_14(close: pd.Series) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = _wilder_ewm(gain, 14)
    avg_loss = _wilder_ewm(loss, 14)
    rs = avg_gain / (avg_loss + _EPS)
    return 100.0 - (100.0 / (1.0 + rs))


def _compute_adx_di(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    """Compute causal ATR(period), ADX(period), +DI, -DI."""
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)

    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    plus_dm_s = pd.Series(plus_dm, index=high.index, dtype=np.float64)
    minus_dm_s = pd.Series(minus_dm, index=high.index, dtype=np.float64)

    atr = _wilder_ewm(tr, period)
    plus_di = 100.0 * _wilder_ewm(plus_dm_s, period) / (atr + _EPS)
    minus_di = 100.0 * _wilder_ewm(minus_dm_s, period) / (atr + _EPS)

    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di + _EPS)
    adx = _wilder_ewm(dx, period)
    return atr, adx, plus_di, minus_di


def compute_symbol_features(
    df: pd.DataFrame,
    market_regime: Optional[pd.DataFrame] = None,
    sector_returns: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """Compute all 38 point-in-time features for a single symbol's OHLCV DataFrame.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain columns: `date`, `open`, `high`, `low`, `close`, `volume`.
        Optional column: `delivery_pct`.
        Will be sorted ascending by `date` if not already sorted.
    market_regime : pd.DataFrame, optional
        Indexed by `date` (or containing a `date` column) with columns:
        `breadth_50`, `breadth_20`, `market_ret_20d`, `market_ret_63d`, `market_vol_20d`.
    sector_returns : pd.DataFrame, optional
        Indexed by `date` (or containing a `date` column) with columns:
        `sector_ret_20d`, `sector_ret_63d` for this symbol's sector.

    Returns
    -------
    pd.DataFrame
        Copy of `df` with `atr_14` and all `FEATURE_COLUMNS` appended.
    """
    if df.empty:
        out = df.copy()
        for col in ["atr_14"] + FEATURE_COLUMNS:
            out[col] = np.nan
        return out

    out = df.sort_values("date").reset_index(drop=True).copy()

    close = out["close"].astype(np.float64)
    high = out["high"].astype(np.float64)
    low = out["low"].astype(np.float64)
    vol = out["volume"].astype(np.float64)

    # --- Trend ---
    sma20 = close.rolling(20, min_periods=20).mean()
    sma50 = close.rolling(50, min_periods=50).mean()
    sma200 = close.rolling(200, min_periods=200).mean()

    out["close_sma20_ratio"] = close / (sma20 + _EPS) - 1.0
    out["close_sma50_ratio"] = close / (sma50 + _EPS) - 1.0
    out["close_sma200_ratio"] = close / (sma200 + _EPS) - 1.0
    out["sma50_sma200_ratio"] = sma50 / (sma200 + _EPS) - 1.0
    out["sma20_sma50_ratio"] = sma20 / (sma50 + _EPS) - 1.0
    out["sma50_slope_20d"] = sma50 / (sma50.shift(20) + _EPS) - 1.0

    high_52w = high.rolling(252, min_periods=60).max()
    low_52w = low.rolling(252, min_periods=60).min()
    out["dist_52w_high"] = close / (high_52w + _EPS) - 1.0
    out["dist_52w_low"] = close / (low_52w + _EPS) - 1.0

    # --- Momentum ---
    out["ret_5d"] = close.pct_change(5)
    out["ret_10d"] = close.pct_change(10)
    out["ret_20d"] = close.pct_change(20)
    out["ret_63d"] = close.pct_change(63)
    out["ret_126d"] = close.pct_change(126)

    out["rsi_14"] = _compute_rsi_14(close)

    ema12 = close.ewm(span=12, adjust=False, min_periods=12).mean()
    ema26 = close.ewm(span=26, adjust=False, min_periods=26).mean()
    macd = ema12 - ema26
    macd_sig = macd.ewm(span=9, adjust=False, min_periods=9).mean()
    out["macd_hist_pct"] = (macd - macd_sig) / (close + _EPS)

    atr14, adx14, plus_di, minus_di = _compute_adx_di(high, low, close, period=14)
    out["atr_14"] = atr14
    out["adx_14"] = adx14
    out["di_diff_14"] = (plus_di - minus_di) / 100.0
    out["di_ratio_14"] = plus_di / (plus_di + minus_di + _EPS)

    # --- Volatility & Contraction ---
    out["atr_14_pct"] = atr14 / (close + _EPS)
    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    atr50 = _wilder_ewm(tr, 50)
    out["atr_contraction"] = atr14 / (atr50 + _EPS)

    std20 = close.rolling(20, min_periods=20).std()
    out["bb_width_20"] = (4.0 * std20) / (sma20 + _EPS)
    out["bb_pos_20"] = (close - (sma20 - 2.0 * std20)) / (4.0 * std20 + _EPS)

    range10 = high.rolling(10, min_periods=10).max() - low.rolling(10, min_periods=10).min()
    range20 = high.rolling(20, min_periods=20).max() - low.rolling(20, min_periods=20).min()
    out["range_contraction_10_20"] = range10 / (range20 + _EPS)
    out["intraday_range_pct"] = (high - low) / (close + _EPS)

    # --- Volume & Delivery ---
    vol_sma20 = vol.rolling(20, min_periods=20).mean()
    out["rvol_20"] = vol / (vol_sma20 + _EPS)

    daily_ret = close.pct_change()
    up_vol = pd.Series(np.where(daily_ret >= 0, vol, 0.0), index=out.index)
    dn_vol = pd.Series(np.where(daily_ret < 0, vol, 0.0), index=out.index)
    up_vol_20 = up_vol.rolling(20, min_periods=20).sum()
    dn_vol_20 = dn_vol.rolling(20, min_periods=20).sum()
    out["vol_up_down_ratio_20"] = np.log1p(up_vol_20) - np.log1p(dn_vol_20)

    turnover_20 = (close * vol).rolling(20, min_periods=20).mean()
    out["turnover_log"] = np.log1p(turnover_20.clip(lower=0.0))

    if "delivery_pct" in out.columns:
        deliv = pd.to_numeric(out["delivery_pct"], errors="coerce").astype(np.float64)
        deliv_sma20 = deliv.rolling(20, min_periods=5).mean()
        out["delivery_pct"] = deliv
        out["delivery_ratio_20"] = deliv / (deliv_sma20 + _EPS)
    else:
        out["delivery_pct"] = np.nan
        out["delivery_ratio_20"] = np.nan

    # --- Market Regime & Relative Strength ---
    if market_regime is not None and not market_regime.empty:
        mr = market_regime
        if "date" in mr.columns:
            mr = mr.set_index("date")
        for col in [
            "breadth_50",
            "breadth_20",
            "market_ret_20d",
            "market_ret_63d",
            "market_vol_20d",
        ]:
            out[col] = out["date"].map(mr[col]) if col in mr.columns else np.nan
    else:
        for col in [
            "breadth_50",
            "breadth_20",
            "market_ret_20d",
            "market_ret_63d",
            "market_vol_20d",
        ]:
            out[col] = np.nan

    out["rs_20d_vs_mkt"] = out["ret_20d"] - out["market_ret_20d"]
    out["rs_63d_vs_mkt"] = out["ret_63d"] - out["market_ret_63d"]

    if sector_returns is not None and not sector_returns.empty:
        sr = sector_returns
        if "date" in sr.columns:
            sr = sr.set_index("date")
        sec_20 = out["date"].map(sr["sector_ret_20d"]) if "sector_ret_20d" in sr.columns else np.nan
        sec_63 = out["date"].map(sr["sector_ret_63d"]) if "sector_ret_63d" in sr.columns else np.nan
        out["sector_rs_20d"] = out["ret_20d"] - sec_20
        out["sector_rs_63d"] = out["ret_63d"] - sec_63
    else:
        out["sector_rs_20d"] = np.nan
        out["sector_rs_63d"] = np.nan

    return out


def compute_market_regime(df: pd.DataFrame) -> pd.DataFrame:
    """Compute daily point-in-time market breadth, returns, and volatility across a panel.

    Expects `df` with columns `symbol`, `date`, `close`, sorted by `symbol, date`.
    Each date `t` aggregates only values computed at `<= t`.
    """
    panel = df[["symbol", "date", "close"]].sort_values(["symbol", "date"]).reset_index(drop=True)
    g = panel.groupby("symbol", sort=False)["close"]

    sma20 = g.rolling(20, min_periods=20).mean().reset_index(level=0, drop=True)
    sma50 = g.rolling(50, min_periods=50).mean().reset_index(level=0, drop=True)
    ret_1d = g.pct_change(1)
    ret_20d = g.pct_change(20)
    ret_63d = g.pct_change(63)

    panel["above_20"] = (panel["close"] > sma20).where(sma20.notna())
    panel["above_50"] = (panel["close"] > sma50).where(sma50.notna())
    panel["ret_20d"] = ret_20d
    panel["ret_63d"] = ret_63d
    panel["ret_1d"] = ret_1d
    panel["vol_20d"] = (
        panel.groupby("symbol", sort=False)["ret_1d"]
        .rolling(20, min_periods=20)
        .std()
        .reset_index(level=0, drop=True)
    )

    agg = panel.groupby("date", sort=True).agg(
        breadth_50=("above_50", "mean"),
        breadth_20=("above_20", "mean"),
        market_ret_20d=("ret_20d", "median"),
        market_ret_63d=("ret_63d", "median"),
        market_vol_20d=("vol_20d", "median"),
    )
    return agg


def _compute_sector_returns_df(
    df: pd.DataFrame, sector_map: dict[str, str]
) -> pd.DataFrame:
    """Compute daily median 20D & 63D returns per sector (point-in-time) as a DataFrame."""
    if not sector_map:
        return pd.DataFrame(columns=["sector", "date", "sector_ret_20d", "sector_ret_63d"])

    panel = df[["symbol", "date", "close"]].sort_values(["symbol", "date"]).reset_index(drop=True)
    panel["sector"] = panel["symbol"].map(sector_map)
    panel = panel.dropna(subset=["sector"])
    panel = panel[panel["sector"] != ""]
    if panel.empty:
        return pd.DataFrame(columns=["sector", "date", "sector_ret_20d", "sector_ret_63d"])

    g = panel.groupby("symbol", sort=False)["close"]
    panel["ret_20d"] = g.pct_change(20)
    panel["ret_63d"] = g.pct_change(63)

    sec_agg = (
        panel.groupby(["sector", "date"], sort=True)
        .agg(sector_ret_20d=("ret_20d", "median"), sector_ret_63d=("ret_63d", "median"))
        .reset_index()
    )
    return sec_agg


def _compute_panel_features(
    df: pd.DataFrame,
    market_regime: pd.DataFrame,
    sector_map: dict[str, str],
) -> pd.DataFrame:
    """Vectorized Cython-accelerated feature computation across the entire panel."""
    out = df.sort_values(["symbol", "date"]).reset_index(drop=True).copy()
    sym = out["symbol"]

    close = out["close"].astype(np.float64)
    high = out["high"].astype(np.float64)
    low = out["low"].astype(np.float64)
    vol = out["volume"].astype(np.float64)

    g_close = close.groupby(sym, sort=False)
    g_high = high.groupby(sym, sort=False)
    g_low = low.groupby(sym, sort=False)
    g_vol = vol.groupby(sym, sort=False)

    # --- Trend ---
    sma20 = g_close.rolling(20, min_periods=20).mean().reset_index(level=0, drop=True)
    sma50 = g_close.rolling(50, min_periods=50).mean().reset_index(level=0, drop=True)
    sma200 = g_close.rolling(200, min_periods=200).mean().reset_index(level=0, drop=True)

    out["close_sma20_ratio"] = close / (sma20 + _EPS) - 1.0
    out["close_sma50_ratio"] = close / (sma50 + _EPS) - 1.0
    out["close_sma200_ratio"] = close / (sma200 + _EPS) - 1.0
    out["sma50_sma200_ratio"] = sma50 / (sma200 + _EPS) - 1.0
    out["sma20_sma50_ratio"] = sma20 / (sma50 + _EPS) - 1.0
    sma50_prev20 = sma50.groupby(sym, sort=False).shift(20)
    out["sma50_slope_20d"] = sma50 / (sma50_prev20 + _EPS) - 1.0

    high_52w = g_high.rolling(252, min_periods=60).max().reset_index(level=0, drop=True)
    low_52w = g_low.rolling(252, min_periods=60).min().reset_index(level=0, drop=True)
    out["dist_52w_high"] = close / (high_52w + _EPS) - 1.0
    out["dist_52w_low"] = close / (low_52w + _EPS) - 1.0

    # --- Momentum ---
    out["ret_5d"] = g_close.pct_change(5)
    out["ret_10d"] = g_close.pct_change(10)
    out["ret_20d"] = g_close.pct_change(20)
    out["ret_63d"] = g_close.pct_change(63)
    out["ret_126d"] = g_close.pct_change(126)

    delta = g_close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.groupby(sym, sort=False).ewm(alpha=1.0 / 14, adjust=False, min_periods=14).mean().reset_index(level=0, drop=True)
    avg_loss = loss.groupby(sym, sort=False).ewm(alpha=1.0 / 14, adjust=False, min_periods=14).mean().reset_index(level=0, drop=True)
    out["rsi_14"] = 100.0 - (100.0 / (1.0 + avg_gain / (avg_loss + _EPS)))

    ema12 = g_close.ewm(span=12, adjust=False, min_periods=12).mean().reset_index(level=0, drop=True)
    ema26 = g_close.ewm(span=26, adjust=False, min_periods=26).mean().reset_index(level=0, drop=True)
    macd = ema12 - ema26
    macd_sig = macd.groupby(sym, sort=False).ewm(span=9, adjust=False, min_periods=9).mean().reset_index(level=0, drop=True)
    out["macd_hist_pct"] = (macd - macd_sig) / (close + _EPS)

    prev_close = g_close.shift(1)
    tr = np.maximum(high - low, np.maximum((high - prev_close).abs(), (low - prev_close).abs()))
    up_move = g_high.diff()
    down_move = -g_low.diff()
    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=out.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=out.index)

    atr14 = tr.groupby(sym, sort=False).ewm(alpha=1.0 / 14, adjust=False, min_periods=14).mean().reset_index(level=0, drop=True)
    plus_di = 100.0 * plus_dm.groupby(sym, sort=False).ewm(alpha=1.0 / 14, adjust=False, min_periods=14).mean().reset_index(level=0, drop=True) / (atr14 + _EPS)
    minus_di = 100.0 * minus_dm.groupby(sym, sort=False).ewm(alpha=1.0 / 14, adjust=False, min_periods=14).mean().reset_index(level=0, drop=True) / (atr14 + _EPS)
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di + _EPS)
    adx14 = dx.groupby(sym, sort=False).ewm(alpha=1.0 / 14, adjust=False, min_periods=14).mean().reset_index(level=0, drop=True)

    out["atr_14"] = atr14
    out["adx_14"] = adx14
    out["di_diff_14"] = (plus_di - minus_di) / 100.0
    out["di_ratio_14"] = plus_di / (plus_di + minus_di + _EPS)

    # --- Volatility & Contraction ---
    out["atr_14_pct"] = atr14 / (close + _EPS)
    atr50 = tr.groupby(sym, sort=False).ewm(alpha=1.0 / 50, adjust=False, min_periods=50).mean().reset_index(level=0, drop=True)
    out["atr_contraction"] = atr14 / (atr50 + _EPS)

    std20 = g_close.rolling(20, min_periods=20).std().reset_index(level=0, drop=True)
    out["bb_width_20"] = (4.0 * std20) / (sma20 + _EPS)
    out["bb_pos_20"] = (close - (sma20 - 2.0 * std20)) / (4.0 * std20 + _EPS)

    range10 = (
        g_high.rolling(10, min_periods=10).max().reset_index(level=0, drop=True)
        - g_low.rolling(10, min_periods=10).min().reset_index(level=0, drop=True)
    )
    range20 = (
        g_high.rolling(20, min_periods=20).max().reset_index(level=0, drop=True)
        - g_low.rolling(20, min_periods=20).min().reset_index(level=0, drop=True)
    )
    out["range_contraction_10_20"] = range10 / (range20 + _EPS)
    out["intraday_range_pct"] = (high - low) / (close + _EPS)

    # --- Volume & Delivery ---
    vol_sma20 = g_vol.rolling(20, min_periods=20).mean().reset_index(level=0, drop=True)
    out["rvol_20"] = vol / (vol_sma20 + _EPS)

    daily_ret = g_close.pct_change()
    up_vol = pd.Series(np.where(daily_ret >= 0, vol, 0.0), index=out.index)
    dn_vol = pd.Series(np.where(daily_ret < 0, vol, 0.0), index=out.index)
    up_vol_20 = up_vol.groupby(sym, sort=False).rolling(20, min_periods=20).sum().reset_index(level=0, drop=True)
    dn_vol_20 = dn_vol.groupby(sym, sort=False).rolling(20, min_periods=20).sum().reset_index(level=0, drop=True)
    out["vol_up_down_ratio_20"] = np.log1p(up_vol_20) - np.log1p(dn_vol_20)

    turnover_20 = (close * vol).groupby(sym, sort=False).rolling(20, min_periods=20).mean().reset_index(level=0, drop=True)
    out["turnover_log"] = np.log1p(turnover_20.clip(lower=0.0))

    if "delivery_pct" in out.columns:
        deliv = pd.to_numeric(out["delivery_pct"], errors="coerce").astype(np.float64)
        deliv_sma20 = deliv.groupby(sym, sort=False).rolling(20, min_periods=5).mean().reset_index(level=0, drop=True)
        out["delivery_pct"] = deliv
        out["delivery_ratio_20"] = deliv / (deliv_sma20 + _EPS)
    else:
        out["delivery_pct"] = np.nan
        out["delivery_ratio_20"] = np.nan

    # --- Market Regime & Relative Strength ---
    mr_df = market_regime.reset_index()
    out = out.merge(mr_df, on="date", how="left", sort=False)
    out["rs_20d_vs_mkt"] = out["ret_20d"] - out["market_ret_20d"]
    out["rs_63d_vs_mkt"] = out["ret_63d"] - out["market_ret_63d"]

    sec_df = _compute_sector_returns_df(df, sector_map)
    if not sec_df.empty:
        out["_sector"] = out["symbol"].map(sector_map)
        out = out.merge(
            sec_df,
            left_on=["_sector", "date"],
            right_on=["sector", "date"],
            how="left",
            sort=False,
        )
        out["sector_rs_20d"] = out["ret_20d"] - out["sector_ret_20d"]
        out["sector_rs_63d"] = out["ret_63d"] - out["sector_ret_63d"]
        out.drop(columns=["_sector", "sector", "sector_ret_20d", "sector_ret_63d"], inplace=True)
    else:
        out["sector_rs_20d"] = np.nan
        out["sector_rs_63d"] = np.nan

    return out


def _load_sector_map(symbols_path: Path = DEFAULT_SYMBOLS_PATH) -> dict[str, str]:
    if not symbols_path.exists():
        return {}
    con = duckdb.connect()
    rows = con.execute(
        "SELECT symbol, sector FROM read_parquet(?) WHERE sector IS NOT NULL AND sector != ''",
        [str(symbols_path)],
    ).fetchall()
    con.close()
    return {str(sym): str(sec) for sym, sec in rows}


def filter_liquid_universe(
    df: pd.DataFrame,
    min_turnover_inr: float = MIN_AVG_TURNOVER_INR,
    min_close: float = MIN_CLOSE_PRICE,
    min_candles: int = MIN_CANDLE_COUNT,
) -> pd.DataFrame:
    """Filter panel to liquid equities using point-in-time rolling turnover and price.

    A symbol must have at least `min_candles` total rows, and each kept row must have:
    - `close > min_close`
    - trailing 63-day average daily turnover (`close * volume`) >= `min_turnover_inr`
    - at least 63 prior candles so rolling turnover is well-defined.

    Note: Because `compute_symbol_features` needs full history per symbol for SMAs/returns,
    we first drop symbols that never meet the liquidity criteria, and return a boolean
    mask column `is_liquid` for point-in-time row filtering after feature generation.
    """
    if df.empty:
        out = df.copy()
        out["is_liquid"] = pd.Series(dtype=bool)
        return out

    out = df.sort_values(["symbol", "date"]).reset_index(drop=True)

    # Filter out symbols with fewer than min_candles
    counts = out.groupby("symbol", sort=False)["close"].transform("size")
    out = out[counts >= min_candles].copy()
    if out.empty:
        out["is_liquid"] = pd.Series(dtype=bool)
        return out

    turnover = out["close"].astype(np.float64) * out["volume"].astype(np.float64)
    roll_turnover = turnover.groupby(out["symbol"], sort=False).transform(
        lambda s: s.rolling(63, min_periods=63).mean()
    )
    out["is_liquid"] = (out["close"] > min_close) & (roll_turnover >= min_turnover_inr)

    # Drop symbols that never have a single liquid day
    ever_liquid = out.groupby("symbol", sort=False)["is_liquid"].transform("any")
    out = out[ever_liquid].reset_index(drop=True)
    return out


def build_feature_dataset(
    candles_path: Path | str = DEFAULT_CANDLES_PATH,
    symbols_path: Path | str = DEFAULT_SYMBOLS_PATH,
    min_turnover_inr: float = MIN_AVG_TURNOVER_INR,
    min_close: float = MIN_CLOSE_PRICE,
    min_candles: int = MIN_CANDLE_COUNT,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> pd.DataFrame:
    """Load `candles.parquet`, filter to liquid equities, and compute all 38 features.

    Returns a DataFrame with `symbol`, `date`, `open`, `high`, `low`, `close`, `volume`,
    `atr_14`, `is_liquid`, and all `FEATURE_COLUMNS`.
    """
    candles_path = Path(candles_path)
    symbols_path = Path(symbols_path)

    con = duckdb.connect()
    where_clauses = ["close > 0", "open > 0", "high >= low"]
    params: list = [str(candles_path)]
    if start_date:
        where_clauses.append("date >= ?")
        params.append(start_date)
    if end_date:
        where_clauses.append("date <= ?")
        params.append(end_date)

    query = (
        "SELECT symbol, date, open, high, low, close, volume, delivery_pct "
        "FROM read_parquet(?) "
        f"WHERE {' AND '.join(where_clauses)} "
        "ORDER BY symbol, date"
    )
    df = con.execute(query, params).df()
    con.close()

    if df.empty:
        return df

    df = filter_liquid_universe(
        df,
        min_turnover_inr=min_turnover_inr,
        min_close=min_close,
        min_candles=min_candles,
    )
    if df.empty:
        return df

    # Compute point-in-time market regime on the liquid universe
    market_regime = compute_market_regime(df)

    # Load sector map and compute all 38 features via vectorized panel path
    sector_map = _load_sector_map(symbols_path)
    return _compute_panel_features(df, market_regime=market_regime, sector_map=sector_map)
