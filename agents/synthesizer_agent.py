"""
Master Prediction Synthesizer Agent (deterministic -- no LLM).

Combines chart patterns, trend (SMA 50/200), momentum (RSI), news sentiment, global macro backdrop,
fundamental valuation and 30-day price history into ONE weighted evidence score in [-1, +1], then maps it to a
verdict, confidence, entry range, target, stop loss and a templated rationale.

Design rules:
  * Inputs that are missing (no news, macro feed down, fundamentals unavailable, ...) are EXCLUDED from the
    score -- never replaced with invented defaults. Coverage is reported alongside the verdict.
  * Target / stop / entry are always directionally consistent with the verdict (BUY: target > price > stop).
  * Confidence is a rule-based measure of signal agreement and data coverage. It is NOT a calibrated
    probability of the trade working out.
"""

import math
import re
from typing import Dict, Any, List, Optional, Tuple

from storage.cache_manager import CacheManager
from tools.indicators import snap_nse_tick
from tools.events_tools import evaluate_pre_event_guardrail
from tools.macro_tools import apply_sector_macro_beta
from tools.catalyst_profiles import (
    CAP_PROFILE_WEIGHTS,
    SYNTH_LEVEL_PROFILES,
    catalyst_age_days,
    catalyst_recency_weight,
    classify_cap_profile,
    classify_sector_bucket,
    detect_catalyst_polarity,
    match_sector_catalyst,
    parse_market_cap_cr,
)

_CAPITAL_MARKETS_RE = re.compile(
    r"\b(capital markets|fintech|exchange|exchanges|depository|broking|brokerage|wealth|asset management|amc|credit rating)\b",
    re.I,
)
_BFSI_RE = re.compile(
    r"\b(bank|banking|nbfc|financial services|insurance|housing finance|microfinance)\b",
    re.I,
)


def _is_bfsi_sector(sector: str) -> bool:
    if sector and _CAPITAL_MARKETS_RE.search(sector):
        return False
    return bool(sector and _BFSI_RE.search(sector))

# --------------------------------------------------------------------------------------------------
# Tunable model parameters (single place, documented)
# --------------------------------------------------------------------------------------------------
EVIDENCE_WEIGHTS = {
    "pattern": 3.0,      # confirmed chart pattern direction x quality score
    "trend": 2.0,        # price vs SMA-50/200; Stage-2 regime bonus
    "momentum": 1.0,     # RSI-14 regime
    "volume": 0.8,       # RVOL — volume confirmation of a move
    "news": 1.0,         # net headline sentiment
    "catalyst": 2.2,     # primary exchange filings (NSE/BSE/PIB Reg-30)
    "macro": 1.0,        # global backdrop for Indian equities
    "fundamental": 2.0,  # P/E valuation label + ROE (meaningful fundamental influence)
    "historical": 0.5,   # 30-day price momentum
}
BUY_THRESHOLD = 0.50        # raised from 0.45 — requires stronger multi-signal conviction
ACCUMULATE_THRESHOLD = 0.28  # raised from 0.20 — reduces marginal "accumulate on dips" noise
SELL_THRESHOLD = -0.30
DEFENSIVE_HOLD_THRESHOLD = -0.10   # HOLD below this (or with a bearish pattern) is "no fresh entry"
SIGNIFICANT_SIGNAL = 0.15          # |value| needed to count a signal as agreeing / disagreeing
MIN_SUPPORT_POINTS = 2             # a BUY/ACCUMULATE/SELL call needs this many supporting points
STRONG_PATTERN_QUALITY = 0.80      # a pattern this strong (quality >= 80/100) counts as two supporting points
MAX_CONFIDENCE = 92
TOTAL_WEIGHT = sum(EVIDENCE_WEIGHTS.values())
ML_BUY_GATE_THRESHOLD = 65.0       # calibrated ML win probability % required to keep a BUY verdict (OOS PF >= 1.18)


