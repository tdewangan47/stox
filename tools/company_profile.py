"""
Company Profile Enrichment Service (Monthly Cached in SQLite `stocks` table).
Fetches deterministic company metadata (business summary, industry, competitors,
relative market share, market cap, HQ, website, employees, key executive) via yfinance
and caches it in the `stocks` table for 30 days.
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
import html as html_lib
import re
import threading
import urllib.request

from storage.symbol_store import get_symbol_store

PROFILE_TTL_DAYS = 30
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_SYMBOLS: set = set()


def _is_profile_fresh(profile: Optional[Dict[str, Any]], ttl_days: int = PROFILE_TTL_DAYS) -> bool:
    if not profile:
        return False
    updated_at = str(profile.get("profile_updated_at") or "").strip()
    if not updated_at or not str(profile.get("about") or "").strip():
        return False
    try:
        dt = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return (datetime.now() - dt) < timedelta(days=ttl_days)
    except Exception:
        return False


def _format_mcap_tier(mcap_cr: Optional[float]) -> str:
    if mcap_cr is None or mcap_cr <= 0:
        return ""
    if mcap_cr >= 20000:
        tier = "Large Cap"
    elif mcap_cr >= 5000:
        tier = "Mid Cap"
    else:
        tier = "Small Cap"
    if mcap_cr >= 100000:
        return f"{tier} (₹{mcap_cr / 100000:.2f}L Cr)"
    return f"{tier} (₹{mcap_cr:,.0f} Cr)"


def _compute_market_share_label(
    mcap_cr: Optional[float],
    peers: List[Dict[str, Any]],
    industry: str,
    sector: str,
) -> str:
    """Deterministically estimates relative market-cap share among listed NSE peers."""
    group_label = industry or sector or "Sector"
    if mcap_cr is None or mcap_cr <= 0:
        return ""
    peer_caps = [float(p["market_cap_cr"]) for p in peers if p.get("market_cap_cr") and float(p["market_cap_cr"]) > 0]
    if len(peer_caps) >= 2:
        total_cap = mcap_cr + sum(peer_caps)
        share_pct = (mcap_cr / total_cap) * 100.0 if total_cap > 0 else 0.0
        rank = 1 + sum(1 for c in peer_caps if c > mcap_cr)
        return f"~{share_pct:.1f}% of tracked {group_label} cap (Rank #{rank} of {len(peer_caps) + 1})"
    return _format_mcap_tier(mcap_cr)


def _extract_key_executive(info: Dict[str, Any]) -> str:
    officers = info.get("companyOfficers")
    if not isinstance(officers, list) or not officers:
        return ""
    # Prefer CEO / Managing Director
    for off in officers:
        if not isinstance(off, dict):
            continue
        title = str(off.get("title") or "")
        name = str(off.get("name") or "").strip()
        if name and any(k in title.lower() for k in ("ceo", "chief executive", "managing director", "md")):
            return f"{name} ({title})" if title else name
    first = officers[0] if isinstance(officers[0], dict) else {}
    name = str(first.get("name") or "").strip()
    title = str(first.get("title") or "").strip()
    if name:
        return f"{name} ({title})" if title else name
    return ""


def _build_hq(info: Dict[str, Any]) -> str:
    parts = [
        str(info.get("city") or "").strip(),
        str(info.get("state") or "").strip(),
        str(info.get("country") or "").strip(),
    ]
    clean = [p for p in parts if p]
    return ", ".join(clean)


def _fetch_screener_profile(symbol: str) -> Dict[str, Any]:
    """
    Fallback company profile fetcher from Screener.in when Yahoo Finance rate-limits (HTTP 429).
    Extracts about, market_cap_cr, website, sector, and industry deterministically.
    """
    sym_u = str(symbol or "").upper().strip()
    if not sym_u:
        return {}
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,*/*",
    }
    raw_html = ""
    for suffix in ("/consolidated/", "/"):
        url = f"https://www.screener.in/company/{sym_u}{suffix}"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw_html = resp.read().decode("utf-8", errors="replace")
            if raw_html and "show-more-box about" in raw_html:
                break
        except Exception:
            continue
    if not raw_html:
        return {}

    out: Dict[str, Any] = {}
    m_about = re.search(r'<div class="sub show-more-box about"[^>]*>(.*?)</div>', raw_html, re.S)
    if m_about:
        about_txt = re.sub(r"<[^>]+>", " ", m_about.group(1))
        about_txt = html_lib.unescape(re.sub(r"\s+", " ", about_txt)).strip()
        if about_txt:
            out["about"] = about_txt

    m_mcap = re.search(r'Market Cap.*?<span class="number">([\d,\.]+)</span>', raw_html, re.S)
    if m_mcap:
        try:
            mcap_val = float(m_mcap.group(1).replace(",", ""))
            if mcap_val > 0:
                out["market_cap_cr"] = round(mcap_val, 2)
        except Exception:
            pass

    m_web = re.search(r'<a[^>]+href="(https?://[^"]+)"[^>]*>\s*<i[^>]*icon-link', raw_html, re.S)
    if m_web:
        out["website"] = m_web.group(1).strip()

    links = re.findall(r'<a[^>]+href="/market/[^"]*"[^>]*title="([^"]+)"[^>]*>(.*?)</a>', raw_html, re.S)
    for title, text in links:
        clean_t = html_lib.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text))).strip()
        if not clean_t:
            continue
        tl = title.lower()
        if tl == "broad sector" or (tl == "broad industry" and "sector" not in out):
            out["sector"] = clean_t
        elif tl == "industry":
            out["industry"] = clean_t

    return out


def fetch_and_cache_company_profile(
    symbol: str,
    force: bool = False,
    ttl_days: int = PROFILE_TTL_DAYS,
) -> Optional[Dict[str, Any]]:
    """
    Returns company profile from the SQLite `stocks` table.
    Refreshes from yfinance if missing or older than `ttl_days` (default 30 days / monthly).
    """
    sym_u = str(symbol or "").upper().strip()
    if not sym_u:
        return None

    store = get_symbol_store()
    existing = store.get_company_profile(sym_u)
    if not force and _is_profile_fresh(existing, ttl_days=ttl_days):
        # Ensure competitors are populated even if peers were enriched later
        if not existing.get("competitors"):
            peers = store.get_sector_peers(
                sym_u,
                sector=existing.get("sector", ""),
                industry=existing.get("industry", ""),
                limit=6,
            )
            if peers:
                existing["competitors"] = [{"symbol": p["symbol"], "name": p["name"]} for p in peers]
        return existing

    # Prevent duplicate concurrent network fetches for the same symbol
    with _INFLIGHT_LOCK:
        if sym_u in _INFLIGHT_SYMBOLS:
            return existing
        _INFLIGHT_SYMBOLS.add(sym_u)

    try:
        info: Dict[str, Any] = {}
        try:
            import yfinance as yf
            ticker = yf.Ticker(f"{sym_u}.NS")
            raw_info = ticker.info or {}
            if isinstance(raw_info, dict):
                info = raw_info
        except Exception:
            info = {}

        # Fallback to Screener.in whenever Yahoo Finance is rate-limited (HTTP 429) or missing key fields
        screener_info: Dict[str, Any] = {}
        if not info.get("longBusinessSummary") or not info.get("industry") or not info.get("marketCap"):
            try:
                screener_info = _fetch_screener_profile(sym_u)
            except Exception:
                screener_info = {}

        name = str(info.get("longName") or info.get("shortName") or (existing or {}).get("name") or sym_u).strip()
        sector = str(info.get("sector") or screener_info.get("sector") or (existing or {}).get("sector") or "Indian Equities").strip()
        industry = str(info.get("industry") or screener_info.get("industry") or (existing or {}).get("industry") or "").strip()
        about = str(info.get("longBusinessSummary") or screener_info.get("about") or (existing or {}).get("about") or "").strip()
        website = str(info.get("website") or screener_info.get("website") or (existing or {}).get("website") or "").strip()
        headquarters = _build_hq(info) or str((existing or {}).get("headquarters") or "").strip()
        key_executive = _extract_key_executive(info) or str((existing or {}).get("key_executive") or "").strip()

        raw_mcap = info.get("marketCap")
        mcap_cr: Optional[float] = None
        if raw_mcap is not None:
            try:
                val = float(raw_mcap)
                if val > 0:
                    mcap_cr = round(val / 1e7, 2)
            except Exception:
                mcap_cr = None
        if mcap_cr is None and screener_info.get("market_cap_cr") is not None:
            mcap_cr = float(screener_info["market_cap_cr"])
        if mcap_cr is None and existing:
            mcap_cr = existing.get("market_cap_cr")

        raw_emp = info.get("fullTimeEmployees")
        employees: Optional[int] = None
        if raw_emp is not None:
            try:
                emp_val = int(raw_emp)
                if emp_val > 0:
                    employees = emp_val
            except Exception:
                employees = None
        if employees is None and existing:
            employees = existing.get("employees")

        peers = store.get_sector_peers(sym_u, sector=sector, industry=industry, limit=6)
        competitors = [{"symbol": p["symbol"], "name": p["name"]} for p in peers]
        market_share = _compute_market_share_label(mcap_cr, peers, industry, sector)

        now_iso = datetime.now().isoformat()
        updated = {
            "symbol": sym_u,
            "name": name,
            "sector": sector,
            "sub_sector": industry or (existing or {}).get("sub_sector", ""),
            "exchange": (existing or {}).get("exchange", "NSE"),
            "about": about,
            "industry": industry,
            "competitors": competitors,
            "market_share": market_share,
            "market_cap_cr": mcap_cr,
            "headquarters": headquarters,
            "website": website,
            "employees": employees,
            "key_executive": key_executive,
            "profile_updated_at": now_iso,
        }

        # Only persist if we got meaningful data (don't stamp empty profile as fresh)
        if about or industry or mcap_cr is not None or competitors:
            store.update_company_profile(sym_u, updated)

        return updated
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT_SYMBOLS.discard(sym_u)
