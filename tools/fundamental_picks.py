"""
Fundamental Picks Scoring Engine
=================================
Pure rule-based, deterministic multi-criteria scoring for
"Top 10 Fundamental Stocks — Right Time to Buy".

Scoring rubric (0–100+ pts, can go negative):
  PEG ratio quality   : up to +25 pts
  Intrinsic value MoS : up to +15 pts  (+10 capped when MoS > 80%)
  Balance sheet       : up to +15 pts
  Valuation           : up to +12 pts  (gate: Overvalued = disqualified)
  52W timing window   : up to +15 pts  (sweet spot –5% to –20% from peak)
  Institutional flow  : up to +10 pts
  LT Verdict moat     : up to +10 pts
  Forensic & F-Score  : up to +22 pts  (Audited clean +10, CFO/PAT +6, Piotroski >=7 +6)
  Liquidity / coverage: up to  +5 pts
  Catalyst bonus      : up to  +3 pts

Eligibility gate (ALL must pass):
  - Has synthesizer output (any age; prefer < 7 days for scoring bonus)
  - valuation_assessment must NOT be "Overvalued" or "High Premium"
    (unless PEG < 1.0 — cheap enough to override valuation label)
  - pct_from_52w_high >= -28% (rejects falling knives) and < -3% (unless GARP/MoS breakout leader)
  - action_verdict is NOT "SELL", and long_term_verdict is not LAGGARD/TURNAROUND/AVOID/UNDERWEIGHT
  - No heavy institutional distribution (ud_ratio > 0.65 when available)
  - Non-BFSI cash conversion CFO/PAT >= 0.50 (when available)
  - Piotroski F-Score > 3 (when available)
  - No dual revenue & earnings contraction (both < 0%)
  - Extreme MoS (> 80%) requires no distribution (ud_ratio > 0.85), no weak cash flow, and no negative earnings growth
  - Minimum conviction score >= 35 for Top 10 ranking
"""

from __future__ import annotations
import re
from typing import Any

