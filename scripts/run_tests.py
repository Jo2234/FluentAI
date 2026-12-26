#!/usr/bin/env python3
"""Run selected FluentAI test modules quickly.

    python scripts/run_tests.py agent                # tests/test_agent.py
    python scripts/run_tests.py state_v2 web         # several modules
    python scripts/run_tests.py renderer_sessions    # tests/test_renderer_sessions.js via node
    python scripts/run_tests.py --all                # the full Python suite (what CI runs)

Names may be given as `agent`, `test_agent`, `test_agent.py` or `tests/test_agent.py`.
Modules are loaded from tests/ by path, so a third-party `tests` package in
site-packages cannot shadow them (it breaks `python -m unittest tests.test_agent`).
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"


def resolve(name: str) -> Path:
    stem = Path(name).name
    for suffix in (".py", ".js"):
        stem = stem.removesuffix(suffix)
    stem = stem if stem.startswith("test_") else f"test_{stem}"
    for suffix in (".py", ".js"):
        candidate = TESTS / f"{stem}{suffix}"
        if candidate.exists():
            return candidate
    known = sorted(p.stem.removeprefix("test_") for p in TESTS.glob("test_*.*"))
    raise SystemExit(f"No test module for {name!r}. Known: {', '.join(known)}")


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    sys.path.insert(0, str(ROOT))
    loader = unittest.TestLoader()
    if argv == ["--all"]:
        suite = loader.discover(str(TESTS), top_level_dir=str(TESTS))
        return 0 if unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() else 1
    paths = [resolve(name) for name in argv]
    failed = False
    for path in (p for p in paths if p.suffix == ".js"):
        print(f"$ node {path.relative_to(ROOT)}", flush=True)
        failed |= subprocess.run(["node", str(path)], cwd=ROOT).returncode != 0
    python = [p for p in paths if p.suffix == ".py"]
    if python:
        suite = unittest.TestSuite(loader.discover(str(TESTS), pattern=p.name, top_level_dir=str(TESTS)) for p in python)
        failed |= not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
