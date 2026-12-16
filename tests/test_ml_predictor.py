"""Unit tests for Story 3: Fast Deterministic Inference & Explainability Service."""

import time
import unittest

import numpy as np
import pandas as pd

from ml.predictor import MLSignalPredictor
from ml.train import DEFAULT_MODEL_PATH


def _make_ohlcv(n_days: int = 300, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-01", periods=n_days).strftime("%Y-%m-%d")
    close = 400.0 * np.cumprod(1.0 + rng.normal(0.0008, 0.015, size=n_days))
    open_ = close * (1.0 + rng.normal(0.0, 0.004, size=n_days))
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.002, 0.018, size=n_days))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.002, 0.018, size=n_days))
    volume = rng.integers(150_000, 600_000, size=n_days)
    delivery_pct = rng.uniform(35.0, 75.0, size=n_days)
    return pd.DataFrame(
        {
            "date": dates,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "delivery_pct": delivery_pct,
        }
    )


class TestMLSignalPredictor(unittest.TestCase):
    def test_missing_model_graceful_fallback(self):
        predictor = MLSignalPredictor(model_path="storage/models/does_not_exist_v999.joblib")
        self.assertFalse(predictor.is_available())
        self.assertEqual(predictor.metadata, {})
        df = _make_ohlcv(260)
        self.assertIsNone(predictor.predict_symbol(df))

    def test_short_history_returns_none(self):
        if not DEFAULT_MODEL_PATH.exists():
            self.skipTest("Model artifact not present")
        predictor = MLSignalPredictor(model_path=DEFAULT_MODEL_PATH)
        self.assertTrue(predictor.is_available())
        self.assertIsNone(predictor.predict_symbol(_make_ohlcv(30)))

    def test_deterministic_output_and_drivers(self):
        if not DEFAULT_MODEL_PATH.exists():
            self.skipTest("Model artifact not present")
        predictor = MLSignalPredictor(model_path=DEFAULT_MODEL_PATH)
        df = _make_ohlcv(300, seed=99)

        res1 = predictor.predict_symbol(df)
        res2 = predictor.predict_symbol(df)

        self.assertIsNotNone(res1)
        self.assertEqual(res1, res2)
        self.assertGreaterEqual(res1["ml_win_prob"], 0.0)
        self.assertLessEqual(res1["ml_win_prob"], 100.0)
        self.assertIn(res1["ml_tier"], ("HIGH_CONVICTION", "MODERATE", "LOW"))
        self.assertEqual(len(res1["ml_drivers"]), 3)

        for d in res1["ml_drivers"]:
            self.assertIn("feature", d)
            self.assertIn("label", d)
            self.assertIn(d["direction"], ("bullish", "bearish"))
            self.assertIsInstance(d["impact"], float)

    def test_inference_latency_under_10ms(self):
        if not DEFAULT_MODEL_PATH.exists():
            self.skipTest("Model artifact not present")
        predictor = MLSignalPredictor(model_path=DEFAULT_MODEL_PATH)
        df = _make_ohlcv(300, seed=7)

        # Warmup (loads model once)
        warm = predictor.predict_symbol(df)
        self.assertIsNotNone(warm)

        runs = 20
        t0 = time.perf_counter()
        for _ in range(runs):
            predictor.predict_symbol(df)
        avg_ms = ((time.perf_counter() - t0) / runs) * 1000.0
        self.assertLess(avg_ms, 10.0, f"Inference latency {avg_ms:.2f}ms exceeded 10ms/stock budget")


if __name__ == "__main__":
    unittest.main()
