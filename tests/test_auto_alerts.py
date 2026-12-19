"""Unit tests for automatic breakout, near-pivot, and invalidation alert evaluator."""

import unittest
from tools.auto_alerts import evaluate_auto_breakout_alerts


class TestAutoBreakoutAlerts(unittest.TestCase):
    def test_detects_breakout_near_pivot_and_invalidation(self):
        picks = [
            {
                "symbol": "ACUTAAS",
                "name": "Acutaas Chemicals",
                "sector": "Chemicals",
                "pattern_name": "Volatility Contraction Coil (VCP)",
                "entry_trigger": 4382.30,
                "stop_loss": 4125.30,
                "week4_target": 4809.55,
                "last_price": 4253.60,
                "risk_reward": 2.1,
            },
            {
                "symbol": "NEARCO",
                "name": "Near Pivot Ltd",
                "pattern_name": "Darvas Box",
                "entry_trigger": 1000.0,
                "stop_loss": 940.0,
                "week4_target": 1150.0,
                "last_price": 990.0,
            },
            {
                "symbol": "FAILCO",
                "name": "Failed Setup Ltd",
                "pattern_name": "Double Bottom",
                "entry_trigger": 500.0,
                "stop_loss": 470.0,
                "week4_target": 580.0,
                "last_price": 480.0,
            },
            {
                "symbol": "WAITCO",
                "name": "Still Coiling Ltd",
                "pattern_name": "VCP",
                "entry_trigger": 200.0,
                "stop_loss": 180.0,
                "last_price": 190.0,  # 5% below pivot -> no alert yet
            },
        ]
        quotes = {
            "ACUTAAS": {"price": 4395.00},  # crossed above 4382.30 -> BREAKOUT_TRIGGERED
            "NEARCO": {"price": 990.00},    # 1.0% below 1000 -> NEAR_PIVOT
            "FAILCO": {"price": 468.00},    # below 470 SL -> INVALIDATED
            "WAITCO": {"price": 190.00},    # 5% below -> silent
        }

        res = evaluate_auto_breakout_alerts(picks, quotes, near_pivot_pct=1.5)
        self.assertEqual(res["total"], 3)
        self.assertEqual(res["triggered_count"], 1)
        self.assertEqual(res["near_pivot_count"], 1)
        self.assertEqual(res["invalidated_count"], 1)

        events = {a["symbol"]: a["event"] for a in res["alerts"]}
        self.assertEqual(events["ACUTAAS"], "BREAKOUT_TRIGGERED")
        self.assertEqual(events["NEARCO"], "NEAR_PIVOT")
        self.assertEqual(events["FAILCO"], "INVALIDATED")
        self.assertNotIn("WAITCO", events)
        # Triggered breakouts must be sorted first
        self.assertEqual(res["alerts"][0]["symbol"], "ACUTAAS")


if __name__ == "__main__":
    unittest.main()
