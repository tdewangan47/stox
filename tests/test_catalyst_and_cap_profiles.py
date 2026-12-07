import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta

import pandas as pd

from agents.news_sentiment_agent import NewsSentimentAgent
from agents.synthesizer_agent import (
    MasterPredictionSynthesizerAgent as Synth,
    _news_signal,
    score_evidence,
)
from storage.cache_manager import CacheManager
from tools.catalyst_profiles import (
    CAP_PROFILE_WEIGHTS,
    classify_cap_profile,
    classify_sector_bucket,
    detect_catalyst_polarity,
    match_sector_catalyst,
    normalize_announced_date,
    parse_market_cap_cr,
)
from tools.catalyst_scorer import classify_catalyst_category, score_catalyst
from tools.swing_5d_engine import score_5d_setup, verify_deep_research


def _make_ohlcv_df(
    n: int = 90,
    base_price: float = 500.0,
    atr_step: float = 14.0,
    daily_vol: float = 1_500_000.0,
    breakout_last: bool = True,
    delivery_pct: float = None,
) -> pd.DataFrame:
    dates = pd.bdate_range(end="2026-12-02", periods=n).strftime("%Y-%m-%d").tolist()
    closes, opens, highs, lows, vols = [], [], [], [], []
    p = base_price
    for i in range(n):
        if i < n - 15:
            p += 1.0
            spread = atr_step
        elif i < n - 1:
            p += 0.12 if i % 2 == 0 else -0.08
            spread = atr_step * 0.50
        else:
            p = (max(closes[-20:]) * 1.01) if breakout_last else p
            spread = atr_step * 1.05

        o = p - spread * 0.2
        h = p + spread * 0.6
        l = p - spread * 0.6
        v = daily_vol * (2.5 if (breakout_last and i == n - 1) else (1.35 if i % 2 == 0 else 0.75))
        opens.append(round(o, 2))
        highs.append(round(h, 2))
        lows.append(round(l, 2))
        closes.append(round(p, 2))
        vols.append(v)

    df = pd.DataFrame({
        "DATE": dates,
        "OPEN_PRICE": opens,
        "HIGH_PRICE": highs,
        "LOW_PRICE": lows,
        "CLOSE_PRICE": closes,
        "VOLUME": vols,
    })
    if delivery_pct is not None:
        df["DELIVERY_PCT"] = [delivery_pct if i == n - 1 else 36.0 for i in range(n)]
    return df


class TestCatalystAndCapProfiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test_cat.db")
        self.cache = CacheManager(db_path=self.db_path, prefer_valkey=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_single_breaking_news_not_diluted_to_one_third(self):
        class SingleBreakingNewsEngine:
            def fetch_stock_news(self, symbol, company_name=""):
                return [{
                    "title": "Arvind launches Rs 500 Cr plotted development project in Ahmedabad",
                    "snippet": "New residential plot launch expected to boost pre-sales.",
                    "source": "NSE",
                    "sentiment_label": "Bullish",
                    "sentiment_score": 0.9,
                    "pub_date": datetime.now().isoformat(),
                }]

        out = NewsSentimentAgent(SingleBreakingNewsEngine()).run("ARVIND", "Arvind Ltd.")
        sig_val, sig_note = _news_signal(out["news_score"])
        self.assertGreaterEqual(sig_val, 0.75)
        self.assertIn("HIGH-IMPACT corporate catalyst", sig_note)

    def test_critical_negative_alert_overrides_bullish_setup(self):
        # Technically bullish setup, but single critical SEBI probe / debt default disclosure
        raw_tech = {
            "last_price": 200.0,
            "sma_50": 185.0,
            "sma_200": 170.0,
            "rsi_14": 58.0,
            "rvol": 1.6,
        }
        bull_pat = {
            "name": "Cup & Handle",
            "direction": "Bullish",
            "quality_score": 88,
            "target_price": 230.0,
            "stop_loss": 190.0,
        }
        ctx = {
            "news": {
                "bullish": 0,
                "bearish": 1,
                "total": 1,
                "clustered_count": 1,
                "weighted_score": -0.9,
                "critical_alerts": ["SEBI probe launched into accounting fraud"],
            },
            "macro": {"available": True, "score": 0.4, "label": "Bullish"},
        }
        sig = Synth.compute_quantitative_verdict("TESTMID", "Test Mid", 200.0, raw_tech, {}, [bull_pat], {}, ctx)
        self.assertEqual(sig["action_verdict"], "HOLD")
        self.assertLessEqual(sig["confidence_percentage"], 60)
        self.assertIn("CRITICAL ALERT OVERRIDE", sig["key_rationale"])

    def test_catalyst_events_wired_into_synthesizer_and_rescission_blocks_buy(self):
        today_iso = datetime.now().strftime("%Y-%m-%d")
        # 1. Tier-A plot launch catalyst for ARVIND moves marginal setup into BUY/ACCUMULATE
        scored = score_catalyst(
            title="Arvind launches Rs 500 Cr residential plotted development township",
            source="NSE",
            annual_revenue_cr=1500.0,
            sector="Real Estate & Construction",
            market_ctx={"rvol": 2.0, "delivery_pct": 58.0, "pct_change": 3.0},
        )
        self.assertEqual(scored["category"], "PRODUCT_PROJECT_LAUNCH")
        self.assertEqual(scored["tier"], "A")
        self.assertEqual(scored["polarity"], "BULLISH")

        self.cache.save_catalyst_events([{
            "event_hash": "arvind_plot_1",
            "symbol": "ARVIND",
            "company_name": "Arvind Ltd.",
            "source": "NSE",
            "announced_at": today_iso,
            "title": "Arvind launches Rs 500 Cr residential plotted development township",
            "summary": "New plot launch and land monetization initiative",
            "category": scored["category"],
            "deal_value_cr": scored["deal_value_cr"],
            "annual_revenue_cr": 1500.0,
            "total_score": scored["total_score"],
            "tier": scored["tier"],
            "score_breakdown": scored["score_breakdown"],
            "pre_breakout_match": True,
            "pre_breakout_signals": ["Silent Accumulation Footprint"],
        }])

        agent_outputs = {
            "technical": {
                "raw_indicators": {
                    "last_price": 400.0,
                    "sma_50": 390.0,
                    "sma_200": 370.0,
                    "rsi_14": 54.0,
                    "rvol": 1.6,
                    "up_down_vol_ratio": 1.45,
                    "delivery_pct": 56.0,
                },
                "detected_patterns": [],
            },
            "fundamental": {
                "raw_fundamentals": {
                    "available": True,
                    "sector": "Real Estate & Construction",
                    "market_cap": 10000.0,  # Rs 10,000 Cr -> MID_SMALL_CAP
                    "valuation_assessment": "Fairly Valued",
                },
                "upcoming_events": {},
            },
        }
        res_with_cat = Synth(cache_manager=self.cache).run("ARVIND", "Arvind Ltd.", agent_outputs, sector="Real Estate & Construction")
        sig = res_with_cat["structured_signal"]
        cat_sigs = [b for b in sig["evidence_breakdown"] if b["signal"] == "catalyst"]
        self.assertEqual(len(cat_sigs), 1)
        self.assertGreater(cat_sigs[0]["value"], 0.7)
        self.assertIn(sig["action_verdict"], ("BUY", "ACCUMULATE"))
        self.assertIn("Primary Corporate Catalysts", res_with_cat["final_report"])

        # 2. Negative catalyst ('Rescission/termination(s)') scores BEARISH and blocks BUY
        neg_cat = classify_catalyst_category("Rescission/termination(s) of supply agreement")
        self.assertEqual(neg_cat, "NEGATIVE_CATALYST")
        self.assertEqual(detect_catalyst_polarity("Rescission/termination(s) of contract"), "BEARISH")

        self.cache.save_catalyst_events([{
            "event_hash": "epack_resc_1",
            "symbol": "EPACK",
            "company_name": "EPACK Durable",
            "source": "NSE",
            "announced_at": today_iso,
            "title": "Rescission/termination(s) of major OEM contract",
            "summary": "",
            "category": "NEGATIVE_CATALYST",
            "total_score": 74.0,
            "tier": "B",
            "score_breakdown": {},
        }])
        res_neg = Synth(cache_manager=self.cache).run("EPACK", "EPACK Durable", agent_outputs)
        self.assertNotIn(res_neg["structured_signal"]["action_verdict"], ("BUY", "ACCUMULATE"))
        self.assertIn("CRITICAL ALERT OVERRIDE", res_neg["structured_signal"]["key_rationale"])

    def test_nse_date_normalization_and_legacy_truncation_repair(self):
        self.assertEqual(normalize_announced_date("30-Nov-2026 14:32:00"), "2026-11-30")
        self.assertEqual(normalize_announced_date("01-Dec-2026"), "2026-12-01")
        self.assertEqual(normalize_announced_date("20261204"), "2026-12-04")
        self.assertEqual(normalize_announced_date("30-Nov-202", fallback_ts="2026-12-01T09:15:00"), "2026-11-30")

    def test_cap_size_profiles_in_synthesizer_and_swing_5d(self):
        self.assertEqual(parse_market_cap_cr(1_500_000_000_000), 150000.0)  # raw INR -> Cr
        self.assertEqual(classify_cap_profile("RELIANCE", market_cap_cr=150000.0), "LARGE_CAP")
        self.assertEqual(classify_cap_profile("ARVIND", market_cap_cr=4500.0), "MID_SMALL_CAP")

        # Weight separation: Large Cap favors macro/fundamental/trend; Mid Cap favors catalyst/volume
        self.assertGreater(CAP_PROFILE_WEIGHTS["LARGE_CAP"]["macro"], CAP_PROFILE_WEIGHTS["MID_SMALL_CAP"]["macro"])
        self.assertGreater(CAP_PROFILE_WEIGHTS["LARGE_CAP"]["fundamental"], CAP_PROFILE_WEIGHTS["MID_SMALL_CAP"]["fundamental"])
        self.assertGreater(CAP_PROFILE_WEIGHTS["MID_SMALL_CAP"]["catalyst"], CAP_PROFILE_WEIGHTS["LARGE_CAP"]["catalyst"])
        self.assertGreater(CAP_PROFILE_WEIGHTS["MID_SMALL_CAP"]["volume"], CAP_PROFILE_WEIGHTS["LARGE_CAP"]["volume"])

        # score_evidence uses cap profile
        ev_lg = score_evidence(100.0, {"sma_50": 95, "sma_200": 90, "rsi_14": 55}, None,
                               {"macro": {"available": True, "score": 0.6, "label": "Bullish"}},
                               symbol="RELIANCE", cap_profile="LARGE_CAP")
        ev_mid = score_evidence(100.0, {"sma_50": 95, "sma_200": 90, "rsi_14": 55}, None,
                                {"macro": {"available": True, "score": 0.6, "label": "Bullish"}},
                                symbol="ARVIND", cap_profile="MID_SMALL_CAP")
        self.assertEqual(ev_lg["cap_profile"], "LARGE_CAP")
        self.assertEqual(ev_mid["cap_profile"], "MID_SMALL_CAP")
        self.assertGreater(ev_lg["score"], ev_mid["score"])

        # Swing 5D: 1.6% ATR stock passes LARGE_CAP (target +4..+7%) but fails MID_SMALL_CAP (requires >=2.2%)
        df_calm = _make_ohlcv_df(base_price=1000.0, atr_step=14.0, daily_vol=1_500_000.0, breakout_last=True)
        with tempfile.TemporaryDirectory() as td:
            surv_file = os.path.join(td, "surv.json")
            with open(surv_file, "w", encoding="utf-8") as f:
                json.dump({"asm": [], "gsm": []}, f)
            mid_reject = score_5d_setup(df_calm, "TESTMID", surveillance_path=surv_file, cap_profile="MID_SMALL_CAP")
            self.assertIsNone(mid_reject)

            lg_pass = score_5d_setup(df_calm, "RELIANCE", surveillance_path=surv_file, cap_profile="LARGE_CAP")
            self.assertIsNotNone(lg_pass)
            self.assertEqual(lg_pass["cap_profile"], "LARGE_CAP")
            self.assertGreaterEqual(lg_pass["upside_pct"], 3.8)
            self.assertLessEqual(lg_pass["upside_pct"], 7.2)

    def test_sector_specific_catalyst_rules_and_negation(self):
        self.assertEqual(classify_sector_bucket("Real Estate & Construction"), "REAL_ESTATE_LAND")
        self.assertEqual(classify_sector_bucket("Aerospace & Defence"), "CAPGOODS_DEFENCE_INFRA")
        self.assertEqual(classify_sector_bucket("Pharma & Healthcare"), "PHARMA_CHEM")
        self.assertEqual(classify_sector_bucket("IT Services"), "IT_EXPORT")
        self.assertEqual(classify_sector_bucket("Banking & Financial Services"), "BFSI")

        re_m = match_sector_catalyst("Textiles", "Company announces residential plot launch and land monetization")
        self.assertEqual(re_m["sector_bucket"], "REAL_ESTATE_LAND")
        self.assertGreaterEqual(re_m["score_bonus"], 7.0)

        cg_m = match_sector_catalyst(
            "Capital Goods",
            "Bags Rs 300 Cr railway order win",
            deal_value_cr=300.0,
            annual_revenue_cr=2000.0,
        )
        self.assertEqual(cg_m["sector_bucket"], "CAPGOODS_DEFENCE_INFRA")
        self.assertEqual(cg_m["score_bonus"], 10.0)
        self.assertEqual(cg_m["signal_multiplier"], 1.35)

        ph_m = match_sector_catalyst("Pharma & Healthcare", "Receives USFDA EIR with zero observations")
        self.assertGreaterEqual(ph_m["score_bonus"], 8.0)

        it_m = match_sector_catalyst("IT Services", "Wins $500M multi-year large deal TCV in AI transformation")
        self.assertGreaterEqual(it_m["score_bonus"], 7.0)

        bf_m = match_sector_catalyst("Banking & Financial Services", "RBI lifts curbs; strong credit growth and NIM expansion")
        self.assertEqual(detect_catalyst_polarity("RBI lifts curbs on lending"), "BULLISH")
        self.assertEqual(bf_m["score_bonus"], 7.0)

    def test_pre_announcement_accumulation_footprint_and_swing_catalyst_promotion(self):
        df_acc = _make_ohlcv_df(base_price=400.0, atr_step=14.0, daily_vol=1_500_000.0, breakout_last=True, delivery_pct=62.0)
        with tempfile.TemporaryDirectory() as td:
            surv_file = os.path.join(td, "surv.json")
            with open(surv_file, "w", encoding="utf-8") as f:
                json.dump({"asm": [], "gsm": []}, f)
            setup = score_5d_setup(df_acc, "ARVIND", surveillance_path=surv_file, cap_profile="MID_SMALL_CAP", sector="Real Estate & Construction")
        self.assertIsNotNone(setup)
        self.assertTrue(setup["accumulation_footprint"])

        # Promote a 68-score setup with Tier-A bullish catalyst in verify_deep_research
        today_iso = datetime.now().strftime("%Y-%m-%d")
        self.cache.save_catalyst_events([{
            "event_hash": "arvind_swing_cat",
            "symbol": "ARVIND",
            "source": "NSE",
            "announced_at": today_iso,
            "title": "Arvind launches Rs 500 Cr plotted development project",
            "summary": "",
            "category": "PRODUCT_PROJECT_LAUNCH",
            "total_score": 86.0,
            "tier": "A",
            "score_breakdown": {},
        }])
        setup_68 = {"symbol": "ARVIND", "sector": "Real Estate & Construction", "as_of_date": today_iso, "setup_score": 68, "rvol": 1.8}
        dr_prom = verify_deep_research("ARVIND", setup_68, self.cache, market_regime="BULLISH")
        self.assertEqual(dr_prom["verdict"], "BUY (5D SWING)")
        self.assertGreaterEqual(dr_prom["catalyst_boost"], 12)

        # Negative catalyst rejects even an 85-score setup
        self.cache.save_catalyst_events([{
            "event_hash": "bad_resc",
            "symbol": "BADCAT",
            "source": "NSE",
            "announced_at": today_iso,
            "title": "Rescission/termination(s) of major supply contract",
            "summary": "",
            "category": "NEGATIVE_CATALYST",
            "total_score": 74.0,
            "tier": "B",
            "score_breakdown": {},
        }])
        setup_85 = {"symbol": "BADCAT", "as_of_date": today_iso, "setup_score": 85, "rvol": 2.1}
        dr_rej = verify_deep_research("BADCAT", setup_85, self.cache, market_regime="BULLISH")
        self.assertEqual(dr_rej["verdict"], "REJECTED")

    def test_read_only_advisory_invariant(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for rel in (
            os.path.join("tools", "catalyst_profiles.py"),
            os.path.join("tools", "catalyst_scorer.py"),
            os.path.join("tools", "catalyst_scanner.py"),
            os.path.join("agents", "synthesizer_agent.py"),
            os.path.join("tools", "swing_5d_engine.py"),
        ):
            with open(os.path.join(root, rel), "r", encoding="utf-8") as f:
                src = f.read()
            for forbidden in ("place_order", "modify_order", "cancel_order", "order_margins"):
                self.assertNotIn(forbidden, src, f"{forbidden} found in {rel}")


if __name__ == "__main__":
    unittest.main()
