# Stox Project Context (`CONTEXT.md`)

> Read this file first in new or compacted sessions instead of scanning the repository broadly.

## 1. Safety & Architecture Invariants
- **Strictly Read-Only Advisory**: Never write, import, or execute `place_order`, `modify_order`, `cancel_order`, `order_margins`, or live trade execution (verified by regression tests in `tests/`).
- **Deterministic Engine**: All scores, technical levels, stop losses, intrinsic values, and verdicts are rule-based Python logic (no LLM in runtime analysis).
- **Privacy**: `storage/kite_token.json`, `storage/my_holdings.json`, credentials, and `.env*` files are gitignored and must never be committed.

## 2. Runtime Architecture & Ports
- **Backend API (`api/main.py` via `uvicorn`)**: Primary Starlette ASGI server listening on `http://127.0.0.1:8765` (config: `DASHBOARD_HOST`, `DASHBOARD_PORT`).
  - Serves REST API (`/api/*`), WebSocket updates (`/ws`), markdown reports (`/reports/*`, `/news_reports/*`, `/news/*`), and built SPA assets.
  - `dashboard_server.py` is a thin compatibility launcher shim that delegates to `uvicorn.run("api.main:app", ...)`.
  - Does **not** hot-reload Python code; always run `.\.venv\Scripts\python.exe stox.py --restart-backend` after backend edits.
- **Background Worker (`worker.py`)**: Headless background worker for scheduled/queued analysis and polling tasks.
- **Dependencies (`pyproject.toml` + `uv.lock`)**: Single source of truth for Python dependencies (managed via `uv sync`).
- **Frontend SPA (`frontend/`)**: Angular 22 dev server (`npm start` / `ng serve`) on `http://localhost:4200`, proxying `/api`, `/ws`, `/news_reports`, `/reports` to `http://localhost:8765` via `frontend/proxy.conf.json` (and `frontend/vite.config.ts`). Production build writes to `frontend/dist/stox/browser`.

## 3. Repository & Key File Map
### Configuration & Storage
- `config.py`: Paths, worker counts, quote sources (`QUOTE_SOURCES`), scheduler toggles (`AUTO_SCHEDULE=1` default, `CATALYST_AUTO_SCAN`), and `MODEL_VERSION` (`3.0.0`).
- `storage/symbols.parquet` (`storage/symbol_store.py`): Persistent master symbol universe & tags table (replaces legacy `symbols*.json` files; seeded from `data/nse_symbols_seed.csv`).
- `storage/candles.parquet`: Persistent historical OHLCV candle store.
- `storage/cache.db`: Ephemeral SQLite cache for news, macro, fundamentals, quotes, agent runs, and fallback queue state (auto-relocates to `~/.local/share/stox/cache.db` on WSL `/mnt/*`).

### Backend Pipeline, ML & Services
- `stox.py`: Cross-platform interactive menu & CLI launcher (replaces all legacy `.ps1`/`.sh`/`.bat` scripts) with `--all`, `--force`, `--servers`, `--restart-backend`, `--retrain-ml`, `--symbol`, `--portfolio`, `--install`.
- `main.py`: CLI analysis runner (`--midcap-250`, `--all-nse`, `--catalog`, `--symbols-file`, `--symbol`, `--force`, `--reset`, `--limit`).
- `graph.py`: Orchestrates agent execution.
- `ml/`: Calibrated ML prediction engine (`features.py`, `labeling.py`, `train.py`, `predictor.py`, `v3.0.0`).
- `agents/`: Rule-based agents (`historical_rag_agent.py`, `technical_agent.py`, `news_sentiment_agent.py`, `macro_agent.py`, `macro_sentinel.py`, `fundamental_agent.py`, `risk_agent.py`, `synthesizer_agent.py`).
- `tools/`: Data & quantitative engines (`historical_data_tools.py`, `tech_tools.py`, `pattern_engine.py`, `forensic_financial_engine.py`, `fundamental_tools.py`, `fundamental_picks.py`, `long_term_strategy.py`, `peer_benchmark_engine.py`, `quote_tools.py`, `kite_portfolio.py`, `market_scanner.py`, `events_tools.py`, `scheduler.py`, `web_security.py`, `outcome_tracker.py`).
- `api/services.py`: Shared data assembly (`_load_symbols_list(universe=...)`, `get_all_stock_data(..., universe=...)`, `get_stocks_response_body(..., universe=...)` with per-universe `_stocks_cache[universe]`, `get_history_response_body`, `get_top_pattern_picks`).
- `api/routes.py` & `api/main.py`: Starlette HTTP/WebSocket handlers parsing `?universe=curated|midcap250|all_nse` on `/api/stocks` (`dashboard_server.py` is a thin Uvicorn launcher shim).
- `worker.py`: Headless background worker.

