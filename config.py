"""
Configuration module for the NSE multi-agent stock analysis system.
The analysis engine is fully deterministic (rule-based): no LLM or external AI service is used.
"""

import os
import sys

# Ensure UTF-8 output encoding across all modules importing config
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Verbose & Execution Settings
VERBOSE_LOGGING = os.getenv("VERBOSE_LOGGING", "false").lower() in ("true", "1", "yes")
MAX_PARALLEL_WORKERS = int(os.getenv("MAX_PARALLEL_WORKERS", "2"))   # analyst agents per symbol
MAX_SYMBOL_WORKERS = int(os.getenv("MAX_SYMBOL_WORKERS", "1"))       # per-stock isolated execution (1 stock at a time by default)
WORKER_RECYCLE_AFTER = int(os.getenv("WORKER_RECYCLE_AFTER", "30"))  # recycle each worker process after N stocks
SYMBOL_TIMEOUT_SECONDS = int(os.getenv("SYMBOL_TIMEOUT_SECONDS", "90"))  # hard wall-clock timeout per stock
AGENT_TIMEOUT_SECONDS = int(os.getenv("AGENT_TIMEOUT_SECONDS", "45"))  # max wait per analyst agent
MAX_CONCURRENT_TRIGGERS = int(os.getenv("MAX_CONCURRENT_TRIGGERS", "4"))  # dashboard "Re-Analyze" cap

# Dashboard / live quotes / scheduler
DASHBOARD_HOST = os.getenv("DASHBOARD_HOST", "127.0.0.1")                    # loopback only; set 0.0.0.0 to expose (not advised)
QUOTE_SOURCES = os.getenv("QUOTE_SOURCES", "kite,yahoo")                     # provider order; yahoo is always the last resort
QUOTE_POLL_ENABLED = os.getenv("QUOTE_POLL_ENABLED", "1").lower() in ("1", "true", "yes")  # set 0 on API when dedicated worker polls
QUOTE_POLL_SECONDS = int(os.getenv("QUOTE_POLL_SECONDS", "300"))             # live quote refresh during market hours
AUTO_SCHEDULE = os.getenv("AUTO_SCHEDULE", "1").lower() in ("1", "true", "yes")  # automatic pre-market refresh + post-close analysis
AUTO_RETRAIN_ML = os.getenv("AUTO_RETRAIN_ML", "1").lower() in ("1", "true", "yes")  # automated periodic ML walk-forward retrain in worker
ML_RETRAIN_MAX_AGE_DAYS = int(os.getenv("ML_RETRAIN_MAX_AGE_DAYS", "30"))    # retrain when model artifact is older than N days
ML_RETRAIN_INITIAL_DELAY_SECONDS = int(os.getenv("ML_RETRAIN_INITIAL_DELAY_SECONDS", "600"))  # wait 10 min after boot before checking ML retrain
POSTCLOSE_TWO_TIER = os.getenv("POSTCLOSE_TWO_TIER", "0").lower() in ("1", "true", "yes")  # 0 = analyze ALL active stocks in post-close batch
CATALYST_AUTO_SCAN = os.getenv("CATALYST_AUTO_SCAN", "0").lower() in ("1", "true", "yes")  # scheduled NSE/BSE/PIB catalyst scan
CATALYST_POLL_SECONDS = int(os.getenv("CATALYST_POLL_SECONDS", "900"))  # 15 min default catalyst polling interval

# Storage Paths
# - `storage/cache.db`: strictly ephemeral cache (news, macro, fundamentals, quotes, agent runs, queue)
# - `storage/*.parquet`: persistent analytical & master data tables (symbols, historical candles)
STORAGE_DIR = os.path.join(os.path.dirname(__file__), "storage")
SYMBOLS_PARQUET_PATH = os.path.join(STORAGE_DIR, "symbols.parquet")
CANDLES_PARQUET_PATH = os.path.join(STORAGE_DIR, "candles.parquet")
CACHE_DB_PATH = os.path.join(STORAGE_DIR, "cache.db")


def _resolve_cache_db_path(default_path: str) -> str:
    """
    SQLite cannot lock/write reliably on WSL /mnt/* (9P) mounts ("disk I/O error", malformed DB).
    On Linux, when the repo lives under /mnt/, transparently keep cache.db on native storage
    (~/.local/share/stox/cache.db), seeding it once from the repo copy. Override with STOX_DB_PATH.
    """
    override = os.getenv("STOX_DB_PATH", "").strip()
    if override:
        try:
            parent = os.path.dirname(os.path.abspath(override))
            if parent:
                os.makedirs(parent, exist_ok=True)
            if not os.path.exists(override) and os.path.exists(default_path):
                import shutil
                tmp_path = f"{override}.{os.getpid()}.seed.tmp"
                shutil.copy2(default_path, tmp_path)
                if not os.path.exists(override):
                    os.replace(tmp_path, override)
                    print(f"[config] Seeded STOX_DB_PATH={override} from {default_path}", file=sys.stderr)
                else:
                    os.remove(tmp_path)
        except Exception:
            pass
        return override
    if sys.platform.startswith("linux") and os.path.abspath(default_path).startswith("/mnt/"):
        native_dir = os.path.join(os.path.expanduser("~"), ".local", "share", "stox")
        native_path = os.path.join(native_dir, "cache.db")
        try:
            os.makedirs(native_dir, exist_ok=True)
            if not os.path.exists(native_path) and os.path.exists(default_path):
                import shutil
                shutil.copy2(default_path, native_path)
                print(f"[config] WSL /mnt detected: copied cache.db to native storage {native_path}", file=sys.stderr)
            return native_path
        except Exception:
            return default_path
    return default_path


CACHE_DB_PATH = _resolve_cache_db_path(CACHE_DB_PATH)
REPORTS_DIR = os.path.join(os.path.dirname(__file__), "reports")
HISTORICAL_EXCEL_PATH = os.path.join(REPORTS_DIR, "NSE_Historical_Data.xlsx")

# Label shown in the dashboard / reports for the analysis engine
ENGINE_LABEL = "Hybrid Rule + Calibrated ML Engine (v3.0, no LLM)"
MODEL_VERSION = "3.0.0"
