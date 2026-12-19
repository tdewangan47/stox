"""
Universe and symbol-loading helpers extracted from api.services.
"""

import json
import os
import sys
from typing import Any, Dict, List

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from storage.symbol_store import get_symbol_store


def _load_symbols_list(universe: str = "catalog", active_only: bool = True):
    """Load linear symbols list from SQLite `stocks` table (active=1 by default)."""
    try:
        return get_symbol_store().list_symbols(universe=universe or "catalog", active_only=active_only)
    except Exception as e:
        print(f"⚠️ [Services] Could not load symbols from SQLite ({universe}): {e}", flush=True)
        return []


def load_active_monitored_symbols(
    include_midcap: bool = True,
    include_holdings: bool = True,
) -> List[Dict[str, Any]]:
    """
    Deduplicated active universe for QuotePoller & Scheduler:
    All active=1 stocks from SQLite `stocks` table + local Kite holdings snapshot (if present).
    """
    seen: Dict[str, Dict[str, Any]] = {}
    for item in _load_symbols_list("catalog", active_only=True):
        sym = str(item.get("symbol") or "").upper().strip()
        if sym and sym not in seen:
            seen[sym] = dict(item, symbol=sym)

    if include_holdings:
        holdings_path = os.path.join(PROJECT_ROOT, "storage", "my_holdings.json")
        if os.path.exists(holdings_path):
            try:
                with open(holdings_path, "r", encoding="utf-8") as f:
                    h_data = json.load(f)
                h_list = h_data.get("holdings", []) if isinstance(h_data, dict) else []
                for h in h_list:
                    sym = str(h.get("symbol") or "").upper().strip()
                    if sym and sym not in seen:
                        seen[sym] = {"symbol": sym, "name": sym, "sector": ""}
            except Exception:
                pass
    return list(seen.values())
