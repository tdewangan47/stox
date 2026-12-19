"""Fast Deterministic Inference & Explainability Service for Stox ML Engine (v3.0).

Strictly Read-Only & Advisory Mode Only.
- Lazy-loads `storage/models/stox_ml_v1.joblib` with graceful degradation (returns `None`
  if the artifact is absent or unreadable — never crashes).
- Computes single-symbol calibrated win probability (`ml_win_prob` 0-100%),
  conviction tier (`HIGH_CONVICTION` / `MODERATE` / `LOW`), and top 3 human-readable
  bullish/bearish feature drivers via LightGBM native TreeSHAP (`pred_contrib=True`).
- Pure-NumPy latest-bar feature extraction + single-threaded tree evaluation keeps
  single-symbol inference under 10ms/stock on CPU.
"""

from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Any, Optional

import joblib
import numpy as np
import pandas as pd
from scipy.signal import lfilter

from ml.features import FEATURE_COLUMNS

DEFAULT_MODEL_PATH = Path("storage/models/stox_ml_v1.joblib")

# Conviction tier thresholds (in percentage points 0-100)
HIGH_CONVICTION_THRESHOLD = 65.0
MODERATE_THRESHOLD = 55.0

# Max trailing candles needed for 52W high/low (252) + warmup buffer
_INFERENCE_LOOKBACK_ROWS = 320
_EPS = 1e-9

FEATURE_LABELS: dict[str, str] = {
    "close_sma20_ratio": "Price vs 20-DMA",
    "close_sma50_ratio": "Price vs 50-DMA",
    "close_sma200_ratio": "Price vs 200-DMA",
    "sma50_sma200_ratio": "50/200-DMA Trend Alignment",
    "sma20_sma50_ratio": "20/50-DMA Short-Term Trend",
    "sma50_slope_20d": "50-DMA 20D Slope",
    "dist_52w_high": "Distance from 52W High",
    "dist_52w_low": "Distance from 52W Low",
    "ret_5d": "5-Day Momentum",
    "ret_10d": "10-Day Momentum",
    "ret_20d": "20-Day Momentum",
    "ret_63d": "3-Month Momentum",
    "ret_126d": "6-Month Momentum",
    "rsi_14": "RSI (14)",
    "macd_hist_pct": "MACD Histogram",
    "adx_14": "Trend Strength (ADX 14)",
    "di_diff_14": "Directional Bias (+DI/-DI)",
    "di_ratio_14": "Directional Ratio (+DI)",
    "rs_20d_vs_mkt": "20D Relative Strength vs Market",
    "rs_63d_vs_mkt": "63D Relative Strength vs Market",
    "sector_rs_20d": "20D Relative Strength vs Sector",
    "sector_rs_63d": "63D Relative Strength vs Sector",
    "atr_14_pct": "Daily Volatility (ATR%)",
    "atr_contraction": "Volatility Contraction (ATR14/50)",
    "bb_width_20": "Bollinger Band Width",
    "bb_pos_20": "Bollinger Band Position",
    "range_contraction_10_20": "Price Range Contraction (10D/20D)",
    "intraday_range_pct": "Intraday Range %",
    "rvol_20": "Relative Volume (RVOL)",
    "vol_up_down_ratio_20": "20D Accumulation/Distribution Volume",
    "turnover_log": "Liquidity (20D Turnover)",
    "delivery_pct": "Delivery %",
    "delivery_ratio_20": "Delivery % vs 20D Avg",
    "breadth_50": "Market Breadth (>50-DMA)",
    "breadth_20": "Market Breadth (>20-DMA)",
    "market_ret_20d": "Market 20D Return",
    "market_ret_63d": "Market 63D Return",
    "market_vol_20d": "Market Volatility Regime",
}


