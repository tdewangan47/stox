# EPIC: Quantitative ML Prediction Engine (v3.0)

> **Goal:** Upgrade Stox's quantitative signal & stock-picking engine from purely hand-tuned rules (`v2.2.0`) to a **walk-forward validated, calibrated Machine Learning ensemble (`v3.0.0`)** trained on 5+ years of NSE daily OHLCV & delivery data (~2.3M rows across ~2,400 stocks), improving out-of-sample green rate, profit factor, and pick selectivity.
>
> **Safety & Engineering Invariants (`AGENTS.md`):**
> - **Strictly Read-Only & Advisory Mode Only** — zero order placement or brokerage execution.
> - **Deterministic & Reproducible** — fixed random seeds, versioned model artifacts, no LLM hallucinations for quantitative numbers.
> - **Zero Lookahead Bias** — point-in-time features only, next-day open entry, conservative stop-first fills, and purged walk-forward validation.

---

## Algorithm & Target Selection

| Component | Choice | Rationale |
| :--- | :--- | :--- |
| **Primary Model** | **LightGBM** *(GBDT)* | Best-in-class for tabular financial features (ratios, RS, ATR, RVOL, breadth); captures non-linear regime interactions; handles missing values; trains in seconds on CPU. |
| **Ensemble Partner** | **XGBoost (`hist`) / HistGradientBoosting** | Shallow regularized trees (`max_depth=4–5`, L2 penalty) blended 50/50 with LightGBM to reduce variance. |
| **Calibration** | **Isotonic / Platt Calibration** | Maps raw model scores to true out-of-sample win probabilities (`P = 65%` ≈ 65% realized green rate). |
| **Target Formulation** | **Triple-Barrier Meta-Labeling** | Predicts `P(hit +2.5× ATR target before -2.2× ATR stop within 15 trading sessions)` on next-day open entry. |
| **Explainability** | **SHAP / Tree Feature Contributions** | Surfaces top 3 human-readable bullish/bearish drivers per stock in the UI. |

---

## Story 1: Leak-Free Feature Store & Triple-Barrier Labeling

**As a** quantitative developer,  
**I want** a vectorized, point-in-time feature generator and triple-barrier labeler over `storage/candles.parquet`,  
**so that** ML models train on clean, leak-free market features and realistic trade outcomes.

### Tasks
- [x] **1.1** Add `lightgbm`, `scikit-learn`, and `joblib` to `requirements.txt` and install in `.venv` / `.venv-wsl`.
- [x] **1.2** Create `ml/__init__.py` and `ml/features.py` with point-in-time feature computation (~35–40 features):
  - **Trend**: `close/SMA20`, `close/SMA50`, `close/SMA200`, `SMA50/SMA200`, `SMA50` 20-day slope, distance from 52W high/low.
  - **Momentum**: `5D`, `10D`, `20D`, `63D`, `126D` returns, `RSI(14)`, `MACD` histogram, `ADX(14)`, `+DI/-DI`.
  - **Relative Strength**: `63D` & `20D` alpha vs Nifty 50 / liquid median, sector relative strength.
  - **Volatility & Contraction**: `ATR(14)%`, `ATR(14)/ATR(50)` contraction ratio, Bollinger Band width, 10D/20D range contraction.
  - **Volume & Delivery**: `RVOL` (`vol / vol_20`), `20D` up/down volume ratio, `delivery_pct` and `delivery_ratio` (where available).
  - **Market Regime**: daily `breadth_50` (% liquid stocks > SMA50), `breadth_20`, market 20D return, volatility regime.
- [x] **1.3** Create `ml/labeling.py` implementing **Triple-Barrier Labeling**:
  - Next-day open entry (`open[t+1]`), conservative stop-first check on each bar.
  - Upper barrier: `+2.5 × ATR(14)`, Lower barrier: `-2.2 × ATR(14)`, Vertical barrier: `15` trading sessions.
  - Output binary label `y` (`1` = target hit first or positive time exit above threshold, `0` = stop hit / negative) plus realized `return_pct`.
- [x] **1.4** Filter training universe to liquid equities (avg daily turnover ≥ ₹5 Cr, close > ₹20, ≥ 250 candles) to prevent illiquid/circuit-limit distortion.
- [x] **1.5** Write unit tests (`tests/test_ml_features.py`) verifying zero lookahead bias (shifting future rows does not alter features at date `t`).

### Acceptance Criteria
- Feature + label dataset builds in < 60s on CPU for all liquid NSE stocks (2021–2026).
- Unit test confirms strict point-in-time invariance (zero future leakage).

---

## Story 2: Purged Walk-Forward Training, Calibration & OOS Benchmark

**As a** trader/researcher,  
**I want** an expanding-window purged walk-forward training pipeline with probability calibration,  
**so that** we only ship a model that proves superior win rate and profit factor strictly out-of-sample (2025–2026).

### Tasks
- [x] **2.1** Create `ml/train.py` with strict temporal splits and a **15-trading-day purge/embargo gap**:
  - Train: `2021–2023`
  - Validation / Calibration: `2024`
  - Out-of-Sample Test: `2025–2026`
