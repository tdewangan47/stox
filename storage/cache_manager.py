"""
SQLite Cache Manager for Incremental Data Storage & Retrieval.
Stores historical Bhavcopy stats, web news, macro indicators, technical calculations,
and past agent analysis outputs to avoid redundant queries and reduce execution time.
"""

import sqlite3
import os
import json
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List

from config import CACHE_DB_PATH, MODEL_VERSION

class _ClosingConnection(sqlite3.Connection):
    """`with conn:` commits/rolls back like stock sqlite3 AND closes the connection afterwards.
    (Stock sqlite3 leaves it open, leaking handles and keeping the DB file locked on Windows.)"""

    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def open_db(db_path: str) -> sqlite3.Connection:
    """Connection for the shared cache DB: WAL mode (except WSL /mnt/*), 30s busy timeout, NORMAL sync, and auto-close."""
    conn = sqlite3.connect(db_path, timeout=30, factory=_ClosingConnection)
    try:
        _jmode = "DELETE" if os.path.abspath(db_path).startswith("/mnt/") else "WAL"
        conn.execute(f"PRAGMA journal_mode={_jmode}")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
    except sqlite3.Error:
        pass
    return conn




class CacheManager:
    def __init__(self, db_path: str = CACHE_DB_PATH):
        self.db_path = db_path
        try:
            from storage.parquet_candle_store import ParquetCandleStore
            _pq_dir = os.path.dirname(os.path.abspath(db_path))
            self.parquet_store = ParquetCandleStore(os.path.join(_pq_dir, "candles.parquet"))
        except Exception:
            self.parquet_store = None
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._init_db()

    def _get_connection(self):
        # 30s busy timeout: many agent threads + the dashboard share this file.
        return open_db(self.db_path)

    def _init_db(self):
        """Initializes tables for incremental storage."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # WAL is unsafe on WSL /mnt/* (9P) mounts due to missing mmap locking; use DELETE there
            _jmode = "DELETE" if os.path.abspath(self.db_path).startswith("/mnt/") else "WAL"
            try:
                cursor.execute(f"PRAGMA journal_mode={_jmode}")
            except sqlite3.OperationalError:
                pass

            # Drop legacy/unused tables if present (check first: DROP takes a write lock every start)
            for obsolete_tbl in ("bhavcopy_cache", "tech_cache"):
                cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (obsolete_tbl,))
                if cursor.fetchone():
                    cursor.execute(f"DROP TABLE {obsolete_tbl}")

            # Reliable historical adjusted candles per stock
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS historical_candles (
                    symbol TEXT,
                    date TEXT,
                    open REAL,
                    high REAL,
                    low REAL,
                    close REAL,
                    adj_close REAL,
                    volume INTEGER,
                    dividends REAL DEFAULT 0.0,
                    splits REAL DEFAULT 0.0,
                    delivery_qty INTEGER DEFAULT NULL,
                    delivery_pct REAL DEFAULT NULL,
                    adj_factor REAL DEFAULT 1.0,
                    PRIMARY KEY (symbol, date)
                )
            """)
            for col_ddl in (
                "ALTER TABLE historical_candles ADD COLUMN delivery_qty INTEGER DEFAULT NULL",
                "ALTER TABLE historical_candles ADD COLUMN delivery_pct REAL DEFAULT NULL",
                "ALTER TABLE historical_candles ADD COLUMN adj_factor REAL DEFAULT 1.0",
            ):
                try:
                    cursor.execute(col_ddl)
                except sqlite3.OperationalError:
                    pass
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_hist_candles_sym_date 
                ON historical_candles(symbol, date)
            """)

            # Online News & Sentiment Cache
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS news_cache (
                    symbol TEXT,
                    url TEXT PRIMARY KEY,
                    title TEXT,
                    snippet TEXT,
                    source TEXT,
                    fetch_date TEXT,
                    sentiment_score REAL,
                    sentiment_label TEXT,
                    pub_date TEXT
                )
            """)
            try:
                cursor.execute("ALTER TABLE news_cache ADD COLUMN pub_date TEXT")
            except sqlite3.OperationalError:
                pass


            # Global Macro Metrics Cache
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS macro_cache (
                    indicator_name TEXT,
                    fetch_date TEXT,
                    value REAL,
                    unit TEXT,
                    summary TEXT,
                    pct_change REAL,
                    PRIMARY KEY (indicator_name, fetch_date)
                )
            """)
            try:
                cursor.execute("ALTER TABLE macro_cache ADD COLUMN pct_change REAL")
            except sqlite3.OperationalError:
                pass

            # Fundamentals Cache (yfinance .info is slow and flaky)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS fundamentals_cache (
                    symbol TEXT PRIMARY KEY,
                    fetched_at TEXT,
                    data TEXT
                )
            """)

            # Shared Common Market Context Bulletin Table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS shared_market_bulletin (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    sentiment_label TEXT,
                    macro_summary TEXT,
                    raw_indicators TEXT
                )
            """)

            # Agent Runs & Predictions Storage
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS agent_runs_cache (
                    run_id TEXT PRIMARY KEY,
                    symbol TEXT,
                    timestamp TEXT,
                    agent_name TEXT,
                    output_data TEXT
                )
            """)
            # Latest live/near-real-time quote per symbol (written by the quote poller)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS quotes (
                    symbol TEXT PRIMARY KEY,
                    ltp REAL,
                    prev_close REAL,
                    day_high REAL,
                    day_low REAL,
                    volume INTEGER,
                    vwap REAL DEFAULT NULL,
                    upper_circuit REAL DEFAULT NULL,
                    lower_circuit REAL DEFAULT NULL,
                    quote_ts TEXT,
                    fetched_at TEXT,
                    source TEXT
                )
            """)
            for col_ddl in (
                "ALTER TABLE quotes ADD COLUMN vwap REAL DEFAULT NULL",
                "ALTER TABLE quotes ADD COLUMN upper_circuit REAL DEFAULT NULL",
                "ALTER TABLE quotes ADD COLUMN lower_circuit REAL DEFAULT NULL",
            ):
                try:
                    cursor.execute(col_ddl)
                except sqlite3.OperationalError:
                    pass

            # Every verdict ever produced, later scored against actual prices (see tools/outcome_tracker.py)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS prediction_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    made_at TEXT,
                    as_of_date TEXT NOT NULL,
                    verdict TEXT,
                    confidence_pct INTEGER,
                    price_at_signal REAL,
                    entry_lo REAL,
                    entry_hi REAL,
                    target REAL,
                    stop REAL,
                    evidence_score REAL,
                    breakdown TEXT,
                    horizon_days INTEGER,
                    status TEXT DEFAULT 'OPEN',
                    resolved_at TEXT,
                    outcome_price REAL,
                    return_pct REAL,
                    model_version TEXT DEFAULT 'legacy',
                    split_adjusted_factor REAL DEFAULT 1.0,
                    UNIQUE(symbol, as_of_date)
                )
            """)
            for col_ddl in (
                "ALTER TABLE prediction_log ADD COLUMN model_version TEXT DEFAULT 'legacy'",
                "ALTER TABLE prediction_log ADD COLUMN split_adjusted_factor REAL DEFAULT 1.0",
            ):
                try:
                    cursor.execute(col_ddl)
                except sqlite3.OperationalError:
                    pass
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_prediction_status ON prediction_log(status)
            """)

            # One row per (symbol, session date): what the system said that day (verdict, stage, pattern, projection)
            cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='signal_snapshots'")
            snapshots_existed = cursor.fetchone() is not None
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS signal_snapshots (
                    symbol TEXT NOT NULL,
                    as_of_date TEXT NOT NULL,
                    recorded_at TEXT,
                    price REAL,
                    verdict TEXT,
                    confidence_pct REAL,
                    long_term_verdict TEXT,
                    chart_pattern TEXT,
                    setup_stage TEXT,
                    breakout_trigger REAL,
                    target REAL,
                    stop REAL,
                    upside_pct REAL,
                    readiness_score REAL,
                    projection_summary TEXT,
                    source TEXT DEFAULT 'analysis',
                    PRIMARY KEY (symbol, as_of_date)
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_signal_snapshots_date ON signal_snapshots(as_of_date)
            """)
            if not snapshots_existed:
                # Seed history from verdicts already logged before this table existed
                cursor.execute("""
                    INSERT OR IGNORE INTO signal_snapshots
                    (symbol, as_of_date, recorded_at, price, verdict, confidence_pct, target, stop, source)
                    SELECT symbol, as_of_date, made_at, price_at_signal, verdict, confidence_pct, target, stop, 'backfill'
                    FROM prediction_log
                """)

            # Dynamic LLM Sector & Industry Research (no static symbols.json)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sector_research_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sector_query TEXT NOT NULL,
                    normalized_sector TEXT,
                    model_used TEXT,
                    overview_json TEXT,
                    components_json TEXT,
                    status TEXT DEFAULT 'ready',
                    error_message TEXT,
                    created_at TEXT,
                    updated_at TEXT
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sector_value_chain_stocks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    company_name TEXT,
                    component_name TEXT,
                    role_tag TEXT,
                    rationale TEXT,
                    validated INTEGER DEFAULT 1,
                    fundamental_score REAL,
                    technical_score REAL,
                    composite_score REAL,
                    verdict TEXT,
                    quant_snapshot_json TEXT,
                    updated_at TEXT,
                    UNIQUE(run_id, symbol, component_name)
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_sector_stocks_run ON sector_value_chain_stocks(run_id)
            """)

            # Intraday OHLCV ticks (15m, 30m, 1h) for incremental missing-tick fetching
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS intraday_candles (
                    symbol TEXT NOT NULL,
                    interval TEXT NOT NULL,
                    dt TEXT NOT NULL,
                    open REAL,
                    high REAL,
                    low REAL,
                    close REAL,
                    volume INTEGER,
                    PRIMARY KEY (symbol, interval, dt)
                )
            """)

            # Stock Catalyst Early-Warning System
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS catalyst_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_hash TEXT UNIQUE NOT NULL,
                    symbol TEXT NOT NULL,
                    company_name TEXT,
                    source TEXT NOT NULL,
                    source_url TEXT,
                    announced_at TEXT,
                    title TEXT NOT NULL,
                    summary TEXT,
                    category TEXT NOT NULL,
                    deal_value_cr REAL,
                    annual_revenue_cr REAL,
                    total_score REAL NOT NULL,
                    tier TEXT NOT NULL,
                    score_breakdown_json TEXT,
                    pre_breakout_match INTEGER DEFAULT 0,
                    pre_breakout_signals_json TEXT,
                    created_at TEXT
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_catalyst_sym_date ON catalyst_events(symbol, announced_at)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_catalyst_tier_score ON catalyst_events(tier, total_score)")

            # Tiny key/value store (scheduler bookkeeping)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS kv_state (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TEXT
                )
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_agent_runs_sym_agent_ts
                ON agent_runs_cache(symbol, agent_name, timestamp)
            """)
            conn.commit()

    # --- Shared Market Bulletin API ---
    def get_latest_market_bulletin(self) -> Optional[Dict[str, Any]]:
        """Retrieves the latest common market context bulletin."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT timestamp, sentiment_label, macro_summary, raw_indicators
                FROM shared_market_bulletin
                ORDER BY id DESC LIMIT 1
            """)
            row = cursor.fetchone()
            if row:
                return {
                    "timestamp": row[0],
                    "sentiment_label": row[1],
                    "summary": row[2],
                    "raw_indicators": json.loads(row[3]) if row[3] else {}
                }
            return None

    def save_market_bulletin(self, sentiment_label: str, macro_summary: str, raw_indicators: Dict[str, Any]):
        """Saves a newly generated common market context bulletin."""
        now_str = datetime.now().isoformat()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO shared_market_bulletin (timestamp, sentiment_label, macro_summary, raw_indicators)
                VALUES (?, ?, ?, ?)
            """, (now_str, sentiment_label, macro_summary, self._safe_json_dumps(raw_indicators)))
            conn.commit()

    # --- Reliable Historical Candles Parquet / SQLite API ---
    def get_cached_candles(self, symbol: str, limit_days: int = 500) -> List[Dict[str, Any]]:
        """Retrieves split-adjusted historical candles (oldest first) from Parquet (`candles.parquet`)."""
        limit_days = max(1, int(limit_days))
        sym_u = symbol.upper().strip()
        if getattr(self, "parquet_store", None) and self.parquet_store.ready:
            try:
                pq_rows = self.parquet_store.get_symbol_candles(sym_u, limit_days=limit_days + 1)
                if pq_rows:
                    if len(pq_rows) > limit_days:
                        prev_close = float(pq_rows[0].get("CLOSE_PRICE") or 0.0)
                        pq_rows = pq_rows[1:]
                    else:
                        prev_close = float(pq_rows[0].get("CLOSE_PRICE") or 0.0)
                    result = []
                    for r in pq_rows:
                        c_val = float(r.get("CLOSE_PRICE") or 0.0)
                        result.append({
                            "SYMBOL": sym_u,
                            "DATE": r["DATE"],
                            "OPEN_PRICE": float(r.get("OPEN_PRICE") or c_val),
                            "HIGH_PRICE": float(r.get("HIGH_PRICE") or c_val),
                            "LOW_PRICE": float(r.get("LOW_PRICE") or c_val),
                            "CLOSE_PRICE": c_val,
                            "ADJ_CLOSE": c_val,
                            "PREV_CLOSE": prev_close,
                            "TTL_TRD_QNTY": int(r.get("VOLUME") or 0),
                            "VOLUME": int(r.get("VOLUME") or 0),
                            "DIVIDENDS": 0.0,
                            "SPLITS": 0.0,
                            "DELIVERY_QTY": (
                                int(round(int(r.get("VOLUME") or 0) * float(r["DELIVERY_PCT"]) / 100.0))
                                if r.get("DELIVERY_PCT") is not None
                                else None
                            ),
                            "DELIVERY_PCT": r.get("DELIVERY_PCT"),
                        })
                        prev_close = c_val
                    return result
            except Exception:
                pass
        with self._get_connection() as conn:
            cursor = conn.cursor()
            # Newest limit_days rows (+1 context row so the first returned row has a true PREV_CLOSE)
            cursor.execute("""
                SELECT date, open, high, low, close, adj_close, volume, dividends, splits, delivery_qty, delivery_pct
                FROM historical_candles
                WHERE symbol = ?
                ORDER BY date DESC
                LIMIT ?
            """, (sym_u, limit_days + 1))
            rows = cursor.fetchall()
        if not rows:
            return []
        rows.reverse()
        if len(rows) > limit_days:
            prev_close = float(rows[0][4] or 0.0)
            rows = rows[1:]
        else:
            prev_close = rows[0][4]

        result = []
        for r in rows:
            close_val = float(r[4] or 0.0)
            result.append({
                "SYMBOL": sym_u,
                "DATE": r[0],
                "OPEN_PRICE": float(r[1] or 0.0),
                "HIGH_PRICE": float(r[2] or 0.0),
                "LOW_PRICE": float(r[3] or 0.0),
                "CLOSE_PRICE": close_val,
                "ADJ_CLOSE": float(r[5] or close_val),
                "PREV_CLOSE": prev_close,
                "TTL_TRD_QNTY": int(r[6] or 0),
                "VOLUME": int(r[6] or 0),
                "DIVIDENDS": float(r[7] or 0.0),
                "SPLITS": float(r[8] or 0.0),
                "DELIVERY_QTY": int(r[9]) if r[9] is not None else None,
                "DELIVERY_PCT": float(r[10]) if r[10] is not None else None,
            })
            prev_close = close_val

        return result

    def save_historical_candles(self, records: List[Dict[str, Any]], replace_symbol: Optional[str] = None):
        """
        Writes corporate-action adjusted daily candles directly to Parquet (`candles.parquet`).
        Keeps SQLite `cache.db` strictly for ephemeral caching; only falls back to SQLite if DuckDB/Parquet is unavailable.
        """
        if getattr(self, "parquet_store", None) and self.parquet_store.available:
            self.parquet_store.upsert_records(records, replace_symbol=replace_symbol)
            return
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if replace_symbol:
                cursor.execute("DELETE FROM historical_candles WHERE symbol = ?", (replace_symbol.upper(),))
            cursor.executemany("""
                INSERT INTO historical_candles
                (symbol, date, open, high, low, close, adj_close, volume, dividends, splits, delivery_qty, delivery_pct)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, date) DO UPDATE SET
                    open = excluded.open,
                    high = excluded.high,
                    low = excluded.low,
                    close = excluded.close,
                    adj_close = excluded.adj_close,
                    volume = excluded.volume,
                    dividends = excluded.dividends,
                    splits = excluded.splits,
                    delivery_qty = COALESCE(excluded.delivery_qty, historical_candles.delivery_qty),
                    delivery_pct = COALESCE(excluded.delivery_pct, historical_candles.delivery_pct)
            """, [
                (
                    r["symbol"].upper(),
                    str(r["date"]),
                    float(r.get("open", 0.0)),
                    float(r.get("high", 0.0)),
                    float(r.get("low", 0.0)),
                    float(r.get("close", 0.0)),
                    float(r.get("adj_close", r.get("close", 0.0))),
                    int(r.get("volume", 0)),
                    float(r.get("dividends", 0.0)),
                    float(r.get("splits", 0.0)),
                    int(r["delivery_qty"]) if r.get("delivery_qty") is not None else None,
                    float(r["delivery_pct"]) if r.get("delivery_pct") is not None else None,
                )
                for r in records
            ])
            conn.commit()
        if getattr(self, "parquet_store", None) and self.parquet_store.available:
            try:
                self.parquet_store.upsert_records(records, replace_symbol=replace_symbol)
            except Exception:
                pass

    def update_delivery_data(self, records: List[Dict[str, Any]]) -> int:
        """
        Updates delivery_qty and delivery_pct on existing (symbol, date) rows.
        Returns the total count of matched rows updated.
        """
        if not records:
            return 0
        if getattr(self, "parquet_store", None) and self.parquet_store.available:
            pq_updated = self.parquet_store.update_delivery_data(records)
            if pq_updated > 0:
                return pq_updated
        rows_to_update = []
        for r in records:
            sym = str(r.get("symbol", "")).upper().strip()
            dt = str(r.get("date", "")).strip()
            if not sym or not dt:
                continue
            dqty = int(r["delivery_qty"]) if r.get("delivery_qty") is not None else None
            dpct = float(r["delivery_pct"]) if r.get("delivery_pct") is not None else None
            rows_to_update.append((dqty, dpct, sym, dt))
        if not rows_to_update:
            return 0
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.executemany("""
                UPDATE historical_candles
                SET delivery_qty = COALESCE(?, delivery_qty),
                    delivery_pct = COALESCE(?, delivery_pct)
                WHERE symbol = ? AND date = ?
            """, rows_to_update)
            updated = max(0, cursor.rowcount)
            conn.commit()
        return updated

    def get_latest_candle_date(self, symbol: str) -> Optional[str]:
        """Date (YYYY-MM-DD) of the newest stored candle for a symbol, or None. Cheap lookup."""
        sym_u = symbol.upper().strip()
        if getattr(self, "parquet_store", None) and self.parquet_store.ready:
            pq_dt = self.parquet_store.get_max_date(sym_u)
            if pq_dt:
                return pq_dt
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT MAX(date) FROM historical_candles WHERE symbol = ?", (sym_u,)
            ).fetchone()
        return row[0] if row and row[0] else None

    # Backwards compatibility shims
    def get_cached_bhavcopy_history(self, symbol: str, limit_days: int = 500) -> List[Dict[str, Any]]:
        return self.get_cached_candles(symbol, limit_days=limit_days)

    def save_bhavcopy_records(self, records: List[Dict[str, Any]]):
        return self.save_historical_candles(records)

    # --- News Cache API ---
    def get_cached_news(self, symbol: str, max_age_hours: int = 24) -> List[Dict[str, Any]]:
        """Retrieves cached news for a stock symbol if fetched within max_age_hours."""
        cutoff_date = (datetime.now() - timedelta(hours=max_age_hours)).isoformat()
        sym_u = symbol.upper().strip()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT url, title, snippet, source, fetch_date, sentiment_score, sentiment_label, COALESCE(pub_date, fetch_date)
                FROM news_cache
                WHERE symbol = ? AND fetch_date >= ?
                ORDER BY fetch_date DESC
            """, (sym_u, cutoff_date))
            rows = cursor.fetchall()
            return [
                {
                    "url": r[0], "title": r[1], "snippet": r[2], "source": r[3],
                    "fetch_date": r[4], "sentiment_score": r[5], "sentiment_label": r[6],
                    "pub_date": r[7]
                }
                for r in rows
            ]

    def get_all_cached_news(self, max_age_hours: int = 48) -> Dict[str, List[Dict[str, Any]]]:
        """Retrieves all cached news grouped by symbol within max_age_hours."""
        cutoff_date = (datetime.now() - timedelta(hours=max_age_hours)).isoformat()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT symbol, url, title, snippet, source, fetch_date, sentiment_score, sentiment_label, COALESCE(pub_date, fetch_date)
                FROM news_cache
                WHERE fetch_date >= ?
                ORDER BY symbol ASC, fetch_date DESC
            """, (cutoff_date,))
            rows = cursor.fetchall()
            result: Dict[str, List[Dict[str, Any]]] = {}
            for r in rows:
                sym = r[0]
                item = {
                    "symbol": sym, "url": r[1], "title": r[2], "snippet": r[3], "source": r[4],
                    "fetch_date": r[5], "sentiment_score": r[6], "sentiment_label": r[7],
                    "pub_date": r[8]
                }
                if sym not in result:
                    result[sym] = []
                result[sym].append(item)
            return result

    def save_news(self, symbol: str, news_items: List[Dict[str, Any]]):
        """Saves scraped news items into cache."""
        sym_u = symbol.upper().strip()
        now_str = datetime.now().isoformat()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            for item in news_items:
                url = item.get("url") or f"{symbol}_{hash(item.get('title', ''))}"
                pub_date = item.get("pub_date") or now_str
                cursor.execute("""
                    INSERT OR REPLACE INTO news_cache 
                    (symbol, url, title, snippet, source, fetch_date, sentiment_score, sentiment_label, pub_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    sym_u,
                    url,
                    item.get("title", ""),
                    item.get("snippet", ""),
                    item.get("source", "Web"),
                    now_str,
                    item.get("sentiment_score", 0.0),
                    item.get("sentiment_label", "Neutral"),
                    pub_date
                ))
            conn.commit()

    # --- Macro Cache API ---
    def get_cached_macro(self, max_age_hours: int = 12) -> List[Dict[str, Any]]:
        """Latest cached reading per indicator fetched within max_age_hours (no duplicates)."""
        cutoff_date = (datetime.now() - timedelta(hours=max_age_hours)).isoformat()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT m.indicator_name, m.fetch_date, m.value, m.unit, m.summary, m.pct_change
                FROM macro_cache m
                JOIN (
                    SELECT indicator_name, MAX(fetch_date) AS fd
                    FROM macro_cache
                    WHERE fetch_date >= ?
                    GROUP BY indicator_name
                ) latest ON latest.indicator_name = m.indicator_name AND latest.fd = m.fetch_date
            """, (cutoff_date,))
            rows = cursor.fetchall()
        return [
            {"indicator": r[0], "fetch_date": r[1], "value": r[2], "unit": r[3], "summary": r[4], "pct_change": r[5]}
            for r in rows
        ]

    def save_macro(self, macro_data: List[Dict[str, Any]]):
        now_str = datetime.now().isoformat()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.executemany("""
                INSERT OR REPLACE INTO macro_cache (indicator_name, fetch_date, value, unit, summary, pct_change)
                VALUES (?, ?, ?, ?, ?, ?)
            """, [
                (m["indicator"], now_str, m.get("value", 0.0), m.get("unit", ""), m.get("summary", ""), m.get("pct_change"))
                for m in macro_data
            ])
            conn.commit()

    # --- Fundamentals Cache API ---
    def get_cached_fundamentals(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Returns {'fetched_at': datetime, 'data': dict} or None. Caller decides freshness."""
        sym_u = symbol.upper().strip()
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT fetched_at, data FROM fundamentals_cache WHERE symbol = ?", (sym_u,)
            ).fetchone()
        if not row:
            return None
        try:
            return {"fetched_at": datetime.fromisoformat(row[0]), "data": json.loads(row[1])}
        except Exception:
            return None

    def save_fundamentals(self, symbol: str, data: Dict[str, Any]):
        sym_u = symbol.upper().strip()
        now_str = datetime.now().isoformat()
        with self._get_connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO fundamentals_cache (symbol, fetched_at, data) VALUES (?, ?, ?)",
                (sym_u, now_str, self._safe_json_dumps(data))
            )
            conn.commit()

    # --- Agent Runs Cache ---
    @staticmethod
    def _safe_json_dumps(data) -> str:
        """JSON-serialize data: NaN/Infinity ? null, bool ? int, other non-serializable ? str."""
        import math

        def _sanitize(obj):
            if isinstance(obj, float):
                return None if (math.isnan(obj) or math.isinf(obj)) else obj
            if isinstance(obj, dict):
                return {k: _sanitize(v) for k, v in obj.items()}
            if isinstance(obj, (list, tuple)):
                return [_sanitize(v) for v in obj]
            return obj

        def _default(obj):
            if isinstance(obj, bool):
                return int(obj)
            try:
                v = float(obj)
                return None if (math.isnan(v) or math.isinf(v)) else v
            except Exception:
                pass
            return str(obj)

        return json.dumps(_sanitize(data), default=_default)

    def save_agent_output(self, symbol: str, agent_name: str, output_data: Dict[str, Any]):
        sym_u = symbol.upper().strip()
        now_str = datetime.now().isoformat()
        run_id = f"{sym_u}_{agent_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT OR REPLACE INTO agent_runs_cache (run_id, symbol, timestamp, agent_name, output_data)
                VALUES (?, ?, ?, ?, ?)
            """, (run_id, sym_u, now_str, agent_name, self._safe_json_dumps(output_data)))
            conn.commit()

    def get_latest_agent_output(self, symbol: str, agent_name: str, max_age_hours: Optional[int] = 12) -> Optional[Dict[str, Any]]:
        sym_u = symbol.upper().strip()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if max_age_hours is not None:
                cutoff = (datetime.now() - timedelta(hours=max_age_hours)).isoformat()
                cursor.execute("""
                    SELECT output_data FROM agent_runs_cache
                    WHERE symbol = ? AND agent_name = ? AND timestamp >= ?
                    ORDER BY timestamp DESC LIMIT 1
                """, (sym_u, agent_name, cutoff))
            else:
                cursor.execute("""
                    SELECT output_data FROM agent_runs_cache
                    WHERE symbol = ? AND agent_name = ?
                    ORDER BY timestamp DESC LIMIT 1
                """, (sym_u, agent_name))
            row = cursor.fetchone()
            if row:
                return json.loads(row[0])
            return None

    _KNOWN_AGENTS = (
        "Historical Data RAG Agent",
        "Technical Analysis Agent",
        "News & Sentiment Agent",
        "Global Macro Agent",
        "Fundamental Analyst Agent",
        "Risk & Volatility Agent",
        "Master Prediction Synthesizer Agent",
    )

    def get_latest_agent_outputs_bulk(self, symbols: Optional[List[str]] = None) -> Dict[str, Dict[str, Dict[str, Any]]]:
        """
        Latest output of every agent for every symbol (or a filtered list of symbols) in ONE query.
        Returns {symbol: {agent_name: {"timestamp": iso, "output": dict}}}.
        """
        sym_list = [str(s).upper().strip() for s in (symbols or []) if s]
        with self._get_connection() as conn:
            if sym_list:
                placeholders = ",".join("?" for _ in sym_list)
                rows = conn.execute(f"""
                    SELECT a.symbol, a.agent_name, a.timestamp, a.output_data
                    FROM agent_runs_cache a
                    JOIN (
                        SELECT symbol, agent_name, MAX(timestamp) AS ts
                        FROM agent_runs_cache
                        WHERE symbol IN ({placeholders})
                        GROUP BY symbol, agent_name
                    ) m ON m.symbol = a.symbol AND m.agent_name = a.agent_name AND m.ts = a.timestamp
                """, sym_list).fetchall()
            else:
                rows = conn.execute("""
                    SELECT a.symbol, a.agent_name, a.timestamp, a.output_data
                    FROM agent_runs_cache a
                    JOIN (
                        SELECT symbol, agent_name, MAX(timestamp) AS ts
                        FROM agent_runs_cache
                        GROUP BY symbol, agent_name
                    ) m ON m.symbol = a.symbol AND m.agent_name = a.agent_name AND m.ts = a.timestamp
                """).fetchall()
        result: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for sym, agent, ts, blob in rows:
            try:
                result.setdefault(sym, {})[agent] = {"timestamp": ts, "output": json.loads(blob)}
            except Exception:
                continue
        return result

    def get_agent_runs_marker(self) -> str:
        """Newest agent-output timestamp; changes whenever any analysis is written (response-cache key)."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT MAX(timestamp) FROM agent_runs_cache").fetchone()
        return row[0] or ""

    def get_global_candle_date_marker(self) -> str:
        """Newest stored daily candle date across the entire universe."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT MAX(date) FROM historical_candles").fetchone()
        return str(row[0] or "") if row else ""

    # --- Live quotes API ---
    def save_quotes(self, quotes: List[Dict[str, Any]]):
        """Upsert latest quotes including Kite VWAP & circuit limits."""
        if not quotes:
            return
        now_str = datetime.now().isoformat()
        with self._get_connection() as conn:
            conn.executemany("""
                INSERT OR REPLACE INTO quotes
                (symbol, ltp, prev_close, day_high, day_low, volume, vwap, upper_circuit, lower_circuit, quote_ts, fetched_at, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, [
                (
                    q["symbol"].upper(), q.get("ltp"), q.get("prev_close"), q.get("day_high"), q.get("day_low"),
                    q.get("volume"), q.get("vwap"), q.get("upper_circuit"), q.get("lower_circuit"),
                    q.get("quote_ts"), now_str, q.get("source"),
                )
                for q in quotes
            ])
            conn.commit()

    def get_all_quotes(self) -> Dict[str, Dict[str, Any]]:
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT symbol, ltp, prev_close, day_high, day_low, volume, vwap, upper_circuit, lower_circuit, quote_ts, fetched_at, source FROM quotes"
            ).fetchall()
        keys = ("symbol", "ltp", "prev_close", "day_high", "day_low", "volume", "vwap", "upper_circuit", "lower_circuit", "quote_ts", "fetched_at", "source")
        return {r[0]: dict(zip(keys, r)) for r in rows}

    def get_candles_bulk_summary(
        self,
        symbols: Optional[List[str]] = None,
        limit_days: int = 260,
        sparkline_days: int = 25,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Reads candle summaries (25-bar sparkline, 52W high/low, latest close/date, prev_close) for all
        or selected symbols in a single Parquet/SQLite query instead of N per-symbol queries.
        """
        lim = max(25, int(limit_days))
        clean_syms = sorted({str(s).upper().strip() for s in symbols if str(s).strip()}) if symbols else None

        if getattr(self, "parquet_store", None) and self.parquet_store.ready:
            try:
                target_syms = clean_syms if clean_syms is not None else self.parquet_store.list_symbols()
                if target_syms:
                    pq_ohlcv = self.parquet_store.get_bulk_ohlcv(target_syms, limit_days=lim)
                    if pq_ohlcv:
                        pq_rows = []
                        for sym, candles in pq_ohlcv.items():
                            for c in reversed(candles):
                                pq_rows.append((sym, c["DATE"], c["HIGH_PRICE"], c["LOW_PRICE"], c["CLOSE_PRICE"]))
                        return self._aggregate_bulk_candle_rows(pq_rows, lim, sparkline_days)
            except Exception:
                pass

        apply_cutoff = lim < 1000 and (clean_syms is None or len(clean_syms) > 50)
        cutoff = (datetime.now() - timedelta(days=int(lim * 1.6) + 30)).strftime("%Y-%m-%d") if apply_cutoff else None
        with self._get_connection() as conn:
            if clean_syms is not None:
                if not clean_syms:
                    return {}
                out: Dict[str, Dict[str, Any]] = {}
                # SQLite host-parameter limit is 999 -> query in batches of 400
                for start in range(0, len(clean_syms), 400):
                    batch = clean_syms[start:start + 400]
                    placeholders = ",".join("?" for _ in batch)
                    if cutoff:
                        rows = conn.execute(
                            f"SELECT symbol, date, high, low, close FROM historical_candles "
                            f"WHERE symbol IN ({placeholders}) AND date >= ? ORDER BY symbol, date DESC",
                            (*batch, cutoff),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            f"SELECT symbol, date, high, low, close FROM historical_candles "
                            f"WHERE symbol IN ({placeholders}) ORDER BY symbol, date DESC",
                            tuple(batch),
                        ).fetchall()
                    out.update(self._aggregate_bulk_candle_rows(rows, lim, sparkline_days))
                return out
            if cutoff:
                rows = conn.execute(
                    "SELECT symbol, date, high, low, close FROM historical_candles WHERE date >= ? ORDER BY symbol, date DESC",
                    (cutoff,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT symbol, date, high, low, close FROM historical_candles ORDER BY symbol, date DESC"
                ).fetchall()
        return self._aggregate_bulk_candle_rows(rows, lim, sparkline_days)

    def get_candles_bulk_ohlcv(
        self,
        symbols: List[str],
        limit_days: int = 120,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Reads recent OHLCV candle dicts (oldest first) for a list of symbols in batched Parquet / SQLite queries.
        """
        clean_syms = sorted({str(s).upper().strip() for s in (symbols or []) if str(s).strip()})
        if not clean_syms:
            return {}
        lim = max(1, int(limit_days))
        out: Dict[str, List[Dict[str, Any]]] = {}

        if getattr(self, "parquet_store", None) and self.parquet_store.ready:
            try:
                pq_out = self.parquet_store.get_bulk_ohlcv(clean_syms, limit_days=lim)
                if pq_out:
                    out.update(pq_out)
                    missing = [s for s in clean_syms if s not in out]
                    if not missing:
                        return out
                    clean_syms = missing
            except Exception:
                pass

        apply_cutoff = lim < 1000 and len(clean_syms) > 50
        cutoff = (datetime.now() - timedelta(days=int(lim * 1.6) + 30)).strftime("%Y-%m-%d") if apply_cutoff else None
        with self._get_connection() as conn:
            for start in range(0, len(clean_syms), 400):
                batch = clean_syms[start:start + 400]
                placeholders = ",".join("?" for _ in batch)
                if cutoff:
                    rows = conn.execute(
                        f"SELECT symbol, date, open, high, low, close, volume, delivery_pct FROM historical_candles "
                        f"WHERE symbol IN ({placeholders}) AND date >= ? ORDER BY symbol, date DESC",
                        (*batch, cutoff),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"SELECT symbol, date, open, high, low, close, volume, delivery_pct FROM historical_candles "
                        f"WHERE symbol IN ({placeholders}) ORDER BY symbol, date DESC",
                        tuple(batch),
                    ).fetchall()
                grouped: Dict[str, List[tuple]] = {}
                for sym, dt, o, h, l, c, v, deliv in rows:
                    bucket = grouped.setdefault(sym, [])
                    if len(bucket) < lim:
                        bucket.append((dt, o, h, l, c, v, deliv))
                for sym, desc_rows in grouped.items():
                    desc_rows.reverse()
                    out[sym] = [
                        {
                            "DATE": r[0],
                            "OPEN_PRICE": float(r[1] or r[4] or 0.0),
                            "HIGH_PRICE": float(r[2] or r[4] or 0.0),
                            "LOW_PRICE": float(r[3] or r[4] or 0.0),
                            "CLOSE_PRICE": float(r[4] or 0.0),
                            "VOLUME": int(r[5] or 0),
                            "DELIVERY_PCT": (float(r[6]) if r[6] is not None else None),
                        }
                        for r in desc_rows
                    ]
        return out

    @staticmethod
    def _aggregate_bulk_candle_rows(rows, limit_days: int, sparkline_days: int) -> Dict[str, Dict[str, Any]]:
        summary: Dict[str, Dict[str, Any]] = {}
        grouped: Dict[str, List[tuple]] = {}
        for sym, d, h, l, c in rows:
            bucket = grouped.setdefault(sym, [])
            if len(bucket) < limit_days:
                bucket.append((d, h, l, c))

        for sym, desc_rows in grouped.items():
            # desc_rows is newest-first
            if not desc_rows:
                continue
            closes_desc = [float(r[3] or 0.0) for r in desc_rows]
            highs_52w = [float(r[1] or r[3] or 0.0) for r in desc_rows[:260]]
            lows_52w = [float(r[2] or r[3] or 0.0) for r in desc_rows[:260] if (r[2] or r[3])]
            highs_all = [float(r[1] or r[3] or 0.0) for r in desc_rows]
            spark = [round(x, 2) for x in reversed(closes_desc[:sparkline_days])]
            latest_c = round(closes_desc[0], 2) if closes_desc else None
            latest_d = str(desc_rows[0][0])[:10]
            prev_c = round(closes_desc[1], 2) if len(closes_desc) > 1 else latest_c

            ret_1y_pct = None
            ret_3y_pct = None
            drawdown_3y_pct = None
            if latest_c and latest_c > 0:
                if len(closes_desc) >= 200:
                    c_1y = closes_desc[min(251, len(closes_desc) - 1)]
                    if c_1y > 0:
                        ret_1y_pct = round(((latest_c - c_1y) / c_1y) * 100.0, 2)
                if len(closes_desc) >= 480:
                    c_3y = closes_desc[min(755, len(closes_desc) - 1)]
                    if c_3y > 0:
                        ret_3y_pct = round(((latest_c - c_3y) / c_3y) * 100.0, 2)
                if len(highs_all) >= 200:
                    h_3y = max(highs_all)
                    if h_3y > 0:
                        drawdown_3y_pct = round(((latest_c - h_3y) / h_3y) * 100.0, 2)

            summary[sym] = {
                "sparkline": spark,
                "latest_close": latest_c,
                "latest_date": latest_d,
                "prev_close": prev_c,
                "high_52w": round(max(highs_52w), 2) if highs_52w else None,
                "low_52w": round(min(lows_52w), 2) if lows_52w else None,
                "ret_1y_pct": ret_1y_pct,
                "ret_3y_pct": ret_3y_pct,
                "drawdown_3y_pct": drawdown_3y_pct,
            }
        return summary

    def get_cached_event_record(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Retrieves {'updated_at': iso, 'events_data': dict} for a symbol from SQLite."""
        sym_u = symbol.upper().strip()
        with self._get_connection() as conn:
            has_tbl = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='events_cache'"
            ).fetchone()
            if not has_tbl:
                return None
            row = conn.execute("SELECT updated_at, events_data FROM events_cache WHERE symbol = ?", (sym_u,)).fetchone()
            if not row:
                return None
            return {"updated_at": row[0], "events_data": json.loads(row[1])}

    def save_cached_event_record(self, symbol: str, events_data: Dict[str, Any]):
        """Stores corporate events for a symbol into SQLite."""
        sym_u = symbol.upper().strip()
        now_str = datetime.now().isoformat()
        with self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS events_cache (
                    symbol TEXT PRIMARY KEY,
                    updated_at TEXT,
                    events_data TEXT
                )
            """)
            conn.execute(
                "INSERT OR REPLACE INTO events_cache (symbol, updated_at, events_data) VALUES (?, ?, ?)",
                (sym_u, now_str, self._safe_json_dumps(events_data)),
            )
            conn.commit()

    def get_cached_events_bulk(self) -> Dict[str, Dict[str, Any]]:
        """Reads all cached corporate events in ONE query and strips expired event dates."""
        today = datetime.now().strftime("%Y-%m-%d")
        with self._get_connection() as conn:
            has_tbl = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='events_cache'"
            ).fetchone()
            if not has_tbl:
                return {}
            rows = conn.execute("SELECT symbol, events_data FROM events_cache").fetchall()

        result: Dict[str, Dict[str, Any]] = {}
        for sym, blob in rows:
            try:
                data = json.loads(blob)
            except Exception:
                continue
            if data.get("earnings_date") and str(data["earnings_date"]) < today:
                data["earnings_date"] = None
            if data.get("dividend_ex_date") and str(data["dividend_ex_date"]) < today:
                data["dividend_ex_date"] = None
                data["dividend_amount"] = None
                data["dividend_per_share"] = None
            if isinstance(data.get("upcoming_macro_catalysts"), list):
                data["upcoming_macro_catalysts"] = [
                    m for m in data["upcoming_macro_catalysts"] if str(m.get("date") or "") >= today
                ]
            result[str(sym).upper()] = data
        return result

    def prune_macro_history(self, keep_bulletins: int = 200, keep_days: int = 14) -> Dict[str, int]:
        """Bounds shared_market_bulletin and macro_cache table growth."""
        cutoff = (datetime.now() - timedelta(days=max(1, int(keep_days)))).isoformat()
        with self._get_connection() as conn:
            c1 = conn.execute(
                """
                DELETE FROM shared_market_bulletin
                WHERE id NOT IN (
                    SELECT id FROM shared_market_bulletin ORDER BY id DESC LIMIT ?
                )
                """,
                (max(1, int(keep_bulletins)),),
            )
            c2 = conn.execute(
                """
                DELETE FROM macro_cache
                WHERE fetch_date < ?
                  AND fetch_date NOT IN (
                    SELECT MAX(fetch_date) FROM macro_cache m2 WHERE m2.indicator_name = macro_cache.indicator_name
                  )
                """,
                (cutoff,),
            )
            conn.commit()
            return {"bulletins_pruned": max(0, c1.rowcount), "macro_rows_pruned": max(0, c2.rowcount)}

    # --- Prediction log API ---
    def log_prediction(self, rec: Dict[str, Any]):
        """
        Record a verdict. One row per (symbol, as_of_date): re-analysing the same day refreshes the row while it
        is still OPEN, but never rewrites an already-resolved prediction.
        """
        from tools import market_calendar
        made_at_val = rec.get("made_at") or market_calendar.now_ist().isoformat()
        model_ver = str(rec.get("model_version") or MODEL_VERSION)
        split_fac = float(rec.get("split_adjusted_factor") or 1.0)
        sym_u = rec["symbol"].upper().strip()
        as_of = str(rec["as_of_date"])
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO prediction_log
                (symbol, made_at, as_of_date, verdict, confidence_pct, price_at_signal, entry_lo, entry_hi,
                 target, stop, evidence_score, breakdown, horizon_days, model_version, split_adjusted_factor)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, as_of_date) DO UPDATE SET
                    made_at=excluded.made_at, verdict=excluded.verdict, confidence_pct=excluded.confidence_pct,
                    price_at_signal=excluded.price_at_signal, entry_lo=excluded.entry_lo, entry_hi=excluded.entry_hi,
                    target=excluded.target, stop=excluded.stop, evidence_score=excluded.evidence_score,
                    breakdown=excluded.breakdown, horizon_days=excluded.horizon_days,
                    model_version=excluded.model_version, split_adjusted_factor=excluded.split_adjusted_factor
                WHERE prediction_log.status = 'OPEN'
            """, (
                sym_u, made_at_val, as_of,
                rec.get("verdict"), rec.get("confidence_pct"), rec.get("price_at_signal"), rec.get("entry_lo"),
                rec.get("entry_hi"), rec.get("target"), rec.get("stop"), rec.get("evidence_score"),
                self._safe_json_dumps(rec.get("breakdown") or []), rec.get("horizon_days"),
                model_ver, split_fac,
            ))
            conn.commit()

    # --- Daily signal snapshot API (history of what the system said each session) ---
    def upsert_signal_snapshot(self, rec: Dict[str, Any]) -> None:
        """Store/refresh the system's call for (symbol, session date). Latest analysis of the day wins."""
        from tools import market_calendar
        sym_u = str(rec["symbol"]).upper().strip()
        as_of = str(rec["as_of_date"])[:10]
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO signal_snapshots
                (symbol, as_of_date, recorded_at, price, verdict, confidence_pct, long_term_verdict, chart_pattern,
                 setup_stage, breakout_trigger, target, stop, upside_pct, readiness_score, projection_summary, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'analysis')
                ON CONFLICT(symbol, as_of_date) DO UPDATE SET
                    recorded_at=excluded.recorded_at, price=excluded.price, verdict=excluded.verdict,
                    confidence_pct=excluded.confidence_pct, long_term_verdict=excluded.long_term_verdict,
                    chart_pattern=excluded.chart_pattern, setup_stage=excluded.setup_stage,
                    breakout_trigger=excluded.breakout_trigger, target=excluded.target, stop=excluded.stop,
                    upside_pct=excluded.upside_pct, readiness_score=excluded.readiness_score,
                    projection_summary=excluded.projection_summary, source='analysis'
            """, (
                sym_u, as_of, market_calendar.now_ist().isoformat(), rec.get("price"), rec.get("verdict"),
                rec.get("confidence_pct"), rec.get("long_term_verdict"), rec.get("chart_pattern"),
                rec.get("setup_stage"), rec.get("breakout_trigger"), rec.get("target"), rec.get("stop"),
                rec.get("upside_pct"), rec.get("readiness_score"), rec.get("projection_summary"),
            ))
            conn.commit()

    def get_signal_snapshots(
        self,
        since_date: Optional[str] = None,
        symbols: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM signal_snapshots WHERE 1=1"
        params: List[Any] = []
        if since_date:
            sql += " AND as_of_date >= ?"
            params.append(since_date)
        if symbols:
            sql += " AND symbol IN (%s)" % ",".join("?" * len(symbols))
            params.extend([s.upper().strip() for s in symbols])
        sql += " ORDER BY symbol, as_of_date"
        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def get_closes_since(self, since_date: str, symbols: Optional[List[str]] = None) -> Dict[str, List[Dict[str, Any]]]:
        """Daily OHLC per symbol from `since_date` (inclusive), oldest first. Used to score past snapshots."""
        sql = "SELECT symbol, date, open, high, low, close FROM historical_candles WHERE date >= ?"
        params: List[Any] = [since_date]
        if symbols:
            sql += " AND symbol IN (%s)" % ",".join("?" * len(symbols))
            params.extend([s.upper().strip() for s in symbols])
        sql += " ORDER BY symbol, date"
        out: Dict[str, List[Dict[str, Any]]] = {}
        with self._get_connection() as conn:
            for sym, d, o, h, l, c in conn.execute(sql, params).fetchall():
                out.setdefault(str(sym).upper(), []).append(
                    {"date": str(d)[:10], "open": o, "high": h, "low": l, "close": c}
                )
        return out

    def get_predictions(
        self,
        status: Optional[str] = None,
        model_version: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        sql = (
            "SELECT id, symbol, made_at, as_of_date, verdict, confidence_pct, price_at_signal, entry_lo, entry_hi, "
            "target, stop, evidence_score, horizon_days, status, resolved_at, outcome_price, return_pct, "
            "COALESCE(model_version, 'legacy'), COALESCE(split_adjusted_factor, 1.0) "
            "FROM prediction_log"
        )
        clauses: List[str] = []
        params_list: List[Any] = []
        if status == "RESOLVED":
            clauses.append("status != 'OPEN'")
        elif status:
            clauses.append("status = ?")
            params_list.append(status)
        if model_version:
            clauses.append("COALESCE(model_version, 'legacy') = ?")
            params_list.append(model_version)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY as_of_date, id"
        keys = (
            "id", "symbol", "made_at", "as_of_date", "verdict", "confidence_pct", "price_at_signal", "entry_lo",
            "entry_hi", "target", "stop", "evidence_score", "horizon_days", "status", "resolved_at",
            "outcome_price", "return_pct", "model_version", "split_adjusted_factor",
        )
        with self._get_connection() as conn:
            rows = conn.execute(sql, tuple(params_list)).fetchall()
        return [dict(zip(keys, r)) for r in rows]

    def rebase_open_predictions(
        self,
        symbol: str,
        factor: float,
        as_of_cutoff: Optional[str] = None,
    ) -> int:
        """
        Re-baselines price levels on OPEN predictions when corporate actions (splits/bonuses) rescale historical candles.
        """
        if factor is None or factor <= 0 or abs(factor - 1.0) <= 1e-4:
            return 0
        sym_u = symbol.upper().strip()
        sql = """
            UPDATE prediction_log
            SET price_at_signal = ROUND(price_at_signal * ?, 2),
                entry_lo = CASE WHEN entry_lo IS NOT NULL THEN ROUND(entry_lo * ?, 2) ELSE NULL END,
                entry_hi = CASE WHEN entry_hi IS NOT NULL THEN ROUND(entry_hi * ?, 2) ELSE NULL END,
                target = ROUND(target * ?, 2),
                stop = ROUND(stop * ?, 2),
                split_adjusted_factor = COALESCE(split_adjusted_factor, 1.0) * ?
            WHERE symbol = ? AND status = 'OPEN'
        """
        params: List[Any] = [factor, factor, factor, factor, factor, factor, sym_u]
        if as_of_cutoff:
            sql += " AND as_of_date <= ?"
            params.append(as_of_cutoff)
        with self._get_connection() as conn:
            cur = conn.execute(sql, tuple(params))
            conn.commit()
            return max(0, cur.rowcount)

    def resolve_prediction(self, prediction_id: int, status: str, outcome_price: Optional[float],
                           return_pct: Optional[float], resolved_at: Optional[str] = None):
        with self._get_connection() as conn:
            conn.execute(
                "UPDATE prediction_log SET status = ?, resolved_at = ?, outcome_price = ?, return_pct = ? "
                "WHERE id = ? AND status = 'OPEN'",
                (status, resolved_at or datetime.now().isoformat(), outcome_price, return_pct, prediction_id)
            )
            conn.commit()

    # --- Scheduler bookkeeping ---
    def get_state(self, key: str) -> Optional[str]:
        with self._get_connection() as conn:
            row = conn.execute("SELECT value FROM kv_state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_state(self, key: str, value: str):
        with self._get_connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO kv_state (key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, datetime.now().isoformat())
            )
            conn.commit()

    # --- Housekeeping ---
    def prune_agent_runs(self, keep_days: int = 7, vacuum: bool = False) -> int:
        """Delete agent outputs older than keep_days, always keeping the newest one per (symbol, agent)."""
        cutoff = (datetime.now() - timedelta(days=keep_days)).isoformat()
        with self._get_connection() as conn:
            cur = conn.execute("""
                DELETE FROM agent_runs_cache
                WHERE timestamp < ?
                  AND run_id NOT IN (
                    SELECT a.run_id FROM agent_runs_cache a
                    JOIN (SELECT symbol, agent_name, MAX(timestamp) AS ts FROM agent_runs_cache
                          GROUP BY symbol, agent_name) m
                      ON m.symbol = a.symbol AND m.agent_name = a.agent_name AND m.ts = a.timestamp
                  )
            """, (cutoff,))
            conn.commit()
            deleted = cur.rowcount
            if vacuum and deleted > 0:
                try:
                    conn.isolation_level = None
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    conn.execute("VACUUM")
                except sqlite3.Error:
                    pass
            return deleted

    # --- Dynamic Sector & Industry Research ---
    def _ensure_sector_tables(self, conn: sqlite3.Connection) -> None:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sector_research_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sector_query TEXT NOT NULL,
                normalized_sector TEXT,
                model_used TEXT,
                overview_json TEXT,
                components_json TEXT,
                status TEXT DEFAULT 'ready',
                error_message TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sector_value_chain_stocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                company_name TEXT,
                component_name TEXT,
                role_tag TEXT,
                rationale TEXT,
                validated INTEGER DEFAULT 1,
                fundamental_score REAL,
                technical_score REAL,
                composite_score REAL,
                verdict TEXT,
                quant_snapshot_json TEXT,
                updated_at TEXT,
                UNIQUE(run_id, symbol, component_name)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sector_stocks_run ON sector_value_chain_stocks(run_id)")

    def _sector_db_conn(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        return open_db(self.db_path)

    def create_sector_research_run(
        self,
        sector_query: str,
        normalized_sector: str = "",
        model_used: str = "",
        overview: Optional[Dict[str, Any]] = None,
        components: Optional[List[Dict[str, Any]]] = None,
        status: str = "ready",
        error_message: str = "",
    ) -> int:
        now = datetime.now().isoformat()
        with self._sector_db_conn() as conn:
            self._ensure_sector_tables(conn)
            cur = conn.execute(
                """
                INSERT INTO sector_research_runs (
                    sector_query, normalized_sector, model_used,
                    overview_json, components_json, status, error_message,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sector_query,
                    normalized_sector or sector_query,
                    model_used,
                    self._safe_json_dumps(overview or {}),
                    self._safe_json_dumps(components or []),
                    status,
                    error_message,
                    now,
                    now,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def save_sector_value_chain_stocks(self, run_id: int, stocks: List[Dict[str, Any]]) -> None:
        now = datetime.now().isoformat()
        with self._sector_db_conn() as conn:
            self._ensure_sector_tables(conn)
            conn.execute("DELETE FROM sector_value_chain_stocks WHERE run_id = ?", (run_id,))
            for s in stocks:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO sector_value_chain_stocks (
                        run_id, symbol, company_name, component_name, role_tag,
                        rationale, validated, fundamental_score, technical_score,
                        composite_score, verdict, quant_snapshot_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        str(s.get("symbol") or "").upper().strip(),
                        s.get("company_name") or "",
                        s.get("component_name") or "",
                        s.get("role_tag") or "challenger",
                        s.get("rationale") or "",
                        1 if s.get("validated", True) else 0,
                        s.get("fundamental_score"),
                        s.get("technical_score"),
                        s.get("composite_score"),
                        s.get("verdict") or "UNANALYZED",
                        self._safe_json_dumps(s.get("quant_snapshot") or {}),
                        now,
                    ),
                )
            conn.execute("UPDATE sector_research_runs SET updated_at = ? WHERE id = ?", (now, run_id))
            conn.commit()

    def list_sector_research_runs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._sector_db_conn() as conn:
            self._ensure_sector_tables(conn)
            rows = conn.execute(
                """
                SELECT r.id, r.sector_query, r.normalized_sector, r.model_used,
                       r.status, r.error_message, r.created_at, r.updated_at,
                       COUNT(s.id) AS stock_count,
                       MAX(s.composite_score) AS top_score
                FROM sector_research_runs r
                LEFT JOIN sector_value_chain_stocks s ON s.run_id = r.id
                GROUP BY r.id
                ORDER BY r.id DESC
                LIMIT ?
                """,
                (max(1, min(int(limit or 50), 200)),),
            ).fetchall()
        return [
            {
                "id": r[0],
                "sector_query": r[1],
                "normalized_sector": r[2],
                "model_used": r[3],
                "status": r[4],
                "error_message": r[5] or "",
                "created_at": r[6],
                "updated_at": r[7],
                "stock_count": r[8] or 0,
                "top_score": r[9],
            }
            for r in rows
        ]

    def get_sector_research_run(self, run_id: int) -> Optional[Dict[str, Any]]:
        with self._sector_db_conn() as conn:
            self._ensure_sector_tables(conn)
            r = conn.execute(
                """
                SELECT id, sector_query, normalized_sector, model_used,
                       overview_json, components_json, status, error_message,
                       created_at, updated_at
                FROM sector_research_runs
                WHERE id = ?
                """,
                (run_id,),
            ).fetchone()
            if not r:
                return None
            s_rows = conn.execute(
                """
                SELECT symbol, company_name, component_name, role_tag, rationale,
                       validated, fundamental_score, technical_score, composite_score,
                       verdict, quant_snapshot_json, updated_at
                FROM sector_value_chain_stocks
                WHERE run_id = ?
                ORDER BY COALESCE(composite_score, -999) DESC, id ASC
                """,
                (run_id,),
            ).fetchall()

        stocks = []
        for sr in s_rows:
            stocks.append({
                "symbol": sr[0],
                "company_name": sr[1],
                "component_name": sr[2],
                "role_tag": sr[3],
                "rationale": sr[4],
                "validated": bool(sr[5]),
                "fundamental_score": sr[6],
                "technical_score": sr[7],
                "composite_score": sr[8],
                "verdict": sr[9],
                "quant_snapshot": json.loads(sr[10]) if sr[10] else {},
                "updated_at": sr[11],
            })

        return {
            "id": r[0],
            "sector_query": r[1],
            "normalized_sector": r[2],
            "model_used": r[3],
            "overview": json.loads(r[4]) if r[4] else {},
            "components": json.loads(r[5]) if r[5] else [],
            "status": r[6],
            "error_message": r[7] or "",
            "created_at": r[8],
            "updated_at": r[9],
            "stocks": stocks,
        }

    def delete_sector_research_run(self, run_id: int) -> bool:
        with self._sector_db_conn() as conn:
            self._ensure_sector_tables(conn)
            conn.execute("DELETE FROM sector_value_chain_stocks WHERE run_id = ?", (run_id,))
            cur = conn.execute("DELETE FROM sector_research_runs WHERE id = ?", (run_id,))
            conn.commit()
            return cur.rowcount > 0

    # --- Incremental Intraday Ticks (15m, 30m, 1h) ---
    def _ensure_intraday_table(self, conn: sqlite3.Connection) -> None:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS intraday_candles (
                symbol TEXT NOT NULL,
                interval TEXT NOT NULL,
                dt TEXT NOT NULL,
                open REAL,
                high REAL,
                low REAL,
                close REAL,
                volume INTEGER,
                PRIMARY KEY (symbol, interval, dt)
            )
        """)

    def get_intraday_candles(self, symbol: str, interval: str, cutoff_dt: Optional[str] = None) -> List[Dict[str, Any]]:
        sym = symbol.upper().strip()
        with self._sector_db_conn() as conn:
            self._ensure_intraday_table(conn)
            if cutoff_dt:
                rows = conn.execute(
                    """
                    SELECT dt, open, high, low, close, volume
                    FROM intraday_candles
                    WHERE symbol = ? AND interval = ? AND dt >= ?
                    ORDER BY dt ASC
                    """,
                    (sym, interval, cutoff_dt),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT dt, open, high, low, close, volume
                    FROM intraday_candles
                    WHERE symbol = ? AND interval = ?
                    ORDER BY dt ASC
                    """,
                    (sym, interval),
                ).fetchall()
        return [
            {
                "DATE": r[0],
                "SYMBOL": sym,
                "OPEN_PRICE": r[1],
                "HIGH_PRICE": r[2],
                "LOW_PRICE": r[3],
                "CLOSE_PRICE": r[4],
                "VOLUME": r[5],
            }
            for r in rows
        ]

    def save_intraday_candles(self, symbol: str, interval: str, records: List[Dict[str, Any]]) -> None:
        if not records:
            return
        sym = symbol.upper().strip()
        with self._sector_db_conn() as conn:
            self._ensure_intraday_table(conn)
            conn.executemany(
                """
                INSERT OR REPLACE INTO intraday_candles
                (symbol, interval, dt, open, high, low, close, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        sym,
                        interval,
                        r["dt"],
                        float(r["open"]),
                        float(r["high"]),
                        float(r["low"]),
                        float(r["close"]),
                        int(r["volume"]),
                    )
                    for r in records
                ],
            )
            conn.commit()

    # --- Stock Catalyst Early-Warning System ---
    def _ensure_catalyst_table(self, conn: sqlite3.Connection) -> None:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS catalyst_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_hash TEXT UNIQUE NOT NULL,
                symbol TEXT NOT NULL,
                company_name TEXT,
                source TEXT NOT NULL,
                source_url TEXT,
                announced_at TEXT,
                title TEXT NOT NULL,
                summary TEXT,
                category TEXT NOT NULL,
                deal_value_cr REAL,
                annual_revenue_cr REAL,
                total_score REAL NOT NULL,
                tier TEXT NOT NULL,
                score_breakdown_json TEXT,
                pre_breakout_match INTEGER DEFAULT 0,
                pre_breakout_signals_json TEXT,
                created_at TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_catalyst_sym_date ON catalyst_events(symbol, announced_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_catalyst_tier_score ON catalyst_events(tier, total_score)")

    def save_catalyst_events(self, events: List[Dict[str, Any]]) -> int:
        if not events:
            return 0
        now = datetime.now().isoformat()
        saved = 0
        with self._sector_db_conn() as conn:
            self._ensure_catalyst_table(conn)
            for ev in events:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO catalyst_events (
                        event_hash, symbol, company_name, source, source_url, announced_at,
                        title, summary, category, deal_value_cr, annual_revenue_cr,
                        total_score, tier, score_breakdown_json,
                        pre_breakout_match, pre_breakout_signals_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ev["event_hash"],
                        str(ev["symbol"]).upper().strip(),
                        ev.get("company_name") or "",
                        ev.get("source") or "NSE",
                        ev.get("source_url") or "",
                        ev.get("announced_at") or now[:10],
                        ev["title"],
                        ev.get("summary") or "",
                        ev.get("category") or "ROUTINE",
                        ev.get("deal_value_cr"),
                        ev.get("annual_revenue_cr"),
                        float(ev.get("total_score", 0.0)),
                        ev.get("tier") or "C",
                        self._safe_json_dumps(ev.get("score_breakdown") or {}),
                        1 if ev.get("pre_breakout_match") else 0,
                        self._safe_json_dumps(ev.get("pre_breakout_signals") or []),
                        ev.get("created_at") or now,
                    ),
                )
                saved += 1
            conn.commit()
        return saved

    def get_catalyst_events(
        self,
        symbol: Optional[str] = None,
        tier: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        with self._sector_db_conn() as conn:
            self._ensure_catalyst_table(conn)
            clauses = []
            params: List[Any] = []
            if symbol:
                clauses.append("symbol = ?")
                params.append(symbol.upper().strip())
            if tier and tier.upper() in ("A", "B", "C"):
                clauses.append("tier = ?")
                params.append(tier.upper())
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(max(1, min(int(limit or 100), 500)))
            rows = conn.execute(
                f"""
                SELECT id, event_hash, symbol, company_name, source, source_url, announced_at,
                       title, summary, category, deal_value_cr, annual_revenue_cr,
                       total_score, tier, score_breakdown_json,
                       pre_breakout_match, pre_breakout_signals_json, created_at
                FROM catalyst_events
                {where}
                ORDER BY announced_at DESC, total_score DESC, id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [
            {
                "id": r[0],
                "event_hash": r[1],
                "symbol": r[2],
                "company_name": r[3],
                "source": r[4],
                "source_url": r[5],
                "announced_at": r[6],
                "title": r[7],
                "summary": r[8],
                "category": r[9],
                "deal_value_cr": r[10],
                "annual_revenue_cr": r[11],
                "total_score": r[12],
                "tier": r[13],
                "score_breakdown": json.loads(r[14]) if r[14] else {},
                "pre_breakout_match": bool(r[15]),
                "pre_breakout_signals": json.loads(r[16]) if r[16] else [],
                "created_at": r[17],
            }
            for r in rows
        ]

    def get_recent_catalyst_count(self, symbol: str, days: int = 30) -> int:
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        with self._sector_db_conn() as conn:
            self._ensure_catalyst_table(conn)
            row = conn.execute(
                "SELECT COUNT(*) FROM catalyst_events WHERE symbol = ? AND (announced_at >= ? OR created_at >= ?)",
                (symbol.upper().strip(), cutoff, cutoff),
            ).fetchone()
        return int(row[0] or 0) if row else 0

    def get_latest_catalyst_timestamp(self, symbol: str) -> Optional[str]:
        """Returns the latest created_at timestamp for a Tier A or B catalyst for this symbol."""
        with self._sector_db_conn() as conn:
            self._ensure_catalyst_table(conn)
            row = conn.execute(
                "SELECT MAX(created_at) FROM catalyst_events WHERE symbol = ? AND tier IN ('A', 'B')",
                (symbol.upper().strip(),),
            ).fetchone()
        return str(row[0]) if (row and row[0]) else None

    def get_catalyst_marker(self) -> str:
        """Lightweight marker combining max id & created_at across catalyst_events."""
        with self._sector_db_conn() as conn:
            self._ensure_catalyst_table(conn)
            row = conn.execute("SELECT MAX(id), MAX(created_at) FROM catalyst_events").fetchone()
        if not row or (row[0] is None and row[1] is None):
            return ""
        return f"{row[0] or 0}:{row[1] or ''}"
