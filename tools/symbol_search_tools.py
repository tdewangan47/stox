"""
Symbol Search & Management Tools for NSE Stock Predictor.
Enables searching the internet (Yahoo Finance / NSE search) for company tickers,
validating Indian equity symbols, and dynamically adding/removing symbols in symbols.json
and the persistent SQLite task queue.
"""

import os
import re
import json
import sqlite3
import threading
import time
from storage.cache_manager import open_db
import urllib.request
import urllib.parse
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from config import SYMBOLS_PARQUET_PATH, CACHE_DB_PATH
from storage.symbol_store import ParquetSymbolStore, get_symbol_store

_CATALOG_LOCK = threading.Lock()
_CATALOG_CACHE: Dict[str, Any] = {"loaded": False, "items": []}
_REMOTE_SEARCH_LOCK = threading.Lock()
_REMOTE_SEARCH_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_REMOTE_SEARCH_TTL = 600.0

_GENERIC_SECTORS = {
    "",
    "indian equities",
    "equities",
    "general",
    "other",
    "unknown",
    "n/a",
    "none",
    "unclassified",
    "other / diversified",
}

_YAHOO_INDUSTRY_MAP: Dict[str, Tuple[str, str, str]] = {
    "railroads": ("Capital Goods", "Railway Wagons & Rolling Stock", "Infra Buildout"),
    "aerospace & defense": ("Aerospace & Defence", "Defence & Aerospace Systems", "Defence"),
    "banks - regional": ("Banking & Financial Services", "Commercial & Retail Banking", "Credit & Finance"),
    "banks - diversified": ("Banking & Financial Services", "Commercial & Retail Banking", "Credit & Finance"),
    "credit services": ("Banking & Financial Services", "NBFC & Consumer Lending", "Credit & Finance"),
    "mortgage finance": ("Banking & Financial Services", "Housing Finance", "Credit & Finance"),
    "capital markets": ("Capital Markets", "Broking, Exchanges & Asset Management", "Credit & Finance"),
    "financial data & stock exchanges": ("Capital Markets", "Exchanges & Market Infrastructure", "Credit & Finance"),
    "asset management": ("Financial Services", "Wealth & Asset Management", "Credit & Finance"),
    "insurance - life": ("Banking & Financial Services", "Life Insurance & Protection", "Credit & Finance"),
    "insurance - property & casualty": ("Banking & Financial Services", "General Insurance", "Credit & Finance"),
    "insurance - diversified": ("Banking & Financial Services", "Insurance & Financial Protection", "Credit & Finance"),
    "insurance brokers": ("Banking & Financial Services", "Insurance Broking & Services", "Credit & Finance"),
    "information technology services": ("IT & Digital", "IT Services & Digital Engineering", "Digital & AI"),
    "software - application": ("IT & Digital", "Enterprise Software & SaaS", "Digital & AI"),
    "software - infrastructure": ("IT & Digital", "Cloud & Infrastructure Software", "Digital & AI"),
    "semiconductors": ("Semiconductors", "Semiconductors & Chip Design", "Semiconductors"),
    "semiconductor equipment & materials": ("Semiconductors", "Semiconductor Equipment & Materials", "Semiconductors"),
    "electronic components": ("Electronics Manufacturing", "EMS & Electronic Components", "Semiconductors"),
    "computer hardware": ("Technology Hardware", "Servers, HPC & Hardware Systems", "AI & Data Centres"),
    "communication equipment": ("Telecom Infrastructure", "Telecom & Network Equipment", "Telecom & Data"),
    "electrical equipment & parts": ("Electrical Equipment", "Transformers, Switchgear & Cables", "Grid & Electrification"),
    "specialty industrial machinery": ("Capital Goods", "Industrial Machinery & Equipment", "Capex & Automation"),
    "farm & heavy construction machinery": ("Capital Goods", "Heavy Construction & Mining Equipment", "Infra Buildout"),
    "metal fabrication": ("Precision Engineering", "Metal Fabrication & Industrial Parts", "Capex & Automation"),
    "tools & accessories": ("Industrial Machinery", "Industrial Tools & Machining", "Capex & Automation"),
    "engineering & construction": ("Infrastructure & Logistics", "Engineering, Procurement & Construction", "Infra Buildout"),
    "building materials": ("Building Materials", "Cement & Building Materials", "Infra Buildout"),
    "building products & equipment": ("Building Materials", "Building Products & Piping", "Urbanisation"),
    "steel": ("Metals & Mining", "Steel & Ferrous Metals", "Infra Buildout"),
    "aluminum": ("Metals & Mining", "Aluminium & Non-Ferrous Metals", "Critical Minerals"),
    "copper": ("Metals & Mining", "Copper & Industrial Metals", "Critical Minerals"),
    "other industrial metals & mining": ("Metals & Mining", "Metals, Mining & Smelting", "Critical Minerals"),
    "gold": ("Metals & Mining", "Precious Metals & Mining", "Critical Minerals"),
    "specialty chemicals": ("Specialty Chemicals", "Specialty & Performance Chemicals", "Specialty Chemicals"),
    "chemicals": ("Chemicals & Materials", "Industrial & Commodity Chemicals", "Specialty Chemicals"),
    "agricultural inputs": ("Chemicals & Materials", "Agrochemicals & Fertilizers", "Food & Exports"),
    "drug manufacturers - specialty & generic": ("Pharma & Healthcare", "Pharmaceuticals & Formulations", "Healthcare & Pharma"),
    "drug manufacturers - general": ("Pharma & Healthcare", "Pharmaceuticals & Biologics", "Healthcare & Pharma"),
    "biotechnology": ("Pharma & Healthcare", "Biotechnology & Life Sciences", "Healthcare & Pharma"),
    "medical care facilities": ("Pharma & Healthcare", "Hospitals & Healthcare Delivery", "Healthcare & Pharma"),
    "diagnostics & research": ("Pharma & Healthcare", "Diagnostics & Clinical Research", "Healthcare & Pharma"),
    "medical instruments & supplies": ("Pharma & Healthcare", "Medical Devices & Supplies", "Healthcare & Pharma"),
    "auto manufacturers": ("Auto & Mobility", "Vehicles, EVs & Mobility", "Auto & EV"),
    "auto parts": ("Auto Ancillaries", "Automotive Systems & Components", "Auto & Mobility"),
    "packaged foods": ("Food & Agri", "Packaged Foods & FMCG", "Food & Exports"),
    "farm products": ("Food & Agri", "Agri Products & Processing", "Food & Exports"),
    "beverages - non-alcoholic": ("Consumer & Retail", "Beverages & Refreshments", "Consumption"),
    "beverages - wineries & distilleries": ("Consumer & Retail", "Alcoholic Beverages", "Consumption"),
    "beverages - brewers": ("Consumer & Retail", "Breweries & Beverages", "Consumption"),
    "household & personal products": ("Consumer & Retail", "Personal Care & Household FMCG", "Consumption"),
    "apparel manufacturing": ("Consumer & Retail", "Textiles & Apparel", "Consumption"),
    "apparel retail": ("Consumer & Retail", "Apparel & Lifestyle Retail", "Consumption"),
    "footwear & accessories": ("Consumer & Retail", "Footwear & Accessories", "Consumption"),
    "specialty retail": ("Consumer & Retail", "Specialty Retail & Brands", "Consumption"),
    "department stores": ("Consumer & Retail", "Department & Value Retail", "Consumption"),
    "internet retail": ("Consumer & Retail", "E-Commerce & Digital Platforms", "Consumption"),
    "luxury goods": ("Consumer & Retail", "Jewellery & Luxury Retail", "Consumption"),
    "furnishings, fixtures & appliances": ("Consumer Durables", "Home Appliances & Durables", "Consumption"),
    "resorts & casinos": ("Hospitality & Travel", "Hotels & Resorts", "Travel & Tourism"),
    "lodging": ("Hospitality & Travel", "Hotels & Hospitality", "Travel & Tourism"),
    "airlines": ("Hospitality & Travel", "Aviation & Airlines", "Travel & Tourism"),
    "travel services": ("Hospitality & Travel", "Travel & Tourism Platforms", "Travel & Tourism"),
    "restaurants": ("Consumer & Retail", "QSR & Food Services", "Consumption"),
    "telecom services": ("Telecom", "Telecom Services & Infrastructure", "Telecom & Data"),
    "utilities - regulated electric": ("Power & Utilities", "Power Generation & Distribution", "Grid & Electrification"),
    "utilities - independent power producers": ("Power & Utilities", "Power Generation & IPP", "Power Demand"),
    "utilities - renewable": ("Renewable Energy", "Solar, Wind & Clean Power", "Renewables"),
    "solar": ("Renewable Energy Manufacturing", "Solar Cells & Modules", "Renewables"),
    "oil & gas integrated": ("Oil Gas & Energy", "Integrated Oil, Gas & Refining", "Energy Security"),
    "oil & gas refining & marketing": ("Oil Gas & Energy", "Refining & Fuel Marketing", "Energy Security"),
    "oil & gas e&p": ("Oil Gas & Energy", "Oil & Gas Exploration", "Energy Security"),
    "oil & gas equipment & services": ("Oil Gas & Energy", "Oilfield Equipment & Services", "Energy Security"),
    "utilities - regulated gas": ("Gas Utilities", "City Gas Distribution", "Energy Security"),
    "real estate - development": ("Real Estate & Construction", "Real Estate Development", "Urbanisation"),
    "real estate services": ("Real Estate & Construction", "Real Estate Services", "Urbanisation"),
    "packaging & containers": ("Packaging", "Packaging & Containers", "Packaging"),
    "paper & paper products": ("Packaging", "Paper & Packaging Products", "Packaging"),
    "integrated freight & logistics": ("Infrastructure & Logistics", "Freight & Express Logistics", "Infra Buildout"),
    "marine shipping": ("Infrastructure & Logistics", "Ports & Marine Shipping", "Logistics"),
    "trucking": ("Logistics", "Surface Freight & Logistics", "Logistics"),
    "waste management": ("Water Infrastructure", "Water & Waste Management", "Infra Buildout"),
    "pollution & treatment controls": ("Water Infrastructure", "Water & Environmental Engineering", "Infra Buildout"),
    "broadcasting": ("Consumer & Retail", "Media & Broadcasting", "Consumption"),
    "entertainment": ("Consumer & Retail", "Media & Entertainment", "Consumption"),
    "industrial distribution": ("Capital Goods", "Industrial Distribution & Supplies", "Capex & Automation"),
    "conglomerates": ("Diversified Conglomerate", "Diversified Industrial Conglomerate", "Industrial Buildout"),
}