### Frontend Structure (`frontend/src/`)
- **Entry & Root**: `main.ts` bootstraps `AppComponent` in `frontend/src/app.ts` (`<app-shell>`).
  - **Note**: `frontend/src/app/app-root/` is unused legacy scaffold code — do not edit it.
- **Core (`frontend/src/app/core/`)**:
  - `stores/stocks.store.ts`: Singleton `stocksStore` using Angular signals (`stocks`, `activeUniverse`, `horizonStrategy`, `filteredStocks`, `loading`, `error`, `selectedSymbol`) and `loadUniverse(universe)` with `loadSeq` race protection.
  - `stores/app.store.ts`, `stores/company.store.ts`, `stores/earnings.store.ts`: Global status/quotes/ticker/bulletin and modal detail stores.
  - `services/api.service.ts`: Static & injectable HTTP client (`ApiService.getStocks(universe)`), adds `X-Stox-Request: 1` CSRF header on POSTs.
  - `services/ws.service.ts`: WebSocket client with exponential backoff + fallback polling that queries `universeProvider()` (`?universe=...`).
  - `models/`: `stock.model.ts`, `company.model.ts`, `earnings.model.ts`, `financial.model.ts`, `status.model.ts`.
  - `utils/`: `price.ts`, `verdict.ts`, `markdown.ts`, `ratio.util.ts`.
- **UI Features (`frontend/src/app/features/`)**:
  - `shell/`: `shell.component.ts`, `header.component.ts` (Watchlist / Midcap 250 / Pattern Screener tabs), `ticker-bar.component.ts`, `bulletin.component.ts`.
  - `dashboard/`: `dashboard.component.ts`, `sidebar.component.ts` (`OnPush` + signal filters), `stock-grid.component.ts`, `stock-card.component.ts` (`OnPush`), `stock-detail-modal.component.ts`, `quick-picks-table.component.ts`, `fundamental-picks-table.component.ts`, `macro-catalysts-banner.component.ts`, `portfolio-modal.component.ts`, `candle-chart.component.ts`, `sparkline.component.ts`.
  - `screener/pattern-screener.component.ts`: Pattern Screener over all analyzed NSE stocks (`/api/patterns/top`).
  - Additional feature views: `stats/`, `swing-5d/`, `catalyst-radar/`, `sector-cycles/`, `sector-research/`, `history/`, `manage-stocks/`, `tags/`.

## 4. Key API Endpoints
- `GET /api/stocks?universe=curated|midcap250|all_nse` (returns array of stock payloads)
- `GET /api/status`, `GET /api/quotes`, `GET /api/accuracy`, `GET /api/history?symbol=&days=`
- `GET /api/patterns/top`, `GET /api/market-scanner`, `GET /api/portfolio`, `GET /api/events`
- `GET /api/company/{ticker}`, `GET /api/earnings/{ticker}`, `GET /api/financial/{ticker}/{income|balance|cashflow}`
- `POST /api/trigger`, `POST /api/add-symbol`, `POST /api/remove-symbol`

## 5. Essential Commands & Known Gotchas
- **Interactive launcher**: `.\.venv\Scripts\python.exe stox.py` (or `python stox.py`).
- **Restart backend after Python edits**: `.\.venv\Scripts\python.exe stox.py --restart-backend` (must run outside sandbox on Windows to replace host listener on `:8765`).
- **Run backend test suite**: `.\.venv\Scripts\python.exe -m unittest discover tests` (`tests/` contains 27 test modules covering deterministic engine, ML pipeline, Parquet stores, forensic engine, API contracts, and security invariants).
- **Build & test Angular frontend**: `cd frontend; npm run build` (strict TypeScript + `strictTemplates: true` — avoid unnecessary `?.` on guaranteed non-null properties to prevent `NG8107`) and `cd frontend; npm test` (Vitest).
- **Run Midcap 250 analysis**: `.\.venv\Scripts\python.exe main.py --midcap-250`.
- **Retrain & evaluate ML model**: `.\.venv\Scripts\python.exe stox.py --retrain-ml` (or `python -m ml.train --evaluate`).