def _ewm_series(arr: np.ndarray, alpha: float) -> np.ndarray:
    """Fast C-accelerated causal EWM (adjust=False) over a 1D float64 array via scipy.signal.lfilter."""
    n = len(arr)
    if n == 0:
        return np.empty(0, dtype=np.float64)
    finite = np.isfinite(arr)
    if not np.any(finite):
        return np.full(n, np.nan, dtype=np.float64)
    first = int(np.argmax(finite))
    sub = arr[first:]
    if not np.all(finite[first:]):
        # Forward-fill any interior NaNs
        sub = sub.copy()
        for i in range(1, len(sub)):
            if not np.isfinite(sub[i]):
                sub[i] = sub[i - 1]
    out = np.full(n, np.nan, dtype=np.float64)
    zi = np.array([sub[0] * (1.0 - alpha)], dtype=np.float64)
    y, _ = lfilter([alpha], [1.0, -(1.0 - alpha)], sub, zi=zi)
    out[first:] = y
    return out


def _ewm_last(arr: np.ndarray, alpha: float, min_periods: int) -> float:
    """Fast C-accelerated causal EWM (adjust=False) returning the final value."""
    if len(arr) < min_periods:
        return math.nan
    return float(_ewm_series(arr, alpha)[-1])


def _compute_latest_features_fast(
    ohlcv_df: pd.DataFrame,
    market_regime: Optional[dict[str, float] | pd.DataFrame] = None,
    sector_returns: Optional[dict[str, float] | pd.DataFrame] = None,
) -> np.ndarray:
    """Compute the 38-element feature vector for the latest bar in < 1ms using pure NumPy."""
    tail = (
        ohlcv_df.iloc[-_INFERENCE_LOOKBACK_ROWS:]
        if len(ohlcv_df) > _INFERENCE_LOOKBACK_ROWS
        else ohlcv_df
    )
    close = tail["close"].to_numpy(dtype=np.float64)
    high = tail["high"].to_numpy(dtype=np.float64)
    low = tail["low"].to_numpy(dtype=np.float64)
    vol = tail["volume"].to_numpy(dtype=np.float64)
    n = len(close)
    c_last = close[-1]

    # --- Trend ---
    sma20 = float(np.mean(close[-20:])) if n >= 20 else math.nan
    sma50 = float(np.mean(close[-50:])) if n >= 50 else math.nan
    sma200 = float(np.mean(close[-200:])) if n >= 200 else math.nan
    sma50_prev20 = float(np.mean(close[-70:-20])) if n >= 70 else math.nan

    close_sma20 = c_last / (sma20 + _EPS) - 1.0 if np.isfinite(sma20) else math.nan
    close_sma50 = c_last / (sma50 + _EPS) - 1.0 if np.isfinite(sma50) else math.nan
    close_sma200 = c_last / (sma200 + _EPS) - 1.0 if np.isfinite(sma200) else math.nan
    sma50_sma200 = sma50 / (sma200 + _EPS) - 1.0 if (np.isfinite(sma50) and np.isfinite(sma200)) else math.nan
    sma20_sma50 = sma20 / (sma50 + _EPS) - 1.0 if (np.isfinite(sma20) and np.isfinite(sma50)) else math.nan
    sma50_slope_20d = sma50 / (sma50_prev20 + _EPS) - 1.0 if (np.isfinite(sma50) and np.isfinite(sma50_prev20)) else math.nan

    w52 = min(n, 252)
    high_52w = float(np.max(high[-w52:])) if n >= 60 else math.nan
    low_52w = float(np.min(low[-w52:])) if n >= 60 else math.nan
    dist_52w_high = c_last / (high_52w + _EPS) - 1.0 if np.isfinite(high_52w) else math.nan
    dist_52w_low = c_last / (low_52w + _EPS) - 1.0 if np.isfinite(low_52w) else math.nan

    # --- Momentum ---
    ret_5d = (c_last / close[-6] - 1.0) if n >= 6 else math.nan
    ret_10d = (c_last / close[-11] - 1.0) if n >= 11 else math.nan
    ret_20d = (c_last / close[-21] - 1.0) if n >= 21 else math.nan
    ret_63d = (c_last / close[-64] - 1.0) if n >= 64 else math.nan
    ret_126d = (c_last / close[-127] - 1.0) if n >= 127 else math.nan

    delta = np.diff(close, prepend=np.nan)
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    gain[0] = np.nan
    loss[0] = np.nan
    avg_gain = _ewm_last(gain, 1.0 / 14.0, 14)
    avg_loss = _ewm_last(loss, 1.0 / 14.0, 14)
    rsi_14 = 100.0 - (100.0 / (1.0 + avg_gain / (avg_loss + _EPS))) if np.isfinite(avg_gain) else math.nan

    ema12 = _ewm_series(close, 2.0 / 13.0)
    ema26 = _ewm_series(close, 2.0 / 27.0)
    macd = ema12 - ema26
    macd_sig = _ewm_last(macd, 2.0 / 10.0, 9)
    macd_hist_pct = (macd[-1] - macd_sig) / (c_last + _EPS) if np.isfinite(macd_sig) else math.nan

    prev_c = np.empty(n, dtype=np.float64)
    prev_c[0] = np.nan
    prev_c[1:] = close[:-1]
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev_c), np.abs(low - prev_c)))
    tr[0] = high[0] - low[0]

    up_move = np.diff(high, prepend=np.nan)
    down_move = -np.diff(low, prepend=np.nan)
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    atr14_arr = _ewm_series(tr, 1.0 / 14.0)
    plus_di_arr = 100.0 * _ewm_series(plus_dm, 1.0 / 14.0) / (atr14_arr + _EPS)
    minus_di_arr = 100.0 * _ewm_series(minus_dm, 1.0 / 14.0) / (atr14_arr + _EPS)
    dx_arr = 100.0 * np.abs(plus_di_arr - minus_di_arr) / (plus_di_arr + minus_di_arr + _EPS)
    adx_14 = _ewm_last(dx_arr, 1.0 / 14.0, 14)

    atr_14 = float(atr14_arr[-1])
    di_diff_14 = float((plus_di_arr[-1] - minus_di_arr[-1]) / 100.0)
    di_ratio_14 = float(plus_di_arr[-1] / (plus_di_arr[-1] + minus_di_arr[-1] + _EPS))

    # --- Volatility & Contraction ---
    atr_14_pct = atr_14 / (c_last + _EPS)
    atr_50 = _ewm_last(tr, 1.0 / 50.0, 50)
    atr_contraction = atr_14 / (atr_50 + _EPS) if np.isfinite(atr_50) else math.nan

    std20 = float(np.std(close[-20:], ddof=1)) if n >= 20 else math.nan
    bb_width_20 = (4.0 * std20) / (sma20 + _EPS) if np.isfinite(std20) else math.nan
    bb_pos_20 = (c_last - (sma20 - 2.0 * std20)) / (4.0 * std20 + _EPS) if np.isfinite(std20) else math.nan

    range10 = float(np.max(high[-10:]) - np.min(low[-10:])) if n >= 10 else math.nan
    range20 = float(np.max(high[-20:]) - np.min(low[-20:])) if n >= 20 else math.nan
    range_contraction = range10 / (range20 + _EPS) if (np.isfinite(range10) and np.isfinite(range20)) else math.nan
    intraday_range_pct = (high[-1] - low[-1]) / (c_last + _EPS)

    # --- Volume & Delivery ---
    vol_sma20 = float(np.mean(vol[-20:])) if n >= 20 else math.nan
    rvol_20 = vol[-1] / (vol_sma20 + _EPS) if np.isfinite(vol_sma20) else math.nan

    if n >= 21:
        dret_20 = close[-20:] / close[-21:-1] - 1.0
        v20 = vol[-20:]
        up_v = float(np.sum(v20[dret_20 >= 0.0]))
        dn_v = float(np.sum(v20[dret_20 < 0.0]))
        vol_up_down = math.log1p(up_v) - math.log1p(dn_v)
    else:
        vol_up_down = math.nan

    turnover_20 = float(np.mean(close[-20:] * vol[-20:])) if n >= 20 else math.nan
    turnover_log = math.log1p(max(0.0, turnover_20)) if np.isfinite(turnover_20) else math.nan

    if "delivery_pct" in tail.columns:
        try:
            deliv = tail["delivery_pct"].to_numpy(dtype=np.float64)
        except (ValueError, TypeError):
            deliv = pd.to_numeric(tail["delivery_pct"], errors="coerce").to_numpy(dtype=np.float64)
        deliv_last = float(deliv[-1])
        d_tail = deliv[-20:]
        valid_d = d_tail[np.isfinite(d_tail)]
        deliv_sma20 = float(np.mean(valid_d)) if len(valid_d) >= 5 else math.nan
        deliv_ratio = deliv_last / (deliv_sma20 + _EPS) if (np.isfinite(deliv_last) and np.isfinite(deliv_sma20)) else math.nan
    else:
        deliv_last = math.nan
        deliv_ratio = math.nan

    # --- Market Regime & Relative Strength ---
    mr_vals = {
        "breadth_50": math.nan,
        "breadth_20": math.nan,
        "market_ret_20d": math.nan,
        "market_ret_63d": math.nan,
        "market_vol_20d": math.nan,
    }
    if isinstance(market_regime, dict):
        for k in mr_vals:
            if k in market_regime and market_regime[k] is not None:
                mr_vals[k] = float(market_regime[k])
    elif isinstance(market_regime, pd.DataFrame) and not market_regime.empty:
        last_date = tail["date"].iloc[-1] if "date" in tail.columns else None
        mr_row = None
        if last_date is not None and last_date in market_regime.index:
            mr_row = market_regime.loc[last_date]
        else:
            mr_row = market_regime.iloc[-1]
        for k in mr_vals:
            if k in mr_row.index:
                mr_vals[k] = float(mr_row[k])

    rs_20d_vs_mkt = ret_20d - mr_vals["market_ret_20d"]
    rs_63d_vs_mkt = ret_63d - mr_vals["market_ret_63d"]

    sec_20 = math.nan
    sec_63 = math.nan
    if isinstance(sector_returns, dict):
        sec_20 = float(sector_returns.get("sector_ret_20d", math.nan))
        sec_63 = float(sector_returns.get("sector_ret_63d", math.nan))
    elif isinstance(sector_returns, pd.DataFrame) and not sector_returns.empty:
        last_date = tail["date"].iloc[-1] if "date" in tail.columns else None
        sr_row = sector_returns.loc[last_date] if (last_date is not None and last_date in sector_returns.index) else sector_returns.iloc[-1]
        sec_20 = float(sr_row.get("sector_ret_20d", math.nan))
        sec_63 = float(sr_row.get("sector_ret_63d", math.nan))

    sector_rs_20d = ret_20d - sec_20
    sector_rs_63d = ret_63d - sec_63

    return np.array(
        [
            close_sma20,
            close_sma50,
            close_sma200,
            sma50_sma200,
            sma20_sma50,
            sma50_slope_20d,
            dist_52w_high,
            dist_52w_low,
            ret_5d,
            ret_10d,
            ret_20d,
            ret_63d,
            ret_126d,
            rsi_14,
            macd_hist_pct,
            adx_14,
            di_diff_14,
            di_ratio_14,
            rs_20d_vs_mkt,
            rs_63d_vs_mkt,
            sector_rs_20d,
            sector_rs_63d,
            atr_14_pct,
            atr_contraction,
            bb_width_20,
            bb_pos_20,
            range_contraction,
            intraday_range_pct,
            rvol_20,
            vol_up_down,
            turnover_log,
            deliv_last,
            deliv_ratio,
            mr_vals["breadth_50"],
            mr_vals["breadth_20"],
            mr_vals["market_ret_20d"],
            mr_vals["market_ret_63d"],
            mr_vals["market_vol_20d"],
        ],
        dtype=np.float32,
    )