_YAHOO_BROAD_SECTOR_MAP: Dict[str, Tuple[str, str, str]] = {
    "financial services": ("Banking & Financial Services", "Banking, NBFC & Financial Services", "Credit & Finance"),
    "technology": ("IT & Digital", "IT Services & Software", "Digital & AI"),
    "healthcare": ("Pharma & Healthcare", "Pharmaceuticals & Healthcare", "Healthcare & Pharma"),
    "industrials": ("Capital Goods", "Industrial & Engineering Products", "Capex & Automation"),
    "consumer cyclical": ("Consumer & Retail", "Consumer Brands & Retail", "Consumption"),
    "consumer defensive": ("Consumer & Retail", "FMCG & Consumer Staples", "Consumption"),
    "basic materials": ("Chemicals & Materials", "Chemicals, Metals & Materials", "Industrial Buildout"),
    "energy": ("Oil Gas & Energy", "Oil, Gas & Energy", "Energy Security"),
    "utilities": ("Power & Utilities", "Power Generation & Utilities", "Grid & Electrification"),
    "communication services": ("Telecom", "Telecom & Digital Media", "Telecom & Data"),
    "real estate": ("Real Estate & Construction", "Real Estate & Urban Development", "Urbanisation"),
}

# Ordered specific-to-general deterministic keyword classification rules.
_KEYWORD_CLASSIFICATION_RULES: List[Tuple[Tuple[str, ...], str, str, str]] = [
    (("wagon", "rail", "railway", "locomotive", "rolling stock", "metro rail"), "Capital Goods", "Railway Wagons & Rolling Stock", "Infra Buildout"),
    (("defence", "defense", "aerospace", "missile", "radar", "shipyard", "shipbuild", "naval", "ordnance", "drone", "avionics"), "Aerospace & Defence", "Defence & Aerospace Systems", "Defence"),
    (("transformer", "switchgear", "conductor", "wires & cables", "cables", "insulator"), "Electrical Equipment", "Power & Electrical Equipment", "Grid & Electrification"),
    (("solar", "photovoltaic", "wind energy", "green energy", "renewable"), "Renewable Energy", "Solar, Wind & Clean Energy", "Renewables"),
    (("semiconductor", "vlsi", "microelectronics", "printed circuit", "ems", "electronics manufacturing"), "Electronics Manufacturing", "EMS & Electronic Systems", "Semiconductors"),
    (("heat exchanger", "data centre", "data center", "cooling", "hvac", "genset"), "Capital Goods", "Industrial Cooling & Power Backup", "AI & Data Centres"),
    (("exchange", "depository", "broking", "wealth", "asset management", "amc", "securities", "fintech"), "Capital Markets", "Capital Markets & Wealth Services", "Credit & Finance"),
    (("bank", "nbfc", "finance", "finserv", "housing finance", "microfinance", "insurance", "credit"), "Banking & Financial Services", "Banking, NBFC & Financial Services", "Credit & Finance"),
    (("pharma", "laborator", "labs", "hospital", "healthcare", "biotech", "diagnostic", "lifescience", "medtech", "medical"), "Pharma & Healthcare", "Pharmaceuticals & Healthcare", "Healthcare & Pharma"),
    (("software", "infotech", "technologies", "it services", "digital", "saas", "cyber"), "IT & Digital", "IT Services & Software", "Digital & AI"),
    (("auto ancillary", "forging", "tyre", "tire", "brake", "bearing", "clutch", "axle", "auto components"), "Auto Ancillaries", "Automotive Systems & Components", "Auto & Mobility"),
    (("motors", "automobile", "two-wheeler", "tractor", "electric bus", "ev", "mobility"), "Auto & Mobility", "Vehicles, EVs & Mobility", "Auto & EV"),
    (("specialty chemical", "fluorochemical", "agrochem", "fertiliz", "fertilis", "chemical", "pigment", "polymer"), "Specialty Chemicals", "Specialty & Performance Chemicals", "Specialty Chemicals"),
    (("steel", "tubes", "pipes", "alumini", "copper", "zinc", "metal", "mining", "mineral", "alloy", "casting"), "Metals & Mining", "Metals, Mining & Smelting", "Critical Minerals"),
    (("water", "wastewater", "effluent"), "Water Infrastructure", "Water & Wastewater Treatment", "Infra Buildout"),
    (("port", "shipping", "logistics", "container", "freight", "warehouse"), "Infrastructure & Logistics", "Ports, Freight & Logistics", "Logistics"),
    (("cement", "realty", "real estate", "developers", "housing"), "Real Estate & Construction", "Real Estate & Building Materials", "Urbanisation"),
    (("infra", "construction", "epc", "highways", "roads"), "Infrastructure & Logistics", "Engineering, EPC & Infrastructure", "Infra Buildout"),
    (("petroleum", "petro", "refiner", "oil", "gas", "lng", "cng"), "Oil Gas & Energy", "Oil, Gas, Refining & Fuels", "Energy Security"),
    (("power", "grid", "hydro", "thermal", "electricity", "energy"), "Power & Utilities", "Power Generation & Utilities", "Grid & Electrification"),
    (("hotel", "resorts", "airlines", "aviation", "tourism", "travels"), "Hospitality & Travel", "Hotels, Travel & Aviation", "Travel & Tourism"),
    (("telecom", "fibre", "fiber", "wireless", "broadband"), "Telecom", "Telecom Services & Infrastructure", "Telecom & Data"),
    (("packaging", "glass container", "carton", "paper", "plastic"), "Packaging", "Packaging & Containers", "Packaging"),
    (("food", "dairy", "sugar", "tea", "coffee", "agri", "rice", "flour"), "Food & Agri", "Food Processing & Agri Products", "Food & Exports"),
    (("beverage", "brewer", "distiller", "fmcg", "consumer", "retail", "apparel", "textile", "garment", "jewel", "footwear", "paint"), "Consumer & Retail", "Consumer Brands & Retail", "Consumption"),
    (("cnc", "pump", "valve", "compressor", "turbine", "machinery", "engineering"), "Capital Goods", "Industrial Machinery & Engineering", "Capex & Automation"),
]

