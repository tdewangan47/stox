"""
Company Profile Enrichment Service (Monthly Cached in SQLite `stocks` table).
Fetches deterministic company metadata (business summary, industry, competitors,
relative market share, market cap, HQ, website, employees, key executive) via yfinance
and caches it in the `stocks` table for 30 days.
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
import threading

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

        name = str(info.get("longName") or info.get("shortName") or (existing or {}).get("name") or sym_u).strip()
        sector = str(info.get("sector") or (existing or {}).get("sector") or "Indian Equities").strip()
        industry = str(info.get("industry") or (existing or {}).get("industry") or "").strip()
        about = str(info.get("longBusinessSummary") or (existing or {}).get("about") or "").strip()
        website = str(info.get("website") or (existing or {}).get("website") or "").strip()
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
