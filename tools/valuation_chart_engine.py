"""
Deterministic 5-Year Valuation & Fundamental Chart Engine (Screener.in-style).

Computes historical time-series for:
  - pe           : PE Ratio (Price / TTM EPS) with Median PE
  - sales_margin : Sales (Rs. Cr) bars + Operating Profit Margin (OPM %) & Net Margin (NPM %)
  - ev_ebitda    : EV / EBITDA with Median EV/EBITDA
  - pb           : Price to Book (Price / BVPS) with Median P/B
  - mcap_sales   : Market Cap / Sales with Median MCap/Sales

All calculations are 100% deterministic and rule-based, combining up to 5 years
of historical daily candles with annual & quarterly financial statements from
yfinance (with graceful fallback to cached fundamentals when offline).
"""

from __future__ import annotations

import math
import statistics
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

try:
    from tools.yf_quiet import silence_yfinance_logging
    silence_yfinance_logging()
except Exception:
    pass

SUPPORTED_CHART_TYPES = ("pe", "sales_margin", "ev_ebitda", "pb", "mcap_sales", "mcap", "sales")

_FUNDAMENTAL_SERIES_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL_SEC = 6 * 3600  # 6 hours


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _pick_row_value(df: Optional[pd.DataFrame], col: Any, candidates: Tuple[str, ...]) -> Optional[float]:
    if df is None or df.empty or col not in df.columns:
        return None
    idx_map = {str(k).strip().lower(): k for k in df.index}
    for name in candidates:
        key = idx_map.get(name.lower())
        if key is not None:
            v = _safe_float(df.at[key, col])
            if v is not None:
                return v
    return None


def _col_to_date_str(col: Any) -> Optional[str]:
    try:
        ts = pd.Timestamp(col)
        if pd.isna(ts):
            return None
        return ts.strftime("%Y-%m-%d")
    except Exception:
        return None


def _extract_statement_snapshots(
    income_df: Optional[pd.DataFrame],
    balance_df: Optional[pd.DataFrame],
    is_quarterly: bool = False,
) -> List[Dict[str, Any]]:
    """Extract normalized financial snapshots sorted ascending by date."""
    dates_set = set()
    if income_df is not None and not income_df.empty:
        for c in income_df.columns:
            ds = _col_to_date_str(c)
            if ds:
                dates_set.add((ds, c))
    if balance_df is not None and not balance_df.empty:
        for c in balance_df.columns:
            ds = _col_to_date_str(c)
            if ds:
                dates_set.add((ds, c))

    # Map date_str -> original column object per dataframe
    inc_cols: Dict[str, Any] = {}
    if income_df is not None and not income_df.empty:
        for c in income_df.columns:
            ds = _col_to_date_str(c)
            if ds:
                inc_cols[ds] = c

    bal_cols: Dict[str, Any] = {}
    if balance_df is not None and not balance_df.empty:
        for c in balance_df.columns:
            ds = _col_to_date_str(c)
            if ds:
                bal_cols[ds] = c

    all_dates = sorted(set(inc_cols.keys()) | set(bal_cols.keys()))
    rows: List[Dict[str, Any]] = []

    for ds in all_dates:
        ic = inc_cols.get(ds)
        bc = bal_cols.get(ds)

        revenue = _pick_row_value(income_df, ic, (
            "Total Revenue", "Operating Revenue", "Revenue",
        ))
        net_income = _pick_row_value(income_df, ic, (
            "Net Income", "Net Income Common Stockholders",
            "Net Income Including Noncontrolling Interests",
        ))
        ebitda = _pick_row_value(income_df, ic, (
            "EBITDA", "Normalized EBITDA",
        ))
        op_income = _pick_row_value(income_df, ic, (
            "Operating Income", "EBIT", "Total Operating Income As Reported",
        ))
        if ebitda is None and op_income is not None:
            dep = _pick_row_value(income_df, ic, (
                "Reconciled Depreciation", "Depreciation And Amortization In Income Statement",
            ))
            ebitda = op_income + (dep or 0.0)

        eps = _pick_row_value(income_df, ic, (
            "Diluted EPS", "Basic EPS",
        ))
        shares = _pick_row_value(income_df, ic, (
            "Diluted Average Shares", "Basic Average Shares",
        )) or _pick_row_value(balance_df, bc, (
            "Ordinary Shares Number", "Share Issued",
        ))

        equity = _pick_row_value(balance_df, bc, (
            "Stockholders Equity", "Total Equity Gross Minority Interest",
            "Common Stock Equity",
        ))
        total_debt = _pick_row_value(balance_df, bc, (
            "Total Debt", "Long Term Debt And Capital Lease Obligation", "Long Term Debt",
        ))
        cash = _pick_row_value(balance_df, bc, (
            "Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments",
            "Cash Financial",
        ))

        if revenue is None and net_income is None and equity is None and eps is None:
            continue

        opm_pct = None
        if revenue and revenue > 0:
            if op_income is not None:
                opm_pct = round((op_income / revenue) * 100.0, 2)
            elif ebitda is not None:
                opm_pct = round((ebitda / revenue) * 100.0, 2)

        npm_pct = None
        if revenue and revenue > 0 and net_income is not None:
            npm_pct = round((net_income / revenue) * 100.0, 2)

        rows.append({
            "date": ds,
            "is_quarterly": is_quarterly,
            "revenue": revenue,
            "net_income": net_income,
            "ebitda": ebitda,
            "op_income": op_income,
            "eps": eps,
            "shares": shares,
            "equity": equity,
            "total_debt": total_debt,
            "cash": cash,
            "opm_pct": opm_pct,
            "npm_pct": npm_pct,
        })

    return rows


