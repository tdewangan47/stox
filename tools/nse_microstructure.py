"""
NSE Market Microstructure, Institutional Flows & Sector Relative Strength Engine.

Strictly READ-ONLY advisory telemetry:
- FII / DII daily cash flow snapshot (NSE /api/fiidiiTradeReact)
- F&O Option Chain summary (PCR, Call/Put OI, Max Pain via NSE /api/option-chain-equities)
- Sector Relative Strength (stock return vs. its NSE sectoral index)
- Automated ASM/GSM surveillance list refresh (writes data/nse_surveillance.json)

All network calls use NSE session-cookie warmup and degrade gracefully offline.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SURVEILLANCE_JSON_PATH = os.path.join(PROJECT_ROOT, "data", "nse_surveillance.json")

NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "application/json,*/*",
    "Referer": "https://www.nseindia.com/",
}


def _fetch_nse_json(url: str, timeout: int = 8) -> Optional[Any]:
    """Fetches JSON from NSE India with session-cookie warmup; returns None on failure."""
    try:
        cj = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        try:
            with opener.open(urllib.request.Request("https://www.nseindia.com/", headers=NSE_HEADERS), timeout=timeout):
                pass
        except Exception:
            pass
        req = urllib.request.Request(url, headers=NSE_HEADERS)
        with opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def parse_fii_dii_payload(raw: Any) -> Dict[str, Any]:
    """Parses NSE /api/fiidiiTradeReact list into structured FII/DII net flows (Rs. Cr)."""
    result: Dict[str, Any] = {
        "as_of": None,
        "fii_net_cr": None,
        "dii_net_cr": None,
        "net_institutional_cr": None,
        "regime": "NEUTRAL",
    }
    if not isinstance(raw, list):
        return result
    for row in raw:
        if not isinstance(row, dict):
            continue
        cat = str(row.get("category") or "").upper()
        net_raw = str(row.get("netValue") or "0").replace(",", "").strip()
        try:
            net_val = round(float(net_raw), 2)
        except ValueError:
            continue
        if row.get("date") and not result["as_of"]:
            result["as_of"] = str(row.get("date"))
        if "FII" in cat or "FPI" in cat:
            result["fii_net_cr"] = net_val
        elif "DII" in cat:
            result["dii_net_cr"] = net_val

    if result["fii_net_cr"] is not None or result["dii_net_cr"] is not None:
        total = round((result["fii_net_cr"] or 0.0) + (result["dii_net_cr"] or 0.0), 2)
        result["net_institutional_cr"] = total
        if total >= 1000.0:
            result["regime"] = "STRONG_INFLOW"
        elif total <= -1000.0:
            result["regime"] = "STRONG_OUTFLOW"
        elif total > 0:
            result["regime"] = "MILD_INFLOW"
        elif total < 0:
            result["regime"] = "MILD_OUTFLOW"
    return result


def fetch_fii_dii_flows(timeout: int = 8) -> Dict[str, Any]:
    raw = _fetch_nse_json("https://www.nseindia.com/api/fiidiiTradeReact", timeout=timeout)
    return parse_fii_dii_payload(raw)


def parse_option_chain_summary(raw: Any) -> Dict[str, Any]:
    """Computes Put-Call Ratio (PCR), Total Call/Put OI, and Max Pain from NSE option-chain JSON."""
    empty = {"pcr_oi": None, "total_call_oi": 0, "total_put_oi": 0, "max_pain": None, "sentiment": "UNAVAILABLE"}
    if not isinstance(raw, dict):
        return empty
    filtered = (raw.get("filtered") or {})
    records = filtered.get("data") or (raw.get("records") or {}).get("data") or []
    if not records:
        return empty

    call_oi_by_strike: Dict[float, float] = {}
    put_oi_by_strike: Dict[float, float] = {}
    tot_ce = 0.0
    tot_pe = 0.0

    for row in records:
        strike = row.get("strikePrice")
        if strike is None:
            continue
        s = float(strike)
        ce = row.get("CE") or {}
        pe = row.get("PE") or {}
        c_oi = float(ce.get("openInterest") or 0.0)
        p_oi = float(pe.get("openInterest") or 0.0)
        tot_ce += c_oi
        tot_pe += p_oi
        call_oi_by_strike[s] = call_oi_by_strike.get(s, 0.0) + c_oi
        put_oi_by_strike[s] = put_oi_by_strike.get(s, 0.0) + p_oi

    if tot_ce <= 0 and tot_pe <= 0:
        return empty

    pcr = round(tot_pe / tot_ce, 2) if tot_ce > 0 else None
    strikes = sorted(set(call_oi_by_strike.keys()) | set(put_oi_by_strike.keys()))
    max_pain = None
    if strikes:
        best_pain = None
        for k in strikes:
            pain = sum(max(0.0, k - s) * oi for s, oi in call_oi_by_strike.items()) + sum(
                max(0.0, s - k) * oi for s, oi in put_oi_by_strike.items()
            )
            if best_pain is None or pain < best_pain:
                best_pain = pain
                max_pain = k

    sentiment = "NEUTRAL"
    if pcr is not None:
        if pcr >= 1.25:
            sentiment = "BULLISH_PUT_WRITING"
        elif pcr <= 0.70:
            sentiment = "BEARISH_CALL_WRITING"

    return {
        "pcr_oi": pcr,
        "total_call_oi": int(tot_ce),
        "total_put_oi": int(tot_pe),
        "max_pain": max_pain,
        "sentiment": sentiment,
    }


def fetch_fno_option_chain_summary(symbol: str, timeout: int = 8) -> Dict[str, Any]:
    sym = str(symbol or "").upper().strip()
    if not sym:
        return parse_option_chain_summary(None)
    url = f"https://www.nseindia.com/api/option-chain-equities?symbol={sym}"
    raw = _fetch_nse_json(url, timeout=timeout)
    return parse_option_chain_summary(raw)


def compute_sector_relative_strength(
    stock_closes: List[float],
    sector_closes: List[float],
    lookback: int = 63,
) -> Dict[str, Any]:
    """Computes stock return vs. its NSE sectoral index over `lookback` trading days."""
    n = min(len(stock_closes), len(sector_closes))
    if n < 2:
        return {"sector_rs_alpha_pct": None, "stock_ret_pct": None, "sector_ret_pct": None, "leader": False}
    lb = min(lookback, n - 1)
    s0, s1 = float(stock_closes[-1 - lb]), float(stock_closes[-1])
    i0, i1 = float(sector_closes[-1 - lb]), float(sector_closes[-1])
    if s0 <= 0 or i0 <= 0:
        return {"sector_rs_alpha_pct": None, "stock_ret_pct": None, "sector_ret_pct": None, "leader": False}
    s_ret = ((s1 - s0) / s0) * 100.0
    i_ret = ((i1 - i0) / i0) * 100.0
    alpha = round(s_ret - i_ret, 2)
    return {
        "sector_rs_alpha_pct": alpha,
        "stock_ret_pct": round(s_ret, 2),
        "sector_ret_pct": round(i_ret, 2),
        "leader": alpha > 0.0 and s_ret > 0.0,
    }


def sync_nse_surveillance_list(output_path: str = SURVEILLANCE_JSON_PATH, timeout: int = 8) -> Dict[str, Any]:
    """Best-effort refresh of NSE ASM/GSM surveillance symbols into data/nse_surveillance.json."""
    raw = _fetch_nse_json("https://www.nseindia.com/api/reportASM", timeout=timeout)
    asm_syms: List[str] = []
    if isinstance(raw, dict):
        for bucket in ("longterm", "shortterm", "data"):
            for item in raw.get(bucket) or []:
                if isinstance(item, dict) and item.get("symbol"):
                    asm_syms.append(str(item["symbol"]).upper().strip())
    asm_unique = sorted(set(asm_syms))
    payload = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "asm_symbols": asm_unique,
        "gsm_symbols": [],
    }
    if asm_unique:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
    return {"updated": bool(asm_unique), "count": len(asm_unique)}
