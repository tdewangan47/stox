"""Triple-Barrier Meta-Labeling for Stox ML Prediction Engine.

Simulates realistic next-day open entry with conservative stop-first fills:
- Signal evaluated at close of day `t` using point-in-time `atr_14[t]`.
- Entry at `open[t + 1]`.
- Upper barrier: `entry + upper_atr_mult * atr_14[t]` (default +2.5x ATR).
- Lower barrier: `entry - lower_atr_mult * atr_14[t]` (default -2.2x ATR).
- Vertical barrier: `horizon_sessions` trading sessions (`t + 1` .. `t + horizon_sessions`, default 15).
- Conservative stop-first rule: if a bar's range touches both barriers, the stop is assumed hit first.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

DEFAULT_UPPER_ATR_MULT = 3.0       # 2.0:1 R:R aligned with risk/reward trade framing
DEFAULT_LOWER_ATR_MULT = 1.5
DEFAULT_HORIZON_SESSIONS = 15
DEFAULT_TIME_EXIT_THRESHOLD = 0.0  # > 0% NET of round-trip costs on vertical barrier counts as positive
DEFAULT_ROUND_TRIP_COST = 0.0038   # 0.38% realistic NSE CNC round-trip (STT 0.20% + statutory 0.06% + slippage 0.12%)


def _vectorized_triple_barrier_arrays(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atrs: np.ndarray,
    same_symbol_mask: np.ndarray | None,
    upper_atr_mult: float,
    lower_atr_mult: float,
    horizon_sessions: int,
    time_exit_threshold: float,
    round_trip_cost: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized O(N * horizon) triple-barrier labeling over contiguous arrays.

    Loops over `step = 1..horizon_sessions` (15 iterations) instead of `i = 0..N`
    so 1.7M rows label in < 0.5 seconds on CPU.
    """
    n = len(opens)
    labels = np.full(n, np.nan, dtype=np.float64)
    returns = np.full(n, np.nan, dtype=np.float64)
    barriers = np.full(n, np.nan, dtype=np.float64)
    holding = np.full(n, np.nan, dtype=np.float64)

    if n <= horizon_sessions:
        return labels, returns, barriers, holding

    max_i = n - horizon_sessions
    idx = np.arange(max_i)

    entry = opens[idx + 1]
    atr = atrs[idx]
    valid = np.isfinite(atr) & (atr > 0.0) & np.isfinite(entry) & (entry > 0.0)
    if same_symbol_mask is not None:
        valid &= same_symbol_mask[idx]

    upper = entry + upper_atr_mult * atr
    lower = entry - lower_atr_mult * atr

    hit = np.zeros(max_i, dtype=np.int8)
    exit_price = closes[idx + horizon_sessions].copy()
    days = np.full(max_i, horizon_sessions, dtype=np.float64)
    active = valid.copy()

    for step in range(1, horizon_sessions + 1):
        if not np.any(active):
            break
        k = idx + step
        # Conservative stop-first check
        stop_hit = active & (lows[k] <= lower)
        if np.any(stop_hit):
            hit[stop_hit] = -1
            exit_price[stop_hit] = np.minimum(opens[k[stop_hit]], lower[stop_hit])
            days[stop_hit] = float(step)
            active[stop_hit] = False

        target_hit = active & (highs[k] >= upper)
        if np.any(target_hit):
            hit[target_hit] = 1
            exit_price[target_hit] = upper[target_hit]
            days[target_hit] = float(step)
            active[target_hit] = False

    ret = np.where(valid, ((exit_price - entry) / entry) - round_trip_cost, np.nan)
    lbl = np.where(
        ~valid,
        np.nan,
        np.where(
            hit == 1,
            1.0,
            np.where(hit == -1, 0.0, np.where(ret > time_exit_threshold, 1.0, 0.0)),
        ),
    )

    labels[:max_i] = lbl
    returns[:max_i] = ret
    barriers[:max_i] = np.where(valid, hit.astype(np.float64), np.nan)
    holding[:max_i] = np.where(valid, days, np.nan)
    return labels, returns, barriers, holding


