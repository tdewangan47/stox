"""
End-to-end regression tests guaranteeing that every candle consumer reads fresh
data from ParquetCandleStore even when SQLite `historical_candles` has 0 rows.
"""

import os
import tempfile
import unittest
import warnings
from datetime import date, timedelta

from storage.cache_manager import CacheManager


def _make_candles(symbol: str, n_days: int = 65, base_price: float = 100.0, slope: float = 0.5):
    start = date(2026, 8, 1)
    rows = []
    for i in range(n_days):
        dt = (start + timedelta(days=i)).isoformat()
        close = round(base_price + i * slope, 2)
        rows.append({
            "symbol": symbol,
            "date": dt,
            "open": round(close - 0.5, 2),
            "high": round(close + 1.5, 2),
            "low": round(close - 1.5, 2),
            "close": close,
            "adj_close": close,
            "volume": 100000,
        })
    return rows


class ParquetE2EConsumerTests(unittest.TestCase):
    def test_all_candle_consumers_read_from_parquet_when_sqlite_empty(self):
        from tools.macro_tools import compute_market_breadth
        from tools.outcome_tracker import _latest_market_date
        from tools.backtest_framework import BacktestEngine
        from tools.forensic_financial_engine import ForensicFinancialEngine

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "cache.db")
            cm = CacheManager(db_path=db_path)

            # Seed 6 symbols strictly via save_historical_candles (writes Parquet only)
            syms = [f"TEST{i}" for i in range(6)]
            all_rows = []
            for idx, sym in enumerate(syms):
                all_rows.extend(_make_candles(sym, n_days=65, base_price=100.0 + idx * 10, slope=0.6))
            cm.save_historical_candles(all_rows)

            # Confirm SQLite historical_candles is genuinely empty (Parquet-only scenario)
            with cm._get_connection() as conn:
                sqlite_cnt = conn.execute("SELECT COUNT(*) FROM historical_candles").fetchone()[0]
            self.assertEqual(sqlite_cnt, 0)

            # 1. ParquetCandleStore.ready must not leak ScandirIterator
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ResourceWarning)
                self.assertTrue(cm.parquet_store.ready)
            scandir_warns = [w for w in caught if "scandir" in str(w.message).lower()]
            self.assertEqual(scandir_warns, [])

            # 2. update_delivery_data + get_cached_candles roundtrip
            last_dt = all_rows[-1]["date"]
            updated = cm.update_delivery_data([{
                "symbol": "TEST0",
                "date": last_dt,
                "delivery_qty": 62500,
                "delivery_pct": 62.5,
            }])
            self.assertEqual(updated, 1)
            candles = cm.get_cached_candles("TEST0", limit_days=5)
            self.assertEqual(len(candles), 5)
            self.assertAlmostEqual(candles[-1]["DELIVERY_PCT"], 62.5, places=2)
            self.assertEqual(candles[-1]["DELIVERY_QTY"], 62500)

            # 3. get_latest_candle_date
            self.assertEqual(cm.get_latest_candle_date("TEST0"), last_dt)

            # 4. get_candles_bulk_summary
            bulk_sum = cm.get_candles_bulk_summary(["TEST0", "TEST1"])
            self.assertIn("TEST0", bulk_sum)
            self.assertIn("TEST1", bulk_sum)
            self.assertEqual(len(bulk_sum["TEST0"]["sparkline"]), 25)

            # 5. get_candles_bulk_ohlcv
            bulk_ohlcv = cm.get_candles_bulk_ohlcv(["TEST0"], limit_days=10)
            self.assertEqual(len(bulk_ohlcv.get("TEST0", [])), 10)

            # 6. macro_tools.compute_market_breadth
            breadth = compute_market_breadth(cm)
            self.assertIsNotNone(breadth)
            self.assertEqual(breadth["stocks_evaluated_50"], 6)
            self.assertEqual(breadth["breadth_regime"], "BULLISH_BREADTH")

            # 7. outcome_tracker._latest_market_date
            self.assertEqual(_latest_market_date(cm), last_dt)

            # 8. backtest_framework.BacktestEngine.get_historical_data
            bt = BacktestEngine(db_path=db_path)
            bt_rows = bt.get_historical_data("TEST0", "2026-08-01", "2026-12-31")
            self.assertEqual(len(bt_rows), 65)

            # 9. forensic_financial_engine._get_current_price fallback
            ffe = ForensicFinancialEngine(cache_manager=cm)
            px = ffe._get_current_price("TEST0", {})
            self.assertAlmostEqual(px, candles[-1]["CLOSE_PRICE"], places=2)


if __name__ == "__main__":
    unittest.main()
