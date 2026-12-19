import unittest
from unittest.mock import MagicMock
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.isotonic import IsotonicRegression

from agents.synthesizer_agent import _fundamental_signal, ML_BUY_GATE_THRESHOLD
from ml.labeling import label_dataset
from ml.train import predict_calibrated_proba
from tools.nse_shareholding_tools import parse_nse_shareholding_records
from tools.outcome_tracker import _compute_benchmark_alpha
from tools.xbrl_bfsi_parser import parse_bfsi_xbrl_xml


class TestAnalystReviewFixes(unittest.TestCase):
    def test_overvalued_pe_applies_penalty(self):
        fund = {
            "available": True,
            "sector": "Information Technology",
            "valuation_assessment": "Overvalued / High Premium",
            "peg_ratio": 3.0,
            "roe_pct": 12.0,
            "debt_to_equity": 0.5,
        }
        res = _fundamental_signal(fund)
        self.assertIsNotNone(res)
        val, note = res
        self.assertLess(val, 0.0)
        self.assertIn("premium P/E", note)

    def test_debt_to_equity_ratio_units(self):
        # High leverage (D/E = 2.5x) must be penalized, NOT rewarded as debt-free
        high_debt = {
            "available": True,
            "sector": "Industrials",
            "valuation_assessment": "Fairly Valued",
            "debt_to_equity": 2.5,
            "net_cash_status": "High Leverage",
        }
        val_hi, note_hi = _fundamental_signal(high_debt)
        self.assertLess(val_hi, 0.0)
        self.assertIn("high leverage", note_hi)
        self.assertNotIn("virtually debt-free", note_hi)

        # Virtually debt-free (D/E = 0.08x) should be rewarded
        low_debt = {
            "available": True,
            "sector": "Industrials",
            "valuation_assessment": "Fairly Valued",
            "debt_to_equity": 0.08,
            "net_cash_status": "Virtually Debt-Free",
        }
        val_lo, note_lo = _fundamental_signal(low_debt)
        self.assertGreater(val_lo, 0.0)
        self.assertIn("virtually debt-free", note_lo)

    def test_ml_buy_gate_tightened(self):
        self.assertGreaterEqual(ML_BUY_GATE_THRESHOLD, 65.0)

    def test_predict_calibrated_proba_platt_and_isotonic(self):
        X = pd.DataFrame({"f1": [0.1, 0.5, 0.9]})
        mock_model = MagicMock()
        mock_model.predict_proba.return_value = np.array([[0.8, 0.2], [0.5, 0.5], [0.1, 0.9]])

        # Platt scaling (LogisticRegression)
        platt = LogisticRegression()
        platt.fit(np.array([[0.2], [0.4], [0.6], [0.8]]), np.array([0, 0, 1, 1]))
        bundle_platt = {
            "feature_columns": ["f1"],
            "blend_weights": (0.5, 0.5),
            "lgb_model": mock_model,
            "hgb_model": mock_model,
            "calibrator": platt,
        }
        p_platt = predict_calibrated_proba(bundle_platt, X)
        self.assertEqual(len(p_platt), 3)
        self.assertTrue(np.all((p_platt >= 0.0) & (p_platt <= 1.0)))

        # Legacy IsotonicRegression
        iso = IsotonicRegression(out_of_bounds="clip")
        iso.fit(np.array([0.2, 0.4, 0.6, 0.8]), np.array([0, 0, 1, 1]))
        bundle_iso = {**bundle_platt, "calibrator": iso}
        p_iso = predict_calibrated_proba(bundle_iso, X)
        self.assertEqual(len(p_iso), 3)
        self.assertTrue(np.all((p_iso >= 0.0) & (p_iso <= 1.0)))

    def test_benchmark_alpha_calculation(self):
        cache = MagicMock()
        cache.get_candles.return_value = [
            {"DATE": "2026-01-01", "CLOSE_PRICE": 20000.0},
            {"DATE": "2026-01-15", "CLOSE_PRICE": 20400.0},  # +2.0% Nifty return
        ]
        rows = [
            {"verdict": "BUY", "as_of_date": "2026-01-01", "resolved_at": "2026-01-15T15:30:00+05:30", "return_pct": 5.0},
            {"verdict": "SELL", "as_of_date": "2026-01-01", "resolved_at": "2026-01-15T15:30:00+05:30", "return_pct": -1.0},
        ]
        res = _compute_benchmark_alpha(cache, rows)
        self.assertEqual(res["n_compared"], 2)
        self.assertAlmostEqual(res["avg_benchmark_return_pct"], 2.0, places=2)
        # Long: 5.0 - 2.0 = +3.0; Short: -1.0 + 2.0 = +1.0 -> avg alpha = +2.0
        self.assertAlmostEqual(res["avg_alpha_pct"], 2.0, places=2)
        self.assertEqual(res["outperformance_rate_pct"], 100.0)

    def test_cross_sectional_ml_labeling(self):
        # Two stocks over 20 sessions: AAA rallies strongly, BBB stays flat
        dates = pd.date_range("2025-01-01", periods=20, freq="B").strftime("%Y-%m-%d")
        rows = []
        for i, d in enumerate(dates):
            rows.append({"symbol": "AAA", "date": d, "open": 100.0 + i * 2.0, "high": 101.0 + i * 2.0, "low": 99.0 + i * 2.0, "close": 100.5 + i * 2.0, "atr_14": 2.0})
            rows.append({"symbol": "BBB", "date": d, "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "atr_14": 2.0})
        df = pd.DataFrame(rows)
        labeled = label_dataset(df, horizon_sessions=5, drop_unlabeled=True, excess_return_mode=True)
        aaa_labels = labeled[labeled["symbol"] == "AAA"]["label"]
        bbb_labels = labeled[labeled["symbol"] == "BBB"]["label"]
        self.assertTrue((aaa_labels == 1.0).all())
        self.assertTrue((bbb_labels == 0.0).all())
        self.assertIn("alpha_return_pct", labeled.columns)

    def test_nse_shareholding_parser(self):
        records = [
            {"date": "30-Jun-2026", "pr_and_prgrp": "50.0", "pledged_pct": "2.0", "fii_pct": "18.0", "dii_pct": "12.0", "public_val": "20.0"},
            {"date": "30-Sep-2026", "pr_and_prgrp": "50.5", "pledged_pct": "1.5", "fii_pct": "19.2", "dii_pct": "12.8", "public_val": "17.5"},
        ]
        res = parse_nse_shareholding_records(records, symbol="HDFCBANK")
        self.assertTrue(res["available"])
        self.assertEqual(res["latest_quarter"], "30-Sep-2026")
        self.assertAlmostEqual(res["fii_qoq_change_pct"], 1.2, places=2)
        self.assertAlmostEqual(res["dii_qoq_change_pct"], 0.8, places=2)
        self.assertAlmostEqual(res["institutional_qoq_change_pct"], 2.0, places=2)
        self.assertEqual(res["institutional_flow_signal"], "ACCUMULATION")

    def test_xbrl_bfsi_parser_healthy_and_stressed(self):
        xml_healthy = """
        <xbrl xmlns:in-bse-fin="http://www.bseindia.com/xbrl/fin/2020-03-31/in-bse-fin">
            <in-bse-fin:PercentageOfGrossNonPerformingAssets>1.35</in-bse-fin:PercentageOfGrossNonPerformingAssets>
            <in-bse-fin:PercentageOfNetNonPerformingAssets>0.38</in-bse-fin:PercentageOfNetNonPerformingAssets>
            <in-bse-fin:CapitalAdequacyRatio>18.4</in-bse-fin:CapitalAdequacyRatio>
            <in-bse-fin:InterestEarned>50000</in-bse-fin:InterestEarned>
            <in-bse-fin:InterestExpended>28000</in-bse-fin:InterestExpended>
            <in-bse-fin:ProvisionsOtherThanTaxAndContingencies>2500</in-bse-fin:ProvisionsOtherThanTaxAndContingencies>
            <in-bse-fin:Advances>550000</in-bse-fin:Advances>
        </xbrl>
        """
        h = parse_bfsi_xbrl_xml(xml_healthy, symbol="HDFCBANK", annualized_factor=1.0)
        self.assertTrue(h["available"])
        self.assertEqual(h["bfsi_asset_quality_rating"], "EXCELLENT")
        self.assertAlmostEqual(h["nim_pct"], 4.0, places=2)
        self.assertAlmostEqual(h["credit_cost_pct"], 0.45, places=2)
        self.assertEqual(h["red_flags"], [])

        xml_stressed = """
        <xbrl xmlns:in-bse-fin="http://www.bseindia.com/xbrl/fin/2020-03-31/in-bse-fin">
            <in-bse-fin:PercentageOfGrossNonPerformingAssets>6.80</in-bse-fin:PercentageOfGrossNonPerformingAssets>
            <in-bse-fin:PercentageOfNetNonPerformingAssets>2.40</in-bse-fin:PercentageOfNetNonPerformingAssets>
            <in-bse-fin:CapitalAdequacyRatio>10.5</in-bse-fin:CapitalAdequacyRatio>
        </xbrl>
        """
        s = parse_bfsi_xbrl_xml(xml_stressed, symbol="WEAKBANK")
        self.assertEqual(s["bfsi_asset_quality_rating"], "STRESSED")
        self.assertGreaterEqual(len(s["red_flags"]), 3)


if __name__ == "__main__":
    unittest.main()
