"""
Columnar OHLCV Candlestick Store backed by DuckDB + ZSTD Parquet.

Keeps SQLite (`storage/cache.db`) free for metadata, agent runs, and scheduler state
while serving bulk and single-symbol OHLCV candle reads directly from a sorted,
compressed Parquet file with zero SQLite lock contention.
"""

from __future__ import annotations

import os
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


class ParquetCandleStore:
    """Thread-safe DuckDB + Parquet OHLCV store with atomic file replacement."""

    def __init__(self, parquet_path: str):
        self.parquet_path = os.path.abspath(parquet_path)
        self._write_lock = threading.Lock()

    @property
    def available(self) -> bool:
        return duckdb is not None and pd is not None

    @property
    def ready(self) -> bool:
        return self.available and os.path.exists(self.parquet_path) and os.path.getsize(self.parquet_path) > 0

    def _parquet_sql_path(self) -> str:
        return self.parquet_path.replace("\\", "/").replace("'", "''")

    def export_from_sqlite(self, sqlite_path: str) -> int:
        """
        Exports all rows from SQLite `historical_candles` into a sorted, ZSTD-compressed
        Parquet file atomically. Returns the number of exported rows.
        """
        if not self.available or not os.path.exists(sqlite_path):
            return 0

        os.makedirs(os.path.dirname(self.parquet_path), exist_ok=True)
        with self._write_lock:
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

            df = pd.DataFrame(rows, columns=list(_COLUMNS))
            df["symbol"] = df["symbol"].astype(str).str.upper().str.strip()
            df["date"] = df["date"].astype(str).str.slice(0, 10)
            for col in ("open", "high", "low", "close"):
                df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0).astype("float64")
            df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype("int64")
            df["delivery_pct"] = pd.to_numeric(df["delivery_pct"], errors="coerce").astype("float64")

            tmp_path = f"{self.parquet_path}.{os.getpid()}.tmp"
            tmp_sql = tmp_path.replace("\\", "/").replace("'", "''")
            con = duckdb.connect(":memory:")
            try:
                con.register("src_df", df)
                con.execute(
                    f"COPY (SELECT * FROM src_df ORDER BY symbol, date) "
                    f"TO '{tmp_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)"
                )
            finally:
                con.close()
            os.replace(tmp_path, self.parquet_path)
            return len(rows)

    def upsert_records(
        self,
        records: List[Dict[str, Any]],
        replace_symbol: Optional[str] = None,
    ) -> int:
        """
        Merges new/updated OHLCV candle records into `candles.parquet` atomically.
        """
        if not self.available:
            return 0

        norm_rows = [r for r in (_normalize_record(rec) for rec in (records or [])) if r is not None]
        if not norm_rows and not replace_symbol:
            return 0

        os.makedirs(os.path.dirname(self.parquet_path), exist_ok=True)
        with self._write_lock:
            new_df = pd.DataFrame(norm_rows, columns=list(_COLUMNS))
            if not new_df.empty:
                new_df["volume"] = new_df["volume"].astype("int64")
                for col in ("open", "high", "low", "close", "delivery_pct"):
                    new_df[col] = pd.to_numeric(new_df[col], errors="coerce").astype("float64")

            tmp_path = f"{self.parquet_path}.{os.getpid()}.tmp"
            tmp_sql = tmp_path.replace("\\", "/").replace("'", "''")
            con = duckdb.connect(":memory:")
            try:
                con.register("new_df", new_df)
                if self.ready:
                    pq_sql = self._parquet_sql_path()
                    where_old = ""
                    if replace_symbol:
                        rep = str(replace_symbol).upper().strip().replace("'", "''")
                        where_old = f"WHERE symbol <> '{rep}'"
                    con.execute(
                        f"""
                        COPY (
                            WITH merged AS (
                                SELECT symbol, date, open, high, low, close, volume, delivery_pct, 0 AS _prio
                                FROM read_parquet('{pq_sql}')
                                {where_old}
                                UNION ALL
                                SELECT symbol, date, open, high, low, close, volume, delivery_pct, 1 AS _prio
                                FROM new_df
                            )
                            SELECT symbol, date, open, high, low, close, volume, delivery_pct
                            FROM merged
                            QUALIFY row_number() OVER (PARTITION BY symbol, date ORDER BY _prio DESC) = 1
                            ORDER BY symbol, date
                        ) TO '{tmp_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)
                        """
                    )
                else:
                    if new_df.empty:
                        return 0
                    con.execute(
                        f"""
                        COPY (
                            SELECT symbol, date, open, high, low, close, volume, delivery_pct
                            FROM new_df
                            QUALIFY row_number() OVER (PARTITION BY symbol, date ORDER BY date DESC) = 1
                            ORDER BY symbol, date
                        ) TO '{tmp_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)
                        """
                    )
            finally:
                con.close()
            os.replace(tmp_path, self.parquet_path)
            return len(norm_rows)

    def get_bulk_ohlcv(
        self,
        symbols: List[str],
        limit_days: int = 120,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Vectorized DuckDB Parquet read returning {SYMBOL: [candle_dict, ...]} (oldest first).
        """
        if not self.ready or not symbols:
            return {}

        clean_syms = sorted({str(s).upper().strip() for s in symbols if str(s).strip()})
        if not clean_syms:
            return {}
        lim = max(1, int(limit_days))
        pq_sql = self._parquet_sql_path()

        con = duckdb.connect(":memory:")
        try:
            sym_df = pd.DataFrame({"symbol": clean_syms})
            con.register("target_syms", sym_df)
            rows = con.execute(
                f"""
                SELECT p.symbol, p.date, p.open, p.high, p.low, p.close, p.volume, p.delivery_pct
                FROM read_parquet('{pq_sql}') p
                INNER JOIN target_syms t ON p.symbol = t.symbol
                QUALIFY row_number() OVER (PARTITION BY p.symbol ORDER BY p.date DESC) <= ?
                ORDER BY p.symbol, p.date ASC
                """,
                [lim],
            ).fetchall()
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
