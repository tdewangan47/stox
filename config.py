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
QUOTE_POLL_SECONDS = int(os.getenv("QUOTE_POLL_SECONDS", "300"))             # live quote refresh during market hours
AUTO_SCHEDULE = os.getenv("AUTO_SCHEDULE", "0").lower() in ("1", "true", "yes")  # opt-in pre-market refresh + post-close analysis
POSTCLOSE_TWO_TIER = os.getenv("POSTCLOSE_TWO_TIER", "1").lower() in ("1", "true", "yes")  # prioritize indices/holdings + active movers in post-close batch
CATALYST_AUTO_SCAN = os.getenv("CATALYST_AUTO_SCAN", "0").lower() in ("1", "true", "yes")  # scheduled NSE/BSE/PIB catalyst scan
CATALYST_POLL_SECONDS = int(os.getenv("CATALYST_POLL_SECONDS", "900"))  # 15 min default catalyst polling interval

# Storage Paths
# - `storage/cache.db`: strictly ephemeral cache (news, macro, fundamentals, quotes, agent runs, queue)
# - `storage/*.parquet`: persistent analytical & master data tables (symbols, historical candles)
STORAGE_DIR = os.path.join(os.path.dirname(__file__), "storage")
SYMBOLS_PARQUET_PATH = os.path.join(STORAGE_DIR, "symbols.parquet")
CANDLES_PARQUET_PATH = os.path.join(STORAGE_DIR, "candles.parquet")
CACHE_DB_PATH = os.path.join(STORAGE_DIR, "cache.db")
REPORTS_DIR = os.path.join(os.path.dirname(__file__), "reports")
HISTORICAL_EXCEL_PATH = os.path.join(REPORTS_DIR, "NSE_Historical_Data.xlsx")

# Label shown in the dashboard / reports for the analysis engine
ENGINE_LABEL = "Rule-based engine (no LLM)"
MODEL_VERSION = "2.1.0"
