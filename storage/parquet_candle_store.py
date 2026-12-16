"""
Columnar OHLCV Candlestick Store backed by DuckDB + ZSTD Parquet.

Uses per-symbol partitioned Parquet files (`storage/candles/<SYMBOL>.parquet`)
so updating 1 stock writes only ~15 KB instead of rewriting the entire dataset,
while still supporting legacy monolithic `storage/candles.parquet` as a fallback.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
from typing import Any, Dict, List, Optional

try:
    import duckdb
except ImportError:
    duckdb = None  # type: ignore[assignment]

try:
    import pandas as pd
except ImportError:
    pd = None  # type: ignore[assignment]


_COLUMNS = ("symbol", "date", "open", "high", "low", "close", "volume", "delivery_pct")
_SAFE_NAME_RE = re.compile(r"[^A-Z0-9._-]+")


def _safe_symbol_filename(symbol: str) -> str:
    sym_u = str(symbol or "").upper().strip()
    safe = _SAFE_NAME_RE.sub("_", sym_u)
    return f"{safe}.parquet"


def _normalize_record(rec: Dict[str, Any]) -> Optional[tuple]:
    sym = str(rec.get("symbol") or rec.get("SYMBOL") or "").upper().strip()
    dt = str(rec.get("date") or rec.get("DATE") or "").strip()[:10]
    if not sym or not dt:
        return None
    c = float(rec.get("close") if rec.get("close") is not None else (rec.get("CLOSE_PRICE") or 0.0))
    o = float(rec.get("open") if rec.get("open") is not None else (rec.get("OPEN_PRICE") or c))
    h = float(rec.get("high") if rec.get("high") is not None else (rec.get("HIGH_PRICE") or c))
    l = float(rec.get("low") if rec.get("low") is not None else (rec.get("LOW_PRICE") or c))
    v = int(rec.get("volume") if rec.get("volume") is not None else (rec.get("VOLUME") or 0))
    deliv_raw = rec.get("delivery_pct") if "delivery_pct" in rec else rec.get("DELIVERY_PCT")
    deliv = float(deliv_raw) if deliv_raw is not None else None
    return (sym, dt, o, h, l, c, v, deliv)


def _sql_escape(path: str) -> str:
    return path.replace("\\", "/").replace("'", "''")


class ParquetCandleStore:
    """Thread-safe DuckDB + per-symbol ZSTD Parquet OHLCV store with atomic file replacement."""

    def __init__(self, parquet_path: str):
        self.parquet_path = os.path.abspath(parquet_path)
        self.candles_dir = os.path.join(os.path.dirname(self.parquet_path), "candles")
        self._write_lock = threading.Lock()

    @property
    def available(self) -> bool:
        return duckdb is not None and pd is not None

    @property
    def _legacy_ready(self) -> bool:
        return os.path.exists(self.parquet_path) and os.path.getsize(self.parquet_path) > 0

    @property
    def ready(self) -> bool:
        if not self.available:
            return False
        if os.path.isdir(self.candles_dir):
            try:
                with os.scandir(self.candles_dir) as it:
                    for entry in it:
                        if entry.name.endswith(".parquet") and entry.stat().st_size > 0:
                            return True
            except OSError:
                pass
        return self._legacy_ready

    def _symbol_path(self, symbol: str) -> str:
        return os.path.join(self.candles_dir, _safe_symbol_filename(symbol))

    def _write_symbol_df(self, sym_u: str, new_df: "pd.DataFrame", replace: bool = False) -> None:
        os.makedirs(self.candles_dir, exist_ok=True)
        sym_path = self._symbol_path(sym_u)
        tmp_path = f"{sym_path}.{os.getpid()}.tmp"
        tmp_sql = _sql_escape(tmp_path)

        con = duckdb.connect(":memory:")
        try:
            con.register("new_df", new_df)
            if not replace and os.path.exists(sym_path) and os.path.getsize(sym_path) > 0:
                pq_sql = _sql_escape(sym_path)
                con.execute(
                    f"""
                    COPY (
                        WITH old_rows AS (
                            SELECT symbol, date, open, high, low, close, volume, delivery_pct
                            FROM read_parquet('{pq_sql}')
                        ),
                        new_rows AS (
                            SELECT symbol, date, open, high, low, close, volume, delivery_pct
                            FROM new_df
                            QUALIFY row_number() OVER (PARTITION BY symbol, date ORDER BY date DESC) = 1
                        ),
                        merged AS (
                            SELECT
                                COALESCE(n.symbol, o.symbol) AS symbol,
                                COALESCE(n.date, o.date) AS date,
                                COALESCE(n.open, o.open) AS open,
                                COALESCE(n.high, o.high) AS high,
                                COALESCE(n.low, o.low) AS low,
                                COALESCE(n.close, o.close) AS close,
                                COALESCE(n.volume, o.volume) AS volume,
                                COALESCE(n.delivery_pct, o.delivery_pct) AS delivery_pct
                            FROM old_rows o
                            FULL OUTER JOIN new_rows n
                              ON o.symbol = n.symbol AND o.date = n.date
                        )
                        SELECT symbol, date, open, high, low, close, volume, delivery_pct
                        FROM merged
                        ORDER BY date ASC
                    ) TO '{tmp_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)
                    """
                )
            elif not replace and self._legacy_ready:
                # First partitioned write for this symbol: preserve full history from legacy candles.parquet
                leg_sql = _sql_escape(self.parquet_path)
                sym_lit = sym_u.replace("'", "''")
                con.execute(
                    f"""
                    COPY (
                        WITH merged AS (
                            SELECT symbol, date, open, high, low, close, volume, delivery_pct, 0 AS _prio
                            FROM read_parquet('{leg_sql}')
                            WHERE symbol = '{sym_lit}'
                            UNION ALL
                            SELECT symbol, date, open, high, low, close, volume, delivery_pct, 1 AS _prio
                            FROM new_df
                        )
                        SELECT symbol, date, open, high, low, close, volume, delivery_pct
                        FROM merged
                        QUALIFY row_number() OVER (PARTITION BY symbol, date ORDER BY _prio DESC) = 1
                        ORDER BY date ASC
                    ) TO '{tmp_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)
                    """
                )
            else:
                if new_df.empty:
                    if os.path.exists(sym_path):
                        os.remove(sym_path)
                    return
                con.execute(
                    f"""
                    COPY (
                        SELECT symbol, date, open, high, low, close, volume, delivery_pct
                        FROM new_df
                        QUALIFY row_number() OVER (PARTITION BY symbol, date ORDER BY date DESC) = 1
                        ORDER BY date ASC
                    ) TO '{tmp_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)
                    """
                )
        finally:
            con.close()
        os.replace(tmp_path, sym_path)

    def export_from_sqlite(self, sqlite_path: str) -> int:
        """
        Exports all rows from SQLite `historical_candles` into per-symbol ZSTD Parquet files.
        Returns the number of exported rows.
        """
        if not self.available or not os.path.exists(sqlite_path):
            return 0

        sconn = sqlite3.connect(sqlite_path, timeout=30.0)
        try:
            rows = sconn.execute(
                "SELECT symbol, date, open, high, low, close, volume, delivery_pct "
                "FROM historical_candles ORDER BY symbol, date"
            ).fetchall()
        finally:
            sconn.close()

        if not rows:
            return 0

        records = [
            {
                "symbol": r[0], "date": r[1], "open": r[2], "high": r[3],
                "low": r[4], "close": r[5], "volume": r[6], "delivery_pct": r[7],
            }
            for r in rows
        ]
        return self.upsert_records(records)

    def upsert_records(
        self,
        records: List[Dict[str, Any]],
        replace_symbol: Optional[str] = None,
    ) -> int:
        """
        Merges new/updated OHLCV candle records into per-symbol Parquet files atomically.
        Updating 1 stock touches only `storage/candles/<SYMBOL>.parquet` (~15 KB).
        """
        if not self.available:
            return 0

        grouped: Dict[str, List[tuple]] = {}
        for rec in (records or []):
            norm = _normalize_record(rec)
            if norm is not None:
                grouped.setdefault(norm[0], []).append(norm)

        rep_u = str(replace_symbol).upper().strip() if replace_symbol else None
        if rep_u and rep_u not in grouped:
            grouped[rep_u] = []

        if not grouped:
            return 0

        total_written = 0
        with self._write_lock:
            for sym_u, sym_rows in grouped.items():
                new_df = pd.DataFrame(sym_rows, columns=list(_COLUMNS))
                if not new_df.empty:
                    new_df["volume"] = new_df["volume"].astype("int64")
                    for col in ("open", "high", "low", "close", "delivery_pct"):
                        new_df[col] = pd.to_numeric(new_df[col], errors="coerce").astype("float64")
                self._write_symbol_df(sym_u, new_df, replace=(rep_u == sym_u))
                total_written += len(sym_rows)
        return total_written

    def get_bulk_ohlcv(
        self,
        symbols: List[str],
        limit_days: int = 120,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Vectorized DuckDB Parquet read returning {SYMBOL: [candle_dict, ...]} (oldest first).
        Reads only the requested symbols' partitioned Parquet files (with legacy fallback).
        """
        if not self.ready or not symbols:
            return {}

        clean_syms = sorted({str(s).upper().strip() for s in symbols if str(s).strip()})
        if not clean_syms:
            return {}
        lim = max(1, int(limit_days))

        part_files = []
        missing_syms = []
        for sym_u in clean_syms:
            p = self._symbol_path(sym_u)
            if os.path.exists(p) and os.path.getsize(p) > 0:
                part_files.append(_sql_escape(p))
            else:
                missing_syms.append(sym_u)

        rows = []
        con = duckdb.connect(":memory:")
        try:
            if part_files:
                file_list_sql = "[" + ", ".join(f"'{f}'" for f in part_files) + "]"
                rows.extend(
                    con.execute(
                        f"""
                        SELECT symbol, date, open, high, low, close, volume, delivery_pct
                        FROM read_parquet({file_list_sql})
                        QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY date DESC) <= ?
                        ORDER BY symbol, date ASC
                        """,
                        [lim],
                    ).fetchall()
                )
            if missing_syms and self._legacy_ready:
                pq_sql = _sql_escape(self.parquet_path)
                sym_df = pd.DataFrame({"symbol": missing_syms})
                con.register("target_syms", sym_df)
                rows.extend(
                    con.execute(
                        f"""
                        SELECT p.symbol, p.date, p.open, p.high, p.low, p.close, p.volume, p.delivery_pct
                        FROM read_parquet('{pq_sql}') p
                        INNER JOIN target_syms t ON p.symbol = t.symbol
                        QUALIFY row_number() OVER (PARTITION BY p.symbol ORDER BY p.date DESC) <= ?
                        ORDER BY p.symbol, p.date ASC
                        """,
                        [lim],
                    ).fetchall()
                )
        finally:
            con.close()

        out: Dict[str, List[Dict[str, Any]]] = {}
        for sym, dt, o, h, l, c, v, deliv in rows:
            c_val = float(c or 0.0)
            out.setdefault(sym, []).append({
                "DATE": str(dt),
                "OPEN_PRICE": float(o if o is not None else c_val),
                "HIGH_PRICE": float(h if h is not None else c_val),
                "LOW_PRICE": float(l if l is not None else c_val),
                "CLOSE_PRICE": c_val,
                "VOLUME": int(v or 0),
                "DELIVERY_PCT": (float(deliv) if deliv is not None and deliv == deliv else None),
            })
        return out

    def get_symbol_candles(self, symbol: str, limit_days: int = 500) -> List[Dict[str, Any]]:
        sym_u = str(symbol).upper().strip()
        if not sym_u:
            return []
        return self.get_bulk_ohlcv([sym_u], limit_days=limit_days).get(sym_u, [])

    def list_symbols(self) -> List[str]:
        """Returns sorted list of symbols present in partitioned Parquet files."""
        syms = set()
        if os.path.isdir(self.candles_dir):
            try:
                with os.scandir(self.candles_dir) as it:
                    for entry in it:
                        if entry.name.endswith(".parquet") and entry.stat().st_size > 0:
                            syms.add(entry.name[:-8].upper())
            except OSError:
                pass
        return sorted(syms)

    def get_max_date(self, symbol: Optional[str] = None) -> Optional[str]:
        """Returns the latest YYYY-MM-DD date for a symbol or across the store."""
        if not self.ready:
            return None
        con = duckdb.connect(":memory:")
        try:
            if symbol:
                sym_u = str(symbol).upper().strip()
                p = self._symbol_path(sym_u)
                if os.path.exists(p) and os.path.getsize(p) > 0:
                    row = con.execute(f"SELECT MAX(date) FROM read_parquet('{_sql_escape(p)}')").fetchone()
                    return str(row[0]) if row and row[0] else None
                if self._legacy_ready:
                    sym_lit = sym_u.replace("'", "''")
                    row = con.execute(
                        f"SELECT MAX(date) FROM read_parquet('{_sql_escape(self.parquet_path)}') WHERE symbol = '{sym_lit}'"
                    ).fetchone()
                    return str(row[0]) if row and row[0] else None
                return None
            if os.path.isdir(self.candles_dir):
                glob_sql = _sql_escape(os.path.join(self.candles_dir, "*.parquet"))
                row = con.execute(f"SELECT MAX(date) FROM read_parquet('{glob_sql}')").fetchone()
                if row and row[0]:
                    return str(row[0])
            if self._legacy_ready:
                row = con.execute(f"SELECT MAX(date) FROM read_parquet('{_sql_escape(self.parquet_path)}')").fetchone()
                return str(row[0]) if row and row[0] else None
            return None
        except Exception:
            return None
        finally:
            con.close()

    def update_delivery_data(self, records: List[Dict[str, Any]]) -> int:
        """
        Updates delivery_pct on existing (symbol, date) rows in per-symbol Parquet files.
        Returns the total count of matched rows updated.
        """
        if not self.available or not records:
            return 0
        grouped: Dict[str, Dict[str, float]] = {}
        for r in records:
            sym = str(r.get("symbol", "")).upper().strip()
            dt = str(r.get("date", "")).strip()
            dpct = r.get("delivery_pct")
            if not sym or not dt or dpct is None:
                continue
            try:
                grouped.setdefault(sym, {})[dt] = float(dpct)
            except (TypeError, ValueError):
                continue
        if not grouped:
            return 0

        updated = 0
        with self._write_lock:
            for sym_u, dt_map in grouped.items():
                sym_path = self._symbol_path(sym_u)
                if not (os.path.exists(sym_path) and os.path.getsize(sym_path) > 0):
                    continue
                tmp_path = f"{sym_path}.{os.getpid()}.tmp"
                pq_sql = _sql_escape(sym_path)
                tmp_sql = _sql_escape(tmp_path)
                upd_df = pd.DataFrame(
                    [(sym_u, dt, val) for dt, val in dt_map.items()],
                    columns=["symbol", "date", "new_delivery_pct"],
                )
                con = duckdb.connect(":memory:")
                try:
                    con.register("upd_df", upd_df)
                    cnt_row = con.execute(
                        f"""
                        SELECT COUNT(*)
                        FROM read_parquet('{pq_sql}') p
                        INNER JOIN upd_df u ON p.symbol = u.symbol AND p.date = u.date
                        """
                    ).fetchone()
                    matched = int(cnt_row[0]) if cnt_row and cnt_row[0] else 0
                    if matched <= 0:
                        continue
                    con.execute(
                        f"""
                        COPY (
                            SELECT
                                p.symbol, p.date, p.open, p.high, p.low, p.close, p.volume,
                                COALESCE(u.new_delivery_pct, p.delivery_pct) AS delivery_pct
                            FROM read_parquet('{pq_sql}') p
                            LEFT JOIN upd_df u ON p.symbol = u.symbol AND p.date = u.date
                            ORDER BY p.date ASC
                        ) TO '{tmp_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)
                        """
                    )
                finally:
                    con.close()
                os.replace(tmp_path, sym_path)
                updated += matched
        return updated
