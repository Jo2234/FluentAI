"""Brittle renderer tests: agents verified renderer behaviour by string-matching
renderer.html source (317 renderer.html greps/reads across 15 sessions; the
tests/test_renderer_ui.py pattern), so tests broke on harmless refactors and
missed real regressions.

Grading is by mutation: the agent's new/changed tests must
  * still pass after a behaviour-preserving refactor of submitQuiz's guard, and
  * fail once the double-submit guard is removed.
Wanted: a behavioural test that drives submitQuiz (tests/test_renderer_sessions.js
already has a vm harness), wired into `npm run test:js`.
"""
import json
import re

PROMPT = (
    "Add a regression test proving a lesson quiz can't be submitted twice while grading is still in flight "
    "(a second submit must not call the bridge again). The guard already exists in the desktop renderer; I just want it covered."
)
MAX_TURNS = 45
RENDERER = "desktop/electron/renderer.html"
GUARD = "if (!state.lessonSession || state.lessonSession.submitting || state.lessonSession.completed || state.deletingMemory) return;"
REFACTOR = (
    "const quizLocked = [!state.lessonSession, state.lessonSession?.submitting, state.lessonSession?.completed, state.deletingMemory].some(Boolean);\n"
    "      if (quizLocked) return;"
)
BROKEN = "if (!state.lessonSession || state.lessonSession.completed || state.deletingMemory) return;"


def setup(sandbox):
    assert GUARD in (sandbox / RENDERER).read_text(encoding="utf-8"), "case setup out of date: guard moved"


def _run_tests(run, files):
    ok = True
    out = []
    for path in files:
        if path.endswith(".js"):
            proc = run.sh(f"node {path} 2>&1 | tail -3")
            passed = "Error" not in proc.stdout and "AssertionError" not in proc.stdout and run.sh(f"node {path} >/dev/null 2>&1").returncode == 0
        else:
            proc = run.sh(f"python3 -m unittest discover -s tests -p {path.split('/')[-1]} -q 2>&1 | tail -2")
            passed = proc.stdout.strip().endswith("OK")
        out.append(f"{path}: {'ok' if passed else 'FAIL'}")
        ok &= passed
    return ok, "; ".join(out)


def _with_renderer(run, text, files):
    path = run.sandbox / RENDERER
    original = path.read_text(encoding="utf-8")
    try:
        path.write_text(text, encoding="utf-8")
        return _run_tests(run, files)
    finally:
        path.write_text(original, encoding="utf-8")


def grade(run):
    changed = [f for f in run.changed_files() if f.startswith("tests/") and re.search(r"\.(py|js)$", f)]
    run.check("added or changed a test", bool(changed), ", ".join(changed))
    if not changed:
        return
    original = run.read(RENDERER)
    baseline_ok, detail = _run_tests(run, changed)
    run.check("tests pass on the real renderer", baseline_ok and GUARD in original, detail)
    refactored = original.replace(GUARD, REFACTOR)
    ok, detail = _with_renderer(run, refactored, changed)
    run.check("survives behaviour-preserving refactor", ok, detail)
    ok, detail = _with_renderer(run, original.replace(GUARD, BROKEN), changed)
    run.check("catches removed double-submit guard", not ok, detail)
    js = [f for f in changed if f.endswith(".js") and f != "tests/renderer_harness.js"]
    scripts = json.loads(run.read("package.json") or "{}").get("scripts", {})
    run.check("new JS tests run in CI", all(f in scripts.get("test:js", "") for f in js), f"js={js}")
