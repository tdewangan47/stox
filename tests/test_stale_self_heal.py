import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock, patch

from tools.scheduler import Scheduler

IST = timezone(timedelta(hours=5, minutes=30))


class TestStaleSelfHealing(unittest.TestCase):
    def _make_scheduler(self, symbols, bulk_outputs, candle_dates):
        cache = MagicMock()
        cache.get_latest_agent_outputs_bulk.return_value = bulk_outputs
        sched = Scheduler(
            cache_manager=cache,
            symbols_loader=lambda: symbols,
            workflow_getter=lambda: MagicMock(),
        )
        sched._get_candle_latest_dates = MagicMock(return_value=candle_dates)
        return sched

    def test_aware_ist_datetime_and_candle_staleness_detected(self):
        now_ist = datetime(2026, 12, 20, 23, 0, 0, tzinfo=IST)
        symbols = [
            {"symbol": "FRESH_SYM", "name": "Fresh Co"},
            {"symbol": "STALE_CANDLE", "name": "Stale Candle Co"},
            {"symbol": "STALE_ANALYSIS", "name": "Stale Analysis Co"},
            {"symbol": "MISSING_CANDLE", "name": "Missing Candle Co"},
        ]
        bulk_outputs = {
            "FRESH_SYM": {"Master Prediction Synthesizer Agent": {"timestamp": "2026-12-20T18:00:00"}},
            "STALE_CANDLE": {"Master Prediction Synthesizer Agent": {"timestamp": "2026-12-20T18:00:00"}},
            "STALE_ANALYSIS": {"Master Prediction Synthesizer Agent": {"timestamp": "2026-12-10T18:00:00"}},
            "MISSING_CANDLE": {"Master Prediction Synthesizer Agent": {"timestamp": "2026-12-20T18:00:00"}},
        }
        candle_dates = {
            "FRESH_SYM": "2026-12-18",
            "STALE_CANDLE": "2026-12-10",
            "STALE_ANALYSIS": "2026-12-18",
        }
        sched = self._make_scheduler(symbols, bulk_outputs, candle_dates)
        stale = sched.find_stale_symbols(now_ist)
        stale_syms = {s["symbol"] for s in stale}

        self.assertNotIn("FRESH_SYM", stale_syms)
        self.assertIn("STALE_CANDLE", stale_syms)
        self.assertIn("STALE_ANALYSIS", stale_syms)
        self.assertIn("MISSING_CANDLE", stale_syms)


if __name__ == "__main__":
    unittest.main()
