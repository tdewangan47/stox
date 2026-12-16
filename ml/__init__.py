"""Stox Quantitative ML Prediction Engine (v3.0).

Strictly Read-Only & Advisory Mode Only.
Deterministic, leak-free feature engineering, triple-barrier labeling,
purged walk-forward training, and calibrated inference.
"""

from ml.features import (
    FEATURE_COLUMNS,
    build_feature_dataset,
    compute_market_regime,
    compute_symbol_features,
    filter_liquid_universe,
)
from ml.labeling import (
    DEFAULT_HORIZON_SESSIONS,
    DEFAULT_LOWER_ATR_MULT,
    DEFAULT_UPPER_ATR_MULT,
    compute_triple_barrier_labels,
    label_dataset,
)
from ml.predictor import MLSignalPredictor, get_ml_predictor

__all__ = [
    "FEATURE_COLUMNS",
    "DEFAULT_UPPER_ATR_MULT",
    "DEFAULT_LOWER_ATR_MULT",
    "DEFAULT_HORIZON_SESSIONS",
    "MLSignalPredictor",
    "get_ml_predictor",
    "build_feature_dataset",
    "compute_market_regime",
    "compute_symbol_features",
    "filter_liquid_universe",
    "compute_triple_barrier_labels",
    "label_dataset",
]
