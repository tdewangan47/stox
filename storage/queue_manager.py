"""
Persistent Background Queue Manager backed by SQLite (`storage/cache.db`).
Tracks per-symbol analysis queue state (pending, in_progress, completed, failed).
"""

import os
from typing import Dict, Any, Optional, List

from config import CACHE_DB_PATH
from storage.cache_manager import open_db


class QueueManager:
    def __init__(self, db_path: str = CACHE_DB_PATH):
        self.db_path = db_path
        self._init_sqlite_queue()

    def _init_sqlite_queue(self):
        """Initializes SQLite persistent queue table."""
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        with open_db(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS persistent_stock_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT UNIQUE,
                    company_name TEXT,
                    sector TEXT,
                    status TEXT DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("UPDATE persistent_stock_queue SET status = 'pending' WHERE status = 'in_progress'")
            conn.commit()

    def reset_queue(self, symbols_list: Optional[List[Dict[str, Any]]] = None):
        """Resets the queue so target symbols are pending again for a new run."""
        self._init_sqlite_queue()
        with open_db(self.db_path) as conn:
            cursor = conn.cursor()
            if symbols_list:
                for item in symbols_list:
                    symbol = str(item.get("symbol", "")).upper().strip()
                    if not symbol:
                        continue
                    company_name = item.get("name", "")
                    sector = item.get("sector", "")
                    cursor.execute("""
                        INSERT INTO persistent_stock_queue (symbol, company_name, sector, status)
                        VALUES (?, ?, ?, 'pending')
                        ON CONFLICT(symbol) DO UPDATE SET status = 'pending', company_name = excluded.company_name, sector = excluded.sector
                    """, (symbol, company_name, sector))
            else:
                cursor.execute("UPDATE persistent_stock_queue SET status = 'pending'")
            conn.commit()

    def enqueue_symbols(self, symbols_list: List[Dict[str, Any]], force: bool = False):
        """Pushes target symbols into queue, skipping already completed items unless forced."""
        if force:
            self.reset_queue(symbols_list)
            return

        self._init_sqlite_queue()
        with open_db(self.db_path) as conn:
            cursor = conn.cursor()
            for item in symbols_list:
                symbol = str(item.get("symbol", "")).upper().strip()
                if not symbol:
                    continue
                company_name = item.get("name", "")
                sector = item.get("sector", "")
                cursor.execute("""
                    INSERT OR IGNORE INTO persistent_stock_queue (symbol, company_name, sector, status)
                    VALUES (?, ?, ?, 'pending')
                """, (symbol, company_name, sector))
            conn.commit()

    def dequeue_symbol(self, symbols_filter: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
        """Pops the next pending stock symbol task from queue (optionally filtered by symbol names)."""
        self._init_sqlite_queue()
        with open_db(self.db_path) as conn:
            cursor = conn.cursor()
            if symbols_filter:
                placeholders = ",".join("?" * len(symbols_filter))
                cursor.execute(f"""
                    SELECT id, symbol, company_name, sector FROM persistent_stock_queue
                    WHERE status = 'pending' AND UPPER(symbol) IN ({placeholders})
                    ORDER BY id ASC LIMIT 1
                """, [s.upper() for s in symbols_filter])
            else:
                cursor.execute("""
                    SELECT id, symbol, company_name, sector FROM persistent_stock_queue
                    WHERE status = 'pending'
                    ORDER BY id ASC LIMIT 1
                """)
            row = cursor.fetchone()
            if row:
                task_id, symbol, company_name, sector = row
                cursor.execute("UPDATE persistent_stock_queue SET status = 'in_progress' WHERE id = ?", (task_id,))
                conn.commit()
                return {"symbol": symbol, "name": company_name, "sector": sector, "_task_id": task_id}
            return None

    def mark_completed(self, symbol: str, task_id: Optional[int] = None):
        """Marks a stock symbol analysis task as completed."""
        symbol = symbol.upper().strip()
        self._init_sqlite_queue()
        with open_db(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE persistent_stock_queue SET status = 'completed' WHERE symbol = ?", (symbol,))
            conn.commit()

    def mark_failed(self, symbol: str, task_id: Optional[int] = None):
        """Marks a stock symbol analysis task as failed/timed-out."""
        symbol = symbol.upper().strip()
        self._init_sqlite_queue()
        with open_db(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE persistent_stock_queue SET status = 'failed' WHERE symbol = ?", (symbol,))
            conn.commit()

    def remove_symbol(self, symbol: str):
        """Removes a symbol from queue tracking."""
        symbol = symbol.upper().strip()
        self._init_sqlite_queue()
        with open_db(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM persistent_stock_queue WHERE symbol = ?", (symbol,))
            conn.commit()

    def get_symbol_statuses(self) -> Dict[str, str]:
        """Returns a mapping of symbol -> queue status ('pending', 'in_progress', 'completed')."""
        statuses = {}
        self._init_sqlite_queue()
        with open_db(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT symbol, status FROM persistent_stock_queue")
            for sym, stat in cursor.fetchall():
                statuses[sym.upper()] = stat
        return statuses

    def get_queue_status(self) -> Dict[str, Any]:
        """Returns statistics on pending and completed queue items."""
        self._init_sqlite_queue()
        with open_db(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT status, COUNT(*) FROM persistent_stock_queue GROUP BY status")
            counts = dict(cursor.fetchall())
            return {
                "engine": "SQLite Persistent Queue",
                "pending": counts.get("pending", 0),
                "in_progress": counts.get("in_progress", 0),
                "completed": counts.get("completed", 0),
                "failed": counts.get("failed", 0),
            }
