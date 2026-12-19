"""Unit tests for Story 1: Leak-Free Feature Store & Triple-Barrier Labeling."""

import unittest

import numpy as np
import pandas as pd

from ml.features import (
    FEATURE_COLUMNS,
    compute_market_regime,
    compute_symbol_features,
    filter_liquid_universe,
)
from ml.labeling import compute_triple_barrier_labels, label_dataset


def _make_synthetic_ohlcv(
    symbol: str = "TEST",
    n_days: int = 320,
    base_price: float = 500.0,
    daily_volume: int = 200_000,
    seed: int = 42,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2023-01-02", periods=n_days).strftime("%Y-%m-%d")
    rets = rng.normal(0.0005, 0.015, size=n_days)
    close = base_price * np.cumprod(1.0 + rets)
    open_ = close * (1.0 + rng.normal(0.0, 0.005, size=n_days))
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.002, 0.02, size=n_days))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.002, 0.02, size=n_days))
    volume = (daily_volume * rng.uniform(0.6, 1.8, size=n_days)).astype(np.int64)
    delivery_pct = rng.uniform(30.0, 75.0, size=n_days)
    return pd.DataFrame(
        {
            "symbol": symbol,
            "date": dates,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "delivery_pct": delivery_pct,
        }
    )


class TestMLFeaturesZeroLookahead(unittest.TestCase):
    def test_single_symbol_point_in_time_invariance(self):
        """Mutating or truncating future rows > t must NOT alter any feature at t."""
        df_full = _make_synthetic_ohlcv("ALPHA", n_days=320, seed=7)
        t_idx = 260

        # 1) Full dataset features
        feat_full = compute_symbol_features(df_full)

        # 2) Truncated dataset ending at t_idx
        df_trunc = df_full.iloc[: t_idx + 1].copy()
        feat_trunc = compute_symbol_features(df_trunc)

        # 3) Mutated future rows (extreme crash/spike after t_idx)
        df_mut = df_full.copy()
        df_mut.loc[t_idx + 1 :, ["open", "high", "low", "close"]] *= 5.0
        df_mut.loc[t_idx + 1 :, "volume"] *= 20
        df_mut.loc[t_idx + 1 :, "delivery_pct"] = 99.0
        feat_mut = compute_symbol_features(df_mut)

        for col in FEATURE_COLUMNS + ["atr_14"]:
            v_full = feat_full.loc[t_idx, col]
            v_trunc = feat_trunc.loc[t_idx, col]
            v_mut = feat_mut.loc[t_idx, col]

            if pd.isna(v_full):
                self.assertTrue(pd.isna(v_trunc), f"{col} mismatch on truncation")
                self.assertTrue(pd.isna(v_mut), f"{col} mismatch on future mutation")
            else:
                self.assertAlmostEqual(
                    v_full, v_trunc, places=12, msg=f"Lookahead leak in {col} (truncation)"
                )
                self.assertAlmostEqual(
                    v_full, v_mut, places=12, msg=f"Lookahead leak in {col} (future mutation)"
                )

    def test_market_regime_zero_lookahead(self):
        """Market breadth & median returns at date t must not change when future rows change."""
        df1 = _make_synthetic_ohlcv("SYM1", n_days=150, seed=1)
        df2 = _make_synthetic_ohlcv("SYM2", n_days=150, seed=2)
        df3 = _make_synthetic_ohlcv("SYM3", n_days=150, seed=3)
        panel = pd.concat([df1, df2, df3], ignore_index=True)

        cutoff_date = df1["date"].iloc[100]
        mr_full = compute_market_regime(panel)

        panel_trunc = panel[panel["date"] <= cutoff_date].copy()
        mr_trunc = compute_market_regime(panel_trunc)

        for col in mr_full.columns:
            v1 = mr_full.loc[cutoff_date, col]
            v2 = mr_trunc.loc[cutoff_date, col]
            self.assertAlmostEqual(v1, v2, places=12, msg=f"Market regime leak in {col}")

    def test_feature_count_and_columns(self):
        df = _make_synthetic_ohlcv("BETA", n_days=300, seed=11)
        mr = compute_market_regime(df)
        feat = compute_symbol_features(df, market_regime=mr)
        self.assertGreaterEqual(len(FEATURE_COLUMNS), 35)
        for col in FEATURE_COLUMNS:
            self.assertIn(col, feat.columns)
        # By row 280, core non-sector features should be finite
        row = feat.iloc[280]
        for col in FEATURE_COLUMNS:
            if col.startswith("sector_"):
                continue
            self.assertTrue(np.isfinite(row[col]), f"Expected finite value for {col}, got {row[col]}")