_SECTOR_SHORT_TAG_MAP: Dict[str, str] = {
    "Aerospace & Defence": "Aerospace & Defence",
    "Auto & Mobility": "Auto & Mobility",
    "Auto Ancillaries": "Auto Ancillaries",
    "Automobiles": "Automobiles",
    "Banking & Financial Services": "Banking & Finance",
    "Building Materials": "Building Mats",
    "Capital Goods": "Capital Goods",
    "Capital Goods & Electricals": "Capital Goods",
    "Capital Markets": "Capital Markets",
    "Chemicals & Materials": "Chemicals & Mats",
    "Consumer & Retail": "Consumer & Retail",
    "Consumer Durables": "Consumer Durables",
    "Defence Electronics": "Defence Electronics",
    "Diversified Conglomerate": "Div. Conglomerate",
    "Electrical Equipment": "Electrical Equip",
    "Electronics Manufacturing": "Electronics Mfg",
    "Financial Services": "Financial Svc",
    "Food & Agri": "Food & Agri",
    "Gas Utilities": "Gas Utilities",
    "Heavy Engineering": "Heavy Engg",
    "Hospitality & Travel": "Hospitality & Travel",
    "IT & Digital": "IT & Digital",
    "Industrial Machinery": "Ind Machinery",
    "Infrastructure & Logistics": "Infra & Logistics",
    "Logistics": "Logistics",
    "Metals & Mining": "Metals & Mining",
    "Oil Gas & Energy": "Oil Gas & Energy",
    "Other / diversified": "Diversified",
    "Packaging": "Packaging",
    "Pharma & Healthcare": "Pharma & Healthcare",
    "Power & Utilities": "Power & Utilities",
    "Precision Engineering": "Precision Engg",
    "Real Estate & Construction": "Real Estate",
    "Renewable Energy": "Renewable Energy",
    "Renewable Energy Manufacturing": "Renewable Energy",
    "Semiconductors": "Semiconductors",
    "Specialty Chemicals": "Spec Chemicals",
    "Technology Hardware": "Tech Hardware",
    "Telecom": "Telecom",
    "Telecom Infrastructure": "Telecom Infra",
    "Water Infrastructure": "Water Infra",
}

_SECTOR_DEFAULT_META: Dict[str, Tuple[str, str]] = {
    "aerospace & defence": ("Defence & Aerospace Systems", "Defence"),
    "auto & mobility": ("Vehicles, EVs & Mobility", "Auto & EV"),
    "auto ancillaries": ("Automotive Systems & Components", "Auto & Mobility"),
    "automobiles": ("Commercial & Passenger Vehicles", "Auto & Mobility"),
    "banking & financial services": ("Banks, NBFCs & Insurance", "Credit & Finance"),
    "building materials": ("Cement & Building Materials", "Urbanisation"),
    "capital goods": ("Industrial Machinery & Equipment", "Capex & Automation"),
    "capital goods & electricals": ("Industrial Automation & Electrical Equipment", "Grid & Electrification"),
    "capital markets": ("Broking, Exchanges & Asset Management", "Credit & Finance"),
    "chemicals & materials": ("Specialty & Performance Chemicals", "Specialty Chemicals"),
    "consumer & retail": ("Consumer Brands & Retail", "Consumption"),
    "consumer durables": ("Home Appliances & Durables", "Consumption"),
    "defence electronics": ("Embedded Systems & Defence Electronics", "Defence"),
    "diversified conglomerate": ("Diversified Industrial Businesses", "Industrial Buildout"),
    "electrical equipment": ("Transformers, Switchgear & Cables", "Grid & Electrification"),
    "electronics manufacturing": ("EMS & Electronic Systems", "Semiconductors"),
    "financial services": ("Wealth & Asset Management", "Credit & Finance"),
    "food & agri": ("Food Processing & Agri Products", "Food & Exports"),
    "gas utilities": ("City Gas Distribution", "Energy Security"),
    "heavy engineering": ("Process Equipment & Industrial EPC", "Capex & Automation"),
    "hospitality & travel": ("Hotels, Travel & Aviation", "Travel & Tourism"),
    "it & digital": ("IT Services & Software", "Digital & AI"),
    "it services": ("IT Services & Consulting", "Digital & AI"),
    "information technology": ("IT Services & Software", "Digital & AI"),
    "industrial machinery": ("Industrial Machinery & Tools", "Capex & Automation"),
    "infrastructure & logistics": ("Transport, EPC & Logistics", "Infra Buildout"),
    "logistics": ("Freight & Logistics Services", "Logistics"),
    "metals & mining": ("Metals, Mining & Smelting", "Critical Minerals"),
    "oil gas & energy": ("Oil, Gas, Refining & Fuels", "Energy Security"),
    "other / diversified": ("Diversified / Business Model-Specific", "Company Growth"),
    "packaging": ("Packaging & Containers", "Packaging"),
    "pharma & healthcare": ("Pharmaceuticals, Biologics & Hospitals", "Healthcare & Pharma"),
    "power & utilities": ("Power Generation & Utilities", "Grid & Electrification"),
    "precision engineering": ("Precision Components & Engineering", "Capex & Automation"),
    "real estate & construction": ("Real Estate & Building Materials", "Urbanisation"),
    "renewable energy": ("Solar, Wind & Clean Power", "Renewables"),
    "renewable energy manufacturing": ("Solar Cells & Modules", "Renewables"),
    "semiconductors": ("Semiconductors & Chip Design", "Semiconductors"),
    "specialty chemicals": ("Specialty & Performance Chemicals", "Specialty Chemicals"),
    "technology hardware": ("Servers, HPC & Hardware Systems", "AI & Data Centres"),
    "telecom": ("Telecom Services & Infrastructure", "Telecom & Data"),
    "telecom infrastructure": ("Optical Fibre & Network Equipment", "Telecom & Data"),
    "auto & industrial components": ("Auto & Industrial Components", "Auto & Mobility"),
    "chemicals": ("Industrial & Specialty Chemicals", "Specialty Chemicals"),
    "cement & construction materials": ("Cement & Building Materials", "Infra Buildout"),
    "consumer services": ("Consumer Services & Platforms", "Consumption"),
    "diversified": ("Diversified Industrial Businesses", "Company Growth"),
    "infrastructure & construction": ("Engineering, EPC & Infrastructure", "Infra Buildout"),
    "media & entertainment": ("Media, Broadcasting & Entertainment", "Consumption"),
    "oil, gas & consumable fuels": ("Oil, Gas, Refining & Fuels", "Energy Security"),
    "paper & forest products": ("Paper, Packaging & Forest Products", "Packaging"),
    "services & logistics": ("Transport, EPC & Logistics", "Infra Buildout"),
    "textiles": ("Textiles & Apparel", "Consumption"),
    "water infrastructure": ("Water & Wastewater Treatment", "Infra Buildout"),
}