def _fetch_yfinance_statements(symbol: str) -> Dict[str, Any]:
    """Fetch annual & quarterly statements + info from yfinance (cached for 6h)."""
    sym = symbol.upper().strip()
    now = time.time()
    with _CACHE_LOCK:
        cached = _FUNDAMENTAL_SERIES_CACHE.get(sym)
        if cached and (now - cached[0]) < _CACHE_TTL_SEC:
            return cached[1]

    result: Dict[str, Any] = {
        "annual": [],
        "quarterly": [],
        "info": {},
        "source": "none",
    }

    try:
        import yfinance as yf

        suffixes = (".NS", ".BO") if not sym.endswith((".NS", ".BO")) else ("",)
        for sfx in suffixes:
            tkr_sym = f"{sym}{sfx}"
            try:
                tkr = yf.Ticker(tkr_sym)
                info = tkr.info or {}
                annual_inc = getattr(tkr, "income_stmt", None)
                annual_bal = getattr(tkr, "balance_sheet", None)
                qtr_inc = getattr(tkr, "quarterly_income_stmt", None)
                qtr_bal = getattr(tkr, "quarterly_balance_sheet", None)

                annual_rows = _extract_statement_snapshots(annual_inc, annual_bal, is_quarterly=False)
                qtr_rows = _extract_statement_snapshots(qtr_inc, qtr_bal, is_quarterly=True)

                if annual_rows or qtr_rows or info.get("trailingEps") or info.get("bookValue"):
                    result = {
                        "annual": annual_rows,
                        "quarterly": qtr_rows,
                        "info": {
                            "sharesOutstanding": _safe_float(info.get("sharesOutstanding")),
                            "trailingEps": _safe_float(info.get("trailingEps")),
                            "bookValue": _safe_float(info.get("bookValue")),
                            "totalRevenue": _safe_float(info.get("totalRevenue")),
                            "ebitda": _safe_float(info.get("ebitda")),
                            "totalDebt": _safe_float(info.get("totalDebt")),
                            "totalCash": _safe_float(info.get("totalCash")),
                            "marketCap": _safe_float(info.get("marketCap")),
                            "trailingPE": _safe_float(info.get("trailingPE")),
                            "priceToBook": _safe_float(info.get("priceToBook")),
                            "enterpriseToEbitda": _safe_float(info.get("enterpriseToEbitda")),
                            "priceToSales": _safe_float(info.get("priceToSalesTrailing12Months")),
                            "operatingMargins": _safe_float(info.get("operatingMargins")),
                            "profitMargins": _safe_float(info.get("profitMargins")),
                        },
                        "source": "yfinance",
                    }
                    break
            except Exception:
                continue
    except Exception:
        pass

    with _CACHE_LOCK:
        _FUNDAMENTAL_SERIES_CACHE[sym] = (now, result)
    return result


