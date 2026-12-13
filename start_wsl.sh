#!/usr/bin/env bash
# Fast WSL production launcher for Stox Dashboard Server
# Usage: ./start_wsl.sh [--no-browser]

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

# SQLite is unreliable on WSL /mnt/* (9P) mounts. config.py transparently keeps cache.db in
# ~/.local/share/stox/ in that case (override with STOX_DB_PATH), so just inform the user.
if [[ "$REPO_ROOT" == /mnt/* ]]; then
  echo "NOTE: Repo is on a Windows mount; cache.db will live in ~/.local/share/stox/cache.db (WSL-native)."
  echo "      Windows and WSL therefore keep separate databases."
fi

NO_BROWSER=0
for arg in "$@"; do
  if [[ "$arg" == "--no-browser" ]]; then
    NO_BROWSER=1
  fi
done

PORT="${DASHBOARD_PORT:-8765}"
LOG_FILE="$REPO_ROOT/storage/stox_production.log"
mkdir -p "$REPO_ROOT/storage"

echo "[1/3] Stopping any existing dashboard_server.py..."
pkill -f "dashboard_server.py" 2>/dev/null || true
sleep 0.5

echo "[2/3] Selecting Python environment..."
if [[ -x "$REPO_ROOT/.venv-wsl/bin/python" ]]; then
  PYTHON="$REPO_ROOT/.venv-wsl/bin/python"
elif [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
  PYTHON="$REPO_ROOT/.venv/bin/python"
else
  echo "  Creating Linux venv at .venv-wsl (one-time setup)..."
  python3 -m venv "$REPO_ROOT/.venv-wsl"
  PYTHON="$REPO_ROOT/.venv-wsl/bin/python"
  "$PYTHON" -m pip install --upgrade pip
  "$PYTHON" -m pip install -r "$REPO_ROOT/requirements.txt"
fi

if ! "$PYTHON" -c "import duckdb" 2>/dev/null; then
  echo "  Installing missing duckdb..."
  "$PYTHON" -m pip install duckdb
fi

echo "[3/3] Starting Stox Dashboard Server (workers=${MAX_SYMBOL_WORKERS:-2}, parallel=${MAX_PARALLEL_WORKERS:-6}, timeout=${AGENT_TIMEOUT_SECONDS:-90}s)..."
export AUTO_SCHEDULE="${AUTO_SCHEDULE:-1}"
export CATALYST_AUTO_SCAN="${CATALYST_AUTO_SCAN:-1}"
export MAX_SYMBOL_WORKERS="${MAX_SYMBOL_WORKERS:-2}"
export MAX_PARALLEL_WORKERS="${MAX_PARALLEL_WORKERS:-6}"
export AGENT_TIMEOUT_SECONDS="${AGENT_TIMEOUT_SECONDS:-90}"
export POSTCLOSE_TWO_TIER="${POSTCLOSE_TWO_TIER:-1}"
export PYTHONUNBUFFERED=1

nohup "$PYTHON" "$REPO_ROOT/dashboard_server.py" --no-browser >> "$LOG_FILE" 2>&1 &
SERVER_PID=$!

echo "  PID $SERVER_PID started. Waiting for http://127.0.0.1:$PORT ..."
READY=0
for _ in $(seq 1 45); do
  if (echo > "/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
    READY=1
    break
  fi
  sleep 1
done

if [[ "$READY" -eq 1 ]]; then
  echo "  Dashboard is live at http://127.0.0.1:$PORT"
  echo "  Logs: tail -f $LOG_FILE"
  if [[ "$NO_BROWSER" -eq 0 ]]; then
    if command -v wslview >/dev/null 2>&1; then
      wslview "http://127.0.0.1:$PORT" >/dev/null 2>&1 || true
    elif command -v cmd.exe >/dev/null 2>&1; then
      cmd.exe /c start "" "http://127.0.0.1:$PORT" >/dev/null 2>&1 || true
    fi
  fi
else
  echo "  WARNING: Server did not bind port $PORT within 45s. Check $LOG_FILE"
  exit 1
fi
