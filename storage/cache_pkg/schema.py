"""SQLite DDL schema initialization for CacheManager."""

import sqlite3


def init_schema(conn: sqlite3.Connection) -> None:
    """Create tables, indexes, and idempotent column migrations on ``conn``."""
    cursor = conn.cursor()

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
