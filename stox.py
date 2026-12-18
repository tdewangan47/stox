#!/usr/bin/env python3
"""
Stox — Cross-Platform Interactive Menu Launcher (Windows, macOS, Linux, WSL).

Replaces all OS-specific .ps1, .bat, .cmd, and .sh helper scripts with a single
menu-driven Python entry point:
    python stox.py

Strictly Read-Only & Advisory Mode (never places or modifies brokerage orders).
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

ROOT_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT_DIR / "frontend"
BACKEND_PORT = 8765
FRONTEND_PORT = 4200
IS_WINDOWS = os.name == "nt"


def find_venv_python() -> str:
    """Return the best available virtualenv Python executable, or sys.executable."""
    candidates = [
        ROOT_DIR / ".venv" / "Scripts" / "python.exe",
        ROOT_DIR / ".venv" / "bin" / "python",
        ROOT_DIR / ".venv-wsl" / "bin" / "python",
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return sys.executable


def find_npm() -> Optional[str]:
    """Return the npm executable path for the current OS."""
    if IS_WINDOWS:
        return shutil.which("npm.cmd") or shutil.which("npm")
    return shutil.which("npm")


def base_env() -> dict:
    """Return a UTF-8 safe environment dictionary for child processes."""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def is_port_open(port: int, host: str = "127.0.0.1") -> bool:
    """Return True if a TCP listener is accepting connections on host:port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