_BFSI_RE = re.compile(
    r"\b(bank|banking|nbfc|financial services|insurance|housing finance|microfinance|capital markets|fintech)\b",
    re.I,
)
_CYCLICAL_RE = re.compile(
    r"\b(metal|mining|chemical|commodit|oil|gas|sugar|cement|shipping|steel|textile|paper|real estate|construction)\b",
    re.I,
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def score_fundamental_pick(
    sym: str,
    synth_res: dict,
    tech_res: dict | None,
    fund_res: dict | None = None,
    sector: str = "",
) -> dict | None:
    """
    Score one stock for the Fundamental Picks table.

    Parameters
    ----------
    sym       : ticker symbol (e.g. "RELIANCE")
    synth_res : result dict from Master Prediction Synthesizer Agent
    tech_res  : result dict from Technical Analysis Agent (may be None)
    fund_res  : result dict from Fundamental Analyst Agent (may be None)

    Returns
    -------
    dict with scoring details, or None if ineligible.
    """

    sig       = synth_res.get("structured_signal", {})
    fund_synth = synth_res.get("agent_outputs", {}).get("fundamental", {}) or {}
    fund_raw   = (fund_res or {}).get("raw_fundamentals", {}) or {}
    fund_out   = fund_synth or fund_raw
    tech_out  = (tech_res or {}).get("raw_indicators", {}) or {}

    verdict = str(sig.get("action_verdict", "HOLD")).upper()
    if verdict == "SELL":
        return None                               # hard gate

    # Disqualify chronic sector-relative multi-year laggards & deep 1Y falling knives (>28% off 52W high) from Top 10 Picks
    pct52w = _safe_float(tech_out.get("pct_from_52w_high"))
    lt_verdict_check = str(sig.get("long_term_verdict") or "").upper()
    if any(k in lt_verdict_check for k in ("LAGGARD", "TURNAROUND", "AVOID", "UNDERWEIGHT")):
        return None
    if pct52w is not None and pct52w < -28.0:
        return None                               # falling knife (>28% below 52W high) is not a right-time-to-buy leader
    try:
        from tools.long_term_strategy import _get_cached_multi_year_perf
        perf = _get_cached_multi_year_perf(sym, sector=sector)
        ret_3y = perf.get("ret_3y_pct")
        alpha_3y = perf.get("alpha_3y_vs_sector_pct")
        dd_3y = perf.get("drawdown_3y_pct")
        ret_1y = perf.get("ret_1y_pct")
        alpha_1y = perf.get("alpha_1y_vs_sector_pct")
        if ret_3y is not None and ret_3y < 0.0 and (alpha_3y is None or alpha_3y < -10.0):
            return None
        if dd_3y is not None and dd_3y <= -42.0 and (ret_1y or 0.0) < 15.0 and (alpha_1y is None or alpha_1y < -10.0):
            return None
        if ret_1y is not None and ret_1y <= -20.0 and (alpha_1y is None or alpha_1y <= -20.0):
            return None
    except Exception:
        pass

    peg_raw       = _safe_float(synth_res.get("peg_ratio") or fund_out.get("peg_ratio") or fund_raw.get("peg_ratio"))
    pe_raw        = _safe_float(synth_res.get("pe_ratio")  or fund_out.get("pe_ratio") or fund_raw.get("pe_ratio"))
    de_raw        = _safe_float(synth_res.get("debt_to_equity") or fund_out.get("debt_to_equity") or fund_raw.get("debt_to_equity"))
    cr_raw        = _safe_float(synth_res.get("current_ratio")  or fund_out.get("current_ratio") or fund_raw.get("current_ratio"))
    net_cash_flag = str(synth_res.get("net_cash_status") or fund_out.get("net_cash_status") or fund_raw.get("net_cash_status") or "").lower()
    val_text      = str(synth_res.get("valuation_assessment") or fund_out.get("valuation_assessment") or fund_raw.get("valuation_assessment") or "").lower()
    lt_verdict    = str(sig.get("long_term_verdict") or "").upper()
    ud_ratio      = _safe_float(tech_out.get("up_down_vol_ratio"))
    swing_low20   = _safe_float(tech_out.get("swing_low_20"))
    last_price    = _safe_float(synth_res.get("last_price") or tech_out.get("last_price"))
    upcoming_ev   = str(sig.get("upcoming_events_note") or "").lower()

    # Forensic Due-Diligence Gate & Valuation metrics (needed prior to 52W breakout check)
    forensic = (fund_res or {}).get("forensic_analysis") or {}
    forensic_verdict = str((fund_res or {}).get("forensic_verdict") or forensic.get("verdict") or "").upper()
    if forensic_verdict in ("AVOID_OR_VALUE_TRAP", "HIGH_RISK_DISTRESSED", "AVOID_OVERVALUED"):
        return None

    fair_value = _safe_float(forensic.get("fair_value") or forensic.get("valuation_metrics", {}).get("intrinsic_fair_value"))
    mos_pct = _safe_float(forensic.get("margin_of_safety_pct") or forensic.get("valuation_metrics", {}).get("margin_of_safety_pct"))
    if mos_pct is None and fair_value is not None and last_price is not None and last_price > 0:
        mos_pct = round(((fair_value - last_price) / last_price) * 100.0, 2)

    is_overvalued = any(x in val_text for x in ("overvalued", "high premium", "premium valuation", "expensive"))
    if is_overvalued and (peg_raw is None or peg_raw >= 1.0):
        return None                               # overvalued without compelling PEG

    is_52w_breakout_leader = False
    if pct52w is not None and pct52w >= -3.0:
        if (peg_raw is not None and 0 < peg_raw <= 1.5) or (mos_pct is not None and mos_pct >= 10.0):
            is_52w_breakout_leader = True
        else:
            return None                           # expensive/non-GARP chasing near 52W high

    eff_sector = str(sector or fund_raw.get("sector") or forensic.get("sector") or "")
    is_bfsi = bool(_BFSI_RE.search(eff_sector))

    # Cycle-adjusted normalization for cyclical sectors showing extreme (>60%) trailing MoS
    cycle_adjusted = False
    if fair_value is not None and last_price is not None and last_price > 0 and mos_pct is not None:
        if _CYCLICAL_RE.search(eff_sector) and mos_pct > 60.0:
            fair_value = round(fair_value * 0.75, 2)
            mos_pct = round(((fair_value - last_price) / last_price) * 100.0, 2)
            cycle_adjusted = True

    # Forward consensus & earnings revision momentum
    fwd_eg = _safe_float(fund_out.get("forward_eps_growth_pct") or fund_raw.get("forward_eps_growth_pct"))
    fwd_pe = _safe_float(fund_out.get("forward_pe") or fund_raw.get("forward_pe"))
    rec_key = str(fund_out.get("recommendation_key") or fund_raw.get("recommendation_key") or "").lower()
    if fwd_eg is not None and fwd_eg < -15.0:
        return None                               # steep forward earnings contraction

    # Strict value-trap, cash-flow, distribution, and business-contraction gates (data-present only)
    if ud_ratio is not None and ud_ratio <= 0.65:
        return None                               # heavy institutional distribution

    cfo_ratio = _safe_float(forensic.get("cash_conversion", {}).get("cfo_to_pat_ratio"))
    if not is_bfsi and cfo_ratio is not None and cfo_ratio < 0.50:
        return None                               # paper profits / weak operating cash realization

    raw_f_score = forensic.get("piotroski_f_score")
    if isinstance(raw_f_score, dict):
        raw_f_score = raw_f_score.get("score")
    f_score = _safe_float(raw_f_score)
    if f_score is not None and f_score <= 3:
        return None                               # weak financial health / Piotroski quality fail

    eg_pct = _safe_float(fund_out.get("earnings_growth_pct") or fund_raw.get("earnings_growth_pct"))
    rg_pct = _safe_float(fund_out.get("revenue_growth_pct") or fund_raw.get("revenue_growth_pct"))
    if eg_pct is not None and eg_pct < 0 and rg_pct is not None and rg_pct < 0:
        return None                               # dual revenue & earnings contraction

    if mos_pct is not None and mos_pct > 80.0:
        if (
            (ud_ratio is not None and ud_ratio <= 0.85)
            or (not is_bfsi and cfo_ratio is not None and cfo_ratio < 0.65)
            or (eg_pct is not None and eg_pct < 0)
        ):
            return None                           # extreme (>80%) intrinsic upside with confirming trap signal

    # ── Score ─────────────────────────────────────────────────────────────────
    score = 0
    reasons = []

    # 1. PEG ratio (primary value quality signal)
    if peg_raw is not None:
        if 0 < peg_raw <= 0.8:
            score += 25; reasons.append("Exceptional PEG ≤0.8")
        elif 0 < peg_raw <= 1.0:
            score += 22; reasons.append("Excellent PEG ≤1.0")
        elif 0 < peg_raw <= 1.5:
            score += 18; reasons.append("Good PEG ≤1.5")
        elif 0 < peg_raw <= 2.0:
            score += 10; reasons.append("Acceptable PEG ≤2.0")
        elif 0 < peg_raw <= 2.5:
            score += 3
        elif peg_raw > 2.5:
            score -= 10; reasons.append(f"Pricey PEG {peg_raw:.1f}")
        elif peg_raw <= 0:
            score -= 8; reasons.append("Earnings Contraction (Negative PEG)")
    elif pe_raw is not None:
        # Fallback: use P/E heuristics when PEG unavailable
        if pe_raw <= 15:
            score += 12; reasons.append(f"Low P/E {pe_raw:.0f}x")
        elif pe_raw <= 25:
            score += 6
        elif pe_raw > 50:
            score -= 8

    # 1b. Intrinsic Fair Value & Margin of Safety (DCF / Sustainable Core Valuation)
    if cycle_adjusted:
        reasons.append("Cycle-Adjusted FV")
    if mos_pct is not None:
        if mos_pct > 80.0:
            score += 10
            reasons.append(f"High MoS (+{mos_pct:.0f}% — Verify Cycle)")
        elif mos_pct >= 25.0:
            score += 15
            reasons.append(f"Deep MoS (+{mos_pct:.0f}% Intrinsic Discount)")
        elif mos_pct >= 15.0:
            score += 12
            reasons.append(f"Strong MoS (+{mos_pct:.0f}% Discount)")
        elif mos_pct >= 5.0:
            score += 7
            reasons.append(f"Undervalued Entry (+{mos_pct:.0f}% MoS)")
        elif mos_pct <= -20.0:
            score -= 12
            reasons.append(f"Stretched vs Intrinsic ({mos_pct:.0f}% Premium)")
        elif mos_pct <= -10.0:
            score -= 6

    # 2. Balance sheet / BFSI capital quality
    if is_bfsi:
        # Banks/NBFCs carry deposits/borrowings as operating funding; score ROA, ROE, and P/B efficiency (+15 pts max)
        roa_raw = _safe_float(fund_out.get("roa_pct") or fund_raw.get("roa_pct"))
        roe_raw = _safe_float(fund_out.get("roe_pct") or fund_raw.get("roe_pct"))
        pb_raw = _safe_float(fund_out.get("pb_ratio") or fund_raw.get("pb_ratio"))
        bfsi_pts = 0
        if roa_raw is not None:
            if roa_raw >= 1.5:
                bfsi_pts += 7; reasons.append(f"Strong BFSI ROA ({roa_raw:.1f}%)")
            elif roa_raw >= 1.0:
                bfsi_pts += 4
            elif roa_raw < 0.5:
                bfsi_pts -= 5; reasons.append(f"Weak BFSI ROA ({roa_raw:.1f}%)")
        if roe_raw is not None:
            if roe_raw >= 15.0:
                bfsi_pts += 5; reasons.append(f"High ROE ({roe_raw:.0f}%)")
            elif roe_raw >= 12.0:
                bfsi_pts += 3
            elif roe_raw < 8.0:
                bfsi_pts -= 4
        if pb_raw is not None and pb_raw > 0:
            if pb_raw <= 2.5 and (roe_raw is None or roe_raw >= 12.0):
                bfsi_pts += 3; reasons.append(f"Attractive P/B ({pb_raw:.1f}x)")
            elif pb_raw > 6.0:
                bfsi_pts -= 4
        score += max(-15, min(15, bfsi_pts))
    elif "net cash" in net_cash_flag or "positive" in net_cash_flag or "debt-free" in net_cash_flag:
        score += 15; reasons.append("Net Cash / Debt-Free")
    elif "low" in net_cash_flag or "minimal" in net_cash_flag or "virtually debt-free" in net_cash_flag:
        score += 8; reasons.append("Low Debt")
    elif "high leverage" in net_cash_flag:
        score -= 15; reasons.append("High Leverage")
    elif de_raw is not None:
        # fundamental_tools.py normalizes debtToEquity to ratio; guard against legacy cached percentage (>10)
        de_ratio = (de_raw / 100.0) if de_raw > 10.0 else de_raw
        if de_ratio <= 0.3:
            score += 12; reasons.append(f"Strong B/S (D/E {de_ratio:.2f}x)")
        elif de_ratio <= 0.8:
            score += 6
        elif de_ratio <= 1.5:
            score += 0
        elif de_ratio <= 2.0:
            score -= 5
        else:
            score -= 15; reasons.append(f"High D/E {de_ratio:.1f}x")

    # 2b. Capital Efficiency (ROCE) & Promoter Skin-in-the-Game (Indian equity alpha)
    roce_raw = _safe_float(fund_out.get("roce_pct") or fund_raw.get("roce_pct"))
    if not is_bfsi and roce_raw is not None:
        if roce_raw >= 20.0:
            score += 6; reasons.append(f"High ROCE ({roce_raw:.0f}%)")
        elif roce_raw >= 15.0:
            score += 3
        elif roce_raw < 8.0:
            score -= 4
    prom_raw = _safe_float(fund_out.get("promoter_holding_pct") or fund_raw.get("promoter_holding_pct"))
    if prom_raw is not None and prom_raw >= 50.0:
        score += 3; reasons.append(f"High Promoter Holding ({prom_raw:.0f}%)")

    # 3. Valuation label
    if any(x in val_text for x in ("undervalued", "deeply undervalued")):
        score += 12; reasons.append("Undervalued")
    elif any(x in val_text for x in ("fairly valued", "fair value", "reasonably")):
        score += 6; reasons.append("Fairly Valued")
    elif is_overvalued:
        score -= 15                               # rare — only reaches here if PEG < 1.0 overrode gate

    # 4. 52W timing window  (sweet spot: −5% to −25% below peak, or GARP/Value 52W Breakout Leader)
    if is_52w_breakout_leader:
        score += 5; reasons.append(f"52W Breakout Leader ({pct52w:.1f}% off peak)")
    elif pct52w is not None:
        if -20.0 <= pct52w <= -5.0:
            score += 15; reasons.append(f"Sweet Timing ({pct52w:.1f}% off peak)")
        elif -35.0 <= pct52w < -20.0:
            score += 8;  reasons.append(f"Moderate Dip ({pct52w:.1f}% off peak)")
        elif pct52w < -35.0:
            score -= 5                            # too far down may be a falling knife

        # Bonus: also near 20D swing low support (within 4%)
        if swing_low20 is not None and last_price is not None and last_price > 0:
            pct_from_low = (last_price - swing_low20) / swing_low20 * 100
            if 0 <= pct_from_low <= 4.0:
                score += 5; reasons.append("Near 20D Support Floor")

    # 5. Institutional volume flow
    if ud_ratio is not None:
        if ud_ratio >= 1.5:
            score += 10; reasons.append(f"Strong Accumulation ({ud_ratio:.1f}x)")
        elif ud_ratio >= 1.1:
            score += 6;  reasons.append(f"Mild Accumulation ({ud_ratio:.1f}x)")
        elif ud_ratio <= 0.6:
            score -= 10; reasons.append(f"Distribution ({ud_ratio:.1f}x)")
        elif ud_ratio <= 0.85:
            score -= 4

    # 6. Long-term moat / verdict
    if "STRONG BUY" in lt_verdict or "STRONG HOLD" in lt_verdict:
        score += 10; reasons.append("LT: STRONG BUY")
    elif any(x in lt_verdict for x in ("BUY", "ACCUMULATE")):
        score += 5;  reasons.append(f"LT: {lt_verdict.split()[0]}")
    elif "SELL" in lt_verdict:
        score -= 10

    # 7. Liquidity coverage ratio (skip for BFSI)
    if cr_raw is not None and not is_bfsi:
        if cr_raw >= 2.0:
            score += 5; reasons.append(f"Strong Liquidity (CR {cr_raw:.1f})")
        elif cr_raw >= 1.5:
            score += 3
        elif cr_raw < 1.0:
            score -= 5; reasons.append(f"Weak Liquidity (CR {cr_raw:.1f})")

    # 8. Catalyst bonus (earnings, results, order, deal)
    catalyst_keywords = ("result", "earnings", "order", "deal", "contract", "export", "win", "capex", "launch")
    if any(kw in upcoming_ev for kw in catalyst_keywords):
        score += 3; reasons.append("Near Catalyst")

    # 9. Forensic Quality, Piotroski F-Score & Cash Conversion Bonus
    distortion = _safe_float(forensic.get("earnings_quality", {}).get("distortion_pct"))
    if forensic_verdict in ("STRONG_BUY", "BUY"):
        score += 10
        reasons.append("Audited Clean Earnings")
    if f_score is not None and f_score >= 7:
        score += 6
        reasons.append(f"Strong Piotroski ({int(f_score)}/9)")
    if cfo_ratio is not None and cfo_ratio >= 0.85:
        score += 6
        reasons.append(f"High Cash Realization ({cfo_ratio*100:.0f}% CFO/PAT)")
    elif cfo_ratio is not None and cfo_ratio < 0.50:
        score -= 8
        reasons.append("Paper Profit / Weak Cash Flow")

    # 10. Forward Consensus & Revision Momentum
    if fwd_eg is not None:
        if fwd_eg >= 15.0:
            score += 8
            reasons.append(f"Forward EPS +{fwd_eg:.0f}%")
        elif fwd_eg >= 8.0:
            score += 4
        elif fwd_eg < 0:
            score -= 6
            reasons.append("Forward EPS Contraction")
    if fwd_pe is not None and pe_raw is not None and fwd_pe > 0 and pe_raw > 0 and fwd_pe < pe_raw * 0.85:
        score += 4
        reasons.append("Forward P/E Compression")
    if rec_key in ("sell", "underperform"):
        score -= 8
        reasons.append("Consensus Underperform")

    # Build timing reason tag (most informative single reason)
    timing_reason = _pick_primary_reason(reasons, pct52w, ud_ratio, val_text, swing_low20, last_price)

    return {
        "sym":          sym,
        "score":        score,
        "peg":          peg_raw,
        "intrinsic_value": fair_value,
        "margin_of_safety_pct": mos_pct,
        "valuation":    _capitalise(val_text) if val_text else "N/A",
        "pct52w":       round(pct52w, 1) if pct52w is not None else None,
        "ud_ratio":     ud_ratio,
        "lt_verdict":   lt_verdict or verdict,
        "lt_target":    sig.get("long_term_target") or sig.get("when_to_sell_target") or "N/A",
        "last_price":   last_price,
        "reasons":      reasons,
        "timing_tag":   timing_reason,
        "action":       verdict,
        "forensic_badge": forensic.get("verdict_badge") or "⚪ UNAUDITED",
        "cfo_to_pat":   cfo_ratio,
        "distortion_pct": distortion,
    }


def build_fundamental_picks_section(symbols_list: list, results_dict: dict, cache_mgr: Any) -> str:
    """
    Entry point called from main.py — builds the markdown section for the
    "Top 10 Fundamental Stocks: Right Time to Buy" block of the daily report.
    """
    scored = []

    for item in symbols_list:
        sym   = item.get("symbol", "").upper()
        cname = item.get("name", "")
        sec   = item.get("sector", "")

        # Resolve synthesizer output (same cascade as Quick Picks)
        synth_res = None
        if sym in results_dict:
            synth_res = results_dict[sym]["result"]
        if not synth_res and cache_mgr:
            synth_res = cache_mgr.get_latest_agent_output(sym, "Master Prediction Synthesizer Agent", max_age_hours=168)
        if not synth_res and cache_mgr:
            synth_res = cache_mgr.get_latest_agent_output(sym, "Master Prediction Synthesizer Agent", max_age_hours=None)
        if not synth_res:
            continue

        # Resolve technical output for 52W + flow signals
        tech_res = None
        if sym in results_dict:
            tech_res = results_dict[sym]["result"].get("agent_outputs", {}).get("technical")
        if not tech_res and cache_mgr:
            tech_res = cache_mgr.get_latest_agent_output(sym, "Technical Analysis Agent", max_age_hours=168)

        # Fallback: compute 52W metrics from cached candles if not already in tech_res
        if cache_mgr:
            raw_tech = (tech_res or {}).get("raw_indicators", {})
            if raw_tech.get("pct_from_52w_high") is None:
                try:
                    c_list = cache_mgr.get_cached_candles(sym, limit_days=260)
                    if c_list:
                        h_max = max(float(c.get("HIGH_PRICE") or c.get("CLOSE_PRICE") or 0.0) for c in c_list)
                        p_now = float(c_list[-1].get("CLOSE_PRICE") or 0.0)
                        if h_max > 0 and p_now > 0:
                            if not tech_res:
                                tech_res = {"raw_indicators": {}}
                            tech_res.setdefault("raw_indicators", {})
                            tech_res["raw_indicators"]["pct_from_52w_high"] = round((p_now - h_max) / h_max * 100, 2)
                            tech_res["raw_indicators"]["high_52w"] = round(h_max, 2)
                            tech_res["raw_indicators"]["last_price"] = p_now
                except Exception:
                    pass

        # Resolve fundamental output for PEG, P/E, Solvency
        fund_res = None
        if sym in results_dict:
            fund_res = results_dict[sym]["result"].get("agent_outputs", {}).get("fundamental")
        if not fund_res and cache_mgr:
            fund_res = cache_mgr.get_latest_agent_output(sym, "Fundamental Analyst Agent", max_age_hours=168)
        if not fund_res and cache_mgr:
            fund_res = cache_mgr.get_latest_agent_output(sym, "Fundamental Analyst Agent", max_age_hours=None)

        pick = score_fundamental_pick(sym, synth_res, tech_res, fund_res=fund_res, sector=sec)
        if pick is None or (pick.get("score") or 0) < 35:
            continue

        pick["cname"] = cname
        pick["sec"]   = sec
        scored.append(pick)

    if not scored:
        return (
            "\n## 🏛️ Top 10 Fundamental Picks — Right Time to Buy\n"
            "> No qualifying fundamentally-sound stocks found in the current universe.\n\n---\n"
        )

    # Apply sector-relative percentile ranking, sort by score descending, cap at 10
    scored = apply_sector_relative_ranking(scored)
    scored.sort(key=lambda x: x["score"], reverse=True)
    top10 = scored[:10]

    lines = []
    lines.append("\n## 🏛️ Top 10 Fundamental Picks — Right Time to Buy")
    lines.append("> **For long-term wealth** — Fundamentally sound stocks at the right valuation & technical entry point.")
    lines.append("> Scored across 8 dimensions: PEG, Balance Sheet, Valuation, 52W Timing, Institutional Flow, LT Moat, Liquidity, Catalysts.\n")
    lines.append("| # | Symbol | Company | Sector | LTP | PEG | Intrinsic Value | Valuation | % from 52W High | Inst. Flow | LT Rating | LT Target | Why Now | Action |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")

    for i, p in enumerate(top10, 1):
        peg_disp   = f"{p['peg']:.2f}x" if p['peg'] is not None else "N/A"
        pct52_disp = f"{p['pct52w']:.1f}%" if p['pct52w'] is not None else "N/A"
        ud_disp    = _ud_label(p['ud_ratio'])
        ltp_disp   = f"Rs. {p['last_price']:.0f}" if p['last_price'] else "N/A"
        if p.get("intrinsic_value") is not None:
            iv_val = p['intrinsic_value']
            mos_val = p.get('margin_of_safety_pct')
            mos_str = f" ({'+' if mos_val > 0 else ''}{mos_val:.0f}%)" if mos_val is not None else ""
            iv_disp = f"Rs. {iv_val:.0f}{mos_str}"
        else:
            iv_disp = "N/A"
        lines.append(
            f"| {i} | **{p['sym']}** | {p['cname']} | {p['sec']} "
            f"| {ltp_disp} | {peg_disp} | {iv_disp} | {p['valuation']} "
            f"| {pct52_disp} | {ud_disp} | {p['lt_verdict']} "
            f"| {p['lt_target']} | {p['timing_tag']} | {p['action']} |"
        )

    lines.append("")
    lines.append("> [!TIP]")
    lines.append("> **How to use**: These are long-term compounders. Accumulate in tranches over 2–4 weeks.")
    lines.append("> Stocks scored highest on value *and* technical timing — the rare convergence of quality + right price.\n")
    lines.append("---\n")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_float(val) -> float | None:
    if val is None:
        return None
    try:
        f = float(str(val).replace(",", "").strip())
        return f if f == f else None   # NaN check
    except (ValueError, TypeError):
        return None


def _capitalise(text: str) -> str:
    if not text:
        return text
    return text.strip().capitalize()


def _ud_label(ud: float | None) -> str:
    if ud is None:
        return "N/A"
    if ud >= 1.5:
        return f"Strong Accum. ({ud:.1f}x)"
    if ud >= 1.1:
        return f"Mild Accum. ({ud:.1f}x)"
    if ud <= 0.6:
        return f"Distribution ({ud:.1f}x)"
    if ud <= 0.85:
        return f"Mild Dist. ({ud:.1f}x)"
    return f"Neutral ({ud:.1f}x)"


def _pick_primary_reason(reasons, pct52w, ud_ratio, val_text, swing_low20, last_price) -> str:
    """Return the single most investor-relevant timing tag for the 'Why Now' column."""
    # Prioritise near support
    if swing_low20 is not None and last_price is not None and last_price > 0:
        pct_from_low = (last_price - swing_low20) / swing_low20 * 100
        if 0 <= pct_from_low <= 4.0:
            return "Near Support Floor"
    if pct52w is not None and -20.0 <= pct52w <= -5.0:
        return f"Attractive Dip ({pct52w:.1f}%)"
    if ud_ratio is not None and ud_ratio >= 1.25:
        return "Inst. Accumulation"
    if any(x in val_text for x in ("undervalued", "deeply")):
        return "Undervalued Entry"
    if pct52w is not None and pct52w < -20.0:
        return f"Deep Correction ({pct52w:.1f}%)"
    if reasons:
        return reasons[0]
    return "Multi-Factor Entry"


def apply_sector_relative_ranking(picks: list[dict]) -> list[dict]:
    """
    Compute cross-sectional sector-relative percentile rank for each pick and apply
    top-quartile / bottom-quartile score adjustments.
    """
    n_all = len(picks)
    if n_all == 0:
        return picks

    groups: dict[str, list[dict]] = {}
    for p in picks:
        sec_key = str(p.get("sector") or p.get("sec") or "").strip().lower()
        groups.setdefault(sec_key, []).append(p)

    all_scores = [float(p.get("score") or 0.0) for p in picks]

    for p in picks:
        sec_key = str(p.get("sector") or p.get("sec") or "").strip().lower()
        peer_list = groups.get(sec_key, [])
        ref_scores = [float(x.get("score") or 0.0) for x in peer_list] if len(peer_list) >= 3 else all_scores
        s_val = float(p.get("score") or 0.0)
        if len(ref_scores) <= 1:
            pct = 100.0
        else:
            below_or_eq = sum(1 for x in ref_scores if x <= s_val)
            pct = (below_or_eq / len(ref_scores)) * 100.0

        p["sector_rank_pct"] = round(pct, 1)
        if n_all >= 4:
            reasons = p.setdefault("reasons", [])
            if pct >= 75.0:
                p["score"] = int(p.get("score") or 0) + 8
                if "Top-Quartile Sector Leader" not in reasons:
                    reasons.append("Top-Quartile Sector Leader")
            elif pct >= 50.0:
                p["score"] = int(p.get("score") or 0) + 4
            elif pct < 25.0:
                p["score"] = int(p.get("score") or 0) - 4

    return picks


def run_fundamental_picks_backtest(
    cache_mgr: Any,
    symbols_list: list,
    lookback_days: int = 180,
    forward_days: int = 60,
) -> dict:
    """
    Walk-forward historical validation over cached daily candles.
    Evaluates symbols meeting the technical entry criteria (pct52w in [-28, -3] and ud_ratio >= 1.0)
    at `forward_days` ago and measures realized return to latest close.
    """
    if cache_mgr is None or not callable(getattr(cache_mgr, "get_cached_candles", None)):
        return {"samples": 0, "hit_rate_pct": None, "avg_return_pct": None, "forward_days": forward_days}

    returns: list[float] = []
    for item in (symbols_list or [])[:60]:
        sym = str(item.get("symbol") or "").upper().strip()
        if not sym:
            continue
        try:
            candles = cache_mgr.get_cached_candles(sym, limit_days=lookback_days + forward_days + 20)
        except Exception:
            candles = None
        if not candles or len(candles) < forward_days + 40:
            continue

        idx = len(candles) - 1 - forward_days
        hist_slice = candles[: idx + 1]
        entry_close = _safe_float(hist_slice[-1].get("CLOSE_PRICE"))
        exit_close = _safe_float(candles[-1].get("CLOSE_PRICE"))
        if not entry_close or entry_close <= 0 or not exit_close or exit_close <= 0:
            continue

        highs = [_safe_float(c.get("HIGH_PRICE")) or _safe_float(c.get("CLOSE_PRICE")) or 0.0 for c in hist_slice]
        high_52w = max(highs) if highs else 0.0
        if high_52w <= 0:
            continue
        pct52w = ((entry_close - high_52w) / high_52w) * 100.0
        if not (-28.0 <= pct52w <= -3.0):
            continue

        # 20-day up/down volume ratio up to idx
        recent = hist_slice[-21:]
        up_vol = 0.0
        down_vol = 0.0
        for i in range(1, len(recent)):
            prev_c = _safe_float(recent[i - 1].get("CLOSE_PRICE")) or 0.0
            cur_c = _safe_float(recent[i].get("CLOSE_PRICE")) or 0.0
            vol = _safe_float(recent[i].get("TOTTRDQTY") or recent[i].get("VOLUME")) or 0.0
            if cur_c >= prev_c:
                up_vol += vol
            else:
                down_vol += vol
        if down_vol <= 0:
            ud_ratio = 1.5 if up_vol > 0 else 1.0
        else:
            ud_ratio = up_vol / down_vol

        if ud_ratio >= 1.0:
            fwd_ret = ((exit_close - entry_close) / entry_close) * 100.0
            returns.append(fwd_ret)

    n = len(returns)
    if n == 0:
        return {"samples": 0, "hit_rate_pct": None, "avg_return_pct": None, "forward_days": forward_days}

    wins = sum(1 for r in returns if r > 0)
    mean_ret = sum(returns) / n
    return {
        "samples": n,
        "hit_rate_pct": round((wins / n) * 100.0, 1),
        "avg_return_pct": round(mean_ret, 2),
        "forward_days": forward_days,
    }