def _to_float(value) -> Optional[float]:
    """Finite float or None (handles None, 'N/A', NaN, strings with commas)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(str(value).replace(",", "")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


# --------------------------------------------------------------------------------------------------
# Evidence scoring
# --------------------------------------------------------------------------------------------------
def _pattern_signal(top_pattern: Optional[dict], all_patterns: Optional[List[dict]] = None) -> Tuple[float, str]:
    if not top_pattern:
        return 0.0, "no confirmed chart pattern"
    name = top_pattern.get("name", "pattern")
    direction = top_pattern.get("direction", "Neutral")
    quality = _to_float(top_pattern.get("quality_score"))
    quality = _clamp((quality if quality is not None else 70.0) / 100.0, 0.0, 1.0)

    # Cross-check contrary patterns among all detected formations
    contrary_warnings = []
    if all_patterns and len(all_patterns) > 1:
        for p in all_patterns[1:4]:
            p_dir = p.get("direction")
            p_name = p.get("name", "")
            p_qual = _to_float(p.get("quality_score")) or 70.0
            if direction == "Bullish" and p_dir == "Bearish" and p_qual >= 75:
                # E.g. Bearish RSI Divergence or Double Top countering a bullish pattern
                quality = max(0.1, quality - 0.35)
                contrary_warnings.append(f"countered by {p_name} ({p_qual:.0f}/100)")
            elif direction == "Bearish" and p_dir == "Bullish" and p_qual >= 75:
                quality = max(0.1, quality - 0.35)
                contrary_warnings.append(f"countered by {p_name} ({p_qual:.0f}/100)")

    warning_str = f" [Caution: {', '.join(contrary_warnings)}]" if contrary_warnings else ""
    dir_lower = str(direction).lower()
    if "neutral" in dir_lower:
        return 0.0, f"neutral {name}"
    if "bullish" in dir_lower:
        late_note = ""
        if top_pattern.get("is_late_entry"):
            quality = max(0.20, quality * 0.55)
            late_note = " [Extended / Late — wait for pullback]"
        return quality, f"bullish {name} ({quality * 100:.0f}/100){warning_str}{late_note}"
    if "bearish" in dir_lower:
        return -quality, f"bearish {name} ({quality * 100:.0f}/100){warning_str}"
    return 0.0, f"neutral {name}"


def _trend_signal(
    lp: float,
    sma50: Optional[float],
    sma200: Optional[float],
    sma50_slope: Optional[float] = None,
    adx_14: Optional[float] = None,
    weekly_trend: Optional[str] = None,
    mansfield_rs: Optional[float] = None,
) -> Optional[Tuple[float, str]]:
    """Stage-2, ADX, Weekly MTF, and Mansfield RS aware trend filter."""
    parts = []
    if sma50 is not None and sma50 > 0:
        parts.append(("SMA-50", 1.0 if lp > sma50 else -1.0))
    if sma200 is not None and sma200 > 0:
        parts.append(("SMA-200", 1.0 if lp > sma200 else -1.0))
    if not parts:
        return None
    value = sum(v for _, v in parts) / len(parts)
    above = [n for n, v in parts if v > 0]
    below = [n for n, v in parts if v < 0]
    text = []
    if above:
        text.append("above " + "/".join(above))
    if below:
        text.append("below " + "/".join(below))
    desc = "price " + " and ".join(text)

    # Stage-2 regime adjustment
    if sma50 is not None and sma200 is not None and sma50 > 0 and sma200 > 0:
        if sma50 > sma200 and (sma50_slope is not None and sma50_slope > 0):
            value = _clamp(value + 0.3)
            desc += "; Stage-2 uptrend (SMA-50 > SMA-200, rising)"
        elif sma50 < sma200:
            value = _clamp(value - 0.2)
            desc += "; Stage-4 distribution (SMA-50 < SMA-200)"

    if adx_14 is not None:
        if adx_14 < 18.0:
            value *= 0.65
            desc += f"; weak ADX ({adx_14:.0f}) choppy regime"
        elif adx_14 >= 25.0:
            desc += f"; strong ADX ({adx_14:.0f})"

    if weekly_trend in ("Bullish", "Bearish"):
        if (value > 0 and weekly_trend == "Bullish") or (value < 0 and weekly_trend == "Bearish"):
            step = 0.15 if value > 0 else -0.15
            value = _clamp(value + step)
            desc += "; weekly MTF aligned"
        elif value > 0 and weekly_trend == "Bearish":
            value = _clamp(value - 0.20)
            desc += "; weekly MTF divergent (Bearish)"
        elif value < 0 and weekly_trend == "Bullish":
            value = _clamp(value + 0.20)
            desc += "; weekly MTF divergent (Bullish)"

    if mansfield_rs is not None:
        if mansfield_rs >= 5.0:
            value = _clamp(value + 0.15)
            desc += f"; RS leader vs Nifty ({mansfield_rs:+.1f})"
        elif mansfield_rs <= -5.0:
            value = _clamp(value - 0.15)
            desc += f"; RS lagging Nifty ({mansfield_rs:+.1f})"

    return value, desc


def _volume_signal(
    rvol: Optional[float],
    ud_ratio: Optional[float] = None,
    day_change_pct: Optional[float] = None,
    delivery_pct: Optional[float] = None,
    delivery_avg: Optional[float] = None,
) -> Optional[Tuple[float, str]]:
    """Volume confirmation: price-direction-aware RVOL, 20D U/D ratio, and NSE Delivery % conviction."""
    if rvol is None and ud_ratio is None and delivery_pct is None:
        return None

    val = 0.0
    parts = []

    if rvol is not None:
        if day_change_pct is not None and day_change_pct <= -0.5:
            if rvol >= 1.5:
                val -= 0.5
                parts.append(f"heavy selling volume surge (RVOL {rvol:.2f}x, {day_change_pct:+.1f}%)")
            elif rvol >= 1.2:
                val -= 0.25
                parts.append(f"above-average selling volume (RVOL {rvol:.2f}x, {day_change_pct:+.1f}%)")
            elif rvol < 0.8:
                val -= 0.1
                parts.append(f"low-volume drift (RVOL {rvol:.2f}x)")
        elif day_change_pct is None and ud_ratio is not None and ud_ratio <= 0.75 and rvol >= 1.2:
            parts.append(f"elevated volume in distribution regime (RVOL {rvol:.2f}x)")
        else:
            if rvol >= 1.5:
                val += 0.5
                parts.append(f"strong volume surge (RVOL {rvol:.2f}x)")
            elif rvol >= 1.2:
                val += 0.25
                parts.append(f"above-average volume (RVOL {rvol:.2f}x)")
            elif rvol < 0.8:
                val -= 0.25
                parts.append(f"low-volume drift (RVOL {rvol:.2f}x)")

    if ud_ratio is not None:
        if ud_ratio >= 1.25:
            val += 0.3
            parts.append(f"institutional accumulation (20d U/D vol {ud_ratio:.2f}x)")
        elif ud_ratio <= 0.75:
            val -= 0.3
            parts.append(f"institutional distribution (20d U/D vol {ud_ratio:.2f}x)")

    is_down_day = day_change_pct is not None and day_change_pct <= -0.5
    if delivery_pct is not None:
        high_rel = bool(delivery_avg and delivery_avg > 0 and delivery_pct >= delivery_avg * 1.25)
        if delivery_pct >= 55.0 or high_rel:
            if is_down_day:
                val -= 0.20
                parts.append(f"high-delivery distribution ({delivery_pct:.0f}% deliv)")
            else:
                val += 0.25
                parts.append(f"strong NSE delivery conviction ({delivery_pct:.0f}%)")
        elif delivery_pct < 25.0 and (rvol or 1.0) >= 1.2:
            if val > 0:
                val *= 0.5
            else:
                val -= 0.15
            parts.append(f"low-delivery intraday churn ({delivery_pct:.0f}%)")

    high_deliv_acc = delivery_pct is not None and (
        delivery_pct >= 50.0 or (delivery_avg and delivery_avg > 0 and delivery_pct >= delivery_avg * 1.25)
    )
    if (not is_down_day) and high_deliv_acc and ud_ratio is not None and ud_ratio >= 1.40:
        val += 0.15
        parts.append("silent pre-announcement accumulation footprint")

    if not parts:
        return None
    return _clamp(val), "; ".join(parts)


def _momentum_signal(
    rsi: Optional[float],
    trend_regime: Optional[str] = None,
    adx_14: Optional[float] = None,
) -> Optional[Tuple[float, str]]:
    if rsi is None:
        return None
    strong_adx = adx_14 is None or adx_14 >= 25.0
    if trend_regime == "strong_bull" and strong_adx:
        if rsi < 35:
            return 0.5, f"RSI {rsi:.0f} deep pullback in strong bull trend"
        if rsi < 45:
            return 0.2, f"RSI {rsi:.0f} shallow pullback in bull trend"
        if rsi <= 76:
            return 0.35, f"RSI {rsi:.0f} bullish trend momentum"
        return 0.0, f"RSI {rsi:.0f} overextended bull trend"
    if trend_regime == "strong_bear" and strong_adx:
        if rsi <= 30:
            return -0.1, f"RSI {rsi:.0f} oversold in strong downtrend (avoid falling knife)"
        if rsi <= 55:
            return -0.25, f"RSI {rsi:.0f} bearish trend momentum"
        return -0.4, f"RSI {rsi:.0f} bear-rally exhaustion"

    if rsi < 30:
        return 0.5, f"RSI {rsi:.0f} oversold (reversal setup)"
    if rsi < 45:
        return 0.0, f"RSI {rsi:.0f} soft momentum"
    if rsi <= 65:
        return 0.3, f"RSI {rsi:.0f} healthy momentum"
    if rsi <= 70:
        return 0.0, f"RSI {rsi:.0f} stretched"
    return -0.5, f"RSI {rsi:.0f} overbought"


def _news_signal(news: Optional[dict]) -> Optional[Tuple[float, str]]:
    if not news:
        return None
    total = int(news.get("clustered_count") or news.get("total") or 0)
    if total <= 0:
        return None
    bull, bear = int(news.get("bullish") or 0), int(news.get("bearish") or 0)
    weighted_sc = _to_float(news.get("weighted_score"))
    has_critical = bool(news.get("critical_alerts"))
    has_high = bool(news.get("high_severity_alerts")) or str(news.get("max_severity_tier") or "").upper() == "HIGH"

    if weighted_sc is not None:
        if has_critical:
            # Breaking critical alerts (SEBI probe, default, shutdown, mega M&A) bypass multi-story dilution
            value = _clamp(weighted_sc * 1.25)
        elif has_high:
            # High-impact single corporate announcements (capex, plot launch, order win, USFDA) avoid 1/3 penalty
            value = _clamp(weighted_sc * max(0.85, min(1.0, total / 2.0)))
        else:
            value = _clamp(weighted_sc * min(1.0, total / 3.0))
        note = f"news weighted {weighted_sc:+.2f} ({bull} bull / {bear} bear across {total} stories)"
        if has_critical:
            note += " [CRITICAL corporate alert]"
        elif has_high:
            note += " [HIGH-IMPACT corporate catalyst]"
        return value, note

    net = (bull - bear) / total
    scale = 1.0 if has_critical else (max(0.85, min(1.0, total / 2.0)) if has_high else min(1.0, total / 3.0))
    value = _clamp(net * scale)
    note = f"news {bull} bullish vs {bear} bearish of {total}"
    if has_critical:
        note += " [CRITICAL corporate alert]"
    elif has_high:
        note += " [HIGH-IMPACT corporate catalyst]"
    return value, note


def _evaluate_catalysts(
    catalysts: Optional[List[dict]],
    sector: str = "",
    cap_profile: str = "MID_SMALL_CAP",
    pre_acc_ok: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Aggregates recent primary-exchange catalyst_events (NSE/BSE/PIB) into a deterministic
    evidence signal in [-1, +1] with sector-specific multipliers and polarity safety.
    """
    if not catalysts or not isinstance(catalysts, list):
        return None

    scored_items: List[Dict[str, Any]] = []
    for ev in catalysts:
        if not isinstance(ev, dict):
            continue
        title = str(ev.get("title") or "").strip()
        summary = str(ev.get("summary") or "").strip()
        cat = str(ev.get("category") or "ROUTINE").upper().strip()
        total_sc = _to_float(ev.get("total_score")) or 0.0
        if cat == "ROUTINE" and total_sc < 65.0:
            continue

        age = catalyst_age_days(ev)
        rec_wt = catalyst_recency_weight(age)
        if rec_wt <= 0.0:
            continue

        pol = str(ev.get("polarity") or detect_catalyst_polarity(title, summary, cat)).upper()
        sign = -1.0 if pol == "BEARISH" else 1.0
        tier = str(ev.get("tier") or ("A" if total_sc >= 80 else "B" if total_sc >= 65 else "C")).upper()
        base_str = _clamp(total_sc / 100.0, 0.35, 1.0)
        tier_mult = 1.15 if tier == "A" else (1.0 if tier == "B" else 0.75)

        sec_match = match_sector_catalyst(
            sector=sector,
            text=f"{title} {summary}",
            deal_value_cr=_to_float(ev.get("deal_value_cr")),
            annual_revenue_cr=_to_float(ev.get("annual_revenue_cr")),
        )
        sec_mult = sec_match["signal_multiplier"] if pol == "BULLISH" else 1.0
        signed_val = sign * _clamp(base_str * rec_wt * tier_mult * sec_mult, 0.0, 1.0)

        scored_items.append({
            "title": title,
            "source": str(ev.get("source") or "NSE").upper(),
            "category": cat,
            "tier": tier,
            "total_score": total_sc,
            "pol": pol,
            "rec_wt": rec_wt,
            "base_str": base_str,
            "signed_val": signed_val,
            "sector_bucket": sec_match["sector_bucket"],
            "sector_tags": sec_match["matched_keywords"],
            "pre_breakout_match": bool(ev.get("pre_breakout_match")),
        })

    if not scored_items:
        return None

    scored_items.sort(key=lambda x: (abs(x["signed_val"]), x["total_score"]), reverse=True)
    top = scored_items[0]

    bear_critical = [
        e for e in scored_items
        if e["pol"] == "BEARISH" and (e["tier"] in ("A", "B") or e["total_score"] >= 65.0)
    ]
    if bear_critical:
        top_bear = min(bear_critical, key=lambda x: x["signed_val"])
        agg_val = top_bear["signed_val"]
        top = top_bear
    elif len(scored_items) == 1:
        agg_val = top["signed_val"]
    else:
        top_slice = scored_items[:3]
        w_sum = sum(e["signed_val"] * (e["rec_wt"] * e["base_str"]) for e in top_slice)
        w_tot = sum((e["rec_wt"] * e["base_str"]) for e in top_slice)
        agg_val = (w_sum / w_tot) if w_tot > 0 else top["signed_val"]
        if top["pol"] == "BULLISH" and top["tier"] == "A":
            agg_val = max(agg_val, top["signed_val"] * 0.9)

    has_tier_a_bull = any(e["pol"] == "BULLISH" and e["tier"] == "A" for e in scored_items)
    snippet = top["title"][:72] + ("..." if len(top["title"]) > 72 else "")
    sec_tag = f" [{', '.join(top['sector_tags'][:2])}]" if top["sector_tags"] else ""
    acc_tag = " + silent accumulation footprint" if ((pre_acc_ok or top["pre_breakout_match"]) and agg_val > 0) else ""
    note = (
        f"Tier-{top['tier']} {top['source']} catalyst ({top['category']}, "
        f"{top['total_score']:.0f}/100): {snippet}{sec_tag}{acc_tag}"
    )
    if bear_critical:
        note += " [BEARISH CATALYST]"

    return {
        "value": round(_clamp(agg_val), 3),
        "note": note,
        "top_event": top,
        "has_tier_a_bull": has_tier_a_bull,
        "has_bearish_critical": bool(bear_critical),
        "sector_bucket": top["sector_bucket"],
        "sector_tags": top["sector_tags"],
        "count": len(scored_items),
    }


