# Stox — NSE Quantitative & ML Multi-Agent Advisory Platform

> [!CAUTION]
> **Strictly For Educational Use — NOT SEBI Registered.**  
> *"Investments in securities market are subject to market risks. Read all the related documents carefully before investing."*  
> This project is an open-source technical prototype in **strictly read-only advisory mode** (zero order placement). Nothing output by this software is financial advice. See [DISCLAIMER.md](DISCLAIMER.md) for full statutory disclosures.

Stox pairs corporate-action-adjusted NSE historical data with a **deterministic multi-agent & calibrated Machine Learning (`v3.0.0`)** stock analysis engine (no LLM hallucinations, no required paid API keys). Data and signals are cached incrementally in SQLite (`storage/cache.db`) and served through an Angular dashboard.

---

## 🚀 Quick Start (All OS: Windows, macOS, Linux, WSL)

**Prerequisites:** Python 3.11+ and Node.js 20+ (for the Angular UI).

Run the single cross-platform menu launcher from the repo root:

```bash
python stox.py
```

### Interactive Menu Options
| Option | Action |
| :--- | :--- |
| **`[1]`** | **All-in-One:** Sync candles + incremental ML analysis + start Backend (`:8765`) & UI (`:4200`) |
| **`[2]`** | **All-in-One (Fresh `--force`):** Sync candles + full ML re-analysis + start Backend & UI |
| **`[3]`** | **Start Backend & UI Servers Only** (cleanly stops both on `Ctrl+C`) |
| **`[4]`** | **Restart / Cleanup Backend Server Only** (background on `:8765`) |
| **`[5]`** | **Run Analysis Only** (incremental 12h cache or fresh `--force`) |
| **`[6]`** | **Analyze Specific Symbol(s)** (e.g. `RELIANCE,TCS,BHEL`) |
| **`[7]`** | **Portfolio Holdings Diagnostics Only** |
| **`[8]`** | **Retrain & Evaluate ML Model** (`python -m ml.train --evaluate`) |
| **`[9]`** | **Full Refresh:** Retrain ML + fresh analysis + start Backend & UI |
| **`[10]`** | **Install / Update Packages** (creates `.venv`, installs `requirements.txt` & `frontend/` `npm install`) |

### Direct CLI Flags (Optional, Non-Interactive)
```bash
python stox.py --install                  # First-time setup (venv + Python + Angular packages)
python stox.py --all                      # Sync candles + incremental ML analysis + start servers
python stox.py --all --force              # Fresh ML analysis + start servers
python stox.py --servers                  # Start Backend (:8765) & Angular UI (:4200) only
python stox.py --restart-backend          # Restart Backend API in background
python stox.py --symbol BHEL,RELIANCE     # Analyze specific symbol(s)
python stox.py --retrain-ml --force       # Retrain ML model + fresh analysis
python stox.py --portfolio                # Portfolio holdings diagnostics
```

- **Dashboard UI (dev):** `http://localhost:4200`
- **Backend API + Built Production UI:** `http://127.0.0.1:8765`

---

## 🔄 Background Service & Scheduled Cron Setup

`dashboard_server.py` serves both the Backend API and the built Angular production UI (`frontend/dist/stox/browser/`) on `http://127.0.0.1:8765`, so you can run Stox silently in the background with scheduled market-hours refreshes and never start it manually.

### Prerequisites (One-Time Build)
```bash
python stox.py --install
cd frontend && npm run build && cd ..
```

### Windows (PowerShell — Task Scheduler)
Run from the repository root directory:

```powershell
$root = (Get-Location).Path
$pyw  = Join-Path $root '.venv\Scripts\pythonw.exe'

# 1. Always-on background server at Windows logon (windowless, auto-restart)
$srvAction   = New-ScheduledTaskAction -Execute $pyw -Argument 'dashboard_server.py --no-browser' -WorkingDirectory $root
$srvTrigger  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$srvSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
Register-ScheduledTask -TaskName 'StoxBackgroundServer' -Action $srvAction -Trigger $srvTrigger -Settings $srvSettings -Description 'Runs Stox Dashboard API & UI in background at http://127.0.0.1:8765' -Force

# 2. Scheduled analysis cron (Mon-Fri at 09:00 pre-market, 14:00 BTST, 15:45 EOD)
$anaAction   = New-ScheduledTaskAction -Execute $pyw -Argument 'main.py' -WorkingDirectory $root
$days        = @('Monday','Tuesday','Wednesday','Thursday','Friday')
$anaTriggers = @(
  (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At '09:00'),
  (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At '14:00'),
  (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At '15:45')
)
$anaSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName 'StoxDailyAnalysis' -Action $anaAction -Trigger $anaTriggers -Settings $anaSettings -Description 'Runs Stox quantitative analysis & candle sync Mon-Fri at 09:00, 14:00, and 15:45' -Force

# Start the server immediately
Start-ScheduledTask -TaskName 'StoxBackgroundServer'
```