def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    ex = math.exp(x)
    return ex / (1.0 + ex)


class MLSignalPredictor:
    """Thread-safe lazy-loading predictor for calibrated ML win probabilities & drivers."""

    def __init__(self, model_path: Path | str = DEFAULT_MODEL_PATH) -> None:
        self.model_path = Path(model_path)
        self._lock = threading.Lock()
        self._loaded = False
        self._bundle: Optional[dict[str, Any]] = None
        self._hgb_bitsets: Optional[tuple[Any, Any]] = None

    def _ensure_loaded(self) -> bool:
        if self._loaded:
            return self._bundle is not None
        with self._lock:
            if self._loaded:
                return self._bundle is not None
            self._loaded = True
            if not self.model_path.exists():
                self._bundle = None
                return False
            try:
                bundle = joblib.load(self.model_path)
                required = ("feature_columns", "lgb_model", "hgb_model", "calibrator", "blend_weights")
                if not isinstance(bundle, dict) or not all(k in bundle for k in required):
                    self._bundle = None
                    return False
                self._bundle = bundle
                try:
                    self._hgb_bitsets = bundle["hgb_model"]._bin_mapper.make_known_categories_bitsets()
                except Exception:
                    self._hgb_bitsets = None
                return True
            except Exception:
                self._bundle = None
                return False

    def is_available(self) -> bool:
        """Return True if the model artifact is loaded and ready for inference."""
        return self._ensure_loaded()

    @property
    def metadata(self) -> dict[str, Any]:
        if not self._ensure_loaded() or self._bundle is None:
            return {}
        return {
            "model_version": self._bundle.get("model_version", "unknown"),
            "trained_at": self._bundle.get("trained_at", ""),
            "feature_count": len(self._bundle.get("feature_columns", [])),
        }

    def reload(self) -> bool:
        """Force reload of the model artifact from disk (e.g. after retraining)."""
        with self._lock:
            self._loaded = False
            self._bundle = None
            self._hgb_bitsets = None
        return self._ensure_loaded()

    def _predict_hgb_prob(self, hgb_model: Any, X: np.ndarray) -> float:
        """Single-threaded exact HGB probability (~5ms vs ~54ms multi-thread overhead)."""
        if self._hgb_bitsets is not None and hasattr(hgb_model, "_predictors"):
            try:
                X64 = np.ascontiguousarray(X, dtype=np.float64)
                bs0, bs1 = self._hgb_bitsets
                raw_score = float(hgb_model._baseline_prediction.ravel()[0])
                for pred_list in hgb_model._predictors:
                    raw_score += float(pred_list[0].predict(X64, bs0, bs1, 1)[0])
                return _sigmoid(raw_score)
            except Exception:
                pass
        return float(hgb_model.predict_proba(X)[0, 1])

    def predict_from_vector(self, x_vec: np.ndarray, top_k: int = 3) -> Optional[dict[str, Any]]:
        """Run calibrated prediction + TreeSHAP driver extraction on a 1D feature vector."""
        if not self._ensure_loaded() or self._bundle is None:
            return None

        bundle = self._bundle
        feature_cols: list[str] = bundle["feature_columns"]
        X = np.asarray(x_vec, dtype=np.float32).reshape(1, -1)
        if X.shape[1] != len(feature_cols):
            return None

        w_lgb, w_hgb = bundle["blend_weights"]
        lgb_model = bundle["lgb_model"]
        hgb_model = bundle["hgb_model"]
        calibrator = bundle["calibrator"]

        # Single C++ TreeSHAP call gives BOTH exact LGB log-odds AND feature contributions (~0.2ms)
        contribs_full = np.asarray(
            lgb_model.booster_.predict(X, pred_contrib=True, num_threads=1), dtype=np.float64
        )[0]
        p_lgb = _sigmoid(float(np.sum(contribs_full)))
        p_hgb = self._predict_hgb_prob(hgb_model, X)

        raw_prob = w_lgb * p_lgb + w_hgb * p_hgb
        cal_prob = float(np.clip(calibrator.predict([raw_prob])[0], 0.0, 1.0))
        win_prob_pct = round(cal_prob * 100.0, 1)

        if win_prob_pct >= HIGH_CONVICTION_THRESHOLD:
            tier = "HIGH_CONVICTION"
        elif win_prob_pct >= MODERATE_THRESHOLD:
            tier = "MODERATE"
        else:
            tier = "LOW"

        contribs = contribs_full[: len(feature_cols)]
        top_indices = np.argsort(np.abs(contribs))[::-1][:top_k]
        drivers: list[dict[str, Any]] = []
        for idx in top_indices:
            col = feature_cols[int(idx)]
            impact = float(contribs[int(idx)])
            raw_val = float(X[0, int(idx)])
            drivers.append(
                {
                    "feature": col,
                    "label": FEATURE_LABELS.get(col, col),
                    "direction": "bullish" if impact >= 0.0 else "bearish",
                    "impact": round(impact, 4),
                    "value": round(raw_val, 4) if np.isfinite(raw_val) else None,
                }
            )

        return {
            "ml_win_prob": win_prob_pct,
            "ml_tier": tier,
            "ml_drivers": drivers,
            "ml_model_version": bundle.get("model_version", "stox_ml_v1"),
        }

    def predict_symbol(
        self,
        ohlcv_df: pd.DataFrame,
        market_regime: Optional[dict[str, float] | pd.DataFrame] = None,
        sector_returns: Optional[dict[str, float] | pd.DataFrame] = None,
        top_k: int = 3,
    ) -> Optional[dict[str, Any]]:
        """Compute point-in-time features for the latest bar of `ohlcv_df` and predict.

        Returns `None` if the model artifact is unavailable or `ohlcv_df` has < 60 bars.
        """
        if not self._ensure_loaded() or self._bundle is None:
            return None
        if ohlcv_df is None or len(ohlcv_df) < 60:
            return None

        # Auto-fill missing market_regime keys from local candles.parquet so live
        # inference has train/serve parity on top market-regime & RS features.
        eff_regime = market_regime
        if eff_regime is None or (isinstance(eff_regime, dict) and len(eff_regime) < 5):
            default_mr = _get_default_market_regime()
            if default_mr:
                merged = dict(default_mr)
                if isinstance(eff_regime, dict):
                    merged.update({k: v for k, v in eff_regime.items() if v is not None})
                eff_regime = merged

        x_vec = _compute_latest_features_fast(
            ohlcv_df, market_regime=eff_regime, sector_returns=sector_returns
        )
        return self.predict_from_vector(x_vec, top_k=top_k)


