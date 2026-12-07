"""
Deterministic Cap-Size Profiles, Sector Catalyst Rules, Polarity & Date Helpers.

Single source of truth shared across:
  - tools/catalyst_scorer.py
  - tools/catalyst_ingestion.py
  - tools/catalyst_scanner.py
  - agents/synthesizer_agent.py
  - tools/swing_5d_engine.py

Strictly read-only advisory. No order placement or execution.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from config import SYMBOLS_FILE_PATH

# --------------------------------------------------------------------------------------------------
# 1. Cap-Size Profiles (LARGE_CAP vs MID_SMALL_CAP)
# --------------------------------------------------------------------------------------------------

CAP_PROFILE_WEIGHTS: Dict[str, Dict[str, float]] = {
    "LARGE_CAP": {
        "pattern": 2.6,
        "trend": 2.5,
        "momentum": 1.0,
        "volume": 0.8,
        "news": 1.2,
        "catalyst": 1.6,
        "macro": 1.5,
        "fundamental": 1.6,
        "historical": 0.5,
    },
    "MID_SMALL_CAP": {
        "pattern": 3.0,
        "trend": 1.8,
        "momentum": 1.0,
        "volume": 1.4,
        "news": 1.1,
        "catalyst": 2.6,
        "macro": 0.6,
        "fundamental": 0.9,
        "historical": 0.5,
    },
}

SWING_5D_PROFILES: Dict[str, Dict[str, float]] = {
    "LARGE_CAP": {
        "atr_min_pct": 1.0,
        "atr_max_pct": 3.2,
        "target_min_pct": 4.0,
        "target_max_pct": 7.0,
        "atr_tp_mult": 2.5,
        "stop_min_pct": 2.5,
        "stop_max_pct": 3.5,
        "atr_sl_mult": 1.1,
        "min_rr": 1.5,
        "min_turnover_cr": 50.0,
    },
    "MID_SMALL_CAP": {
        "atr_min_pct": 2.2,
        "atr_max_pct": 6.5,
        "target_min_pct": 10.0,
        "target_max_pct": 15.0,
        "atr_tp_mult": 3.0,
        "stop_min_pct": 4.0,
        "stop_max_pct": 6.0,
        "atr_sl_mult": 1.2,
        "min_rr": 1.8,
        "min_turnover_cr": 20.0,
    },
}

SYNTH_LEVEL_PROFILES: Dict[str, Dict[str, float]] = {
    "LARGE_CAP": {
        "swing_tp_cap_mult": 1.12,
        "swing_tp_fallback_mult": 1.07,
        "atr_min_risk_mult": 1.3,
        "atr_max_risk_mult": 2.4,
        "min_risk_floor": 0.015,
        "max_risk_cap": 0.055,
        "no_atr_sl_hi": 0.975,
        "no_atr_sl_lo": 0.955,
        "min_rr": 1.6,
    },
    "MID_SMALL_CAP": {
        "swing_tp_cap_mult": 1.20,
        "swing_tp_fallback_mult": 1.15,
        "atr_min_risk_mult": 1.5,
        "atr_max_risk_mult": 3.0,
        "min_risk_floor": 0.015,
        "max_risk_cap": 0.12,
        "no_atr_sl_hi": 0.965,
        "no_atr_sl_lo": 0.92,
        "min_rr": 1.8,
    },
}

_META_LOCK = threading.Lock()
_META_CACHE: Dict[str, Any] = {"mtime": None, "map": {}}


def parse_market_cap_cr(raw_mcap: Any) -> Optional[float]:
    """Converts raw INR (> 1e8 -> / 1e7) or INR Crores float/string to INR Crores."""
    if raw_mcap is None or isinstance(raw_mcap, bool):
        return None
    if isinstance(raw_mcap, str):
        s = raw_mcap.strip().replace(",", "")
        if not s or s.upper() in ("N/A", "NA", "NONE", "NULL", "-"):
            return None
        try:
            val = float(s)
        except ValueError:
            return None
    else:
        try:
            val = float(raw_mcap)
        except (TypeError, ValueError):
            return None
    if not math.isfinite(val) or val <= 0:
        return None
    # yfinance marketCap is in raw INR (e.g. 1e11 = Rs 10,000 Cr)
    if val > 1e8:
        return round(val / 1e7, 2)
    return round(val, 2)


def get_symbol_metadata_map() -> Dict[str, Dict[str, Any]]:
    """Mtime-cached reader of symbols.json mapping SYMBOL -> {sector, tags, name}."""
    path = SYMBOLS_FILE_PATH
    if not path or not os.path.exists(path):
        return {}
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    with _META_LOCK:
        if _META_CACHE["mtime"] == mtime and _META_CACHE["map"]:
            return _META_CACHE["map"]
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        items = raw.get("symbols", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        out: Dict[str, Dict[str, Any]] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            sym = str(item.get("symbol") or "").upper().strip()
            if sym:
                out[sym] = {
                    "symbol": sym,
                    "name": item.get("name") or sym,
                    "sector": item.get("sector") or "",
                    "tags": list(item.get("tags") or []),
                }
        with _META_LOCK:
            _META_CACHE["mtime"] = mtime
            _META_CACHE["map"] = out
        return out
    except Exception:
        return {}


def classify_cap_profile(
    symbol: str = "",
    market_cap_cr: Optional[float] = None,
    tags: Optional[List[str]] = None,
) -> str:
    """
    Classifies a stock into 'LARGE_CAP' or 'MID_SMALL_CAP':
      1. Explicit market_cap_cr >= 85,000 Cr -> LARGE_CAP; < 85,000 Cr -> MID_SMALL_CAP.
      2. Tags (provided or from symbols.json): 'Nifty 100' -> LARGE_CAP; 'Midcap 100' -> MID_SMALL_CAP.
      3. Fallback to tools.portfolio_analytics.classify_sebi_cap_tier(symbol).
    """
    if market_cap_cr is not None and math.isfinite(market_cap_cr) and market_cap_cr > 0:
        return "LARGE_CAP" if market_cap_cr >= 85000.0 else "MID_SMALL_CAP"

    sym_u = str(symbol or "").upper().strip()
    eff_tags = list(tags or [])
    if not eff_tags and sym_u:
        meta = get_symbol_metadata_map().get(sym_u)
        if meta:
            eff_tags = list(meta.get("tags") or [])

    tag_lowers = {str(t).strip().lower() for t in eff_tags}
    if "nifty 100" in tag_lowers or "large cap" in tag_lowers:
        return "LARGE_CAP"
    if "midcap 100" in tag_lowers or "mid cap" in tag_lowers or "small cap" in tag_lowers:
        return "MID_SMALL_CAP"

    if sym_u:
        try:
            from tools.portfolio_analytics import classify_sebi_cap_tier
            tier = classify_sebi_cap_tier(sym_u)
            if tier == "Large Cap":
                return "LARGE_CAP"
        except Exception:
            pass
    return "MID_SMALL_CAP"


# --------------------------------------------------------------------------------------------------
# 2. Sector-Specific Catalyst Rules & Polarity Detection
# --------------------------------------------------------------------------------------------------

_RE_SECTOR_REAL_ESTATE = re.compile(
    r"(real\s*estate|construction|building\s*materials|textile|apparel|hospitality)",
    re.I,
)
_RE_TEXT_REAL_ESTATE = re.compile(
    r"\b(plot\s*launch|plotted\s*development|land\s*monetization|land\s*parcel|township|pre[-\s]?sales|rera|gdv|gross\s*development\s*value)\b",
    re.I,
)
_RE_SECTOR_CAPGOODS = re.compile(
    r"(capital\s*goods|defence|defense|aerospace|epc|infrastructure|heavy\s*engineering|electrical|power\s*equipment|renewable|railway|water|steel|logistics|industrial)",
    re.I,
)
_RE_SECTOR_PHARMA = re.compile(
    r"(pharma|healthcare|chemical|specialty\s*materials|advanced\s*materials|biotech|hospital)",
    re.I,
)
_RE_SECTOR_IT = re.compile(
    r"(it\s*services|it\s*&\s*digital|digital|software|engineering\s*r&d|technology\s*hardware|technology|bpo)",
    re.I,
)
_RE_SECTOR_BFSI = re.compile(
    r"(bank|nbfc|financial\s*services|insurance|housing\s*finance|microfinance|capital\s*markets)",
    re.I,
)

_SECTOR_KEYWORD_RULES: Dict[str, List[tuple]] = {
    "REAL_ESTATE_LAND": [
        (re.compile(r"\b(plot\s*launch|plotted\s*development|residential\s*plot|project\s*launch|new\s*launch)\b", re.I), "plot/project launch", 5.0),
        (re.compile(r"\b(land\s*monetization|land\s*parcel|joint\s*development|\bjda\b|township)\b", re.I), "land monetization/JDA", 4.0),
        (re.compile(r"\b(pre[-\s]?sales|booking\s*value|gdv|gross\s*development\s*value|rera)\b", re.I), "pre-sales/GDV", 3.5),
        (re.compile(r"\b(rbi\s*rate\s*cut|repo\s*rate\s*cut)\b", re.I), "rate-cut tailwind", 2.5),
    ],
    "CAPGOODS_DEFENCE_INFRA": [
        (re.compile(r"\b(order\s*win|bagged\s*order|secures?\s*order|letter\s*of\s*award|\bloa\b|\bl1\s*bidder\b|work\s*order|contract\s*worth)\b", re.I), "order win/LOA", 4.0),
        (re.compile(r"\b(defence|ministry\s*of\s*defence|\bmod\b|railway|pib|govt\s*tender|epc\s*order)\b", re.I), "defence/infra/PIB tender", 3.0),
        (re.compile(r"\b(greenfield|brownfield|capex|plant\s*commissioning|commissioned|capacity\s*expansion)\b", re.I), "greenfield capex/commissioning", 3.5),
    ],
    "PHARMA_CHEM": [
        (re.compile(r"\b(usfda|fda\s*approval|\banda\b|\beir\b|establishment\s*inspection\s*report)\b", re.I), "USFDA/ANDA/EIR", 5.0),
        (re.compile(r"\b(zero\s*observations?|form\s*483\s*cleared|nai|no\s*action\s*indicated)\b", re.I), "clean FDA inspection", 4.0),
        (re.compile(r"\b(new\s*molecule|cdmo|crams|plant\s*commissioning|commissioned|specialty\s*chemical)\b", re.I), "molecule/CDMO/commissioning", 3.5),
    ],
    "IT_EXPORT": [
        (re.compile(r"\b(large\s*deal|mega\s*deal|\btcv\b|total\s*contract\s*value|multi[-\s]?year\s*deal)\b", re.I), "large TCV deal", 4.5),
        (re.compile(r"\b(ai\s*partnership|ai\s*transformation|ai\s*deal|cloud\s*partnership|cloud\s*deal|gen\s*ai|digital\s*transformation|strategic\s*deal)\b", re.I), "AI/cloud deal", 3.0),
        (re.compile(r"\b(usd/inr|rupee\s*depreciation|export\s*tailwind)\b", re.I), "FX export tailwind", 2.0),
    ],
    "BFSI": [
        (re.compile(r"\b(credit\s*growth|loan\s*growth|deposit\s*growth|aum\s*growth|disbursement)\b", re.I), "credit/deposit growth", 3.5),
        (re.compile(r"\b(nim\s*expansion|net\s*interest\s*margin|gnpa|nnpa|asset\s*quality\s*improv)\b", re.I), "NIM/asset quality", 3.5),
        (re.compile(r"\b(rbi\s*approval|lifts?\s*curbs|curbs?\s*lifted|embargo\s*lifted)\b", re.I), "RBI regulatory clearance", 4.0),
    ],
}

_RE_POS_OVERRIDE = re.compile(
    r"\b(ban\s+lifted|lifts?\s+ban|lifts?\s+curbs|curbs?\s+lifted|zero\s+observations?|"
    r"form\s+483\s+cleared|embargo\s+lifted|penalty\s+waived|penalty\s+set\s+aside|"
    r"no\s+action\s+indicated)\b",
    re.I,
)
_RE_NEG_CATALYST = re.compile(
    r"\b(rescission|termination|terminated|order\s+cancellation|cancels?\s+order|"
    r"sebi\s+probe|sebi\s+order|fraud|scam|debt\s+default|ed\s+raid|cbi\s+probe|"
    r"nclt|insolvency|plant\s+shutdown|fda\s+warning|usfda\s+warning|import\s+alert|"
    r"\boai\b|official\s+action\s+indicated|auditor\s+resign|credit\s+downgrade|"
    r"regulatory\s+ban|tax\s+notice|penalty)\b",
    re.I,
)


def classify_sector_bucket(sector: str = "", text: str = "") -> str:
    """Maps a company's sector (or announcement context) into one of 6 catalyst buckets."""
    sec = str(sector or "")
    txt = str(text or "")
    if _RE_SECTOR_REAL_ESTATE.search(sec) or _RE_TEXT_REAL_ESTATE.search(txt):
        return "REAL_ESTATE_LAND"
    if _RE_SECTOR_CAPGOODS.search(sec):
        return "CAPGOODS_DEFENCE_INFRA"
    if _RE_SECTOR_PHARMA.search(sec):
        return "PHARMA_CHEM"
    if _RE_SECTOR_IT.search(sec):
        return "IT_EXPORT"
    if _RE_SECTOR_BFSI.search(sec):
        return "BFSI"
    return "GENERAL"