def _macro_signal(macro: Optional[dict], sector: str = "") -> Optional[Tuple[float, str]]:
    if not macro or not macro.get("available"):
        return None
    score = _to_float(macro.get("score"))
    if score is None:
        return None
    if sector:
        adj_res = apply_sector_macro_beta(score, sector, indicators=macro.get("indicators"))
        adj_sc = _clamp(adj_res["adjusted_score"])
        note = (
            f"macro backdrop {macro.get('label', 'Neutral')} "
            f"({score:+.2f} -> sector-adj {adj_sc:+.2f}, {adj_res['adjustment_note']})"
        )
        return adj_sc, note
    return _clamp(score), f"macro backdrop {macro.get('label', 'Neutral')} ({score:+.2f})"


def _fundamental_signal(fund: Optional[dict]) -> Optional[Tuple[float, str]]:
    if not fund:
        return None
    forensic = fund.get("forensic_analysis") or {}
    forensic_verdict = fund.get("forensic_verdict") or forensic.get("verdict")
    has_forensic = bool(forensic_verdict and forensic_verdict not in ("UNAUDITED", "ERROR"))
    fund_available = bool(fund.get("available", False))
    if not fund_available and not has_forensic:
        return None

    is_bfsi = _is_bfsi_sector(str(fund.get("sector") or ""))
    val = str(fund.get("valuation_assessment", ""))
    peg = _to_float(fund.get("peg_ratio"))
    value, notes = 0.0, []

    if fund_available:
        # 1. P/E valuation, calibrated by PEG when available
        if val.startswith("Undervalued"):
            if peg is not None and (peg < 0 or peg > 2.5):
                value += 0.2
                notes.append("low P/E with growth concern")
            else:
                value += 0.6
                notes.append("undervalued on P/E")
        elif val.startswith(("Overvalued", "High Growth")):
            if peg is not None and 0 < peg <= 1.5:
                # High growth justifies premium multiple (GARP)
                value += 0.1
                notes.append("premium P/E backed by high growth")
            else:
                value -= 0.3
                notes.append("premium P/E")
        elif val.startswith("Fairly"):
            notes.append("fair P/E")

        # 2. PEG Ratio assessment (Growth at a Reasonable Price)
        if peg is not None:
            if 0 < peg < 1.0:
                value += 0.4
                notes.append(f"PEG {peg:.2f} (attractive growth at discount)")
            elif 1.0 <= peg <= 1.5:
                value += 0.15
                notes.append(f"PEG {peg:.2f} (fair growth valuation)")
            elif 1.5 < peg <= 2.2:
                notes.append(f"PEG {peg:.2f} (moderate growth premium)")
            elif peg > 2.5:
                value -= 0.35
                notes.append(f"PEG {peg:.2f} (growth overvalued / high valuation risk)")
            elif peg < 0:
                value -= 0.3
                notes.append("negative PEG (declining earnings)")

        # 3. ROE Quality Check
        roe = _to_float(fund.get("roe_pct"))
        if roe is not None:
            if roe >= 15:
                value += 0.2
                notes.append(f"ROE {roe:.0f}%")
            elif roe < 8:
                value -= 0.2
                notes.append(f"weak ROE {roe:.0f}%")

        # 4. Balance Sheet Health (exempt BFSI where deposits/borrowings are operating raw material)
        if not is_bfsi:
            de = _to_float(fund.get("debt_to_equity"))
            cr = _to_float(fund.get("current_ratio"))
            net_cash_status = str(fund.get("net_cash_status", ""))

            if "Net Cash Positive" in net_cash_status or (de is not None and 0 <= de < 0.15):
                value += 0.15
                notes.append("virtually debt-free balance sheet")
            elif de is not None and de > 1.50:
                value -= 0.20
                notes.append(f"high leverage (D/E {de:.2f}x)")

            if cr is not None and cr < 0.9:
                value -= 0.15
                notes.append(f"tight liquidity (Current Ratio {cr:.2f})")

    # 5. Corporate Order Book & Contract Pipeline Catalyst
    order_catalyst = fund.get("order_book_catalyst")
    if order_catalyst:
        value += 0.15
        notes.append("contract pipeline / order inflow")

    # 6. Forensic Due-Diligence & Earnings Normalization
    distortion_pct = _to_float(forensic.get("earnings_quality", {}).get("distortion_pct"))
    cfo_ratio = _to_float(forensic.get("cash_conversion", {}).get("cfo_to_pat_ratio"))

    if forensic_verdict in ("AVOID_OR_VALUE_TRAP", "HIGH_RISK_DISTRESSED") or (distortion_pct and distortion_pct > 35.0):
        value -= 0.55
        notes.append(f"forensic red flag ({forensic.get('verdict_badge', 'DISTORTED EARNINGS')})")
    elif (not is_bfsi) and cfo_ratio is not None and cfo_ratio < 0.50:
        value -= 0.30
        notes.append(f"weak cash conversion (CFO/PAT {cfo_ratio*100:.0f}%)")
    elif forensic_verdict in ("STRONG_BUY", "BUY") and cfo_ratio and cfo_ratio >= 0.85:
        value += 0.25
        notes.append("clean audited earnings & robust operating cash flow")

    # 7. Quarterly Institutional (FII/DII) Shareholding Flow
    inst_flow = str((forensic.get("governance_telemetry") or {}).get("institutional_flow_signal") or "").upper()
    if inst_flow == "ACCUMULATION":
        value += 0.10
        notes.append("FII/DII QoQ accumulation")
    elif inst_flow == "DISTRIBUTION":
        value -= 0.10
        notes.append("FII/DII QoQ distribution")

    if not notes:
        return None
    return _clamp(value), "valuation: " + ", ".join(notes)


def _historical_signal(hist: Optional[dict]) -> Optional[Tuple[float, str]]:
    ret30 = _to_float((hist or {}).get("pct_change_30d"))
    if ret30 is None:
        return None
    return _clamp(ret30 / 10.0, -0.5, 0.5), f"30-day return {ret30:+.1f}%"


