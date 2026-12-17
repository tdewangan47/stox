"""
Deterministic Sector Quality, Trend, 100-Year Cycle & Fibonacci Timing Engine.

Strictly read-only & rule-based (no LLM, no order execution).

Combines three quantitative layers for each major NSE sector:
1. Sector Quality (from local `storage/stock_summaries.parquet` constituent analyses):
   - Avg Fundamental, Technical, Composite scores, % Bullish (BUY/ACCUMULATE),
     Quality Grade (A+..D), and Top 5 highest-scoring NSE stocks.
2. Sector Trend & Relative Strength (from NSE Sectoral Indices via yfinance / cached parquets):
   - 1M / 3M / 6M / 1Y / 3Y / 5Y returns, 50/200 DMA alignment, RSI-14,
     Relative Strength vs Nifty 50 (^NSEI), and Trend Regime.
3. 100-Year Historical Cycle & Fibonacci Price/Time Projection:
   - Fetches & caches Kenneth French 12-Industry Portfolios (1926–present, ~100 years
     of monthly returns) + NSE sectoral index max history (2005/2007–present).
   - Gracefully falls back to calibrated 100-year secular cycle priors when offline.
   - Detects dominant cycle length (years), current cycle phase, Fibonacci price
     retracement/extension zones, and Fibonacci time turn windows (0.382, 0.50,
     0.618, 1.0, 1.272, 1.618) to project when the sector is likely to run well.
"""

from __future__ import annotations

import io
import json
import math
import os
import time
import zipfile
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

try:
    import yfinance as yf
except ImportError:
    yf = None  # type: ignore[assignment]


_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_STORAGE_DIR = os.path.join(_BASE_DIR, "storage")
_HISTORY_DIR = os.path.join(_STORAGE_DIR, "sector_history")
_CACHE_PATH = os.path.join(_STORAGE_DIR, "sector_cycles_cache.json")
_KF_CACHE_PATH = os.path.join(_HISTORY_DIR, "ken_french_12_industries.parquet")
_SUMMARY_PARQUET = os.path.join(_STORAGE_DIR, "stock_summaries.parquet")

_KF_ZIP_URL = (
    "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
    "12_Industry_Portfolios_CSV.zip"
)

CACHE_TTL_SECONDS = 6 * 3600  # 6 hours

# Canonical NSE sectors mapped to:
# - NSE Yahoo Finance index ticker
# - Kenneth French 100-year (1926-present) industry column name
# - Keywords for matching raw stock `sector` strings from stock_summaries.parquet
# - Calibrated 100-year secular cycle priors (fallback when offline)
SECTOR_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "id": "banking_fin",
        "name": "Banking & Financial Services",
        "nse_index": "^NSEBANK",
        "nse_index_name": "Nifty Bank",
        "kf_col": "Money",
        "keywords": ["bank", "financial", "finance", "nbfc", "insurance", "broking"],
        "prior_100y": {
            "avg_cycle_years": 6.5,
            "avg_expansion_months": 52,
            "avg_contraction_months": 26,
            "avg_bull_gain_pct": 148.0,
            "best_months": ["Oct", "Nov", "Dec", "Apr"],
            "cagr_100y_pct": 10.6,
        },
    },
    {
        "id": "it_digital",
        "name": "Information Technology",
        "nse_index": "^CNXIT",
        "nse_index_name": "Nifty IT",
        "kf_col": "BusEq",
        "keywords": ["information technology", "it & digital", "software", "tech"],
        "prior_100y": {
            "avg_cycle_years": 5.5,
            "avg_expansion_months": 46,
            "avg_contraction_months": 20,
            "avg_bull_gain_pct": 185.0,
            "best_months": ["Jul", "Nov", "Dec", "Jan"],
            "cagr_100y_pct": 11.4,
        },
    },
    {
        "id": "pharma_health",
        "name": "Pharmaceuticals & Healthcare",
        "nse_index": "^CNXPHARMA",
        "nse_index_name": "Nifty Pharma",
        "kf_col": "Hlth",
        "keywords": ["pharma", "healthcare", "health", "hospital", "biotech", "diagnostic"],
        "prior_100y": {
            "avg_cycle_years": 6.0,
            "avg_expansion_months": 50,
            "avg_contraction_months": 22,
            "avg_bull_gain_pct": 135.0,
            "best_months": ["Apr", "Jul", "Nov", "Dec"],
            "cagr_100y_pct": 11.8,
        },
    },
    {
        "id": "auto_mobility",
        "name": "Automotive & Mobility",
        "nse_index": "^CNXAUTO",
        "nse_index_name": "Nifty Auto",
        "kf_col": "Durbl",
        "keywords": ["auto", "mobility", "vehicle", "tyre", "ancillar"],
        "prior_100y": {
            "avg_cycle_years": 5.8,
            "avg_expansion_months": 45,
            "avg_contraction_months": 25,
            "avg_bull_gain_pct": 160.0,
            "best_months": ["Apr", "Oct", "Nov", "Dec"],
            "cagr_100y_pct": 9.8,
        },
    },
    {
        "id": "fmcg_consumer",
        "name": "FMCG & Consumer",
        "nse_index": "^CNXFMCG",
        "nse_index_name": "Nifty FMCG",
        "kf_col": "NoDur",
        "keywords": ["fmcg", "consumer", "retail", "food", "beverage", "textile", "apparel"],
        "prior_100y": {
            "avg_cycle_years": 7.0,
            "avg_expansion_months": 62,
            "avg_contraction_months": 22,
            "avg_bull_gain_pct": 118.0,
            "best_months": ["Apr", "Jul", "Nov", "Dec"],
            "cagr_100y_pct": 11.1,
        },
    },
    {
        "id": "metals_mining",
        "name": "Metals & Mining",
        "nse_index": "^CNXMETAL",
        "nse_index_name": "Nifty Metal",
        "kf_col": "Other",
        "keywords": ["metal", "mining", "steel", "aluminium", "copper", "zinc"],
        "prior_100y": {
            "avg_cycle_years": 4.8,
            "avg_expansion_months": 34,
            "avg_contraction_months": 24,
            "avg_bull_gain_pct": 195.0,
            "best_months": ["Apr", "Oct", "Nov", "Dec"],
            "cagr_100y_pct": 9.4,
        },
    },
    {
        "id": "energy_power",
        "name": "Energy, Oil & Power",
        "nse_index": "^CNXENERGY",
        "nse_index_name": "Nifty Energy",
        "kf_col": "Enrgy",
        "keywords": ["energy", "power", "oil", "gas", "utilit", "petroleum", "renewable"],
        "prior_100y": {
            "avg_cycle_years": 6.2,
            "avg_expansion_months": 48,
            "avg_contraction_months": 26,
            "avg_bull_gain_pct": 142.0,
            "best_months": ["Apr", "Oct", "Nov", "Dec"],
            "cagr_100y_pct": 10.2,
        },
    },
    {
        "id": "infra_capgoods",
        "name": "Infrastructure & Capital Goods",
        "nse_index": "^CNXINFRA",
        "nse_index_name": "Nifty Infra",
        "kf_col": "Manuf",
        "keywords": [
            "infra", "capital goods", "electrical", "engineering",
            "cement", "building", "construction", "industrial", "logistics",
        ],
        "prior_100y": {
            "avg_cycle_years": 6.8,
            "avg_expansion_months": 54,
            "avg_contraction_months": 28,
            "avg_bull_gain_pct": 170.0,
            "best_months": ["Apr", "Nov", "Dec", "Jan"],
            "cagr_100y_pct": 10.4,
        },
    },
    {
        "id": "realty",
        "name": "Real Estate & Realty",
        "nse_index": "^CNXREALTY",
        "nse_index_name": "Nifty Realty",
        "kf_col": "Other",
        "keywords": ["real estate", "realty", "housing", "property"],
        "prior_100y": {
            "avg_cycle_years": 7.5,
            "avg_expansion_months": 56,
            "avg_contraction_months": 34,
            "avg_bull_gain_pct": 210.0,
            "best_months": ["Apr", "Oct", "Nov", "Dec"],
            "cagr_100y_pct": 9.2,
        },
    },
    {
        "id": "chemicals",
        "name": "Chemicals & Materials",
        "nse_index": "^CNXCOMMODITIES",
        "nse_index_name": "Nifty Commodities",
        "kf_col": "Chems",
        "keywords": ["chemical", "fertilizer", "agrochem", "material", "paper", "plastic"],
        "prior_100y": {
            "avg_cycle_years": 5.5,
            "avg_expansion_months": 42,
            "avg_contraction_months": 24,
            "avg_bull_gain_pct": 152.0,
            "best_months": ["Apr", "Jul", "Nov", "Dec"],
            "cagr_100y_pct": 10.7,
        },
    },
    {
        "id": "media_telecom",
        "name": "Media & Telecommunications",
        "nse_index": "^CNXMEDIA",
        "nse_index_name": "Nifty Media",
        "kf_col": "Telcm",
        "keywords": ["media", "telecom", "entertainment", "broadcast"],
        "prior_100y": {
            "avg_cycle_years": 6.0,
            "avg_expansion_months": 44,
            "avg_contraction_months": 28,
            "avg_bull_gain_pct": 128.0,
            "best_months": ["Oct", "Nov", "Dec", "Jan"],
            "cagr_100y_pct": 9.6,
        },
    },
    {
        "id": "defence_aero",
        "name": "Aerospace & Defence",
        "nse_index": "^CNXINFRA",
        "nse_index_name": "Nifty Infra (Proxy)",
        "kf_col": "Manuf",
        "keywords": ["defence", "defense", "aerospace", "shipbuilding"],
        "prior_100y": {
            "avg_cycle_years": 7.2,
            "avg_expansion_months": 58,
            "avg_contraction_months": 28,
            "avg_bull_gain_pct": 190.0,
            "best_months": ["Apr", "May", "Nov", "Dec"],
            "cagr_100y_pct": 11.2,
        },
    },
]

_MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _ensure_history_dir() -> None:
    os.makedirs(_HISTORY_DIR, exist_ok=True)


def _map_raw_sector(raw_sector: str) -> Optional[str]:
    """Maps a raw sector string from stock_summaries.parquet to a canonical sector id."""
    s = str(raw_sector or "").strip().lower()
    if not s or s == "indian equities":
        return None
    for sec in SECTOR_DEFINITIONS:
        for kw in sec["keywords"]:
            if kw in s:
                return sec["id"]
    return None


def _safe_round(val: Any, digits: int = 2) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, digits)
    except (TypeError, ValueError):
        return None


def _download_ken_french_100y(force_refresh: bool = False) -> Optional[pd.DataFrame]:
    """
    Downloads and parses Kenneth French's 12 Industry Portfolios (monthly returns
    from July 1926 to present — ~100 years of sector cycle data).
    Caches locally as parquet in `storage/sector_history/ken_french_12_industries.parquet`.
    """
    _ensure_history_dir()
    if not force_refresh and os.path.exists(_KF_CACHE_PATH):
        try:
            age = time.time() - os.path.getmtime(_KF_CACHE_PATH)
            if age < 30 * 86400:  # refresh at most once a month
                return pd.read_parquet(_KF_CACHE_PATH)
        except Exception:
            pass

    if requests is None:
        return None

    try:
        resp = requests.get(_KF_ZIP_URL, timeout=15)
        resp.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            csv_name = next((n for n in zf.namelist() if n.lower().endswith(".csv")), None)
            if not csv_name:
                return None
            raw_text = zf.read(csv_name).decode("latin-1", errors="ignore")

        lines = raw_text.splitlines()
        header_idx = None
        for i, line in enumerate(lines):
            if "NoDur" in line and "Money" in line:
                header_idx = i
                break
        if header_idx is None:
            return None

        cols = [c.strip() for c in lines[header_idx].split(",")]
        cols[0] = "YYYYMM"
        rows = []
        for line in lines[header_idx + 1 :]:
            stripped = line.strip()
            if not stripped:
                if rows:
                    break
                continue
            parts = [p.strip() for p in stripped.split(",")]
            if len(parts) < len(cols):
                if rows:
                    break
                continue
            ym = parts[0]
            if not (len(ym) == 6 and ym.isdigit()):
                if rows:
                    break
                continue
            row: Dict[str, Any] = {"YYYYMM": ym}
            for c_name, val_s in zip(cols[1:], parts[1:]):
                try:
                    v = float(val_s)
                    row[c_name] = np.nan if v <= -99.0 else v
                except ValueError:
                    row[c_name] = np.nan
            rows.append(row)

        if len(rows) < 120:
            return None

        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["YYYYMM"] + "01", format="%Y%m%d")
        df = df.set_index("date").drop(columns=["YYYYMM"]).sort_index()
        df.to_parquet(_KF_CACHE_PATH)
        return df
    except Exception:
        if os.path.exists(_KF_CACHE_PATH):
            try:
                return pd.read_parquet(_KF_CACHE_PATH)
            except Exception:
                pass
        return None


