"""One command for the project's checks, each run through uv (spec section 3).

    uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv/Scripts/python.exe scripts/check.py [--vault] [--build]

Runs, in order, and stops at the first failure:
  1. the test suite (unittest discover over tests/) on the project .venv;
  2. ruff, with the settings of pyproject.toml, through `uvx` (an isolated tool environment; the .venv is not changed);
  3. ty, the type checker, the same way (kept clean: a diagnostic fails the run);
  4. with --vault: pipeline verify --quick --all (seconds: no hand edits, wording locks), then verify --all, crosscheck --all
     and the evaluation set (scripts/vault_eval.py check: the file routes and the SQL copy answer every lookup question);
  5. with --build: pipeline build --all first (before step 4).
With --lock it only refreshes uv.lock from pyproject.toml and exits: the project is `managed = false` (uv never syncs it
into .venv), and uv refuses to lock such a project, so the lock is resolved from a copy without that line.
The pipeline alone writes Saudi-Principles/; this script never writes it except through `pipeline.py build`.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _dev_pin(name: str) -> str:
    """The pinned tool of pyproject.toml's dev group (one source for the versions; PT-16)."""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(rf'"({re.escape(name)}==[^"]+)"', text)
    if not m:
        raise SystemExit(f"pyproject.toml pins no {name} in [dependency-groups] dev")
    return m.group(1)


RUFF = _dev_pin("ruff")
TY = _dev_pin("ty")


def _venv_python() -> str:
    for rel in ("Scripts/python.exe", "bin/python"):
        if (ROOT / ".venv" / rel).exists():
            return str(ROOT / ".venv" / rel)
    raise SystemExit("no project .venv (spec section 3: create it with uv venv --system-site-packages)")


def _uv_run(*args: str) -> list[str]:
    return ["uv", "run", "--no-project", "--no-managed-python", "--no-python-downloads", "--no-sync", "--python", _venv_python(), *args]


def _run(title: str, cmd: list[str], must_pass: bool = True) -> bool:
    print(f"== {title}", flush=True)
    rc = subprocess.run(cmd, cwd=ROOT, check=False).returncode
    print(f"== {title}: {'ok' if rc == 0 else f'exit {rc}'}", flush=True)
    if rc and must_pass:
        raise SystemExit(rc)
    return rc == 0


def refresh_lock() -> int:
    """uv.lock from pyproject.toml, resolved in a scratch copy without `managed = false`."""
    with tempfile.TemporaryDirectory() as tmp:
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        (Path(tmp) / "pyproject.toml").write_text(text.replace("managed = false\n", ""), encoding="utf-8", newline="\n")
        if (ROOT / "uv.lock").exists():
            shutil.copy(ROOT / "uv.lock", Path(tmp) / "uv.lock")
        rc = subprocess.run(["uv", "lock", "--directory", tmp], check=False).returncode
        if rc == 0:
            shutil.copy(Path(tmp) / "uv.lock", ROOT / "uv.lock")
            print("== uv.lock refreshed")
        return rc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--vault", action="store_true", help="also run pipeline verify --all and crosscheck --all")
    ap.add_argument("--build", action="store_true", help="run pipeline build --all before the vault checks (implies --vault)")
    ap.add_argument("--lock", action="store_true", help="only refresh uv.lock from pyproject.toml")
    opts = ap.parse_args()
    if opts.lock:
        return refresh_lock()
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    _run("tests", _uv_run("python", "-B", "-m", "unittest", "discover", "-s", "tests"))
    _run("ruff", ["uvx", "--no-managed-python", "--no-python-downloads", RUFF, "check"])
    _run("ty", ["uvx", "--no-managed-python", "--no-python-downloads", TY, "check", "scripts"])
    if opts.build:
        _run("build --all", _uv_run("python", "-B", "scripts/pipeline.py", "build", "--all"))
    if opts.vault or opts.build:
        _run("verify --quick --all", _uv_run("python", "-B", "scripts/pipeline.py", "verify", "--quick", "--all"))
        _run("verify --all", _uv_run("python", "-B", "scripts/pipeline.py", "verify", "--all"))
        _run("crosscheck --all", _uv_run("python", "-B", "scripts/pipeline.py", "crosscheck", "--all"))
        _run("evaluation set", _uv_run("python", "-B", "scripts/vault_eval.py", "check"))
    print("== all checks passed" if opts.vault or opts.build else "== tests, ruff and ty passed; the vault was not checked (add --vault)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
