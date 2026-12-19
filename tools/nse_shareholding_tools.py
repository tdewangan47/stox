"""
Zero-Cost NSE Quarterly Shareholding Pattern Fetcher (FII / DII / Promoter / Pledge).

Uses NSE India's public corporate-share-holdings-master endpoint with polite session
cookie warmup and 30-day local disk caching so quarterly data is fetched at most once
per month per symbol. Degrades gracefully offline (never crashes).

Strictly Read-Only & Advisory Mode Only.
"""

from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SHAREHOLDING_CACHE_DIR = PROJECT_ROOT / "storage" / "shareholding_cache"
CACHE_TTL_SECONDS = 30 * 24 * 3600  # Quarterly data; refresh at most every 30 days
FAILURE_TTL_SECONDS = 6 * 3600

_NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-shareholding-pattern",
}


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        s = str(val).replace(",", "").replace("%", "").strip()
        if not s or s.upper() in ("NA", "N/A", "-", "NONE"):
            return None
        f = float(s)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _parse_date_key(raw: str) -> str:
    txt = str(raw or "").strip()
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(txt, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return txt


def parse_nse_shareholding_records(records: List[Dict[str, Any]], symbol: str = "") -> Dict[str, Any]:
    """
    Deterministically parses NSE `corporate-share-holdings-master` JSON records into
    latest Promoter, Pledge, FII, DII, Public holdings and QoQ institutional flow deltas.
    """
    if not records or not isinstance(records, list):
        return {"symbol": symbol.upper().strip(), "available": False}

    # Sort descending by quarter end date
    sorted_recs = sorted(
        [r for r in records if isinstance(r, dict)],
        key=lambda r: _parse_date_key(str(r.get("date") or r.get("ndate") or "")),
        reverse=True,
    )
    if not sorted_recs:
        return {"symbol": symbol.upper().strip(), "available": False}

    def _extract(rec: Dict[str, Any]) -> Dict[str, Optional[float]]:
        prom = _to_float(rec.get("pr_and_prgrp") or rec.get("promoter_pct"))
        pub = _to_float(rec.get("public_val") or rec.get("public_pct"))
        pledge = _to_float(rec.get("pledged_pct") or rec.get("promoter_pledge_pct"))
        fii = _to_float(rec.get("fii_pct") or rec.get("foreign_institutions") or rec.get("fpi_pct"))
        dii = _to_float(rec.get("dii_pct") or rec.get("domestic_institutions") or rec.get("mf_pct"))
        return {
            "promoter": prom,
            "public": pub,
            "pledge": pledge,
            "fii": fii,
            "dii": dii,
        }

    cur = _extract(sorted_recs[0])
    prev = _extract(sorted_recs[1]) if len(sorted_recs) > 1 else {}

    def _delta(a: Optional[float], b: Optional[float]) -> Optional[float]:
        if a is None or b is None:
            return None
        return round(a - b, 2)

    prom_qoq = _delta(cur["promoter"], prev.get("promoter"))
    fii_qoq = _delta(cur["fii"], prev.get("fii"))
    dii_qoq = _delta(cur["dii"], prev.get("dii"))

    inst_qoq: Optional[float] = None
    if fii_qoq is not None or dii_qoq is not None:
        inst_qoq = round((fii_qoq or 0.0) + (dii_qoq or 0.0), 2)

    flow_signal = "NEUTRAL"
    if inst_qoq is not None:
        if inst_qoq >= 0.5:
            flow_signal = "ACCUMULATION"
        elif inst_qoq <= -0.5:
            flow_signal = "DISTRIBUTION"

    return {
        "symbol": symbol.upper().strip(),
        "available": True,
        "latest_quarter": str(sorted_recs[0].get("date") or ""),
        "promoter_holding_pct": cur["promoter"],
        "promoter_qoq_change_pct": prom_qoq,
        "promoter_pledge_pct": cur["pledge"],
        "fii_holding_pct": cur["fii"],
        "fii_qoq_change_pct": fii_qoq,
        "dii_holding_pct": cur["dii"],
        "dii_qoq_change_pct": dii_qoq,
        "public_holding_pct": cur["public"],
        "institutional_qoq_change_pct": inst_qoq,
        "institutional_flow_signal": flow_signal,
        "quarters_available": len(sorted_recs),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


def fetch_nse_shareholding(
    symbol: str,
    allow_network: bool = True,
    cache_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Returns cached or live NSE quarterly shareholding pattern for `symbol`.
    Always fails gracefully to `{"symbol": ..., "available": False}` if offline or blocked.
    """
    sym = symbol.upper().strip()
    c_dir = cache_dir or SHAREHOLDING_CACHE_DIR
    c_dir.mkdir(parents=True, exist_ok=True)
    cache_file = c_dir / f"{sym}.json"

    if cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            age = time.time() - cache_file.stat().st_mtime
            ttl = CACHE_TTL_SECONDS if cached.get("available") else FAILURE_TTL_SECONDS
            if age < ttl:
                return cached
        except Exception:
            pass

    if not allow_network:
        return {"symbol": sym, "available": False}

    result: Dict[str, Any] = {"symbol": sym, "available": False}
    try:
        import requests

        sess = requests.Session()
        sess.headers.update(_NSE_HEADERS)
        # Warmup cookies on NSE homepage
        sess.get("https://www.nseindia.com", timeout=6)
        url = f"https://www.nseindia.com/api/corporate-share-holdings-master?index=equities&symbol={quote(sym)}"
        resp = sess.get(url, timeout=8)
        if resp.status_code == 200:
            payload = resp.json()
            if isinstance(payload, list) and payload:
                result = parse_nse_shareholding_records(payload, symbol=sym)
    except Exception:
        pass

    try:
        cache_file.write_text(json.dumps(result, indent=2), encoding="utf-8")
    except Exception:
        pass
    return result