_TAG_ABBREVIATIONS: Dict[str, str] = {
    "Equipment": "Equip",
    "Services": "Svc",
    "Service": "Svc",
    "Manufacturing": "Mfg",
    "Engineering": "Engg",
    "Infrastructure": "Infra",
    "Industrial": "Ind",
    "Specialty": "Spec",
    "Materials": "Mats",
    "Components": "Comps",
    "Technology": "Tech",
    "Technologies": "Tech",
    "Diversified": "Div.",
}

_TRAILING_STOP_WORDS = {"and", "&", "of", "for", "in", "the", "to", "with"}


def _load_local_nse_catalog() -> List[Dict[str, Any]]:
    """
    Loads and caches the unified local NSE stock catalog (Curated + Midcap 250 + All NSE ~2,200+ equities)
    for sub-millisecond partial search by symbol, company name, or sector.
    """
    with _CATALOG_LOCK:
        if _CATALOG_CACHE["loaded"] and _CATALOG_CACHE["items"]:
            return _CATALOG_CACHE["items"]

        catalog_map: Dict[str, Dict[str, Any]] = {}
        try:
            for item in get_symbol_store().list_symbols(universe="catalog"):
                sym = str(item.get("symbol") or "").upper().strip()
                if not sym:
                    continue
                name = str(item.get("name") or sym).strip()
                sector = str(item.get("sector") or "Indian Equities").strip()
                sub_sector = str(item.get("sub_sector") or "").strip()
                exchange = str(item.get("exchange") or "NSE").upper().strip()
                univs = item.get("universes") or []
                src_label = (
                    "Curated Watchlist" if "curated" in univs else
                    "Nifty 100" if "all_nse" in univs else
                    "Nifty Midcap 100" if "midcap250" in univs else
                    "NSE Master Catalog"
                )
                priority = 0 if "curated" in univs else (1 if ("all_nse" in univs or "midcap250" in univs) else 2)
                catalog_map[sym] = {
                    "symbol": sym,
                    "name": name,
                    "sector": sector,
                    "sub_sector": sub_sector,
                    "exchange": exchange,
                    "source": src_label,
                    "priority": priority,
                }
        except Exception:
            pass

        items = sorted(catalog_map.values(), key=lambda x: (x["priority"], x["symbol"]))
        _CATALOG_CACHE["items"] = items
        _CATALOG_CACHE["loaded"] = True
        return items


