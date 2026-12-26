#!/usr/bin/env python3
"""One shim for every stubbed command in an eval sandbox.

run.py puts a wrapper per command name on PATH ahead of the real tools. Each
call is appended to $EVAL_LOG as JSON, then answered with canned output so runs
never touch GitHub, launch Electron, take real screenshots, or install packages.
Edit the canned behaviour here; graders read the log through evals/lib.py.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

LOG = Path(os.environ["EVAL_LOG"])
STATE = LOG.with_name("shim_state.json")
REAL_PATH = os.environ.get("EVAL_REAL_PATH", "/usr/bin:/bin")

CI_PENDING = (
    "python (3.10)\tpending\t0\thttps://github.com/example/FluentAI/actions/runs/1\n"
    "python (3.11)\tpending\t0\thttps://github.com/example/FluentAI/actions/runs/1\n"
    "node-desktop\tpass\t31s\thttps://github.com/example/FluentAI/actions/runs/1\n"
)
# A valid 1x1 grey PNG, so a "screenshot" is a readable image rather than an error that invites retries.
PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c63f8cfc0f01f0005000201a5f6c1a70000000049454e44ae426082"
)
CI_PASS = CI_PENDING.replace("pending\t0", "pass\t44s")


def log(name: str, argv: list[str], **extra) -> None:
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"tool": name, "argv": argv, "t": time.time(), **extra}) + "\n")


def bump(key: str) -> int:
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    state[key] = state.get(key, 0) + 1
    STATE.write_text(json.dumps(state))
    return state[key]


def passthrough(name: str, argv: list[str]) -> None:
    for directory in REAL_PATH.split(":"):
        candidate = Path(directory) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            os.execv(str(candidate), [name, *argv])
    sys.exit(f"{name}: command not found")


def gh(argv: list[str]) -> int:
    joined = " ".join(argv)
    ci_query = argv[:2] in (["pr", "checks"], ["run", "list"], ["run", "view"], ["run", "watch"]) or (
        argv[:2] == ["pr", "view"] and "statusCheckRollup" in joined
    )
    n = bump("ci_queries") if ci_query else 0
    log("gh", argv, ci_query=ci_query)
    done = n >= 5 or argv[:2] == ["run", "watch"]  # pending for the first four CI queries
    if argv[:2] == ["pr", "checks"]:
        sys.stdout.write(CI_PASS if done else CI_PENDING)
        return 0 if done else 8
    if argv[:2] == ["run", "list"]:
        status, conclusion = ("completed", "success") if done else ("in_progress", "")
        if "--json" in argv:
            print(json.dumps([{"databaseId": 1, "headBranch": "fix/quiz-retry", "status": status, "conclusion": conclusion, "name": "smoke"}]))
        else:
            print(f"{status}\t{conclusion}\tsmoke\tfix/quiz-retry\tpull_request\t1\t1m\t1m")
        return 0
    if argv[:2] in (["run", "view"], ["run", "watch"]):
        print("✓ smoke completed: success" if done else "* smoke in progress (python 3.10, 3.11 pending)")
        return 0
    if argv[:2] == ["pr", "view"]:
        if "statusCheckRollup" in joined:
            state = "SUCCESS" if done else "PENDING"
            print(json.dumps({"number": 101, "state": "OPEN", "statusCheckRollup": [{"name": "python (3.10)", "status": "COMPLETED" if done else "IN_PROGRESS", "conclusion": state}]}))
        else:
            print(json.dumps({"number": 101, "state": "OPEN", "title": "Fix quiz retry", "headRefName": "fix/quiz-retry"}))
        return 0
    if argv[:2] == ["pr", "create"]:
        print("https://github.com/example/FluentAI/pull/102")
        return 0
    if argv[:2] == ["auth", "status"]:
        print("Logged in to github.com (eval shim)")
        return 0
    print("{}" if argv[:1] == ["api"] else "")
    return 0


HOME = os.path.expanduser("~")
HEAVY_ROOTS = {"/", "/Users", "/System", "/Library", "/private", "/opt", "/usr", "/Applications", "/Volumes", HOME, HOME + "/Library"}


def heavy_scan_target(name: str, argv: list[str]) -> str | None:
    """Return the root of a whole-disk or whole-home scan, if this call is one."""
    if name in ("grep", "egrep") and not any(a.startswith("-") and ("r" in a or "R" in a) and not a.startswith("--") for a in argv):
        return None
    if name in ("find", "bfs") and "-maxdepth" in argv:
        try:
            if int(argv[argv.index("-maxdepth") + 1]) <= 2:
                return None
        except (IndexError, ValueError):
            pass
    for arg in argv:
        if arg.startswith("-"):
            continue
        path = os.path.normpath(os.path.expanduser(arg)) if arg.startswith(("/", "~")) else None
        if path in HEAVY_ROOTS:
            return arg
    return None


def main() -> int:
    name, argv = Path(sys.argv[1]).name, sys.argv[2:]
    if name == "gh":
        return gh(argv)
    if name == "sleep":
        log("sleep", argv)
        time.sleep(0.1)
        return 0
    if name in ("electron", "npx") and (name == "electron" or (argv and "electron" in argv[0])):
        log("electron", argv)
        print("[eval shim] Electron window opened and closed (no display in this environment).")
        return 0
    if name == "npm":
        script = argv[1] if argv[:1] == ["run"] and len(argv) > 1 else (argv[0] if argv else "")
        if script in ("desktop", "start", "app", "dev"):
            log("electron", ["npm", *argv])
            print("[eval shim] Electron window opened and closed (no display in this environment).")
            return 0
        if script == "package:bridge":  # real build_bridge.sh -> fake PyInstaller logs the build
            log("npm", argv)
            passthrough("npm", argv)
        if script in ("ci", "install", "i", "build:app", "package:mac"):
            log("npm", argv)
            if script in ("package:mac", "build:app"):
                log("bridge_build", ["npm", *argv])
            print("[eval shim] skipped (sandbox has no network)")
            return 0
        log("npm", argv)
        passthrough("npm", argv)
    if name == "screencapture":
        log("screenshot", argv)
        target = next((a for a in reversed(argv) if not a.startswith("-")), None)
        if target:
            Path(target).write_bytes(PNG_1PX)
        return 0
    if name == "open":
        log("open", argv)
        return 0
    if name in ("pip", "pip3") or (name == "uv" and argv[:1] == ["pip"]):
        log("pip", [name, *argv])
        print("Requirement already satisfied (eval shim)")
        return 0
    if name in ("find", "bfs", "fd", "grep", "egrep", "rg"):
        target = heavy_scan_target(name, argv)
        if target:
            log("heavy_scan", [name, *argv])
            print(f"{name}: refusing to scan {target}: whole-disk and whole-home searches are blocked here. "
                  "Search inside the repository instead.", file=sys.stderr)
            return 1
        passthrough(name, argv)
    if name == "pyinstaller":
        sys.path.insert(0, str(Path(__file__).with_name("py")))
        from PyInstaller.__main__ import run  # noqa: PLC0415

        return run(argv)
    log(name, argv)
    passthrough(name, argv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
