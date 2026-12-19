"""
Pure sector classification, valuation benchmark tables, and safe numeric helpers
for the Forensic Financial Analysis Engine.

Strictly Read-Only & Advisory Mode (No broker order placement).
"""

from typing import Dict, Any, Optional
import math
import re

_CAPITAL_MARKETS_RE = re.compile(
    r"\b(capital markets|fintech|exchange|exchanges|depository|broking|brokerage|wealth|asset management|amc|credit rating)\b",
    re.I,
)
_CAPITAL_MARKETS_SYMBOLS = {
    "BSE", "NSE", "CDSL", "MCX", "IEX", "ANGELONE", "GROWW", "360ONE", "5PAISA",
    "CAMS", "KFINTECH", "MOTILALOFS", "NUVAMA", "ANANDRATHI", "PRUDENT",
    "HDFCAMC", "NAM-INDIA", "UTIAMC", "ABSLAMC", "CRISIL", "ICRA", "CAREERP",
}
_BFSI_RE = re.compile(
    r"\b(bank|banking|nbfc|financial services|insurance|housing finance|microfinance)\b",
    re.I,
)


def _is_capital_markets(sector: str, symbol: str = "") -> bool:
    if symbol and symbol.upper().strip() in _CAPITAL_MARKETS_SYMBOLS:
        return True
    return bool(sector and _CAPITAL_MARKETS_RE.search(sector))


def _is_bfsi_sector(sector: str, symbol: str = "") -> bool:
    if _is_capital_markets(sector, symbol):
        return False
    return bool(sector and _BFSI_RE.search(sector))


_SECTOR_VALUATION_BENCHMARKS: Dict[str, Dict[str, float]] = {
    "CAPITAL_MARKETS": {"norm_pe": 38.0, "norm_ev_ebitda": 24.0, "norm_margin_pct": 30.0},
    "DEFENCE": {"norm_pe": 35.0, "norm_ev_ebitda": 22.0, "norm_margin_pct": 14.0},
    "EMS": {"norm_pe": 40.0, "norm_ev_ebitda": 23.0, "norm_margin_pct": 3.5},
    "FMCG": {"norm_pe": 36.0, "norm_ev_ebitda": 22.0, "norm_margin_pct": 11.0},
    "CONSUMER": {"norm_pe": 35.0, "norm_ev_ebitda": 21.0, "norm_margin_pct": 10.0},
    "CAPITAL_GOODS": {"norm_pe": 33.0, "norm_ev_ebitda": 20.0, "norm_margin_pct": 9.0},
    "IT": {"norm_pe": 26.0, "norm_ev_ebitda": 16.5, "norm_margin_pct": 14.5},
    "PHARMA": {"norm_pe": 27.0, "norm_ev_ebitda": 17.0, "norm_margin_pct": 14.0},
    "CHEMICALS": {"norm_pe": 30.0, "norm_ev_ebitda": 18.0, "norm_margin_pct": 11.5},
    "AUTO": {"norm_pe": 24.0, "norm_ev_ebitda": 14.5, "norm_margin_pct": 7.0},
    "TELECOM": {"norm_pe": 28.0, "norm_ev_ebitda": 13.0, "norm_margin_pct": 10.0},
    "INFRA": {"norm_pe": 24.0, "norm_ev_ebitda": 13.5, "norm_margin_pct": 9.0},
    "ENERGY": {"norm_pe": 18.0, "norm_ev_ebitda": 10.0, "norm_margin_pct": 8.0},
    "METALS": {"norm_pe": 15.0, "norm_ev_ebitda": 8.5, "norm_margin_pct": 7.5},
    "DEFAULT": {"norm_pe": 24.0, "norm_ev_ebitda": 14.5, "norm_margin_pct": 10.0},
}


def _get_sector_valuation_benchmark(sector: str, symbol: str = "") -> Dict[str, float]:
    if _is_capital_markets(sector, symbol):
        return _SECTOR_VALUATION_BENCHMARKS["CAPITAL_MARKETS"]
    sec_l = str(sector or "").lower()
    if any(k in sec_l for k in ("electronics manufacturing", "ems", "semiconductor")):
        return _SECTOR_VALUATION_BENCHMARKS["EMS"]
    if any(k in sec_l for k in ("defence", "aerospace", "shipbuilding")):
        return _SECTOR_VALUATION_BENCHMARKS["DEFENCE"]
    if any(k in sec_l for k in ("fmcg", "staples", "food", "beverage", "agri")):
        return _SECTOR_VALUATION_BENCHMARKS["FMCG"]
    if any(k in sec_l for k in ("consumer", "retail", "jewel", "paint")):
        return _SECTOR_VALUATION_BENCHMARKS["CONSUMER"]
    if any(k in sec_l for k in ("capital goods", "electrical", "engineering", "industrial", "machinery")):
        return _SECTOR_VALUATION_BENCHMARKS["CAPITAL_GOODS"]
    if any(k in sec_l for k in ("information technology", "technology", "software", "it services")):
        return _SECTOR_VALUATION_BENCHMARKS["IT"]
    if any(k in sec_l for k in ("pharma", "healthcare", "hospital", "drug")):
        return _SECTOR_VALUATION_BENCHMARKS["PHARMA"]
    if any(k in sec_l for k in ("chemical", "fertilizer", "agrochem")):
        return _SECTOR_VALUATION_BENCHMARKS["CHEMICALS"]
    if any(k in sec_l for k in ("auto", "vehicle", "tyre", "ancillar")):
        return _SECTOR_VALUATION_BENCHMARKS["AUTO"]
    if any(k in sec_l for k in ("telecom", "communication", "media")):
        return _SECTOR_VALUATION_BENCHMARKS["TELECOM"]
    if any(k in sec_l for k in ("infra", "construction", "logistics", "port", "cement", "realty", "real estate", "packaging")):
        return _SECTOR_VALUATION_BENCHMARKS["INFRA"]
    if any(k in sec_l for k in ("energy", "oil", "gas", "petrol", "power")):
        return _SECTOR_VALUATION_BENCHMARKS["ENERGY"]
    if any(k in sec_l for k in ("metal", "mining", "steel", "aluminium")):
        return _SECTOR_VALUATION_BENCHMARKS["METALS"]
    return _SECTOR_VALUATION_BENCHMARKS["DEFAULT"]


def _num(val: Any, default: Optional[float] = None) -> Optional[float]:
    """Safely converts any input into a float or returns default."""
    if val is None or isinstance(val, bool):
        return default
    try:
        f = float(str(val).replace(",", "").strip())
        return f if math.isfinite(f) else default
    except (ValueError, TypeError):
        return default
