import logging
import os
import tempfile
import unittest
from datetime import datetime, timedelta

from storage.cache_manager import CacheManager
from tools.logging_utils import RotatingStreamProxy, setup_rotating_logger


class TestOpsHygiene(unittest.TestCase):
    def test_setup_rotating_logger_creates_and_rotates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = os.path.join(tmpdir, "logs", "stox_test.log")
            logger_name = f"test.ops_hygiene.{id(self)}"
            logger = setup_rotating_logger(
                logger_name,
                log_path,
                max_bytes=256,
                backup_count=2,
                level=logging.INFO,
            )
            try:
                # Calling again with same name/path should be idempotent (no duplicate handlers)
                logger_again = setup_rotating_logger(
                    logger_name,
                    log_path,
                    max_bytes=256,
                    backup_count=2,
                    level=logging.INFO,
                )
                self.assertIs(logger, logger_again)
                self.assertEqual(len(logger.handlers), 1)

                for i in range(30):
                    logger.info("log-entry-%02d %s", i, "x" * 40)

                self.assertTrue(os.path.exists(log_path))
                self.assertTrue(os.path.exists(f"{log_path}.1"))
                self.assertLessEqual(os.path.getsize(log_path), 512)
            finally:
                for h in list(logger.handlers):
                    h.close()
                    logger.removeHandler(h)

    def test_rotating_stream_proxy_writes_and_rotates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = os.path.join(tmpdir, "stream.log")
            proxy = RotatingStreamProxy(log_path, max_bytes=200, backup_count=2)
            try:
                for i in range(25):
                    proxy.write(f"line-{i:02d} {'y' * 30}\n")
                proxy.flush()
                self.assertTrue(os.path.exists(log_path))
                self.assertTrue(os.path.exists(f"{log_path}.1"))
                self.assertFalse(proxy.isatty())
            finally:
                proxy.close()

    def test_prune_expired_and_vacuum_prunes_old_rows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_cache.db")
            cache = CacheManager(db_path=db_path)

            old_dt = datetime.now() - timedelta(days=60)
            new_dt = datetime.now() - timedelta(days=1)
            old_iso = old_dt.isoformat()
            new_iso = new_dt.isoformat()
            old_date = old_dt.strftime("%Y-%m-%d")
            new_date = new_dt.strftime("%Y-%m-%d")

            with cache._get_connection() as conn:
                # agent_runs_cache: 1 old + 1 new for same (symbol, agent_name) -> old pruned, new kept
                conn.execute(
                    "INSERT INTO agent_runs_cache (run_id, symbol, timestamp, agent_name, output_data) VALUES (?, ?, ?, ?, ?)",
                    ("run_old", "RELIANCE", old_iso, "Tech", "{}"),
                )
                conn.execute(
                    "INSERT INTO agent_runs_cache (run_id, symbol, timestamp, agent_name, output_data) VALUES (?, ?, ?, ?, ?)",
                    ("run_new", "RELIANCE", new_iso, "Tech", "{}"),
                )
                # news_cache: 1 old + 1 new
                conn.execute(
                    "INSERT INTO news_cache (symbol, url, title, snippet, source, fetch_date, sentiment_score, sentiment_label) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("RELIANCE", "https://example.com/old", "Old", "s", "src", old_date, 0.1, "neutral"),
                )
                conn.execute(
                    "INSERT INTO news_cache (symbol, url, title, snippet, source, fetch_date, sentiment_score, sentiment_label) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("RELIANCE", "https://example.com/new", "New", "s", "src", new_date, 0.5, "positive"),
                )
                # macro_cache: 1 old + 1 new for same indicator
                conn.execute(
                    "INSERT INTO macro_cache (indicator_name, fetch_date, value, unit, summary) VALUES (?, ?, ?, ?, ?)",
                    ("NIFTY50", old_iso, 22000.0, "pts", "old"),
                )
                conn.execute(
                    "INSERT INTO macro_cache (indicator_name, fetch_date, value, unit, summary) VALUES (?, ?, ?, ?, ?)",
                    ("NIFTY50", new_iso, 24000.0, "pts", "new"),
                )
                # shared_market_bulletin: 1 old + 1 new
                conn.execute(
                    "INSERT INTO shared_market_bulletin (timestamp, sentiment_label, macro_summary, raw_indicators) VALUES (?, ?, ?, ?)",
                    (old_iso, "neutral", "old", "{}"),
                )
                conn.execute(
                    "INSERT INTO shared_market_bulletin (timestamp, sentiment_label, macro_summary, raw_indicators) VALUES (?, ?, ?, ?)",
                    (new_iso, "bullish", "new", "{}"),
                )
                # intraday_candles: 1 old + 1 new
                conn.execute(
                    "INSERT INTO intraday_candles (symbol, interval, dt, open, high, low, close, volume) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("RELIANCE", "15m", f"{old_date} 10:00:00", 100.0, 101.0, 99.0, 100.5, 1000),
                )
                conn.execute(
                    "INSERT INTO intraday_candles (symbol, interval, dt, open, high, low, close, volume) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("RELIANCE", "15m", f"{new_date} 10:00:00", 102.0, 103.0, 101.0, 102.5, 2000),
                )
                # quotes: 1 old + 1 new
                conn.execute(
                    "INSERT INTO quotes (symbol, ltp, fetched_at, source) VALUES (?, ?, ?, ?)",
                    ("OLDCO", 50.0, old_iso, "test"),
                )
                conn.execute(
                    "INSERT INTO quotes (symbol, ltp, fetched_at, source) VALUES (?, ?, ?, ?)",
                    ("NEWCO", 150.0, new_iso, "test"),
                )
                # fundamentals_cache: 1 old + 1 new
                conn.execute(
                    "INSERT INTO fundamentals_cache (symbol, fetched_at, data) VALUES (?, ?, ?)",
                    ("OLDCO", old_iso, "{}"),
                )
                conn.execute(
                    "INSERT INTO fundamentals_cache (symbol, fetched_at, data) VALUES (?, ?, ?)",
                    ("NEWCO", new_iso, "{}"),
                )
                conn.commit()

            summary = cache.prune_expired_and_vacuum(max_age_days=30, vacuum=True)
            self.assertEqual(summary["agent_runs_cache"], 1)
            self.assertEqual(summary["news_cache"], 1)
            self.assertEqual(summary["macro_cache"], 1)
            self.assertEqual(summary["shared_market_bulletin"], 1)
            self.assertEqual(summary["intraday_candles"], 1)
            self.assertEqual(summary["quotes"], 1)
            self.assertEqual(summary["fundamentals_cache"], 1)
            self.assertEqual(summary["total_deleted"], 7)
            self.assertTrue(summary["vacuumed"])

            # Verify idempotency on second run
            summary_second = cache.prune_expired_and_vacuum(max_age_days=30, vacuum=True)
            self.assertEqual(summary_second["total_deleted"], 0)
            self.assertTrue(summary_second["vacuumed"])


if __name__ == "__main__":
    unittest.main()
