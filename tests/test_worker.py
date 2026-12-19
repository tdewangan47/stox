import threading
import unittest
from unittest.mock import MagicMock, patch

import worker


class TestWorkerRuntime(unittest.TestCase):
    @patch("worker.BackgroundMacroSentinel")
    @patch("worker.Scheduler")
    @patch("worker.QuotePoller")
    @patch("worker.QuoteService")
    @patch("worker.QueueManager")
    @patch("worker.CacheManager")
    def test_start_and_stop_with_auto_schedule_enabled(
        self,
        mock_cache_cls,
        mock_queue_cls,
        mock_quote_svc_cls,
        mock_poller_cls,
        mock_scheduler_cls,
        mock_sentinel_cls,
    ):
        poller = mock_poller_cls.return_value
        scheduler = mock_scheduler_cls.return_value
        sentinel = mock_sentinel_cls.return_value

        runtime = worker.WorkerRuntime(auto_schedule=True)
        self.assertFalse(runtime.is_running)

        runtime.start()
        self.assertTrue(runtime.is_running)
        poller.start.assert_called_once()
        scheduler.start.assert_called_once()
        sentinel.start.assert_called_once()

        # Idempotent start should not start services a second time
        runtime.start()
        poller.start.assert_called_once()
        scheduler.start.assert_called_once()
        sentinel.start.assert_called_once()

        runtime.stop()
        self.assertFalse(runtime.is_running)
        poller.stop.assert_called_once()
        scheduler.stop.assert_called_once()
        sentinel.stop.assert_called_once()

        # Idempotent stop should not stop services a second time
        runtime.stop()
        poller.stop.assert_called_once()
        scheduler.stop.assert_called_once()
        sentinel.stop.assert_called_once()

    @patch("worker.BackgroundMacroSentinel")
    @patch("worker.Scheduler")
    @patch("worker.QuotePoller")
    @patch("worker.QuoteService")
    @patch("worker.QueueManager")
    @patch("worker.CacheManager")
    def test_start_and_stop_with_auto_schedule_disabled(
        self,
        mock_cache_cls,
        mock_queue_cls,
        mock_quote_svc_cls,
        mock_poller_cls,
        mock_scheduler_cls,
        mock_sentinel_cls,
    ):
        poller = mock_poller_cls.return_value

        runtime = worker.WorkerRuntime(auto_schedule=False)
        runtime.start()
        self.assertTrue(runtime.is_running)
        poller.start.assert_called_once()
        mock_scheduler_cls.assert_not_called()
        mock_sentinel_cls.assert_not_called()

        runtime.stop()
        self.assertFalse(runtime.is_running)
        poller.stop.assert_called_once()

    def test_run_forever_exits_cleanly_on_request_stop(self):
        poller = MagicMock()
        scheduler = MagicMock()
        sentinel = MagicMock()
        runtime = worker.WorkerRuntime(
            cache_mgr=MagicMock(),
            queue_mgr=MagicMock(),
            quote_poller=poller,
            scheduler=scheduler,
            sentinel=sentinel,
            auto_schedule=True,
        )

        stopper = threading.Timer(0.05, runtime.request_stop)
        stopper.start()
        try:
            runtime.run_forever(install_signal_handlers=False)
        finally:
            stopper.cancel()

        poller.start.assert_called_once()
        scheduler.start.assert_called_once()
        sentinel.start.assert_called_once()
        poller.stop.assert_called_once()
        scheduler.stop.assert_called_once()
        sentinel.stop.assert_called_once()
        self.assertFalse(runtime.is_running)

    def test_stop_continues_if_one_component_raises(self):
        poller = MagicMock()
        poller.stop.side_effect = RuntimeError("boom")
        scheduler = MagicMock()
        sentinel = MagicMock()
        runtime = worker.WorkerRuntime(
            cache_mgr=MagicMock(),
            queue_mgr=MagicMock(),
            quote_poller=poller,
            scheduler=scheduler,
            sentinel=sentinel,
            auto_schedule=True,
        )

        runtime.start()
        runtime.stop()

        poller.stop.assert_called_once()
        scheduler.stop.assert_called_once()
        sentinel.stop.assert_called_once()
        self.assertFalse(runtime.is_running)

    @patch("worker.WorkerRuntime")
    def test_main_once_mode(self, mock_runtime_cls):
        rc = worker.main(["--once"])
        self.assertEqual(rc, 0)
        mock_runtime_cls.return_value.start.assert_called_once()
        mock_runtime_cls.return_value.stop.assert_called_once()
        mock_runtime_cls.return_value.run_forever.assert_not_called()


if __name__ == "__main__":
    unittest.main()
