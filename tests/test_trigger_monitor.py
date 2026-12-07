import os
import tempfile
import unittest
from datetime import datetime, timedelta

from storage.cache_manager import CacheManager
from tools import events_bus
from tools.trigger_monitor import (
    check_live_quote_trigger_crosses,
    evaluate_trigger_cross,
    scan_triggered_breakouts,
)


def _make_candles(
    n: int = 35,
    base: float = 200.0,
    last_open: float = 244.0,
    last_high: float = 252.0,
    last_low: float = 243.0,
    last_close: float = 251.0,
    last_vol: int = 300_000,
    prev_close: float = 243.0,
    delivery_pct: float = 55.0,
):
    out = []
    start = datetime(2026, 10, 20)
    for i in range(n - 1):
        dt = (start + timedelta(days=i)).strftime("%Y-%m-%d")
        px = base + (i * 1.1)
        if i == n - 2:
            px = prev_close
        out.append({
            "DATE": dt,
            "OPEN_PRICE": round(px - 0.5, 2),
            "HIGH_PRICE": round(px + 1.5, 2),
            "LOW_PRICE": round(px - 1.5, 2),
            "CLOSE_PRICE": round(px, 2),
            "VOLUME": 120_000 if i % 2 == 0 else 80_000,
            "DELIVERY_PCT": 42.0,
        })
    last_dt = (start + timedelta(days=n - 1)).strftime("%Y-%m-%d")
    out.append({
        "DATE": last_dt,
        "OPEN_PRICE": last_open,
        "HIGH_PRICE": last_high,
        "LOW_PRICE": last_low,
        "CLOSE_PRICE": last_close,
        "VOLUME": last_vol,
        "DELIVERY_PCT": delivery_pct,
    })
    return out


