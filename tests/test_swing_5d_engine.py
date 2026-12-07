import json
import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import MagicMock

import numpy as np
import pandas as pd

from tools.swing_5d_engine import (
    _score_5d_forward_outcome,
    score_5d_setup,
    verify_deep_research,
)


def _make_ohlcv_df(
    n: int = 90,
    base_price: float = 500.0,
    atr_step: float = 14.0,
    daily_vol: float = 1_500_000.0,
    breakout_last: bool = True,
) -> pd.DataFrame:
    dates = pd.bdate_range(end="2026-12-02", periods=n).strftime("%Y-%m-%d").tolist()
    closes = []
    opens = []
    highs = []
    lows = []
    vols = []

    p = base_price
    for i in range(n):
        if i < n - 15:
            p += 1.2
            spread = atr_step
        elif i < n - 1:
            # Tight contraction coil right below pivot
            p += 0.15 if i % 2 == 0 else -0.10
            spread = atr_step * 0.55
        else:
            # Breakout bar
            p = (max(closes[-20:]) * 1.01) if breakout_last else p
            spread = atr_step * 1.1

        o = p - spread * 0.2
        h = p + spread * 0.6
        l = p - spread * 0.6
        v = daily_vol * (2.5 if (breakout_last and i == n - 1) else (1.3 if i % 2 == 0 else 0.8))
        opens.append(round(o, 2))
        highs.append(round(h, 2))
        lows.append(round(l, 2))
        closes.append(round(p, 2))
        vols.append(v)

    return pd.DataFrame({
        "DATE": dates,
        "OPEN_PRICE": opens,
        "HIGH_PRICE": highs,
        "LOW_PRICE": lows,
        "CLOSE_PRICE": closes,
        "VOLUME": vols,
    })


