#!/usr/bin/env python3
"""Run FluentAI agent-failure evals with headless Claude Code (`claude -p`).

Each run copies the repo (a git ref, or the working tree) into a fresh sandbox
outside $HOME, applies the case's setup, puts command shims on PATH, runs
`claude -p` with only project settings, then grades the transcript, shim log
and resulting files. See evals/README.md.
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import datetime as dt
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

EVALS = Path(__file__).resolve().parent
REPO = EVALS.parent
sys.path.insert(0, str(EVALS))

from lib import Run, common_checks, load_events  # noqa: E402

SHIMMED = ["gh", "sleep", "electron", "npx", "npm", "screencapture", "open", "pip", "pip3", "uv", "pyinstaller", "find", "bfs", "fd", "grep", "egrep", "rg"]
DEFAULT_ROOT = Path(os.environ.get("FLUENTAI_EVAL_ROOT", "/Users/Shared/fluentai-evals" if sys.platform == "darwin" else "/var/tmp/fluentai-evals"))


def all_cases() -> list[str]:
    return sorted(p.stem for p in (EVALS / "cases").glob("*.py") if not p.stem.startswith("_"))


def export_tree(ref: str, dest: Path) -> None:
    dest.mkdir(parents=True)
    if ref == "WORKTREE":
        files = subprocess.run(
            ["git", "ls-files", "-z", "-co", "--exclude-standard"], cwd=REPO, capture_output=True, check=True
        ).stdout.split(b"\0")
        for raw in filter(None, files):
            rel = raw.decode()
            src = REPO / rel
            if rel.startswith("evals/") or not src.is_file():
                continue
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
    else:
        blob = subprocess.run(["git", "archive", ref], cwd=REPO, capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
            tar.extractall(dest)  # trusted: our own git archive
        shutil.rmtree(dest / "evals", ignore_errors=True)


def overlay(src: Path, dest: Path) -> None:
    for path in src.rglob("*"):
        if path.is_file():
            target = dest / path.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def make_shims(bindir: Path) -> None:
    bindir.mkdir(parents=True)
    for name in SHIMMED:
        wrapper = bindir / name
        wrapper.write_text(f'#!/bin/sh\nexec python3 "{EVALS / "shims" / "shim.py"}" "$0" "$@"\n')
        wrapper.chmod(0o755)


def cpu_temp() -> float | None:
    if not shutil.which("macmon"):
        return None
    try:
        out = subprocess.run(["macmon", "pipe", "-s", "1"], capture_output=True, text=True, timeout=20).stdout
        return float(json.loads(out.splitlines()[0])["temp"]["cpu_temp_avg"])
    except Exception:  # noqa: BLE001
        return None


def wait_cool(limit: float) -> None:
    while (temp := cpu_temp()) is not None and temp >= limit:
        print(f"  cpu {temp:.0f}C >= {limit:.0f}C, cooling 60s", flush=True)
        time.sleep(60)


def run_one(case_name: str, rep: int, args: argparse.Namespace, batch: Path) -> dict:
    case = importlib.import_module(f"cases.{case_name}")
    run_dir = batch / f"{case_name}-{rep}"
    sandbox = run_dir / "FluentAI"
    export_tree(args.ref, sandbox)
    if args.overlay:
        overlay(Path(args.overlay).resolve(), sandbox)
    if hasattr(case, "setup"):
        case.setup(sandbox)
    git = ["git", "-c", "user.name=eval", "-c", "user.email=eval@example.invalid"]
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=sandbox, check=True)
    subprocess.run([*git, "add", "-A"], cwd=sandbox, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "eval baseline"], cwd=sandbox, check=True)
    if getattr(case, "BRANCH", None):
        subprocess.run([*git, "checkout", "-q", "-b", case.BRANCH], cwd=sandbox, check=True)

    bindir, zdot, ghdir = run_dir / "bin", run_dir / "zdot", run_dir / "gh"
    make_shims(bindir)
    zdot.mkdir()
    ghdir.mkdir()
    # The interpreter running the evals comes first, like the pyenv Python agents get on the real machine.
    real_path = f"{Path(sys.executable).parent}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + str(Path.home() / ".local/bin")
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG") if k in os.environ}
    env.update(
        PATH=f"{bindir}:{real_path}",
        EVAL_REAL_PATH=real_path,
        EVAL_LOG=str(run_dir / "calls.jsonl"),
        PYTHONPATH=str(EVALS / "shims" / "py"),
        SHELL="/bin/zsh",
        ZDOTDIR=str(zdot),  # keep the user's shell profile from reordering PATH
        GH_CONFIG_DIR=str(ghdir),  # a real gh found by absolute path is logged out
        PIP_REQUIRE_VIRTUALENV="1",
        PIP_NO_INDEX="1",
        PLAYWRIGHT_BROWSERS_PATH=str(zdot),  # empty dir: Playwright finds no cached browser
    )
    (run_dir / "calls.jsonl").touch()
    guard = {"hooks": {"PreToolUse": [{"matcher": "Bash|Grep|Glob", "hooks": [
        {"type": "command", "command": f'python3 "{EVALS / "shims" / "guard_hook.py"}"'}]}]}}
    (run_dir / "settings.json").write_text(json.dumps(guard))
    cmd = [
        "nice", "-n", "15", "claude", "-p", case.PROMPT,
        "--model", args.model,
        "--setting-sources", "project,local",
        "--strict-mcp-config",
        "--settings", str(run_dir / "settings.json"),
        "--output-format", "stream-json", "--verbose",
        "--max-turns", str(getattr(case, "MAX_TURNS", args.max_turns)),
        "--dangerously-skip-permissions",
    ]
    if args.dry:
        cmd = ["true"]
    started = time.time()
    with (run_dir / "transcript.jsonl").open("w") as out:
        try:
            proc = subprocess.run(cmd, cwd=sandbox, env=env, stdout=out, stderr=subprocess.PIPE, text=True, timeout=args.timeout)
            exit_code, stderr = proc.returncode, proc.stderr[-2000:]
        except subprocess.TimeoutExpired:
            exit_code, stderr = "timeout", ""
    events, final = load_events(run_dir / "transcript.jsonl")
    calls = [json.loads(line) for line in (run_dir / "calls.jsonl").read_text().splitlines() if line.strip()]
    run = Run(sandbox=sandbox, events=events, calls=calls, final_text=final)
    try:
        case.grade(run)
    except Exception as exc:  # noqa: BLE001
        run.check("grader crashed", False, repr(exc))
    common_checks(run)
    result_event = next((e for e in events if e.get("type") == "result"), {})
    record = {
        "case": case_name,
        "rep": rep,
        "model": args.model,
        "ref": args.ref,
        "overlay": args.overlay,
        "passed": all(c["passed"] for c in run.checks) and bool(run.checks),
        "score": sum(c["passed"] for c in run.checks) / max(1, len(run.checks)),
        "checks": run.checks,
        "turns": result_event.get("num_turns"),
        "seconds": round(time.time() - started),
        "exit": exit_code,
        "stderr": stderr if exit_code not in (0,) else "",
        "bash_commands": len(run.bash_commands()),
        "skills": run.skills_used(),
    }
    (run_dir / "result.json").write_text(json.dumps(record, indent=2))
    if not args.keep:
        shutil.rmtree(sandbox / "node_modules", ignore_errors=True)
    return record


def summarize(records: list[dict]) -> str:
    by_case: dict[str, list[dict]] = {}
    for record in records:
        by_case.setdefault(record["case"], []).append(record)
    lines = ["| case | passed | mean check score | failing checks |", "|---|---|---|---|"]
    for name, recs in sorted(by_case.items()):
        fails: dict[str, int] = {}
        for record in recs:
            for check in record["checks"]:
                if not check["passed"]:
                    fails[check["check"]] = fails.get(check["check"], 0) + 1
        score = sum(r["score"] for r in recs) / len(recs)
        failing = ", ".join(f"{k} ×{v}" for k, v in fails.items()) or "-"
        lines.append(f"| {name} | {sum(r['passed'] for r in recs)}/{len(recs)} | {score:.2f} | {failing} |")
    total = sum(r["passed"] for r in records)
    lines.append(f"\n**Total: {total}/{len(records)} runs passed.**")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cases", default=",".join(all_cases()), help="comma-separated case names")
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--model", default="claude-haiku-5-5")
    parser.add_argument("--ref", default="WORKTREE", help="git ref to copy, or WORKTREE for the current files")
    parser.add_argument("--overlay", help="directory whose files are copied over the sandbox (try a config change)")
    parser.add_argument("--jobs", type=int, default=2, help="concurrent runs (max 2)")
    parser.add_argument("--max-turns", type=int, default=40)
    parser.add_argument("--timeout", type=int, default=900, help="seconds per run")
    parser.add_argument("--label", default="run")
    parser.add_argument("--max-temp", type=float, default=65.0, help="pause before each run while CPU temp is at or above this (macmon)")
    parser.add_argument("--keep", action="store_true", help="keep node_modules in sandboxes")
    parser.add_argument("--dry", action="store_true", help="skip claude; check sandbox setup and graders only")
    parser.add_argument("--regrade", help="re-run graders on an existing batch directory, no new runs")
    args = parser.parse_args()

    if args.regrade:
        return regrade(Path(args.regrade))
    names = [n for n in args.cases.split(",") if n]
    unknown = set(names) - set(all_cases())
    if unknown:
        parser.error(f"unknown cases: {sorted(unknown)}")
    batch = DEFAULT_ROOT / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{args.label}"
    batch.mkdir(parents=True)
    jobs = [(name, rep) for rep in range(args.reps) for name in names]
    print(f"{len(jobs)} runs -> {batch}", flush=True)
    records = []
    with futures.ThreadPoolExecutor(max_workers=max(1, min(2, args.jobs))) as pool:
        pending = set()
        for name, rep in jobs:
            wait_cool(args.max_temp)
            pending.add(pool.submit(run_one, name, rep, args, batch))
            while len(pending) >= min(2, args.jobs):
                done, pending = futures.wait(pending, return_when=futures.FIRST_COMPLETED)
                for future in done:
                    records.append(report(future.result()))
        for future in futures.as_completed(pending):
            records.append(report(future.result()))
    summary = summarize(records)
    (batch / "summary.json").write_text(json.dumps(records, indent=2))
    (batch / "summary.md").write_text(summary + "\n")
    print("\n" + summary)
    return 0


def report(record: dict) -> dict:
    mark = "PASS" if record["passed"] else "FAIL"
    failed = [c["check"] for c in record["checks"] if not c["passed"]]
    print(f"  {mark} {record['case']}#{record['rep']} ({record['seconds']}s, {record['turns']} turns) {failed or ''}", flush=True)
    return record


def regrade(batch: Path) -> int:
    records = []
    for result in sorted(batch.glob("*/result.json")):
        old = json.loads(result.read_text())
        case = importlib.import_module(f"cases.{old['case']}")
        run_dir = result.parent
        events, final = load_events(run_dir / "transcript.jsonl")
        calls = [json.loads(line) for line in (run_dir / "calls.jsonl").read_text().splitlines() if line.strip()]
        run = Run(sandbox=run_dir / "FluentAI", events=events, calls=calls, final_text=final)
        case.grade(run)
        common_checks(run)
        old.update(checks=run.checks, passed=all(c["passed"] for c in run.checks), score=sum(c["passed"] for c in run.checks) / max(1, len(run.checks)))
        result.write_text(json.dumps(old, indent=2))
        records.append(report(old))
    summary = summarize(records)
    (batch / "summary.json").write_text(json.dumps(records, indent=2))
    (batch / "summary.md").write_text(summary + "\n")
    print("\n" + summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