def search_internet_symbols(
    query: str,
    symbols_file: str = SYMBOLS_PARQUET_PATH,
    limit: int = 30,
    allow_remote: bool = True,
) -> List[Dict[str, Any]]:
    """
    Performs instant partial search across the local NSE equity catalog (~2,400+ stocks)
    by symbol, company name, or sector, supplemented by Yahoo Finance live search when needed.
    When query is empty, returns popular NSE stocks (prioritizing those not yet in the curated watchlist).
    """
    clean_query = (query or "").strip()

    # Get set of already tracked symbols in curated watchlist
    existing_symbols = set()
    if str(symbols_file).lower().endswith(".parquet"):
        try:
            store = ParquetSymbolStore(symbols_file) if os.path.abspath(symbols_file) != os.path.abspath(SYMBOLS_PARQUET_PATH) else get_symbol_store()
            existing_symbols = {str(s.get("symbol") or "").upper().strip() for s in store.list_symbols(universe="curated")}
        except Exception:
            pass
    elif os.path.exists(symbols_file):
        try:
            with open(symbols_file, "r", encoding="utf-8") as f:
                s_data = json.load(f)
                existing_symbols = {str(s.get("symbol") or "").upper().strip() for s in s_data.get("symbols", [])}
        except Exception:
            pass

    catalog = _load_local_nse_catalog()

    # Empty query: return popular Midcap 250 / NSE stocks so the modal immediately shows selectable stocks
    if not clean_query:
        not_added = []
        added = []
        for item in catalog:
            sym = item["symbol"]
            is_in = sym in existing_symbols
            entry = {
                "symbol": sym,
                "name": item["name"],
                "sector": item["sector"],
                "sub_sector": item.get("sub_sector", ""),
                "exchange": item["exchange"],
                "yahoo_ticker": f"{sym}.NS",
                "is_added": is_in,
                "source": item["source"],
            }
            if not is_in:
                not_added.append(entry)
            else:
                added.append(entry)
            if len(not_added) >= limit:
                break
        return (not_added + added)[:limit]

    q_upper = clean_query.upper().replace(".NS", "").replace(".BO", "").strip()
    q_lower = clean_query.lower().strip()
    tokens = [t for t in q_lower.split() if t]

    scored_matches: List[Tuple[Tuple[int, int, int, str], Dict[str, Any]]] = []
    seen_tickers = set()

    for item in catalog:
        sym = item["symbol"]
        name = item["name"]
        sector = item["sector"]
        sym_l = sym.lower()
        name_l = name.lower()
        sec_l = sector.lower()
        combined = f"{sym_l} {name_l} {sec_l}"

        # All search tokens must partially match somewhere in symbol, name, or sector
        if not all(tok in combined for tok in tokens):
            continue

        # Rank relevance: lower rank tuple is better
        if sym == q_upper:
            rank_tier = 0
        elif sym.startswith(q_upper):
            rank_tier = 1
        elif name_l.startswith(q_lower):
            rank_tier = 2
        elif any(w.startswith(q_lower) for w in name_l.replace("(", " ").replace(")", " ").split()):
            rank_tier = 3
        elif q_upper in sym:
            rank_tier = 4
        elif q_lower in name_l:
            rank_tier = 5
        else:
            rank_tier = 6

        is_in = sym in existing_symbols
        seen_tickers.add(sym)
        scored_matches.append((
            (rank_tier, item["priority"], len(sym), sym),
            {
                "symbol": sym,
                "name": name,
                "sector": sector,
                "sub_sector": item.get("sub_sector", ""),
                "exchange": item["exchange"],
                "yahoo_ticker": f"{sym}.NS",
                "is_added": is_in,
                "source": item["source"],
            },
        ))

    scored_matches.sort(key=lambda x: x[0])
    results: List[Dict[str, Any]] = [m[1] for m in scored_matches[:limit]]

    # Supplement with Yahoo Finance live search only when local partial search found few matches
    if allow_remote and len(results) < 6 and len(clean_query) >= 2:
        cache_k = q_lower
        now_ts = time.time()
        remote_hits: List[Dict[str, Any]] = []
        cache_hit = False
        with _REMOTE_SEARCH_LOCK:
            cached = _REMOTE_SEARCH_CACHE.get(cache_k)
            if cached and (now_ts - cached[0]) < _REMOTE_SEARCH_TTL:
                remote_hits = cached[1]
                cache_hit = True

        if not cache_hit:
            encoded = urllib.parse.quote(clean_query)
            search_url = f"https://query2.finance.yahoo.com/v1/finance/search?q={encoded}&quotesCount=12&newsCount=0"
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            }
            try:
                req = urllib.request.Request(search_url, headers=headers)
                with urllib.request.urlopen(req, timeout=1.2) as response:
                    raw_data = json.loads(response.read().decode("utf-8"))
                    for q in raw_data.get("quotes", []):
                        full_sym = q.get("symbol", "")
                        exch = (q.get("exchange") or "").upper()
                        qtype = (q.get("quoteType") or "").upper()

                        is_indian = (
                            full_sym.endswith(".NS")
                            or full_sym.endswith(".BO")
                            or exch in ("NSI", "NSE", "BSE")
                        )
                        if not is_indian and qtype != "EQUITY":
                            continue

                        clean_sym = full_sym.replace(".NS", "").replace(".BO", "").upper().strip()
                        if not clean_sym:
                            continue
                        name = q.get("shortname") or q.get("longname") or clean_sym
                        sector = q.get("sector") or q.get("industry") or "Indian Equities"
                        sub_sector = q.get("industry") or ""
                        exchange = "NSE" if (full_sym.endswith(".NS") or exch in ("NSI", "NSE")) else ("BSE" if full_sym.endswith(".BO") or exch == "BSE" else "NSE")

                        remote_hits.append({
                            "symbol": clean_sym,
                            "name": name,
                            "sector": sector,
                            "sub_sector": sub_sector,
                            "exchange": exchange,
                            "yahoo_ticker": full_sym,
                            "source": "Yahoo Finance Live Feed",
                        })
            except Exception:
                remote_hits = []
            with _REMOTE_SEARCH_LOCK:
                if len(_REMOTE_SEARCH_CACHE) > 256:
                    _REMOTE_SEARCH_CACHE.clear()
                _REMOTE_SEARCH_CACHE[cache_k] = (now_ts, remote_hits)

        for rh in remote_hits:
            clean_sym = rh["symbol"]
            if clean_sym in seen_tickers:
                continue
            seen_tickers.add(clean_sym)
            results.append({
                **rh,
                "is_added": clean_sym in existing_symbols,
            })
            if len(results) >= limit:
                break

    # If the user typed a valid custom ticker directly that wasn't in the catalog, offer direct entry
    direct_sym = q_upper
    if direct_sym and direct_sym not in seen_tickers and 2 <= len(direct_sym) <= 20 and direct_sym.replace("-", "").replace("&", "").isalnum():
        results.append({
            "symbol": direct_sym,
            "name": f"{direct_sym} Limited",
            "sector": "Indian Equities",
            "exchange": "NSE",
            "yahoo_ticker": f"{direct_sym}.NS",
            "is_added": direct_sym in existing_symbols,
            "source": "Custom NSE Symbol",
        })

    return results[:limit]


def _invalidate_catalog_cache() -> None:
    with _CATALOG_LOCK:
        _CATALOG_CACHE["loaded"] = False
        _CATALOG_CACHE["items"] = []


def _atomic_write_json(path: str, payload: Dict[str, Any]) -> None:
    temp_file = f"{path}.tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.replace(temp_file, path)


