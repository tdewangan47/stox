"""Unit tests for Story 2: Purged Walk-Forward Training & Deterministic Model Loading."""

import unittest

import joblib
import numpy as np
import pandas as pd

from ml.features import FEATURE_COLUMNS
from ml.train import DEFAULT_MODEL_PATH, predict_calibrated_proba, purged_temporal_split


class TestPurgedTemporalSplit(unittest.TestCase):
    def test_purge_gap_prevents_overlap(self):
        dates = pd.bdate_range("2022-01-03", "2025-06-30").strftime("%Y-%m-%d")
        df = pd.DataFrame({"date": dates, "symbol": "TEST", "label": 1.0})

        train_df, val_df, test_df, info = purged_temporal_split(df, purge_days=15)

        self.assertGreater(len(train_df), 0)
        self.assertGreater(len(val_df), 0)
        self.assertGreater(len(test_df), 0)

        # Verify strict temporal ordering and >= 15 trading-day gap
        all_dates = list(dates)
        train_end_idx = all_dates.index(train_df["date"].max())
        val_start_idx = all_dates.index(val_df["date"].min())
        val_end_idx = all_dates.index(val_df["date"].max())
        test_start_idx = all_dates.index(test_df["date"].min())

        self.assertGreaterEqual(val_start_idx - train_end_idx, 16)
        self.assertGreaterEqual(test_start_idx - val_end_idx, 16)
        self.assertEqual(info["purge_trading_days"], "15")


class TestModelArtifactDeterminism(unittest.TestCase):
    def test_saved_bundle_reproduces_identical_predictions(self):
        if not DEFAULT_MODEL_PATH.exists():
            self.skipTest(f"Model artifact not found at {DEFAULT_MODEL_PATH}")

        rng = np.random.default_rng(123)
        X = pd.DataFrame(
            rng.normal(0.0, 1.0, size=(25, len(FEATURE_COLUMNS))),
            columns=FEATURE_COLUMNS,
        )

        bundle_a = joblib.load(DEFAULT_MODEL_PATH)
        bundle_b = joblib.load(DEFAULT_MODEL_PATH)

        preds_a = predict_calibrated_proba(bundle_a, X)
        preds_b = predict_calibrated_proba(bundle_b, X)

        self.assertEqual(preds_a.shape, (25,))
        self.assertTrue(np.all((preds_a >= 0.0) & (preds_a <= 1.0)))
        np.testing.assert_array_equal(preds_a, preds_b)


if __name__ == "__main__":
    unittest.main()
