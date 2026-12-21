"""
SQLite-backed Linear Symbol Universe Store (`stocks` table in `storage/cache.db`).

Stores all 2,400+ NSE stocks linearly in SQLite with an `active` flag (default 1)
so users can disable stocks from being analysed by default.

On first start (when the `stocks` table is empty — e.g. on a fresh machine without
an existing DB), it automatically seeds from:
  1. `storage/symbols.parquet` (if present and DuckDB is installed), or
  2. `data/nse_symbols_seed.csv` (committed static seed catalog).
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

try:
    import duckdb
except ImportError:
    duckdb = None  # type: ignore[assignment]


# Normalize universe aliases so callers can pass any historical name
_UNIVERSE_ALIASES = {
    "curated": "curated",
    "watchlist": "curated",
    "default": "catalog",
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
        return "catalog"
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


def _default_seed_csv_path() -> str:
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(repo_root, "data", "nse_symbols_seed.csv")


class SQLiteSymbolStore:
    """Thread-safe SQLite linear store for all NSE stock symbols with active/disabled toggle."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        parquet_path: Optional[str] = None,
        seed_csv_path: Optional[str] = None,
    ):
        if db_path is None:
            from config import CACHE_DB_PATH
            db_path = CACHE_DB_PATH
        if parquet_path is None:
            from config import SYMBOLS_PARQUET_PATH
            parquet_path = SYMBOLS_PARQUET_PATH
        self.db_path = os.path.abspath(db_path)
        self.parquet_path = os.path.abspath(parquet_path)
        self.seed_csv_path = os.path.abspath(seed_csv_path or _default_seed_csv_path())
        self._lock = threading.Lock()
        self._initialized = False
        self._ensure_initialized()

    @property
    def available(self) -> bool:
        return True

    @property
    def ready(self) -> bool:
        return self._initialized and os.path.exists(self.db_path)

    def _connect(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        # WAL is unsafe on WSL /mnt/* (9P) mounts due to missing mmap locking; use DELETE there
        _jmode = "DELETE" if self.db_path.startswith("/mnt/") else "WAL"
        try:
            conn.execute(f"PRAGMA journal_mode={_jmode};")
        except sqlite3.OperationalError:
            pass
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        return conn

    def _ensure_initialized(self) -> None:
        with self._lock:
            if self._initialized:
                return
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS stocks (
                        symbol TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        sector TEXT NOT NULL DEFAULT 'Indian Equities',
                        sub_sector TEXT NOT NULL DEFAULT '',
                        exchange TEXT NOT NULL DEFAULT 'NSE',
                        tags TEXT NOT NULL DEFAULT '[]',
                        universes TEXT NOT NULL DEFAULT '["catalog"]',
                        active INTEGER NOT NULL DEFAULT 1,
                        updated_at TEXT NOT NULL,
                        about TEXT NOT NULL DEFAULT '',
                        industry TEXT NOT NULL DEFAULT '',
                        competitors TEXT NOT NULL DEFAULT '[]',
                        market_share TEXT NOT NULL DEFAULT '',
                        market_cap_cr REAL,
                        headquarters TEXT NOT NULL DEFAULT '',
                        website TEXT NOT NULL DEFAULT '',
                        employees INTEGER,
                        key_executive TEXT NOT NULL DEFAULT '',
                        profile_updated_at TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                # Safe migration for existing databases missing the new profile columns
                existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(stocks)").fetchall()}
                profile_migrations = [
                    ("about", "TEXT NOT NULL DEFAULT ''"),
                    ("industry", "TEXT NOT NULL DEFAULT ''"),
                    ("competitors", "TEXT NOT NULL DEFAULT '[]'"),
                    ("market_share", "TEXT NOT NULL DEFAULT ''"),
                    ("market_cap_cr", "REAL"),
                    ("headquarters", "TEXT NOT NULL DEFAULT ''"),
                    ("website", "TEXT NOT NULL DEFAULT ''"),
                    ("employees", "INTEGER"),
                    ("key_executive", "TEXT NOT NULL DEFAULT ''"),
                    ("profile_updated_at", "TEXT NOT NULL DEFAULT ''"),
                ]
                for col_name, col_def in profile_migrations:
                    if col_name not in existing_cols:
                        conn.execute(f"ALTER TABLE stocks ADD COLUMN {col_name} {col_def}")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_stocks_active ON stocks(active)")
                conn.commit()

                # Seed automatically on first start when table is empty
                row = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()
                count = int(row[0]) if row else 0
                if count == 0:
                    seeded = self._seed_from_sources_unlocked(conn)
                    if seeded > 0:
                        print(f"[SymbolStore] Seeded {seeded} NSE stocks into SQLite 'stocks' table.")
                self._initialized = True
            finally:
                conn.close()

    def _seed_from_sources_unlocked(self, conn: sqlite3.Connection) -> int:
        records = self._load_seed_from_parquet()
        if not records:
            records = self._load_seed_from_csv()
        if not records:
            return 0

        now_iso = datetime.now().isoformat()
        rows = []
        seen = set()
        for r in records:
            sym_u = str(r.get("symbol", "")).upper().strip()
            if not sym_u or sym_u in seen:
                continue
            seen.add(sym_u)
            tags = sorted({str(t).strip() for t in _parse_json_list(r.get("tags")) if str(t).strip()})
            univs = sorted({normalize_universe(u) for u in _parse_json_list(r.get("universes")) if str(u).strip()})
            if "catalog" not in univs:
                univs.append("catalog")
            active = 1 if r.get("active", True) else 0
            rows.append((
                sym_u,
                str(r.get("name") or sym_u).strip(),
                str(r.get("sector") or "Indian Equities").strip(),
                str(r.get("sub_sector") or "").strip(),
                str(r.get("exchange") or "NSE").strip(),
                json.dumps(tags, ensure_ascii=False),
                json.dumps(sorted(set(univs)), ensure_ascii=False),
                active,
                str(r.get("updated_at") or now_iso),
            ))

        conn.executemany(
            """
            INSERT OR IGNORE INTO stocks
            (symbol, name, sector, sub_sector, exchange, tags, universes, active, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()
        return len(rows)

    def _load_seed_from_parquet(self) -> List[Dict[str, Any]]:
        if duckdb is None or not os.path.exists(self.parquet_path) or os.path.getsize(self.parquet_path) == 0:
            return []
        try:
            pq_sql = self.parquet_path.replace("\\", "/").replace("'", "''")
            con = duckdb.connect(":memory:")
            try:
                rows = con.execute(
                    f"SELECT symbol, name, sector, sub_sector, exchange, tags, universes, updated_at "
                    f"FROM read_parquet('{pq_sql}') ORDER BY symbol ASC"
                ).fetchall()
            finally:
                con.close()
            out = []
            for sym, name, sector, sub_sector, exchange, tags, universes, updated_at in rows:
                sym_u = str(sym or "").upper().strip()
                if not sym_u:
                    continue
                out.append({
                    "symbol": sym_u,
                    "name": str(name or sym_u),
                    "sector": str(sector or "Indian Equities"),
                    "sub_sector": str(sub_sector or ""),
                    "exchange": str(exchange or "NSE"),
                    "tags": _parse_json_list(tags),
                    "universes": _parse_json_list(universes),
                    "active": True,
                    "updated_at": str(updated_at or ""),
                })
            return out
        except Exception:
            return []

    def _load_seed_from_csv(self) -> List[Dict[str, Any]]:
        if not os.path.exists(self.seed_csv_path):
            return []
        out: List[Dict[str, Any]] = []
        try:
            with open(self.seed_csv_path, "r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    sym_u = str(row.get("symbol") or "").upper().strip()
                    if not sym_u:
                        continue
                    out.append({
                        "symbol": sym_u,
                        "name": str(row.get("name") or sym_u).strip(),
                        "sector": str(row.get("sector") or "Indian Equities").strip(),
                        "sub_sector": str(row.get("sub_sector") or "").strip(),
                        "exchange": str(row.get("exchange") or "NSE").strip(),
                        "tags": _parse_json_list(row.get("tags")),
                        "universes": _parse_json_list(row.get("universes")),
                        "active": True,
                    })
        except Exception:
            return []
        return out

    @staticmethod
    def _row_to_dict(row: tuple) -> Dict[str, Any]:
        sym, name, sector, sub_sector, exchange, tags, universes, active, updated_at = row
        return {
            "symbol": str(sym or "").upper().strip(),
            "name": str(name or sym),
            "sector": str(sector or "Indian Equities"),
            "sub_sector": str(sub_sector or ""),
            "exchange": str(exchange or "NSE"),
            "tags": _parse_json_list(tags),
            "universes": _parse_json_list(universes),
            "active": bool(active),
            "updated_at": str(updated_at or ""),
        }

    def list_symbols(
        self,
        universe: Optional[str] = "catalog",
        tag: Optional[str] = None,
        active_only: bool = True,
    ) -> List[Dict[str, Any]]:
        """Returns linear symbol dicts from SQLite. By default returns only active=1 stocks."""
        self._ensure_initialized()
        with self._lock:
            conn = self._connect()
            try:
                if active_only:
                    rows = conn.execute(
                        "SELECT symbol, name, sector, sub_sector, exchange, tags, universes, active, updated_at "
                        "FROM stocks WHERE active = 1 ORDER BY symbol ASC"
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT symbol, name, sector, sub_sector, exchange, tags, universes, active, updated_at "
                        "FROM stocks ORDER BY symbol ASC"
                    ).fetchall()
            finally:
                conn.close()

        all_rows = [self._row_to_dict(r) for r in rows]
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

    def get_last_analyzed_map(self) -> Dict[str, str]:
        """Returns {SYMBOL: latest_timestamp_iso} from agent_runs_cache for Master Prediction Synthesizer Agent."""
        self._ensure_initialized()
        with self._lock:
            conn = self._connect()
            try:
                table_name = None
                for candidate in ("agent_runs_cache", "agent_runs"):
                    has_tbl = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (candidate,),
                    ).fetchone()
                    if has_tbl:
                        table_name = candidate
                        break
                if not table_name:
                    return {}
                rows = conn.execute(
                    f"SELECT UPPER(symbol), MAX(timestamp) FROM {table_name} "
                    "WHERE agent_name = 'Master Prediction Synthesizer Agent' "
                    "GROUP BY UPPER(symbol)"
                ).fetchall()
                return {str(r[0]): str(r[1] or "") for r in rows if r[0] and r[1]}
            finally:
                conn.close()

    def get_symbol(self, symbol: str) -> Optional[Dict[str, Any]]:
        sym_u = str(symbol or "").upper().strip()
        if not sym_u:
            return None
        self._ensure_initialized()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT symbol, name, sector, sub_sector, exchange, tags, universes, active, updated_at "
                    "FROM stocks WHERE symbol = ?",
                    (sym_u,),
                ).fetchone()
            finally:
                conn.close()
        return self._row_to_dict(row) if row else None

    def get_company_profile(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Returns the stored company profile fields from the stocks table."""
        sym_u = str(symbol or "").upper().strip()
        if not sym_u:
            return None
        self._ensure_initialized()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT symbol, name, sector, sub_sector, exchange, about, industry, competitors, "
                    "market_share, market_cap_cr, headquarters, website, employees, key_executive, profile_updated_at "
                    "FROM stocks WHERE symbol = ?",
                    (sym_u,),
                ).fetchone()
            finally:
                conn.close()
        if not row:
            return None
        (
            sym, name, sector, sub_sector, exchange, about, industry, competitors_raw,
            market_share, market_cap_cr, headquarters, website, employees, key_executive, profile_updated_at,
        ) = row
        try:
            competitors = json.loads(competitors_raw) if competitors_raw else []
            if not isinstance(competitors, list):
                competitors = []
        except Exception:
            competitors = []
        return {
            "symbol": str(sym or "").upper().strip(),
            "name": str(name or sym),
            "sector": str(sector or "Indian Equities"),
            "sub_sector": str(sub_sector or ""),
            "exchange": str(exchange or "NSE"),
            "about": str(about or ""),
            "industry": str(industry or ""),
            "competitors": competitors,
            "market_share": str(market_share or ""),
            "market_cap_cr": float(market_cap_cr) if market_cap_cr is not None else None,
            "headquarters": str(headquarters or ""),
            "website": str(website or ""),
            "employees": int(employees) if employees is not None else None,
            "key_executive": str(key_executive or ""),
            "profile_updated_at": str(profile_updated_at or ""),
        }

    def update_company_profile(self, symbol: str, profile: Dict[str, Any]) -> bool:
        """Persists enriched company profile fields into the stocks table."""
        sym_u = str(symbol or "").upper().strip()
        if not sym_u:
            return False
        self._ensure_initialized()
        now_iso = profile.get("profile_updated_at") or datetime.now().isoformat()
        competitors_val = profile.get("competitors", [])
        if not isinstance(competitors_val, str):
            competitors_val = json.dumps(competitors_val)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE stocks
                    SET
                        name = CASE WHEN ? != '' THEN ? ELSE name END,
                        sector = CASE WHEN ? != '' THEN ? ELSE sector END,
                        sub_sector = CASE WHEN ? != '' THEN ? ELSE sub_sector END,
                        about = ?,
                        industry = ?,
                        competitors = ?,
                        market_share = ?,
                        market_cap_cr = ?,
                        headquarters = ?,
                        website = ?,
                        employees = ?,
                        key_executive = ?,
                        profile_updated_at = ?
                    WHERE symbol = ?
                    """,
                    (
                        str(profile.get("name") or "").strip(),
                        str(profile.get("name") or "").strip(),
                        str(profile.get("sector") or "").strip(),
                        str(profile.get("sector") or "").strip(),
                        str(profile.get("sub_sector") or "").strip(),
                        str(profile.get("sub_sector") or "").strip(),
                        str(profile.get("about") or "").strip(),
                        str(profile.get("industry") or "").strip(),
                        competitors_val,
                        str(profile.get("market_share") or "").strip(),
                        profile.get("market_cap_cr"),
                        str(profile.get("headquarters") or "").strip(),
                        str(profile.get("website") or "").strip(),
                        profile.get("employees"),
                        str(profile.get("key_executive") or "").strip(),
                        now_iso,
                        sym_u,
                    ),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def get_sector_peers(self, symbol: str, sector: str = "", industry: str = "", limit: int = 8) -> List[Dict[str, Any]]:
        """Returns top listed NSE peers from the stocks table in the same industry or sector."""
        sym_u = str(symbol or "").upper().strip()
        self._ensure_initialized()
        with self._lock:
            conn = self._connect()
            try:
                rows = []
                if industry:
                    rows = conn.execute(
                        "SELECT symbol, name, sector, industry, market_cap_cr FROM stocks "
                        "WHERE active = 1 AND symbol != ? AND LOWER(industry) = LOWER(?) "
                        "ORDER BY COALESCE(market_cap_cr, 0) DESC, symbol ASC LIMIT ?",
                        (sym_u, industry, limit),
                    ).fetchall()
                if len(rows) < limit and sector and sector.lower() not in ("indian equities", "nse", "other", ""):
                    seen = {r[0] for r in rows}
                    more = conn.execute(
                        "SELECT symbol, name, sector, industry, market_cap_cr FROM stocks "
                        "WHERE active = 1 AND symbol != ? AND LOWER(sector) = LOWER(?) "
                        "ORDER BY COALESCE(market_cap_cr, 0) DESC, symbol ASC LIMIT ?",
                        (sym_u, sector, limit * 2),
                    ).fetchall()
                    for r in more:
                        if r[0] not in seen:
                            rows.append(r)
                            seen.add(r[0])
                        if len(rows) >= limit:
                            break
                return [
                    {
                        "symbol": r[0],
                        "name": r[1],
                        "sector": r[2],
                        "industry": r[3] or "",
                        "market_cap_cr": float(r[4]) if r[4] is not None else None,
                    }
                    for r in rows[:limit]
                ]
            finally:
                conn.close()

    def count(self, universe: Optional[str] = None, active_only: bool = True) -> int:
        return len(self.list_symbols(universe=universe or "catalog", active_only=active_only))

    def set_active(self, symbol: str, active: bool) -> bool:
        sym_u = str(symbol or "").upper().strip()
        if not sym_u:
            return False
        self._ensure_initialized()
        now_iso = datetime.now().isoformat()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE stocks SET active = ?, updated_at = ? WHERE symbol = ?",
                    (1 if active else 0, now_iso, sym_u),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def set_active_bulk(self, symbols: List[str], active: bool) -> int:
        targets = sorted({str(s).upper().strip() for s in (symbols or []) if str(s).strip()})
        if not targets:
            return 0
        self._ensure_initialized()
        now_iso = datetime.now().isoformat()
        val = 1 if active else 0
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.executemany(
                    "UPDATE stocks SET active = ?, updated_at = ? WHERE symbol = ?",
                    [(val, now_iso, sym) for sym in targets],
                )
                conn.commit()
                return cur.rowcount if cur.rowcount >= 0 else len(targets)
            finally:
                conn.close()

    def set_all_active(self, active: bool) -> int:
        self._ensure_initialized()
        now_iso = datetime.now().isoformat()
        val = 1 if active else 0
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE stocks SET active = ?, updated_at = ?",
                    (val, now_iso),
                )
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def upsert_symbols_bulk(
        self,
        records: List[Dict[str, Any]],
        universe: Optional[str] = None,
        replace_universe: bool = False,
    ) -> int:
        """Merges symbol records into SQLite `stocks` table."""
        self._ensure_initialized()
        norm_u = normalize_universe(universe) if universe else None
        now_iso = datetime.now().isoformat()

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT symbol, name, sector, sub_sector, exchange, tags, universes, active, updated_at FROM stocks"
                ).fetchall()
                existing = {r[0]: self._row_to_dict(r) for r in rows}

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
                        "active": True,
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
                    if "active" in item:
                        cur["active"] = bool(item["active"])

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

                upsert_rows = [
                    (
                        r["symbol"],
                        r["name"],
                        r["sector"],
                        r["sub_sector"],
                        r["exchange"],
                        json.dumps(r["tags"], ensure_ascii=False),
                        json.dumps(r["universes"], ensure_ascii=False),
                        1 if r.get("active", True) else 0,
                        r["updated_at"],
                    )
                    for r in existing.values()
                ]
                conn.executemany(
                    """
                    INSERT INTO stocks
                    (symbol, name, sector, sub_sector, exchange, tags, universes, active, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol) DO UPDATE SET
                        name=excluded.name,
                        sector=excluded.sector,
                        sub_sector=excluded.sub_sector,
                        exchange=excluded.exchange,
                        tags=excluded.tags,
                        universes=excluded.universes,
                        active=excluded.active,
                        updated_at=excluded.updated_at
                    """,
                    upsert_rows,
                )
                conn.commit()
                return len(upsert_rows)
            finally:
                conn.close()

    def upsert_symbol(self, record: Dict[str, Any], universe: str = "curated") -> bool:
        self.upsert_symbols_bulk([record], universe=universe, replace_universe=False)
        return True

    def remove_symbol(self, symbol: str, universe: Optional[str] = "curated") -> bool:
        sym_u = str(symbol or "").upper().strip()
        if not sym_u:
            return False
        self._ensure_initialized()
        norm_u = normalize_universe(universe) if universe else "catalog"
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT symbol, name, sector, sub_sector, exchange, tags, universes, active, updated_at "
                    "FROM stocks WHERE symbol = ?",
                    (sym_u,),
                ).fetchone()
                if not row:
                    return False
                rec = self._row_to_dict(row)
                if norm_u == "catalog":
                    conn.execute("DELETE FROM stocks WHERE symbol = ?", (sym_u,))
                else:
                    univs = [u for u in rec.get("universes", []) if u != norm_u]
                    if not univs:
                        conn.execute("DELETE FROM stocks WHERE symbol = ?", (sym_u,))
                    else:
                        conn.execute(
                            "UPDATE stocks SET universes = ?, updated_at = ? WHERE symbol = ?",
                            (json.dumps(univs, ensure_ascii=False), datetime.now().isoformat(), sym_u),
                        )
                conn.commit()
                return True
            finally:
                conn.close()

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
        self._ensure_initialized()
        updated = 0
        now_iso = datetime.now().isoformat()
        with self._lock:
            conn = self._connect()
            try:
                for sym in targets:
                    row = conn.execute("SELECT tags FROM stocks WHERE symbol = ?", (sym,)).fetchone()
                    if not row:
                        continue
                    if set_tags is not None:
                        new_tags = sorted({str(t).strip() for t in set_tags if str(t).strip()})
                    else:
                        cur = set(_parse_json_list(row[0]))
                        for t in (add_tags or []):
                            if str(t).strip():
                                cur.add(str(t).strip())
                        rem_l = {str(t).strip().lower() for t in (remove_tags or []) if str(t).strip()}
                        new_tags = sorted(t for t in cur if t.lower() not in rem_l)
                    conn.execute(
                        "UPDATE stocks SET tags = ?, updated_at = ? WHERE symbol = ?",
                        (json.dumps(new_tags, ensure_ascii=False), now_iso, sym),
                    )
                    updated += 1
                if updated:
                    conn.commit()
            finally:
                conn.close()
        return updated

    def delete_tag(self, tag: str) -> int:
        tag_l = str(tag or "").strip().lower()
        if not tag_l:
            return 0
        self._ensure_initialized()
        updated = 0
        now_iso = datetime.now().isoformat()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT symbol, tags FROM stocks").fetchall()
                for sym, raw_tags in rows:
                    before = _parse_json_list(raw_tags)
                    after = [t for t in before if t.lower() != tag_l]
                    if len(after) != len(before):
                        conn.execute(
                            "UPDATE stocks SET tags = ?, updated_at = ? WHERE symbol = ?",
                            (json.dumps(after, ensure_ascii=False), now_iso, sym),
                        )
                        updated += 1
                if updated:
                    conn.commit()
            finally:
                conn.close()
        return updated


# Backward-compatible alias
ParquetSymbolStore = SQLiteSymbolStore

_DEFAULT_STORE: Optional[SQLiteSymbolStore] = None


def get_symbol_store() -> SQLiteSymbolStore:
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = SQLiteSymbolStore()
    return _DEFAULT_STORE