def _is_generic_sector(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in _GENERIC_SECTORS


def _lookup_index_membership(symbol: str) -> Tuple[List[str], Dict[str, str]]:
    """
    Looks up index membership tags ('Nifty 100', 'Midcap 100') and local name/sector hints
    across local universe files and built-in bootstrap lists.
    """
    clean_sym = symbol.upper().strip()
    index_tags: List[str] = []
    local_meta: Dict[str, str] = {"name": "", "sector": ""}

    try:
        rec = get_symbol_store().get_symbol(clean_sym)
        if rec:
            univs = rec.get("universes") or []
            if "all_nse" in univs:
                index_tags.append("Nifty 100")
            if "midcap250" in univs:
                index_tags.append("Midcap 100")
            item_name = str(rec.get("name") or "").strip()
            item_sec = str(rec.get("sector") or "").strip()
            if item_name:
                local_meta["name"] = item_name
            if not _is_generic_sector(item_sec):
                local_meta["sector"] = item_sec
    except Exception:
        pass

    if not local_meta["name"] or not local_meta["sector"]:
        try:
            from tools.nse_universe import BOOTSTRAP_NSE_STOCKS
            for item in BOOTSTRAP_NSE_STOCKS:
                if str(item.get("symbol") or "").upper().strip() == clean_sym:
                    if not local_meta["name"] and item.get("name"):
                        local_meta["name"] = str(item["name"]).strip()
                    if not local_meta["sector"] and not _is_generic_sector(item.get("sector")):
                        local_meta["sector"] = str(item["sector"]).strip()
                    break
        except Exception:
            pass

    if not local_meta["name"] or not local_meta["sector"]:
        try:
            from tools.market_scanner import DEFAULT_SCANNER_UNIVERSE
            for item in DEFAULT_SCANNER_UNIVERSE:
                if str(item.get("symbol") or "").upper().strip() == clean_sym:
                    if not local_meta["name"] and item.get("name"):
                        local_meta["name"] = str(item["name"]).strip()
                    if not local_meta["sector"] and not _is_generic_sector(item.get("sector")):
                        local_meta["sector"] = str(item["sector"]).strip()
                    break
        except Exception:
            pass

    return index_tags, local_meta


def _lookup_cached_fundamental_sector(symbol: str, db_path: str) -> str:
    if not db_path or not os.path.exists(db_path):
        return ""
    try:
        con = open_db(db_path)
        try:
            cur = con.cursor()
            cur.execute("SELECT data FROM fundamentals_cache WHERE symbol = ? LIMIT 1", (symbol.upper().strip(),))
            row = cur.fetchone()
            if row and row[0]:
                parsed = json.loads(row[0])
                sec = str(parsed.get("sector") or "").strip()
                if not _is_generic_sector(sec):
                    return sec
        finally:
            con.close()
    except Exception:
        pass
    return ""


def _fetch_yahoo_symbol_metadata(symbol: str, exchange: str = "NSE") -> Dict[str, str]:
    """
    Fetches live company name, sector, industry, and business summary from Yahoo Finance.
    Uses a fast search query first and falls back to yfinance.Ticker.info only if needed.
    """
    meta: Dict[str, str] = {"name": "", "sector": "", "industry": "", "summary": ""}
    clean_sym = symbol.upper().strip()
    suffix = ".BO" if exchange.upper() == "BSE" else ".NS"
    yahoo_sym = f"{clean_sym}{suffix}"

    try:
        encoded = urllib.parse.quote(yahoo_sym)
        search_url = f"https://query2.finance.yahoo.com/v1/finance/search?q={encoded}&quotesCount=5&newsCount=0"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        req = urllib.request.Request(search_url, headers=headers)
        with urllib.request.urlopen(req, timeout=2.0) as response:
            raw = json.loads(response.read().decode("utf-8"))
        for q in raw.get("quotes", []):
            q_sym = str(q.get("symbol") or "").upper().strip()
            base_q = q_sym.replace(".NS", "").replace(".BO", "")
            if q_sym == yahoo_sym or base_q == clean_sym:
                meta["name"] = str(q.get("longname") or q.get("shortname") or "").strip()
                meta["sector"] = str(q.get("sectorDisp") or q.get("sector") or "").strip()
                meta["industry"] = str(q.get("industryDisp") or q.get("industry") or "").strip()
                break
    except Exception:
        pass

    if not meta["sector"] or not meta["industry"]:
        try:
            import yfinance as yf
            from tools.yf_quiet import silence_yfinance_logging
            silence_yfinance_logging()
            info = yf.Ticker(yahoo_sym).info or {}
            if not meta["name"]:
                meta["name"] = str(info.get("longName") or info.get("shortName") or "").strip()
            if not meta["sector"]:
                meta["sector"] = str(info.get("sector") or "").strip()
            if not meta["industry"]:
                meta["industry"] = str(info.get("industry") or "").strip()
            meta["summary"] = str(info.get("longBusinessSummary") or "")[:400].strip()
        except Exception:
            pass

    return meta


def _matches_keywords(text_lower: str, keywords: Tuple[str, ...]) -> bool:
    for kw in keywords:
        if len(kw) <= 4 and kw.replace(" ", "").isalnum():
            if re.search(rf"\b{re.escape(kw)}\b", text_lower):
                return True
        elif kw in text_lower:
            return True
    return False


def _concise_tag(text: str, max_words: int = 3) -> str:
    """Shortens a sector/sub-sector label into a concise tag without trailing stop words."""
    clean = re.sub(r"[(),]", " ", str(text or "").strip())
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean:
        return ""
    tokens = [_TAG_ABBREVIATIONS.get(tok, tok) for tok in clean.split(" ") if tok]
    if len(tokens) > max_words:
        tokens = tokens[:max_words]
    while tokens and (not tokens[-1].strip("&/-") or tokens[-1].lower().rstrip("&/-") in _TRAILING_STOP_WORDS):
        tokens.pop()
    return " ".join(tokens).strip()


def build_symbol_tags(
    symbol: str,
    sector: str,
    sub_sector: str,
    theme: str,
    index_tags: Optional[List[str]] = None,
    explicit_tags: Optional[List[str]] = None,
) -> List[str]:
    """
    Assembles concise, deduplicated tags in canonical order:
    [Index tags (if any), Concise Sector Tag, Concise Sub-Sector Tag, Investment Theme].
    Never emits 'Watchlist'.
    """
    idx_list = [t for t in _normalize_tags(index_tags or []) if t.lower() != "watchlist"]
    out: List[str] = []
    seen_lower = set()

    def _add(tag_val: str) -> None:
        cleaned = str(tag_val or "").strip()
        if not cleaned or cleaned.lower() == "watchlist":
            return
        key = cleaned.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            out.append(cleaned)

    for idx_t in idx_list:
        _add(idx_t)

    cleaned_explicit = [t for t in _normalize_tags(explicit_tags or []) if t.lower() != "watchlist"]
    if cleaned_explicit:
        for t in cleaned_explicit:
            _add(t)
        return out

    sec_tag = _SECTOR_SHORT_TAG_MAP.get(sector) or _concise_tag(sector, max_words=3)
    sub_tag = _concise_tag(sub_sector, max_words=3)

    _add(sec_tag)
    if sub_tag and sub_tag.lower() != sec_tag.lower():
        _add(sub_tag)
    if theme:
        _add(theme)

    return out


def resolve_symbol_metadata(
    symbol: str,
    name: str = "",
    sector: str = "",
    sub_sector: str = "",
    tags: Optional[List[str]] = None,
    exchange: str = "NSE",
    db_path: str = CACHE_DB_PATH,
    allow_remote: bool = True,
) -> Dict[str, Any]:
    """
    Deterministically resolves canonical name, sector, sub_sector, and tags for a symbol
    using index catalogs, optional Yahoo Finance metadata, and keyword classification rules.
    """
    clean_sym = symbol.upper().strip()
    index_tags, local_meta = _lookup_index_membership(clean_sym)

    yahoo_meta: Dict[str, str] = {"name": "", "sector": "", "industry": "", "summary": ""}
    need_remote_name = not (name and name.strip()) and not local_meta["name"]
    need_remote_sector = _is_generic_sector(sector) or not (sub_sector and sub_sector.strip())
    if allow_remote and (need_remote_name or need_remote_sector):
        yahoo_meta = _fetch_yahoo_symbol_metadata(clean_sym, exchange=exchange)

    resolved_name = (
        (name or "").strip()
        or local_meta["name"]
        or yahoo_meta["name"]
        or f"{clean_sym} Limited"
    )
    if resolved_name == f"{clean_sym} Limited" and yahoo_meta["name"]:
        resolved_name = yahoo_meta["name"]

    # Classify from Yahoo industry and deterministic keyword rules
    industry_key = yahoo_meta.get("industry", "").strip().lower()
    matched_tuple: Optional[Tuple[str, str, str]] = _YAHOO_INDUSTRY_MAP.get(industry_key)

    if matched_tuple is None:
        search_blob = f"{clean_sym} {resolved_name} {yahoo_meta.get('industry', '')} {yahoo_meta.get('summary', '')}".lower()
        for keywords, k_sec, k_sub, k_theme in _KEYWORD_CLASSIFICATION_RULES:
            if _matches_keywords(search_blob, keywords):
                matched_tuple = (k_sec, k_sub, k_theme)
                break

    caller_sec = (sector or "").strip()
    local_sec = local_meta["sector"].strip()
    cached_sec = ""
    if _is_generic_sector(caller_sec) and matched_tuple is None:
        cached_sec = _lookup_cached_fundamental_sector(clean_sym, db_path)

    resolved_theme = ""
    if not _is_generic_sector(caller_sec):
        resolved_sector = caller_sec
        default_sub, default_theme = _SECTOR_DEFAULT_META.get(caller_sec.lower(), ("", ""))
        if matched_tuple is not None:
            resolved_sub = (sub_sector or "").strip() or default_sub or matched_tuple[1]
            resolved_theme = default_theme or matched_tuple[2]
        else:
            resolved_sub = (sub_sector or "").strip() or default_sub or caller_sec
            resolved_theme = default_theme or "Company Growth"
    elif matched_tuple is not None:
        resolved_sector = matched_tuple[0]
        resolved_sub = (sub_sector or "").strip() or matched_tuple[1]
        resolved_theme = matched_tuple[2]
    elif not _is_generic_sector(local_sec):
        resolved_sector = local_sec
        default_sub, default_theme = _SECTOR_DEFAULT_META.get(local_sec.lower(), (local_sec, "Company Growth"))
        resolved_sub = (sub_sector or "").strip() or default_sub
        resolved_theme = default_theme
    else:
        broad_key = (yahoo_meta.get("sector") or cached_sec or "").strip().lower()
        if broad_key in _YAHOO_BROAD_SECTOR_MAP:
            b_sec, b_sub, b_theme = _YAHOO_BROAD_SECTOR_MAP[broad_key]
            resolved_sector = b_sec
            resolved_sub = (sub_sector or "").strip() or b_sub
            resolved_theme = b_theme
        else:
            resolved_sector = "Other / diversified"
            resolved_sub = (sub_sector or "").strip() or "Diversified / Business Model-Specific"
            resolved_theme = "Company Growth"

    resolved_tags = build_symbol_tags(
        symbol=clean_sym,
        sector=resolved_sector,
        sub_sector=resolved_sub,
        theme=resolved_theme,
        index_tags=index_tags,
        explicit_tags=tags,
    )

    return {
        "symbol": clean_sym,
        "name": resolved_name,
        "sector": resolved_sector,
        "sub_sector": resolved_sub,
        "tags": resolved_tags,
    }


def add_symbol_to_json(
    symbol: str,
    name: str = "",
    sector: str = "",
    exchange: str = "NSE",
    symbols_file: str = SYMBOLS_PARQUET_PATH,
    db_path: str = CACHE_DB_PATH,
    queue_manager=None,
    sub_sector: str = "",
    tags: Optional[List[str]] = None,
    allow_remote: bool = True,
) -> Dict[str, Any]:
    """
    Inserts a new verified stock symbol into `storage/symbols.parquet` (or a JSON file if given)
    with enriched sector, sub_sector, and tags, and registers it in the SQLite queue.
    """
    clean_sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    if not clean_sym:
        return {"status": "error", "message": "Symbol cannot be empty."}

    is_parquet = str(symbols_file).lower().endswith(".parquet")
    if is_parquet:
        store = ParquetSymbolStore(symbols_file) if os.path.abspath(symbols_file) != os.path.abspath(SYMBOLS_PARQUET_PATH) else get_symbol_store()
        existing_curated = store.list_symbols(universe="curated")
        for item in existing_curated:
            if str(item.get("symbol") or "").upper().strip() == clean_sym:
                return {
                    "status": "exists",
                    "symbol": clean_sym,
                    "name": item.get("name", clean_sym),
                    "sector": item.get("sector", "Other / diversified"),
                    "sub_sector": item.get("sub_sector", ""),
                    "tags": item.get("tags", []),
                    "message": f"Symbol {clean_sym} is already in symbols.parquet.",
                }
        clean_exchange = exchange.strip().upper() if exchange and exchange.strip() else "NSE"
        resolved = resolve_symbol_metadata(
            symbol=clean_sym,
            name=name,
            sector=sector,
            sub_sector=sub_sector,
            tags=tags,
            exchange=clean_exchange,
            db_path=db_path,
            allow_remote=allow_remote,
        )
        new_stock = {
            "symbol": clean_sym,
            "name": resolved["name"],
            "sector": resolved["sector"],
            "sub_sector": resolved["sub_sector"],
            "exchange": clean_exchange,
            "tags": resolved["tags"],
        }
        store.upsert_symbol(new_stock, universe="curated")
        _invalidate_catalog_cache()
        try:
            if queue_manager is not None:
                queue_manager.enqueue_symbols([new_stock], force=False)
            else:
                from storage.queue_manager import QueueManager
                QueueManager(db_path=db_path).enqueue_symbols([new_stock], force=False)
        except Exception:
            pass
        return {
            "status": "added",
            "symbol": clean_sym,
            "name": new_stock["name"],
            "sector": new_stock["sector"],
            "sub_sector": new_stock["sub_sector"],
            "tags": new_stock["tags"],
            "total_symbols": store.count("curated"),
            "message": f"Successfully added {clean_sym} to symbols.parquet.",
        }

    symbols_data: Dict[str, Any] = {"symbols": []}
    if os.path.exists(symbols_file):
        with open(symbols_file, "r", encoding="utf-8") as f:
            try:
                symbols_data = json.load(f)
            except Exception:
                symbols_data = {"symbols": []}

    existing_list = symbols_data.get("symbols", [])
    for item in existing_list:
        if str(item.get("symbol") or "").upper().strip() == clean_sym:
            return {
                "status": "exists",
                "symbol": clean_sym,
                "name": item.get("name", clean_sym),
                "sector": item.get("sector", "Other / diversified"),
                "sub_sector": item.get("sub_sector", ""),
                "tags": item.get("tags", []),
                "message": f"Symbol {clean_sym} is already in symbols.json.",
            }

    clean_exchange = exchange.strip().upper() if exchange and exchange.strip() else "NSE"
    resolved = resolve_symbol_metadata(
        symbol=clean_sym,
        name=name,
        sector=sector,
        sub_sector=sub_sector,
        tags=tags,
        exchange=clean_exchange,
        db_path=db_path,
        allow_remote=allow_remote,
    )

    new_stock = {
        "symbol": clean_sym,
        "name": resolved["name"],
        "sector": resolved["sector"],
        "sub_sector": resolved["sub_sector"],
        "exchange": clean_exchange,
        "tags": resolved["tags"],
    }

    existing_list.append(new_stock)
    existing_list.sort(key=lambda item: str(item.get("symbol") or "").upper().strip())
    symbols_data["symbols"] = existing_list
    symbols_data["count"] = len(existing_list)
    symbols_data["updated_at"] = datetime.now().strftime("%Y-%m-%d")

    _atomic_write_json(symbols_file, symbols_data)
    _invalidate_catalog_cache()

    # Register in SQLite queue
    try:
        if queue_manager is not None:
            queue_manager.enqueue_symbols([new_stock], force=False)
        else:
            from storage.queue_manager import QueueManager
            qm = QueueManager(db_path=db_path)
            qm.enqueue_symbols([new_stock], force=False)
    except Exception as e:
        print(f"Notice: Could not insert {clean_sym} into queue: {e}")

    try:
        from tools import events_bus
        events_bus.publish("symbol_added", {
            "symbol": clean_sym,
            "name": resolved["name"],
            "sector": resolved["sector"],
            "sub_sector": resolved["sub_sector"],
            "tags": resolved["tags"],
            "message": f"Added {clean_sym} ({resolved['name']}) [{resolved['sector']} / {resolved['sub_sector']}].",
        })
    except Exception:
        pass

    return {
        "status": "added",
        "symbol": clean_sym,
        "name": resolved["name"],
        "sector": resolved["sector"],
        "sub_sector": resolved["sub_sector"],
        "tags": resolved["tags"],
        "exchange": clean_exchange,
        "total_symbols": len(existing_list),
        "message": f"Added {clean_sym} ({resolved['name']}) under {resolved['sector']} — {resolved['sub_sector']}.",
    }


def remove_symbol_from_json(
    symbol: str,
    symbols_file: str = SYMBOLS_PARQUET_PATH,
    db_path: str = CACHE_DB_PATH
) -> Dict[str, Any]:
    """
    Removes a symbol from `storage/symbols.parquet` (or a JSON file if given) and persistent queue.
    """
    clean_sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    if str(symbols_file).lower().endswith(".parquet"):
        store = ParquetSymbolStore(symbols_file) if os.path.abspath(symbols_file) != os.path.abspath(SYMBOLS_PARQUET_PATH) else get_symbol_store()
        removed = store.remove_symbol(clean_sym, universe="curated")
        if not removed:
            return {"status": "not_found", "message": f"Symbol {clean_sym} not found in symbols.parquet."}
        _invalidate_catalog_cache()
        try:
            from storage.queue_manager import QueueManager
            QueueManager(db_path=db_path).remove_symbol(clean_sym)
        except Exception:
            pass
        try:
            from tools import events_bus
            events_bus.publish("symbol_removed", {"symbol": clean_sym, "message": f"Removed {clean_sym} from Watchlist."})
        except Exception:
            pass
        return {
            "status": "removed",
            "symbol": clean_sym,
            "total_symbols": store.count("curated"),
            "message": f"Successfully removed {clean_sym} from symbols.parquet.",
        }
    if not os.path.exists(symbols_file):
        return {"status": "error", "message": "symbols.json not found."}

    with open(symbols_file, "r", encoding="utf-8") as f:
        symbols_data = json.load(f)

    existing_list = symbols_data.get("symbols", [])
    filtered_list = [s for s in existing_list if str(s.get("symbol") or "").upper().strip() != clean_sym]

    if len(filtered_list) == len(existing_list):
        return {"status": "not_found", "message": f"Symbol {clean_sym} not found in symbols.json."}

    filtered_list.sort(key=lambda item: str(item.get("symbol") or "").upper().strip())
    symbols_data["symbols"] = filtered_list
    symbols_data["count"] = len(filtered_list)
    symbols_data["updated_at"] = datetime.now().strftime("%Y-%m-%d")

    _atomic_write_json(symbols_file, symbols_data)
    _invalidate_catalog_cache()

    # Clean from queue
    try:
        from storage.queue_manager import QueueManager
        qm = QueueManager(db_path=db_path)
        qm.remove_symbol(clean_sym)
    except Exception:
        pass

    try:
        from tools import events_bus
        events_bus.publish("symbol_removed", {
            "symbol": clean_sym,
            "message": f"Removed {clean_sym} from Watchlist.",
        })
    except Exception:
        pass

    return {
        "status": "removed",
        "symbol": clean_sym,
        "total_symbols": len(filtered_list),
        "message": f"Successfully removed {clean_sym} from symbols.json."
    }


def _normalize_tags(raw_tags: Any) -> List[str]:
    if not raw_tags:
        return []
    out: List[str] = []
    seen = set()
    for t in raw_tags:
        val = str(t or "").strip()
        if val and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def update_symbol_tags(
    symbols: List[str],
    add_tags: Optional[List[str]] = None,
    remove_tags: Optional[List[str]] = None,
    set_tags: Optional[List[str]] = None,
    symbols_file: str = SYMBOLS_PARQUET_PATH,
) -> Dict[str, Any]:
    """Add, remove, or replace logical tags for one or more symbols in `storage/symbols.parquet`."""
    target_syms = {str(s or "").upper().strip() for s in (symbols or []) if str(s or "").strip()}
    if not target_syms:
        return {"status": "error", "message": "No symbols provided."}
    if str(symbols_file).lower().endswith(".parquet"):
        store = ParquetSymbolStore(symbols_file) if os.path.abspath(symbols_file) != os.path.abspath(SYMBOLS_PARQUET_PATH) else get_symbol_store()
        updated = store.update_tags(
            list(target_syms),
            add_tags=_normalize_tags(add_tags),
            remove_tags=_normalize_tags(remove_tags),
            set_tags=_normalize_tags(set_tags) if set_tags is not None else None,
        )
        return {"status": "ok", "updated": updated, "message": f"Updated tags for {updated} symbol(s)."}
    if not os.path.exists(symbols_file):
        return {"status": "error", "message": "symbols.json not found."}

    with open(symbols_file, "r", encoding="utf-8") as f:
        symbols_data = json.load(f)

    to_add = _normalize_tags(add_tags)
    to_remove = set(_normalize_tags(remove_tags))
    to_set = _normalize_tags(set_tags) if set_tags is not None else None

    updated = 0
    for item in symbols_data.get("symbols", []):
        sym = str(item.get("symbol") or "").upper().strip()
        if sym not in target_syms:
            continue
        if to_set is not None:
            item["tags"] = list(to_set)
        else:
            cur = _normalize_tags(item.get("tags"))
            cur = [t for t in cur if t not in to_remove]
            for t in to_add:
                if t not in cur:
                    cur.append(t)
            item["tags"] = cur
        updated += 1

    symbols_data["updated_at"] = datetime.now().strftime("%Y-%m-%d")
    temp_file = f"{symbols_file}.tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(symbols_data, f, indent=2, ensure_ascii=False)
    os.replace(temp_file, symbols_file)

    return {
        "status": "ok",
        "updated": updated,
        "message": f"Updated tags for {updated} symbol(s).",
    }


def delete_tag_globally(
    tag: str,
    symbols_file: str = SYMBOLS_PARQUET_PATH,
) -> Dict[str, Any]:
    """Remove a tag from all symbols in `storage/symbols.parquet`."""
    clean_tag = str(tag or "").strip()
    if not clean_tag:
        return {"status": "error", "message": "Tag name is required."}
    if str(symbols_file).lower().endswith(".parquet"):
        store = ParquetSymbolStore(symbols_file) if os.path.abspath(symbols_file) != os.path.abspath(SYMBOLS_PARQUET_PATH) else get_symbol_store()
        removed_from = store.delete_tag(clean_tag)
        return {
            "status": "ok",
            "tag": clean_tag,
            "removed_from": removed_from,
            "message": f"Removed tag '{clean_tag}' from {removed_from} symbol(s).",
        }
    if not os.path.exists(symbols_file):
        return {"status": "error", "message": "symbols.json not found."}

    with open(symbols_file, "r", encoding="utf-8") as f:
        symbols_data = json.load(f)

    removed_from = 0
    for item in symbols_data.get("symbols", []):
        cur = _normalize_tags(item.get("tags"))
        if clean_tag in cur:
            item["tags"] = [t for t in cur if t != clean_tag]
            removed_from += 1

    symbols_data["updated_at"] = datetime.now().strftime("%Y-%m-%d")
    temp_file = f"{symbols_file}.tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(symbols_data, f, indent=2, ensure_ascii=False)
    os.replace(temp_file, symbols_file)

    return {
        "status": "ok",
        "tag": clean_tag,
        "removed_from": removed_from,
        "message": f"Removed tag '{clean_tag}' from {removed_from} symbol(s).",
    }
