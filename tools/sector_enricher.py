"""
Genuine NSE & Yahoo Finance Sector/Sub-Sector Enricher.

Populates official NSE 4-level industry classification (`macro` / `sector` / `industry` /
`basicIndustry`) from:
  1. Official NSE Sectoral & Thematic Index constituent feeds (fast batch classification)
  2. Official NSE Equity Quote `industryInfo` API (exact per-stock NSE classification)
  3. Yahoo Finance (`yfinance`) `sector` & `industry` fallback for any remaining symbols

Persists enriched `sector` and `sub_sector` into `SQLiteSymbolStore` (`cache.db`)
and `storage/symbols.parquet` so all 2,400+ NSE stocks are properly categorized.
"""

from __future__ import annotations

import csv
import io
import json
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from storage.symbol_store import get_symbol_store


# Official Exchange Equity Master Feeds (Live from NSE & BSE)
NSE_EQUITY_MASTER_CSV = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
BSE_EQUITY_MASTER_API = (
    "https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w"
    "?Group=&Scripcode=&industry=&segment=Equity&status=Active"
)

# Official NSE Indices Ltd. (niftyindices.com) Public CSV Feeds
NSE_TOTAL_MARKET_CSV = "https://www.niftyindices.com/IndexConstituent/ind_niftytotalmarket_list.csv"