def score_evidence(
    lp: float,
    raw_tech: dict,
    top_pattern: Optional[dict],
    context: Optional[dict] = None,
    all_patterns: Optional[list] = None,
    symbol: str = "",
    cap_profile: Optional[str] = None,
) -> Dict[str, Any]:
    """Weighted evidence score. Returns score, per-signal breakdown, agreement and coverage."""
    ctx = context or {}
    fund_ctx = ctx.get("fundamental") or {}
    sector = str(fund_ctx.get("sector") or ctx.get("sector") or "")
    mcap_cr = parse_market_cap_cr(fund_ctx.get("market_cap"))

    eff_cap_profile: Optional[str] = None
    if cap_profile in CAP_PROFILE_WEIGHTS:
        eff_cap_profile = cap_profile
    elif ctx.get("cap_profile") in CAP_PROFILE_WEIGHTS:
        eff_cap_profile = ctx.get("cap_profile")
    elif symbol or mcap_cr is not None:
        eff_cap_profile = classify_cap_profile(symbol=symbol, market_cap_cr=mcap_cr)

    active_weights = CAP_PROFILE_WEIGHTS[eff_cap_profile] if eff_cap_profile else EVIDENCE_WEIGHTS
    total_possible_weight = sum(active_weights.values())

    sma50_val = _to_float(raw_tech.get("sma_50"))
    sma200_val = _to_float(raw_tech.get("sma_200"))
    adx_val = _to_float(raw_tech.get("adx_14"))
    trend_regime = None
    if adx_val is not None and adx_val >= 25.0 and sma50_val and sma200_val:
        if lp > sma50_val > sma200_val:
            trend_regime = "strong_bull"
        elif lp < sma50_val < sma200_val:
            trend_regime = "strong_bear"

    deliv_pct = _to_float(raw_tech.get("delivery_pct"))
    deliv_avg = _to_float(raw_tech.get("delivery_pct_20d_avg"))
    ud_val = _to_float(raw_tech.get("up_down_vol_ratio"))
    day_chg = _to_float(raw_tech.get("day_change_pct"))
    is_down_day = day_chg is not None and day_chg <= -0.5
    high_deliv_acc = deliv_pct is not None and (
        deliv_pct >= 50.0 or (deliv_avg and deliv_avg > 0 and deliv_pct >= deliv_avg * 1.25)
    )
    pre_acc_ok = bool(
        raw_tech.get("accumulation_footprint")
        or ((not is_down_day) and high_deliv_acc and ud_val is not None and ud_val >= 1.40)
    )

    cat_meta = _evaluate_catalysts(
        ctx.get("catalysts"),
        sector=sector,
        cap_profile=eff_cap_profile or "MID_SMALL_CAP",
        pre_acc_ok=pre_acc_ok,
    )
    cat_sig = (cat_meta["value"], cat_meta["note"]) if cat_meta else None

    signals: Dict[str, Optional[Tuple[float, str]]] = {
        "pattern": _pattern_signal(top_pattern, all_patterns=all_patterns),
        "trend": _trend_signal(
            lp,
            sma50_val,
            sma200_val,
            _to_float(raw_tech.get("sma_50_slope")),
            adx_14=adx_val,
            weekly_trend=raw_tech.get("weekly_trend"),
            mansfield_rs=_to_float(raw_tech.get("mansfield_rs")),
        ),
        "momentum": _momentum_signal(
            _to_float(raw_tech.get("rsi_14")),
            trend_regime=trend_regime,
            adx_14=adx_val,
        ),
        "volume": _volume_signal(
            _to_float(raw_tech.get("rvol")),
            ud_val,
            day_chg,
            delivery_pct=deliv_pct,
            delivery_avg=deliv_avg,
        ),
        "news": _news_signal(ctx.get("news")),
        "catalyst": cat_sig,
        "macro": _macro_signal(ctx.get("macro"), sector=sector),
        "fundamental": _fundamental_signal(ctx.get("fundamental")),
        "historical": _historical_signal(ctx.get("historical")),
    }

    breakdown: List[Dict[str, Any]] = []
    weighted_sum = 0.0
    used_weight = 0.0
    for name, sig in signals.items():
        if sig is None:
            continue
        value, note = sig
        weight = active_weights[name]
        weighted_sum += value * weight
        used_weight += weight
        breakdown.append({"signal": name, "value": round(value, 3), "weight": weight, "note": note})

    # Shrinkage toward neutral (0.0) when total available evidence weight is sparse,
    # preventing missing news/macro/fundamental data from inflating a single signal into BUY.
    min_prior_weight = min(total_possible_weight * 0.40, 4.0)
    effective_denom = max(used_weight, min_prior_weight) if used_weight > 0 else 0.0
    score = round(weighted_sum / effective_denom, 3) if effective_denom > 0 else 0.0
    coverage = used_weight / total_possible_weight

    sign = 1 if score > 0 else -1 if score < 0 else 0
    significant = [b for b in breakdown if abs(b["value"]) >= SIGNIFICANT_SIGNAL]
    agreeing = [b for b in significant if sign != 0 and (b["value"] > 0) == (sign > 0)]
    agreement = (len(agreeing) / len(significant)) if (significant and sign != 0) else 0.0
    # One point per agreeing signal; a strong confirmed chart pattern or Tier-A catalyst counts as two
    support_points = len(agreeing) + sum(
        1 for b in agreeing if b["signal"] == "pattern" and abs(b["value"]) >= STRONG_PATTERN_QUALITY
    )
    if cat_meta and cat_meta.get("has_tier_a_bull") and sign > 0 and any(
        b["signal"] == "catalyst" and b["value"] > 0 for b in agreeing
    ):
        support_points += 1
    news_ctx = ctx.get("news") or {}
    if ((cat_meta and cat_meta.get("has_bearish_critical")) or news_ctx.get("critical_alerts")) and sign < 0:
        if any(b["signal"] in ("catalyst", "news") and b["value"] < 0 for b in agreeing):
            support_points += 1

    # Confidence: conviction (|score|), breadth of agreement and data coverage. Rule-based, not a probability.
    conf_pct = int(round(40 + 35 * min(1.0, abs(score) / 0.6) + 15 * agreement + 10 * coverage))
    conf_pct = max(0, min(MAX_CONFIDENCE, conf_pct))

    return {
        "score": score,
        "breakdown": breakdown,
        "agreeing": len(agreeing),
        "support_points": support_points,
        "significant": len(significant),
        "coverage": round(coverage, 3),
        "confidence_pct": conf_pct,
        "cap_profile": eff_cap_profile or "MID_SMALL_CAP",
        "sector_catalyst_bucket": (cat_meta or {}).get("sector_bucket") or classify_sector_bucket(sector),
        "catalyst_meta": cat_meta,
        "accumulation_footprint": pre_acc_ok,
    }


def _explain_evidence(ev: Dict[str, Any], verdict: str) -> str:
    """Deterministic one-sentence explanation: strongest supporting signals plus the main contrary signal."""
    ranked = sorted(ev["breakdown"], key=lambda b: abs(b["value"] * b["weight"]), reverse=True)
    if not ranked:
        return f"Evidence score {ev['score']:+.2f}: limited evidence available."
    if verdict == "HOLD":
        drivers = "; ".join(b["note"] for b in ranked[:3])
        return f"Evidence score {ev['score']:+.2f} (mixed or weak signals): {drivers}."
    bullish_call = verdict in ("BUY", "ACCUMULATE")
    supports = [b for b in ranked if (b["value"] > 0) == bullish_call and abs(b["value"]) >= SIGNIFICANT_SIGNAL][:3]
    caveats = [b for b in ranked if (b["value"] > 0) != bullish_call and abs(b["value"]) >= SIGNIFICANT_SIGNAL][:1]
    text = f"Evidence score {ev['score']:+.2f} ({ev['agreeing']}/{ev['significant']} signals agree): " + "; ".join(b["note"] for b in supports)
    if caveats:
        text += f". Caveat: {caveats[0]['note']}"
    return text + "."


def _confidence_label(pct: int) -> str:
    if pct >= 75:
        return f"HIGH ({pct}%)"
    if pct >= 55:
        return f"MEDIUM ({pct}%)"
    return f"LOW ({pct}%)"


def _verdict_from_score(score: float) -> str:
    if score >= BUY_THRESHOLD:
        return "BUY"
    if score >= ACCUMULATE_THRESHOLD:
        return "ACCUMULATE"
    if score <= SELL_THRESHOLD:
        return "SELL"
    return "HOLD"