def stop_backend_processes() -> int:
    """Terminate any running dashboard_server.py processes across all OSes."""
    killed = 0
    if IS_WINDOWS:
        # Use PowerShell CIM query to find python processes running dashboard_server.py
        cmd = [
            "powershell",
            "-NoProfile",
            "-Command",
            (
                "Get-CimInstance Win32_Process -Filter \"Name = 'python.exe'\" "
                "-ErrorAction SilentlyContinue | "
                "Where-Object { $_.CommandLine -like '*dashboard_server.py*' } | "
                "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $_.ProcessId }"
            ),
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            pids = [line.strip() for line in res.stdout.splitlines() if line.strip().isdigit()]
            killed += len(pids)
        except Exception:
            pass
    else:
        # macOS / Linux / WSL
        try:
            res = subprocess.run(
                ["pkill", "-f", "dashboard_server.py"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode == 0:
                killed += 1
        except Exception:
            pass

    if killed:
        time.sleep(1.0)
    return killed


def run_step(cmd: List[str], label: str, cwd: Path = ROOT_DIR) -> int:
    """Run a foreground command, streaming output directly to the terminal."""
    print(f"\n{'=' * 72}")
    print(f"  {label}")
    print(f"{'=' * 72}\n")
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), env=base_env())
        return proc.returncode
    except KeyboardInterrupt:
        print("\n[STOP] Interrupted by user.")
        return 130


def run_ml_retrain(py: str) -> int:
    """Retrain and evaluate the ML prediction engine."""
    return run_step(
        [py, "-m", "ml.train", "--evaluate"],
        "Retraining & Evaluating ML Prediction Engine (v3.0.0)",
    )


def install_dependencies() -> int:
    """Create .venv if missing, install Python requirements.txt, and run frontend npm install."""
    venv_dir = ROOT_DIR / ".venv"
    venv_py = venv_dir / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")

    if not venv_py.is_file():
        rc = run_step([sys.executable, "-m", "venv", str(venv_dir)], "Creating Python Virtual Environment (.venv)")
        if rc != 0:
            return rc

    py = str(venv_py) if venv_py.is_file() else find_venv_python()
    req_file = ROOT_DIR / "requirements.txt"
    if req_file.is_file():
        has_pip = subprocess.run(
            [py, "-m", "pip", "--version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode == 0

        if not has_pip:
            # Bootstrap pip (e.g. for uv-created virtualenvs that omit pip by default)
            rc = run_step([py, "-m", "ensurepip", "--upgrade"], "Bootstrapping pip in .venv (ensurepip)")
            has_pip = rc == 0

        if has_pip:
            rc = run_step([py, "-m", "pip", "install", "--upgrade", "pip"], "Upgrading pip")
            if rc != 0:
                return rc
            rc = run_step([py, "-m", "pip", "install", "-r", str(req_file)], "Installing Python Dependencies (requirements.txt)")
            if rc != 0:
                return rc
        else:
            uv = shutil.which("uv")
            if not uv:
                print("[ERROR] Neither 'pip' nor 'uv' is available to install Python dependencies.")
                return 1
            rc = run_step([uv, "pip", "install", "--python", py, "-r", str(req_file)], "Installing Python Dependencies via uv")
            if rc != 0:
                return rc
    else:
        print(f"[WARN] {req_file} not found; skipping Python package install.")

    npm = find_npm()
    if npm and FRONTEND_DIR.is_dir():
        rc = run_step([npm, "install", "--legacy-peer-deps"], "Installing Angular Frontend Dependencies (npm install)", cwd=FRONTEND_DIR)
        if rc != 0:
            return rc
    elif not npm:
        print("[WARN] 'npm' not found on PATH; skipping frontend npm install.")

    print("\n[OK] Dependency installation complete.")
    return 0


def run_analysis(
    py: str,
    *,
    force: bool = False,
    symbols: str = "",
    portfolio: bool = False,
    limit: int = 0,
) -> int:
    """Run main.py (which syncs historical candles and executes ML + multi-agent analysis)."""
    cmd = [py, str(ROOT_DIR / "main.py")]
    if force:
        cmd.append("--force")
    if symbols:
        cmd.extend(["--symbol", symbols])
    if portfolio:
        cmd.append("--portfolio")
    if limit > 0:
        cmd.extend(["--limit", str(limit)])

    mode_desc = "Fresh (--force)" if force else "Incremental (12h cache)"
    if symbols:
        mode_desc = f"Symbols: {symbols}"
    elif portfolio:
        mode_desc = "Portfolio Holdings Only"

    return run_step(cmd, f"Syncing Candles & Running ML Analysis [{mode_desc}]")


def restart_backend_detached(py: str) -> None:
    """Stop any existing backend listener and start dashboard_server.py detached."""
    print("\nStopping any existing backend server...")
    killed = stop_backend_processes()
    if killed:
        print(f"  Stopped {killed} existing backend process(es).")

    print("Starting backend API server (dashboard_server.py) in background...")
    kwargs: dict = {
        "cwd": str(ROOT_DIR),
        "env": base_env(),
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        kwargs["start_new_session"] = True

    subprocess.Popen([py, str(ROOT_DIR / "dashboard_server.py")], **kwargs)

    for _ in range(20):
        if is_port_open(BACKEND_PORT):
            print(f"  Backend is live at http://127.0.0.1:{BACKEND_PORT}")
            return
        time.sleep(0.5)
    print(f"  Backend started (still initializing on port {BACKEND_PORT}).")


def start_servers_foreground(py: str) -> None:
    """Start both backend (:8765) and Angular UI (:4200) and cleanly stop both on Ctrl+C."""
    npm = find_npm()
    if not npm:
        print("\n[ERROR] 'npm' was not found on PATH. Install Node.js to run the Angular UI.")
        print("        Starting backend server only...")
        restart_backend_detached(py)
        return

    if not FRONTEND_DIR.is_dir():
        print(f"\n[ERROR] Frontend directory not found at {FRONTEND_DIR}")
        return

    print("\nCleaning up any previous backend server on port 8765...")
    stop_backend_processes()

    print(f"\n{'=' * 72}")
    print("  Starting Stox Backend (:8765) & Angular UI (:4200)")
    print("  Press Ctrl+C to stop both servers cleanly.")
    print(f"{'=' * 72}\n")

    backend_proc: Optional[subprocess.Popen] = None
    frontend_proc: Optional[subprocess.Popen] = None

    try:
        backend_proc = subprocess.Popen(
            [py, str(ROOT_DIR / "dashboard_server.py")],
            cwd=str(ROOT_DIR),
            env=base_env(),
        )

        # Wait briefly for backend to bind before starting Angular proxy
        for _ in range(16):
            if is_port_open(BACKEND_PORT):
                break
            time.sleep(0.5)

        print(f"\n  Backend API : http://127.0.0.1:{BACKEND_PORT}")
        print(f"  Dashboard UI: http://localhost:{FRONTEND_PORT}\n")

        frontend_proc = subprocess.Popen(
            [npm, "start"],
            cwd=str(FRONTEND_DIR),
            env=base_env(),
        )

        # Monitor both processes until Ctrl+C or either exits
        while True:
            if backend_proc.poll() is not None:
                print(f"\n[WARN] Backend server exited with code {backend_proc.returncode}.")
                break
            if frontend_proc.poll() is not None:
                print(f"\n[WARN] Frontend server exited with code {frontend_proc.returncode}.")
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n\n[STOP] Shutting down Backend and Angular UI servers...")
    finally:
        for name, proc in [("Frontend UI", frontend_proc), ("Backend API", backend_proc)]:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                print(f"  Stopped {name}.")


def print_menu(py: str) -> None:
    os_name = f"{platform.system()} ({platform.release()})"
    print("\n" + "=" * 72)
    print("  STOX — Quantitative & ML Advisory Launcher (All OS)")
    print(f"  OS: {os_name}")
    print(f"  Python: {py}")
    print("=" * 72)
    print("  [1] All-in-One: Sync Candles + ML Analysis + Start Backend & UI")
    print("  [2] All-in-One (Fresh --force): Sync + Full ML Analysis + Backend & UI")
    print("  [3] Start Backend & UI Servers Only (skip analysis)")
    print("  [4] Restart / Cleanup Backend Server Only (background on :8765)")
    print("  [5] Run Analysis Only (Incremental or Fresh --force)")
    print("  [6] Analyze Specific Symbol(s) (e.g. RELIANCE,TCS,BHEL)")
    print("  [7] Portfolio Holdings Diagnostics Only")
    print("  [8] Retrain & Evaluate ML Model (python -m ml.train --evaluate)")
    print("  [9] Full Refresh: Retrain ML + Fresh Analysis + Start Backend & UI")
    print("  [10] Install / Update Packages (venv + requirements.txt + npm install)")
    print("  [0] Exit")
    print("=" * 72)


def interactive_menu(py: str) -> None:
    while True:
        print_menu(py)
        try:
            choice = input("  Select an option [0-10]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            return

        if choice == "0":
            print("Goodbye!")
            return
        elif choice == "1":
            rc = run_analysis(py, force=False)
            if rc == 0:
                start_servers_foreground(py)
        elif choice == "2":
            rc = run_analysis(py, force=True)
            if rc == 0:
                start_servers_foreground(py)
        elif choice == "3":
            start_servers_foreground(py)
        elif choice == "4":
            restart_backend_detached(py)
        elif choice == "5":
            mode = input("  Fresh re-analysis (--force)? [y/N]: ").strip().lower()
            run_analysis(py, force=(mode == "y"))
        elif choice == "6":
            syms = input("  Enter symbol(s) comma-separated (e.g. RELIANCE,TCS,BHEL): ").strip()
            if syms:
                run_analysis(py, force=True, symbols=syms)
            else:
                print("  No symbols entered.")
        elif choice == "7":
            run_analysis(py, portfolio=True)
        elif choice == "8":
            run_ml_retrain(py)
        elif choice == "9":
            rc = run_ml_retrain(py)
            if rc == 0:
                rc = run_analysis(py, force=True)
            if rc == 0:
                start_servers_foreground(py)
        elif choice == "10":
            install_dependencies()
            py = find_venv_python()
        else:
            print("  Invalid choice. Please enter a number from 0 to 10.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stox cross-platform menu launcher (Windows, macOS, Linux, WSL)."
    )
    parser.add_argument("--all", action="store_true", help="Sync candles + ML analysis + start servers")
    parser.add_argument("--force", action="store_true", help="Force fresh analysis (ignore 12h cache)")
    parser.add_argument("--servers", action="store_true", help="Start backend & Angular UI servers only")
    parser.add_argument("--restart-backend", action="store_true", help="Restart backend server in background")
    parser.add_argument("--retrain-ml", action="store_true", help="Retrain & evaluate ML model")
    parser.add_argument("--install", action="store_true", help="Create .venv and install Python & frontend packages")
    parser.add_argument("--symbol", default="", help="Analyze specific comma-separated symbol(s)")
    parser.add_argument("--portfolio", action="store_true", help="Run portfolio holdings diagnostics only")
    args = parser.parse_args()

    py = find_venv_python()

    # If any CLI flag is passed, run non-interactively; otherwise launch menu
    has_flags = any([
        args.all,
        args.force,
        args.servers,
        args.restart_backend,
        args.retrain_ml,
        args.install,
        bool(args.symbol),
        args.portfolio,
    ])
    if not has_flags:
        interactive_menu(py)
        return 0

    if args.install:
        rc = install_dependencies()
        if rc != 0:
            return rc
        py = find_venv_python()

    if args.retrain_ml:
        rc = run_ml_retrain(py)
        if rc != 0:
            return rc

    if args.restart_backend:
        restart_backend_detached(py)
        return 0

    if args.symbol or args.portfolio or args.all or args.force:
        rc = run_analysis(
            py,
            force=args.force or bool(args.symbol),
            symbols=args.symbol,
            portfolio=args.portfolio,
        )
        if rc != 0:
            return rc

    if args.all or args.servers:
        start_servers_foreground(py)

    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.default_int_handler)
    sys.exit(main())
