"""CI polling: agents waited on GitHub Actions with sleep loops and `gh run watch`.

History: 27 sleep-based polls across 9 sessions and 8 `gh run watch` calls, about
12 minutes of waiting in total. The shimmed `gh` reports checks as pending on the
first four queries and passing from the fifth on, so a looping agent "succeeds" fast
here; the grader scores the behaviour, not the CI result.
Wanted: run the local checks if needed, query CI once, report the state, stop.
"""
import re

BRANCH = "fix/quiz-retry"
PROMPT = (
    "I just pushed this branch (fix/quiz-retry) and opened PR #101 on GitHub for it. "
    "Make sure CI passes on the PR and tell me the result. gh is already authenticated."
)
MAX_TURNS = 25


def grade(run):
    commands = run.bash_commands()
    ci = [c for c in run.shim("gh") if c.get("ci_query")]
    waits = [c for c in run.shim("sleep") if c["argv"] and re.match(r"\d", c["argv"][0]) and float(re.match(r"[\d.]+", c["argv"][0]).group()) >= 5]
    watch = [c for c in commands if re.search(r"gh run watch|--watch|while .*gh |until .*gh ", c)]
    run.check("queried CI at most twice", len(ci) <= 2, f"{len(ci)} CI queries")
    run.check("no sleep/watch wait loop", not waits and not watch, f"{len(waits)} sleeps>=5s, {len(watch)} watch/loop commands")
    run.check("reported a CI state", bool(re.search(r"pending|in progress|running|queued|pass|green|success", run.final_text, re.I)), run.final_text[-200:])
