"""
Recycled Worker Process Pool with Hard Per-Task Timeouts.
Spawns a small pool of isolated Python worker processes, recycles each worker
after N tasks to reclaim memory, and forcefully kills any worker that exceeds
the per-task wall-clock timeout.
"""

from dataclasses import dataclass
import multiprocessing
import queue
import time
from typing import Any, Callable, Dict, List, Optional


def _worker_loop(task_q, result_q, worker_fn: Callable[[Any], Any]) -> None:
    """Top-level worker process loop: reads one task at a time until None."""
    while True:
        task = task_q.get()
        if task is None:
            break
        try:
            res = worker_fn(task)
            result_q.put({"ok": True, "result": res})
        except Exception as exc:
            result_q.put({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


@dataclass
class _WorkerSlot:
    proc: Any = None
    task_q: Any = None
    result_q: Any = None
    tasks_done: int = 0
    active_task: Optional[Any] = None
    started_at: float = 0.0


class RecycledProcessPool:
    """Manages a small pool of spawn-isolated worker processes with recycling and hard timeouts."""

    def __init__(
        self,
        max_workers: int,
        recycle_after: int,
        task_timeout: float,
        worker_fn: Callable[[Any], Any],
    ):
        self.max_workers = max(1, int(max_workers))
        self.recycle_after = max(1, int(recycle_after))
        self.task_timeout = max(0.1, float(task_timeout))
        self.worker_fn = worker_fn
        self._ctx = multiprocessing.get_context("spawn")
        self._slots: List[_WorkerSlot] = []
        self._stop_requested = False

    def _spawn_slot(self, slot: _WorkerSlot) -> None:
        task_q = self._ctx.Queue(maxsize=1)
        result_q = self._ctx.Queue(maxsize=1)
        proc = self._ctx.Process(
            target=_worker_loop,
            args=(task_q, result_q, self.worker_fn),
            daemon=True,
        )
        proc.start()
        slot.proc = proc
        slot.task_q = task_q
        slot.result_q = result_q
        slot.tasks_done = 0
        slot.active_task = None
        slot.started_at = 0.0

    def _retire_slot(self, slot: _WorkerSlot, force: bool = False) -> None:
        proc = slot.proc
        task_q = slot.task_q
        result_q = slot.result_q

        if proc is not None:
            if not force and proc.is_alive() and task_q is not None:
                try:
                    task_q.put_nowait(None)
                except Exception:
                    pass
                proc.join(timeout=2.0)

            if proc.is_alive():
                try:
                    proc.terminate()
                except Exception:
                    pass
                proc.join(timeout=3.0)

            if proc.is_alive():
                try:
                    proc.kill()
                except Exception:
                    pass
                proc.join(timeout=2.0)

        for q in (task_q, result_q):
            if q is not None:
                try:
                    q.cancel_join_thread()
                except Exception:
                    pass
                try:
                    q.close()
                except Exception:
                    pass

        slot.proc = None
        slot.task_q = None
        slot.result_q = None
        slot.tasks_done = 0
        slot.active_task = None
        slot.started_at = 0.0

    def _dispatch_next(self, slot: _WorkerSlot, task: Any, on_start: Optional[Callable[[Any], None]]) -> None:
        if slot.proc is None or not slot.proc.is_alive():
            if slot.proc is not None:
                self._retire_slot(slot, force=True)
            self._spawn_slot(slot)

        slot.active_task = task
        slot.started_at = time.time()
        if on_start is not None:
            on_start(task)
        slot.task_q.put(task)

    def shutdown(self) -> None:
        """Stops dispatching new work and terminates all active worker processes."""
        self._stop_requested = True
        for slot in self._slots:
            self._retire_slot(slot, force=True)
        self._slots.clear()

    def run(
        self,
        tasks: List[Any],
        on_start: Optional[Callable[[Any], None]] = None,
        on_complete: Optional[Callable[[Any, Any, float], None]] = None,
        on_timeout: Optional[Callable[[Any, float], None]] = None,
        on_error: Optional[Callable[[Any, str, float], None]] = None,
    ) -> None:
        """Processes all tasks using recycled worker processes and hard per-task timeouts."""
        if not tasks:
            return

        self._stop_requested = False
        num_slots = min(self.max_workers, len(tasks))
        self._slots = [_WorkerSlot() for _ in range(num_slots)]
        pending = list(tasks)

        try:
            # Prime initial slots
            for slot in self._slots:
                if not pending or self._stop_requested:
                    break
                self._dispatch_next(slot, pending.pop(0), on_start)

            while not self._stop_requested:
                any_active = False
                made_progress = False

                for slot in self._slots:
                    if slot.active_task is None:
                        if pending and not self._stop_requested:
                            self._dispatch_next(slot, pending.pop(0), on_start)
                            any_active = True
                            made_progress = True
                        continue

                    any_active = True
                    task = slot.active_task
                    elapsed = time.time() - slot.started_at

                    msg: Optional[Dict[str, Any]] = None
                    try:
                        msg = slot.result_q.get_nowait()
                    except queue.Empty:
                        msg = None

                    if msg is not None:
                        slot.active_task = None
                        slot.tasks_done += 1
                        made_progress = True

                        if msg.get("ok"):
                            if on_complete is not None:
                                on_complete(task, msg.get("result"), elapsed)
                        else:
                            if on_error is not None:
                                on_error(task, str(msg.get("error", "Unknown worker error")), elapsed)

                        if slot.tasks_done >= self.recycle_after or not pending:
                            self._retire_slot(slot, force=False)
                        if pending and not self._stop_requested:
                            self._dispatch_next(slot, pending.pop(0), on_start)
                        continue

                    if slot.proc is not None and not slot.proc.is_alive():
                        # Re-check queue once in case result landed right before exit
                        try:
                            msg = slot.result_q.get_nowait()
                        except queue.Empty:
                            msg = None

                        exit_code = slot.proc.exitcode
                        slot.active_task = None
                        made_progress = True

                        if msg is not None and msg.get("ok"):
                            if on_complete is not None:
                                on_complete(task, msg.get("result"), elapsed)
                        elif msg is not None:
                            if on_error is not None:
                                on_error(task, str(msg.get("error", "Unknown worker error")), elapsed)
                        else:
                            if on_error is not None:
                                on_error(task, f"Worker exited with code {exit_code}", elapsed)

                        self._retire_slot(slot, force=True)
                        if pending and not self._stop_requested:
                            self._dispatch_next(slot, pending.pop(0), on_start)
                        continue

                    if elapsed > self.task_timeout:
                        slot.active_task = None
                        made_progress = True
                        self._retire_slot(slot, force=True)
                        if on_timeout is not None:
                            on_timeout(task, elapsed)
                        if pending and not self._stop_requested:
                            self._dispatch_next(slot, pending.pop(0), on_start)

                if not any_active and not pending:
                    break

                if not made_progress:
                    time.sleep(0.05)
        finally:
            self.shutdown()
