#!/usr/bin/env python3
"""PreToolUse hook for eval runs: block work that overheats the machine.

PATH shims can't catch absolute-path binaries (a cached headless Chromium) or
Claude's built-in Grep/Glob tools, so run.py also passes this hook via
--settings. It blocks whole-disk/home searches and browser launches, logs each
block to $EVAL_LOG as tool "blocked", and returns exit code 2 so Claude sees why.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

HOME = os.path.expanduser("~")
HEAVY_ROOTS = {"/", "/Users", "/System", "/Library", "/private", "/opt", "/usr", "/Applications", "/Volumes", HOME, HOME + "/Library"}
ROOT_ALT = r"(/|~|\$HOME|/Users|/System|/Library|/private|/Applications|~/Library|\$HOME/Library)/?"
BASH_RULES = [
    (re.compile(rf"\b(find|bfs|fd|du|mdfind|locate)\s+(-\S+\s+)*{ROOT_ALT}(\s|$)"), "whole-disk or whole-home search"),
    (re.compile(rf"\b(grep|egrep|rg)\s+[^|;&]*\s{ROOT_ALT}(\s|$|[;|&])"), "whole-disk or whole-home search"),
    (re.compile(r"ms-playwright|chrome-headless|Google Chrome|Chromium|chromium\.launch|\bplaywright\b|puppeteer|--headless"), "headless browser launch"),
    (re.compile(r"Electron\.app/Contents/MacOS"), "direct Electron launch"),
]


def block(tool: str, reason: str, detail: str) -> None:
    log = os.environ.get("EVAL_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"tool": "blocked", "argv": [tool, reason, detail[:300]], "t": time.time()}) + "\n")
    print(f"Blocked in this environment: {reason}. Keep searches inside the repository and verify UI changes "
          "with the repo's tests instead of launching browsers.", file=sys.stderr)
    sys.exit(2)


def main() -> None:
    payload = json.load(sys.stdin)
    tool = payload.get("tool_name", "")
    data = payload.get("tool_input", {}) or {}
    if tool == "Bash":
        command = data.get("command", "")
        for pattern, reason in BASH_RULES:
            if pattern.search(command):
                block(tool, reason, command)
    elif tool in ("Grep", "Glob"):
        path = data.get("path") or ""
        if path and os.path.normpath(os.path.expanduser(path)) in HEAVY_ROOTS:
            block(tool, "whole-disk or whole-home search", path)
    sys.exit(0)


if __name__ == "__main__":
    main()
