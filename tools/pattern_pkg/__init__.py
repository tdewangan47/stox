"""Modularized geometry, swing extraction, and projection helpers for pattern recognition."""

from tools.pattern_pkg.geometry import (
    HIGH_CONVICTION_PRE_BREAKOUT_PATTERNS,
    compute_atr_and_keltner,
    compute_pattern_projection,
    enrich_patterns_with_projections,
    extract_zigzag_swings,
)

__all__ = [
    "HIGH_CONVICTION_PRE_BREAKOUT_PATTERNS",
    "compute_atr_and_keltner",
    "compute_pattern_projection",
    "enrich_patterns_with_projections",
    "extract_zigzag_swings",
]
