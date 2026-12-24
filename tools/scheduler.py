"""
Market-hours aware background scheduler (runs inside the dashboard process; disable with AUTO_SCHEDULE=0).

  * Pre-market (from 08:45 IST on trading days, once per day): refresh macro indicators and stock news.
  * Post-close (from 16:00 IST for the most recent completed session, once per session): download the final
    daily candles, re-run the analysis for every symbol, score open predictions, prune old agent outputs.

Jobs are keyed by date in the kv_state table, so restarting the dashboard never repeats a finished job, and a
session missed because the PC was off is caught up the next time the dashboard starts (e.g. Friday's analysis
runs on Saturday).
"""

import concurrent.futures
import gc
import os
import threading
from datetime import datetime, time as dtime, timedelta
from typing import Any, Callable, Dict, List, Optional

from config import WORKER_RECYCLE_AFTER, SYMBOL_TIMEOUT_SECONDS, POSTCLOSE_TWO_TIER
from tools import market_calendar
from tools.outcome_tracker import resolve_open_predictions
from tools import events_bus
from tools.worker_pool import RecycledProcessPool

PREMARKET_FROM = dtime(8, 45)
POSTCLOSE_FROM = dtime(16, 15)   # wait until 15:30 + 45m EOD_DATA_BUFFER (16:15 IST) so today's candle is final
TICK_SECONDS = 60
PRUNE_KEEP_DAYS = 7
STALE_CHECK_INTERVAL_SECONDS = 900   # check for stale symbols every 15 minutes
STALE_ANALYSIS_MAX_HOURS = 18        # re-sync + re-analyze if older than 18h or before last session close

_PRIORITY_TAGS = {"nifty 100", "midcap 100", "holdings", "watchlist", "curated"}

_SCHED_WORKER_WORKFLOW = None


def _has_recent_catalyst(cache_mgr, sym: str, cutoff: datetime) -> bool:
    """True when sym has a recorded catalyst within the recent window."""
    if not hasattr(cache_mgr, "get_latest_catalyst_timestamp"):
        return False
    try:
        ts_raw = cache_mgr.get_latest_catalyst_timestamp(sym)
        if not ts_raw:
            return False
        ts_dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00")).replace(tzinfo=None)
        return ts_dt >= cutoff
    except Exception:
        return False


