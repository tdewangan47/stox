"""
Regression tests verifying all Stock Analyst Competitive Audit fixes:
- P0-1: Overvaluation gate active & sector-relative P/E labels
- P0-2: Resistance-aware Risk-Reward & computed Bollinger R:R
- P0-3: Normalized debtToEquity ratio (no unit misclassification)
- P0-4: SMA_200 returns None when < 200 bars (no fake 200-DMA on IPOs)
- P1-5: Fundamental weight raised to 2.0 in synthesizer
- P1-7: BFSI-specific quality scoring (ROA, ROE, P/B) in fundamental_picks
- P1-8: Forward EPS growth preferred for PEG
- P1-9: 1Y Max Drawdown, Beta vs Nifty, Sharpe, and Sortino in RiskManagementEngine
"""

import unittest
from unittest.mock import patch, MagicMock
import numpy as np
import pandas as pd

from tools.tech_tools import TechnicalAnalysisEngine
from tools.risk_tools import RiskManagementEngine, compute_position_sizing
from tools.fundamental_tools import FundamentalAnalysisEngine
from tools.fundamental_picks import score_fundamental_pick
from agents.synthesizer_agent import EVIDENCE_WEIGHTS
from ml.labeling import DEFAULT_UPPER_ATR_MULT, DEFAULT_LOWER_ATR_MULT


def _make_ohlcv(n: int, start_price: float = 100.0, drift: float = 0.001, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end="2026-12-18", periods=n)
    rets = rng.normal(drift, 0.015, size=n)
    closes = start_price * np.cumprod(1.0 + rets)
    highs = closes * (1.0 + rng.uniform(0.002, 0.015, size=n))
    lows = closes * (1.0 - rng.uniform(0.002, 0.015, size=n))
    opens = closes * (1.0 + rng.uniform(-0.005, 0.005, size=n))
    vols = rng.integers(500_000, 2_000_000, size=n)
    return pd.DataFrame({
        "DATE": dates,
        "OPEN_PRICE": opens,
        "HIGH_PRICE": highs,
        "LOW_PRICE": lows,
        "CLOSE_PRICE": closes,
        "VOLUME": vols,
    })


