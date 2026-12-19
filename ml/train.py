"""Purged Walk-Forward Training, Calibration & OOS Benchmark for Stox ML Engine (v3.0).

Strictly Read-Only & Advisory Mode Only.
- Temporal splits with 15-trading-day purge/embargo gap:
    * Train: 2021-2023 (last 15 trading days purged)
    * Validation / Calibration: 2024 (last 15 trading days purged)
    * Out-of-Sample Test: 2025-2026
- Regularized 50/50 ensemble: LightGBM + HistGradientBoostingClassifier
- Probability calibration: Isotonic Regression fit strictly on 2024 validation split
- Persists versioned bundle (`storage/models/stox_ml_v1.joblib`) and OOS metrics JSON.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

from ml.features import DEFAULT_CANDLES_PATH, DEFAULT_SYMBOLS_PATH, FEATURE_COLUMNS, build_feature_dataset
from ml.labeling import DEFAULT_HORIZON_SESSIONS, label_dataset

DEFAULT_MODEL_PATH = Path("storage/models/stox_ml_v1.joblib")
DEFAULT_METRICS_PATH = Path("storage/models/stox_ml_v1_metrics.json")
MODEL_ARTIFACT_VERSION = "stox_ml_v1"
RANDOM_SEED = 42
PURGE_TRADING_DAYS = DEFAULT_HORIZON_SESSIONS  # 15 trading sessions

THRESHOLDS = [0.0, 0.55, 0.60, 0.65, 0.70]


def purged_temporal_split(
    df: pd.DataFrame,
    train_end: str = "2023-12-31",
    val_start: str = "2024-01-01",
    val_end: str = "2024-12-31",
    test_start: str = "2025-01-01",
    purge_days: int = PURGE_TRADING_DAYS,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, str]]:
    """Split dataset into Train / Val / OOS Test with a trading-day purge gap.

    Drops the final `purge_days` trading dates from Train and Val so that no
    15-session triple-barrier label window overlaps into the next split.
    """
    dates = np.sort(df["date"].unique())

    train_dates = dates[dates <= train_end]
    val_dates = dates[(dates >= val_start) & (dates <= val_end)]
    test_dates = dates[dates >= test_start]

    if len(train_dates) > purge_days:
        train_cutoff = str(train_dates[-purge_days - 1])
    else:
        train_cutoff = str(train_dates[-1]) if len(train_dates) else train_end

    if len(val_dates) > purge_days:
        val_cutoff = str(val_dates[-purge_days - 1])
    else:
        val_cutoff = str(val_dates[-1]) if len(val_dates) else val_end

    train_df = df[df["date"] <= train_cutoff].copy()
    val_df = df[(df["date"] >= val_start) & (df["date"] <= val_cutoff)].copy()
    test_df = df[df["date"] >= test_start].copy()

    split_info = {
        "train_start": str(train_df["date"].min()) if not train_df.empty else "",
        "train_end_purged": train_cutoff,
        "val_start": str(val_df["date"].min()) if not val_df.empty else "",
        "val_end_purged": val_cutoff,
        "test_start": str(test_df["date"].min()) if not test_df.empty else "",
        "test_end": str(test_df["date"].max()) if not test_df.empty else "",
        "purge_trading_days": str(purge_days),
    }
    return train_df, val_df, test_df, split_info


def _simulate_threshold_metrics(
    df_test: pd.DataFrame, probs: np.ndarray, threshold: float
) -> dict[str, Any]:
    """Compute realistic OOS trading metrics for signals with `prob >= threshold`."""
    mask = probs >= threshold
    count = int(mask.sum())
    if count == 0:
        return {
            "threshold": threshold,
            "trade_count": 0,
            "green_rate_pct": 0.0,
            "avg_return_pct": 0.0,
            "median_return_pct": 0.0,
            "profit_factor": 0.0,
            "max_drawdown_pct": 0.0,
        }

    sub = df_test.loc[mask, ["date", "label", "return_pct"]]
    rets = sub["return_pct"].to_numpy(dtype=np.float64)
    labels = sub["label"].to_numpy(dtype=np.float64)

    green_rate = float(np.mean(labels) * 100.0)
    avg_ret = float(np.mean(rets) * 100.0)
    med_ret = float(np.median(rets) * 100.0)

    gross_profit = float(rets[rets > 0].sum())
    gross_loss = float(np.abs(rets[rets < 0].sum()))
    profit_factor = round(gross_profit / gross_loss, 3) if gross_loss > 1e-12 else 99.0

    # Daily equal-weight portfolio equity curve for max drawdown
    daily_ret = sub.groupby("date", sort=True)["return_pct"].mean()
    # Scale by 1/15 since each trade is held up to 15 sessions (overlapping tranches)
    equity = (1.0 + daily_ret / float(DEFAULT_HORIZON_SESSIONS)).cumprod()
    peak = equity.cummax()
    dd = (equity / peak - 1.0).min()
    max_dd_pct = float(abs(dd) * 100.0) if np.isfinite(dd) else 0.0

    return {
        "threshold": threshold,
        "trade_count": count,
        "green_rate_pct": round(green_rate, 2),
        "avg_return_pct": round(avg_ret, 3),
        "median_return_pct": round(med_ret, 3),
        "profit_factor": profit_factor,
        "max_drawdown_pct": round(max_dd_pct, 2),
    }


def predict_calibrated_proba(bundle: dict[str, Any], X: pd.DataFrame) -> np.ndarray:
    """Deterministic calibrated win probability prediction from a saved model bundle."""
    X_feat = X[bundle["feature_columns"]].to_numpy(dtype=np.float32)
    w_lgb, w_hgb = bundle["blend_weights"]
    p_lgb = bundle["lgb_model"].predict_proba(X_feat)[:, 1]
    p_hgb = bundle["hgb_model"].predict_proba(X_feat)[:, 1]
    raw = w_lgb * p_lgb + w_hgb * p_hgb
    calibrator = bundle["calibrator"]
    if hasattr(calibrator, "predict_proba"):
        calibrated = calibrator.predict_proba(raw.reshape(-1, 1))[:, 1]
    else:
        calibrated = calibrator.predict(raw)
    return np.clip(calibrated, 0.0, 1.0)


def check_oos_gates(
    metrics: dict[str, Any],
    min_profit_factor: float = 1.15,
    min_green_rate_pct: float = 50.0,
    gate_threshold: float = 0.65,
) -> tuple[bool, list[str]]:
    """Verify out-of-sample performance gates before promoting a newly trained model."""
    reasons: list[str] = []
    rows = metrics.get("oos_thresholds") or []
    target_row = next((r for r in rows if abs(float(r.get("threshold", -1)) - gate_threshold) < 1e-6), None)
    if not target_row or int(target_row.get("trade_count", 0)) < 50:
        reasons.append(f"Insufficient OOS trades at P>={int(gate_threshold*100)}%")
        return False, reasons

    pf = float(target_row.get("profit_factor", 0.0))
    gr = float(target_row.get("green_rate_pct", 0.0))
    if pf < min_profit_factor:
        reasons.append(f"OOS Profit Factor {pf:.3f} < {min_profit_factor:.2f} at P>={int(gate_threshold*100)}%")
    if gr < min_green_rate_pct:
        reasons.append(f"OOS Green Rate {gr:.2f}% < {min_green_rate_pct:.1f}% at P>={int(gate_threshold*100)}%")
    return len(reasons) == 0, reasons


def train_and_evaluate(
    candles_path: Path | str = DEFAULT_CANDLES_PATH,
    symbols_path: Path | str = DEFAULT_SYMBOLS_PATH,
    model_path: Path | str = DEFAULT_MODEL_PATH,
    metrics_path: Path | str = DEFAULT_METRICS_PATH,
    save_artifacts: bool = True,
    enforce_gates: bool = True,
    excess_return_mode: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run full purged walk-forward training, calibration, and OOS evaluation."""
    t0 = time.perf_counter()
    print("[ml.train] Building point-in-time feature dataset...")
    feat_df = build_feature_dataset(candles_path=candles_path, symbols_path=symbols_path)
    labeled_df = label_dataset(feat_df, drop_unlabeled=True, excess_return_mode=excess_return_mode)
    liq_df = labeled_df[labeled_df["is_liquid"]].reset_index(drop=True)
    t_data = time.perf_counter() - t0
    print(
        f"[ml.train] Dataset ready in {t_data:.1f}s | "
        f"Liquid labeled rows: {len(liq_df):,} | Symbols: {liq_df['symbol'].nunique()}"
    )

    train_df, val_df, test_df, split_info = purged_temporal_split(liq_df)
    print(
        f"[ml.train] Splits (15d purge) -> "
        f"Train: {len(train_df):,} ({split_info['train_start']}..{split_info['train_end_purged']}) | "
        f"Val: {len(val_df):,} ({split_info['val_start']}..{split_info['val_end_purged']}) | "
        f"OOS Test: {len(test_df):,} ({split_info['test_start']}..{split_info['test_end']})"
    )

    X_train = train_df[FEATURE_COLUMNS].to_numpy(dtype=np.float32)
    y_train = train_df["label"].to_numpy(dtype=np.int32)
    X_val = val_df[FEATURE_COLUMNS].to_numpy(dtype=np.float32)
    y_val = val_df["label"].to_numpy(dtype=np.int32)
    X_test = test_df[FEATURE_COLUMNS].to_numpy(dtype=np.float32)
    y_test = test_df["label"].to_numpy(dtype=np.int32)

    # 1) Regularized LightGBM (use temporal tail of train_df for early stopping so X_val stays clean for calibration)
    t_fit = time.perf_counter()
    es_cut = max(1, int(len(X_train) * 0.85))
    X_tr_fit, y_tr_fit = X_train[:es_cut], y_train[:es_cut]
    X_tr_es, y_tr_es = X_train[es_cut:], y_train[es_cut:]

    lgb_model = lgb.LGBMClassifier(
        objective="binary",
        n_estimators=600,
        learning_rate=0.03,
        max_depth=5,
        num_leaves=24,
        min_child_samples=150,
        colsample_bytree=0.7,
        subsample=0.8,
        subsample_freq=1,
        reg_alpha=1.0,
        reg_lambda=5.0,
        random_state=RANDOM_SEED,
        n_jobs=-1,
        verbose=-1,
    )
    if len(X_tr_es) >= 200:
        lgb_model.fit(
            X_tr_fit,
            y_tr_fit,
            eval_set=[(X_tr_es, y_tr_es)],
            callbacks=[lgb.early_stopping(50, verbose=False)],
        )
    else:
        lgb_model.fit(X_train, y_train)

    # 2) Regularized HistGradientBoostingClassifier (no random early_stopping split to prevent temporal leakage)
    hgb_model = HistGradientBoostingClassifier(
        max_iter=250,
        learning_rate=0.03,
        max_depth=5,
        min_samples_leaf=150,
        l2_regularization=5.0,
        max_bins=255,
        early_stopping=False,
        random_state=RANDOM_SEED,
    )
    hgb_model.fit(X_train, y_train)
    print(f"[ml.train] Models trained in {time.perf_counter() - t_fit:.1f}s")

    # 3) 50/50 Blend + Monotone Isotonic Calibration on 2024 Validation Split
    # Monotonicity (increasing=True) guarantees calibration never inverts model ranking.
    blend_weights = (0.5, 0.5)
    raw_val = blend_weights[0] * lgb_model.predict_proba(X_val)[:, 1] + blend_weights[1] * hgb_model.predict_proba(X_val)[:, 1]
    calibrator = IsotonicRegression(out_of_bounds="clip", increasing=True)
    calibrator.fit(raw_val, y_val)

    # 4) Out-of-Sample Evaluation (2025-2026)
    raw_test_lgb = lgb_model.predict_proba(X_test)[:, 1]
    raw_test_hgb = hgb_model.predict_proba(X_test)[:, 1]
    raw_test = blend_weights[0] * raw_test_lgb + blend_weights[1] * raw_test_hgb
    cal_test = np.clip(calibrator.predict(raw_test), 0.0, 1.0)

    roc_auc = float(roc_auc_score(y_test, cal_test))
    roc_auc_lgb = float(roc_auc_score(y_test, raw_test_lgb))
    roc_auc_hgb = float(roc_auc_score(y_test, raw_test_hgb))
    brier_raw = float(brier_score_loss(y_test, raw_test))
    brier_cal = float(brier_score_loss(y_test, cal_test))
    logloss_cal = float(log_loss(y_test, np.clip(cal_test, 1e-6, 1.0 - 1e-6)))

    prob_true, prob_pred = calibration_curve(y_test, cal_test, n_bins=10, strategy="quantile")
    cal_curve_data = [
        {"pred_prob": round(float(p), 4), "actual_rate": round(float(t), 4)}
        for p, t in zip(prob_pred, prob_true)
    ]

    threshold_results = [
        _simulate_threshold_metrics(test_df, cal_test, thr) for thr in THRESHOLDS
    ]

    # Top feature importances from LightGBM (gain)
    gains = lgb_model.booster_.feature_importance(importance_type="gain")
    top_features = sorted(
        [
            {"feature": col, "gain": round(float(g), 2)}
            for col, g in zip(FEATURE_COLUMNS, gains)
        ],
        key=lambda x: x["gain"],
        reverse=True,
    )[:15]

    trained_at = datetime.now(timezone.utc).isoformat()
    metrics: dict[str, Any] = {
        "model_version": MODEL_ARTIFACT_VERSION,
        "trained_at": trained_at,
        "random_seed": RANDOM_SEED,
        "feature_count": len(FEATURE_COLUMNS),
        "splits": {
            **split_info,
            "train_rows": int(len(train_df)),
            "val_rows": int(len(val_df)),
            "test_rows": int(len(test_df)),
        },
        "oos_classification": {
            "roc_auc_ensemble": round(roc_auc, 4),
            "roc_auc_lgb": round(roc_auc_lgb, 4),
            "roc_auc_hgb": round(roc_auc_hgb, 4),
            "brier_raw": round(brier_raw, 4),
            "brier_calibrated": round(brier_cal, 4),
            "log_loss_calibrated": round(logloss_cal, 4),
        },
        "calibration_curve": cal_curve_data,
        "oos_thresholds": threshold_results,
        "top_features": top_features,
    }

    bundle: dict[str, Any] = {
        "model_version": MODEL_ARTIFACT_VERSION,
        "trained_at": trained_at,
        "feature_columns": list(FEATURE_COLUMNS),
        "lgb_model": lgb_model,
        "hgb_model": hgb_model,
        "calibrator": calibrator,
        "blend_weights": blend_weights,
        "oos_metrics": metrics,
    }

    gates_passed, gate_reasons = check_oos_gates(metrics)
    metrics["oos_gates"] = {"passed": gates_passed, "reasons": gate_reasons}

    if save_artifacts:
        if enforce_gates and not gates_passed:
            print(f"[ml.train] OOS GATES FAILED — keeping existing model untouched: {'; '.join(gate_reasons)}")
        else:
            model_path = Path(model_path)
            metrics_path = Path(metrics_path)
            model_path.parent.mkdir(parents=True, exist_ok=True)
            metrics_path.parent.mkdir(parents=True, exist_ok=True)
            # Atomic write via temporary file + os.replace
            tmp_model = model_path.with_suffix(".joblib.tmp")
            tmp_metrics = metrics_path.with_suffix(".json.tmp")
            joblib.dump(bundle, tmp_model, compress=3)
            tmp_metrics.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
            os.replace(tmp_model, model_path)
            os.replace(tmp_metrics, metrics_path)
            size_mb = model_path.stat().st_size / (1024 * 1024)
            print(f"[ml.train] Atomically promoted model bundle -> {model_path} ({size_mb:.2f} MB)")
            print(f"[ml.train] Saved OOS metrics -> {metrics_path}")

    return bundle, metrics