def _filter_postclose_tier2_symbols(cache_mgr, symbols: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Two-tier post-close filter:
      - Always keep priority-tagged stocks (Nifty 100, Midcap 100, Holdings, Watchlist, Curated)
        and stocks with a catalyst in the last 72h.
      - For remaining stocks, keep only active movers (>=3% daily move, >=1.5x 20D avg volume,
        or within 5% of 60-day high) using bulk local OHLCV reads.
    """
    if not symbols:
        return []

    cat_cutoff = datetime.now() - timedelta(hours=72)
    priority_syms: set = set()
    remaining_syms: List[str] = []

    for item in symbols:
        sym = str(item.get("symbol") or "").upper().strip()
        if not sym:
            continue
        tags = {str(t).lower().strip() for t in (item.get("tags") or []) if t}
        if (tags & _PRIORITY_TAGS) or _has_recent_catalyst(cache_mgr, sym, cat_cutoff):
            priority_syms.add(sym)
        else:
            remaining_syms.append(sym)

    active_movers: set = set()
    if remaining_syms and hasattr(cache_mgr, "get_candles_bulk_ohlcv"):
        try:
            ohlcv_bulk = cache_mgr.get_candles_bulk_ohlcv(remaining_syms, limit_days=60) or {}
        except Exception:
            ohlcv_bulk = {}
        for sym in remaining_syms:
            candles = ohlcv_bulk.get(sym) or []
            if len(candles) < 2:
                continue
            last_close = float(candles[-1].get("CLOSE_PRICE") or 0.0)
            prev_close = float(candles[-2].get("CLOSE_PRICE") or 0.0)
            day_move = abs(last_close - prev_close) / prev_close if prev_close > 0 else 0.0
            prior_vols = [float(c.get("VOLUME") or 0.0) for c in candles[-21:-1]]
            avg_vol_20 = (sum(prior_vols) / len(prior_vols)) if prior_vols else 0.0
            latest_vol = float(candles[-1].get("VOLUME") or 0.0)
            high_60 = max((float(c.get("HIGH_PRICE") or c.get("CLOSE_PRICE") or 0.0) for c in candles), default=0.0)

            if (
                day_move >= 0.03
                or (avg_vol_20 > 0 and latest_vol >= 1.5 * avg_vol_20)
                or (high_60 > 0 and last_close >= high_60 * 0.95)
            ):
                active_movers.add(sym)

    keep_syms = priority_syms | active_movers
    selected = [
        item for item in symbols
        if str(item.get("symbol") or "").upper().strip() in keep_syms
    ]
    print(f"⚡ [Scheduler] Two-tier filter: {len(selected)}/{len(symbols)} symbols selected for deep 6-agent analysis", flush=True)
    return selected


def _run_postclose_symbol_worker(task: Dict[str, Any]) -> Dict[str, Any]:
    """Top-level worker entrypoint for Scheduler post-close runs (reuses one workflow per recycled process)."""
    global _SCHED_WORKER_WORKFLOW
    if _SCHED_WORKER_WORKFLOW is None:
        from storage.cache_manager import CacheManager
        from graph import MultiAgentWorkflow

        cache_mgr = CacheManager()
        _SCHED_WORKER_WORKFLOW = MultiAgentWorkflow(cache_mgr)

    sym = str(task.get("symbol", "")).upper()
    _SCHED_WORKER_WORKFLOW.run_analysis(
        sym,
        company_name=task.get("name", ""),
        sector=task.get("sector", ""),
        force_refresh=False,
    )
    return {"symbol": sym, "ok": True}


class Scheduler:
    def __init__(
        self,
        cache_manager,
        workflow_getter: Callable[[], Any],
        symbols_loader: Callable[[], List[Dict[str, Any]]],
        max_workers: int = 4,
        on_symbol_done: Optional[Callable[[str], None]] = None,
        clock: Callable[[], datetime] = market_calendar.now_ist,
        use_process_pool: bool = True,
        recycle_after: int = WORKER_RECYCLE_AFTER,
        symbol_timeout: float = SYMBOL_TIMEOUT_SECONDS,
        two_tier: bool = POSTCLOSE_TWO_TIER,
    ):
        self.cache = cache_manager
        self.workflow_getter = workflow_getter
        self.symbols_loader = symbols_loader
        self.max_workers = max_workers
        self.on_symbol_done = on_symbol_done
        self.clock = clock
        self.use_process_pool = bool(use_process_pool)
        self.recycle_after = max(1, int(recycle_after))
        self.symbol_timeout = max(0.1, float(symbol_timeout))
        self.two_tier = bool(two_tier)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._running = threading.Lock()          # one job at a time
        self._last_stale_check: Optional[datetime] = None
        self._status_lock = threading.Lock()
        self._status: Dict[str, Any] = {
            "active": False,
            "job": None,
            "phase": None,
            "total": 0,
            "completed": 0,
            "failed": 0,
            "in_progress": [],
            "started_at": None,
            "last_finished_at": None,
            "last_job": None,
            "last_summary": None,
        }

    def get_status(self) -> Dict[str, Any]:
        """Return a thread-safe snapshot of current scheduler execution progress."""
        with self._status_lock:
            snap = dict(self._status)
            snap["in_progress"] = list(self._status["in_progress"])
            return snap

    def _set_status(self, **kwargs: Any) -> None:
        with self._status_lock:
            self._status.update(kwargs)

    # ---- lifecycle -------------------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="SchedulerThread")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:                # the scheduler must never die
                print(f"⚠️ [Scheduler] tick failed: {type(e).__name__}: {e}", flush=True)
            if self._stop.wait(TICK_SECONDS):
                break

    # ---- decisions -------------------------------------------------------------------------------
    def due_jobs(self, now: Optional[datetime] = None) -> List[str]:
        """Names of jobs that should run now ('premarket', 'postclose'). Pure decision, no side effects."""
        n = now or self.clock()
        due = []
        today = n.date()
        if (market_calendar.is_trading_day(today) and n.time() >= PREMARKET_FROM
                and not market_calendar.is_session_complete(today, n)
                and not self.cache.get_state(f"sched.premarket.{today.isoformat()}")):
            due.append("premarket")
        session = market_calendar.last_completed_session(n)
        # Post-close work waits for 16:00 on the session day itself; a later day means it is already overdue
        after_hours = session < today or n.time() >= POSTCLOSE_FROM
        if after_hours and not self.cache.get_state(f"sched.postclose.{session.isoformat()}"):
            due.append("postclose")
        return due

    def tick(self, now: Optional[datetime] = None) -> List[str]:
        """Run whatever is due. Returns the names of the jobs that ran."""
        ran = []
        for job in self.due_jobs(now):
            if not self._running.acquire(blocking=False):
                break
            try:
                n = now or self.clock()
                if job == "premarket":
                    self.run_premarket()
                    self.cache.set_state(f"sched.premarket.{n.date().isoformat()}", n.isoformat())
                else:
                    session = market_calendar.last_completed_session(n)
                    self.run_postclose()
                    self.cache.set_state(f"sched.postclose.{session.isoformat()}", n.isoformat())
                ran.append(job)
            except Exception as e:
                print(f"⚠️ [Scheduler] job '{job}' failed (will retry next tick): {type(e).__name__}: {e}", flush=True)
            finally:
                self._running.release()

        # Self-healing staleness check: if no scheduled job ran, periodically detect
        # symbols with missing/stale analysis, sync fresh candles, and re-analyze automatically.
        if not ran:
            n = now or self.clock()
            due_stale = (
                self._last_stale_check is None
                or (n - self._last_stale_check).total_seconds() >= STALE_CHECK_INTERVAL_SECONDS
            )
            if due_stale and self._running.acquire(blocking=False):
                try:
                    self._last_stale_check = n
                    stale_syms = self.find_stale_symbols(n)
                    if stale_syms:
                        self.run_stale_catchup(stale_syms)
                        ran.append("stale_catchup")
                except Exception as e:
                    print(f"⚠️ [Scheduler] stale_catchup failed: {type(e).__name__}: {e}", flush=True)
                finally:
                    self._running.release()

        return ran

    def _get_candle_latest_dates(self) -> Dict[str, str]:
        """Return {SYMBOL: 'YYYY-MM-DD'} of the latest candle in partitioned candles/*.parquet."""
        from config import DB_PATH
        db_candles_dir = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "candles")
        candles_dir = db_candles_dir if os.path.isdir(db_candles_dir) else os.path.join("storage", "candles")
        if not os.path.isdir(candles_dir):
            return {}
        try:
            import duckdb
            glob_expr = os.path.join(candles_dir, "*.parquet").replace("\\", "/")
            rows = duckdb.sql(
                f"SELECT UPPER(CAST(symbol AS VARCHAR)) AS sym, MAX(SUBSTR(CAST(date AS VARCHAR), 1, 10)) AS max_dt "
                f"FROM read_parquet('{glob_expr}', union_by_name=true) "
                f"GROUP BY 1"
            ).fetchall()
            return {str(r[0]): str(r[1] or "") for r in rows if r[0] and r[1]}
        except Exception:
            return {}

    def find_stale_symbols(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Return active symbols whose candles OR Master Synthesizer analysis are missing or stale."""
        n = now or self.clock()
        symbols = self.symbols_loader() or []
        if not symbols or not hasattr(self.cache, "get_latest_agent_outputs_bulk"):
            return []

        sym_names = [str(item.get("symbol") or "").upper().strip() for item in symbols if item.get("symbol")]
        bulk_outputs = self.cache.get_latest_agent_outputs_bulk(symbols=sym_names) or {}
        last_sess = market_calendar.last_completed_session(n)
        last_sess_str = last_sess.isoformat()
        n_naive = n.replace(tzinfo=None)
        age_cutoff = n_naive - timedelta(hours=STALE_ANALYSIS_MAX_HOURS)
        session_cutoff = datetime.combine(last_sess, dtime(15, 30))
        effective_cutoff = max(age_cutoff, session_cutoff) if n_naive >= datetime.combine(last_sess, POSTCLOSE_FROM) else age_cutoff
        candle_dates = self._get_candle_latest_dates()

        stale_with_ts: List[tuple] = []
        for item in symbols:
            sym = str(item.get("symbol") or "").upper().strip()
            if not sym:
                continue
            # Self-heal if candles are missing or behind the last completed market session
            if candle_dates:
                c_dt = candle_dates.get(sym, "")
                if not c_dt or c_dt < last_sess_str:
                    stale_with_ts.append((datetime.min, item))
                    continue
            agents = bulk_outputs.get(sym) or {}
            entry = (
                agents.get("Master Prediction Synthesizer Agent")
                or agents.get("Master Synthesizer Agent")
                or {}
            )
            ts_raw = entry.get("timestamp")
            if not ts_raw:
                stale_with_ts.append((datetime.min, item))
                continue
            try:
                ts_dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00")).replace(tzinfo=None)
                if ts_dt < effective_cutoff:
                    stale_with_ts.append((ts_dt, item))
            except Exception:
                stale_with_ts.append((datetime.min, item))

        # Oldest / never-analyzed stocks first so no stock (e.g. CCCL) can stay pending
        stale_with_ts.sort(key=lambda pair: pair[0])
        return [item for _, item in stale_with_ts]

    def run_stale_catchup(self, stale_symbols: List[Dict[str, Any]]) -> None:
        """Sync fresh candles and re-run analysis for stale symbols automatically."""
        if not stale_symbols:
            return
        workflow = self.workflow_getter()
        print(f"🔄 [Scheduler] Auto stale-data catch-up: syncing & analyzing {len(stale_symbols)} stale symbol(s)", flush=True)
        self._set_status(
            active=True,
            job="stale_catchup",
            phase="syncing_candles",
            total=len(stale_symbols),
            completed=0,
            failed=0,
            in_progress=[],
            started_at=self.clock().isoformat(),
        )
        try:
            events_bus.publish("scheduler", {
                "job": "stale_catchup",
                "status": "started",
                "message": f"Auto-refreshing {len(stale_symbols)} stale stocks (syncing candles & running analysis)...",
            })
        except Exception:
            pass

        try:
            workflow.hist_engine.sync_all_symbols(stale_symbols)
            self._set_status(phase="analyzing_stocks")

            def _mark_in_progress(sym: str) -> None:
                with self._status_lock:
                    if sym not in self._status["in_progress"]:
                        self._status["in_progress"].append(sym)

            def _mark_finished(sym: str, ok: bool) -> None:
                with self._status_lock:
                    if sym in self._status["in_progress"]:
                        self._status["in_progress"].remove(sym)
                    if ok:
                        self._status["completed"] += 1
                    else:
                        self._status["failed"] += 1
                if ok:
                    if self.on_symbol_done:
                        self.on_symbol_done(sym)
                    events_bus.publish(events_bus.ANALYSIS_DONE, {
                        "symbol": sym,
                        "timestamp": datetime.now().isoformat(),
                    })

            if self.use_process_pool:
                tasks = [
                    {
                        "symbol": item["symbol"].upper(),
                        "name": item.get("name", ""),
                        "sector": item.get("sector", ""),
                    }
                    for item in stale_symbols
                ]
                pool = RecycledProcessPool(
                    max_workers=self.max_workers,
                    recycle_after=self.recycle_after,
                    task_timeout=self.symbol_timeout,
                    worker_fn=_run_postclose_symbol_worker,
                )
                pool.run(
                    tasks,
                    on_start=lambda t: _mark_in_progress(t["symbol"]),
                    on_complete=lambda t, _res, _elapsed: _mark_finished(t["symbol"], ok=True),
                    on_timeout=lambda t, elapsed: (
                        _mark_finished(t["symbol"], ok=False),
                        print(f"⚠️ [Scheduler] stale catch-up timed out for {t['symbol']} after {elapsed:.1f}s", flush=True),
                    ),
                    on_error=lambda t, exc: (
                        _mark_finished(t["symbol"], ok=False),
                        print(f"⚠️ [Scheduler] stale catch-up failed for {t['symbol']}: {exc}", flush=True),
                    ),
                )
            else:
                for item in stale_symbols:
                    sym = item["symbol"].upper()
                    _mark_in_progress(sym)
                    try:
                        workflow.run_analysis(sym, item.get("name", ""), item.get("sector", ""), force_refresh=True)
                        _mark_finished(sym, ok=True)
                    except Exception as exc:
                        _mark_finished(sym, ok=False)
                        print(f"⚠️ [Scheduler] stale catch-up failed for {sym}: {exc}", flush=True)
        finally:
            snap = self.get_status()
            summary = f"Auto stale catch-up finished: {snap['completed']}/{snap['total']} refreshed ({snap['failed']} failed)"
            print(f"✅ [Scheduler] {summary}", flush=True)
            self._set_status(
                active=False,
                phase=None,
                in_progress=[],
                last_finished_at=self.clock().isoformat(),
                last_job="stale_catchup",
                last_summary=summary,
            )
            try:
                events_bus.publish("scheduler", {
                    "job": "stale_catchup",
                    "status": "completed",
                    "message": summary,
                })
            except Exception:
                pass

    # ---- jobs ------------------------------------------------------------------------------------
    def run_premarket(self) -> None:
        from tools.macro_tools import GlobalMacroEngine
        from tools.news_tools import NewsSentimentEngine
        print("🗓️ [Scheduler] Pre-market refresh: macro + news", flush=True)
        symbols = self.symbols_loader()
        self._set_status(
            active=True,
            job="premarket",
            phase="macro_and_news",
            total=len(symbols),
            completed=0,
            failed=0,
            in_progress=[],
            started_at=self.clock().isoformat(),
        )
        try:
            events_bus.publish("scheduler", {
                "job": "premarket",
                "status": "started",
                "message": f"Pre-market macro & news refresh started for {len(symbols)} symbols.",
            })
        except Exception:
            pass
        try:
            GlobalMacroEngine(self.cache).fetch_macro_indicators(max_age_hours=0.05)
            news = NewsSentimentEngine(self.cache)

            def _fetch_news(s: Dict[str, Any]) -> None:
                sym = str(s.get("symbol", "")).upper()
                if sym:
                    with self._status_lock:
                        if sym not in self._status["in_progress"]:
                            self._status["in_progress"].append(sym)
                try:
                    news.fetch_stock_news(s["symbol"], s.get("name", ""), force_refresh=True)
                    with self._status_lock:
                        self._status["completed"] += 1
                except Exception:
                    with self._status_lock:
                        self._status["failed"] += 1
                finally:
                    if sym:
                        with self._status_lock:
                            if sym in self._status["in_progress"]:
                                self._status["in_progress"].remove(sym)

            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(_fetch_news, symbols))
            try:
                from tools.catalyst_scanner import CatalystScannerEngine
                CatalystScannerEngine(cache_manager=self.cache).run_live_scan()
            except Exception as e:
                print(f"⚠️ [Scheduler] premarket catalyst scan warning: {type(e).__name__}: {e}", flush=True)
            try:
                from api.services import get_swing_5d_response
                for u in ("midcap250", "curated"):
                    get_swing_5d_response(self.cache, universe=u, max_picks=5, include_backtest=False, force_refresh=True)
            except Exception as e:
                print(f"⚠️ [Scheduler] premarket swing-5d warm warning: {type(e).__name__}: {e}", flush=True)
            summary = f"Pre-market macro & news refresh completed for {len(symbols)} symbols."
            try:
                events_bus.publish("scheduler", {
                    "job": "premarket",
                    "status": "completed",
                    "message": summary,
                })
            except Exception:
                pass
            self._set_status(last_summary=summary)
        finally:
            self._set_status(
                active=False,
                job=None,
                phase=None,
                in_progress=[],
                last_finished_at=self.clock().isoformat(),
                last_job="premarket",
            )

    def run_postclose(self) -> None:
        symbols = self.symbols_loader()
        workflow = self.workflow_getter()
        print(f"🗓️ [Scheduler] Post-close run for {len(symbols)} symbols: sync -> analyse -> score -> prune", flush=True)
        self._set_status(
            active=True,
            job="postclose",
            phase="syncing_candles",
            total=len(symbols),
            completed=0,
            failed=0,
            in_progress=[],
            started_at=self.clock().isoformat(),
        )
        try:
            events_bus.publish("scheduler", {
                "job": "postclose",
                "status": "started",
                "message": f"Stock analysis started for {len(symbols)} symbols (syncing candles)...",
            })
        except Exception:
            pass
        try:
            workflow.hist_engine.sync_all_symbols(symbols)
            if hasattr(workflow.hist_engine, "sync_benchmarks"):
                try:
                    workflow.hist_engine.sync_benchmarks()
                except Exception as e:
                    print(f"⚠️ [Scheduler] benchmark sync warning: {type(e).__name__}: {e}", flush=True)
            if hasattr(workflow.hist_engine, "sync_nse_delivery_data"):
                try:
                    workflow.hist_engine.sync_nse_delivery_data()
                except Exception as e:
                    print(f"⚠️ [Scheduler] NSE delivery sync warning: {type(e).__name__}: {e}", flush=True)
            try:
                from tools.nse_microstructure import sync_nse_surveillance_list
                sync_nse_surveillance_list()
            except Exception as e:
                print(f"⚠️ [Scheduler] NSE surveillance sync warning: {type(e).__name__}: {e}", flush=True)

            if self.two_tier and len(symbols) > 50:
                symbols = _filter_postclose_tier2_symbols(self.cache, symbols)
                self._set_status(total=len(symbols))

            self._set_status(phase="analyzing_stocks")

            def _mark_in_progress(sym: str) -> None:
                with self._status_lock:
                    if sym not in self._status["in_progress"]:
                        self._status["in_progress"].append(sym)

            def _mark_finished(sym: str, ok: bool) -> None:
                with self._status_lock:
                    if sym in self._status["in_progress"]:
                        self._status["in_progress"].remove(sym)
                    if ok:
                        self._status["completed"] += 1
                    else:
                        self._status["failed"] += 1
                if ok:
                    if self.on_symbol_done:
                        self.on_symbol_done(sym)
                    events_bus.publish(events_bus.ANALYSIS_DONE, {
                        "symbol": sym,
                        "timestamp": datetime.now().isoformat(),
                    })

            if self.use_process_pool and symbols:
                tasks = [
                    {
                        "symbol": item["symbol"].upper(),
                        "name": item.get("name", ""),
                        "sector": item.get("sector", ""),
                    }
                    for item in symbols
                ]
                pool = RecycledProcessPool(
                    max_workers=self.max_workers,
                    recycle_after=self.recycle_after,
                    task_timeout=self.symbol_timeout,
                    worker_fn=_run_postclose_symbol_worker,
                )
                pool.run(
                    tasks,
                    on_start=lambda t: _mark_in_progress(t["symbol"]),
                    on_complete=lambda t, _res, _elapsed: _mark_finished(t["symbol"], ok=True),
                    on_timeout=lambda t, elapsed: (
                        _mark_finished(t["symbol"], ok=False),
                        print(f"⚠️ [Scheduler] analysis timed out for {t['symbol']} after {elapsed:.1f}s", flush=True),
                    ),
                    on_error=lambda t, err, _elapsed: (
                        _mark_finished(t["symbol"], ok=False),
                        print(f"⚠️ [Scheduler] analysis failed for {t['symbol']}: {err}", flush=True),
                    ),
                )
            else:
                def _analyse(item: Dict[str, Any]) -> None:
                    sym = item["symbol"].upper()
                    _mark_in_progress(sym)
                    ok = False
                    try:
                        workflow.run_analysis(sym, company_name=item.get("name", ""), sector=item.get("sector", ""), force_refresh=False)
                        ok = True
                    except Exception as e:
                        print(f"⚠️ [Scheduler] analysis failed for {sym}: {type(e).__name__}: {e}", flush=True)
                    finally:
                        _mark_finished(sym, ok=ok)

                with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                    list(pool.map(_analyse, symbols))

            gc.collect()

            self._set_status(phase="scoring_predictions")
            counts = resolve_open_predictions(self.cache)
            pruned = self.cache.prune_agent_runs(PRUNE_KEEP_DAYS, vacuum=False)
            if hasattr(self.cache, "prune_expired_and_vacuum"):
                try:
                    hygiene = self.cache.prune_expired_and_vacuum(max_age_days=30, vacuum=True)
                    print(f"🧹 [Scheduler] Storage hygiene: {hygiene}", flush=True)
                except Exception as e:
                    print(f"⚠️ [Scheduler] storage hygiene warning: {type(e).__name__}: {e}", flush=True)
            print(f"🗓️ [Scheduler] Post-close done. Predictions scored: {counts}; old agent rows pruned: {pruned}", flush=True)
            try:
                from api.services import get_swing_5d_response
                get_swing_5d_response(self.cache, universe="midcap250", max_picks=5, include_backtest=True, force_refresh=True)
                get_swing_5d_response(self.cache, universe="curated", max_picks=5, include_backtest=False, force_refresh=True)
            except Exception as e:
                print(f"⚠️ [Scheduler] postclose swing-5d warm warning: {type(e).__name__}: {e}", flush=True)
            summary = f"Post-close sync & analysis finished for {len(symbols)} symbols."
            try:
                events_bus.publish("scheduler", {
                    "job": "postclose",
                    "status": "completed",
                    "message": summary,
                })
            except Exception:
                pass
            self._set_status(last_summary=summary)
        finally:
            self._set_status(
                active=False,
                job=None,
                phase=None,
                in_progress=[],
                last_finished_at=self.clock().isoformat(),
                last_job="postclose",
            )