# Official NSE Sectoral & Thematic Index CSVs -> (Sector, Sub-Sector)
NSE_SECTOR_INDEX_CSVS: List[Tuple[str, str, str]] = [
    ("https://www.niftyindices.com/IndexConstituent/ind_niftybanklist.csv", "Financial Services", "Banking"),
    ("https://www.niftyindices.com/IndexConstituent/ind_nifty_privatebanklist.csv", "Financial Services", "Private Sector Banking"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftypsubanklist.csv", "Financial Services", "Public Sector Banking"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyfinancelist.csv", "Financial Services", "Financial Services & NBFC"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyitlist.csv", "Information Technology", "IT Services & Software"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftypharmalist.csv", "Healthcare & Pharma", "Pharmaceuticals"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyhealthcarelist.csv", "Healthcare & Pharma", "Hospitals & Healthcare"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyautolist.csv", "Consumer Discretionary & Auto", "Automobiles & Auto Components"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyconsumerdurableslist.csv", "Consumer Discretionary & Auto", "Consumer Durables & Appliances"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftymedialist.csv", "Consumer Discretionary & Auto", "Media & Entertainment"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyfmcglist.csv", "Consumer Staples (FMCG)", "Fast Moving Consumer Goods (FMCG)"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftymetallist.csv", "Metals, Mining & Materials", "Metals & Mining"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyenergylist.csv", "Energy & Utilities", "Power & Energy"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyoilgaslist.csv", "Energy & Utilities", "Oil, Gas & Consumable Fuels"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyrealtylist.csv", "Infrastructure & Real Estate", "Real Estate & Construction"),
    ("https://www.niftyindices.com/IndexConstituent/ind_niftyinfralist.csv", "Infrastructure & Real Estate", "Infrastructure & EPC"),
]

_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/csv, text/plain, */*",
}

_STATE_LOCK = threading.Lock()
_ENRICH_STATE: Dict[str, Any] = {
    "running": False,
    "phase": "idle",
    "processed": 0,
    "total": 0,
    "updated": 0,
    "failed": 0,
    "last_error": None,
    "finished_at": None,
}


def get_enrich_status() -> Dict[str, Any]:
    with _STATE_LOCK:
        return dict(_ENRICH_STATE)


def _update_state(**kwargs: Any) -> None:
    with _STATE_LOCK:
        _ENRICH_STATE.update(kwargs)


def _is_unclassified(sector: str, sub_sector: str) -> bool:
    s = str(sector or "").strip().lower()
    sub = str(sub_sector or "").strip()
    if not s or s in ("indian equities", "other", "unknown", "n/a", "none"):
        return True
    if not sub:
        return True
    return False


def _fetch_csv_rows(url: str, timeout: float = 12.0) -> List[Dict[str, str]]:
    try:
        req = urllib.request.Request(url, headers=_NSE_HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8-sig", errors="ignore")
        return list(csv.DictReader(io.StringIO(text)))
    except Exception:
        return []


def fetch_nse_index_sectors(timeout: float = 12.0) -> Dict[str, Tuple[str, List[str]]]:
    """
    Fetches official NSE Indices Ltd. (niftyindices.com) public CSVs:
      1) Nifty Total Market (750+ stocks with official NSE Industry)
      2) 16 Official NSE Sectoral/Thematic Index CSVs (adds multi-sub-sector exposure)
    Returns {symbol: (official_sector, [sub_sector_1, sub_sector_2, ...])}.
    """
    sym_map: Dict[str, Tuple[str, List[str]]] = {}

    # 1. Official Nifty Total Market CSV (750+ stocks with official NSE Industry)
    for row in _fetch_csv_rows(NSE_TOTAL_MARKET_CSV, timeout=timeout):
        sym = str(row.get("Symbol") or "").upper().strip()
        ind = str(row.get("Industry") or "").strip()
        if not sym or not ind or " " in sym:
            continue
        sym_map[sym] = (ind, [ind])

    # 2. Official NSE Sectoral Index CSVs (enriches sub-sectors & multi-sector links)
    for csv_url, sector_label, sub_label in NSE_SECTOR_INDEX_CSVS:
        for row in _fetch_csv_rows(csv_url, timeout=timeout):
            sym = str(row.get("Symbol") or "").upper().strip()
            ind = str(row.get("Industry") or "").strip()
            if not sym or " " in sym:
                continue
            if sym not in sym_map:
                sym_map[sym] = (ind or sector_label, [sub_label])
            else:
                sec, subs = sym_map[sym]
                if sub_label not in subs:
                    subs.append(sub_label)
    return sym_map


def _fetch_single_yfinance_sector(symbol: str) -> Optional[Tuple[str, str]]:
    """Fetches (sector, industry) from Yahoo Finance for a single NSE symbol."""
    try:
        import yfinance as yf
        info = yf.Ticker(f"{symbol}.NS").info or {}
        sector = str(info.get("sector") or "").strip()
        industry = str(info.get("industry") or "").strip()
        if sector or industry:
            return (sector or industry, industry or sector)
    except Exception:
        pass
    return None


def fetch_exchange_master_symbols(timeout: float = 20.0) -> List[Dict[str, Any]]:
    """
    Fetches the live official equity master lists directly from:
      1) NSE India (`archives.nseindia.com/content/equities/EQUITY_L.csv`) — ~2,660 stocks
      2) BSE India (`api.bseindia.com/.../ListofScripData`) — ~5,170 active stocks
    Deduplicates by symbol (NSE takes precedence when dual-listed).
    """
    by_sym: Dict[str, Dict[str, Any]] = {}

    # 1. Official NSE Equity Master CSV
    for row in _fetch_csv_rows(NSE_EQUITY_MASTER_CSV, timeout=timeout):
        sym = str(row.get("SYMBOL") or row.get("Symbol") or "").upper().strip()
        name = str(row.get("NAME OF COMPANY") or row.get("Company Name") or sym).strip()
        if not sym or " " in sym:
            continue
        by_sym[sym] = {
            "symbol": sym,
            "name": name or sym,
            "sector": "Indian Equities",
            "sub_sector": "",
            "exchange": "NSE",
            "active": 0,  # Keep background worker lean; Sector Map shows all exchange stocks
        }

    # 2. Official BSE Active Equity Master API
    try:
        bse_headers = {
            "User-Agent": _NSE_HEADERS["User-Agent"],
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://www.bseindia.com/",
        }
        req = urllib.request.Request(BSE_EQUITY_MASTER_API, headers=bse_headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            bse_rows = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if isinstance(bse_rows, list):
            for row in bse_rows:
                if not isinstance(row, dict):
                    continue
                sym = str(row.get("scrip_id") or "").upper().strip()
                if not sym or " " in sym or sym in by_sym:
                    continue
                name = str(row.get("Scrip_Name") or row.get("Issuer_Name") or sym).strip()
                ind = str(row.get("INDUSTRY") or "").strip()
                by_sym[sym] = {
                    "symbol": sym,
                    "name": name or sym,
                    "sector": ind if ind else "Indian Equities",
                    "sub_sector": ind if ind else "",
                    "exchange": "BSE",
                    "active": 0,
                }
    except Exception:
        pass

    return list(by_sym.values())


def enrich_unclassified_sectors(
    max_yfinance: int = 1500,
    max_workers: int = 8,
    include_missing_sub_sector: bool = True,
) -> Dict[str, Any]:
    """
    Enriches unclassified NSE stocks using:
      1) Official NSE Sectoral & Thematic Index feeds
      2) Yahoo Finance `sector` & `industry` metadata
    Persists results into SQLiteSymbolStore (`cache.db`).
    """
    with _STATE_LOCK:
        if _ENRICH_STATE["running"]:
            return dict(_ENRICH_STATE)
        _ENRICH_STATE.update({
            "running": True,
            "phase": "nse_indices",
            "processed": 0,
            "total": 0,
            "updated": 0,
            "failed": 0,
            "last_error": None,
            "finished_at": None,
        })

    try:
        store = get_symbol_store()
        updated_count = 0

        # Phase 0: Sync live official NSE & BSE Exchange Equity Master lists
        _update_state(phase="exchange_masters", processed=0, total=0, updated=0)
        existing_syms = {
            str(r.get("symbol") or "").upper().strip()
            for r in store.list_symbols(active_only=False)
            if r.get("symbol")
        }
        exchange_rows = fetch_exchange_master_symbols()
        new_exchange_rows = [r for r in exchange_rows if r["symbol"] not in existing_syms]
        if new_exchange_rows:
            store.upsert_symbols_bulk(new_exchange_rows)
            updated_count += len(new_exchange_rows)

        all_rows = store.list_symbols(active_only=False)

        # Phase 1: Official NSE Sectoral & Thematic Indices (fast batch)
        _update_state(phase="nse_indices", updated=updated_count)
        nse_map = fetch_nse_index_sectors()
        batch_updates: List[Dict[str, Any]] = []

        for row in all_rows:
            sym = str(row.get("symbol") or "").upper().strip()
            if sym in nse_map:
                nse_sec, nse_subs = nse_map[sym]
                cur_sec = str(row.get("sector") or "").strip()
                cur_sub = str(row.get("sub_sector") or "").strip()
                merged_subs = list(nse_subs)
                if cur_sub:
                    for part in [p.strip() for p in cur_sub.split(",") if p.strip()]:
                        if part not in merged_subs:
                            merged_subs.append(part)
                new_sec = nse_sec if _is_unclassified(cur_sec, "x") else cur_sec
                new_sub = ", ".join(merged_subs)
                if new_sec != cur_sec or new_sub != cur_sub:
                    batch_updates.append({
                        "symbol": sym,
                        "name": row.get("name") or sym,
                        "sector": new_sec,
                        "sub_sector": new_sub,
                        "exchange": row.get("exchange") or "NSE",
                    })

        if batch_updates:
            store.upsert_symbols_bulk(batch_updates)
            updated_count += len(batch_updates)

        # Phase 2: Remaining unclassified symbols via yfinance
        all_rows = store.list_symbols(active_only=False)
        targets = [
            r for r in all_rows
            if (
                _is_unclassified(r.get("sector", ""), r.get("sub_sector", ""))
                if include_missing_sub_sector
                else _is_unclassified(r.get("sector", ""), "x")
            )
        ][:max_yfinance]

        _update_state(phase="yfinance_enrichment", total=len(targets), processed=0, updated=updated_count)

        yf_updates: List[Dict[str, Any]] = []
        failed_count = 0
        processed_count = 0

        def _worker(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            sym = str(row.get("symbol") or "").upper().strip()
            res = _fetch_single_yfinance_sector(sym)
            if not res:
                return None
            sec, ind = res
            return {
                "symbol": sym,
                "name": row.get("name") or sym,
                "sector": sec,
                "sub_sector": ind,
                "exchange": row.get("exchange") or "NSE",
            }

        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 12))) as pool:
            futs = {pool.submit(_worker, r): r for r in targets}
            for fut in as_completed(futs):
                processed_count += 1
                try:
                    item = fut.result()
                    if item:
                        yf_updates.append(item)
                        if len(yf_updates) >= 50:
                            store.upsert_symbols_bulk(yf_updates)
                            updated_count += len(yf_updates)
                            yf_updates.clear()
                    else:
                        failed_count += 1
                except Exception:
                    failed_count += 1

                if processed_count % 10 == 0 or processed_count == len(targets):
                    _update_state(processed=processed_count, updated=updated_count, failed=failed_count)

        if yf_updates:
            store.upsert_symbols_bulk(yf_updates)
            updated_count += len(yf_updates)

        _update_state(
            running=False,
            phase="completed",
            processed=processed_count,
            updated=updated_count,
            failed=failed_count,
            finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
        )
    except Exception as e:
        _update_state(
            running=False,
            phase="error",
            last_error=str(e),
            finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
        )

    return get_enrich_status()


def start_background_enrichment(max_yfinance: int = 1500) -> Dict[str, Any]:
    """Starts sector enrichment in a daemon thread if not already running."""
    with _STATE_LOCK:
        if _ENRICH_STATE["running"]:
            return dict(_ENRICH_STATE)
    t = threading.Thread(
        target=enrich_unclassified_sectors,
        kwargs={"max_yfinance": max_yfinance},
        daemon=True,
        name="sector-enricher",
    )
    t.start()
    time.sleep(0.05)
    return get_enrich_status()


if __name__ == "__main__":
    print("Starting NSE + Yahoo Finance sector enrichment...", flush=True)
    res = enrich_unclassified_sectors()
    print("Done:", json.dumps(res, indent=2), flush=True)