class TestAnalystAuditFixes(unittest.TestCase):
    def test_p0_4_sma_200_is_none_for_short_history_ipo(self):
        df = _make_ohlcv(60)
        rag = MagicMock()
        rag.load_symbol_history.return_value = df
        rag.load_benchmark_history.return_value = pd.DataFrame()
        eng = TechnicalAnalysisEngine(rag_engine=rag)
        res = eng.analyze_symbol("NEWIPO")
        self.assertIsNone(res["sma_200"])
        self.assertFalse(any("200-day SMA" in s for s in res["technical_signals"]))

    def test_p0_2_bollinger_rr_is_computed_not_hardcoded(self):
        df = _make_ohlcv(100)
        # Force last close right at upper band to trigger Bollinger Upper Band Walk
        eng = TechnicalAnalysisEngine(rag_engine=MagicMock())
        df_ind = eng._compute_indicators(df)
        df_ind.loc[df_ind.index[-1], "CLOSE_PRICE"] = df_ind.loc[df_ind.index[-1], "BB_UPPER"] * 1.005
        df_ind.loc[df_ind.index[-1], "BB_PCT_B"] = 1.02
        df_ind.loc[df_ind.index[-1], "BB_WIDTH"] = 0.25  # not a squeeze
        with patch.object(eng.pattern_engine, "scan_all_patterns", return_value=[]):
            patterns = eng.detect_chart_patterns(df_ind)
        walk = [p for p in patterns if p["name"] == "Bollinger Upper Band Walk"]
        self.assertEqual(len(walk), 1)
        p = walk[0]
        expected_rr = round((p["target_price"] - p["entry_trigger"]) / (p["entry_trigger"] - p["stop_loss"]), 2)
        self.assertEqual(p["risk_reward_ratio"], expected_rr)

    def test_p0_2_and_p1_9_risk_engine_resistance_target_1y_mdd_and_beta(self):
        df = _make_ohlcv(400, start_price=100.0, drift=0.001, seed=7)
        # Inject a huge drawdown 350 bars ago (outside 1Y window) to verify 1Y slice
        df.loc[df.index[10], "CLOSE_PRICE"] = 500.0
        df.loc[df.index[11], "CLOSE_PRICE"] = 100.0
        # Cap 60D overhead resistance at just 3% above last close so target is resistance-anchored
        last_close = float(df["CLOSE_PRICE"].iloc[-1])
        df.loc[df.index[-60:], "HIGH_PRICE"] = np.minimum(df.loc[df.index[-60:], "HIGH_PRICE"], last_close * 1.025)
        df.loc[df.index[-10], "HIGH_PRICE"] = last_close * 1.03

        bench = _make_ohlcv(400, start_price=20000.0, drift=0.0005, seed=7)
        rag = MagicMock()
        rag.load_symbol_history.return_value = df
        rag.load_benchmark_history.return_value = bench

        risk = RiskManagementEngine(rag_engine=rag).evaluate_risk("TESTSYM")
        # 1Y max drawdown must NOT reflect the 80% crash from 350 bars ago
        self.assertLess(risk["max_drawdown_pct"], 50.0)
        self.assertIsNotNone(risk["beta_vs_nifty"])
        self.assertIsNotNone(risk["sharpe_ratio"])
        self.assertIsNotNone(risk["sortino_ratio"])
        # Target must be anchored to overhead resistance, not mechanically forced to >= 1:2.0
        rr_num = float(risk["risk_reward_ratio"].split(":")[1])
        self.assertLess(rr_num, 2.0)

    def test_p0_1_p0_3_p1_8_fundamental_tools_normalization_and_sector_pe(self):
        fake_info = {
            "sector": "Financial Services",
            "trailingPE": 35.0,          # > 28.0 for Financial Services -> Overvalued / High Premium
            "marketCap": 100_000_000_000,
            "earningsGrowth": 0.90,      # noisy 90% single-quarter jump
            "trailingEps": 10.0,
            "forwardEps": 11.5,          # 15% forward EPS growth -> PEG = 35 / 15 = 2.33
            "debtToEquity": 4.0,         # 4% -> 0.04x ratio
        }
        fake_ticker = MagicMock()
        fake_ticker.info = fake_info
        with patch("yfinance.Ticker", return_value=fake_ticker):
            eng = FundamentalAnalysisEngine(cache_manager=None)
            res = eng._fetch_live("HDFCBANK")
        self.assertIsNotNone(res)
        self.assertEqual(res["debt_to_equity"], 0.04)
        self.assertEqual(res["valuation_assessment"], "Overvalued / High Premium")
        self.assertEqual(res["peg_ratio"], 2.33)

    def test_p0_1_p0_3_p1_7_fundamental_picks_overvalued_gate_and_bfsi_scoring(self):
        base_synth = {
            "structured_signal": {"action_verdict": "BUY", "long_term_verdict": "STRONG BUY"},
            "last_price": 100.0,
        }
        tech = {"raw_indicators": {"pct_from_52w_high": -10.0, "up_down_vol_ratio": 1.3}}

        # 1. Overvalued / High Premium without PEG < 1.0 must be disqualified
        overval_fund = {
            "raw_fundamentals": {
                "pe_ratio": 60.0,
                "peg_ratio": 2.5,
                "valuation_assessment": "Overvalued / High Premium",
            }
        }
        self.assertIsNone(score_fundamental_pick("EXPENSIVE", base_synth, tech, overval_fund, sector="IT"))

        # 2. Legacy cached "High Growth / Premium Valuation" must also be disqualified
        legacy_fund = {
            "raw_fundamentals": {
                "pe_ratio": 60.0,
                "peg_ratio": 2.5,
                "valuation_assessment": "High Growth / Premium Valuation",
            }
        }
        self.assertIsNone(score_fundamental_pick("LEGACY", base_synth, tech, legacy_fund, sector="IT"))

        # 3. BFSI stock with strong ROA/ROE/P/B earns positive BFSI quality points
        bfsi_fund = {
            "raw_fundamentals": {
                "pe_ratio": 16.0,
                "peg_ratio": 1.1,
                "roa_pct": 1.9,
                "roe_pct": 17.0,
                "pb_ratio": 2.2,
                "valuation_assessment": "Fairly Valued",
            }
        }
        bfsi_pick = score_fundamental_pick("ICICIBANK", base_synth, tech, bfsi_fund, sector="Banking")
        self.assertIsNotNone(bfsi_pick)
        self.assertTrue(any("BFSI ROA" in r for r in bfsi_pick["reasons"]))

    def test_p1_5_synthesizer_fundamental_weight_increased(self):
        self.assertGreaterEqual(EVIDENCE_WEIGHTS["fundamental"], 2.0)

    def test_p1_6_ml_barrier_aligned_2_to_1_rr(self):
        self.assertAlmostEqual(DEFAULT_UPPER_ATR_MULT / DEFAULT_LOWER_ATR_MULT, 2.0, places=2)

    def test_p2_roce_promoter_holding_and_position_sizing(self):
        pos = compute_position_sizing(entry_price=500.0, stop_loss=480.0, portfolio_capital=100_000.0, risk_per_trade_pct=1.0)
        # 1% of 100k = 1000 risk; risk/share = 20 -> 50 shares capped by 20% max position (20k / 500 = 40 shares)
        self.assertEqual(pos["max_risk_amount"], 1000.0)
        self.assertEqual(pos["risk_per_share"], 20.0)
        self.assertEqual(pos["suggested_qty"], 40)
        self.assertEqual(pos["capital_allocation_pct"], 20.0)

        base_synth = {
            "structured_signal": {"action_verdict": "BUY", "long_term_verdict": "STRONG BUY"},
            "last_price": 100.0,
        }
        tech = {"raw_indicators": {"pct_from_52w_high": -10.0, "up_down_vol_ratio": 1.3}}
        fund = {
            "raw_fundamentals": {
                "pe_ratio": 18.0,
                "peg_ratio": 1.0,
                "roce_pct": 24.0,
                "promoter_holding_pct": 62.0,
                "valuation_assessment": "Fairly Valued",
            }
        }
        pick = score_fundamental_pick("QUALITYCO", base_synth, tech, fund, sector="Industrials")
        self.assertIsNotNone(pick)
        self.assertTrue(any("ROCE" in r for r in pick["reasons"]))
        self.assertTrue(any("Promoter Holding" in r for r in pick["reasons"]))


if __name__ == "__main__":
    unittest.main()