def detect_catalyst_polarity(title: str, summary: str = "", category: str = "") -> str:
    """
    Returns 'BEARISH' or 'BULLISH' for corporate catalysts with negation-safe positive overrides.
    """
    if str(category or "").upper().strip() == "NEGATIVE_CATALYST":
        return "BEARISH"
    blob = f"{title or ''} {summary or ''}"
    if _RE_POS_OVERRIDE.search(blob):
        return "BULLISH"
    if _RE_NEG_CATALYST.search(blob):
        return "BEARISH"
    return "BULLISH"


def match_sector_catalyst(
    sector: str,
    text: str,
    deal_value_cr: Optional[float] = None,
    annual_revenue_cr: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Computes deterministic sector-specific keyword matches, score bonus (0..10),
    and synthesizer signal multiplier (1.0..1.35).
    """
    bucket = classify_sector_bucket(sector, text)
    rules = _SECTOR_KEYWORD_RULES.get(bucket, [])
    matched_keywords: List[str] = []
    raw_bonus = 0.0

    blob = str(text or "")
    for pat, label, pts in rules:
        if pat.search(blob):
            matched_keywords.append(label)
            raw_bonus += pts

    # Cross-sector check if GENERAL sector has explicit real-estate/launch or USFDA/TCV cues
    if bucket == "GENERAL" and blob:
        for b_name in ("REAL_ESTATE_LAND", "PHARMA_CHEM", "CAPGOODS_DEFENCE_INFRA", "IT_EXPORT", "BFSI"):
            for pat, label, pts in _SECTOR_KEYWORD_RULES[b_name]:
                if pat.search(blob):
                    matched_keywords.append(label)
                    raw_bonus += pts * 0.7

    # Materiality booster for CapGoods / Defence / Infra (>= 10% of annual revenue)
    mat_ratio = None
    if deal_value_cr and annual_revenue_cr and annual_revenue_cr > 0:
        mat_ratio = deal_value_cr / annual_revenue_cr
        if bucket == "CAPGOODS_DEFENCE_INFRA" and mat_ratio >= 0.10:
            if "materiality>=10%rev" not in matched_keywords:
                matched_keywords.append("materiality>=10%rev")
            raw_bonus = max(raw_bonus + 4.0, 10.0)
        elif mat_ratio >= 0.10:
            raw_bonus += 2.5

    caps = {
        "REAL_ESTATE_LAND": 8.0,
        "CAPGOODS_DEFENCE_INFRA": 10.0,
        "PHARMA_CHEM": 9.0,
        "IT_EXPORT": 7.0,
        "BFSI": 7.0,
        "GENERAL": 6.0,
    }
    score_bonus = round(min(caps.get(bucket, 6.0), raw_bonus), 1)

    if score_bonus >= 9.0 or (bucket == "CAPGOODS_DEFENCE_INFRA" and mat_ratio is not None and mat_ratio >= 0.10):
        mult = 1.35
    elif score_bonus >= 7.0:
        mult = 1.30
    elif score_bonus >= 5.0:
        mult = 1.25
    elif score_bonus >= 3.0:
        mult = 1.20
    elif score_bonus > 0.0:
        mult = 1.10
    else:
        mult = 1.00

    return {
        "sector_bucket": bucket,
        "matched_keywords": matched_keywords,
        "score_bonus": score_bonus,
        "signal_multiplier": mult,
    }


# --------------------------------------------------------------------------------------------------
# 3. Date Normalization & Recency
# --------------------------------------------------------------------------------------------------

_TRUNCATED_DMY_RE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{3})$")
_FULL_DMY_RE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})")


def normalize_announced_date(raw_date: Any, fallback_ts: Optional[str] = None) -> str:
    """
    Normalizes NSE/BSE/ISO date strings (and legacy truncated '30-Nov-202' rows) into 'YYYY-MM-DD'.
    """
    raw = str(raw_date or "").strip()
    fb = str(fallback_ts or "").strip()

    if raw:
        # 1. Exact ISO prefix YYYY-MM-DD
        m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", raw)
        if m_iso:
            try:
                dt = datetime.strptime(m_iso.group(0), "%Y-%m-%d")
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                pass

        # 2. Compact YYYYMMDD
        m_cmp = re.match(r"^(\d{4})(\d{2})(\d{2})$", raw[:8])
        if m_cmp and raw[:8].isdigit():
            try:
                dt = datetime.strptime(raw[:8], "%Y%m%d")
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                pass

        # 3. NSE/BSE DD-Mon-YYYY (optionally with HH:MM:SS)
        m_dmy = _FULL_DMY_RE.match(raw)
        if m_dmy:
            part = f"{int(m_dmy.group(1)):02d}-{m_dmy.group(2).title()}-{m_dmy.group(3)}"
            try:
                dt = datetime.strptime(part, "%d-%b-%Y")
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                pass

        # 4. Other common slash/dash formats
        for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d %b %Y"):
            try:
                dt = datetime.strptime(raw[:11].strip(), fmt)
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                continue

        # 5. Legacy truncated '30-Nov-202' repaired from fallback_ts year
        m_trunc = _TRUNCATED_DMY_RE.match(raw)
        if m_trunc and len(fb) >= 4 and fb[:4].isdigit() and fb[:3] == m_trunc.group(3):
            repaired = f"{int(m_trunc.group(1)):02d}-{m_trunc.group(2).title()}-{fb[:4]}"
            try:
                dt = datetime.strptime(repaired, "%d-%b-%Y")
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                pass

    if fb:
        m_fb = re.match(r"^(\d{4})-(\d{2})-(\d{2})", fb)
        if m_fb:
            try:
                dt = datetime.strptime(m_fb.group(0), "%Y-%m-%d")
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                pass

    return datetime.now().strftime("%Y-%m-%d")


def catalyst_age_days(event: Dict[str, Any], ref_date: Optional[date] = None) -> Optional[int]:
    """Returns non-negative age in days for a catalyst event, or None if unparseable."""
    if not isinstance(event, dict):
        return None
    raw_ann = event.get("announced_at")
    fb = event.get("created_at")
    if not raw_ann and not fb:
        return None
    iso = normalize_announced_date(raw_ann, fallback_ts=fb)
    try:
        ev_dt = datetime.strptime(iso, "%Y-%m-%d").date()
    except ValueError:
        return None
    ref = ref_date or datetime.now().date()
    return max(0, (ref - ev_dt).days)


def catalyst_recency_weight(age_days: Optional[int]) -> float:
    """Recency decay multiplier for catalyst events (<=3d: 1.0 ... >21d: 0.0)."""
    if age_days is None:
        return 0.70
    if age_days <= 3:
        return 1.0
    if age_days <= 7:
        return 0.85
    if age_days <= 14:
        return 0.65
    if age_days <= 21:
        return 0.45
    return 0.0