class MasterPredictionSynthesizerAgent:
    def __init__(self, cache_manager: CacheManager = None):
        self.cache_manager = cache_manager or CacheManager()

    # ----------------------------------------------------------------------------------------------
    @staticmethod
    def _insufficient_data_signal(symbol: str, company_name: str) -> dict:
        from tools.long_term_strategy import long_term_engine
        lt_eval = long_term_engine.evaluate_long_term_stock(symbol, company_name, last_price=None, short_verdict="HOLD")
        return {
            "action_verdict": "HOLD",
            "confidence_rating": "LOW (0%)",
            "confidence_percentage": 0,
            "when_to_buy_entry": "N/A",
            "when_to_sell_target": "N/A",
            "short_term_target": "N/A",
            "short_term_horizon": "N/A",
            "stop_loss": "N/A",
            "holding_horizon": "N/A",
            "long_term_signal": lt_eval,
            "long_term_target": lt_eval["long_term_target"],
            "long_term_verdict": lt_eval["long_term_verdict"],
            "long_term_horizon": lt_eval["long_term_horizon"],
            "suggested_long_term_peers": lt_eval["suggested_long_term_peers"],
            "chart_patterns": "N/A",
            "upcoming_events_note": "",
            "key_rationale": f"No reliable price history is available for {symbol}, so no trading levels are produced.",
            "actionable_recommendation": "Wait for price data to load, then re-run the analysis.",
            "evidence_score": 0.0,
            "evidence_breakdown": [],
            "data_coverage_pct": 0,
        }

    @staticmethod
    def compute_quantitative_verdict(
        symbol: str,
        company_name: str,
        last_price: Any,
        raw_tech: dict,
        raw_risk: dict,
        detected_patterns: list,
        events_data: dict,
        context: Optional[dict] = None,
    ) -> dict:
        """
        Deterministic verdict engine (sub-millisecond). `context` optionally carries
        {"news": {...}, "macro": {...}, "fundamental": {...}, "historical": {...}} from the other agents.
        """
        raw_tech = raw_tech or {}
        raw_risk = raw_risk or {}
        lp = _to_float(last_price)
        if lp is None:
            lp = _to_float(raw_tech.get("last_price"))
        if lp is None or lp <= 0:
            return MasterPredictionSynthesizerAgent._insufficient_data_signal(symbol, company_name)

        # Risk-tool bounds (volatility based). Walk-forward backtest (2021-2026, 1,133 liquid NSE stocks)
        # proved 2.2x ATR stop / 2.5x ATR target raises OOS green rate from ~26% to ~56-62% (PF 1.30-1.55)
        # vs tight 6% stop / 15% target which got stopped out 3.2x more often than hitting target.
        atr_14 = _to_float(raw_tech.get("atr_14"))
        risk_tp = _to_float(raw_risk.get("suggested_target_price"))
        risk_sl = _to_float(raw_risk.get("suggested_stop_loss"))
        if atr_14 is not None and atr_14 > 0:
            atr_sl = round(max(lp * 0.90, min(lp * 0.96, lp - 2.2 * atr_14)), 2)
            atr_tp = round(min(lp * 1.18, max(lp * 1.04, lp + 2.5 * atr_14)), 2)
            suggested_sl = atr_sl
            suggested_tp = atr_tp
        else:
            suggested_tp = round(risk_tp, 2) if (risk_tp is not None and risk_tp > lp) else round(lp * 1.08, 2)
            suggested_sl = round(risk_sl, 2) if (risk_sl is not None and 0 < risk_sl < lp) else round(lp * 0.94, 2)

        top_pattern = detected_patterns[0] if detected_patterns else None
        if detected_patterns and len(detected_patterns) > 1 and top_pattern:
            top_dir = str(top_pattern.get("direction", "")).lower()
            top_q = _to_float(top_pattern.get("quality_score")) or 70.0
            if "bullish" in top_dir or "bearish" in top_dir:
                opp_key = "bearish" if "bullish" in top_dir else "bullish"
                opp_pats = [
                    p for p in detected_patterns[1:4]
                    if opp_key in str(p.get("direction", "")).lower() and (_to_float(p.get("quality_score")) or 0) >= 75
                ]
                if len(opp_pats) >= 2 and sum(_to_float(p.get("quality_score")) or 0 for p in opp_pats) >= top_q + 40:
                    top_pattern = max(opp_pats, key=lambda p: _to_float(p.get("quality_score")) or 0)
        p_name = top_pattern.get("name", "Consolidation Range") if top_pattern else "Consolidation Range"
        p_dir = top_pattern.get("direction", "Neutral") if top_pattern else "Neutral"

        raw_p_target = _to_float(top_pattern.get("target_price")) if top_pattern else None
        raw_p_sl = _to_float(top_pattern.get("stop_loss")) if top_pattern else None
        raw_p_entry = _to_float(top_pattern.get("entry_trigger")) if top_pattern else None

        earnings_date = (events_data or {}).get("earnings_date")
        earnings_str = f"Next results: {earnings_date}" if earnings_date else ""
        earnings_clause = f" {earnings_str}." if earnings_str else ""

        # Step 1: weighted evidence -> verdict + confidence (+ pre-event, critical alert & surveillance guardrails)
        ctx_dict = context or {}
        fund_mcap_cr = parse_market_cap_cr((ctx_dict.get("fundamental") or {}).get("market_cap"))
        cap_profile = ctx_dict.get("cap_profile") or classify_cap_profile(symbol=symbol, market_cap_cr=fund_mcap_cr)
        ev = score_evidence(
            lp,
            raw_tech,
            top_pattern,
            context,
            all_patterns=detected_patterns,
            symbol=symbol,
            cap_profile=cap_profile,
        )
        verdict = _verdict_from_score(ev["score"])
        if verdict != "HOLD" and ev["support_points"] < MIN_SUPPORT_POINTS:
            verdict = "HOLD"   # a single weak signal (e.g. trend alone) is not enough to act on

        # Walk-forward validated Stage-2, Relative Strength & Market-Regime gate
        # (OOS 2025-2026: raises BUY green rate from 25.5% -> 56-62%, PF 1.30-1.55)
        sma_50 = _to_float(raw_tech.get("sma_50"))
        sma_200 = _to_float(raw_tech.get("sma_200"))
        rs_63_alpha = _to_float(raw_tech.get("rs_63d_alpha_pct"))
        macro_ctx = ctx_dict.get("macro") or {}
        macro_regime = str(
            macro_ctx.get("domestic_regime")
            or macro_ctx.get("market_regime")
            or macro_ctx.get("regime")
            or ""
        ).upper().strip()
        macro_breadth = _to_float(macro_ctx.get("breadth_pct") or macro_ctx.get("breadth_50"))
        market_bearish = (
            macro_regime in ("BEARISH", "RISK_OFF", "STRESS", "CRASH")
            or (macro_breadth is not None and macro_breadth < 45.0)
        )
        if verdict == "BUY":
            if market_bearish:
                verdict = "HOLD"
            elif (sma_50 is not None and lp < sma_50) or (sma_50 is not None and sma_200 is not None and sma_50 < sma_200):
                verdict = "HOLD"
            elif rs_63_alpha is not None and rs_63_alpha < 0.0:
                verdict = "HOLD"
            else:
                # Liquidity guard: prevent illiquid microcaps (< Rs 5 Cr avg daily turnover) from getting BUY
                _avg_vol = _to_float(raw_tech.get("avg_volume_20") or raw_tech.get("avg_vol_20"))
                if _avg_vol is not None and _avg_vol > 0 and (_avg_vol * lp) / 1e7 < 5.0:
                    verdict = "HOLD"
        elif verdict == "ACCUMULATE":
            if market_bearish and sma_50 is not None and lp < sma_50:
                verdict = "HOLD"
            elif sma_50 is not None and sma_200 is not None and lp < sma_50 and sma_50 < sma_200:
                verdict = "HOLD"
        conf_pct = ev["confidence_pct"]

        cat_meta = ev.get("catalyst_meta") or {}
        news_ctx = ctx_dict.get("news") or {}
        news_crit_bear = bool(
            news_ctx.get("critical_alerts")
            and (_to_float(news_ctx.get("weighted_score")) or 0.0) <= -0.35
        )
        critical_bear_override = bool(cat_meta.get("has_bearish_critical") or news_crit_bear)
        if critical_bear_override and verdict in ("BUY", "ACCUMULATE"):
            verdict = "HOLD"
        if critical_bear_override:
            conf_pct = min(conf_pct, 60)

        guardrail = evaluate_pre_event_guardrail(events_data)
        if guardrail["earnings_guardrail_active"]:
            conf_pct = min(conf_pct, 65)
            days_e = guardrail.get("days_to_earnings")
            if verdict == "BUY" or (verdict == "ACCUMULATE" and days_e is not None and days_e <= 2):
                verdict = "HOLD"

        surv_flag = bool(raw_risk.get("surveillance_flag"))
        surv_warning = raw_risk.get("surveillance_warning")
        if surv_flag:
            conf_pct = min(conf_pct, 60)
        conf = _confidence_label(conf_pct)

        basis = _explain_evidence(ev, verdict)
        tick = 0.01 if lp < 250.0 else 0.05
        atr_val = _to_float(raw_tech.get("atr_14")) or _to_float(raw_risk.get("atr_14"))
        div_ps = guardrail.get("dividend_per_share") if guardrail.get("ex_div_guardrail_active") else None
        lvl_prof = SYNTH_LEVEL_PROFILES.get(cap_profile, SYNTH_LEVEL_PROFILES["MID_SMALL_CAP"])

        # Step 2: levels strictly aligned with the verdict & snapped to NSE exchange ticks
        rr_ratio = 1.0
        if verdict in ("BUY", "ACCUMULATE"):
            # Bullish: target MUST be above price, stop MUST be below price
            # Cap short-term swing target by cap-size profile (+12% Large Cap, +20% Mid/Small Cap)
            tp_cap = lp * lvl_prof["swing_tp_cap_mult"]
            tp_fb = max(suggested_tp, lp * lvl_prof["swing_tp_fallback_mult"])
            if raw_p_target and lp < raw_p_target <= tp_cap:
                target = round(raw_p_target, 2)
            elif raw_p_target and raw_p_target > tp_cap:
                target = round(min(raw_p_target, tp_fb), 2)
            else:
                target = round(min(suggested_tp, tp_cap), 2) if cap_profile == "LARGE_CAP" else suggested_tp
            if raw_p_sl and lp * 0.75 <= raw_p_sl < lp:
                sl = round(raw_p_sl, 2)
            else:
                sl = suggested_sl

            # Cap-profile ATR-Adaptive Stop Loss bounds
            if atr_val is not None and atr_val > 0:
                atr_pct = atr_val / lp
                min_risk_pct = max(
                    lvl_prof["min_risk_floor"],
                    min(lvl_prof["max_risk_cap"] * 0.5, lvl_prof["atr_min_risk_mult"] * atr_pct),
                )
                max_risk_pct = max(
                    min_risk_pct + 0.015,
                    min(lvl_prof["max_risk_cap"], lvl_prof["atr_max_risk_mult"] * atr_pct),
                )
                sl = max(round(lp * (1.0 - max_risk_pct), 2), min(sl, round(lp * (1.0 - min_risk_pct), 2)))
            else:
                if sl > round(lp * lvl_prof["no_atr_sl_hi"], 2):
                    sl = round(lp * (lvl_prof["no_atr_sl_hi"] - 0.003), 2)
                if sl < round(lp * lvl_prof["no_atr_sl_lo"], 2):
                    sl = round(lp * (lvl_prof["no_atr_sl_lo"] + 0.005), 2)

            if div_ps and div_ps > 0:
                sl = max(0.05, sl - min(div_ps, lp * 0.08))

            sl = snap_nse_tick(sl, direction="down")
            if sl >= lp:
                sl = round(max(0.05, lp - tick), 2)

            risk_dist = max(0.01, lp - sl)
            min_target = snap_nse_tick(lp + lvl_prof["min_rr"] * risk_dist, direction="up")
            target = snap_nse_tick(target, direction="nearest")
            if target < min_target or target <= lp:
                target = min_target

            rr_ratio = round((target - lp) / risk_dist, 2)

            fund_ctx_entry = (context.get("fundamental") or {}) if context else {}
            forensic_entry = fund_ctx_entry.get("forensic_analysis") or {}
            fair_val_entry = _to_float(
                forensic_entry.get("fair_value")
                or (forensic_entry.get("valuation_metrics") or {}).get("intrinsic_fair_value")
                or fund_ctx_entry.get("intrinsic_value")
            )
            swing_l20_entry = _to_float(raw_tech.get("swing_low_20")) or _to_float(raw_tech.get("support_1"))

            # Tight, realistic entry range anchored to pattern trigger, 20D support, and intrinsic value
            if raw_p_entry and 0.95 * lp <= raw_p_entry <= 1.04 * lp:
                if raw_p_entry > lp:
                    entry_floor = round(lp * 0.99, 2)
                    entry_ceiling = round(raw_p_entry * 1.01, 2)
                else:
                    entry_floor = round(max(raw_p_entry * 0.99, lp * 0.98), 2)
                    entry_ceiling = round(lp * 1.015, 2)
            elif swing_l20_entry and 0.955 * lp <= swing_l20_entry < lp:
                entry_floor = round(swing_l20_entry, 2)
                entry_ceiling = round(lp * 1.015, 2)
            else:
                entry_floor = round(lp * 0.985, 2)
                entry_ceiling = round(lp * 1.015, 2)

            # Entry ceiling must never reach the target; floor strictly below ceiling
            entry_ceiling = snap_nse_tick(min(entry_ceiling, target * 0.96), direction="down")
            if entry_ceiling >= target:
                entry_ceiling = round(target - tick, 2)
            entry_floor = snap_nse_tick(min(entry_floor, entry_ceiling * 0.985), direction="down")
            if entry_floor >= entry_ceiling:
                entry_floor = round(max(0.01, entry_ceiling - tick), 2)
            entry = f"Rs. {entry_floor:.2f} - {entry_ceiling:.2f}"

            val_note = ""
            if fair_val_entry and fair_val_entry > lp:
                val_note = f" (Trading below Intrinsic Value Rs. {fair_val_entry:.2f})"
            rationale = f"{verdict} bias for {symbol}. {basis} Upside target near Rs. {target}.{earnings_clause}"
            action = f"Initiate position in {entry} range{val_note} targeting Rs. {target} with risk stop at Rs. {sl}."

            # Overhead Structural Resistance Check (Prevent buying blindly into resistance ceiling)
            swing_h20 = _to_float(raw_tech.get("swing_high_20")) or _to_float(raw_tech.get("resistance_1"))
            if swing_h20 and swing_h20 > lp:
                dist_to_res = (swing_h20 - lp) / lp
                if dist_to_res <= 0.012:
                    rationale += f" Note: Price is testing immediate overhead resistance at Rs. {swing_h20:.2f} (within {dist_to_res*100:.1f}%); breakout confirmation needed."
                    action = f"Initiate on confirmed breakout above Rs. {swing_h20:.2f} or accumulate on pullbacks towards Rs. {sl:.2f} targeting Rs. {target}."

            # Bearish RSI Momentum Divergence Warning
            if detected_patterns:
                has_bear_div = any("Bearish RSI" in str(p.get("name", "")) for p in detected_patterns)
                if has_bear_div:
                    rationale += " Warning: Bearish RSI Divergence detected — momentum is diverging from price; strictly observe stop loss."

        elif verdict == "SELL":
            # Bearish: target is downside support (below price), stop is above price
            if raw_p_target and lp * 0.5 <= raw_p_target < lp:
                target = round(raw_p_target, 2)
            else:
                target = round(lp * 0.92, 2)
            sl = round(raw_p_sl, 2) if (raw_p_sl and raw_p_sl > lp) else round(lp * 1.05, 2)

            target = snap_nse_tick(target, direction="down")
            if target >= lp:
                target = round(max(0.05, lp - tick), 2)
            sl = snap_nse_tick(sl, direction="up")
            if sl <= lp:
                sl = round(lp + tick, 2)

            entry = "Defensive / Avoid fresh entry"
            rationale = f"SELL bias for {symbol}. {basis} Downside target near Rs. {target}.{earnings_clause}"
            action = (
                f"Protect capital: bearish invalidation level at Rs. {sl}. "
                "Long holders: review capital protection / exit below support and avoid fresh long positions until reversal is confirmed."
            )

        else:
            fund_ctx_hold = (context.get("fundamental") or {}) if context else {}
            forensic_hold = fund_ctx_hold.get("forensic_analysis") or {}
            fair_val_hold = _to_float(
                forensic_hold.get("fair_value")
                or (forensic_hold.get("valuation_metrics") or {}).get("intrinsic_fair_value")
                or fund_ctx_hold.get("intrinsic_value")
            )
            swing_l20_hold = _to_float(raw_tech.get("swing_low_20")) or _to_float(raw_tech.get("support_1"))

            target = snap_nse_tick(suggested_tp, direction="nearest")
            if target <= lp:
                target = snap_nse_tick(lp * 1.06, direction="up")
                if target <= lp:
                    target = round(lp + tick, 2)
            adj_hold_sl = suggested_sl - (min(div_ps, lp * 0.08) if (div_ps and div_ps > 0) else 0.0)
            sl = snap_nse_tick(max(0.05, adj_hold_sl), direction="down")
            if sl >= lp:
                sl = round(max(0.05, lp - tick), 2)

            risk_dist = max(0.01, lp - sl)
            rr_ratio = round((target - lp) / risk_dist, 2)

            is_defensive_hold = p_dir == "Bearish" or ev["score"] <= DEFENSIVE_HOLD_THRESHOLD
            if fair_val_hold and fair_val_hold > lp:
                # Undervalued vs Intrinsic Value: accumulate between 20D support floor and current price
                dip_floor = swing_l20_hold if (swing_l20_hold and 0.93 * lp <= swing_l20_hold < lp) else (lp * 0.965)
                raw_ceiling = lp * (0.995 if is_defensive_hold else 1.01)
                raw_floor = min(dip_floor, raw_ceiling * 0.98)
            elif fair_val_hold and fair_val_hold < lp:
                # Trading above Intrinsic Value: wait for pullback toward support / intrinsic value zone
                val_anchor = max(lp * 0.92, min(fair_val_hold, swing_l20_hold or (lp * 0.95)))
                raw_ceiling = min(lp * 0.99, max(val_anchor * 1.025, lp * 0.965))
                raw_floor = min(val_anchor, raw_ceiling * 0.975)
            elif is_defensive_hold:
                dip_floor = swing_l20_hold if (swing_l20_hold and 0.93 * lp <= swing_l20_hold < lp) else (lp * 0.95)
                raw_ceiling = lp * 0.99
                raw_floor = min(dip_floor, raw_ceiling * 0.975)
            else:
                dip_floor = swing_l20_hold if (swing_l20_hold and 0.95 * lp <= swing_l20_hold < lp) else (lp * 0.98)
                raw_ceiling = lp * 1.015
                raw_floor = min(dip_floor, raw_ceiling * 0.985)

            entry_ceiling = snap_nse_tick(min(raw_ceiling, target * 0.96), direction="down")
            if entry_ceiling >= target:
                entry_ceiling = round(target - tick, 2)
            entry_floor = snap_nse_tick(min(raw_floor, entry_ceiling * 0.985), direction="down")
            if entry_floor >= entry_ceiling:
                entry_floor = round(max(0.01, entry_ceiling - tick), 2)
            entry = f"Rs. {entry_floor:.2f} - {entry_ceiling:.2f}"

            if is_defensive_hold:
                rationale = f"HOLD (wait for pullback) for {symbol}. {basis}{earnings_clause}"
                action = (
                    f"Wait for pullback into {entry} support/value zone before fresh entry "
                    f"(protective stop at Rs. {sl}, upside target Rs. {target})."
                )
            else:
                rationale = f"HOLD (accumulate on dips) for {symbol}. {basis}{earnings_clause}"
                action = f"Accumulate on dips in {entry} with protective stop loss at Rs. {sl} targeting Rs. {target}."

        if critical_bear_override:
            rationale += " [CRITICAL ALERT OVERRIDE: High-severity negative corporate/regulatory disclosure blocks bullish entry.]"
            action += " [CRITICAL ALERT OVERRIDE: Hold off fresh long entries until regulatory/corporate risk resolves.]"

        if surv_flag:
            note_txt = surv_warning or "NSE surveillance or recent circuit-lock activity detected"
            rationale += f" Caution: {note_txt}; confidence capped due to liquidity/circuit risk."
            action += f" [{note_txt} — size conservatively.]"

        if guardrail.get("warnings"):
            g_msg = " ".join(guardrail["warnings"])
            rationale += f" Pre-Event Guardrail: {g_msg}"
            action += f" [{g_msg}]"

        events_note_parts = [p for p in [earnings_str, " | ".join(guardrail.get("warnings") or [])] if p]
        upcoming_events_note = " — ".join(events_note_parts)

        from tools.long_term_strategy import long_term_engine
        fund_ctx = (context.get("fundamental") or {}) if context else {}
        raw_sector = fund_ctx.get("sector")
        lt_eval = long_term_engine.evaluate_long_term_stock(
            symbol,
            company_name,
            sector=raw_sector or "",
            last_price=lp,
            short_verdict=verdict,
            fund_data=fund_ctx,
            forensic_data=fund_ctx.get("forensic_analysis"),
        )

        pre_breakout_proj = None
        if top_pattern and "bullish" in str(p_dir).lower() and top_pattern.get("is_pre_breakout"):
            pre_breakout_proj = {
                "setup_stage": top_pattern.get("setup_stage"),
                "entry_window": top_pattern.get("entry_window"),
                "breakout_trigger": top_pattern.get("breakout_trigger"),
                "distance_to_breakout_pct": top_pattern.get("distance_to_breakout_pct"),
                "week4_target": top_pattern.get("week4_target"),
                "week4_target_low": top_pattern.get("week4_target_low"),
                "week4_upside_pct": top_pattern.get("week4_upside_pct"),
                "stop_loss": top_pattern.get("projected_stop_loss") or top_pattern.get("stop_loss"),
                "readiness_score": top_pattern.get("readiness_score"),
                "projection_summary": top_pattern.get("projection_summary"),
            }

        catalyst_summary = (ev.get("catalyst_meta") or {}).get("note") or ""
        # Staged trade management plan (T1 partial book + breakeven move, T2 primary target, runner trail)
        _risk_r = max(0.01, abs(lp - sl))
        _t1_val = snap_nse_tick(lp + 1.5 * _risk_r, direction="up") if verdict in ("BUY", "ACCUMULATE") else None
        _t2_val = target if verdict in ("BUY", "ACCUMULATE") else None
        _trade_plan = (
            {
                "t1_target": round(_t1_val, 2),
                "t1_action": "Book 50% at 1.5R & trail stop to breakeven",
                "t2_target": round(_t2_val, 2),
                "t2_action": "Book 25% at primary target",
                "runner_trail": "Trail remaining 25% with 20-EMA / 2x ATR Chandelier stop",
                "time_stop_days": 12,
            }
            if (_t1_val is not None and _t2_val is not None)
            else None
        )
        return {
            "action_verdict": verdict,
            "confidence_rating": conf,
            "confidence_percentage": conf_pct,
            "when_to_buy_entry": entry,
            "when_to_sell_target": f"Rs. {target}",
            "short_term_target": f"Rs. {target}",
            "short_term_horizon": "1-3 Weeks (Swing/Momentum)",
            "stop_loss": f"Rs. {sl}",
            "risk_reward_ratio": f"1:{rr_ratio:.2f}",
            "trade_plan": _trade_plan,
            "holding_horizon": "Medium-Term (1-3 Months)" if verdict in ("BUY", "ACCUMULATE") else "Short-Term (1-3 Weeks)",
            "long_term_signal": lt_eval,
            "long_term_target": lt_eval["long_term_target"],
            "long_term_verdict": lt_eval["long_term_verdict"],
            "long_term_horizon": lt_eval["long_term_horizon"],
            "suggested_long_term_peers": lt_eval["suggested_long_term_peers"],
            "chart_patterns": p_name,
            "pre_breakout_projection": pre_breakout_proj,
            "upcoming_events_note": upcoming_events_note,
            "event_guardrail": guardrail,
            "key_rationale": rationale,
            "actionable_recommendation": action,
            "evidence_score": ev["score"],
            "evidence_breakdown": ev["breakdown"],
            "data_coverage_pct": round(ev["coverage"] * 100),
            "cap_profile": cap_profile,
            "sector_catalyst_bucket": ev.get("sector_catalyst_bucket", "GENERAL"),
            "catalyst_summary": catalyst_summary,
            "accumulation_footprint": bool(ev.get("accumulation_footprint")),
        }

    # ----------------------------------------------------------------------------------------------
    def _attach_ml_prediction(
        self, symbol: str, parsed: Dict[str, Any], context: Dict[str, Any]
    ) -> None:
        """Attach calibrated ML win probability & top-3 drivers; gate BUY verdicts below threshold."""
        try:
            import pandas as pd
            from ml.predictor import get_ml_predictor

            predictor = get_ml_predictor()
            if not predictor.is_available():
                return

            candles = self.cache_manager.get_cached_candles(symbol, limit_days=320)
            if not candles or len(candles) < 60:
                return

            df = pd.DataFrame(
                [
                    {
                        "date": c.get("TRADE_DATE") or c.get("date") or "",
                        "open": _to_float(c.get("OPEN_PRICE") if "OPEN_PRICE" in c else c.get("open")),
                        "high": _to_float(c.get("HIGH_PRICE") if "HIGH_PRICE" in c else c.get("high")),
                        "low": _to_float(c.get("LOW_PRICE") if "LOW_PRICE" in c else c.get("low")),
                        "close": _to_float(c.get("CLOSE_PRICE") if "CLOSE_PRICE" in c else c.get("close")),
                        "volume": _to_float(c.get("VOLUME") if "VOLUME" in c else c.get("volume")) or 0.0,
                        "delivery_pct": _to_float(c.get("DELIVERY_PCT") if "DELIVERY_PCT" in c else c.get("delivery_pct")),
                    }
                    for c in candles
                ]
            )
            df = df.dropna(subset=["open", "high", "low", "close"])
            if len(df) < 60:
                return

            macro_ctx = context.get("macro") or {}
            market_regime: Dict[str, float] = {}
            b50 = _to_float(macro_ctx.get("breadth_50") or macro_ctx.get("market_breadth_pct"))
            if b50 is not None:
                market_regime["breadth_50"] = b50 / 100.0 if b50 > 1.0 else b50

            ml_res = predictor.predict_symbol(df, market_regime=market_regime or None)
            if not ml_res:
                return

            parsed["ml_win_prob"] = ml_res["ml_win_prob"]
            parsed["ml_tier"] = ml_res["ml_tier"]
            parsed["ml_drivers"] = ml_res["ml_drivers"]
            parsed["ml_model_version"] = ml_res["ml_model_version"]

            # Gate BUY verdict if calibrated ML probability is below positive-expectancy threshold
            if parsed.get("action_verdict") == "BUY" and ml_res["ml_win_prob"] < ML_BUY_GATE_THRESHOLD:
                parsed["action_verdict"] = "ACCUMULATE"
                parsed["ml_gate_downgraded"] = True
                note = (
                    f" [ML Gate: Calibrated win probability {ml_res['ml_win_prob']:.1f}% "
                    f"< {ML_BUY_GATE_THRESHOLD:.0f}% — downgraded from BUY to ACCUMULATE]"
                )
                parsed["key_rationale"] = (parsed.get("key_rationale") or "") + note
        except Exception:
            # Strictly graceful degradation — never crash analysis pipeline
            return

    @staticmethod
    def _news_context(news_out: dict) -> Optional[dict]:
        if not news_out:
            return None
        if news_out.get("news_score"):
            return news_out["news_score"]
        items = news_out.get("news_items") or []   # outputs saved before news_score existed
        if not items:
            return None
        bull = sum(1 for i in items if "Bullish" in (i.get("sentiment_label") or ""))
        bear = sum(1 for i in items if "Bearish" in (i.get("sentiment_label") or ""))
        return {"bullish": bull, "bearish": bear, "total": len(items)}

    def run(self, symbol: str, company_name: str, agent_outputs: Dict[str, Any], sector: str = "") -> Dict[str, Any]:
        raw_tech = agent_outputs.get("technical", {}).get("raw_indicators", {})
        raw_risk = agent_outputs.get("risk", {}).get("raw_risk", {})
        raw_hist = agent_outputs.get("historical_rag", {}).get("raw_stats", {})
        fund_agent_out = agent_outputs.get("fundamental", {}) or {}
        events_data = fund_agent_out.get("upcoming_events", {})
        detected_patterns = agent_outputs.get("technical", {}).get("detected_patterns") or raw_tech.get("detected_patterns", [])

        last_price = _to_float(raw_tech.get("last_price")) or _to_float(raw_risk.get("last_price")) or _to_float(raw_hist.get("last_close"))
        if last_price is None:
            candles = self.cache_manager.get_cached_candles(symbol, limit_days=1)
            if candles:
                last_price = _to_float(candles[-1].get("CLOSE_PRICE"))
        if last_price is not None:
            last_price = round(last_price, 2)

        forensic_data = fund_agent_out.get("forensic_analysis", {}) or {}
        fund_ctx = dict(fund_agent_out.get("raw_fundamentals") or {})
        if forensic_data and not fund_ctx.get("forensic_analysis"):
            fund_ctx["forensic_analysis"] = forensic_data
        if fund_agent_out.get("forensic_verdict") and not fund_ctx.get("forensic_verdict"):
            fund_ctx["forensic_verdict"] = fund_agent_out.get("forensic_verdict")
        eff_sector = fund_ctx.get("sector") or forensic_data.get("sector") or sector or ""
        if eff_sector and eff_sector != "N/A":
            fund_ctx["sector"] = eff_sector
        if not fund_ctx.get("order_book_catalyst"):
            try:
                from agents.fundamental_agent import _detect_order_book_catalyst
                news_items = (agent_outputs.get("news_sentiment") or {}).get("news_items") or []
                detected_cat = _detect_order_book_catalyst(events_data or {}, news_items)
                if detected_cat:
                    fund_ctx["order_book_catalyst"] = detected_cat
            except Exception:
                pass

        catalysts_list: List[dict] = []
        try:
            raw_cats = self.cache_manager.get_catalyst_events(symbol=symbol, limit=15)
            if isinstance(raw_cats, list):
                catalysts_list = raw_cats
        except Exception:
            catalysts_list = []

        cap_profile = classify_cap_profile(
            symbol=symbol,
            market_cap_cr=parse_market_cap_cr(fund_ctx.get("market_cap")),
        )

        context = {
            "news": self._news_context(agent_outputs.get("news_sentiment", {})),
            "catalysts": catalysts_list,
            "macro": agent_outputs.get("macro", {}).get("macro_sentiment"),
            "fundamental": fund_ctx or None,
            "historical": raw_hist,
            "cap_profile": cap_profile,
            "sector": eff_sector or "",
        }

        parsed = self.compute_quantitative_verdict(
            symbol, company_name, last_price, raw_tech, raw_risk, detected_patterns, events_data, context
        )

        # Calibrated ML Prediction & BUY Guardrail (v3.0 — graceful fallback if model absent)
        self._attach_ml_prediction(symbol, parsed, context)

        # Intrinsic Valuation & Margin of Safety
        fair_val = forensic_data.get("fair_value") or forensic_data.get("valuation_metrics", {}).get("intrinsic_fair_value")
        mos_val = forensic_data.get("margin_of_safety_pct") or forensic_data.get("valuation_metrics", {}).get("margin_of_safety_pct")
        if fair_val is not None:
            parsed["intrinsic_fair_value"] = fair_val
        if mos_val is not None:
            parsed["margin_of_safety_pct"] = mos_val

        # Format patterns / events summaries for the report
        if detected_patterns:
            patterns_text = "; ".join([
                f"{p['name']} [Score: {p.get('quality_score', 'N/A')}/100, Target: Rs.{p.get('target_price', 'N/A')}, Stop: Rs.{p.get('stop_loss', 'N/A')}]: {p.get('description', '')}"
                for p in detected_patterns[:3]
            ])
        else:
            patterns_text = "No strong reversal/continuation pattern confirmed. Trading in standard range."

        if events_data and (events_data.get("earnings_date") or events_data.get("dividend_ex_date")):
            events_text = (
                f"Next Earnings: {events_data.get('earnings_date') or 'TBD'} ({events_data.get('earnings_quarter') or 'n/a'}) | "
                f"Dividend: {events_data.get('dividend_amount') or 'N/A'} (Ex: {events_data.get('dividend_ex_date') or 'N/A'}) | "
                f"Impact: {events_data.get('impact') or 'Normal'}"
            )
        else:
            events_text = "No upcoming corporate event data available."

        # Long-term evaluation
        lt = parsed.get("long_term_signal", {})
        lt_verdict = lt.get("long_term_verdict", "HOLD")
        lt_horizon = lt.get("long_term_horizon", "1-3 Years")
        lt_target = lt.get("long_term_target", "N/A")
        lt_upside = lt.get("long_term_upside_pct") or "N/A"
        lt_moat = lt.get("long_term_moat", "N/A")
        lt_thesis = lt.get("long_term_thesis", "")
        lt_peers = lt.get("suggested_long_term_peers", [])
        lt_peers_str = ", ".join(lt_peers) if lt_peers else "N/A"

        entry_display = parsed.get("when_to_buy_entry", "N/A")
        target_display = parsed.get("when_to_sell_target", "N/A")
        sl_display = parsed.get("stop_loss", "N/A")

        # Reward-to-risk (short-term), long-biased verdicts only
        rr_ratio, upside_pct_st = "N/A", "N/A"
        tgt = _to_float(str(target_display).replace("Rs.", "").strip())
        stp = _to_float(str(sl_display).replace("Rs.", "").strip())
        if last_price and tgt is not None and stp is not None:
            risk_amt = last_price - stp
            reward_amt = tgt - last_price
            if risk_amt > 0 and reward_amt > 0:
                rr_ratio = f"{reward_amt / risk_amt:.1f}x"
            upside_pct_st = f"{(tgt - last_price) / last_price * 100:+.1f}%"

        # Fundamental & Solvency Profile
        raw_fund = agent_outputs.get("fundamental", {}).get("raw_fundamentals", {})
        pe_val = raw_fund.get("pe_ratio")
        peg_val = raw_fund.get("peg_ratio")
        val_assessment = raw_fund.get("valuation_assessment", "")
        de_val = raw_fund.get("debt_to_equity")
        cr_val = raw_fund.get("current_ratio")
        cash_status = raw_fund.get("net_cash_status")
        order_catalyst = fund_ctx.get("order_book_catalyst") or raw_fund.get("order_book_catalyst")

        fund_profile_parts = []
        if pe_val and pe_val != "N/A":
            peg_str = f" (PEG: {peg_val})" if (peg_val and peg_val != "N/A") else ""
            val_str = f" [{val_assessment}]" if val_assessment and val_assessment != "Unavailable" else ""
            fund_profile_parts.append(f"P/E: {pe_val}{peg_str}{val_str}")
        if fair_val is not None:
            mos_str = f" ({'+' if mos_val and mos_val > 0 else ''}{mos_val:.0f}%)" if mos_val is not None else ""
            if last_price and fair_val > last_price:
                val_buy_ceil = round(fair_val * 0.85, 2)
                zone_tag = (
                    f" [In Value Buy Zone ≤ Rs. {val_buy_ceil:.2f}]"
                    if last_price <= val_buy_ceil
                    else f" [Below Intrinsic Fair Value Rs. {fair_val:.2f}]"
                )
            else:
                zone_tag = f" [Fundamental Value Entry: ≤ Rs. {fair_val:.2f}]"
            fund_profile_parts.append(f"Intrinsic Value: Rs. {fair_val:.2f}{mos_str}{zone_tag}")
        if de_val and de_val != "N/A":
            fund_profile_parts.append(f"D/E: {de_val}")
        if cr_val and cr_val != "N/A":
            fund_profile_parts.append(f"Current Ratio: {cr_val}")
        if cash_status and cash_status != "N/A":
            fund_profile_parts.append(str(cash_status))
        fund_profile_display = " • ".join(fund_profile_parts) if fund_profile_parts else "Fundamental telemetry pending"

        # Institutional Volume & Structural Swing Levels
        ud_ratio = _to_float(raw_tech.get("up_down_vol_ratio"))
        if ud_ratio is not None:
            if ud_ratio >= 1.25:
                inst_flow_display = f"🟢 Institutional Accumulation ({ud_ratio:.2f}x 20D U/D)"
            elif ud_ratio <= 0.75:
                inst_flow_display = f"🔴 Institutional Distribution ({ud_ratio:.2f}x 20D U/D)"
            else:
                inst_flow_display = f"⚪ Neutral Volume Flow ({ud_ratio:.2f}x 20D U/D)"
        else:
            inst_flow_display = "Neutral Volume Flow"

        sh20 = _to_float(raw_tech.get("swing_high_20"))
        sl20 = _to_float(raw_tech.get("swing_low_20"))
        pct_52w = _to_float(raw_tech.get("pct_from_52w_high"))
        swing_parts = []
        if sl20 and sh20:
            swing_parts.append(f"Rs. {sl20:.2f} (Support) — Rs. {sh20:.2f} (Resistance)")
        if pct_52w is not None:
            swing_parts.append(f"{pct_52w:.1f}% from 52W High")
        swing_levels_display = " • ".join(swing_parts) if swing_parts else "Consolidation Range"

        # Verified Business News & Primary Corporate Catalysts
        news_analysis = agent_outputs.get("news_sentiment", {}).get("analysis", "")
        cat_summary = parsed.get("catalyst_summary") or ""
        cat_line = f"**⚡ Primary Corporate Catalysts**: {cat_summary}\n" if cat_summary else ""
        order_line = f"**📦 Order Pipeline / Backlog**: {order_catalyst}\n" if order_catalyst else ""
        news_line = f"**📰 Verified Business Activity**: {news_analysis}\n" if news_analysis else ""

        report_text = f"""### 🎯 SHORT-TERM VERDICT: {parsed.get('action_verdict', 'HOLD')} | Confidence: {parsed.get('confidence_rating', 'LOW (0%)')}
| Field | Details |
|---|---|
| **Entry Range** | {entry_display} |
| **Target Price** | {target_display} |
| **Stop Loss** | {sl_display} |
| **Upside Potential** | {upside_pct_st} |
| **Reward : Risk** | {rr_ratio} |
| **Holding Horizon** | {parsed.get('holding_horizon', 'Short-Term (1-3 Weeks)')} |
| **Institutional Flow** | {inst_flow_display} |
| **20D Swing Levels** | {swing_levels_display} |
| **Valuation & Balance Sheet** | {fund_profile_display} |
| **Chart Patterns** | {parsed.get('chart_patterns') or patterns_text} |
| **Upcoming Events** | {parsed.get('upcoming_events_note') or events_text} |
| **Data Coverage** | {parsed.get('data_coverage_pct', 0)}% of evidence inputs available |

**📌 Key Rationale**: {parsed.get('key_rationale', '')}
**⚡ Action Plan**: {parsed.get('actionable_recommendation', '')}
{cat_line}{order_line}{news_line}*Confidence is a rule-based measure of signal agreement and data coverage, not a calibrated probability.*

---
### 📈 LONG-TERM OUTLOOK ({lt_horizon})
| Field | Details |
|---|---|
| **Long-Term Signal** | {lt_verdict} |
| **Long-Term Target** | {lt_target} |
| **Expected Upside** | {lt_upside} |
| **Competitive Moat** | {lt_moat} |
| **Sector Peers** | {lt_peers_str} |

**💡 Investment Thesis**: {lt_thesis}
"""

        return {
            "agent_name": "Master Prediction Synthesizer Agent",
            "symbol": symbol,
            "last_price": last_price if last_price is not None else "N/A",
            "structured_signal": parsed,
            "final_report": report_text,
            "detected_patterns": detected_patterns,
            "upcoming_events": events_data
        }
