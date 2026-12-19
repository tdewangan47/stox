"""
Trade Journal & Virtual Paper-Trading Engine (Strictly Local / Read-Only Advisory).

Tracks virtual or manually-logged trades in SQLite, computing net-of-cost P&L,
R-multiples, win rate, expectancy, and profit factor. Never touches any broker API.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import datetime
from typing import Any, Dict, List, Optional

import config
from tools.risk_tools import estimate_round_trip_cost_pct

DEFAULT_JOURNAL_DB = os.path.join(config.STORAGE_DIR, "trade_journal.db")


class TradeJournal:
    def __init__(self, db_path: str = DEFAULT_JOURNAL_DB) -> None:
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS journal_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL DEFAULT 'LONG',
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    target_price REAL,
                    quantity INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    exit_price REAL,
                    cost_pct REAL NOT NULL DEFAULT 0.38,
                    gross_pnl_rs REAL,
                    net_pnl_rs REAL,
                    r_multiple REAL,
                    strategy TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    closed_at TEXT
                )
                """
            )
            conn.commit()

    def open_trade(
        self,
        *,
        symbol: str,
        entry_price: float,
        stop_loss: float,
        quantity: int,
        target_price: Optional[float] = None,
        avg_turnover_cr: Optional[float] = None,
        strategy: str = "",
        notes: str = "",
    ) -> Dict[str, Any]:
        sym = str(symbol or "").upper().strip()
        if not sym or entry_price <= 0 or stop_loss <= 0 or quantity <= 0:
            raise ValueError("symbol, entry_price, stop_loss, and quantity must be positive")
        cost_pct = estimate_round_trip_cost_pct(avg_turnover_cr)
        now = datetime.now().isoformat(timespec="seconds")
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                INSERT INTO journal_trades
                    (symbol, direction, entry_price, stop_loss, target_price, quantity, status, cost_pct, strategy, notes, created_at)
                VALUES (?, 'LONG', ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?)
                """,
                (sym, float(entry_price), float(stop_loss), target_price, int(quantity), cost_pct, strategy, notes, now),
            )
            trade_id = cur.lastrowid
            conn.commit()
            row = conn.execute("SELECT * FROM journal_trades WHERE id = ?", (trade_id,)).fetchone()
            return dict(row)

    def close_trade(
        self,
        trade_id: int,
        exit_price: float,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        if exit_price <= 0:
            raise ValueError("exit_price must be positive")
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM journal_trades WHERE id = ?", (int(trade_id),)).fetchone()
            if not row:
                raise KeyError(f"Trade {trade_id} not found")
            t = dict(row)
            entry = float(t["entry_price"])
            sl = float(t["stop_loss"])
            qty = int(t["quantity"])
            cost_pct = float(t["cost_pct"] or 0.38)

            gross_pnl = (float(exit_price) - entry) * qty
            cost_rs = (entry * qty) * (cost_pct / 100.0)
            net_pnl = round(gross_pnl - cost_rs, 2)
            risk_rs = max(0.01, (entry - sl) * qty)
            r_mult = round(net_pnl / risk_rs, 2)

            merged_notes = t.get("notes") or ""
            if notes:
                merged_notes = f"{merged_notes} | {notes}".strip(" |")
            closed_at = datetime.now().isoformat(timespec="seconds")

            conn.execute(
                """
                UPDATE journal_trades
                SET status = 'CLOSED', exit_price = ?, gross_pnl_rs = ?, net_pnl_rs = ?,
                    r_multiple = ?, notes = ?, closed_at = ?
                WHERE id = ?
                """,
                (float(exit_price), round(gross_pnl, 2), net_pnl, r_mult, merged_notes, closed_at, int(trade_id)),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM journal_trades WHERE id = ?", (int(trade_id),)).fetchone()
            return dict(updated)

    def list_trades(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with closing(self._connect()) as conn:
            if status in ("OPEN", "CLOSED"):
                rows = conn.execute(
                    "SELECT * FROM journal_trades WHERE status = ? ORDER BY id DESC", (status,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM journal_trades ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]

    def summary(self) -> Dict[str, Any]:
        trades = self.list_trades()
        closed = [t for t in trades if t["status"] == "CLOSED"]
        open_trades = [t for t in trades if t["status"] == "OPEN"]

        if not closed:
            return {
                "total_trades": len(trades),
                "open_count": len(open_trades),
                "closed_count": 0,
                "win_rate_pct": 0.0,
                "avg_r_multiple": 0.0,
                "profit_factor": 0.0,
                "total_net_pnl_rs": 0.0,
            }

        wins = [t for t in closed if (t.get("net_pnl_rs") or 0.0) > 0]
        losses = [t for t in closed if (t.get("net_pnl_rs") or 0.0) <= 0]
        gross_win = sum(float(t.get("net_pnl_rs") or 0.0) for t in wins)
        gross_loss = abs(sum(float(t.get("net_pnl_rs") or 0.0) for t in losses))
        pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
        avg_r = round(sum(float(t.get("r_multiple") or 0.0) for t in closed) / len(closed), 2)
        total_pnl = round(sum(float(t.get("net_pnl_rs") or 0.0) for t in closed), 2)

        return {
            "total_trades": len(trades),
            "open_count": len(open_trades),
            "closed_count": len(closed),
            "win_rate_pct": round((len(wins) / len(closed)) * 100.0, 1),
            "avg_r_multiple": avg_r,
            "profit_factor": pf,
            "total_net_pnl_rs": total_pnl,
        }
