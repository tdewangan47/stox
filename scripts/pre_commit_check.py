#!/usr/bin/env python3
"""
Stox Pre-Commit Quality Gate.

Runs automatically before every `git commit` via `.githooks/pre-commit`:
  1. Safety & Privacy Guard: blocks forbidden Kite order-placement APIs and private files.
  2. Docker Memory Guard: ensures `api` mem_limit >= 1536m in docker-compose.yml.
  3. Backend Checks (when *.py files are staged): py_compile + unittest suite.
  4. Frontend Checks (when frontend/** files are staged): `ng build` + Vitest unit tests.
  5. Playwright UI Style Audit (when CSS/theme files are staged, or STOX_PRECOMMIT_E2E=1;
     set SKIP_E2E=1 to skip in offline/fast commits).
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_FILES = (
    "storage/kite_token.json",
    "storage/my_holdings.json",
)
FORBIDDEN_FILE_PATTERNS = (
    re.compile(r"(^|/)[^/]*credentials[^/]*\.json$", re.I),
    re.compile(r"(^|/)\.env(\..+)?$", re.I),
)
FORBIDDEN_CODE_TOKENS = (
    "place_order(",
    "modify_order(",
    "cancel_order(",
    "order_margins(",
)


def run(cmd, cwd=ROOT, label=""):
    print(f"\n[pre-commit] {label or ' '.join(cmd)}", flush=True)
    res = subprocess.run(cmd, cwd=str(cwd))
    if res.returncode != 0:
        print(f"[pre-commit] FAILED: {label or cmd[0]} (exit {res.returncode})", file=sys.stderr)
        sys.exit(res.returncode)


def get_staged_files():
    out = subprocess.check_output(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=str(ROOT),
        text=True,
    )
    return [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]


def check_safety_and_privacy(staged):
    errors = []
    for rel in staged:
        if rel in FORBIDDEN_FILES or any(p.search(rel) for p in FORBIDDEN_FILE_PATTERNS):
            errors.append(f"Private/credential file staged: {rel}")
            continue
        if rel.endswith((".py", ".ts", ".js")) and not rel.startswith("tests/") and rel != "scripts/pre_commit_check.py":
            path = ROOT / rel
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="ignore")
                for tok in FORBIDDEN_CODE_TOKENS:
                    if tok in text:
                        errors.append(f"Forbidden broker execution token `{tok}` found in {rel}")
    if errors:
        print("\n[pre-commit] SAFETY / PRIVACY CHECK FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        sys.exit(1)
    print("[pre-commit] Safety & privacy guard passed.")


def check_docker_compose(staged):
    if "docker-compose.yml" not in staged:
        return
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"^\s{2}api:\s*$(.*?)(?=^\s{2}\w+:\s*$|\Z)", text, re.M | re.S)
    if m:
        mem = re.search(r"mem_limit:\s*(\d+)\s*([mgMG])", m.group(1))
        if mem:
            val = int(mem.group(1))
            unit = mem.group(2).lower()
            mb = val * 1024 if unit == "g" else val
            if mb < 1536:
                print(
                    f"[pre-commit] FAILED: docker-compose.yml api mem_limit ({mb}m) is below 1536m "
                    "(risks DuckDB/Parquet OOM restarts).",
                    file=sys.stderr,
                )
                sys.exit(1)
    print("[pre-commit] docker-compose.yml memory guard passed.")


def npm_cmd():
    return "npm.cmd" if os.name == "nt" else "npm"


def npx_cmd():
    return "npx.cmd" if os.name == "nt" else "npx"


def main():
    staged = get_staged_files()
    if not staged:
        print("[pre-commit] No staged files; skipping checks.")
        return

    print(f"[pre-commit] Checking {len(staged)} staged file(s)...")
    check_safety_and_privacy(staged)
    check_docker_compose(staged)

    py_files = [f for f in staged if f.endswith(".py") and (ROOT / f).is_file()]
    if py_files:
        run([sys.executable, "-m", "py_compile", *py_files], label="Python syntax check (py_compile)")
        run([sys.executable, "-m", "unittest", "discover", "tests"], label="Backend regression tests")

    fe_files = [f for f in staged if f.startswith("frontend/")]
    if fe_files:
        npm = shutil.which(npm_cmd()) or npm_cmd()
        run([npm, "--prefix", "frontend", "run", "build"], label="Angular production/strict build")
        run([npm, "--prefix", "frontend", "test"], label="Frontend Vitest unit tests")

        style_changed = any(
            f.endswith(".css") or f.startswith("frontend/e2e/") for f in fe_files
        )
        run_e2e = (style_changed or os.environ.get("STOX_PRECOMMIT_E2E") == "1") and os.environ.get("SKIP_E2E") != "1"
        if run_e2e:
            npx = shutil.which(npx_cmd()) or npx_cmd()
            run(
                [npx, "--prefix", "frontend", "playwright", "test", "--config", "frontend/playwright.config.ts", "--reporter=line"],
                label="Playwright 18-screen UI style & theme audit",
            )

    print("\n[pre-commit] All quality checks passed!")


if __name__ == "__main__":
    main()