**Manage Windows tasks:**
```powershell
Get-ScheduledTask -TaskName StoxBackgroundServer, StoxDailyAnalysis
Start-ScheduledTask -TaskName StoxDailyAnalysis
Unregister-ScheduledTask -TaskName StoxBackgroundServer, StoxDailyAnalysis -Confirm:$false
```

### macOS / Linux / WSL (`crontab`)
Run `crontab -e` and add (replace `/path/to/stox-main` with your repo path):

```cron
# Start Stox background server on reboot (http://127.0.0.1:8765)
@reboot cd /path/to/stox-main && .venv/bin/python dashboard_server.py --no-browser >> storage/server.log 2>&1 &

# Mon-Fri analysis runs: 09:00 pre-market, 14:00 BTST, 15:45 EOD
0  9 * * 1-5 cd /path/to/stox-main && .venv/bin/python main.py >> storage/analysis.log 2>&1
0 14 * * 1-5 cd /path/to/stox-main && .venv/bin/python main.py >> storage/analysis.log 2>&1
45 15 * * 1-5 cd /path/to/stox-main && .venv/bin/python main.py >> storage/analysis.log 2>&1
```

---

## 🧠 Architecture & Key Features

- **8 Deterministic Rule-Based Agents:** Orchestrator, Historical RAG, Technicals (SMA/RSI/MACD/BB/Pivots), News & Sentiment (RSS), Global Macro, Fundamentals (P/E, P/B, ROE, D/E, Growth), Risk & Volatility (Beta, VaR, Drawdown, Stop-Loss), and Master Synthesizer.
- **ML Prediction Engine (`v3.0.0`):** Walk-forward validated, calibrated LightGBM + HistGradientBoosting ensemble (`ml/train.py`, `ml/predictor.py`) providing calibrated **ML Win Probability %**, conviction tier, and **top 3 bullish/bearish feature drivers** on Stock Cards, Picks & Triggers, and the Detail Modal.
- **Live Quotes & Scheduler:** Batched quote polling during NSE hours (`09:15–15:30 IST`) via Yahoo Finance (default) or optional Zerodha Kite Connect. Enable `AUTO_SCHEDULE=1` for automated pre-market (`08:45 IST`) and post-close (`16:15 IST`) runs.
- **Accuracy & Drift Tracking:** Logs every verdict and scores it against actual daily candles (15-session triple-barrier), breaking down live win rates by model version (`v3.0.0` vs legacy) in the Stats view.
- **Incremental Storage & Security:** Master symbols and historical candles are persisted in Parquet (`storage/symbols.parquet`, `storage/candles.parquet`), while ephemeral analysis runs, quotes, and news are cached in SQLite (`storage/cache.db`, 12h analysis cache). Binds to `127.0.0.1` only with `X-Stox-Request` CSRF protection on POSTs.

---

## 🔧 Optional Setup

### 1. Valkey Queue via Docker (Recommended; auto-falls back to SQLite)
```bash
docker run -d --name stox-valkey --restart unless-stopped -p 127.0.0.1:6379:6379 -v stox-valkey-data:/data valkey/valkey:8-alpine valkey-server --appendonly yes
```

### 2. Zerodha Kite Connect (Read-Only Quotes & Holdings)
1. Create an app at [developers.kite.trade](https://developers.kite.trade/) with Redirect URL `http://127.0.0.1:8765`.
2. Install `kiteconnect` in `.venv` and set `KITE_API_KEY` and `KITE_API_SECRET` as environment variables.
3. Refresh the daily access token each morning (expires ~06:00 IST):
   ```bash
   python tools/kite_probe.py
   # Or portfolio-only login:
   python tools/kite_portfolio.py --login
   ```
   Paste the redirected browser URL when prompted; the token is saved to `storage/kite_token.json` (gitignored) and picked up automatically.

---

## ⚙️ Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `AUTO_SCHEDULE` | `1` | Background pre-market & post-close runs (`0` to disable) |
| `CATALYST_AUTO_SCAN` | `0` | Set to `1` for scheduled NSE/BSE/PIB catalyst scanning |
| `QUOTE_SOURCES` | `kite,yahoo` | Quote provider priority (`yahoo` is final fallback) |
| `QUOTE_POLL_SECONDS` | `300` | Live quote polling interval during market hours |
| `DASHBOARD_HOST` | `127.0.0.1` | Bind host (loopback recommended) |
| `VALKEY_HOST` / `VALKEY_PORT` | `127.0.0.1` / `6379` | Optional Valkey queue connection |
| `KITE_API_KEY` / `KITE_API_SECRET` | *(unset)* | Optional Zerodha Kite Connect credentials (read-only) |

---

## 🧪 Tests & Build

```bash
# Backend unit & safety regression tests
python -m unittest discover tests

# Angular frontend production build
cd frontend && npm run build
```