def compute_triple_barrier_labels(
    df: pd.DataFrame,
    upper_atr_mult: float = DEFAULT_UPPER_ATR_MULT,
    lower_atr_mult: float = DEFAULT_LOWER_ATR_MULT,
    horizon_sessions: int = DEFAULT_HORIZON_SESSIONS,
    time_exit_threshold: float = DEFAULT_TIME_EXIT_THRESHOLD,
    atr_col: str = "atr_14",
    round_trip_cost: float = 0.0,
) -> pd.DataFrame:
    """Compute triple-barrier labels for a single symbol's DataFrame sorted by `date`.

    Appends columns:
    - `label`: float (`1.0` = win, `0.0` = loss, `np.nan` = insufficient future bars / invalid ATR)
    - `return_pct`: realized trade return `(exit_price - entry) / entry`
    - `barrier_hit`: `1` (upper), `-1` (lower), `0` (vertical/time), `np.nan` if unlabeled
    - `holding_days`: number of sessions held (`1..horizon_sessions`), `np.nan` if unlabeled
    """
    out = df.copy()
    if len(out) <= horizon_sessions or atr_col not in out.columns:
        for col in ("label", "return_pct", "barrier_hit", "holding_days"):
            out[col] = np.nan
        return out

    labels, returns, barriers, holding = _vectorized_triple_barrier_arrays(
        opens=out["open"].to_numpy(dtype=np.float64),
        highs=out["high"].to_numpy(dtype=np.float64),
        lows=out["low"].to_numpy(dtype=np.float64),
        closes=out["close"].to_numpy(dtype=np.float64),
        atrs=out[atr_col].to_numpy(dtype=np.float64),
        same_symbol_mask=None,
        upper_atr_mult=upper_atr_mult,
        lower_atr_mult=lower_atr_mult,
        horizon_sessions=horizon_sessions,
        time_exit_threshold=time_exit_threshold,
        round_trip_cost=round_trip_cost,
    )
    out["label"] = labels
    out["return_pct"] = returns
    out["barrier_hit"] = barriers
    out["holding_days"] = holding
    return out


def label_dataset(
    df: pd.DataFrame,
    upper_atr_mult: float = DEFAULT_UPPER_ATR_MULT,
    lower_atr_mult: float = DEFAULT_LOWER_ATR_MULT,
    horizon_sessions: int = DEFAULT_HORIZON_SESSIONS,
    time_exit_threshold: float = DEFAULT_TIME_EXIT_THRESHOLD,
    atr_col: str = "atr_14",
    drop_unlabeled: bool = False,
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
    excess_return_mode: bool = False,
) -> pd.DataFrame:
    """Apply vectorized triple-barrier labeling across a multi-symbol feature DataFrame."""
    if df.empty or atr_col not in df.columns:
        out = df.copy()
        for col in ("label", "return_pct", "barrier_hit", "holding_days"):
            out[col] = np.nan
        return out

    out = df.sort_values(["symbol", "date"]).reset_index(drop=True).copy()
    syms = out["symbol"].to_numpy()
    n = len(out)

    # Row i is valid only if row i + horizon_sessions belongs to the same symbol
    same_sym = np.zeros(n, dtype=bool)
    if n > horizon_sessions:
        same_sym[: n - horizon_sessions] = syms[: n - horizon_sessions] == syms[horizon_sessions:]

    labels, returns, barriers, holding = _vectorized_triple_barrier_arrays(
        opens=out["open"].to_numpy(dtype=np.float64),
        highs=out["high"].to_numpy(dtype=np.float64),
        lows=out["low"].to_numpy(dtype=np.float64),
        closes=out["close"].to_numpy(dtype=np.float64),
        atrs=out[atr_col].to_numpy(dtype=np.float64),
        same_symbol_mask=same_sym,
        upper_atr_mult=upper_atr_mult,
        lower_atr_mult=lower_atr_mult,
        horizon_sessions=horizon_sessions,
        time_exit_threshold=time_exit_threshold,
        round_trip_cost=round_trip_cost,
    )

    out["label"] = labels
    out["return_pct"] = returns
    out["barrier_hit"] = barriers
    out["holding_days"] = holding

    # Cross-sectional alpha vs same-date universe median return (zero-cost, no external benchmark required)
    if "date" in out.columns:
        date_median = out.groupby("date")["return_pct"].transform("median")
        out["alpha_return_pct"] = out["return_pct"] - date_median
        if excess_return_mode:
            alpha = out["alpha_return_pct"].to_numpy(dtype=np.float64)
            out["label"] = np.where(
                np.isfinite(alpha),
                np.where(alpha > time_exit_threshold, 1.0, 0.0),
                np.nan,
            )

    if drop_unlabeled:
        out = out.dropna(subset=["label"]).reset_index(drop=True)
    return out