def _print_report(metrics: dict[str, Any]) -> None:
    cls = metrics["oos_classification"]
    print("\n=== Out-of-Sample Benchmark (2025-2026) ===")
    print(
        f"ROC-AUC (Ensemble): {cls['roc_auc_ensemble']:.4f} "
        f"(LGB: {cls['roc_auc_lgb']:.4f}, HGB: {cls['roc_auc_hgb']:.4f})"
    )
    print(
        f"Brier Score: {cls['brier_calibrated']:.4f} (raw: {cls['brier_raw']:.4f}) | "
        f"Log-Loss: {cls['log_loss_calibrated']:.4f}"
    )
    print("\nThreshold Performance:")
    print(f"{'Thresh':>8} | {'Trades':>8} | {'Green%':>7} | {'AvgRet%':>8} | {'PF':>6} | {'MaxDD%':>7}")
    print("-" * 58)
    for row in metrics["oos_thresholds"]:
        label = "All" if row["threshold"] == 0.0 else f">={int(row['threshold']*100)}%"
        print(
            f"{label:>8} | {row['trade_count']:>8,} | {row['green_rate_pct']:>6.2f}% | "
            f"{row['avg_return_pct']:>+7.3f}% | {row['profit_factor']:>6.3f} | {row['max_drawdown_pct']:>6.2f}%"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Train and evaluate Stox ML Prediction Engine.")
    parser.add_argument("--evaluate", action="store_true", help="Print full OOS evaluation table.")
    parser.add_argument("--force", action="store_true", help="Promote model even if OOS gates fail.")
    parser.add_argument("--no-save", action="store_true", help="Run without writing artifacts.")
    parser.add_argument("--output", type=str, default=str(DEFAULT_MODEL_PATH), help="Model joblib output path.")
    parser.add_argument("--metrics-output", type=str, default=str(DEFAULT_METRICS_PATH), help="Metrics JSON path.")
    args = parser.parse_args()

    _, metrics = train_and_evaluate(
        model_path=args.output,
        metrics_path=args.metrics_output,
        save_artifacts=not args.no_save,
        enforce_gates=not args.force,
    )
    if args.evaluate or True:
        _print_report(metrics)


if __name__ == "__main__":
    main()
