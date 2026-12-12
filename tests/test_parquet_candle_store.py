import os
import tempfile
import unittest

from storage.cache_manager import CacheManager
from storage.parquet_candle_store import ParquetCandleStore


class TestParquetCandleStore(unittest.TestCase):
    def test_upsert_and_bulk_read_parity(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_cache.db")
            pq_path = os.path.join(tmpdir, "candles.parquet")

            cm = CacheManager(db_path=db_path)
            records = [
                {"symbol": "TCS", "date": "2026-01-01", "open": 4000, "high": 4050, "low": 3990, "close": 4040, "volume": 100000, "delivery_pct": 55.5},
                {"symbol": "TCS", "date": "2026-01-02", "open": 4040, "high": 4100, "low": 4030, "close": 4090, "volume": 120000, "delivery_pct": 60.0},
                {"symbol": "INFY", "date": "2026-01-01", "open": 1800, "high": 1820, "low": 1790, "close": 1810, "volume": 200000, "delivery_pct": None},
            ]
            cm.save_historical_candles(records)

            self.assertTrue(os.path.exists(os.path.join(tmpdir, "candles", "TCS.parquet")))
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "candles", "INFY.parquet")))
            bulk = cm.get_candles_bulk_ohlcv(["TCS", "INFY"], limit_days=10)
            self.assertEqual(len(bulk["TCS"]), 2)
            self.assertEqual(bulk["TCS"][0]["DATE"], "2026-01-01")
            self.assertEqual(bulk["TCS"][1]["CLOSE_PRICE"], 4090.0)
            self.assertEqual(bulk["TCS"][1]["DELIVERY_PCT"], 60.0)
            self.assertEqual(len(bulk["INFY"]), 1)
            self.assertIsNone(bulk["INFY"][0]["DELIVERY_PCT"])

            # Verify Parquet is the sole store (cache.db historical_candles stays empty)
            self.assertEqual(len(cm.parquet_store.get_symbol_candles("TCS", limit_days=1)), 1)
            self.assertEqual(cm.parquet_store.get_symbol_candles("TCS", limit_days=1)[0]["DATE"], "2026-01-02")
            self.assertEqual(len(cm.get_cached_candles("TCS", limit_days=1)), 1)
            self.assertEqual(cm.get_cached_candles("TCS", limit_days=1)[0]["DATE"], "2026-01-02")
            with cm._get_connection() as conn:
                sqlite_count = conn.execute("SELECT COUNT(*) FROM historical_candles").fetchone()[0]
            self.assertEqual(sqlite_count, 0)


if __name__ == "__main__":
    unittest.main()
