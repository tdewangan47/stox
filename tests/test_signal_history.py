import os
import tempfile
import unittest

from storage.cache_manager import CacheManager
from tools.signal_history import build_snapshot, build_history, score_entry


def _candles(rows):
    return [{"date": d, "open": o, "high": h, "low": l, "close": c} for d, o, h, l, c in rows]


class ScoreEntryTests(unittest.TestCase):
    def _entry(self, **kw):
        base = {"as_of_date": "2026-11-02", "price": 100.0, "verdict": "BUY", "target": 110.0, "stop": 95.0}
        base.update(kw)
        return base

    def test_target_hit_is_green(self):
        c = _candles([
            ("2026-11-01", 99, 101, 98, 99),
            ("2026-11-02", 99, 101, 98, 100),
            ("2026-11-03", 100, 104, 99, 103),
            ("2026-11-04", 103, 111, 102, 108),
        ])
        e = score_entry(self._entry(), c)
        self.assertEqual(e["outcome"], "HIT_TARGET")
        self.assertEqual(e["result"], "green")
        self.assertEqual(e["outcome_date"], "2026-11-04")
        self.assertEqual(e["day_change_pct"], 1.01)

    def test_stop_wins_when_both_touch(self):
        c = _candles([
            ("2026-11-02", 99, 101, 98, 100),
            ("2026-11-03", 100, 112, 94, 100),
        ])
        e = score_entry(self._entry(), c)
        self.assertEqual(e["outcome"], "HIT_STOP")
        self.assertEqual(e["result"], "red")

    def test_sell_call_correct_when_price_falls(self):
        c = _candles([
            ("2026-11-02", 99, 101, 98, 100),
            ("2026-11-03", 99, 100, 90, 92),
        ])
        e = score_entry(self._entry(verdict="SELL", target=None, stop=None), c)
        self.assertEqual(e["result"], "green")
        self.assertEqual(e["return_since_pct"], -8.0)

    def test_no_later_candles_is_pending(self):
        c = _candles([("2026-11-02", 99, 101, 98, 100)])
        e = score_entry(self._entry(), c)
        self.assertEqual(e["result"], "pending")

    def test_hold_is_neutral(self):
        c = _candles([("2026-11-02", 99, 101, 98, 100), ("2026-11-03", 100, 103, 99, 102)])
        e = score_entry(self._entry(verdict="HOLD", target=None, stop=None), c)
        self.assertEqual(e["result"], "neutral")


class SnapshotStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cm = CacheManager(db_path=os.path.join(self.tmp.name, "snap.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_snapshot_flattens_prebreakout(self):
        synth = {
            "last_price": 100.0,
            "structured_signal": {
                "action_verdict": "BUY",
                "confidence_percentage": 70,
                "long_term_verdict": "ACCUMULATE",
                "chart_patterns": "Cup & Handle",
                "when_to_sell_target": "Rs. 108",
                "stop_loss": "Rs. 94",
                "pre_breakout_projection": {
                    "setup_stage": "IMMINENT_BREAKOUT",
                    "breakout_trigger": 101.5,
                    "week4_target": 112.0,
                    "stop_loss": 96.0,
                    "week4_upside_pct": 12.0,
                    "readiness_score": 80,
                    "projection_summary": "Close above trigger",
                },
            },
        }
        snap = build_snapshot("TEST", synth, "2026-11-02")
        self.assertEqual(snap["setup_stage"], "IMMINENT_BREAKOUT")
        self.assertEqual(snap["target"], 112.0)
        self.assertEqual(snap["stop"], 96.0)
        self.assertIsNone(build_snapshot("TEST", {"structured_signal": {}}, "2026-11-02"))

    def test_upsert_is_one_row_per_day_and_history_scores_it(self):
        from datetime import date, timedelta
        d0 = (date.today() - timedelta(days=5)).isoformat()
        d1 = (date.today() - timedelta(days=4)).isoformat()
        d2 = (date.today() - timedelta(days=3)).isoformat()
        rec = {"symbol": "TEST", "as_of_date": d0, "price": 100.0, "verdict": "BUY",
               "target": 105.0, "stop": 95.0, "setup_stage": "FORMING_PRE_BREAKOUT"}
        self.cm.upsert_signal_snapshot(rec)
        self.cm.upsert_signal_snapshot(dict(rec, verdict="ACCUMULATE"))   # same day refresh
        with self.cm._get_connection() as conn:
            for d, o, h, l, c in ((d0, 99, 101, 98, 100), (d1, 100, 103, 99, 102), (d2, 102, 106, 101, 105)):
                conn.execute(
                    "INSERT INTO historical_candles (symbol, date, open, high, low, close, adj_close, volume) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 1000)", ("TEST", d, o, h, l, c, c))
            conn.commit()

        rows = self.cm.get_signal_snapshots(symbols=["TEST"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["verdict"], "ACCUMULATE")

        data = build_history(self.cm, {"TEST": {"name": "Test Co", "sector": "IT"}}, days=30, category="pre_breakout")
        self.assertEqual(len(data["stocks"]), 1)
        entry = data["stocks"][0]["entries"][0]
        self.assertEqual(entry["outcome"], "HIT_TARGET")
        self.assertEqual(entry["result"], "green")
        self.assertEqual(data["summary"]["green"], 1)
        self.assertEqual(build_history(self.cm, {}, days=30, category="fundamental")["stocks"], [])


if __name__ == "__main__":
    unittest.main()