class TestSwing5dEngine(unittest.TestCase):
    def test_hard_gates_reject_low_turnover_low_atr_and_surveillance(self):
        # 1. Low turnover (< Rs 20 Cr)
        df_low_tv = _make_ohlcv_df(daily_vol=5_000.0)  # 500 * 5000 = Rs 0.25 Cr
        self.assertIsNone(score_5d_setup(df_low_tv, "LOWTURN"))

        # 2. Low ATR% (< 2.2%)
        df_low_atr = _make_ohlcv_df(base_price=1000.0, atr_step=5.0, daily_vol=1_000_000.0)
        self.assertIsNone(score_5d_setup(df_low_atr, "CALMSTOCK"))

        # 3. Surveillance ASM/GSM rejection
        df_ok = _make_ohlcv_df(base_price=500.0, atr_step=16.0, daily_vol=1_500_000.0)
        with tempfile.TemporaryDirectory() as tmp:
            surv_file = os.path.join(tmp, "surv.json")
            with open(surv_file, "w", encoding="utf-8") as f:
                json.dump({"asm": ["TESTASM"], "gsm": []}, f)
            self.assertIsNone(score_5d_setup(df_ok, "TESTASM", surveillance_path=surv_file))

    def test_deterministic_scoring_and_trade_levels(self):
        df = _make_ohlcv_df(base_price=500.0, atr_step=18.0, daily_vol=1_500_000.0, breakout_last=True)
        with tempfile.TemporaryDirectory() as tmp:
            surv_file = os.path.join(tmp, "surv.json")
            with open(surv_file, "w", encoding="utf-8") as f:
                json.dump({"asm": [], "gsm": []}, f)
            res = score_5d_setup(df, "TESTWIN", surveillance_path=surv_file)

        self.assertIsNotNone(res)
        self.assertGreaterEqual(res["setup_score"], 65)
        self.assertGreater(res["target_price"], res["entry_price"])
        self.assertGreater(res["entry_price"], res["stop_loss"])
        self.assertGreaterEqual(res["upside_pct"], 9.5)
        self.assertLessEqual(res["upside_pct"], 15.5)
        self.assertGreaterEqual(res["rr_ratio"], 1.8)

    def test_forward_outcome_gap_down_and_conservative_same_bar_stop(self):
        # Gap down through stop fills at open
        fwd_gap = pd.DataFrame([
            {"OPEN_PRICE": 92.0, "HIGH_PRICE": 95.0, "LOW_PRICE": 91.0, "CLOSE_PRICE": 93.0},
        ])
        out_gap = _score_5d_forward_outcome(100.0, 112.0, 95.0, fwd_gap, horizon_days=5)
        self.assertEqual(out_gap["status"], "HIT_STOP")
        self.assertEqual(out_gap["exit_price"], 92.0)
        self.assertEqual(out_gap["return_pct"], -8.0)

        # Same-candle both stop and target touched -> conservatively HIT_STOP
        fwd_both = pd.DataFrame([
            {"OPEN_PRICE": 100.0, "HIGH_PRICE": 115.0, "LOW_PRICE": 94.0, "CLOSE_PRICE": 110.0},
        ])
        out_both = _score_5d_forward_outcome(100.0, 112.0, 95.0, fwd_both, horizon_days=5)
        self.assertEqual(out_both["status"], "HIT_STOP")
        self.assertEqual(out_both["exit_price"], 95.0)

        # 5-day expiry scores at day-5 close
        fwd_exp = pd.DataFrame([
            {"OPEN_PRICE": 100.0, "HIGH_PRICE": 104.0, "LOW_PRICE": 98.0, "CLOSE_PRICE": 102.0},
            {"OPEN_PRICE": 102.0, "HIGH_PRICE": 105.0, "LOW_PRICE": 99.0, "CLOSE_PRICE": 103.0},
            {"OPEN_PRICE": 103.0, "HIGH_PRICE": 106.0, "LOW_PRICE": 100.0, "CLOSE_PRICE": 104.0},
            {"OPEN_PRICE": 104.0, "HIGH_PRICE": 107.0, "LOW_PRICE": 101.0, "CLOSE_PRICE": 105.0},
            {"OPEN_PRICE": 105.0, "HIGH_PRICE": 108.0, "LOW_PRICE": 102.0, "CLOSE_PRICE": 106.5},
        ])
        out_exp = _score_5d_forward_outcome(100.0, 112.0, 95.0, fwd_exp, horizon_days=5)
        self.assertEqual(out_exp["status"], "EXPIRED")
        self.assertEqual(out_exp["exit_price"], 106.5)
        self.assertEqual(out_exp["return_pct"], 6.5)

    def test_deep_research_gate_volume_and_distress_rules(self):
        cm = MagicMock()
        cm.get_cached_event_record.return_value = None
        cm.get_cached_news.return_value = [{"sentiment_score": 0.4, "sentiment_label": "Bullish"}]
        cm.get_cached_fundamentals.return_value = {
            "fetched_at": datetime.now(),
            "data": {"available": True, "roe_pct": 18.0, "revenue_growth_pct": 20.0, "profit_margin_pct": 12.0},
        }

        # Low RVOL (< 1.2x) caps strong setup to WATCHLIST
        low_vol_setup = {"symbol": "LOWV", "as_of_date": "2026-12-02", "setup_score": 85, "rvol": 0.6}
        dr_watch = verify_deep_research("LOWV", low_vol_setup, cm, market_regime="BULLISH")
        self.assertEqual(dr_watch["verdict"], "WATCHLIST")

        # High RVOL (>= 1.2x) + clean research -> BUY (5D SWING)
        high_vol_setup = {"symbol": "HIGHV", "as_of_date": "2026-12-02", "setup_score": 85, "rvol": 2.1}
        dr_buy = verify_deep_research("HIGHV", high_vol_setup, cm, market_regime="BULLISH")
        self.assertEqual(dr_buy["verdict"], "BUY (5D SWING)")

        # Distressed fundamentals -> REJECTED
        cm.get_cached_fundamentals.return_value = {
            "fetched_at": datetime.now(),
            "data": {"available": True, "roe_pct": -25.0, "profit_margin_pct": -12.0},
        }
        dr_rej = verify_deep_research("BADCO", high_vol_setup, cm, market_regime="BULLISH")
        self.assertEqual(dr_rej["verdict"], "REJECTED")

    def test_no_forbidden_order_methods(self):
        engine_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools", "swing_5d_engine.py")
        with open(engine_path, "r", encoding="utf-8") as f:
            src = f.read()
        for forbidden in ("place_order", "modify_order", "cancel_order", "order_margins"):
            self.assertNotIn(forbidden, src)

    def test_swing_5d_sqlite_persistence_and_stale_while_revalidate(self):
        import time
        from unittest.mock import patch
        import api.services as svc
        from storage.cache_manager import CacheManager

        with tempfile.TemporaryDirectory() as tmp:
            cm = CacheManager(db_path=os.path.join(tmp, "sw_cache.db"), prefer_valkey=False)
            svc._swing_5d_scan_cache.clear()
            svc._swing_5d_bt_cache.clear()

            scan_calls = []
            bt_calls = []

            def fake_scan(cache_mgr, universe="midcap250", max_picks=5, min_score=65):
                scan_calls.append(universe)
                return {
                    "universe": universe,
                    "as_of_date": "2026-12-04",
                    "scanned_count": 100,
                    "qualified_count": 1,
                    "buy_count": 1,
                    "market_regime": "BULLISH",
                    "breadth_pct": 62.0,
                    "picks": [{"symbol": "TESTCO", "verdict": "BUY (5D SWING)"}],
                }

            def fake_bt(cache_mgr, universe="midcap250", lookback_days=180, max_picks_per_day=5, min_score=75):
                bt_calls.append(universe)
                return {"total_trades": 12, "profit_factor": 2.4}

            with patch("tools.swing_5d_engine.scan_top_5d_picks", side_effect=fake_scan), \
                 patch("tools.swing_5d_engine.backtest_swing_5d", side_effect=fake_bt), \
                 patch.object(cm, "get_global_candle_date_marker", return_value="2026-12-04"), \
                 patch.object(cm, "get_catalyst_marker", return_value="1:2026-12-04"), \
                 patch.object(cm, "get_agent_runs_marker", return_value="2026-12-04T16:00:00"):

                # 1. Cold start computes once and persists to SQLite kv_state
                r1 = svc.get_swing_5d_response(cm, universe="midcap250", max_picks=5, include_backtest=True)
                self.assertEqual(len(scan_calls), 1)
                self.assertEqual(len(bt_calls), 1)
                self.assertEqual(r1["backtest"]["total_trades"], 12)

                # 2. Simulate server restart by clearing RAM caches -> hydrates from SQLite with 0 recompute
                svc._swing_5d_scan_cache.clear()
                svc._swing_5d_bt_cache.clear()
                r2 = svc.get_swing_5d_response(cm, universe="midcap250", max_picks=5, include_backtest=True)
                self.assertEqual(len(scan_calls), 1)
                self.assertEqual(len(bt_calls), 1)
                self.assertEqual(r2["picks"][0]["symbol"], "TESTCO")
                self.assertEqual(r2["backtest"]["profit_factor"], 2.4)

            # 3. Newer candle date returns stale cached value immediately + refreshes in background
            bg_called = []
            with patch("tools.swing_5d_engine.scan_top_5d_picks", side_effect=fake_scan), \
                 patch("tools.swing_5d_engine.backtest_swing_5d", side_effect=fake_bt), \
                 patch.object(cm, "get_global_candle_date_marker", return_value="2026-12-05"), \
                 patch.object(svc, "_trigger_bg_refresh", side_effect=lambda k, fn: bg_called.append(k)):
                r3 = svc.get_swing_5d_response(cm, universe="midcap250", max_picks=5, include_backtest=True)
                self.assertEqual(r3["as_of_date"], "2026-12-04")
                self.assertIn("swing5d:scan:midcap250:5", bg_called)
                self.assertIn("swing5d:bt:midcap250:5", bg_called)


if __name__ == "__main__":
    unittest.main()