class TestTripleBarrierLabeling(unittest.TestCase):
    def _base_df(self, n: int = 30) -> pd.DataFrame:
        dates = pd.bdate_range("2024-01-01", periods=n).strftime("%Y-%m-%d")
        return pd.DataFrame(
            {
                "symbol": "TB",
                "date": dates,
                "open": np.full(n, 100.0),
                "high": np.full(n, 101.0),
                "low": np.full(n, 99.0),
                "close": np.full(n, 100.0),
                "volume": np.full(n, 100_000),
                "atr_14": np.full(n, 2.0),  # upper = entry + 6.0, lower = entry - 3.0
            }
        )

    def test_upper_barrier_hit_uses_next_day_open(self):
        df = self._base_df(25)
        # Signal at i=0 -> entry at open[1] = 102.0; upper = 108.0, lower = 99.0
        df["low"] = 99.5
        df.loc[1, "open"] = 102.0
        df.loc[3, "high"] = 108.5  # hits upper on day 3
        labeled = compute_triple_barrier_labels(df, horizon_sessions=15)
        self.assertEqual(labeled.loc[0, "label"], 1.0)
        self.assertEqual(labeled.loc[0, "barrier_hit"], 1.0)
        self.assertEqual(labeled.loc[0, "holding_days"], 3.0)
        self.assertAlmostEqual(labeled.loc[0, "return_pct"], 6.0 / 102.0, places=6)

    def test_conservative_stop_first_on_same_bar(self):
        df = self._base_df(25)
        # Signal at i=0 -> entry = 100.0; upper = 106.0, lower = 97.0
        # Bar 2 hits BOTH lower and upper -> must resolve as STOP (0.0)
        df.loc[2, "low"] = 95.0
        df.loc[2, "high"] = 107.0
        labeled = compute_triple_barrier_labels(df, horizon_sessions=15)
        self.assertEqual(labeled.loc[0, "label"], 0.0)
        self.assertEqual(labeled.loc[0, "barrier_hit"], -1.0)
        self.assertEqual(labeled.loc[0, "holding_days"], 2.0)
        self.assertAlmostEqual(labeled.loc[0, "return_pct"], -3.0 / 100.0, places=6)

    def test_vertical_barrier_time_exit(self):
        df = self._base_df(25)
        # Neither barrier hit; close at i+15 = 103.0 -> positive time exit -> label 1.0
        df.loc[15, "close"] = 103.0
        labeled = compute_triple_barrier_labels(df, horizon_sessions=15)
        self.assertEqual(labeled.loc[0, "label"], 1.0)
        self.assertEqual(labeled.loc[0, "barrier_hit"], 0.0)
        self.assertEqual(labeled.loc[0, "holding_days"], 15.0)
        self.assertAlmostEqual(labeled.loc[0, "return_pct"], 0.03, places=6)
        # Last 15 rows must be unlabeled (NaN)
        self.assertTrue(labeled["label"].iloc[-15:].isna().all())


class TestLiquidityFilter(unittest.TestCase):
    def test_filters_illiquid_penny_and_short_history(self):
        liquid = _make_synthetic_ohlcv("LIQ", n_days=300, base_price=500.0, daily_volume=200_000, seed=1)
        penny = _make_synthetic_ohlcv("PENNY", n_days=300, base_price=10.0, daily_volume=5_000_000, seed=2)
        illiquid = _make_synthetic_ohlcv("ILLIQ", n_days=300, base_price=500.0, daily_volume=1_000, seed=3)
        short = _make_synthetic_ohlcv("SHORT", n_days=100, base_price=500.0, daily_volume=500_000, seed=4)

        panel = pd.concat([liquid, penny, illiquid, short], ignore_index=True)
        filtered = filter_liquid_universe(panel)
        kept_symbols = set(filtered["symbol"].unique())
        self.assertEqual(kept_symbols, {"LIQ"})
        # First 62 rows have NaN 63D rolling turnover -> is_liquid False; later rows True
        self.assertFalse(filtered["is_liquid"].iloc[0])
        self.assertTrue(filtered["is_liquid"].iloc[-1])

    def test_label_dataset_multi_symbol(self):
        df1 = compute_symbol_features(_make_synthetic_ohlcv("A", n_days=80, seed=10))
        df2 = compute_symbol_features(_make_synthetic_ohlcv("B", n_days=80, seed=20))
        combined = pd.concat([df1, df2], ignore_index=True)
        labeled = label_dataset(combined, drop_unlabeled=True)
        self.assertGreater(len(labeled), 0)
        self.assertTrue(labeled["label"].isin([0.0, 1.0]).all())


if __name__ == "__main__":
    unittest.main()
