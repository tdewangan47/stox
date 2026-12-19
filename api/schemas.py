"""
Typed API response contracts for the Stox Starlette backend.

Uses stdlib typing (`TypedDict`) so contracts stay lightweight, zero-dependency,
and aligned with `frontend/src/app/core/models/*.ts`.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, TypedDict


class HealthzResponse(TypedDict):
    status: str
    engine: str
    timestamp: str


class ReadyzChecks(TypedDict):
    sqlite: bool
    symbols_parquet: bool


class ReadyzResponse(TypedDict):
    status: str
    checks: ReadyzChecks
    timestamp: str


class StatusResponse(TypedDict, total=False):
    engine: str
    queue: Dict[str, Any]
    bulletin: Optional[str]
    macro: List[Dict[str, Any]]
    running_symbols: List[str]
    scheduler: Optional[Dict[str, Any]]
    quote_poller: Optional[Dict[str, Any]]
    timestamp: str


class StockSignalPayload(TypedDict, total=False):
    symbol: str
    name: str
    sector: str
    price: Optional[float]
    change_pct: Optional[float]
    verdict: str
    score: Optional[float]
    ml_win_prob: Optional[float]
    ml_tier: Optional[str]
    ml_drivers: List[Dict[str, Any]]
    model_version: str
    updated_at: Optional[str]
