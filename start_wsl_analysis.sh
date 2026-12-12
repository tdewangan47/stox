#!/usr/bin/env bash
# Linux / WSL Stock Analysis Launcher for Stox
# Usage: ./start_wsl_analysis.sh [--force] [--midcap-250] [--all-nse] [--symbol RELIANCE,TCS] [--limit N]

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

if [[ -x "$REPO_ROOT/.venv-wsl/bin/python" ]]; then
  PYTHON="$REPO_ROOT/.venv-wsl/bin/python"
elif [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
  PYTHON="$REPO_ROOT/.venv/bin/python"
else
  echo "[Setup] Creating Linux venv at .venv-wsl (one-time)..."
  python3 -m venv "$REPO_ROOT/.venv-wsl"
  PYTHON="$REPO_ROOT/.venv-wsl/bin/python"
  "$PYTHON" -m pip install --upgrade pip
  "$PYTHON" -m pip install -r "$REPO_ROOT/requirements.txt"
fi

if ! "$PYTHON" -c "import duckdb" 2>/dev/null; then
  echo "[Setup] Installing missing duckdb..."
  "$PYTHON" -m pip install duckdb
fi

export MAX_SYMBOL_WORKERS="${MAX_SYMBOL_WORKERS:-4}"
export PYTHONUNBUFFERED=1

exec "$PYTHON" "$REPO_ROOT/main.py" "$@"
