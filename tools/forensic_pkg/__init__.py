"""
Modular forensic accounting sub-package.
Re-exports sector/ratio helpers and pure quantitative forensic models.
"""

from tools.forensic_pkg.ratios import (
    _CAPITAL_MARKETS_RE,
    _CAPITAL_MARKETS_SYMBOLS,
    _BFSI_RE,
    _is_capital_markets,
    _is_bfsi_sector,
    _SECTOR_VALUATION_BENCHMARKS,
    _get_sector_valuation_benchmark,
    _num,
)
from tools.forensic_pkg.models import (
    audit_earnings_quality,
    audit_cash_conversion,
    audit_subsidiary_attribution,
    audit_solvency_and_debt,
    audit_bfsi_health,
    calculate_sustainable_valuation,
    calculate_piotroski_f_score,
    calculate_beneish_m_score,
    calculate_working_capital_metrics,
    compile_forensic_signals,
    synthesize_recommendation,
)

__all__ = [
    "_CAPITAL_MARKETS_RE",
    "_CAPITAL_MARKETS_SYMBOLS",
    "_BFSI_RE",
    "_is_capital_markets",
    "_is_bfsi_sector",
    "_SECTOR_VALUATION_BENCHMARKS",
    "_get_sector_valuation_benchmark",
    "_num",
    "audit_earnings_quality",
    "audit_cash_conversion",
    "audit_subsidiary_attribution",
    "audit_solvency_and_debt",
    "audit_bfsi_health",
    "calculate_sustainable_valuation",
    "calculate_piotroski_f_score",
    "calculate_beneish_m_score",
    "calculate_working_capital_metrics",
    "compile_forensic_signals",
    "synthesize_recommendation",
]