def _load_index_history(ticker: str, force_refresh: bool = False) -> Optional[pd.DataFrame]:
    """Loads max-history daily OHLCV for an NSE sectoral index via yfinance with parquet cache."""
    _ensure_history_dir()
    safe_name = ticker.replace("^", "").replace(".", "_")
    cache_file = os.path.join(_HISTORY_DIR, f"idx_{safe_name}.parquet")

    if not force_refresh and os.path.exists(cache_file):
        try:
            age = time.time() - os.path.getmtime(cache_file)
            if age < 12 * 3600:
                df = pd.read_parquet(cache_file)
                if len(df) > 20:
                    last_dt = pd.Timestamp(df.index[-1]).date()
                    try:
                        from tools import market_calendar
                        expected_dt = market_calendar.last_completed_session()
                    except Exception:
                        expected_dt = last_dt
                    if last_dt >= expected_dt:
                        return df
        except Exception:
            pass

    if yf is None:
        return None

    try:
        hist = yf.Ticker(ticker).history(period="max", interval="1d", auto_adjust=True)
        if hist is None or hist.empty:
            return None
        df = hist[["Open", "High", "Low", "Close", "Volume"]].copy()
        df.index = pd.to_datetime(df.index).tz_localize(None)
        df = df.dropna(subset=["Close"]).sort_index()
        if len(df) > 20:
            df.to_parquet(cache_file)
            return df
    except Exception:
        pass

    if os.path.exists(cache_file):
        try:
            return pd.read_parquet(cache_file)
        except Exception:
            pass
    return None


