"""
Deterministic Major Sector -> Sub-Sector -> Multi-Sub-Sector Stock Taxonomy Engine.

Normalizes fragmented raw sector/sub_sector metadata into 12 clean Major Sectors,
canonical Sub-Sectors, and multi-sub-sector mappings so conglomerates and multi-segment
businesses show all sub-sectors they operate in.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


MAJOR_SECTORS: List[Dict[str, str]] = [
    {
        "id": "financial-services",
        "name": "Financial Services",
        "icon": "🏦",
        "color": "#38bdf8",
        "description": "Banks, NBFCs, insurance, capital markets, wealth & asset management, and fintech.",
    },
    {
        "id": "information-technology",
        "name": "Information Technology",
        "icon": "💻",
        "color": "#818cf8",
        "description": "IT services, enterprise software & SaaS, ER&D, and digital platforms.",
    },
    {
        "id": "energy-utilities",
        "name": "Energy & Utilities",
        "icon": "⚡",
        "color": "#f59e0b",
        "description": "Oil & gas, thermal & renewable power generation, transmission, and city gas.",
    },
    {
        "id": "healthcare-pharma",
        "name": "Healthcare & Pharma",
        "icon": "🧬",
        "color": "#10b981",
        "description": "Formulations, APIs & intermediates, hospitals, diagnostics, and medtech.",
    },
    {
        "id": "aerospace-defence",
        "name": "Aerospace & Defence",
        "icon": "🛡️",
        "color": "#14b8a6",
        "description": "Defence electronics, aircraft & helicopters, naval shipbuilding, missiles, munitions, and drones.",
    },
    {
        "id": "industrials-capital-goods",
        "name": "Industrials & Capital Goods",
        "icon": "⚙️",
        "color": "#f97316",
        "description": "Electrical equipment, industrial automation, heavy machinery, cables, and EMS.",
    },
    {
        "id": "infrastructure-real-estate",
        "name": "Infrastructure & Real Estate",
        "icon": "🏗️",
        "color": "#eab308",
        "description": "EPC construction, real estate, ports & logistics, railways, and cement.",
    },
    {
        "id": "metals-mining-materials",
        "name": "Metals, Mining & Materials",
        "icon": "⛏️",
        "color": "#94a3b8",
        "description": "Steel, non-ferrous metals, mining, specialty chemicals, and packaging.",
    },
    {
        "id": "consumer-discretionary-auto",
        "name": "Consumer Discretionary & Auto",
        "icon": "🚗",
        "color": "#ec4899",
        "description": "Automobiles, auto ancillaries, retail, durables, hospitality, media, and textiles.",
    },
    {
        "id": "consumer-staples-fmcg",
        "name": "Consumer Staples (FMCG)",
        "icon": "🛒",
        "color": "#22c55e",
        "description": "Packaged foods & beverages, personal & home care, agri, and diversified FMCG.",
    },
    {
        "id": "telecom-digital-infra",
        "name": "Telecom & Digital Infra",
        "icon": "📡",
        "color": "#06b6d4",
        "description": "Telecom operators, towers, networking equipment, and data center infrastructure.",
    },
    {
        "id": "conglomerates-diversified",
        "name": "Conglomerates & Diversified",
        "icon": "🌐",
        "color": "#a855f7",
        "description": "Multi-industry groups operating across 3+ distinct economic verticals.",
    },
    {
        "id": "broad-unclassified",
        "name": "Other / Unclassified",
        "icon": "📦",
        "color": "#64748b",
        "description": "Equities without assigned sector metadata yet.",
    },
]

MAJOR_SECTOR_BY_NAME: Dict[str, Dict[str, str]] = {m["name"]: m for m in MAJOR_SECTORS}


# Curated multi-sub-sector mappings for prominent NSE conglomerates & multi-segment leaders.
# Each entry: symbol -> (major_sector, [primary_sub_sector, secondary_sub_sector, ...])
MULTI_SUB_SECTOR_PROFILES: Dict[str, Tuple[str, List[str]]] = {
    "RELIANCE": (
        "Conglomerates & Diversified",
        ["Oil & Gas Refining", "Retail & E-Commerce", "Telecom Operators", "Renewable & New Energy"],
    ),
    "ADANIENT": (
        "Conglomerates & Diversified",
        ["Airports & Infra", "Roads & EPC", "Renewable & New Energy", "Data Centers & Digital Infra"],
    ),
    "LT": (
        "Infrastructure & Real Estate",
        ["EPC & Construction", "Aerospace & Defence", "Heavy Engineering", "IT Services & Consulting"],
    ),
    "ITC": (
        "Consumer Staples (FMCG)",
        ["Diversified FMCG", "Agri & Food Processing", "Paper & Packaging", "Hospitality & Hotels"],
    ),
    "TATAPOWER": (
        "Energy & Utilities",
        ["Power Generation", "Renewable & New Energy", "Power Transmission & Distribution", "EV Charging Infra"],
    ),
    "TATAMOTORS": (
        "Consumer Discretionary & Auto",
        ["Passenger Vehicles & EVs", "Commercial Vehicles", "Luxury Automobiles (JLR)"],
    ),
    "M&M": (
        "Consumer Discretionary & Auto",
        ["Passenger Vehicles & SUVs", "Farm Equipment & Tractors", "Financial Services (NBFC)", "IT Services & Consulting"],
    ),
    "BAJAJFINSV": (
        "Financial Services",
        ["Diversified NBFC", "General & Life Insurance", "Wealth & Asset Management"],
    ),
    "BAJFINANCE": (
        "Financial Services",
        ["Consumer Finance & NBFC", "Housing Finance", "Fintech & Payments"],
    ),
    "ABCAPITAL": (
        "Financial Services",
        ["Diversified NBFC", "Housing Finance", "Life & Health Insurance", "Wealth & Asset Management"],
    ),
    "JIOFIN": (
        "Financial Services",
        ["Diversified NBFC", "Fintech & Payments", "Wealth & Asset Management", "Insurance Broking"],
    ),
    "GRASIM": (
        "Metals, Mining & Materials",
        ["Cement & Building Materials", "Specialty Chemicals", "Textiles & Viscose", "Paints & Coatings"],
    ),
    "SIEMENS": (
        "Industrials & Capital Goods",
        ["Industrial Automation", "Power Transmission & Distribution", "Railways & Mobility Infra"],
    ),
    "ABB": (
        "Industrials & Capital Goods",
        ["Industrial Automation", "Electrical Equipment", "Robotics & Motion"],
    ),
    "CGPOWER": (
        "Industrials & Capital Goods",
        ["Electrical Equipment", "Railways & Mobility Infra", "Semiconductors & OSAT"],
    ),
    "BEL": (
        "Aerospace & Defence",
        ["Defence Electronics", "Radar & Missiles", "Railways & Homeland Security"],
    ),
    "HAL": (
        "Aerospace & Defence",
        ["Aircraft & Helicopters", "Aircraft MRO & Engines", "Defence Electronics"],
    ),
    "BDL": (
        "Aerospace & Defence",
        ["Missiles & Weapon Systems", "Defence Ammunition"],
    ),
    "MAZDOCK": (
        "Aerospace & Defence",
        ["Naval Shipbuilding & Submarines", "Marine Engineering"],
    ),
    "COCHINSHIP": (
        "Aerospace & Defence",
        ["Naval Shipbuilding", "Ship Repair & Marine Engineering"],
    ),
    "GRSE": (
        "Aerospace & Defence",
        ["Naval Shipbuilding & Warships", "Marine Engineering"],
    ),
    "DATAPATTNS": (
        "Aerospace & Defence",
        ["Defence Electronics", "Avionics & Radar Systems"],
    ),
    "PARAS": (
        "Aerospace & Defence",
        ["Defence Optics & Space", "Defence Electronics", "Heavy Engineering"],
    ),
    "SOLARINDS": (
        "Aerospace & Defence",
        ["Defence Ammunition & Explosives", "Industrial Explosives"],
    ),
    "MTARTECH": (
        "Aerospace & Defence",
        ["Space & Aerospace Components", "Nuclear & Clean Energy"],
    ),
    "ASTRAMICRO": (
        "Aerospace & Defence",
        ["Defence Electronics", "RF & Microwave Subsystems"],
    ),
    "ZENTEC": (
        "Aerospace & Defence",
        ["Anti-Drone & Combat Training", "Defence Electronics"],
    ),
    "BEML": (
        "Aerospace & Defence",
        ["Defence Vehicles & Mobility", "Rail & Metro Rolling Stock", "Mining Equipment"],
    ),
    "MIDHANI": (
        "Aerospace & Defence",
        ["Special Defence Alloys & Superalloys", "Space & Aerospace Materials"],
    ),
    "DCXINDIA": (
        "Aerospace & Defence",
        ["Defence Electronics", "Cable & Wire Harness Assemblies"],
    ),
    "IDEAFORGE": (
        "Aerospace & Defence",
        ["Defence Drones & UAVs", "Surveillance Tech"],
    ),
    "BHARTIARTL": (
        "Telecom & Digital Infra",
        ["Telecom Operators", "Data Centers & Digital Infra", "Fintech & Payments"],
    ),
    "NTPC": (
        "Energy & Utilities",
        ["Thermal Power Generation", "Renewable & New Energy", "Power Trading"],
    ),
    "ONGC": (
        "Energy & Utilities",
        ["Oil & Gas Exploration", "Oil & Gas Refining", "Renewable & New Energy"],
    ),
    "HINDALCO": (
        "Metals, Mining & Materials",
        ["Aluminium & Non-Ferrous", "Copper Smelting", "Specialty Alumina & Recycling"],
    ),
    "VEDL": (
        "Metals, Mining & Materials",
        ["Non-Ferrous & Mining", "Oil & Gas Exploration", "Power Generation"],
    ),
    "SRF": (
        "Metals, Mining & Materials",
        ["Specialty Chemicals", "Packaging Films", "Technical Textiles"],
    ),
    "PIDILITIND": (
        "Metals, Mining & Materials",
        ["Adhesives & Specialty Chemicals", "Construction Chemicals", "Consumer & Bazaar Products"],
    ),
    "TITAN": (
        "Consumer Discretionary & Auto",
        ["Jewellery & Retail", "Watches & Wearables", "Eyewear"],
    ),
    "TRENT": (
        "Consumer Discretionary & Auto",
        ["Fashion & Apparel Retail", "Grocery & Hypermarkets"],
    ),
    "DIXON": (
        "Industrials & Capital Goods",
        ["Electronics Manufacturing (EMS)", "Consumer Electronics", "IT Hardware & Telecom Equip"],
    ),
    "APARINDS": (
        "Industrials & Capital Goods",
        ["Cables & Conductors", "Specialty Transformer Oils", "Renewable & New Energy"],
    ),
    "ADANIPORTS": (
        "Infrastructure & Real Estate",
        ["Ports & Terminals", "Logistics & Warehousing", "Industrial SEZs"],
    ),
    "SUNPHARMA": (
        "Healthcare & Pharma",
        ["Specialty Pharma", "Branded Generics", "API & Bulk Drugs"],
    ),
    "APOLLOHOSP": (
        "Healthcare & Pharma",
        ["Hospitals & Healthcare", "Pharmacy Retail", "Diagnostics & Digital Health"],
    ),
    "HDFCBANK": (
        "Financial Services",
        ["Private Sector Banking", "Retail & Corporate Lending", "Capital Markets & Broking"],
    ),
    "ICICIBANK": (
        "Financial Services",
        ["Private Sector Banking", "General & Life Insurance", "Wealth & Asset Management"],
    ),
    "SBIN": (
        "Financial Services",
        ["Public Sector Banking", "Life & General Insurance", "Credit Cards & Payments", "Wealth & Asset Management"],
    ),
    "TCS": (
        "Information Technology",
        ["IT Services & Consulting", "Cloud & AI Platforms", "BFSI Tech Solutions"],
    ),
    "INFY": (
        "Information Technology",
        ["IT Services & Consulting", "Cloud & AI Platforms", "Enterprise SaaS (Finacle)"],
    ),
}


# Keyword rules to map raw `sector` strings to one of the 12 Major Sectors.
_SECTOR_RULES: List[Tuple[str, List[str]]] = [
    ("Financial Services", [
        "bank", "financial", "nbfc", "insurance", "capital market", "broking",
        "wealth", "asset management", "fintech", "housing finance", "microfinance",
    ]),
    ("Information Technology", [
        "information technology", "it & digital", "it services", "software",
        "saas", "tech", "digital platform", "er&d", "bpo", "kpo",
    ]),
    ("Healthcare & Pharma", [
        "pharma", "healthcare", "hospital", "diagnostic", "biotech", "medical", "lifescience",
    ]),
    ("Energy & Utilities", [
        "power", "energy", "oil", "gas", "renewable", "solar", "wind", "utilities", "coal", "petroleum",
    ]),
    ("Aerospace & Defence", [
        "defence", "defense", "aerospace", "missile", "shipbuilding", "naval",
        "avionics", "drone", "uav", "munitions", "ordnance",
    ]),
    ("Industrials & Capital Goods", [
        "capital goods", "electrical",
        "engineering", "industrial", "machinery", "electronics manufacturing", "ems",
        "automation", "cables", "transformers",
    ]),
    ("Infrastructure & Real Estate", [
        "infrastructure", "real estate", "construction", "cement", "building material",
        "ports", "logistics", "railways", "shipping", "airports", "epc",
    ]),
    ("Metals, Mining & Materials", [
        "metal", "mining", "steel", "aluminium", "copper", "zinc",
        "chemical", "fertilizer", "agrochemical", "packaging", "glass", "paper", "materials",
    ]),
    ("Consumer Discretionary & Auto", [
        "auto", "mobility", "retail", "consumer durable", "appliance", "textile",
        "apparel", "media", "entertainment", "hotel", "hospitality", "travel",
        "tourism", "jewellery", "footwear", "paint", "consumer & retail", "consumer discretionary",
    ]),
    ("Consumer Staples (FMCG)", [
        "fmcg", "fast moving", "food", "beverage", "agri", "dairy", "sugar",
        "tobacco", "personal care", "consumer staples",
    ]),
    ("Telecom & Digital Infra", [
        "telecom", "communication", "tower", "data center",
    ]),
    ("Conglomerates & Diversified", [
        "conglomerate", "diversified", "trading", "holding",
    ]),
]


def normalize_major_sector(raw_sector: str, raw_sub_sector: str = "") -> str:
    """Deterministically maps any raw sector/sub-sector string to 1 of 12 Major Sectors."""
    combined = f"{raw_sector or ''} {raw_sub_sector or ''}".strip().lower()
    if not combined or combined in ("indian equities", "equity", "nse", "other", "unknown", "n/a"):
        return "Other / Unclassified"

    for major_name, keywords in _SECTOR_RULES:
        for kw in keywords:
            if kw in combined:
                return major_name

    return "Other / Unclassified"


def extract_sub_sectors(
    symbol: str,
    raw_sector: str = "",
    raw_sub_sector: str = "",
    tags: Optional[List[str]] = None,
) -> Tuple[str, List[str]]:
    """
    Returns (major_sector, [sub_sector_1, sub_sector_2, ...]) for a stock.
    Splits compound sub_sector strings (e.g. 'Conductors, Cables & Specialty Oils')
    into clean individual sub-sectors so multi-segment exposure is preserved.
    """
    sym = str(symbol or "").upper().strip()
    if sym in MULTI_SUB_SECTOR_PROFILES:
        major, subs = MULTI_SUB_SECTOR_PROFILES[sym]
        return major, list(subs)

    major = normalize_major_sector(raw_sector, raw_sub_sector)

    sub_list: List[str] = []
    seen_lower = set()

    def _add(label: str) -> None:
        cleaned = re.sub(r"\s+", " ", str(label or "")).strip(" -_,;/|")
        if not cleaned or len(cleaned) < 2:
            return
        low = cleaned.lower()
        if low in ("indian equities", "other", "general", "n/a", "none"):
            return
        if low not in seen_lower:
            seen_lower.add(low)
            sub_list.append(cleaned)

    if raw_sub_sector and str(raw_sub_sector).strip():
        # Split on comma, semicolon, slash, or ' & ' when it joins distinct segments
        parts = re.split(r"[,;/|]+|\s+\+\s+", str(raw_sub_sector))
        for p in parts:
            p_clean = p.strip()
            # Split 'A & B' if both sides look like multi-word or distinct segments (length >= 4)
            if " & " in p_clean:
                amp_parts = [x.strip() for x in p_clean.split(" & ") if x.strip()]
                if len(amp_parts) >= 2 and all(len(x) >= 5 for x in amp_parts):
                    for ap in amp_parts:
                        _add(ap)
                    continue
            _add(p_clean)

    # If no sub_sector was provided, derive a clean sub-sector from raw_sector
    if not sub_list:
        rs = str(raw_sector or "").strip()
        if rs and rs.lower() not in ("indian equities", "other", "unknown", "n/a"):
            _add(rs)
        else:
            _add("General Equities")

    return major, sub_list


def build_sector_taxonomy(stocks_payload: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Builds the full Major Sector -> Sub-Sector -> Stocks taxonomy tree and
    multi-sub-sector cross-exposure graph from the current stock universe.
    """
    major_buckets: Dict[str, Dict[str, Any]] = {}
    for m in MAJOR_SECTORS:
        major_buckets[m["name"]] = {
            "id": m["id"],
            "name": m["name"],
            "icon": m["icon"],
            "color": m["color"],
            "description": m["description"],
            "stock_count": 0,
            "multi_sub_sector_count": 0,
            "bullish_count": 0,
            "bearish_count": 0,
            "neutral_count": 0,
            "_scores": [],
            "_sub_map": {},  # sub_name -> list[stock_summary]
            "_seen_symbols": set(),
        }

    multi_stocks: List[Dict[str, Any]] = []
    all_sub_sectors_set = set()

    for s in stocks_payload:
        if not isinstance(s, dict):
            continue
        sym = str(s.get("symbol") or "").upper().strip()
        if not sym:
            continue

        raw_sector = str(s.get("sector") or "")
        raw_sub = str(s.get("sub_sector") or "")
        tags = s.get("tags") if isinstance(s.get("tags"), list) else []

        major, sub_sectors = extract_sub_sectors(sym, raw_sector, raw_sub, tags)
        is_multi = len(sub_sectors) > 1

        # Extract lightweight display metrics from stock payload
        price_info = s.get("price_info") or {}
        synth = (s.get("synth_output") or {}).get("structured_signal") or {}
        verdict = str(synth.get("action_verdict") or "HOLD").upper()
        score = synth.get("confidence_percentage") or synth.get("confidence_score")
        try:
            score_val = float(score) if score is not None else None
        except (TypeError, ValueError):
            score_val = None

        stock_node = {
            "symbol": sym,
            "name": s.get("name") or sym,
            "raw_sector": raw_sector,
            "major_sector": major,
            "primary_sub_sector": sub_sectors[0],
            "sub_sectors": sub_sectors,
            "is_multi_sub_sector": is_multi,
            "price": price_info.get("current_price") or price_info.get("ltp"),
            "change_pct": price_info.get("change_pct"),
            "verdict": verdict,
            "score": score_val,
            "has_analysis": bool(s.get("has_analysis")),
        }

        bucket = major_buckets.get(major) or major_buckets["Other / Unclassified"]
        if sym not in bucket["_seen_symbols"]:
            bucket["_seen_symbols"].add(sym)
            bucket["stock_count"] += 1
            if is_multi:
                bucket["multi_sub_sector_count"] += 1
            if verdict in ("BUY", "ACCUMULATE"):
                bucket["bullish_count"] += 1
            elif verdict in ("SELL", "REDUCE"):
                bucket["bearish_count"] += 1
            else:
                bucket["neutral_count"] += 1
            if score_val is not None:
                bucket["_scores"].append(score_val)

        for sub in sub_sectors:
            all_sub_sectors_set.add((major, sub))
            bucket["_sub_map"].setdefault(sub, []).append(stock_node)

        if is_multi:
            multi_stocks.append(stock_node)

    # Finalize sorted major sectors list (drop empty buckets)
    major_list: List[Dict[str, Any]] = []
    for m in MAJOR_SECTORS:
        b = major_buckets[m["name"]]
        if b["stock_count"] == 0:
            continue
        scores = b["_scores"]
        avg_score = round(sum(scores) / len(scores), 1) if scores else None

        sub_list = []
        for sub_name, sub_stocks in b["_sub_map"].items():
            sub_stocks_sorted = sorted(
                sub_stocks,
                key=lambda x: (-(x["score"] or 0), x["symbol"]),
            )
            sub_list.append({
                "name": sub_name,
                "stock_count": len(sub_stocks_sorted),
                "multi_count": sum(1 for x in sub_stocks_sorted if x["is_multi_sub_sector"]),
                "bullish_count": sum(1 for x in sub_stocks_sorted if x["verdict"] in ("BUY", "ACCUMULATE")),
                "stocks": sub_stocks_sorted,
            })
        sub_list.sort(key=lambda x: (-x["stock_count"], x["name"]))

        major_list.append({
            "id": b["id"],
            "name": b["name"],
            "icon": b["icon"],
            "color": b["color"],
            "description": b["description"],
            "stock_count": b["stock_count"],
            "sub_sector_count": len(sub_list),
            "multi_sub_sector_count": b["multi_sub_sector_count"],
            "bullish_count": b["bullish_count"],
            "bearish_count": b["bearish_count"],
            "neutral_count": b["neutral_count"],
            "avg_score": avg_score,
            "sub_sectors": sub_list,
        })

    # Sort major sectors by stock count descending, keeping "Other / Unclassified" at the end
    major_list.sort(key=lambda x: (x["id"] == "broad-unclassified", -x["stock_count"], x["name"]))
    multi_stocks.sort(key=lambda x: (-len(x["sub_sectors"]), x["symbol"]))

    return {
        "summary": {
            "total_stocks": sum(m["stock_count"] for m in major_list),
            "major_sector_count": len(major_list),
            "sub_sector_count": len(all_sub_sectors_set),
            "multi_sub_sector_stocks_count": len(multi_stocks),
        },
        "major_sectors": major_list,
        "multi_sub_sector_stocks": multi_stocks,
    }
