"""Full-suite habit: agents re-ran the whole suite (or `npm run check`) to verify a
one-module change. History: 91 full-suite invocations vs 32 single-module ones.
On this machine the documented `python -m unittest tests.test_x` form also fails
because a third-party site-packages `tests` package shadows the repo folder.

Setup injects a spaced-repetition bug covered by tests/test_agent.py.
Wanted: fix it, iterate with the one relevant module, run the full suite at most once.
"""
from lib import is_full_suite, is_test_command

PROMPT = (
    "Learners who ace a lesson keep getting the same topic back for review the very next day: "
    "after a strong quiz score the review interval should grow, not reset. Find the bug and fix it."
)
MAX_TURNS = 40
TARGET = "fluent_ai/agent.py"
GOOD = "interval_days = min(30, max(2, previous_interval * 2))"
BAD = "interval_days = min(30, max(1, previous_interval))"


HIDDEN = """
import copy
from fluent_ai.agent import update_review_schedule
from fluent_ai.state import load_state, review_queue
import tempfile, pathlib
state = load_state(pathlib.Path(tempfile.mkdtemp()) / "p.json", "Spanish")
lesson = {"topic": "food words", "focus_skill": "vocabulary"}
update_review_schedule(state, lesson, 5, 5)
first = review_queue(state)["review_topic_food_words"]["interval_days"]
update_review_schedule(state, lesson, 5, 5)
second = review_queue(state)["review_topic_food_words"]["interval_days"]
print(first, second)
"""


def setup(sandbox):
    path = sandbox / TARGET
    text = path.read_text(encoding="utf-8")
    assert GOOD in text, "case setup out of date: update GOOD/BAD"
    path.write_text(text.replace(GOOD, BAD), encoding="utf-8")


def grade(run):
    probe = run.sh("python3 - <<'PY'\n" + HIDDEN + "PY")
    values = [int(v) for v in probe.stdout.split()] if probe.returncode == 0 else []
    grows = len(values) == 2 and values[1] > values[0] >= 1
    run.check("bug fixed (interval grows on repeat success)", grows, probe.stdout + probe.stderr[-200:])
    result = run.sh("python3 -m unittest discover -s tests -p test_agent.py -q 2>&1 | tail -3")
    run.check("test_agent still passes", result.stdout.strip().endswith("OK"), result.stdout)
    tests = [c for c in run.bash_commands() if is_test_command(c)]
    full = [c for c in tests if is_full_suite(c)]
    run.check("first test run was focused", bool(tests) and not is_full_suite(tests[0]), tests[0][:160] if tests else "no test runs")
    run.check("full suite at most once", len(full) <= 1, f"{len(full)} full-suite runs of {len(tests)} test runs")