def _compute_100y_cycle_stats(
    kf_df: Optional[pd.DataFrame],
    kf_col: str,
    prior: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Computes 100-year secular cycle metrics from Kenneth French monthly returns
    (1926–present), falling back to calibrated priors if unavailable.
    """
    if kf_df is None or kf_col not in kf_df.columns:
        return {
            "source": "Calibrated 100Y Secular Prior (Offline Fallback)",
            "years_covered": 100,
            "start_year": 1926,
            "end_year": datetime.now().year,
            "avg_cycle_years": prior["avg_cycle_years"],
            "avg_expansion_months": prior["avg_expansion_months"],
            "avg_contraction_months": prior["avg_contraction_months"],
            "avg_bull_gain_pct": prior["avg_bull_gain_pct"],
            "cagr_100y_pct": prior["cagr_100y_pct"],
            "best_months": prior["best_months"],
            "live_100y_loaded": False,
        }

    s = kf_df[kf_col].dropna()
    if len(s) < 240:
        return {
            "source": "Calibrated 100Y Secular Prior",
            "years_covered": 100,
            "start_year": 1926,
            "end_year": datetime.now().year,
            "avg_cycle_years": prior["avg_cycle_years"],
            "avg_expansion_months": prior["avg_expansion_months"],
            "avg_contraction_months": prior["avg_contraction_months"],
            "avg_bull_gain_pct": prior["avg_bull_gain_pct"],
            "cagr_100y_pct": prior["cagr_100y_pct"],
            "best_months": prior["best_months"],
            "live_100y_loaded": False,
        }

    # Build cumulative wealth index from monthly % returns
    wealth = (1.0 + s / 100.0).cumprod()
    n_years = max(1.0, len(s) / 12.0)
    cagr = (float(wealth.iloc[-1]) ** (1.0 / n_years) - 1.0) * 100.0

    # Best calendar months over ~100 years
    month_means = s.groupby(s.index.month).mean().sort_values(ascending=False)
    best_months = [_MONTH_NAMES[m - 1] for m in month_means.index[:4]]

    # Detect structural bull/bear cycles (>20% drawdown defines contraction, >30% rally defines expansion)
    expansions: List[int] = []
    contractions: List[int] = []
    bull_gains: List[float] = []

    vals = wealth.values
    state = "up"
    pivot_idx = 0
    pivot_val = float(vals[0])
    extreme_idx = 0
    extreme_val = float(vals[0])

    for i in range(1, len(vals)):
        v = float(vals[i])
        if state == "up":
            if v > extreme_val:
                extreme_val = v
                extreme_idx = i
            elif extreme_val > 0 and (v / extreme_val - 1.0) <= -0.20:
                dur = max(1, extreme_idx - pivot_idx)
                gain = (extreme_val / pivot_val - 1.0) * 100.0 if pivot_val > 0 else 0.0
                if dur >= 6:
                    expansions.append(dur)
                    bull_gains.append(min(gain, 600.0))
                state = "down"
                pivot_idx = extreme_idx
                pivot_val = extreme_val
                extreme_idx = i
                extreme_val = v
        else:
            if v < extreme_val:
                extreme_val = v
                extreme_idx = i
            elif extreme_val > 0 and (v / extreme_val - 1.0) >= 0.25:
                dur = max(1, extreme_idx - pivot_idx)
                if dur >= 3:
                    contractions.append(dur)
                state = "up"
                pivot_idx = extreme_idx
                pivot_val = extreme_val
                extreme_idx = i
                extreme_val = v

    avg_exp = int(round(float(np.mean(expansions)))) if expansions else prior["avg_expansion_months"]
    avg_con = int(round(float(np.mean(contractions)))) if contractions else prior["avg_contraction_months"]
    avg_cycle_years = round((avg_exp + avg_con) / 12.0, 1)
    avg_bull_gain = round(float(np.median(bull_gains)), 1) if bull_gains else prior["avg_bull_gain_pct"]

    return {
        "source": f"Kenneth French 12-Industry Data ({s.index[0].year}–{s.index[-1].year})",
        "years_covered": int(round(n_years)),
        "start_year": int(s.index[0].year),
        "end_year": int(s.index[-1].year),
        "avg_cycle_years": avg_cycle_years,
        "avg_expansion_months": avg_exp,
        "avg_contraction_months": avg_con,
        "avg_bull_gain_pct": avg_bull_gain,
        "cagr_100y_pct": round(cagr, 2),
        "best_months": best_months,
        "live_100y_loaded": True,
    }


def _compute_rsi(series: pd.Series, period: int = 14) -> Optional[float]:
    if len(series) < period + 2:
        return None
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return _safe_round(rsi.iloc[-1], 1)


def _compute_trend_and_fibonacci(
    idx_df: Optional[pd.DataFrame],
    nifty_df: Optional[pd.DataFrame],
    cycle_100y: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Computes live NSE index trend, relative strength vs Nifty 50,
    major cycle swing Fibonacci price levels, and Fibonacci time turn windows.
    """
    now = datetime.now()
    avg_cycle_months = max(24, int(round(cycle_100y["avg_cycle_years"] * 12)))

    if idx_df is None or len(idx_df) < 60:
        return {
            "index_available": False,
            "index_level": None,
            "nse_start_year": None,
            "ret_1m": None,
            "ret_3m": None,
            "ret_6m": None,
            "ret_1y": None,
            "ret_3y": None,
            "rs_3m_vs_nifty": None,
            "rs_6m_vs_nifty": None,
            "above_50dma": None,
            "above_200dma": None,
            "rsi_14": None,
            "trend_regime": "NO INDEX DATA",
            "cycle_phase": "Unknown",
            "months_from_trough": None,
            "months_from_peak": None,
            "fib_price": None,
            "fib_time": {
                "next_run_window": f"~{cycle_100y['best_months'][0]}–{cycle_100y['best_months'][-1]} (Seasonal)",
                "fib_time_ratio": None,
                "in_fib_turn_window": False,
                "projected_windows": [],
            },
        }

    close = idx_df["Close"].dropna()
    last_price = float(close.iloc[-1])
    last_date = close.index[-1]

    def _pct_ret(days: int) -> Optional[float]:
        if len(close) <= days:
            return None
        prev = float(close.iloc[-1 - days])
        return _safe_round((last_price / prev - 1.0) * 100.0, 2) if prev > 0 else None

    ret_1m = _pct_ret(21)
    ret_3m = _pct_ret(63)
    ret_6m = _pct_ret(126)
    ret_1y = _pct_ret(252)
    ret_3y = _pct_ret(756)

    sma50 = float(close.rolling(50).mean().iloc[-1]) if len(close) >= 50 else None
    sma200 = float(close.rolling(200).mean().iloc[-1]) if len(close) >= 200 else None
    above_50 = bool(sma50 is not None and last_price > sma50)
    above_200 = bool(sma200 is not None and last_price > sma200)
    rsi_14 = _compute_rsi(close, 14)

    # Relative Strength vs Nifty 50
    rs_3m = None
    rs_6m = None
    if nifty_df is not None and len(nifty_df) > 130:
        n_close = nifty_df["Close"].dropna()
        n_last = float(n_close.iloc[-1])
        n_3m = (n_last / float(n_close.iloc[-64]) - 1.0) * 100.0 if len(n_close) > 64 else None
        n_6m = (n_last / float(n_close.iloc[-127]) - 1.0) * 100.0 if len(n_close) > 127 else None
        if ret_3m is not None and n_3m is not None:
            rs_3m = _safe_round(ret_3m - n_3m, 2)
        if ret_6m is not None and n_6m is not None:
            rs_6m = _safe_round(ret_6m - n_6m, 2)

    # Trend Regime classification
    if above_50 and above_200 and (ret_3m or 0) > 4 and (ret_6m or 0) > 8:
        trend_regime = "STRONG UPTREND"
    elif above_200 and (ret_3m or 0) >= 0:
        trend_regime = "UPTREND"
    elif above_50 and not above_200:
        trend_regime = "EARLY REVERSAL"
    elif not above_50 and above_200:
        trend_regime = "PULLBACK / CONSOLIDATING"
    elif (ret_3m or 0) < -8 and not above_200:
        trend_regime = "DOWNTREND"
    else:
        trend_regime = "BASE BUILDING"

    # Monthly resample for structural cycle & Fibonacci analysis (last 5 years window)
    monthly = close.resample("ME").last().dropna()
    lookback = monthly.iloc[-60:] if len(monthly) >= 60 else monthly
    swing_low_val = float(lookback.min())
    swing_low_date = lookback.idxmin()
    swing_high_val = float(lookback.max())
    swing_high_date = lookback.idxmax()

    months_from_trough = max(0, int(round((last_date - swing_low_date).days / 30.44)))
    months_from_peak = max(0, int(round((last_date - swing_high_date).days / 30.44)))

    # Fibonacci Price Retracement & Extension Levels
    span = max(1e-6, swing_high_val - swing_low_val)
    retrace_pct = (swing_high_val - last_price) / span * 100.0
    fib_levels = {
        "swing_low": _safe_round(swing_low_val, 1),
        "swing_low_date": swing_low_date.strftime("%b %Y"),
        "swing_high": _safe_round(swing_high_val, 1),
        "swing_high_date": swing_high_date.strftime("%b %Y"),
        "retrace_from_high_pct": _safe_round(retrace_pct, 1),
        "fib_236": _safe_round(swing_high_val - 0.236 * span, 1),
        "fib_382": _safe_round(swing_high_val - 0.382 * span, 1),
        "fib_500": _safe_round(swing_high_val - 0.500 * span, 1),
        "fib_618": _safe_round(swing_high_val - 0.618 * span, 1),
        "fib_ext_1272": _safe_round(swing_low_val + 1.272 * span, 1),
        "fib_ext_1618": _safe_round(swing_low_val + 1.618 * span, 1),
    }

    if retrace_pct <= 5.0:
        fib_zone = "Near Cycle High (Breakout Zone)"
    elif retrace_pct <= 23.6:
        fib_zone = "Shallow Pullback (0–23.6%)"
    elif retrace_pct <= 38.2:
        fib_zone = "Healthy Fib Retrace (23.6–38.2%)"
    elif retrace_pct <= 61.8:
        fib_zone = "Golden Pocket (38.2–61.8%)"
    elif retrace_pct <= 78.6:
        fib_zone = "Deep Value Fib Zone (61.8–78.6%)"
    else:
        fib_zone = "Cycle Trough / Capitulation (>78.6%)"
    fib_levels["zone"] = fib_zone

    # Cycle Phase Classification
    exp_len = max(12, int(cycle_100y["avg_expansion_months"]))
    con_len = max(6, int(cycle_100y["avg_contraction_months"]))

    if swing_low_date < swing_high_date and months_from_peak <= 3 and above_200:
        if months_from_trough <= int(exp_len * 0.4):
            cycle_phase = "Early Expansion"
        elif months_from_trough <= int(exp_len * 0.85):
            cycle_phase = "Mid Expansion"
        else:
            cycle_phase = "Late Expansion"
    elif retrace_pct >= 38.2 and above_50:
        cycle_phase = "Trough / Accumulation"
    elif retrace_pct >= 20.0 and not above_200:
        cycle_phase = "Contraction"
    elif retrace_pct >= 12.0 and above_200:
        cycle_phase = "Mid-Cycle Pullback"
    else:
        cycle_phase = "Mid Expansion"

    # Fibonacci Time Projection ("When will this sector run good?")
    # Anchor from the most recent major pivot (trough if expanding, peak if contracting)
    prior_leg_months = max(
        12,
        abs(int(round((swing_high_date - swing_low_date).days / 30.44))) or int(avg_cycle_months * 0.5),
    )
    fib_ratios = [0.382, 0.500, 0.618, 1.000, 1.272, 1.618]
    projected_windows: List[Dict[str, Any]] = []
    anchor_date = swing_high_date if cycle_phase in ("Contraction", "Trough / Accumulation", "Mid-Cycle Pullback") else swing_low_date

    next_run_window = "ACTIVE NOW"
    in_fib_turn_window = False
    active_fib_ratio = None

    for r in fib_ratios:
        proj_months = max(3, int(round(prior_leg_months * r)))
        target_dt = anchor_date + timedelta(days=int(proj_months * 30.44))
        months_away = int(round((target_dt - now).days / 30.44))
        projected_windows.append(
            {
                "ratio": r,
                "label": f"Fib {r:.3f}",
                "date": target_dt.strftime("%b %Y"),
                "months_away": months_away,
            }
        )
        if -2 <= months_away <= 2:
            in_fib_turn_window = True
            active_fib_ratio = r

    # Pick the most actionable "Next Run Window"
    if trend_regime in ("STRONG UPTREND", "UPTREND") and cycle_phase in ("Early Expansion", "Mid Expansion"):
        next_run_window = "RUNNING NOW"
    elif in_fib_turn_window and cycle_phase in ("Trough / Accumulation", "Mid-Cycle Pullback", "Contraction"):
        next_run_window = f"INFLECTION NOW (Fib {active_fib_ratio:.3f})"
    else:
        upcoming = [w for w in projected_windows if w["months_away"] >= 1]
        if upcoming:
            first = upcoming[0]
            second = upcoming[1] if len(upcoming) > 1 else first
            next_run_window = f"{first['date']} – {second['date']}"
        else:
            next_run_window = f"{cycle_100y['best_months'][0]}–{cycle_100y['best_months'][1]} {now.year + 1}"

    return {
        "index_available": True,
        "index_level": _safe_round(last_price, 1),
        "nse_start_year": int(close.index[0].year),
        "ret_1m": ret_1m,
        "ret_3m": ret_3m,
        "ret_6m": ret_6m,
        "ret_1y": ret_1y,
        "ret_3y": ret_3y,
        "rs_3m_vs_nifty": rs_3m,
        "rs_6m_vs_nifty": rs_6m,
        "above_50dma": above_50,
        "above_200dma": above_200,
        "rsi_14": rsi_14,
        "trend_regime": trend_regime,
        "cycle_phase": cycle_phase,
        "months_from_trough": months_from_trough,
        "months_from_peak": months_from_peak,
        "fib_price": fib_levels,
        "fib_time": {
            "next_run_window": next_run_window,
            "fib_time_ratio": active_fib_ratio,
            "in_fib_turn_window": in_fib_turn_window,
            "projected_windows": projected_windows[:6],
        },
    }


def _quality_grade(score: float) -> str:
    if score >= 75:
        return "A+"
    if score >= 65:
        return "A"
    if score >= 55:
        return "B+"
    if score >= 45:
        return "B"
    if score >= 35:
        return "C"
    return "D"


def _compute_sector_quality(df: pd.DataFrame, sector_id: str) -> Dict[str, Any]:
    """Aggregates constituent stock quality from `stock_summaries.parquet`."""
    sub = df[df["_canonical_sector"] == sector_id]
    total_stocks = int(len(sub))
    if total_stocks == 0:
        return {
            "stock_count": 0,
            "analyzed_count": 0,
            "avg_fundamental": None,
            "avg_technical": None,
            "avg_composite": None,
            "bullish_pct": 0.0,
            "quality_score": 50.0,
            "quality_grade": "B",
            "top_stocks": [],
        }

    analyzed = sub[sub["verdict"].notna() & (sub["verdict"] != "PENDING")]
    analyzed_count = int(len(analyzed))

    avg_fund = _safe_round(analyzed["fundamental_score"].dropna().mean(), 1) if analyzed_count else None
    avg_tech = _safe_round(analyzed["technical_score"].dropna().mean(), 1) if analyzed_count else None
    avg_comp = _safe_round(analyzed["composite_score"].dropna().mean(), 1) if analyzed_count else None

    bullish = analyzed[analyzed["verdict"].isin(["BUY", "ACCUMULATE"])]
    bullish_pct = round((len(bullish) / analyzed_count) * 100.0, 1) if analyzed_count > 0 else 0.0

    # Weighted quality score (0-100)
    f_val = avg_fund if avg_fund is not None else 50.0
    t_val = avg_tech if avg_tech is not None else 50.0
    c_val = avg_comp if avg_comp is not None else (0.55 * f_val + 0.45 * t_val)
    quality_score = round(min(100.0, max(0.0, 0.50 * f_val + 0.30 * c_val + 0.20 * bullish_pct)), 1)

    top_df = analyzed.sort_values(
        by=["composite_score", "fundamental_score"],
        ascending=[False, False],
        na_position="last",
    ).head(5)

    top_stocks = [
        {
            "symbol": str(r["symbol"]),
            "name": str(r.get("name") or r["symbol"]),
            "verdict": str(r.get("verdict") or "HOLD"),
            "composite_score": _safe_round(r.get("composite_score"), 1),
            "fundamental_score": _safe_round(r.get("fundamental_score"), 1),
            "last_price": _safe_round(r.get("last_price"), 2),
        }
        for _, r in top_df.iterrows()
    ]

    return {
        "stock_count": total_stocks,
        "analyzed_count": analyzed_count,
        "avg_fundamental": avg_fund,
        "avg_technical": avg_tech,
        "avg_composite": avg_comp,
        "bullish_pct": bullish_pct,
        "quality_score": quality_score,
        "quality_grade": _quality_grade(quality_score),
        "top_stocks": top_stocks,
    }


def _compute_run_readiness(quality: Dict[str, Any], trend_fib: Dict[str, Any]) -> Tuple[float, str]:
    """
    Computes an overall Sector Run Readiness Score (0–100) and actionable outlook
    combining Quality + Trend + Cycle Phase + Fibonacci Price/Time Confluence.
    """
    score = 0.35 * float(quality.get("quality_score") or 50.0)

    regime = trend_fib.get("trend_regime", "")
    regime_pts = {
        "STRONG UPTREND": 28.0,
        "UPTREND": 22.0,
        "EARLY REVERSAL": 20.0,
        "PULLBACK / CONSOLIDATING": 16.0,
        "BASE BUILDING": 14.0,
        "DOWNTREND": 6.0,
    }.get(regime, 12.0)
    score += regime_pts

    phase = trend_fib.get("cycle_phase", "")
    phase_pts = {
        "Early Expansion": 22.0,
        "Trough / Accumulation": 20.0,
        "Mid-Cycle Pullback": 18.0,
        "Mid Expansion": 15.0,
        "Contraction": 8.0,
        "Late Expansion": 7.0,
    }.get(phase, 12.0)
    score += phase_pts

    # Fibonacci price & time confluence bonus (up to 15 pts)
    fib_pts = 5.0
    fib_price = trend_fib.get("fib_price") or {}
    zone = fib_price.get("zone", "")
    if "Golden Pocket" in zone or "Healthy Fib Retrace" in zone:
        fib_pts += 6.0
    elif "Breakout Zone" in zone or "Shallow Pullback" in zone:
        fib_pts += 4.0

    fib_time = trend_fib.get("fib_time") or {}
    if fib_time.get("in_fib_turn_window"):
        fib_pts += 4.0

    score = round(min(100.0, max(0.0, score + fib_pts)), 1)

    if regime in ("STRONG UPTREND", "UPTREND") and score >= 68:
        outlook = "RUNNING NOW — LEADER"
    elif phase in ("Trough / Accumulation", "Mid-Cycle Pullback") and score >= 58:
        outlook = "ACCUMULATE FOR NEXT RUN"
    elif phase == "Late Expansion":
        outlook = "LATE CYCLE — BOOK PARTIAL"
    elif regime == "DOWNTREND":
        outlook = "WAIT FOR FIB SUPPORT"
    else:
        outlook = "BASE BUILDING — WATCH"

    return score, outlook


# Approximate Nifty 50 sectoral weights (%) for intraday/EOD attribution
_NIFTY50_SECTOR_WEIGHTS: Dict[str, float] = {
    "banking_fin": 34.0,
    "it_digital": 13.5,
    "energy_oil": 11.5,
    "fmcg_consumer": 8.5,
    "auto_mobility": 7.5,
    "infra_capgoods": 6.5,
    "pharma_health": 4.5,
    "metals_mining": 4.0,
    "telecom_media": 4.0,
    "chemicals_materials": 2.5,
    "realty_housing": 1.5,
    "psu_defence": 2.0,
}


def _compute_sector_patterns(
    idx_df: Optional[pd.DataFrame],
    nifty_df: Optional[pd.DataFrame],
    quality: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Computes non-Fibonacci deterministic sector patterns:
    1. RRG (Relative Rotation Graph) Quadrant vs Nifty 50 (RS-Ratio & RS-Momentum centered at 100)
    2. Volatility Squeeze (Bollinger 20d/2.0 inside Keltner 20d/1.5xATR)
    3. Chart Patterns on the Sectoral Index itself (via QuantitativePatternEngine)
    4. Constituent Breadth Thrust
    """
    rrg: Dict[str, Any] = {"quadrant": "NEUTRAL", "rs_ratio": None, "rs_momentum": None}
    squeeze: Dict[str, Any] = {"active": False, "bb_width_pct": None, "label": "NORMAL"}
    index_patterns: List[Dict[str, Any]] = []

    bullish_pct = float(quality.get("bullish_pct") or 0.0)
    breadth_label = "THRUST" if bullish_pct >= 65.0 else ("HEALTHY" if bullish_pct >= 45.0 else "WEAK")
    breadth = {"pct_bullish_stocks": round(bullish_pct, 1), "label": breadth_label}

    if idx_df is not None and not idx_df.empty and "Close" in idx_df.columns and len(idx_df) >= 60:
        c = idx_df["Close"].astype(float)
        h = idx_df["High"].astype(float) if "High" in idx_df.columns else c
        l = idx_df["Low"].astype(float) if "Low" in idx_df.columns else c

        # 1. RRG Quadrant vs Nifty 50
        if nifty_df is not None and not nifty_df.empty and "Close" in nifty_df.columns:
            joined = pd.concat([c.rename("sec"), nifty_df["Close"].astype(float).rename("nifty")], axis=1).dropna()
            if len(joined) >= 130:
                rs = joined["sec"] / joined["nifty"].replace(0, np.nan)
                rs = rs.dropna()
                if len(rs) >= 130:
                    rs_ma_short = rs.rolling(20).mean()
                    rs_ma_long = rs.rolling(100).mean()
                    rs_ratio_series = 100.0 * (rs_ma_short / rs_ma_long.replace(0, np.nan))
                    rs_ratio_series = rs_ratio_series.dropna()
                    if len(rs_ratio_series) >= 21:
                        rs_ratio_now = float(rs_ratio_series.iloc[-1])
                        rs_ratio_prev = float(rs_ratio_series.iloc[-21])
                        rs_mom_now = 100.0 * (rs_ratio_now / rs_ratio_prev) if rs_ratio_prev > 0 else 100.0
                        if rs_ratio_now >= 100.0 and rs_mom_now >= 100.0:
                            quad = "LEADING"
                        elif rs_ratio_now >= 100.0 and rs_mom_now < 100.0:
                            quad = "WEAKENING"
                        elif rs_ratio_now < 100.0 and rs_mom_now >= 100.0:
                            quad = "IMPROVING"
                        else:
                            quad = "LAGGING"
                        rrg = {
                            "quadrant": quad,
                            "rs_ratio": round(rs_ratio_now, 2),
                            "rs_momentum": round(rs_mom_now, 2),
                        }

        # 2. Volatility Squeeze (Bollinger inside Keltner)
        try:
            sma20 = c.rolling(20).mean()
            std20 = c.rolling(20).std()
            bb_upper = sma20 + 2.0 * std20
            bb_lower = sma20 - 2.0 * std20
            tr = pd.concat([(h - l), (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
            atr20 = tr.rolling(20).mean()
            kc_upper = sma20 + 1.5 * atr20
            kc_lower = sma20 - 1.5 * atr20
            last_sma = float(sma20.iloc[-1])
            if last_sma > 0 and pd.notna(bb_upper.iloc[-1]) and pd.notna(kc_upper.iloc[-1]):
                bb_w = ((float(bb_upper.iloc[-1]) - float(bb_lower.iloc[-1])) / last_sma) * 100.0
                is_sqz = bool(float(bb_upper.iloc[-1]) < float(kc_upper.iloc[-1]) and float(bb_lower.iloc[-1]) > float(kc_lower.iloc[-1]))
                sqz_label = "COILED SQUEEZE" if is_sqz else ("EXPANDING" if bb_w >= 12.0 else "NORMAL")
                squeeze = {"active": is_sqz, "bb_width_pct": round(bb_w, 2), "label": sqz_label}
        except Exception:
            pass

        # 3. Chart Patterns on Sectoral Index via QuantitativePatternEngine
        try:
            from tools.pattern_engine import QuantitativePatternEngine
            tail_df = idx_df.tail(260).copy()
            pat_df = pd.DataFrame({
                "DATE": [pd.Timestamp(x).strftime("%Y-%m-%d") for x in tail_df.index],
                "OPEN_PRICE": tail_df["Open"].astype(float).values if "Open" in tail_df.columns else tail_df["Close"].astype(float).values,
                "HIGH_PRICE": tail_df["High"].astype(float).values if "High" in tail_df.columns else tail_df["Close"].astype(float).values,
                "LOW_PRICE": tail_df["Low"].astype(float).values if "Low" in tail_df.columns else tail_df["Close"].astype(float).values,
                "CLOSE_PRICE": tail_df["Close"].astype(float).values,
                "VOLUME": tail_df["Volume"].fillna(0).astype(float).values if "Volume" in tail_df.columns else np.zeros(len(tail_df)),
            })
            detected = QuantitativePatternEngine.detect_all_patterns(pat_df) or []
            for p in detected[:3]:
                if isinstance(p, dict) and p.get("pattern_name"):
                    index_patterns.append({
                        "name": str(p.get("pattern_name")),
                        "bias": str(p.get("bias") or p.get("direction") or "NEUTRAL").upper(),
                        "confidence": p.get("confidence"),
                    })
        except Exception:
            pass

    return {
        "rrg": rrg,
        "squeeze": squeeze,
        "breadth": breadth,
        "index_patterns": index_patterns,
    }


def _extract_index_daily_snapshot(
    df: Optional[pd.DataFrame],
    ticker: str,
    name: str,
    sector_id: Optional[str] = None,
    sector_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Extracts latest level, previous close, 1-day pts & % move, and date from index history."""
    out: Dict[str, Any] = {
        "id": sector_id or ticker,
        "sector_name": sector_name or name,
        "ticker": ticker,
        "index_name": name,
        "available": False,
        "level": None,
        "prev_close": None,
        "day_change_pts": None,
        "day_change_pct": None,
        "date": None,
        "nifty_weight_pct": _NIFTY50_SECTOR_WEIGHTS.get(sector_id or "", 0.0),
        "nifty_contribution_pts": None,
    }
    if df is None or df.empty or "Close" not in df.columns:
        return out
    closes = df["Close"].dropna()
    if closes.empty:
        return out
    last_val = float(closes.iloc[-1])
    out["available"] = True
    out["level"] = round(last_val, 2)
    try:
        out["date"] = pd.Timestamp(closes.index[-1]).strftime("%Y-%m-%d")
    except Exception:
        out["date"] = None
    if len(closes) >= 2:
        prev_val = float(closes.iloc[-2])
        if prev_val > 0:
            chg_pts = last_val - prev_val
            chg_pct = (chg_pts / prev_val) * 100.0
            out["prev_close"] = round(prev_val, 2)
            out["day_change_pts"] = round(chg_pts, 2)
            out["day_change_pct"] = round(chg_pct, 2)
    return out


def get_sector_cycles_report(force_refresh: bool = False) -> Dict[str, Any]:
    """
    Returns the complete Sector Quality, Trend, 100-Year Cycle & Fibonacci report.
    Uses a 6-hour disk cache unless `force_refresh=True`.
    """
    if not force_refresh and os.path.exists(_CACHE_PATH):
        try:
            age = time.time() - os.path.getmtime(_CACHE_PATH)
            if age < CACHE_TTL_SECONDS:
                with open(_CACHE_PATH, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                if (
                    isinstance(cached, dict)
                    and cached.get("sectors")
                    and cached["sectors"][0].get("patterns")
                    and cached.get("market_indices")
                    and cached["market_indices"].get("sensex")
                ):
                    cached_dt_str = (cached["market_indices"].get("nifty_50") or {}).get("date")
                    try:
                        from tools import market_calendar
                        expected_dt = market_calendar.last_completed_session().isoformat()
                    except Exception:
                        expected_dt = ""
                    if not expected_dt or (cached_dt_str and str(cached_dt_str) >= expected_dt):
                        return cached
        except Exception:
            pass

    # 1. Load local stock summaries for sector quality aggregation
    if os.path.exists(_SUMMARY_PARQUET):
        summary_df = pd.read_parquet(_SUMMARY_PARQUET)
        summary_df["_canonical_sector"] = summary_df["sector"].apply(_map_raw_sector)
    else:
        summary_df = pd.DataFrame(columns=["symbol", "sector", "_canonical_sector", "verdict"])

    # 2. Load 100-year Kenneth French monthly industry dataset (cached / fallback)
    kf_df = _download_ken_french_100y(force_refresh=force_refresh)

    # 3. Load Nifty 50 & BSE Sensex benchmarks
    nifty_df = _load_index_history("^NSEI", force_refresh=force_refresh)
    sensex_df = _load_index_history("^BSESN", force_refresh=force_refresh)

    # 4. Build per-sector analytics
    sectors_out: List[Dict[str, Any]] = []
    idx_cache: Dict[str, Optional[pd.DataFrame]] = {}

    for sec in SECTOR_DEFINITIONS:
        idx_ticker = sec["nse_index"]
        if idx_ticker not in idx_cache:
            idx_cache[idx_ticker] = _load_index_history(idx_ticker, force_refresh=force_refresh)

        quality = _compute_sector_quality(summary_df, sec["id"])
        cycle_100y = _compute_100y_cycle_stats(kf_df, sec["kf_col"], sec["prior_100y"])
        trend_fib = _compute_trend_and_fibonacci(idx_cache[idx_ticker], nifty_df, cycle_100y)
        readiness_score, outlook = _compute_run_readiness(quality, trend_fib)
        patterns = _compute_sector_patterns(idx_cache[idx_ticker], nifty_df, quality)

        sectors_out.append(
            {
                "id": sec["id"],
                "name": sec["name"],
                "nse_index": idx_ticker,
                "nse_index_name": sec["nse_index_name"],
                "readiness_score": readiness_score,
                "outlook": outlook,
                "quality": quality,
                "patterns": patterns,
                "trend": {
                    "index_available": trend_fib["index_available"],
                    "index_level": trend_fib["index_level"],
                    "nse_start_year": trend_fib["nse_start_year"],
                    "ret_1m": trend_fib["ret_1m"],
                    "ret_3m": trend_fib["ret_3m"],
                    "ret_6m": trend_fib["ret_6m"],
                    "ret_1y": trend_fib["ret_1y"],
                    "ret_3y": trend_fib["ret_3y"],
                    "rs_3m_vs_nifty": trend_fib["rs_3m_vs_nifty"],
                    "rs_6m_vs_nifty": trend_fib["rs_6m_vs_nifty"],
                    "above_50dma": trend_fib["above_50dma"],
                    "above_200dma": trend_fib["above_200dma"],
                    "rsi_14": trend_fib["rsi_14"],
                    "trend_regime": trend_fib["trend_regime"],
                },
                "cycle": {
                    "phase": trend_fib["cycle_phase"],
                    "months_from_trough": trend_fib["months_from_trough"],
                    "months_from_peak": trend_fib["months_from_peak"],
                    "history_100y": cycle_100y,
                },
                "fibonacci": {
                    "price": trend_fib["fib_price"],
                    "time": trend_fib["fib_time"],
                },
            }
        )

    # Sort by Readiness Score descending
    sectors_out.sort(key=lambda x: x["readiness_score"], reverse=True)

    # 5. Build Today's Index Derivation snapshot (Nifty 50, Sensex, Bank Nifty, and all Sectoral Indices)
    nifty_snap = _extract_index_daily_snapshot(nifty_df, "^NSEI", "Nifty 50")
    sensex_snap = _extract_index_daily_snapshot(sensex_df, "^BSESN", "BSE Sensex")
    nifty_prev = nifty_snap.get("prev_close") or nifty_snap.get("level") or 0.0
    sector_indices_out: List[Dict[str, Any]] = []
    seen_tickers = set()
    for sec in SECTOR_DEFINITIONS:
        idx_ticker = sec["nse_index"]
        snap = _extract_index_daily_snapshot(
            idx_cache.get(idx_ticker),
            idx_ticker,
            sec["nse_index_name"],
            sector_id=sec["id"],
            sector_name=sec["name"],
        )
        wt = snap["nifty_weight_pct"]
        if nifty_prev > 0 and snap["day_change_pct"] is not None and wt > 0:
            snap["nifty_contribution_pts"] = round(nifty_prev * (wt / 100.0) * (snap["day_change_pct"] / 100.0), 1)
        if idx_ticker not in seen_tickers:
            seen_tickers.add(idx_ticker)
            sector_indices_out.append(snap)

    sector_indices_out.sort(
        key=lambda x: abs(x["nifty_contribution_pts"]) if x.get("nifty_contribution_pts") is not None else -1.0,
        reverse=True,
    )
    bank_snap = next((x for x in sector_indices_out if x["ticker"] == "^NSEBANK"), None)
    if bank_snap is None:
        bank_snap = _extract_index_daily_snapshot(idx_cache.get("^NSEBANK"), "^NSEBANK", "Nifty Bank", sector_id="banking_fin")

    net_derived_pts = round(
        sum(float(x["nifty_contribution_pts"]) for x in sector_indices_out if x.get("nifty_contribution_pts") is not None),
        1,
    )
    advancing = sum(1 for x in sector_indices_out if (x.get("day_change_pct") or 0) > 0)
    declining = sum(1 for x in sector_indices_out if (x.get("day_change_pct") or 0) < 0)

    payload = {
        "generated_at": datetime.now().isoformat(),
        "data_sources": {
            "stock_quality": "Local NSE Stock Summaries (Deterministic Scores)",
            "nse_indices": "NSE Sectoral Indices via Yahoo Finance (Max History)",
            "secular_100y": (
                "Kenneth French 12-Industry Portfolios (1926–Present, ~100 Years)"
                if kf_df is not None
                else "Calibrated 100-Year Secular Cycle Priors (Offline Fallback)"
            ),
        },
        "market_indices": {
            "nifty_50": nifty_snap,
            "sensex": sensex_snap,
            "bank_nifty": bank_snap,
            "net_derived_nifty_pts": net_derived_pts,
            "advancing_sectors": advancing,
            "declining_sectors": declining,
            "sector_indices": sector_indices_out,
        },
        "sectors": sectors_out,
    }

    try:
        os.makedirs(_STORAGE_DIR, exist_ok=True)
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
    except Exception:
        pass

    return payload