class TestTriggerMonitor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "trig_test.db")
        self.cm = CacheManager(db_path=self.db_path, prefer_valkey=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_confirmed_daily_close_high_follow_through(self):
        # Trigger at 245.50; prior close 243.00; today closes strong near high at 251.00 on 3x volume
        candles = _make_candles(
            last_open=244.0,
            last_high=252.0,
            last_low=243.0,
            last_close=251.0,
            last_vol=300_000,
            prev_close=243.0,
            delivery_pct=56.0,
        )
        res = evaluate_trigger_cross(
            symbol="ARVIND",
            trigger_price=245.50,
            target_price=285.0,
            stop_loss=236.0,
            candles=candles,
            pattern_name="VCP Tight Coil",
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["status"], "CONFIRMED_DAILY_CLOSE")
        self.assertEqual(res["follow_through_grade"], "HIGH")
        self.assertEqual(res["action_flag"], "BUY CONFIRMED")
        self.assertGreaterEqual(res["follow_through_score"], 75)
        self.assertGreater(res["profit_potential_pct"], 10.0)
        self.assertGreater(res["rr_ratio"], 2.0)

    def test_weak_upper_wick_bull_trap_flagged_low(self):
        # Closes at 246.0 (just above 245.5 trigger) after spiking to 258.0 and selling off -> low CLV, low volume
        candles = _make_candles(
            last_open=245.0,
            last_high=258.0,
            last_low=244.0,
            last_close=246.0,
            last_vol=60_000,
            prev_close=243.0,
            delivery_pct=25.0,
        )
        res = evaluate_trigger_cross(
            symbol="TRAPCO",
            trigger_price=245.50,
            target_price=280.0,
            stop_loss=236.0,
            candles=candles,
        )
        self.assertIsNotNone(res)
        self.assertLess(res["clv_pct"], 25)
        self.assertNotEqual(res["follow_through_grade"], "HIGH")
        self.assertTrue(len(res["cautions"]) > 0)

    def test_over_extended_past_trigger_rejected_anti_chasing(self):
        candles = _make_candles(
            last_open=245.0,
            last_high=266.0,
            last_low=245.0,
            last_close=265.0,  # +8% above 245.5 -> extended
            prev_close=243.0,
        )
        res = evaluate_trigger_cross(
            symbol="LATECO",
            trigger_price=245.50,
            target_price=290.0,
            stop_loss=236.0,
            candles=candles,
        )
        self.assertIsNone(res)

    def test_intraday_live_quote_cross_and_snapshot_pickup(self):
        # Yesterday closed at 243.0 (below 245.5 trigger); saved in signal_snapshots
        candles = _make_candles(
            last_open=241.0,
            last_high=244.5,
            last_low=240.0,
            last_close=243.0,
            last_vol=150_000,
            prev_close=241.0,
        )
        records = [
            {
                "symbol": "LIVECO",
                "date": c["DATE"],
                "open": c["OPEN_PRICE"],
                "high": c["HIGH_PRICE"],
                "low": c["LOW_PRICE"],
                "close": c["CLOSE_PRICE"],
                "adj_close": c["CLOSE_PRICE"],
                "volume": c["VOLUME"],
                "dividends": 0.0,
                "splits": 0.0,
                "delivery_pct": c["DELIVERY_PCT"],
            }
            for c in candles
        ]
        self.cm.save_historical_candles(records)
        today_iso = datetime.now().strftime("%Y-%m-%d")
        self.cm.upsert_signal_snapshot({
            "symbol": "LIVECO",
            "as_of_date": today_iso,
            "price": 243.0,
            "verdict": "ACCUMULATE",
            "confidence_pct": 74,
            "long_term_verdict": "BUY",
            "chart_pattern": "Cup & Handle",
            "setup_stage": "IMMINENT_BREAKOUT",
            "breakout_trigger": 245.50,
            "target": 280.0,
            "stop": 235.0,
            "upside_pct": 14.0,
            "readiness_score": 82,
            "projection_summary": "Monitor for close above Rs. 245.50",
        })

        # Live quote crosses trigger at 248.00
        fired = check_live_quote_trigger_crosses(
            self.cm,
            [{"symbol": "LIVECO", "ltp": 248.0, "change_pct": 2.06}],
        )
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0]["status"], "INTRADAY_TRIGGER_CROSSED")
        self.assertEqual(fired[0]["symbol"], "LIVECO")
        self.assertEqual(fired[0]["current_price"], 248.0)

        recent_evs = events_bus.get_recent_events(limit=20)
        self.assertTrue(
            any(ev["type"] == "trigger_crossed" and ev["payload"].get("symbol") == "LIVECO" for ev in recent_evs)
        )

    def test_scan_triggered_breakouts_picks_up_crossed_snapshot(self):
        # Yesterday's snapshot had trigger 245.50; today's candle closed at 250.00!
        candles = _make_candles(
            last_open=244.0,
            last_high=251.0,
            last_low=243.5,
            last_close=250.0,
            last_vol=280_000,
            prev_close=243.0,
        )
        self.cm.save_historical_candles([
            {
                "symbol": "BEL",
                "date": c["DATE"],
                "open": c["OPEN_PRICE"],
                "high": c["HIGH_PRICE"],
                "low": c["LOW_PRICE"],
                "close": c["CLOSE_PRICE"],
                "adj_close": c["CLOSE_PRICE"],
                "volume": c["VOLUME"],
                "dividends": 0.0,
                "splits": 0.0,
                "delivery_pct": c["DELIVERY_PCT"],
            }
            for c in candles
        ])
        self.cm.upsert_signal_snapshot({
            "symbol": "BEL",
            "as_of_date": datetime.now().strftime("%Y-%m-%d"),
            "price": 243.0,
            "verdict": "ACCUMULATE",
            "confidence_pct": 76,
            "chart_pattern": "VCP",
            "setup_stage": "IMMINENT_BREAKOUT",
            "breakout_trigger": 245.50,
            "target": 285.0,
            "stop": 236.0,
        })

        scan = scan_triggered_breakouts(self.cm, universe="curated", publish_alerts=False)
        bel_alerts = [a for a in scan["alerts"] if a["symbol"] == "BEL"]
        self.assertEqual(len(bel_alerts), 1)
        self.assertEqual(bel_alerts[0]["status"], "CONFIRMED_DAILY_CLOSE")
        self.assertEqual(bel_alerts[0]["follow_through_grade"], "HIGH")

    def test_read_only_safety_invariant(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "tools", "trigger_monitor.py"), "r", encoding="utf-8") as f:
            src = f.read()
        for forbidden in ("place_order", "modify_order", "cancel_order", "order_margins"):
            self.assertNotIn(forbidden, src)


if __name__ == "__main__":
    unittest.main()
