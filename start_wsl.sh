#!/usr/bin/env bash
# Fast WSL production launcher for Stox Dashboard Server
# Usage: ./start_wsl.sh [--no-browser]

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

NO_BROWSER=0
for arg in "$@"; do
  if [[ "$arg" == "--no-browser" ]]; then
    NO_BROWSER=1
  fi
done

PORT="${DASHBOARD_PORT:-8765}"
LOG_FILE="$REPO_ROOT/storage/stox_production.log"
mkdir -p "$REPO_ROOT/storage"

echo "[1/4] Stopping any existing dashboard_server.py..."
pkill -f "dashboard_server.py" 2>/dev/null || true
sleep 0.5

echo "[2/4] Checking Valkey/Redis on localhost:6379..."
if ! (echo > /dev/tcp/127.0.0.1/6379) 2>/dev/null; then
  if command -v valkey-server >/dev/null 2>&1; then
    valkey-server --daemonize yes
    echo "  Started valkey-server."
  elif command -v redis-server >/dev/null 2>&1; then
    redis-server --daemonize yes
    echo "  Started redis-server."
  else
    echo "  Valkey/Redis not installed; running in SQLite fallback mode."
  fi
else
  echo "  Valkey/Redis already running on 6379."
fi

echo "[3/4] Selecting Python environment..."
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

echo "[4/4] Starting Stox Dashboard Server (workers=${MAX_SYMBOL_WORKERS:-8})..."
export AUTO_SCHEDULE="${AUTO_SCHEDULE:-1}"
export CATALYST_AUTO_SCAN="${CATALYST_AUTO_SCAN:-1}"
export MAX_SYMBOL_WORKERS="${MAX_SYMBOL_WORKERS:-8}"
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
