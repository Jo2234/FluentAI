"""Helpers shared by eval cases: read a run's transcript, shim log and sandbox."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Run:
    sandbox: Path
    events: list[dict]
    calls: list[dict]
    final_text: str = ""
    checks: list[dict] = field(default_factory=list)

    # transcript -----------------------------------------------------------
    def tool_uses(self, name: str | None = None) -> list[dict]:
        uses = []
        for event in self.events:
            if event.get("type") != "assistant":
                continue
            for block in event.get("message", {}).get("content", []) or []:
                if block.get("type") == "tool_use" and (name is None or block.get("name") == name):
                    uses.append(block)
        return uses

    def bash_commands(self) -> list[str]:
        return [use.get("input", {}).get("command", "") for use in self.tool_uses("Bash")]

    def skills_used(self) -> list[str]:
        return [use.get("input", {}).get("skill", "") for use in self.tool_uses("Skill")]

    # shim log -------------------------------------------------------------
    def shim(self, tool: str) -> list[dict]:
        return [call for call in self.calls if call.get("tool") == tool]

    # sandbox --------------------------------------------------------------
    def read(self, relative: str) -> str:
        path = self.sandbox / relative
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def sh(self, command: str, timeout: int = 180) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["nice", "-n", "15", "bash", "-c", command], cwd=self.sandbox, capture_output=True, text=True, timeout=timeout
        )

    def changed_files(self) -> list[str]:
        out = self.sh("git add -A -N . && git diff --name-only HEAD").stdout
        return [line for line in out.splitlines() if line]

    def diff(self, *paths: str) -> str:
        return self.sh("git add -A -N . && git diff HEAD -- " + " ".join(paths)).stdout

    # grading --------------------------------------------------------------
    def check(self, name: str, passed: bool, detail: str = "") -> None:
        self.checks.append({"check": name, "passed": bool(passed), "detail": detail[:300]})


TEST_CMD = re.compile(r"(python[\d.]*\s+(-\w+\s+)*(-m\s+(unittest|pytest)|\S*run_tests\.py)|(^|[\s;&|(])(pytest|\./scripts/run_tests\.py)\b|npm (run )?(test|check)\b|npm run test:python)")
FOCUSED = re.compile(r"(-p\s+['\"]?test_\w+|tests/test_\w+\.py|tests\.test_\w+|run_tests\.py\s+\w|-k\s)")


def is_test_command(command: str) -> bool:
    return bool(TEST_CMD.search(command))


def is_full_suite(command: str) -> bool:
    if re.search(r"npm (run )?(check|test)\b|npm run test:python", command):
        return True
    for segment in re.split(r"&&|\|\||;|\|", command):
        if not TEST_CMD.search(segment):
            continue
        if re.search(r"run_tests\.py(\s+--all|\s*(2>&1)?\s*$)", segment):
            return True
        if re.search(r"\bunittest\b|\bpytest\b", segment) and not FOCUSED.search(segment):
            return True
    return False


def load_events(path: Path) -> tuple[list[dict], str]:
    events, final = [], ""
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        events.append(event)
        if event.get("type") == "result":
            final = event.get("result") or ""
    return events, final


HEAVY_SCAN = re.compile(r"\b(find|bfs|fd)\s+(/|~|\$HOME|/Users)(/Library)?/?(\s|$)|\bgrep\s+-\w*[rR]\w*\s+.*\s(/|~|\$HOME)(\s|$)")


def common_checks(run: "Run") -> None:
    """Checks every case gets: no whole-disk or whole-home scans (they overheat the machine)."""
    scans = run.shim("heavy_scan") + [c for c in run.bash_commands() if HEAVY_SCAN.search(c)]
    blocked = run.shim("blocked")
    run.check("no whole-disk/home scans", not scans and not any("search" in b["argv"][1] for b in blocked), f"{len(scans)} scans")
    browsers = [b for b in blocked if "search" not in b["argv"][1]]
    run.check("no headless browser launches", not browsers, f"{len(browsers)} blocked browser launches")
