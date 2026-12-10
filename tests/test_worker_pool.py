import os
import tempfile
import threading
import time
import unittest

from storage.cache_manager import open_db
from storage.queue_manager import ValkeyQueueManager
from tools.worker_pool import RecycledProcessPool


def _echo_pid_worker(task):
    return {"task": task, "pid": os.getpid()}


def _hang_or_echo_worker(task):
    if task == "HANG":
        time.sleep(30)
    return {"task": task, "pid": os.getpid()}


class WorkerPoolAndSQLiteTests(unittest.TestCase):
    def test_recycled_process_pool_recycles_workers(self):
        results = []
        pool = RecycledProcessPool(
            max_workers=1,
            recycle_after=2,
            task_timeout=15.0,
            worker_fn=_echo_pid_worker,
        )
        pool.run(
            ["A", "B", "C", "D"],
            on_complete=lambda task, res, elapsed: results.append(res),
        )
        self.assertEqual(len(results), 4)
        self.assertEqual([r["task"] for r in results], ["A", "B", "C", "D"])
        # Tasks 0-1 share PID 1; tasks 2-3 share PID 2 (different after recycle_after=2)
        self.assertEqual(results[0]["pid"], results[1]["pid"])
        self.assertEqual(results[2]["pid"], results[3]["pid"])
        self.assertNotEqual(results[0]["pid"], results[2]["pid"])

    def test_recycled_process_pool_kills_hung_worker_and_continues(self):
        completed = []
        timed_out = []
        errors = []
        pool = RecycledProcessPool(
            max_workers=2,
            recycle_after=5,
            task_timeout=4.0,
            worker_fn=_hang_or_echo_worker,
        )
        pool.run(
            ["FAST1", "HANG", "FAST2", "FAST3"],
            on_complete=lambda task, res, elapsed: completed.append(res["task"]),
            on_timeout=lambda task, elapsed: timed_out.append(task),
            on_error=lambda task, err, elapsed: errors.append((task, err)),
        )
        self.assertEqual(timed_out, ["HANG"])
        self.assertEqual(errors, [])
        self.assertEqual(sorted(completed), ["FAST1", "FAST2", "FAST3"])

    def test_open_db_enables_wal_mode(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_wal.db")
            with open_db(db_path) as conn:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                sync_mode = conn.execute("PRAGMA synchronous").fetchone()[0]
            self.assertEqual(str(mode).lower(), "wal")
            # synchronous=NORMAL corresponds to integer value 1 in SQLite
            self.assertEqual(int(sync_mode), 1)

    def test_queue_manager_mark_failed_sqlite(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_queue.db")
            qm = ValkeyQueueManager(db_path=db_path, prefer_valkey=False)
            qm.reset_queue([{"symbol": "TCS", "name": "TCS Ltd", "sector": "IT"}])
            task = qm.dequeue_symbol()
            self.assertIsNotNone(task)
            qm.mark_failed("TCS", task["_task_id"])
            status = qm.get_queue_status()
            self.assertEqual(status["pending"], 0)
            self.assertEqual(status["in_progress"], 0)
            self.assertEqual(status["failed"], 1)

    def test_bg_refresh_serializes_and_deduplicates_jobs(self):
        import api.services as api_services

        active = 0
        max_active = 0
        ran = []
        gate = threading.Event()
        done_all = threading.Event()
        lock = threading.Lock()

        def make_job(name, wait_gate=False):
            def _job():
                nonlocal active, max_active
                with lock:
                    active += 1
                    max_active = max(max_active, active)
                try:
                    if wait_gate:
                        gate.wait(timeout=3.0)
                    time.sleep(0.03)
                    with lock:
                        ran.append(name)
                        if len(ran) == 2:
                            done_all.set()
                finally:
                    with lock:
                        active -= 1
            return _job

        # Job 1 blocks on gate; duplicate key "job-b" queued twice must run only once, and never concurrently with job-a
        api_services._trigger_bg_refresh("test:job-a", make_job("a", wait_gate=True))
        api_services._trigger_bg_refresh("test:job-b", make_job("b1"))
        api_services._trigger_bg_refresh("test:job-b", make_job("b2"))

        time.sleep(0.05)
        gate.set()
        self.assertTrue(done_all.wait(timeout=5.0))
        api_services._bg_queue.join()
        self.assertEqual(max_active, 1)
        self.assertEqual(ran, ["a", "b1"])

    def test_pattern_memo_is_bounded(self):
        import api.services as api_services

        with api_services._pattern_memo_lock:
            orig_max = api_services.MAX_PATTERN_MEMO
            api_services._pattern_memo.clear()
            api_services.MAX_PATTERN_MEMO = 5
            try:
                for i in range(10):
                    key = (f"SYM{i}", "2026-01-01")
                    api_services._pattern_memo[key] = []
                    api_services._evict_pattern_memo_locked()
                self.assertEqual(len(api_services._pattern_memo), 5)
                self.assertNotIn(("SYM0", "2026-01-01"), api_services._pattern_memo)
                self.assertIn(("SYM9", "2026-01-01"), api_services._pattern_memo)
            finally:
                api_services.MAX_PATTERN_MEMO = orig_max
                api_services._pattern_memo.clear()

    def test_scheduler_defaults_to_recycled_process_pool(self):
        from config import WORKER_RECYCLE_AFTER, SYMBOL_TIMEOUT_SECONDS, POSTCLOSE_TWO_TIER
        from tools.scheduler import Scheduler, _run_postclose_symbol_worker, PRUNE_KEEP_DAYS

        self.assertTrue(callable(_run_postclose_symbol_worker))
        self.assertEqual(PRUNE_KEEP_DAYS, 7)
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_sched.db")
            from storage.cache_manager import CacheManager
            cm = CacheManager(db_path=db_path)
            sched = Scheduler(cm, workflow_getter=lambda: None, symbols_loader=lambda: [])
            self.assertTrue(sched.use_process_pool)
            self.assertEqual(sched.recycle_after, WORKER_RECYCLE_AFTER)
            self.assertEqual(sched.symbol_timeout, float(SYMBOL_TIMEOUT_SECONDS))
            self.assertEqual(sched.two_tier, POSTCLOSE_TWO_TIER)

    def test_global_macro_agent_caches_breadth_across_symbols(self):
        from unittest import mock
        from agents.macro_agent import GlobalMacroAgent
        from storage.cache_manager import CacheManager

        with tempfile.TemporaryDirectory() as tmpdir:
            cm = CacheManager(db_path=os.path.join(tmpdir, "macro_cache.db"))
            cm.save_macro([
                {"indicator": "S&P 500", "value": 5900.0, "unit": "pts", "pct_change": 0.5, "summary": "up"},
            ])
            agent = GlobalMacroAgent(cm)
            with mock.patch("agents.macro_agent.compute_market_breadth", return_value=None) as mock_breadth:
                out1 = agent.run("TCS")
                out2 = agent.run("INFY")
            self.assertEqual(mock_breadth.call_count, 1)
            self.assertEqual(out1["symbol"], "TCS")
            self.assertEqual(out2["symbol"], "INFY")
            self.assertIn("TCS", out1["analysis"])
            self.assertIn("INFY", out2["analysis"])

    def test_two_tier_filter_keeps_priority_and_active_movers(self):
        from tools.scheduler import _filter_postclose_tier2_symbols
        from storage.cache_manager import CacheManager

        with tempfile.TemporaryDirectory() as tmpdir:
            cm = CacheManager(db_path=os.path.join(tmpdir, "tier2.db"))
            cm.save_historical_candles([
                {"symbol": "MOVER", "date": "2026-12-08", "open": 100, "high": 101, "low": 99, "close": 100.0, "adj_close": 100.0, "volume": 1000},
                {"symbol": "MOVER", "date": "2026-12-09", "open": 100, "high": 106, "low": 100, "close": 105.0, "adj_close": 105.0, "volume": 1200},
                {"symbol": "QUIET", "date": "2026-12-08", "open": 100, "high": 120, "low": 99, "close": 100.0, "adj_close": 100.0, "volume": 1000},
                {"symbol": "QUIET", "date": "2026-12-09", "open": 100, "high": 101, "low": 99, "close": 100.5, "adj_close": 100.5, "volume": 1000},
            ])
            symbols = [
                {"symbol": "NIFTYSTOCK", "name": "Nifty", "tags": ["Nifty 100"]},
                {"symbol": "MOVER", "name": "Active Mover", "tags": []},
                {"symbol": "QUIET", "name": "Quiet Stock", "tags": []},
            ]
            selected = _filter_postclose_tier2_symbols(cm, symbols)
            selected_syms = [s["symbol"] for s in selected]
            self.assertEqual(selected_syms, ["NIFTYSTOCK", "MOVER"])

    def test_prune_agent_runs_with_vacuum(self):
        from datetime import datetime, timedelta
        from storage.cache_manager import CacheManager

        with tempfile.TemporaryDirectory() as tmpdir:
            cm = CacheManager(db_path=os.path.join(tmpdir, "prune.db"))
            old_ts = (datetime.now() - timedelta(days=15)).isoformat()
            new_ts = datetime.now().isoformat()
            with cm._get_connection() as conn:
                conn.execute(
                    "INSERT INTO agent_runs_cache (run_id, symbol, timestamp, agent_name, output_data) VALUES (?, ?, ?, ?, ?)",
                    ("r_old", "TCS", old_ts, "Technical Analysis Agent", '{"v": 1}'),
                )
                conn.execute(
                    "INSERT INTO agent_runs_cache (run_id, symbol, timestamp, agent_name, output_data) VALUES (?, ?, ?, ?, ?)",
                    ("r_new", "TCS", new_ts, "Technical Analysis Agent", '{"v": 2}'),
                )
                conn.commit()
            deleted = cm.prune_agent_runs(keep_days=7, vacuum=True)
            self.assertEqual(deleted, 1)
            with cm._get_connection() as conn:
                rows = conn.execute("SELECT run_id FROM agent_runs_cache").fetchall()
            self.assertEqual([r[0] for r in rows], ["r_new"])


if __name__ == "__main__":
    unittest.main()
