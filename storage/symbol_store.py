"""
Parquet-backed Symbol Universe Store (`storage/symbols.parquet`) powered by DuckDB.

Replaces legacy `symbols.json`, `symbols_midcap_250.json`, `symbols_nse_all.json`,
and `symbols_nse_catalog.json` with a single ZSTD-compressed Parquet table.
"""

from __future__ import annotations

import json
import os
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
    "exchange",
    "tags",
    "universes",
    "updated_at",
)

# Normalize universe aliases so callers can pass any historical name
_UNIVERSE_ALIASES = {
    "curated": "curated",
    "watchlist": "curated",
    "default": "curated",
    "midcap250": "midcap250",
    "midcap100": "midcap250",
    "midcap": "midcap250",
    "all_nse": "all_nse",
    "nifty100": "all_nse",
    "largecap": "all_nse",
    "catalog": "catalog",
    "nse_catalog": "catalog",
    "all": "catalog",
}


def normalize_universe(universe: Optional[str]) -> str:
    if not universe:
        return "curated"
    return _UNIVERSE_ALIASES.get(str(universe).strip().lower(), str(universe).strip().lower())


def _parse_json_list(val: Any) -> List[str]:
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            pass
    return []


class ParquetSymbolStore:
    """Thread-safe DuckDB + ZSTD Parquet store for all NSE stock symbols & universes."""

    def __init__(self, parquet_path: Optional[str] = None):
        if parquet_path is None:
            from config import SYMBOLS_PARQUET_PATH
            parquet_path = SYMBOLS_PARQUET_PATH
        self.parquet_path = os.path.abspath(parquet_path)
        self._lock = threading.Lock()
        self._cache_mtime: float = -1.0
        self._cache_rows: List[Dict[str, Any]] = []
        self._cache_by_symbol: Dict[str, Dict[str, Any]] = {}

    @property
    def available(self) -> bool:
        return duckdb is not None and pd is not None

    @property
    def ready(self) -> bool:
        return self.available and os.path.exists(self.parquet_path) and os.path.getsize(self.parquet_path) > 0

    def _sql_path(self) -> str:
        return self.parquet_path.replace("\\", "/").replace("'", "''")

    def _read_all_unlocked(self) -> List[Dict[str, Any]]:
        if not self.ready:
            return []
        try:
            mtime = os.path.getmtime(self.parquet_path)
        except OSError:
            return []
        if mtime == self._cache_mtime and self._cache_rows:
            return [dict(r, tags=list(r["tags"]), universes=list(r["universes"])) for r in self._cache_rows]

        pq_sql = self._sql_path()
        con = duckdb.connect(":memory:")
        try:
            rows = con.execute(
                f"SELECT symbol, name, sector, sub_sector, exchange, tags, universes, updated_at "
                f"FROM read_parquet('{pq_sql}') ORDER BY symbol ASC"
            ).fetchall()
        finally:
            con.close()

        parsed: List[Dict[str, Any]] = []
        for sym, name, sector, sub_sector, exchange, tags, universes, updated_at in rows:
            sym_u = str(sym or "").upper().strip()
            if not sym_u:
                continue
            parsed.append({
                "symbol": sym_u,
                "name": str(name or sym_u),
                "sector": str(sector or "Indian Equities"),
                "sub_sector": str(sub_sector or ""),
                "exchange": str(exchange or "NSE"),
                "tags": _parse_json_list(tags),
                "universes": _parse_json_list(universes),
                "updated_at": str(updated_at or ""),
            })
        self._cache_mtime = mtime
        self._cache_rows = parsed
        self._cache_by_symbol = {r["symbol"]: r for r in parsed}
        return [dict(r, tags=list(r["tags"]), universes=list(r["universes"])) for r in parsed]

    def _write_all_unlocked(self, records: List[Dict[str, Any]]) -> int:
        os.makedirs(os.path.dirname(self.parquet_path), exist_ok=True)
        now_iso = datetime.now().isoformat()
        rows = []
        seen = set()
        for r in sorted(records, key=lambda x: str(x.get("symbol", "")).upper().strip()):
            sym_u = str(r.get("symbol", "")).upper().strip()
            if not sym_u or sym_u in seen:
                continue
            seen.add(sym_u)
            tags = sorted({str(t).strip() for t in _parse_json_list(r.get("tags")) if str(t).strip()})
            univs = sorted({normalize_universe(u) for u in _parse_json_list(r.get("universes")) if str(u).strip()})
            rows.append((
                sym_u,
                str(r.get("name") or sym_u).strip(),
                str(r.get("sector") or "Indian Equities").strip(),
                str(r.get("sub_sector") or "").strip(),
                str(r.get("exchange") or "NSE").strip(),
                json.dumps(tags, ensure_ascii=False),
                json.dumps(univs, ensure_ascii=False),
                str(r.get("updated_at") or now_iso),
            ))

        df = pd.DataFrame(rows, columns=list(_COLUMNS))
        tmp_path = f"{self.parquet_path}.{os.getpid()}.tmp"
        tmp_sql = tmp_path.replace("\\", "/").replace("'", "''")
        con = duckdb.connect(":memory:")
        try:
            con.register("sym_df", df)
            con.execute(
                f"COPY (SELECT * FROM sym_df ORDER BY symbol ASC) "
                f"TO '{tmp_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)"
            )
        finally:
            con.close()
        os.replace(tmp_path, self.parquet_path)
        self._cache_mtime = -1.0
        self._cache_rows = []
        self._cache_by_symbol = {}
        return len(rows)

    def list_symbols(
        self,
        universe: Optional[str] = "curated",
        tag: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Returns symbol dicts filtered by universe ('curated', 'midcap250', 'all_nse', 'catalog') and optional tag."""
        with self._lock:
            all_rows = self._read_all_unlocked()
        if not all_rows:
            return []

        norm_u = normalize_universe(universe) if universe else "catalog"
        if norm_u == "catalog":
            out = all_rows
        else:
            out = [r for r in all_rows if norm_u in r.get("universes", [])]

        if tag:
            tag_l = str(tag).strip().lower()
            out = [r for r in out if any(t.lower() == tag_l for t in r.get("tags", []))]
        return out

    def get_symbol(self, symbol: str) -> Optional[Dict[str, Any]]:
        sym_u = str(symbol or "").upper().strip()
        if not sym_u:
            return None
        with self._lock:
            self._read_all_unlocked()
            rec = self._cache_by_symbol.get(sym_u)
            if rec is None:
                return None
            return dict(rec, tags=list(rec["tags"]), universes=list(rec["universes"]))

    def count(self, universe: Optional[str] = None) -> int:
        return len(self.list_symbols(universe=universe or "catalog"))

    def upsert_symbols_bulk(
        self,
        records: List[Dict[str, Any]],
        universe: Optional[str] = None,
        replace_universe: bool = False,
    ) -> int:
        """Merges symbol records into `symbols.parquet`. Optionally tags them with `universe`."""
        norm_u = normalize_universe(universe) if universe else None
        now_iso = datetime.now().isoformat()

        with self._lock:
            existing = {r["symbol"]: r for r in self._read_all_unlocked()}
            if replace_universe and norm_u and norm_u != "catalog":
                for rec in existing.values():
                    rec["universes"] = [u for u in rec.get("universes", []) if u != norm_u]

            for item in records or []:
                sym_u = str(item.get("symbol", "")).upper().strip()
                if not sym_u:
                    continue
                cur = existing.get(sym_u, {
                    "symbol": sym_u,
                    "name": sym_u,
                    "sector": "Indian Equities",
                    "sub_sector": "",
                    "exchange": "NSE",
                    "tags": [],
                    "universes": [],
                    "updated_at": now_iso,
                })
                if item.get("name") and (cur["name"] == sym_u or norm_u == "curated" or not cur["name"]):
                    cur["name"] = str(item["name"]).strip()
                if item.get("sector") and (cur["sector"] in ("", "Indian Equities") or norm_u == "curated"):
                    cur["sector"] = str(item["sector"]).strip()
                if item.get("sub_sector"):
                    cur["sub_sector"] = str(item["sub_sector"]).strip()
                if item.get("exchange"):
                    cur["exchange"] = str(item["exchange"]).strip()

                merged_tags = set(_parse_json_list(cur.get("tags")))
                merged_tags.update(_parse_json_list(item.get("tags")))
                cur["tags"] = sorted(merged_tags)

                merged_univs = set(_parse_json_list(cur.get("universes")))
                merged_univs.update(normalize_universe(u) for u in _parse_json_list(item.get("universes")))
                if norm_u:
                    merged_univs.add(norm_u)
                merged_univs.add("catalog")
                cur["universes"] = sorted(merged_univs)
                cur["updated_at"] = now_iso
                existing[sym_u] = cur

            return self._write_all_unlocked(list(existing.values()))

    def upsert_symbol(self, record: Dict[str, Any], universe: str = "curated") -> bool:
        self.upsert_symbols_bulk([record], universe=universe, replace_universe=False)
        return True

    def remove_symbol(self, symbol: str, universe: Optional[str] = "curated") -> bool:
        """Removes a symbol from a specific universe (or completely if universe='catalog' or None)."""
        sym_u = str(symbol or "").upper().strip()
        if not sym_u:
            return False
        norm_u = normalize_universe(universe) if universe else "catalog"
        with self._lock:
            existing = {r["symbol"]: r for r in self._read_all_unlocked()}
            if sym_u not in existing:
                return False
            if norm_u == "catalog":
                del existing[sym_u]
            else:
                univs = [u for u in existing[sym_u].get("universes", []) if u != norm_u]
                if not univs:
                    del existing[sym_u]
                else:
                    existing[sym_u]["universes"] = univs
            self._write_all_unlocked(list(existing.values()))
            return True

    def update_tags(
        self,
        symbols: List[str],
        add_tags: Optional[List[str]] = None,
        remove_tags: Optional[List[str]] = None,
        set_tags: Optional[List[str]] = None,
    ) -> int:
        targets = {str(s).upper().strip() for s in (symbols or []) if str(s).strip()}
        if not targets:
            return 0
        updated = 0
        with self._lock:
            all_rows = self._read_all_unlocked()
            for r in all_rows:
                if r["symbol"] not in targets:
                    continue
                if set_tags is not None:
                    new_tags = sorted({str(t).strip() for t in set_tags if str(t).strip()})
                else:
                    cur = set(r.get("tags", []))
                    for t in (add_tags or []):
                        if str(t).strip():
                            cur.add(str(t).strip())
                    rem_l = {str(t).strip().lower() for t in (remove_tags or []) if str(t).strip()}
                    new_tags = sorted(t for t in cur if t.lower() not in rem_l)
                r["tags"] = new_tags
                r["updated_at"] = datetime.now().isoformat()
                updated += 1
            if updated:
                self._write_all_unlocked(all_rows)
        return updated

    def delete_tag(self, tag: str) -> int:
        tag_l = str(tag or "").strip().lower()
        if not tag_l:
            return 0
        updated = 0
        with self._lock:
            all_rows = self._read_all_unlocked()
            for r in all_rows:
                before = r.get("tags", [])
                after = [t for t in before if t.lower() != tag_l]
                if len(after) != len(before):
                    r["tags"] = after
                    r["updated_at"] = datetime.now().isoformat()
                    updated += 1
            if updated:
                self._write_all_unlocked(all_rows)
        return updated


_DEFAULT_STORE: Optional[ParquetSymbolStore] = None


def get_symbol_store() -> ParquetSymbolStore:
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = ParquetSymbolStore()
    return _DEFAULT_STORE
