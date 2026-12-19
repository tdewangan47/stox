"""SQLite cache maintenance: pruning expired rows and vacuuming."""

import sqlite3
from datetime import datetime, timedelta
from typing import Any, Callable, Dict


def prune_expired_and_vacuum(
    conn_factory: Callable[[], sqlite3.Connection],
    max_age_days: int = 30,
    vacuum: bool = True,
) -> Dict[str, Any]:
    """
    Safely and idempotently prune expired/stale rows from ephemeral cache tables
    older than max_age_days, then optionally checkpoint WAL and VACUUM.
    Never raises on busy/locked DB; returns per-table deleted counts and vacuumed status.
    """
    days = max(1, int(max_age_days))
    cutoff_iso = (datetime.now() - timedelta(days=days)).isoformat()
    cutoff_date = cutoff_iso[:10]

    table_queries = [
        (
            "agent_runs_cache",
            """
            DELETE FROM agent_runs_cache
            WHERE timestamp < ?
              AND run_id NOT IN (
                SELECT a.run_id FROM agent_runs_cache a
                JOIN (
                    SELECT symbol, agent_name, MAX(timestamp) AS ts
                    FROM agent_runs_cache
                    GROUP BY symbol, agent_name
                ) m
                  ON m.symbol = a.symbol AND m.agent_name = a.agent_name AND m.ts = a.timestamp
              )
            """,
            (cutoff_iso,),
        ),
        (
            "news_cache",
            "DELETE FROM news_cache WHERE fetch_date IS NOT NULL AND fetch_date < ?",
            (cutoff_date,),
        ),
        (
            "macro_cache",
            """
            DELETE FROM macro_cache
            WHERE fetch_date IS NOT NULL AND fetch_date < ?
              AND fetch_date NOT IN (
                SELECT MAX(fetch_date) FROM macro_cache m2
                WHERE m2.indicator_name = macro_cache.indicator_name
              )
            """,
            (cutoff_iso,),
        ),
        (
            "shared_market_bulletin",
            """
            DELETE FROM shared_market_bulletin
            WHERE timestamp IS NOT NULL AND timestamp < ?
              AND id NOT IN (
                SELECT id FROM shared_market_bulletin ORDER BY id DESC LIMIT 1
              )
            """,
            (cutoff_iso,),
        ),
        (
            "intraday_candles",
            "DELETE FROM intraday_candles WHERE dt < ?",
            (cutoff_date,),
        ),
        (
            "quotes",
            "DELETE FROM quotes WHERE fetched_at IS NOT NULL AND fetched_at < ?",
            (cutoff_iso,),
        ),
        (
            "fundamentals_cache",
            "DELETE FROM fundamentals_cache WHERE fetched_at IS NOT NULL AND fetched_at < ?",
            (cutoff_iso,),
        ),
    ]

    summary: Dict[str, Any] = {tbl: 0 for tbl, _, _ in table_queries}
    total_deleted = 0
    vacuumed = False

    try:
        with conn_factory() as conn:
            for tbl, sql, params in table_queries:
                try:
                    cur = conn.execute(sql, params)
                    deleted = max(0, int(cur.rowcount or 0))
                    summary[tbl] = deleted
                    total_deleted += deleted
                except sqlite3.Error:
                    summary[tbl] = 0
            conn.commit()

            if vacuum:
                try:
                    conn.isolation_level = None
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    conn.execute("VACUUM")
                    vacuumed = True
                except sqlite3.Error:
                    vacuumed = False
    except sqlite3.Error:
        vacuumed = False

    summary["total_deleted"] = total_deleted
    summary["vacuumed"] = vacuumed
    return summary
