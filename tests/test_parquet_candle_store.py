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

            cm = CacheManager(db_path=db_path, prefer_valkey=False)
            records = [
                {"symbol": "TCS", "date": "2026-01-01", "open": 4000, "high": 4050, "low": 3990, "close": 4040, "volume": 100000, "delivery_pct": 55.5},
                {"symbol": "TCS", "date": "2026-01-02", "open": 4040, "high": 4100, "low": 4030, "close": 4090, "volume": 120000, "delivery_pct": 60.0},
                {"symbol": "INFY", "date": "2026-01-01", "open": 1800, "high": 1820, "low": 1790, "close": 1810, "volume": 200000, "delivery_pct": None},
            ]
            cm.save_historical_candles(records)

            self.assertTrue(os.path.exists(pq_path))
            bulk = cm.get_candles_bulk_ohlcv(["TCS", "INFY"], limit_days=10)
            self.assertEqual(len(bulk["TCS"]), 2)
            self.assertEqual(bulk["TCS"][0]["DATE"], "2026-01-01")
            self.assertEqual(bulk["TCS"][1]["CLOSE_PRICE"], 4090.0)
            self.assertEqual(bulk["TCS"][1]["DELIVERY_PCT"], 60.0)
            self.assertEqual(len(bulk["INFY"]), 1)
            self.assertIsNone(bulk["INFY"][0]["DELIVERY_PCT"])

            # Verify export_from_sqlite works cleanly
            pq2 = ParquetCandleStore(os.path.join(tmpdir, "exported.parquet"))
            count = pq2.export_from_sqlite(db_path)
            self.assertEqual(count, 3)
            self.assertEqual(len(pq2.get_symbol_candles("TCS", limit_days=1)), 1)
            self.assertEqual(pq2.get_symbol_candles("TCS", limit_days=1)[0]["DATE"], "2026-01-02")


if __name__ == "__main__":
    unittest.main()
