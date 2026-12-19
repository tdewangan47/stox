"""
Dedicated headless background worker process for Stox.

Runs background market-data polling, scheduled analysis, and macro sentinel
monitoring without starting an HTTP server.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
from typing import Callable, Optional

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.logging_utils import redirect_null_streams_to_rotating_log

redirect_null_streams_to_rotating_log(os.path.join(PROJECT_ROOT, "storage", "worker.log"))

from config import (
    AUTO_SCHEDULE,
    MAX_SYMBOL_WORKERS,
    QUOTE_POLL_SECONDS,
    QUOTE_SOURCES,
)
from agents.macro_sentinel import BackgroundMacroSentinel
from api.services import load_active_monitored_symbols
from graph import MultiAgentWorkflow
from storage.cache_manager import CacheManager
from storage.queue_manager import QueueManager
from tools import events_bus
from tools.quote_tools import QuotePoller, QuoteService
from tools.scheduler import Scheduler


class WorkerRuntime:
    """Manages lifecycle of Stox headless background services."""

    def __init__(
        self,
        *,
        cache_mgr: Optional[CacheManager] = None,
        queue_mgr: Optional[QueueManager] = None,
        quote_service: Optional[QuoteService] = None,
        quote_poller: Optional[QuotePoller] = None,
        scheduler: Optional[Scheduler] = None,
        sentinel: Optional[BackgroundMacroSentinel] = None,
        auto_schedule: Optional[bool] = None,
        poll_seconds: int = QUOTE_POLL_SECONDS,
        max_workers: int = MAX_SYMBOL_WORKERS,
        quote_sources=QUOTE_SOURCES,
        symbols_loader: Callable = load_active_monitored_symbols,
    ) -> None:
        self.cache_mgr = cache_mgr
        self.queue_mgr = queue_mgr
        self.quote_service = quote_service
        self.quote_poller = quote_poller
        self.scheduler = scheduler
        self.sentinel = sentinel
        self.auto_schedule = AUTO_SCHEDULE if auto_schedule is None else bool(auto_schedule)
        self.poll_seconds = poll_seconds
        self.max_workers = max_workers
        self.quote_sources = quote_sources
        self.symbols_loader = symbols_loader

        self._workflow_instance = None
        self._stop_event = threading.Event()
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    def get_workflow(self):
        """Lazy-load MultiAgentWorkflow instance."""
        if self._workflow_instance is None:
            self._workflow_instance = MultiAgentWorkflow(self.cache_mgr)
        return self._workflow_instance

    def _ensure_components(self) -> None:
        if self.cache_mgr is None:
            self.cache_mgr = CacheManager()
        if self.queue_mgr is None:
            self.queue_mgr = QueueManager()
        if self.quote_poller is None:
            if self.quote_service is None:
                self.quote_service = QuoteService(self.cache_mgr, sources=self.quote_sources)
            self.quote_poller = QuotePoller(
                self.quote_service,
                symbols_loader=lambda: [x["symbol"] for x in self.symbols_loader()],
                poll_seconds=self.poll_seconds,
            )
        if self.auto_schedule:
            if self.scheduler is None:
                self.scheduler = Scheduler(
                    self.cache_mgr,
                    workflow_getter=self.get_workflow,
                    symbols_loader=self.symbols_loader,
                    max_workers=self.max_workers,
                    on_symbol_done=self.queue_mgr.mark_completed,
                )
            if self.sentinel is None:
                self.sentinel = BackgroundMacroSentinel(self.cache_mgr)

    def start(self) -> None:
        """Start QuotePoller, and (if auto_schedule is enabled) Scheduler and MacroSentinel."""
        if self._running:
            return

        self._stop_event.clear()
        self._ensure_components()

        print("[Worker] Starting headless background services...", flush=True)
        events_bus.enable_redis_bridge()
        self.quote_poller.start()
        print(
            f"[Worker] QuotePoller started (polls every {self.poll_seconds}s while market is open)",
            flush=True,
        )

        if self.auto_schedule:
            if self.scheduler is not None:
                self.scheduler.start()
            if self.sentinel is not None:
                self.sentinel.start()
            print(
                "[Worker] Scheduler (auto-schedule ON) + BackgroundMacroSentinel started",
                flush=True,
            )

        self._running = True

    def request_stop(self) -> None:
        """Signal run_forever() to exit cleanly."""
        self._stop_event.set()

    def stop(self) -> None:
        """Stop all running background services cleanly."""
        self._stop_event.set()
        if not self._running:
            return

        print("[Worker] Stopping headless background services...", flush=True)
        events_bus.disable_redis_bridge()
        for name, component in (
            ("QuotePoller", self.quote_poller),
            ("Scheduler", self.scheduler),
            ("BackgroundMacroSentinel", self.sentinel),
        ):
            if component is not None:
                try:
                    component.stop()
                except Exception as exc:
                    print(f"[Worker] Error stopping {name}: {exc}", flush=True)

        self._running = False
        print("[Worker] Stopped.", flush=True)

    def run_forever(self, *, install_signal_handlers: bool = True) -> None:
        """Start services and block until SIGINT/SIGTERM or request_stop()."""
        previous_handlers = {}

        def _handle_signal(signum, _frame):
            print(f"[Worker] Received signal {signum}; shutting down...", flush=True)
            self.request_stop()

        if install_signal_handlers and threading.current_thread() is threading.main_thread():
            for sig_name in ("SIGINT", "SIGTERM"):
                sig = getattr(signal, sig_name, None)
                if sig is not None:
                    previous_handlers[sig] = signal.getsignal(sig)
                    signal.signal(sig, _handle_signal)

        self.start()
        try:
            while not self._stop_event.is_set():
                self._stop_event.wait(timeout=1.0)
        except KeyboardInterrupt:
            self.request_stop()
        finally:
            self.stop()
            for sig, prev in previous_handlers.items():
                signal.signal(sig, prev)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Stox headless background worker")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Start worker services and immediately stop cleanly (smoke test mode).",
    )
    args = parser.parse_args(argv)

    runtime = WorkerRuntime()
    if args.once:
        runtime.start()
        runtime.stop()
        return 0

    runtime.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