- [x] **2.2** Train regularized **LightGBM** (`max_depth=4–5`, `min_child_samples=100`, `colsample_bytree=0.7`, `subsample=0.8`, fixed `random_state=42`) and optional **XGBoost / HistGradientBoosting** blend.
- [x] **2.3** Fit **Isotonic / Platt probability calibrator** on the 2024 validation split.
- [x] **2.4** Generate an Out-of-Sample Benchmark Report (2025–2026):
  - ROC-AUC, Brier score, calibration curve.
  - Simulated trading performance at probability thresholds `P ≥ 55%`, `60%`, `65%`, `70%` (trade count, green rate, avg return, profit factor, max drawdown).
- [x] **2.5** Persist versioned model bundle (`storage/models/stox_ml_v1.joblib`) with feature list, metadata, training date, and OOS metrics JSON (`storage/models/stox_ml_v1_metrics.json`). Add `storage/models/*.joblib` to `.gitignore` if large (or keep lightweight).

### Acceptance Criteria
- Out-of-sample (2025–2026) top-tier threshold (`P ≥ 60%` or `65%`) beats rule-based baseline (`v2.2.0`) on **Profit Factor** and **Green Rate**.
- Model artifact loads deterministically and reproduces identical predictions across runs.

---

## Story 3: Fast Deterministic Inference & Explainability Service

**As a** backend service,  
**I want** a sub-5ms/stock inference module that returns calibrated win probability and top feature drivers,  
**so that** real-time analysis and batch scans stay fast and transparent.

### Tasks
- [x] **3.1** Create `ml/predictor.py` (`MLSignalPredictor` singleton):
  - Lazy-loads `storage/models/stox_ml_v1.joblib` with graceful degradation (returns `None` if model file is absent — never crashes).
  - Computes single-symbol feature vector from cached OHLCV + current market breadth.
  - Returns `ml_win_prob` (`0–100%`), `ml_tier` (`HIGH_CONVICTION` / `MODERATE` / `LOW`), and `ml_drivers` (top 3 positive/negative feature contributions).
- [x] **3.2** Add unit tests (`tests/test_ml_predictor.py`) covering missing-model fallback, deterministic output, and latency (< 10ms/stock).

### Acceptance Criteria
- Graceful degradation when model artifact is missing.
- Deterministic output with human-readable top 3 drivers per stock.

---

## Story 4: Synthesizer, Picks & Triggers, and Angular UI Integration

**As a** user,  
**I want** `BUY` verdicts and **Picks & Triggers** gated by calibrated ML win probability and to see the ML score & drivers in the UI,  
**so that** I only see high-probability setups with clear explanations.

### Tasks
- [x] **4.1** Integrate `MLSignalPredictor` into `agents/synthesizer_agent.py`:
  - Attach `ml_win_prob`, `ml_tier`, and `ml_drivers` to `structured_signal`.
  - Gate `BUY` verdicts using calibrated `ml_win_prob` threshold (from Story 2 OOS benchmark) alongside existing Stage-2 & breadth guardrails.
  - Bump `MODEL_VERSION = "3.0.0"` in `config.py`.
- [x] **4.2** Update **Picks & Triggers** (`api/services.py` — Quick Picks, Pre-Breakout Radar, 5-Session Momentum) to rank/filter by `ml_win_prob`.
- [x] **4.3** Update Angular UI:
  - **Stock Card** (`stock-card.component.ts`): show compact `🤖 ML 66%` pill when available.
  - **Picks & Triggers** (`swing-5d.component.ts`, `quick-picks-table.component.ts`, `pre-breakout-radar.component.ts`): add sortable `ML Prob %` column.
  - **Stock Detail View** (`stock-detail-modal.component.ts`): show ML Win Probability gauge + top 3 bullish/bearish feature drivers.
- [x] **4.4** Verify `cd frontend; npm run build` and backend unit tests pass.

### Acceptance Criteria
- `BUY` picks and Picks & Triggers tables display calibrated `ML Prob %` and drivers.
- Existing UI works seamlessly when `ml_win_prob` is absent (graceful degradation).

---

## Story 5: Retraining CLI & Live Calibration Monitoring

**As a** user,  
**I want** a one-command retrain workflow and live accuracy comparison for `v3.0.0`,  
**so that** the model stays fresh as market regimes evolve and I can verify real-world performance.

### Tasks
- [x] **5.1** Add CLI entry point `python -m ml.train --evaluate` and optional menu option in `run_analysis.ps1` to retrain monthly/quarterly.
- [x] **5.2** Add model-version breakdown (`2.1.0` vs `2.2.0` vs `3.0.0`) to `/api/accuracy` and the Stats / Signal History view so live realized win rate can be compared directly against predicted `ml_win_prob`.
- [x] **5.3** Add drift warning in Stats view if model artifact is older than 45 days or live realized win rate drops > 15% below predicted probability.

### Acceptance Criteria
- Single command retrains, evaluates OOS, and atomically updates the model artifact only if OOS gates pass.
- Live accuracy view cleanly separates `v3.0.0` ML calls from legacy rule-based calls.