_MARKET_REGIME_LOCK = threading.Lock()
_MARKET_REGIME_CACHE: Optional[dict[str, float]] = None
_MARKET_REGIME_CACHE_TS: float = 0.0
_MARKET_REGIME_TTL_SECONDS: float = 900.0  # Refresh every 15 minutes


def _get_default_market_regime(candles_path: Path | str = Path("storage/candles.parquet")) -> Optional[dict[str, float]]:
    """Compute and cache the latest market-wide regime snapshot from `storage/candles.parquet`.

    Matches `ml.features.compute_market_regime` definitions:
      - `breadth_50`: fraction of stocks with close > SMA50
      - `breadth_20`: fraction of stocks with close > SMA20
      - `market_ret_20d`: equal-weighted 20-session market return
      - `market_ret_63d`: equal-weighted 63-session market return
      - `market_vol_20d`: annualized 20-session volatility of equal-weighted market daily returns
    """
    global _MARKET_REGIME_CACHE, _MARKET_REGIME_CACHE_TS
    import time as _time
    now_mono = _time.monotonic()
    if _MARKET_REGIME_CACHE is not None and (now_mono - _MARKET_REGIME_CACHE_TS) < _MARKET_REGIME_TTL_SECONDS:
        return _MARKET_REGIME_CACHE

    with _MARKET_REGIME_LOCK:
        now_mono = _time.monotonic()
        if _MARKET_REGIME_CACHE is not None and (now_mono - _MARKET_REGIME_CACHE_TS) < _MARKET_REGIME_TTL_SECONDS:
            return _MARKET_REGIME_CACHE
        p = Path(candles_path)
        if not p.exists():
            return None
        try:
            import duckdb

            con = duckdb.connect()
            try:
                max_date_row = con.execute(
                    f"SELECT MAX(date) FROM '{p.as_posix()}'"
                ).fetchone()
                if not max_date_row or max_date_row[0] is None:
                    return None
                df = con.execute(
                    f"""
                    SELECT symbol, CAST(date AS DATE) AS date, close
                    FROM '{p.as_posix()}'
                    WHERE CAST(date AS DATE) >= (SELECT MAX(CAST(date AS DATE)) - INTERVAL '140 days' FROM '{p.as_posix()}')
                      AND close IS NOT NULL AND close > 0
                    ORDER BY symbol, date
                    """
                ).df()
            finally:
                con.close()

            if df.empty:
                return None

            df["date"] = pd.to_datetime(df["date"])
            piv = df.pivot_table(index="date", columns="symbol", values="close", aggfunc="last").sort_index()
            if len(piv) < 65:
                return None

            sma20 = piv.rolling(20, min_periods=20).mean()
            sma50 = piv.rolling(50, min_periods=50).mean()
            latest_close = piv.iloc[-1]
            above_20 = (latest_close > sma20.iloc[-1]).where(sma20.iloc[-1].notna())
            above_50 = (latest_close > sma50.iloc[-1]).where(sma50.iloc[-1].notna())
            b20 = float(above_20.mean()) if above_20.notna().any() else 0.5
            b50 = float(above_50.mean()) if above_50.notna().any() else 0.5

            # Match ml/features.py compute_market_regime() exactly:
            # cross-sectional medians of per-stock 20D/63D returns and unannualized 20D daily vol.
            daily_rets = piv.pct_change(1, fill_method=None)
            ret_20d = piv.pct_change(20, fill_method=None).iloc[-1].dropna()
            ret_63d = piv.pct_change(63, fill_method=None).iloc[-1].dropna()
            vol_20d = daily_rets.rolling(20, min_periods=20).std().iloc[-1].dropna()
            if ret_20d.empty or ret_63d.empty or vol_20d.empty:
                return None
            m_ret_20 = float(ret_20d.median())
            m_ret_63 = float(ret_63d.median())
            m_vol_20 = float(vol_20d.median())

            _MARKET_REGIME_CACHE = {
                "breadth_50": b50,
                "breadth_20": b20,
                "market_ret_20d": m_ret_20,
                "market_ret_63d": m_ret_63,
                "market_vol_20d": m_vol_20,
            }
            _MARKET_REGIME_CACHE_TS = _time.monotonic()
            return _MARKET_REGIME_CACHE
        except Exception:
            return None


_SINGLETON_LOCK = threading.Lock()
_DEFAULT_PREDICTOR: Optional[MLSignalPredictor] = None


def get_ml_predictor(model_path: Path | str = DEFAULT_MODEL_PATH) -> MLSignalPredictor:
    """Return the process-wide singleton `MLSignalPredictor` for the default model."""
    global _DEFAULT_PREDICTOR
    if Path(model_path) != DEFAULT_MODEL_PATH:
        return MLSignalPredictor(model_path=model_path)
    if _DEFAULT_PREDICTOR is None:
        with _SINGLETON_LOCK:
            if _DEFAULT_PREDICTOR is None:
                _DEFAULT_PREDICTOR = MLSignalPredictor(model_path=DEFAULT_MODEL_PATH)
    return _DEFAULT_PREDICTOR
