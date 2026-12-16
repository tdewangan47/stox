"""
Precomputed Stock Summary Read Model (`storage/stock_summaries.parquet`) powered by DuckDB.

Stores one flat, lightweight summary row per symbol so `GET /api/stocks?universe=catalog&summary=1`
and `GET /api/fundamental-picks` serve all 2,409+ stocks in milliseconds with zero Python
indicator/pattern recomputation on the HTTP request thread.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

try:
    import duckdb
except ImportError:
    duckdb = None  # type: ignore[assignment]

try:
    import pandas as pd
except ImportError:
    pd = None  # type: ignore[assignment]


_COLUMNS = (
    "symbol",
    "name",
    "sector",
    "sub_sector",
    "tags_json",
    "universes_json",
    "last_price",
    "verdict",
    "confidence_rating",
    "entry_zone",
    "target",
    "stop_loss",
    "holding_horizon",
    "chart_pattern",
    "upcoming_event",
    "fundamental_score",
    "technical_score",
    "composite_score",
    "analyzed_at",
    "model_version",
    "ml_win_prob",
    "ml_tier",
)

_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val) if val == val else None
    m = _NUM_RE.search(str(val).replace(",", ""))
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


def extract_summary_row(
    symbol: str,
    sym_meta: Optional[Dict[str, Any]] = None,
    synth_res: Optional[Dict[str, Any]] = None,
    analyzed_at: Optional[str] = None,
) -> Dict[str, Any]:
    """Builds a flat summary dict from symbol metadata + Master Prediction Synthesizer output."""
    sym_u = str(symbol or "").upper().strip()
    meta = sym_meta or {}
    res = synth_res or {}
    sig = res.get("structured_signal", {}) if isinstance(res, dict) else {}
    scores = res.get("scores", {}) if isinstance(res, dict) else {}

    lp = _safe_float(res.get("last_price"))
    fund_score = _safe_float(scores.get("fundamental_score") or res.get("fundamental_score"))
    tech_score = _safe_float(scores.get("technical_score") or res.get("technical_score"))
    comp_score = _safe_float(scores.get("composite_score") or res.get("composite_score") or res.get("evidence_score"))

    return {
        "symbol": sym_u,
        "name": str(meta.get("name") or res.get("company_name") or sym_u),
        "sector": str(meta.get("sector") or res.get("sector") or "Indian Equities"),
        "sub_sector": str(meta.get("sub_sector") or ""),
        "tags_json": json.dumps(meta.get("tags") or [], ensure_ascii=False),
        "universes_json": json.dumps(meta.get("universes") or ["catalog"], ensure_ascii=False),
        "last_price": lp,
        "verdict": str(sig.get("action_verdict") or ("PENDING" if not res else "HOLD")).upper(),
        "confidence_rating": str(sig.get("confidence_rating") or ""),
        "entry_zone": str(sig.get("when_to_buy_entry") or "N/A"),
        "target": str(sig.get("when_to_sell_target") or "N/A"),
        "stop_loss": str(sig.get("stop_loss") or "N/A"),
        "holding_horizon": str(sig.get("holding_horizon") or ""),
        "chart_pattern": str(sig.get("chart_patterns") or ""),
        "upcoming_event": str(sig.get("upcoming_events_note") or ""),
        "fundamental_score": fund_score,
        "technical_score": tech_score,
        "composite_score": comp_score,
        "analyzed_at": str(
            analyzed_at
            or res.get("timestamp")
            or res.get("as_of_date")
            or (datetime.now().isoformat() if res else "")
        ),
        "model_version": str(res.get("model_version") or ""),
        "ml_win_prob": _safe_float(sig.get("ml_win_prob")),
        "ml_tier": str(sig.get("ml_tier") or ""),
    }


class ParquetSummaryStore:
    """Thread-safe DuckDB + ZSTD Parquet read model for precomputed stock summaries."""

    def __init__(self, parquet_path: Optional[str] = None):
        if parquet_path is None:
            from config import STORAGE_DIR
            parquet_path = os.path.join(STORAGE_DIR, "stock_summaries.parquet")
        self.parquet_path = os.path.abspath(parquet_path)
        self._lock = threading.Lock()
        self._cache_mtime: float = -1.0
        self._cache_rows: List[Dict[str, Any]] = []

    @property
    def available(self) -> bool:
        return duckdb is not None and pd is not None

    @property
    def ready(self) -> bool:
        return self.available and os.path.exists(self.parquet_path) and os.path.getsize(self.parquet_path) > 0

    def _sql_path(self) -> str:
        return self.parquet_path.replace("\\", "/").replace("'", "''")

    def _write_rows_unlocked(self, rows: List[Dict[str, Any]]) -> int:
        os.makedirs(os.path.dirname(self.parquet_path), exist_ok=True)
        df = pd.DataFrame(rows, columns=list(_COLUMNS))
        for col in ("last_price", "fundamental_score", "technical_score", "composite_score", "ml_win_prob"):
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
        tmp_path = f"{self.parquet_path}.{os.getpid()}.tmp"
        tmp_sql = tmp_path.replace("\\", "/").replace("'", "''")
        con = duckdb.connect(":memory:")
        try:
            con.register("sum_df", df)
            con.execute(
                f"COPY (SELECT * FROM sum_df ORDER BY symbol ASC) "
                f"TO '{tmp_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)"
            )
        finally:
            con.close()
        os.replace(tmp_path, self.parquet_path)
        self._cache_mtime = -1.0
        self._cache_rows = []
        return len(rows)

    def _read_all_unlocked(self) -> List[Dict[str, Any]]:
        if not self.ready:
            return []
        try:
            mtime = os.path.getmtime(self.parquet_path)
        except OSError:
            return []
        if mtime == self._cache_mtime and self._cache_rows:
            return self._cache_rows

        pq_sql = self._sql_path()
        con = duckdb.connect(":memory:")
        try:
            cur = con.execute(
                f"SELECT * FROM read_parquet('{pq_sql}') ORDER BY symbol ASC"
            )
            col_names = [desc[0] for desc in cur.description]
            rows = cur.fetchall()
        finally:
            con.close()

        out: List[Dict[str, Any]] = []
        for r in rows:
            raw = dict(zip(col_names, r))
            d = {col: raw.get(col) for col in _COLUMNS}
            for k in ("last_price", "fundamental_score", "technical_score", "composite_score", "ml_win_prob"):
                v = d.get(k)
                d[k] = None if (v is None or v != v) else float(v)
            try:
                d["tags"] = json.loads(d.pop("tags_json") or "[]")
            except Exception:
                d["tags"] = []
            try:
                d["universes"] = json.loads(d.pop("universes_json") or "[]")
            except Exception:
                d["universes"] = []
            out.append(d)

        self._cache_mtime = mtime
        self._cache_rows = out
        return out

    def query_summaries(
        self,
        universe: Optional[str] = "catalog",
        search: Optional[str] = None,
        verdict: Optional[str] = None,
        tag: Optional[str] = None,
        sector: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Sub-millisecond filtered query over precomputed stock summaries."""
        with self._lock:
            rows = list(self._read_all_unlocked())
        if not rows:
            return []

        if universe and universe != "catalog":
            u_norm = str(universe).strip().lower()
            rows = [r for r in rows if u_norm in (r.get("universes") or [])]
        if verdict:
            v_u = str(verdict).strip().upper()
            rows = [r for r in rows if str(r.get("verdict") or "").upper() == v_u]
        if tag:
            t_l = str(tag).strip().lower()
            rows = [r for r in rows if any(str(x).lower() == t_l for x in (r.get("tags") or []))]
        if sector:
            s_l = str(sector).strip().lower()
            rows = [r for r in rows if s_l in str(r.get("sector") or "").lower()]
        if search:
            q_l = str(search).strip().lower()
            rows = [
                r for r in rows
                if q_l in str(r.get("symbol") or "").lower()
                or q_l in str(r.get("name") or "").lower()
                or q_l in str(r.get("sector") or "").lower()
            ]
        if offset and offset > 0:
            rows = rows[offset:]
        if limit and limit > 0:
            rows = rows[:limit]
        return rows

    def upsert_summary(self, row: Dict[str, Any]) -> bool:
        """Atomically upserts one stock's summary row into `stock_summaries.parquet`."""
        if not self.available:
            return False
        sym_u = str(row.get("symbol") or "").upper().strip()
        if not sym_u:
            return False

        with self._lock:
            existing = {}
            for r in self._read_all_unlocked():
                rec = dict(r)
                rec["tags_json"] = json.dumps(rec.pop("tags", []), ensure_ascii=False)
                rec["universes_json"] = json.dumps(rec.pop("universes", []), ensure_ascii=False)
                existing[rec["symbol"]] = rec
            existing[sym_u] = {col: row.get(col) for col in _COLUMNS}
            self._write_rows_unlocked(list(existing.values()))
        return True

    def backfill_from_cache(self, cache_mgr, symbol_store) -> int:
        """One-pass fast backfill of `stock_summaries.parquet` from `symbols.parquet` + `agent_runs_cache`."""
        if not self.available:
            return 0
        symbols = symbol_store.list_symbols(universe="catalog")
        if not symbols:
            return 0

        synth_map: Dict[str, tuple] = {}
        try:
            with cache_mgr._get_connection() as conn:
                rows = conn.execute("""
                    SELECT a.symbol, a.timestamp, a.output_data
                    FROM agent_runs_cache a
                    JOIN (
                        SELECT symbol, MAX(timestamp) AS ts
                        FROM agent_runs_cache
                        WHERE agent_name = 'Master Prediction Synthesizer Agent'
                        GROUP BY symbol
                    ) m ON m.symbol = a.symbol AND m.ts = a.timestamp
                    WHERE a.agent_name = 'Master Prediction Synthesizer Agent'
                """).fetchall()
            for sym, ts, blob in rows:
                if sym and blob:
                    try:
                        synth_map[str(sym).upper().strip()] = (ts, json.loads(blob))
                    except Exception:
                        pass
        except Exception:
            pass

        summary_rows = []
        for meta in symbols:
            sym_u = str(meta.get("symbol") or "").upper().strip()
            if not sym_u:
                continue
            ts, synth_res = synth_map.get(sym_u, (None, None))
            summary_rows.append(extract_summary_row(sym_u, sym_meta=meta, synth_res=synth_res, analyzed_at=ts))

        with self._lock:
            return self._write_rows_unlocked(summary_rows)


_DEFAULT_SUMMARY_STORE: Optional[ParquetSummaryStore] = None


def get_summary_store() -> ParquetSummaryStore:
    global _DEFAULT_SUMMARY_STORE
    if _DEFAULT_SUMMARY_STORE is None:
        _DEFAULT_SUMMARY_STORE = ParquetSummaryStore()
    return _DEFAULT_SUMMARY_STORE
