"""
5-Session Momentum Breakout Engine (Top 5 Daily Picks) + Walk-Forward Backtester.

Two-stage deterministic quantitative funnel:
  Stage 1: Fast quantitative pre-screen (liquidity, ATR% reachability, ASM/GSM & circuit safety,
           volatility contraction, pivot breakout + RVOL, Stage-2 trend, anti-chasing).
  Stage 2: Deep research verification gate (imminent earnings/event guardrail, cached news sentiment,
           fundamental health check).

Strictly read-only advisory. No order placement or execution.
"""

import json
import math
import os
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from storage.symbol_store import get_symbol_store
from storage.cache_manager import CacheManager
from tools.catalyst_profiles import (
    SWING_5D_PROFILES,
    catalyst_age_days,
    catalyst_recency_weight,
    classify_cap_profile,
    classify_sector_bucket,
    detect_catalyst_polarity,
    match_sector_catalyst,
    parse_market_cap_cr,
)
from tools.events_tools import evaluate_pre_event_guardrail
from tools.indicators import snap_nse_tick, wilder_adx, wilder_atr, wilder_rsi
from tools.news_tools import compute_event_severity
from tools.risk_tools import check_circuit_and_surveillance

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _safe_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _load_universe_symbols(universe: str = "midcap250") -> List[Dict[str, Any]]:
    """Load deduplicated symbol metadata dicts for the requested universe."""
    u = str(universe or "midcap250").lower().strip()
    seen: Dict[str, Dict[str, Any]] = {}

    def _ingest_file(path: str, tag_filter: Optional[str] = None) -> None:
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            items = raw.get("symbols", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                if tag_filter and tag_filter not in (item.get("tags") or []):
                    continue
                sym = str(item.get("symbol") or "").upper().strip()
                if sym and sym not in seen:
                    seen[sym] = {
                        "symbol": sym,
                        "name": item.get("name") or sym,
                        "sector": item.get("sector") or "",
                        "tags": list(item.get("tags") or []),
                    }
        except Exception:
            pass

    store = get_symbol_store()

    def _ingest_universe(univ_name: str, tag_filter: Optional[str] = None):
        for item in store.list_symbols(universe=univ_name, tag=tag_filter):
            sym = str(item.get("symbol", "")).upper().strip()
            if sym and sym not in seen:
                seen[sym] = {
                    "symbol": sym,
                    "name": item.get("name") or sym,
                    "sector": item.get("sector") or "",
                    "tags": list(item.get("tags") or []),
                }

    if u == "curated":
        _ingest_universe("curated")
    elif u in ("largecap", "nifty100"):
        _ingest_universe("all_nse")
        _ingest_universe("curated", tag_filter="Nifty 100")
    elif u == "all_nse":
        _ingest_universe("curated")
        _ingest_universe("midcap250")
        _ingest_universe("all_nse")
    else:
        _ingest_universe("midcap250")
        _ingest_universe("curated")

    return list(seen.values())


def _candles_to_df(candles: List[Dict[str, Any]]) -> pd.DataFrame:
    if not candles:
        return pd.DataFrame()
    df = pd.DataFrame(candles)
    for col in ("OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "VOLUME", "DELIVERY_PCT"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "DATE" in df.columns:
        df["DATE"] = df["DATE"].astype(str).str[:10]
        df = df.sort_values("DATE").reset_index(drop=True)
    df = df.dropna(subset=["OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE"]).reset_index(drop=True)
    if "VOLUME" not in df.columns:
        df["VOLUME"] = 0.0
    else:
        df["VOLUME"] = df["VOLUME"].fillna(0.0)
    return df


def score_5d_setup(
    df: pd.DataFrame,
    symbol: str,
    benchmark_df: Optional[pd.DataFrame] = None,
    surveillance_path: Optional[str] = None,
    cap_profile: Optional[str] = None,
    sector: str = "",
    market_cap_cr: Optional[float] = None,
    tags: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Stage 1 — Fast Deterministic Quantitative Pre-Screen for 5-session momentum setups.
    Applies separate ATR%, turnover, and target/stop bands for LARGE_CAP vs MID_SMALL_CAP.
    Returns setup dict with score (0-100) and trade levels, or None if hard eligibility gates fail.
    """
    if df is None or df.empty or len(df) < 60:
        return None

    eff_cap_profile = cap_profile if cap_profile in SWING_5D_PROFILES else classify_cap_profile(
        symbol=symbol, market_cap_cr=market_cap_cr, tags=tags,
    )
    prof = SWING_5D_PROFILES[eff_cap_profile]

    close = df["CLOSE_PRICE"].astype(float)
    high = df["HIGH_PRICE"].astype(float)
    low = df["LOW_PRICE"].astype(float)
    vol = df["VOLUME"].astype(float)

    last_price = float(close.iloc[-1])
    if not math.isfinite(last_price) or last_price < 50.0:
        return None

    # Gate 1: Circuit & Surveillance + Cap-profile Liquidity Gate
    circ = check_circuit_and_surveillance(df, symbol=symbol, surveillance_path=surveillance_path)
    if circ.get("surveillance_flag"):
        return None
    turnover_cr = circ.get("avg_daily_turnover_cr")
    if turnover_cr is None or turnover_cr < prof["min_turnover_cr"]:
        return None

    # Gate 2: Cap-profile ATR(14)% reachability
    atr_series = wilder_atr(high, low, close, 14).dropna()
    if atr_series.empty:
        return None
    atr_14 = float(atr_series.iloc[-1])
    atr_pct = (atr_14 / last_price) * 100.0
    if atr_pct < prof["atr_min_pct"] or atr_pct > prof["atr_max_pct"]:
        return None

    # Trade levels (5-session cap-profile asymmetric R:R)
    entry_price = round(last_price, 2)
    prior_high_20 = float(high.iloc[-21:-1].max()) if len(high) >= 21 else float(high.iloc[:-1].max())
    breakout_trigger = snap_nse_tick(max(prior_high_20, last_price), direction="up")

    stop_lo_mult = 1.0 - (prof["stop_max_pct"] / 100.0)
    stop_hi_mult = 1.0 - (prof["stop_min_pct"] / 100.0)
    raw_sl = max(
        last_price * stop_lo_mult,
        min(last_price * stop_hi_mult, last_price - prof["atr_sl_mult"] * atr_14),
    )
    stop_loss = snap_nse_tick(max(0.05, raw_sl), direction="down")
    if stop_loss >= entry_price:
        stop_loss = snap_nse_tick(max(0.05, entry_price * ((stop_lo_mult + stop_hi_mult) / 2.0)), direction="down")

    tp_lo_mult = 1.0 + (prof["target_min_pct"] / 100.0)
    tp_hi_mult = 1.0 + (prof["target_max_pct"] / 100.0)
    raw_tp = min(
        last_price * tp_hi_mult,
        max(last_price * tp_lo_mult, last_price + prof["atr_tp_mult"] * atr_14),
    )
    target_price = snap_nse_tick(raw_tp, direction="nearest")
    if target_price <= entry_price:
        target_price = snap_nse_tick(entry_price * tp_lo_mult, direction="up")

    upside_pct = round(((target_price - entry_price) / entry_price) * 100.0, 2)
    risk_pct = round(((entry_price - stop_loss) / entry_price) * 100.0, 2)
    rr_ratio = round(upside_pct / risk_pct, 2) if risk_pct > 0 else 0.0
    if rr_ratio < prof["min_rr"]:
        return None

    # ------------------------------------------------------------------
    # Scoring Breakdown (0 - 100)
    # ------------------------------------------------------------------
    reasons: List[str] = []

    # 1. Volatility Contraction / Tight Base (0-25 pts)
    range_5d = (float(high.iloc[-5:].max()) - float(low.iloc[-5:].min())) / last_price
    range_20d = (float(high.iloc[-20:].max()) - float(low.iloc[-20:].min())) / last_price
    range_ratio = range_5d / max(range_20d, 1e-6)
    contraction_pts = 0
    if range_ratio <= 0.45:
        contraction_pts += 15
        reasons.append(f"Tight 5D/20D coil ({range_ratio:.2f}x)")
    elif range_ratio <= 0.65:
        contraction_pts += 10
        reasons.append(f"Range contraction ({range_ratio:.2f}x)")
    elif range_ratio <= 0.80:
        contraction_pts += 5

    sma20_s = close.rolling(20).mean()
    std20_s = close.rolling(20).std()
    bb_width_s = (4.0 * std20_s) / sma20_s.replace(0, np.nan)
    bb_tail = bb_width_s.dropna().tail(60)
    bbw_pct_rank: Optional[float] = None
    if len(bb_tail) >= 20:
        curr_bbw = float(bb_tail.iloc[-1])
        bbw_pct_rank = float((bb_tail <= curr_bbw).mean())
        if bbw_pct_rank <= 0.30:
            contraction_pts += 10
            reasons.append("BB squeeze (bottom 30% width)")
        elif bbw_pct_rank <= 0.50:
            contraction_pts += 5
    contraction_pts = min(25, contraction_pts)

    # 2. Pivot Breakout + Volume Thrust (0-30 pts)
    pivot_pts = 0
    dist_to_pivot_pct = ((last_price - prior_high_20) / max(prior_high_20, 1e-6)) * 100.0
    if -1.5 <= dist_to_pivot_pct <= 3.5:
        pivot_pts += 12
        reasons.append(f"At 20D pivot ({dist_to_pivot_pct:+.1f}%)")
    elif -3.5 <= dist_to_pivot_pct < -1.5:
        pivot_pts += 6

    avg_vol_20 = float(vol.iloc[-21:-1].mean()) if len(vol) >= 21 else float(vol.iloc[:-1].mean())
    rvol = round(float(vol.iloc[-1]) / avg_vol_20, 2) if avg_vol_20 > 0 else 1.0
    if rvol >= 2.0:
        pivot_pts += 12
        reasons.append(f"Volume surge {rvol:.2f}x")
    elif rvol >= 1.5:
        pivot_pts += 8
        reasons.append(f"Elevated RVOL {rvol:.2f}x")
    elif rvol >= 1.2:
        pivot_pts += 4

    c_tail = close.iloc[-21:]
    v_tail = vol.iloc[-21:]
    c_diff = c_tail.diff().iloc[1:]
    v_move = v_tail.iloc[1:]
    up_vol = float(v_move[c_diff > 0].sum())
    dn_vol = float(v_move[c_diff < 0].sum())
    ud_ratio = round(up_vol / dn_vol, 2) if dn_vol > 0 else (2.0 if up_vol > 0 else 1.0)
    if ud_ratio >= 1.40:
        pivot_pts += 6
        reasons.append(f"20D U/D vol {ud_ratio:.2f}x")
    elif ud_ratio >= 1.20:
        pivot_pts += 4
    pivot_pts = min(30, pivot_pts)

    # 3. Stage-2 Trend & Relative Strength (0-25 pts)
    trend_pts = 0
    ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    sma50 = float(close.rolling(50).mean().iloc[-1])
    sma200 = float(close.rolling(200).mean().iloc[-1]) if len(close) >= 200 else None

    if last_price > ema20 > sma50:
        trend_pts += 10
        if sma200 is not None and sma50 > sma200:
            trend_pts += 4
            reasons.append("Stage-2 uptrend (EMA20>SMA50>SMA200)")
        elif sma200 is None:
            trend_pts += 2
            reasons.append("Uptrend (Close>EMA20>SMA50)")
    elif last_price > ema20 and last_price > sma50:
        trend_pts += 6

    adx_df = wilder_adx(high, low, close, 14)
    adx_val = _safe_float(adx_df["ADX_14"].iloc[-1]) if not adx_df.empty else None
    if adx_val is not None:
        if adx_val >= 25.0:
            trend_pts += 6
        elif adx_val >= 18.0:
            trend_pts += 4

    ret_20d = ((last_price / float(close.iloc[-21])) - 1.0) * 100.0 if len(close) >= 21 else 0.0
    bench_ret_20d = 0.0
    if benchmark_df is not None and len(benchmark_df) >= 21 and "CLOSE_PRICE" in benchmark_df.columns:
        bc = benchmark_df["CLOSE_PRICE"].astype(float)
        if float(bc.iloc[-21]) > 0:
            bench_ret_20d = ((float(bc.iloc[-1]) / float(bc.iloc[-21])) - 1.0) * 100.0
    rs_20d = round(ret_20d - bench_ret_20d, 2)
    if rs_20d >= 5.0:
        trend_pts += 5
        reasons.append(f"RS outperforming ({rs_20d:+.1f}% vs benchmark)")
    elif rs_20d >= 0.0:
        trend_pts += 3
    trend_pts = min(25, trend_pts)

    # 4. Anti-Chasing Guardrail (0-20 pts)
    anti_chase_pts = 0
    rsi_s = wilder_rsi(close, 14).dropna()
    rsi_14 = round(float(rsi_s.iloc[-1]), 1) if not rsi_s.empty else 50.0
    if 55.0 <= rsi_14 <= 74.0:
        anti_chase_pts += 8
    elif 48.0 <= rsi_14 < 55.0:
        anti_chase_pts += 4

    ext_ema20_pct = round(((last_price / max(ema20, 1e-6)) - 1.0) * 100.0, 2)
    if 0.0 <= ext_ema20_pct < 6.0:
        anti_chase_pts += 6
    elif 6.0 <= ext_ema20_pct < 8.5:
        anti_chase_pts += 3

    ret_3d = ((last_price / float(close.iloc[-4])) - 1.0) * 100.0 if len(close) >= 4 else 0.0
    if ret_3d < 7.0:
        anti_chase_pts += 6
    elif ret_3d < 10.0:
        anti_chase_pts += 3
    anti_chase_pts = min(20, anti_chase_pts)

    # Pre-announcement accumulation footprint (tight base + delivery/U-D surge)
    delivery_pct: Optional[float] = None
    delivery_20d_avg: Optional[float] = None
    if "DELIVERY_PCT" in df.columns and df["DELIVERY_PCT"].notna().any():
        deliv_s = df["DELIVERY_PCT"].dropna().astype(float)
        delivery_pct = float(deliv_s.iloc[-1])
        if len(deliv_s) >= 5:
            delivery_20d_avg = float(deliv_s.tail(20).mean())

    high_deliv = delivery_pct is not None and (
        delivery_pct >= 50.0 or (delivery_20d_avg and delivery_20d_avg > 0 and delivery_pct >= delivery_20d_avg * 1.25)
    )
    tight_coil = (range_ratio <= 0.55) or (bbw_pct_rank is not None and bbw_pct_rank <= 0.30)
    accumulation_footprint = bool(tight_coil and (ud_ratio >= 1.40 or high_deliv))
    if accumulation_footprint:
        contraction_pts = min(25, contraction_pts + 4)
        reasons.append("Silent accumulation footprint")

    total_score = int(contraction_pts + pivot_pts + trend_pts + anti_chase_pts)
    as_of_date = str(df["DATE"].iloc[-1])[:10] if "DATE" in df.columns else ""

    return {
        "symbol": symbol.upper().strip(),
        "as_of_date": as_of_date,
        "cap_profile": eff_cap_profile,
        "sector_bucket": classify_sector_bucket(sector),
        "target_band": f"+{prof['target_min_pct']:.0f}% to +{prof['target_max_pct']:.0f}%",
        "setup_score": total_score,
        "entry_price": entry_price,
        "breakout_trigger": breakout_trigger,
        "target_price": target_price,
        "stop_loss": stop_loss,
        "upside_pct": upside_pct,
        "risk_pct": risk_pct,
        "rr_ratio": rr_ratio,
        "atr_pct": round(atr_pct, 2),
        "rvol": rvol,
        "ud_ratio": ud_ratio,
        "delivery_pct": round(delivery_pct, 1) if delivery_pct is not None else None,
        "accumulation_footprint": accumulation_footprint,
        "rsi_14": rsi_14,
        "adx_14": round(adx_val, 1) if adx_val is not None else None,
        "rs_20d": rs_20d,
        "dist_to_pivot_pct": round(dist_to_pivot_pct, 2),
        "ext_ema20_pct": ext_ema20_pct,
        "ret_3d_pct": round(ret_3d, 2),
        "avg_daily_turnover_cr": turnover_cr,
        "subscores": {
            "contraction": contraction_pts,
            "pivot_volume": pivot_pts,
            "trend_rs": trend_pts,
            "anti_chase": anti_chase_pts,
        },
        "reasons": reasons,
    }


def verify_deep_research(
    symbol: str,
    setup: Dict[str, Any],
    cache_mgr: CacheManager,
    market_regime: str = "BULLISH",
) -> Dict[str, Any]:
    """
    Stage 2 — Deep Research Verification Gate.
    Checks cached events (earnings guardrail), news sentiment, and fundamental health.
    """
    sym = symbol.upper().strip()
    checks: List[Dict[str, str]] = []
    blockers: List[str] = []
    cautions: List[str] = []
    bonus = 0

    # 1. Event Risk Check (next 5 days)
    as_of_dt: Optional[date] = None
    if setup.get("as_of_date"):
        try:
            as_of_dt = datetime.strptime(str(setup["as_of_date"])[:10], "%Y-%m-%d").date()
        except ValueError:
            as_of_dt = None
    ev_rec = cache_mgr.get_cached_event_record(sym)
    ev_data = (ev_rec or {}).get("events_data") if isinstance(ev_rec, dict) else None
    guard = evaluate_pre_event_guardrail(ev_data, as_of_date=as_of_dt, window_days=5)
    if guard.get("is_imminent"):
        cautions.append(guard.get("note") or "Earnings within 5 days")
        checks.append({"check": "Events", "status": "CAUTION", "detail": guard.get("note") or "Imminent event"})
    else:
        edate = (ev_data or {}).get("earnings_date")
        checks.append({
            "check": "Events",
            "status": "PASS",
            "detail": f"No binary event in 5D (next results: {edate})" if edate else "No imminent corporate event logged",
        })

    # 2. Primary Corporate Catalysts Check (catalyst_events)
    cat_bonus = 0
    top_catalyst: Optional[Dict[str, Any]] = None
    has_material_bullish_catalyst = False
    raw_cats = None
    if callable(getattr(cache_mgr, "get_catalyst_events", None)):
        try:
            raw_cats = cache_mgr.get_catalyst_events(symbol=sym, limit=10)
        except Exception:
            raw_cats = None

    if isinstance(raw_cats, list) and raw_cats:
        sector_str = str(setup.get("sector") or "")
        bull_candidates: List[Dict[str, Any]] = []
        bear_blocker: Optional[Dict[str, Any]] = None

        for ev in raw_cats:
            if not isinstance(ev, dict):
                continue
            age = catalyst_age_days(ev, ref_date=as_of_dt)
            if age is not None and age > 14:
                continue
            title = str(ev.get("title") or "").strip()
            summary = str(ev.get("summary") or "").strip()
            cat = str(ev.get("category") or "ROUTINE").upper()
            sc = _safe_float(ev.get("total_score")) or 0.0
            tier = str(ev.get("tier") or ("A" if sc >= 80 else "B" if sc >= 65 else "C")).upper()
            pol = str(ev.get("polarity") or detect_catalyst_polarity(title, summary, cat)).upper()

            if pol == "BEARISH" and (sc >= 60.0 or tier in ("A", "B")):
                if bear_blocker is None or sc > bear_blocker["score"]:
                    bear_blocker = {"title": title, "score": sc, "tier": tier, "category": cat}
                continue

            if cat == "ROUTINE" and sc < 65.0:
                continue
            sec_match = match_sector_catalyst(
                sector=sector_str,
                text=f"{title} {summary}",
                deal_value_cr=_safe_float(ev.get("deal_value_cr")),
                annual_revenue_cr=_safe_float(ev.get("annual_revenue_cr")),
            )
            rec_wt = catalyst_recency_weight(age)
            eff_sc = (sc + sec_match["score_bonus"]) * max(0.5, rec_wt)
            bull_candidates.append({
                "title": title,
                "category": cat,
                "tier": tier,
                "score": sc,
                "eff_score": eff_sc,
                "sector_tags": sec_match["matched_keywords"],
                "sector_bonus": sec_match["score_bonus"],
            })

        if bear_blocker:
            blockers.append(f"Bearish Tier-{bear_blocker['tier']} catalyst: {bear_blocker['title'][:70]}")
            checks.append({
                "check": "Catalysts",
                "status": "FAIL",
                "detail": f"Negative {bear_blocker['category']} disclosure ({bear_blocker['title'][:60]})",
            })
        elif bull_candidates:
            bull_candidates.sort(key=lambda x: x["eff_score"], reverse=True)
            top_catalyst = bull_candidates[0]
            sec_hit = bool(top_catalyst["sector_tags"])
            if top_catalyst["tier"] == "A" or top_catalyst["score"] >= 80.0:
                cat_bonus = 15 if sec_hit else 12
                has_material_bullish_catalyst = True
            elif top_catalyst["tier"] == "B" or top_catalyst["score"] >= 65.0:
                cat_bonus = 10 if sec_hit else 8
                has_material_bullish_catalyst = True
            elif top_catalyst["score"] >= 50.0:
                cat_bonus = 4
            bonus += cat_bonus
            sec_note = f" [{', '.join(top_catalyst['sector_tags'][:2])}]" if sec_hit else ""
            checks.append({
                "check": "Catalysts",
                "status": "PASS",
                "detail": f"Tier-{top_catalyst['tier']} {top_catalyst['category']} ({top_catalyst['score']:.0f}/100): {top_catalyst['title'][:60]}{sec_note}",
            })

    # 3. News Sentiment Check (including single-event critical corporate risk)
    news_items = cache_mgr.get_cached_news(sym, max_age_hours=24 * 14) or []
    if news_items:
        scores = [_safe_float(n.get("sentiment_score")) for n in news_items[:20]]
        valid_scores = [s for s in scores if s is not None]
        avg_news = sum(valid_scores) / len(valid_scores) if valid_scores else 0.0
        bear_cnt = sum(1 for n in news_items[:20] if str(n.get("sentiment_label") or "").lower() == "bearish")
        bull_cnt = sum(1 for n in news_items[:20] if str(n.get("sentiment_label") or "").lower() == "bullish")
        crit_bear_item = next(
            (
                n for n in news_items[:15]
                if detect_catalyst_polarity(str(n.get("title") or ""), str(n.get("snippet") or "")) == "BEARISH"
                and compute_event_severity(str(n.get("title") or ""), str(n.get("snippet") or ""))[1] == "CRITICAL"
            ),
            None,
        )
        if crit_bear_item is not None:
            blockers.append(f"Critical corporate risk: {str(crit_bear_item.get('title') or '')[:70]}")
            checks.append({"check": "News", "status": "FAIL", "detail": f"CRITICAL risk: {str(crit_bear_item.get('title') or '')[:60]}"})
        elif avg_news <= -0.30 or (bear_cnt >= 4 and bear_cnt > bull_cnt * 2):
            blockers.append(f"Bearish news flow (avg {avg_news:+.2f}, {bear_cnt} bearish)")
            checks.append({"check": "News", "status": "FAIL", "detail": f"Negative news ({bull_cnt} bull / {bear_cnt} bear)"})
        elif avg_news >= 0.15 or bull_cnt > bear_cnt:
            bonus += 5
            checks.append({"check": "News", "status": "PASS", "detail": f"Constructive news ({bull_cnt} bull / {bear_cnt} bear)"})
        else:
            checks.append({"check": "News", "status": "PASS", "detail": f"Neutral news ({len(news_items)} items)"})
    else:
        checks.append({"check": "News", "status": "SKIP", "detail": "No recent cached news"})

    # 4. Fundamental Health Check (never invent defaults if unavailable)
    fund_rec = cache_mgr.get_cached_fundamentals(sym)
    fund_data = (fund_rec or {}).get("data") if isinstance(fund_rec, dict) else None
    if isinstance(fund_data, dict) and fund_data.get("available"):
        roe = _safe_float(fund_data.get("roe_pct"))
        margin = _safe_float(fund_data.get("profit_margin_pct"))
        rev_g = _safe_float(fund_data.get("revenue_growth_pct"))
        dte = _safe_float(fund_data.get("debt_to_equity"))
        if (roe is not None and roe < -10.0) or (margin is not None and margin < -5.0):
            blockers.append(f"Fundamental distress (ROE={roe}%, Margin={margin}%)")
            checks.append({"check": "Fundamentals", "status": "FAIL", "detail": f"Distressed profitability (ROE {roe}%)"})
        else:
            parts = []
            if roe is not None:
                parts.append(f"ROE {roe:.1f}%")
                if roe >= 15.0:
                    bonus += 3
            if rev_g is not None:
                parts.append(f"RevG {rev_g:+.1f}%")
                if rev_g >= 10.0:
                    bonus += 2
            if dte is not None and dte > 250:
                cautions.append(f"High leverage (D/E {dte:.0f})")
            checks.append({"check": "Fundamentals", "status": "PASS", "detail": ", ".join(parts) if parts else "Healthy baseline"})
    else:
        checks.append({"check": "Fundamentals", "status": "SKIP", "detail": "Fundamental snapshot not cached"})

    # Volume confirmation check for actionable BUY
    rvol = _safe_float(setup.get("rvol"))
    if rvol is not None and rvol < 1.2:
        cautions.append(f"Low volume ({rvol:.2f}x RVOL < 1.2x) — wait for breakout volume")
        checks.append({"check": "Volume", "status": "CAUTION", "detail": f"RVOL {rvol:.2f}x (< 1.2x breakout threshold)"})
    elif rvol is not None:
        checks.append({"check": "Volume", "status": "PASS", "detail": f"Volume confirmed (RVOL {rvol:.2f}x)"})

    passed = len(blockers) == 0
    s1 = int(setup.get("setup_score") or 0)
    combined_score = min(100, s1 + bonus - (10 if cautions else 0))

    if not passed:
        verdict = "REJECTED"
    elif market_regime != "BEARISH" and not cautions and (
        s1 >= 75 or (has_material_bullish_catalyst and s1 >= 65 and combined_score >= 78)
    ):
        verdict = "BUY (5D SWING)"
    elif s1 >= 65 or (has_material_bullish_catalyst and combined_score >= 70):
        verdict = "WATCHLIST"
    else:
        verdict = "REJECTED"

    summary_notes = "; ".join(c["detail"] for c in checks if c["status"] != "SKIP")
    if blockers:
        summary_notes = "Blocked: " + "; ".join(blockers)

    return {
        "deep_research_passed": passed,
        "deep_research_score": combined_score,
        "verdict": verdict,
        "research_checks": checks,
        "blockers": blockers,
        "cautions": cautions,
        "catalyst_boost": cat_bonus,
        "top_catalyst": top_catalyst,
        "has_material_catalyst": has_material_bullish_catalyst,
        "research_summary": summary_notes or "Technical criteria met; fundamental/news feeds sparse.",
    }


def _compute_breadth_and_regime(candles_map: Dict[str, pd.DataFrame]) -> Tuple[float, str]:
    above_20 = 0
    total = 0
    for df in candles_map.values():
        if len(df) < 25:
            continue
        c = df["CLOSE_PRICE"].astype(float)
        ema20 = float(c.ewm(span=20, adjust=False).mean().iloc[-1])
        if float(c.iloc[-1]) > ema20:
            above_20 += 1
        total += 1
    breadth = round((above_20 / total) * 100.0, 1) if total > 0 else 50.0
    if breadth >= 55.0:
        regime = "BULLISH"
    elif breadth >= 40.0:
        regime = "NEUTRAL"
    else:
        regime = "BEARISH"
    return breadth, regime


def scan_top_5d_picks(
    cache_mgr: CacheManager,
    universe: str = "midcap250",
    max_picks: int = 5,
    min_score: int = 65,
) -> Dict[str, Any]:
    """
    Runs Stage 1 across the universe, computes market breadth, then runs Stage 2 deep research
    on top candidates and returns up to `max_picks` (default 5) daily setups.
    """
    meta_list = _load_universe_symbols(universe)
    meta_map = {m["symbol"]: m for m in meta_list}
    syms = list(meta_map.keys())
    if not syms:
        return {
            "universe": universe,
            "as_of_date": None,
            "scanned_count": 0,
            "qualified_count": 0,
            "market_regime": "UNKNOWN",
            "breadth_pct": 0.0,
            "picks": [],
        }

    raw_candles = cache_mgr.get_candles_bulk_ohlcv(syms, limit_days=240)
    df_map: Dict[str, pd.DataFrame] = {}
    latest_dates: List[str] = []
    for sym, rows in raw_candles.items():
        df = _candles_to_df(rows)
        if not df.empty:
            df_map[sym] = df
            if "DATE" in df.columns:
                latest_dates.append(str(df["DATE"].iloc[-1])[:10])

    # Load benchmark (^NSEI or NIFTYBEES) if cached
    bench_df = pd.DataFrame()
    for b_sym in ("^NSEI", "NIFTY50", "NIFTYBEES"):
        b_rows = cache_mgr.get_cached_candles(b_sym, limit_days=240)
        if b_rows:
            bench_df = _candles_to_df(b_rows)
            if not bench_df.empty:
                break

    breadth_pct, market_regime = _compute_breadth_and_regime(df_map)
    as_of_date = max(latest_dates) if latest_dates else None

    cat_symbols_with_tier_ab = set()
    if callable(getattr(cache_mgr, "get_catalyst_events", None)):
        try:
            all_cats = cache_mgr.get_catalyst_events(limit=250)
            if isinstance(all_cats, list):
                for ev in all_cats:
                    if not isinstance(ev, dict):
                        continue
                    age = catalyst_age_days(ev)
                    if age is not None and age > 14:
                        continue
                    sc = _safe_float(ev.get("total_score")) or 0.0
                    tier = str(ev.get("tier") or "C").upper()
                    pol = detect_catalyst_polarity(
                        str(ev.get("title") or ""), str(ev.get("summary") or ""), str(ev.get("category") or "")
                    )
                    if pol == "BULLISH" and (tier in ("A", "B") or sc >= 65.0):
                        cat_symbols_with_tier_ab.add(str(ev.get("symbol") or "").upper().strip())
        except Exception:
            pass

    forced_cap = "LARGE_CAP" if str(universe or "").lower().strip() in ("largecap", "nifty100") else None
    stage1_candidates: List[Dict[str, Any]] = []
    for sym, df in df_map.items():
        m = meta_map.get(sym, {})
        setup = score_5d_setup(
            df,
            sym,
            benchmark_df=bench_df if not bench_df.empty else None,
            cap_profile=forced_cap,
            sector=m.get("sector") or "",
            tags=m.get("tags"),
        )
        eff_min = max(55, min_score - 10) if sym in cat_symbols_with_tier_ab else min_score
        if setup and setup["setup_score"] >= eff_min:
            setup["name"] = m.get("name") or sym
            setup["sector"] = m.get("sector") or ""
            setup["has_recent_tier_ab_catalyst"] = sym in cat_symbols_with_tier_ab
            stage1_candidates.append(setup)

    stage1_candidates.sort(
        key=lambda x: (1 if x.get("has_recent_tier_ab_catalyst") else 0, x["setup_score"], x["rvol"], x["rs_20d"]),
        reverse=True,
    )

    # Stage 2 Deep Research on top 20 Stage-1 candidates
    researched: List[Dict[str, Any]] = []
    for cand in stage1_candidates[:20]:
        dr = verify_deep_research(cand["symbol"], cand, cache_mgr, market_regime=market_regime)
        merged = {**cand, **dr}
        if dr["verdict"] != "REJECTED":
            researched.append(merged)

    # Prioritize BUY (5D SWING) first, then WATCHLIST, sorted by combined score
    researched.sort(
        key=lambda x: (1 if x["verdict"] == "BUY (5D SWING)" else 0, x["deep_research_score"], x["setup_score"]),
        reverse=True,
    )
    top_picks = researched[:max_picks]

    return {
        "universe": universe,
        "as_of_date": as_of_date,
        "scanned_count": len(df_map),
        "qualified_count": len(stage1_candidates),
        "buy_count": sum(1 for p in top_picks if p["verdict"] == "BUY (5D SWING)"),
        "market_regime": market_regime,
        "breadth_pct": breadth_pct,
        "picks": top_picks,
    }


def _score_5d_forward_outcome(
    entry_price: float,
    target_price: float,
    stop_loss: float,
    fwd_candles: pd.DataFrame,
    horizon_days: int = 5,
) -> Dict[str, Any]:
    """
    Strictly lookahead-free 5-session outcome evaluation on future candles t+1..t+5:
      - Conservative same-candle rule: if both stop and target touch in same bar, counts as HIT_STOP.
      - Gap-down through stop fills at min(open, stop).
      - Otherwise EXPIRED at horizon close.
    """
    seen = 0
    for _, row in fwd_candles.head(horizon_days).iterrows():
        seen += 1
        o = float(row["OPEN_PRICE"])
        h = float(row["HIGH_PRICE"])
        l = float(row["LOW_PRICE"])
        cl = float(row["CLOSE_PRICE"])
        stop_hit = l <= stop_loss
        target_hit = h >= target_price
        if stop_hit:
            fill = min(o, stop_loss)
            ret = ((fill - entry_price) / entry_price) * 100.0
            return {"status": "HIT_STOP", "exit_price": round(fill, 2), "return_pct": round(ret, 2), "days": seen}
        if target_hit:
            ret = ((target_price - entry_price) / entry_price) * 100.0
            return {"status": "HIT_TARGET", "exit_price": round(target_price, 2), "return_pct": round(ret, 2), "days": seen}
        if seen >= horizon_days:
            ret = ((cl - entry_price) / entry_price) * 100.0
            return {"status": "EXPIRED", "exit_price": round(cl, 2), "return_pct": round(ret, 2), "days": seen}
    return {"status": "OPEN", "exit_price": None, "return_pct": 0.0, "days": seen}


def _load_surveillance_set(surveillance_path: Optional[str] = None) -> set:
    s_path = surveillance_path or os.path.join(PROJECT_ROOT, "data", "nse_surveillance.json")
    out = set()
    if s_path and os.path.exists(s_path):
        try:
            with open(s_path, "r", encoding="utf-8") as f:
                sdata = json.load(f) or {}
            for k in ("asm", "gsm"):
                for x in (sdata.get(k) or []):
                    out.add(str(x).upper().strip())
        except Exception:
            pass
    return out


def _precompute_causal_features(df: pd.DataFrame) -> Dict[str, np.ndarray]:
    """
    Precomputes strictly causal (no-lookahead) indicator arrays for every bar index i.
    Every value at index i depends solely on bars <= i.
    """
    close = df["CLOSE_PRICE"].astype(float)
    high = df["HIGH_PRICE"].astype(float)
    low = df["LOW_PRICE"].astype(float)
    vol = df["VOLUME"].astype(float)

    c_np = close.to_numpy()
    h_np = high.to_numpy()
    l_np = low.to_numpy()
    v_np = vol.to_numpy()

    prev_c = close.shift(1)
    ret_abs = (close - prev_c).abs() / prev_c.replace(0, np.nan)
    hl_spread = (high - low).abs() / close.clip(lower=1e-6)
    freeze = (((high - low).abs() <= 1e-6) & (ret_abs.fillna(0.0) >= 0.018)) | (
        (ret_abs.fillna(0.0) >= 0.048) & (hl_spread < 0.005)
    )
    circuit_20 = freeze.astype(float).rolling(20, min_periods=1).sum().to_numpy()

    turnover_cr_20 = ((close * vol).rolling(20, min_periods=1).mean() / 1e7).to_numpy()
    atr_14 = wilder_atr(high, low, close, 14).to_numpy()
    adx_14 = wilder_adx(high, low, close, 14)["ADX_14"].to_numpy()
    rsi_14 = wilder_rsi(close, 14).to_numpy()

    ema_20 = close.ewm(span=20, adjust=False).mean().to_numpy()
    sma_50 = close.rolling(50).mean().to_numpy()
    sma_200 = close.rolling(200).mean().to_numpy()

    h_5 = high.rolling(5).max().to_numpy()
    l_5 = low.rolling(5).min().to_numpy()
    h_20 = high.rolling(20).max().to_numpy()
    l_20 = low.rolling(20).min().to_numpy()
    prior_high_20 = high.shift(1).rolling(20).max().to_numpy()
    avg_vol_20 = vol.shift(1).rolling(20).mean().to_numpy()

    sma20_s = close.rolling(20).mean()
    std20_s = close.rolling(20).std()
    bb_width = ((4.0 * std20_s) / sma20_s.replace(0, np.nan)).to_numpy()

    c_diff = close.diff()
    up_v = vol.where(c_diff > 0, 0.0).rolling(20).sum().to_numpy()
    dn_v = vol.where(c_diff < 0, 0.0).rolling(20).sum().to_numpy()

    return {
        "close": c_np,
        "open": df["OPEN_PRICE"].astype(float).to_numpy(),
        "high": h_np,
        "low": l_np,
        "vol": v_np,
        "circuit_20": circuit_20,
        "turnover_cr_20": turnover_cr_20,
        "atr_14": atr_14,
        "adx_14": adx_14,
        "rsi_14": rsi_14,
        "ema_20": ema_20,
        "sma_50": sma_50,
        "sma_200": sma_200,
        "h_5": h_5,
        "l_5": l_5,
        "h_20": h_20,
        "l_20": l_20,
        "prior_high_20": prior_high_20,
        "avg_vol_20": avg_vol_20,
        "bb_width": bb_width,
        "up_v": up_v,
        "dn_v": dn_v,
    }


def _score_bar_from_features(
    f: Dict[str, np.ndarray],
    idx: int,
    symbol: str,
    cap_profile: str = "MID_SMALL_CAP",
) -> Optional[Dict[str, Any]]:
    prof = SWING_5D_PROFILES.get(cap_profile, SWING_5D_PROFILES["MID_SMALL_CAP"])
    if idx < 60:
        return None
    lp = float(f["close"][idx])
    if not math.isfinite(lp) or lp < 50.0:
        return None
    if f["circuit_20"][idx] >= 2:
        return None
    turnover_cr = float(f["turnover_cr_20"][idx])
    if not math.isfinite(turnover_cr) or turnover_cr < prof["min_turnover_cr"]:
        return None
    atr_14 = float(f["atr_14"][idx])
    if not math.isfinite(atr_14) or atr_14 <= 0:
        return None
    atr_pct = (atr_14 / lp) * 100.0
    if atr_pct < prof["atr_min_pct"] or atr_pct > prof["atr_max_pct"]:
        return None

    prior_high_20 = float(f["prior_high_20"][idx])
    if not math.isfinite(prior_high_20) or prior_high_20 <= 0:
        return None

    entry_price = round(lp, 2)
    stop_lo_mult = 1.0 - (prof["stop_max_pct"] / 100.0)
    stop_hi_mult = 1.0 - (prof["stop_min_pct"] / 100.0)
    raw_sl = max(lp * stop_lo_mult, min(lp * stop_hi_mult, lp - prof["atr_sl_mult"] * atr_14))
    stop_loss = snap_nse_tick(max(0.05, raw_sl), direction="down")
    if stop_loss >= entry_price:
        stop_loss = snap_nse_tick(max(0.05, entry_price * ((stop_lo_mult + stop_hi_mult) / 2.0)), direction="down")

    tp_lo_mult = 1.0 + (prof["target_min_pct"] / 100.0)
    tp_hi_mult = 1.0 + (prof["target_max_pct"] / 100.0)
    raw_tp = min(lp * tp_hi_mult, max(lp * tp_lo_mult, lp + prof["atr_tp_mult"] * atr_14))
    target_price = snap_nse_tick(raw_tp, direction="nearest")
    if target_price <= entry_price:
        target_price = snap_nse_tick(entry_price * tp_lo_mult, direction="up")

    upside_pct = round(((target_price - entry_price) / entry_price) * 100.0, 2)
    risk_pct = round(((entry_price - stop_loss) / entry_price) * 100.0, 2)
    rr_ratio = round(upside_pct / risk_pct, 2) if risk_pct > 0 else 0.0
    if rr_ratio < prof["min_rr"]:
        return None

    # 1. Contraction
    range_5d = (float(f["h_5"][idx]) - float(f["l_5"][idx])) / lp
    range_20d = (float(f["h_20"][idx]) - float(f["l_20"][idx])) / lp
    range_ratio = range_5d / max(range_20d, 1e-6)
    contraction_pts = 15 if range_ratio <= 0.45 else (10 if range_ratio <= 0.65 else (5 if range_ratio <= 0.80 else 0))

    bb_slice = f["bb_width"][max(0, idx - 59): idx + 1]
    bb_valid = bb_slice[np.isfinite(bb_slice)]
    if len(bb_valid) >= 20 and np.isfinite(f["bb_width"][idx]):
        bbw_rank = float((bb_valid <= f["bb_width"][idx]).mean())
        if bbw_rank <= 0.30:
            contraction_pts += 10
        elif bbw_rank <= 0.50:
            contraction_pts += 5
    contraction_pts = min(25, contraction_pts)

    # 2. Pivot & Volume
    pivot_pts = 0
    dist_to_pivot_pct = ((lp - prior_high_20) / max(prior_high_20, 1e-6)) * 100.0
    if -1.5 <= dist_to_pivot_pct <= 3.5:
        pivot_pts += 12
    elif -3.5 <= dist_to_pivot_pct < -1.5:
        pivot_pts += 6

    avg_v = float(f["avg_vol_20"][idx])
    rvol = round(float(f["vol"][idx]) / avg_v, 2) if (math.isfinite(avg_v) and avg_v > 0) else 1.0
    if rvol >= 2.0:
        pivot_pts += 12
    elif rvol >= 1.5:
        pivot_pts += 8
    elif rvol >= 1.2:
        pivot_pts += 4

    up_v = float(f["up_v"][idx])
    dn_v = float(f["dn_v"][idx])
    ud_ratio = (up_v / dn_v) if dn_v > 0 else (2.0 if up_v > 0 else 1.0)
    if ud_ratio >= 1.40:
        pivot_pts += 6
    elif ud_ratio >= 1.20:
        pivot_pts += 4
    pivot_pts = min(30, pivot_pts)

    # 3. Stage-2 Trend & RS
    trend_pts = 0
    ema20 = float(f["ema_20"][idx])
    sma50 = float(f["sma_50"][idx])
    sma200 = float(f["sma_200"][idx]) if math.isfinite(f["sma_200"][idx]) else None
    if lp > ema20 > sma50:
        trend_pts += 10
        if sma200 is not None and sma50 > sma200:
            trend_pts += 4
        elif sma200 is None:
            trend_pts += 2
    elif lp > ema20 and lp > sma50:
        trend_pts += 6

    adx_val = float(f["adx_14"][idx]) if math.isfinite(f["adx_14"][idx]) else None
    if adx_val is not None:
        if adx_val >= 25.0:
            trend_pts += 6
        elif adx_val >= 18.0:
            trend_pts += 4

    ret_20d = ((lp / float(f["close"][idx - 20])) - 1.0) * 100.0 if idx >= 20 and f["close"][idx - 20] > 0 else 0.0
    if ret_20d >= 5.0:
        trend_pts += 5
    elif ret_20d >= 0.0:
        trend_pts += 3
    trend_pts = min(25, trend_pts)

    # 4. Anti-Chasing
    anti_chase_pts = 0
    rsi_14 = float(f["rsi_14"][idx]) if math.isfinite(f["rsi_14"][idx]) else 50.0
    if 55.0 <= rsi_14 <= 74.0:
        anti_chase_pts += 8
    elif 48.0 <= rsi_14 < 55.0:
        anti_chase_pts += 4

    ext_ema20_pct = ((lp / max(ema20, 1e-6)) - 1.0) * 100.0
    if 0.0 <= ext_ema20_pct < 6.0:
        anti_chase_pts += 6
    elif 6.0 <= ext_ema20_pct < 8.5:
        anti_chase_pts += 3

    ret_3d = ((lp / float(f["close"][idx - 3])) - 1.0) * 100.0 if idx >= 3 and f["close"][idx - 3] > 0 else 0.0
    if ret_3d < 7.0:
        anti_chase_pts += 6
    elif ret_3d < 10.0:
        anti_chase_pts += 3
    anti_chase_pts = min(20, anti_chase_pts)

    return {
        "symbol": symbol,
        "setup_score": int(contraction_pts + pivot_pts + trend_pts + anti_chase_pts),
        "entry_price": entry_price,
        "target_price": target_price,
        "stop_loss": stop_loss,
        "upside_pct": upside_pct,
        "risk_pct": risk_pct,
        "rvol": rvol,
    }


def backtest_swing_5d(
    cache_mgr: CacheManager,
    universe: str = "midcap250",
    lookback_days: int = 180,
    max_picks_per_day: int = 5,
    min_score: int = 75,
    horizon_days: int = 5,
    cap_profile: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Walk-forward lookahead-free backtest across cached daily candles.
    Precomputes strictly causal indicators per symbol, skips days with bearish market breadth (< 40%),
    picks top `max_picks_per_day` setups, and resolves strictly on candles t+1..t+5.
    """
    meta_list = _load_universe_symbols(universe)
    meta_map = {m["symbol"]: m for m in meta_list}
    syms = [m["symbol"] for m in meta_list]
    if not syms:
        return {"error": "No symbols in universe", "total_trades": 0}
    forced_cap = cap_profile or ("LARGE_CAP" if str(universe or "").lower().strip() in ("largecap", "nifty100") else None)

    needed_days = lookback_days + 240
    raw_candles = cache_mgr.get_candles_bulk_ohlcv(syms, limit_days=needed_days)
    surv_set = _load_surveillance_set()

    df_map: Dict[str, pd.DataFrame] = {}
    feat_map: Dict[str, Dict[str, np.ndarray]] = {}
    date_set = set()
    for sym, rows in raw_candles.items():
        if sym.upper().strip() in surv_set:
            continue
        df = _candles_to_df(rows)
        if len(df) >= 70:
            df_map[sym] = df
            feat_map[sym] = _precompute_causal_features(df)
            date_set.update(df["DATE"].tolist())

    all_dates = sorted(date_set)
    if len(all_dates) <= horizon_days + 60:
        return {"error": "Insufficient candle history for walk-forward backtest", "total_trades": 0}

    eval_dates = all_dates[-(lookback_days + horizon_days):-horizon_days]
    if not eval_dates:
        return {"error": "No evaluation dates available", "total_trades": 0}

    pos_map: Dict[str, Dict[str, int]] = {
        sym: {d: i for i, d in enumerate(df["DATE"].tolist())}
        for sym, df in df_map.items()
    }

    all_trades: List[Dict[str, Any]] = []
    skipped_bearish_days = 0

    for dt in eval_dates:
        above_20 = 0
        breadth_total = 0
        day_candidates: List[Tuple[Dict[str, Any], pd.DataFrame]] = []

        for sym, df in df_map.items():
            idx = pos_map[sym].get(dt)
            if idx is None or idx < 60 or idx + horizon_days >= len(df):
                continue
            f = feat_map[sym]
            lp = float(f["close"][idx])
            ema20_val = float(f["ema_20"][idx])
            breadth_total += 1
            if lp > ema20_val:
                above_20 += 1

            if lp < 50.0 or lp <= ema20_val:
                continue
            sym_cap = forced_cap or classify_cap_profile(sym, tags=(meta_map.get(sym) or {}).get("tags"))
            setup = _score_bar_from_features(f, idx, sym, cap_profile=sym_cap)
            if setup and setup["setup_score"] >= 65:
                fwd = df.iloc[idx + 1: idx + 1 + horizon_days]
                day_candidates.append((setup, fwd))

        breadth_pct = (above_20 / breadth_total * 100.0) if breadth_total > 0 else 50.0
        if breadth_pct < 40.0:
            skipped_bearish_days += 1
            continue

        day_candidates.sort(key=lambda pair: (pair[0]["setup_score"], pair[0]["rvol"]), reverse=True)
        for setup, fwd in day_candidates[:max_picks_per_day]:
            out = _score_5d_forward_outcome(
                setup["entry_price"],
                setup["target_price"],
                setup["stop_loss"],
                fwd,
                horizon_days=horizon_days,
            )
            all_trades.append({
                "symbol": setup["symbol"],
                "date": dt,
                "score": setup["setup_score"],
                "upside_pct": setup["upside_pct"],
                "risk_pct": setup["risk_pct"],
                **out,
            })

    def _summarize(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
        n = len(trades)
        if n == 0:
            return {
                "total_trades": 0,
                "hit_target": 0,
                "hit_stop": 0,
                "expired": 0,
                "target_hit_rate_pct": 0.0,
                "positive_trade_rate_pct": 0.0,
                "avg_return_pct": 0.0,
                "avg_win_pct": 0.0,
                "avg_loss_pct": 0.0,
                "profit_factor": 0.0,
                "expectancy_pct": 0.0,
            }
        ht = sum(1 for t in trades if t["status"] == "HIT_TARGET")
        hs = sum(1 for t in trades if t["status"] == "HIT_STOP")
        ex = sum(1 for t in trades if t["status"] == "EXPIRED")
        rets = [float(t["return_pct"]) for t in trades]
        wins = [r for r in rets if r > 0]
        losses = [r for r in rets if r <= 0]
        gross_win = sum(wins)
        gross_loss = abs(sum(losses))
        pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
        avg_ret = round(sum(rets) / n, 2)
        return {
            "total_trades": n,
            "hit_target": ht,
            "hit_stop": hs,
            "expired": ex,
            "target_hit_rate_pct": round((ht / n) * 100.0, 1),
            "positive_trade_rate_pct": round((len(wins) / n) * 100.0, 1),
            "avg_return_pct": avg_ret,
            "avg_win_pct": round(sum(wins) / len(wins), 2) if wins else 0.0,
            "avg_loss_pct": round(sum(losses) / len(losses), 2) if losses else 0.0,
            "profit_factor": pf,
            "expectancy_pct": avg_ret,
        }

    primary_trades = [t for t in all_trades if t["score"] >= min_score]
    primary = _summarize(primary_trades)
    sensitivity = []
    for thr in (65, 70, 75, 80, 85):
        sub = [t for t in all_trades if t["score"] >= thr]
        sensitivity.append({"min_score": thr, **_summarize(sub)})

    return {
        "universe": universe,
        "lookback_days": lookback_days,
        "eval_date_range": [eval_dates[0], eval_dates[-1]],
        "eval_trading_days": len(eval_dates),
        "skipped_bearish_days": skipped_bearish_days,
        "min_score": min_score,
        "max_picks_per_day": max_picks_per_day,
        "horizon_days": horizon_days,
        **primary,
        "threshold_sensitivity": sensitivity,
        "recent_sample_trades": primary_trades[-15:],
    }