def _build_ttm_snapshots(
    annual_rows: List[Dict[str, Any]],
    quarterly_rows: List[Dict[str, Any]],
    info: Dict[str, Any],
    fallback_fundamentals: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    Build a chronologically sorted list of TTM fundamental snapshots across 5 years.
    Uses annual fiscal-year statements for multi-year depth and rolling 4-quarter
    sums for recent quarters, plus current `info` as the latest anchor.
    """
    snapshots: List[Dict[str, Any]] = []
    default_shares = _safe_float(info.get("sharesOutstanding"))

    # 1. Annual snapshots (each annual statement is already a 12-month / FY figure)
    for r in annual_rows:
        shares = r.get("shares") or default_shares
        eps = r.get("eps")
        if eps is None and r.get("net_income") is not None and shares and shares > 0:
            eps = r["net_income"] / shares
        bvps = None
        if r.get("equity") is not None and shares and shares > 0:
            bvps = r["equity"] / shares

        snapshots.append({
            "date": r["date"],
            "ttm_eps": eps,
            "ttm_revenue": r.get("revenue"),
            "ttm_ebitda": r.get("ebitda"),
            "bvps": bvps,
            "shares": shares,
            "total_debt": r.get("total_debt") or 0.0,
            "cash": r.get("cash") or 0.0,
        })

    # 2. Rolling 4-quarter TTM snapshots for recent quarters (where 4 quarters exist)
    if len(quarterly_rows) >= 4:
        for i in range(3, len(quarterly_rows)):
            window = quarterly_rows[i - 3 : i + 1]
            latest = window[-1]
            shares = latest.get("shares") or default_shares

            revs = [w["revenue"] for w in window if w.get("revenue") is not None]
            ebitdas = [w["ebitda"] for w in window if w.get("ebitda") is not None]
            nis = [w["net_income"] for w in window if w.get("net_income") is not None]
            eps_list = [w["eps"] for w in window if w.get("eps") is not None]

            ttm_rev = sum(revs) if len(revs) == 4 else None
            ttm_ebitda = sum(ebitdas) if len(ebitdas) == 4 else None
            ttm_eps = sum(eps_list) if len(eps_list) == 4 else (
                (sum(nis) / shares) if (len(nis) == 4 and shares and shares > 0) else None
            )
            bvps = (latest["equity"] / shares) if (latest.get("equity") is not None and shares and shares > 0) else None

            snapshots.append({
                "date": latest["date"],
                "ttm_eps": ttm_eps,
                "ttm_revenue": ttm_rev,
                "ttm_ebitda": ttm_ebitda,
                "bvps": bvps,
                "shares": shares,
                "total_debt": latest.get("total_debt") if latest.get("total_debt") is not None else 0.0,
                "cash": latest.get("cash") if latest.get("cash") is not None else 0.0,
            })

    # 3. Current anchor from yfinance info (or cached fundamentals fallback)
    today_str = datetime.now().strftime("%Y-%m-%d")
    info_eps = _safe_float(info.get("trailingEps"))
    info_bvps = _safe_float(info.get("bookValue"))
    info_rev = _safe_float(info.get("totalRevenue"))
    info_ebitda = _safe_float(info.get("ebitda"))
    info_debt = _safe_float(info.get("totalDebt"))
    info_cash = _safe_float(info.get("totalCash"))

    if not any([info_eps, info_bvps, info_rev, info_ebitda]) and fallback_fundamentals:
        # Derive fallback denominators from cached fundamentals if available
        fb = fallback_fundamentals
        info_eps = _safe_float(fb.get("eps") or fb.get("trailing_eps"))
        info_bvps = _safe_float(fb.get("book_value"))
        info_rev = _safe_float(fb.get("revenue") or fb.get("total_revenue"))
        info_ebitda = _safe_float(fb.get("ebitda"))
        info_debt = _safe_float(fb.get("total_debt"))
        info_cash = _safe_float(fb.get("total_cash"))
        if default_shares is None:
            default_shares = _safe_float(fb.get("shares_outstanding"))

    if any(v is not None for v in (info_eps, info_bvps, info_rev, info_ebitda)):
        snapshots.append({
            "date": today_str,
            "ttm_eps": info_eps,
            "ttm_revenue": info_rev,
            "ttm_ebitda": info_ebitda,
            "bvps": info_bvps,
            "shares": default_shares,
            "total_debt": info_debt or 0.0,
            "cash": info_cash or 0.0,
        })

    # Deduplicate by date (prefer later entries such as rolling TTM / info)
    by_date: Dict[str, Dict[str, Any]] = {}
    for s in snapshots:
        existing = by_date.get(s["date"])
        if existing is None:
            by_date[s["date"]] = dict(s)
        else:
            for k, v in s.items():
                if v is not None:
                    existing[k] = v

    ordered = [by_date[d] for d in sorted(by_date.keys())]

    # Forward-fill missing fields across snapshots, then backfill earliest gaps
    fields = ("ttm_eps", "ttm_revenue", "ttm_ebitda", "bvps", "shares", "total_debt", "cash")
    for f in fields:
        last_val = None
        for row in ordered:
            if row.get(f) is not None:
                last_val = row[f]
            elif last_val is not None:
                row[f] = last_val
        next_val = None
        for row in reversed(ordered):
            if row.get(f) is not None:
                next_val = row[f]
            elif next_val is not None:
                row[f] = next_val

    return ordered


def _lookup_snapshot(snapshots: List[Dict[str, Any]], date_str: str) -> Optional[Dict[str, Any]]:
    """Return the most recent snapshot on or before `date_str`, or the earliest snapshot."""
    if not snapshots:
        return None
    chosen = snapshots[0]
    for snap in snapshots:
        if snap["date"] <= date_str:
            chosen = snap
        else:
            break
    return chosen


def _compute_median(values: List[float], min_valid: float = 0.01, max_valid: float = 500.0) -> Optional[float]:
    clean = [v for v in values if v is not None and min_valid <= v <= max_valid]
    if not clean:
        return None
    return round(float(statistics.median(clean)), 2)


def _format_period_label(date_str: str, is_quarterly: bool) -> str:
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        return dt.strftime("%b %Y") if is_quarterly else dt.strftime("FY%y")
    except Exception:
        return date_str[:7]


def get_valuation_chart_data(
    symbol: str,
    chart_type: str,
    limit_days: int = 365,
    hist_engine=None,
    cache_mgr=None,
) -> Dict[str, Any]:
    """
    Build Screener.in-style valuation or sales/margin chart payload for a symbol.

    chart_type: 'pe' | 'sales_margin' | 'ev_ebitda' | 'pb' | 'mcap_sales'
    limit_days: lookback window in calendar days (30 to 1825 for 5Y)
    """
    sym = symbol.upper().strip()
    ctype = (chart_type or "pe").lower().strip()
    if ctype not in SUPPORTED_CHART_TYPES:
        return {"symbol": sym, "chart_type": ctype, "error": f"Unsupported chart_type: {ctype}", "points": []}

    days = max(30, min(int(limit_days or 365), 1825))
    stmts = _fetch_yfinance_statements(sym)
    fallback_fund = None
    if cache_mgr is not None and hasattr(cache_mgr, "get_cached_fundamentals"):
        try:
            fallback_fund = cache_mgr.get_cached_fundamentals(sym)
        except Exception:
            fallback_fund = None

    # --- 1. Sales & Margin (Bar + Line chart) ---
    if ctype == "sales_margin":
        annual_rows = stmts.get("annual") or []
        quarterly_rows = stmts.get("quarterly") or []
        # For <= 1Y (<= 365d), prefer quarterly if available; for 3Y/5Y (> 365d), prefer annual FYs
        use_quarterly = (days <= 365 and len(quarterly_rows) >= 2) or (not annual_rows and bool(quarterly_rows))
        raw_rows = quarterly_rows if use_quarterly else annual_rows

        points: List[Dict[str, Any]] = []
        for r in raw_rows:
            rev = r.get("revenue")
            if rev is None:
                continue
            sales_cr = round(rev / 1e7, 2)  # INR to Rs. Crores
            pat_cr = round(r["net_income"] / 1e7, 2) if r.get("net_income") is not None else None
            points.append({
                "date": r["date"],
                "label": _format_period_label(r["date"], is_quarterly=use_quarterly),
                "sales_cr": sales_cr,
                "pat_cr": pat_cr,
                "opm_pct": r.get("opm_pct"),
                "npm_pct": r.get("npm_pct"),
            })

        # Fallback single point from info if statements are empty
        if not points:
            info_rev = _safe_float((stmts.get("info") or {}).get("totalRevenue"))
            if info_rev:
                opm = _safe_float((stmts.get("info") or {}).get("operatingMargins"))
                npm = _safe_float((stmts.get("info") or {}).get("profitMargins"))
                points.append({
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "label": "TTM",
                    "sales_cr": round(info_rev / 1e7, 2),
                    "pat_cr": None,
                    "opm_pct": round(opm * 100.0, 2) if opm is not None else None,
                    "npm_pct": round(npm * 100.0, 2) if npm is not None else None,
                })

        latest = points[-1] if points else None
        return {
            "symbol": sym,
            "chart_type": "sales_margin",
            "title": "Sales & Margin",
            "period_mode": "Quarterly" if use_quarterly else "Annual",
            "days": days,
            "unit": "₹ Cr",
            "points": points,
            "current": latest["sales_cr"] if latest else None,
            "current_opm": latest["opm_pct"] if latest else None,
            "current_npm": latest["npm_pct"] if latest else None,
            "median": None,
            "note": (
                f"Showing {'quarterly' if use_quarterly else 'annual'} revenue (₹ Cr) & operating/net margins"
                if points else "Financial statement history unavailable for this symbol"
            ),
        }

    # --- 2. Daily Valuation Ratio Charts (PE, EV/EBITDA, P/B, MCap/Sales) ---
    df = pd.DataFrame()
    if hist_engine is not None:
        try:
            df = hist_engine.load_symbol_history(sym, limit_days=2000)
        except Exception:
            df = pd.DataFrame()

    if df is None or df.empty:
        return {
            "symbol": sym,
            "chart_type": ctype,
            "days": days,
            "points": [],
            "median": None,
            "current": None,
            "note": "No historical price candles available",
        }

    df = df.copy()
    df["DATE"] = pd.to_datetime(df["DATE"])
    df = df.sort_values("DATE")
    cutoff = df["DATE"].max() - pd.Timedelta(days=days)
    df = df[df["DATE"] >= cutoff].reset_index(drop=True)

    # Downsample slightly for 3Y/5Y to keep payload crisp (~250-350 points max) while preserving latest candle
    if len(df) > 400:
        step = max(1, len(df) // 350)
        sampled = df.iloc[::step]
        if sampled.index[-1] != df.index[-1]:
            sampled = pd.concat([sampled, df.iloc[[-1]]])
        df = sampled.reset_index(drop=True)

    snapshots = _build_ttm_snapshots(
        stmts.get("annual") or [],
        stmts.get("quarterly") or [],
        stmts.get("info") or {},
        fallback_fundamentals=fallback_fund,
    )

    points = []
    ratio_values: List[float] = []

    for _, row in df.iterrows():
        date_str = pd.Timestamp(row["DATE"]).strftime("%Y-%m-%d")
        close = _safe_float(row.get("CLOSE_PRICE"))
        if close is None or close <= 0:
            continue

        snap = _lookup_snapshot(snapshots, date_str)
        if not snap:
            continue

        val: Optional[float] = None
        extra: Dict[str, Any] = {"price": round(close, 2)}

        if ctype == "pe":
            eps = snap.get("ttm_eps")
            if eps is not None and eps > 0:
                val = round(close / eps, 2)
                extra["eps"] = round(eps, 2)
        elif ctype == "pb":
            bvps = snap.get("bvps")
            if bvps is not None and bvps > 0:
                val = round(close / bvps, 2)
                extra["bvps"] = round(bvps, 2)
        elif ctype == "ev_ebitda":
            shares = snap.get("shares")
            ebitda = snap.get("ttm_ebitda")
            if shares and shares > 0 and ebitda and ebitda > 0:
                mcap = close * shares
                ev = mcap + (snap.get("total_debt") or 0.0) - (snap.get("cash") or 0.0)
                if ev > 0:
                    val = round(ev / ebitda, 2)
                    extra["ev_cr"] = round(ev / 1e7, 1)
                    extra["ebitda_cr"] = round(ebitda / 1e7, 1)
        elif ctype == "mcap_sales":
            shares = snap.get("shares")
            rev = snap.get("ttm_revenue")
            if shares and shares > 0 and rev and rev > 0:
                mcap = close * shares
                val = round(mcap / rev, 2)
                extra["mcap_cr"] = round(mcap / 1e7, 1)
                extra["sales_cr"] = round(rev / 1e7, 1)
        elif ctype == "mcap":
            shares = snap.get("shares")
            if shares and shares > 0:
                mcap_cr = round(close * shares / 1e7, 1)
                val = mcap_cr
                extra["mcap_cr"] = mcap_cr
        elif ctype == "sales":
            rev = snap.get("ttm_revenue")
            if rev and rev > 0:
                val = round(rev / 1e7, 1)
                extra["sales_cr"] = val

        if val is not None:
            ratio_values.append(val)
            points.append({"date": date_str, "value": val, **extra})

    titles = {
        "pe": ("PE Ratio", "x"),
        "pb": ("Price to Book", "x"),
        "ev_ebitda": ("EV / EBITDA", "x"),
        "mcap_sales": ("Market Cap / Sales", "x"),
        "mcap": ("Market Cap (₹ Cr)", "₹ Cr"),
        "sales": ("Sales TTM (₹ Cr)", "₹ Cr"),
    }
    title, unit = titles[ctype]
    if ctype in ("mcap", "sales"):
        median_val = round(sorted(ratio_values)[len(ratio_values) // 2], 1) if ratio_values else None
    else:
        median_val = _compute_median(ratio_values)
    current_val = points[-1]["value"] if points else None
    min_val = round(min(ratio_values), 2) if ratio_values else None
    max_val = round(max(ratio_values), 2) if ratio_values else None

    return {
        "symbol": sym,
        "chart_type": ctype,
        "title": title,
        "unit": unit,
        "days": days,
        "points": points,
        "current": current_val,
        "median": median_val,
        "min": min_val,
        "max": max_val,
        "note": None if points else f"{title} data unavailable for {sym} (missing or negative financial denominator)",
    }
