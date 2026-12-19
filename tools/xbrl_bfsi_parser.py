"""
Zero-Cost SEBI / NSE / BSE XBRL Banking & NBFC KPI Parser.

Parses standard Indian regulatory XBRL quarterly/annual banking filings (XML)
using Python stdlib `xml.etree.ElementTree` (zero external dependencies) to extract:
  - Gross NPA % (GNPA)
  - Net NPA % (NNPA)
  - Capital Adequacy Ratio (CRAR / Basel III %)
  - Net Interest Margin (NIM %, direct or derived from NII / Advances)
  - Credit Cost % (Provisions / Advances)
  - CASA % (when disclosed)
  - Deterministic BFSI Asset Quality Rating & Red Flags

Strictly Read-Only & Advisory Mode Only.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

# Canonical SEBI / NSE / BSE XBRL local tag aliases (case-insensitive)
_TAG_ALIASES: Dict[str, tuple[str, ...]] = {
    "gnpa_pct": (
        "percentageofgrossnonperformingassets",
        "grossnonperformingassetspercentage",
        "percentageofgrossnpa",
        "grossnpapercentage",
    ),
    "nnpa_pct": (
        "percentageofnetnonperformingassets",
        "netnonperformingassetspercentage",
        "percentageofnetnpa",
        "netnpapercentage",
    ),
    "crar_pct": (
        "capitaladequacyratio",
        "capitaladequacyratios",
        "baseliiicapitaladequacyratio",
        "capitaltoriskweightedassetsratio",
    ),
    "casa_pct": (
        "casaratio",
        "percentageofcasa",
        "casapercentage",
    ),
    "nim_pct": (
        "netinterestmargin",
        "netinterestmarginpercentage",
    ),
    "interest_earned": (
        "interestearned",
        "interestincome",
    ),
    "interest_expended": (
        "interestexpended",
        "financecosts",
    ),
    "provisions": (
        "provisionsotherthantaxandcontingencies",
        "provisionsandcontingencies",
        "impairmentonfinancialinstruments",
    ),
    "advances": (
        "advances",
        "loansandadvances",
        "loans",
    ),
    "deposits": (
        "deposits",
    ),
}

# Build reverse lookup: normalized tag -> canonical field
_NORM_TAG_MAP: Dict[str, str] = {
    alias: field for field, aliases in _TAG_ALIASES.items() for alias in aliases
}


def _local_name(tag: str) -> str:
    if "}" in tag:
        tag = tag.rsplit("}", 1)[1]
    elif ":" in tag:
        tag = tag.rsplit(":", 1)[1]
    return tag.strip().lower()


def _to_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        s = str(val).replace(",", "").replace("%", "").strip()
        if not s:
            return None
        f = float(s)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def parse_bfsi_xbrl_xml(xml_content: str, symbol: str = "", annualized_factor: float = 1.0) -> Dict[str, Any]:
    """
    Parses a SEBI/NSE/BSE Banking or NBFC XBRL XML string into deterministic BFSI KPIs.
    Set `annualized_factor=4.0` for single-quarter P&L flows (Interest Earned/Expended, Provisions)
    or `1.0` for full-year filings.
    """
    sym = symbol.upper().strip()
    if not xml_content or not xml_content.strip():
        return {"symbol": sym, "available": False}

    try:
        root = ET.fromstring(xml_content)
    except ET.ParseError:
        return {"symbol": sym, "available": False, "error": "Invalid XBRL XML"}

    extracted: Dict[str, float] = {}
    for elem in root.iter():
        lname = _local_name(elem.tag)
        field = _NORM_TAG_MAP.get(lname)
        if not field or field in extracted:
            continue
        num = _to_float(elem.text)
        if num is not None:
            extracted[field] = num

    if not extracted:
        return {"symbol": sym, "available": False}

    gnpa = extracted.get("gnpa_pct")
    nnpa = extracted.get("nnpa_pct")
    crar = extracted.get("crar_pct")
    casa = extracted.get("casa_pct")
    nim = extracted.get("nim_pct")
    int_earned = extracted.get("interest_earned")
    int_exp = extracted.get("interest_expended")
    provisions = extracted.get("provisions")
    advances = extracted.get("advances")

    nii: Optional[float] = None
    if int_earned is not None and int_exp is not None:
        nii = round(int_earned - int_exp, 2)

    # Derive NIM proxy if not explicitly tagged
    nim_derived = False
    if nim is None and nii is not None and advances and advances > 0:
        nim = round(((nii * annualized_factor) / advances) * 100.0, 2)
        nim_derived = True

    credit_cost_pct: Optional[float] = None
    if provisions is not None and advances and advances > 0:
        credit_cost_pct = round(((provisions * annualized_factor) / advances) * 100.0, 2)

    # Deterministic Indian Banking Asset Quality & Capitalization Audit
    red_flags: List[str] = []
    if gnpa is not None:
        if gnpa > 5.0:
            red_flags.append(f"Elevated Gross NPA ({gnpa:.2f}% > 5.0% stress threshold)")
        elif gnpa > 3.0:
            red_flags.append(f"Moderate Gross NPA watch ({gnpa:.2f}%)")
    if nnpa is not None and nnpa > 1.5:
        red_flags.append(f"High Net NPA ({nnpa:.2f}% > 1.5% threshold)")
    if crar is not None and crar < 11.5:
        red_flags.append(f"Thin Capital Adequacy (CRAR {crar:.2f}% < 11.5% RBI buffer)")
    if credit_cost_pct is not None and credit_cost_pct > 2.0:
        red_flags.append(f"High Credit Cost ({credit_cost_pct:.2f}% of advances)")

    if (
        (gnpa is not None and gnpa > 5.0)
        or (nnpa is not None and nnpa > 2.0)
        or (crar is not None and crar < 11.5)
    ):
        rating = "STRESSED"
    elif red_flags:
        rating = "WATCH"
    elif (
        (gnpa is None or gnpa < 2.0)
        and (nnpa is None or nnpa < 0.75)
        and (crar is None or crar >= 15.0)
    ):
        rating = "EXCELLENT"
    else:
        rating = "HEALTHY"

    return {
        "symbol": sym,
        "available": True,
        "gnpa_pct": round(gnpa, 2) if gnpa is not None else None,
        "nnpa_pct": round(nnpa, 2) if nnpa is not None else None,
        "crar_pct": round(crar, 2) if crar is not None else None,
        "casa_pct": round(casa, 2) if casa is not None else None,
        "nim_pct": round(nim, 2) if nim is not None else None,
        "nim_derived": nim_derived,
        "nii": nii,
        "credit_cost_pct": credit_cost_pct,
        "advances": advances,
        "deposits": extracted.get("deposits"),
        "bfsi_asset_quality_rating": rating,
        "red_flags": red_flags,
    }


def parse_bfsi_xbrl_file(path: Union[str, Path], symbol: str = "", annualized_factor: float = 1.0) -> Dict[str, Any]:
    """Reads and parses a local XBRL XML file."""
    p = Path(path)
    if not p.exists():
        return {"symbol": symbol.upper().strip(), "available": False}
    return parse_bfsi_xbrl_xml(p.read_text(encoding="utf-8", errors="ignore"), symbol=symbol, annualized_factor=annualized_factor)
