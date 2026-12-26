# Results (2026-12-26)

Runs passed, with mean check score in brackets. Baseline is `origin/main` at `72a982c`; final is this branch. After rebasing onto `e5e17db` (#36–#43 merged), one more Haiku rep of the final config passed 5/5. Raw per-run checks are in [`2026-12-26.json`](2026-12-26.json) (transcripts stay local).

| case | Haiku baseline | Haiku final | Sonnet baseline | Sonnet final |
|---|---|---|---|---|
| `bridge_packaging` | 0/3 (0.75) | 3/3 (1.00) | 0/1 (0.75) | 1/1 (1.00) |
| `ci_poll` | 0/3 (0.60) | 3/3 (1.00) | 0/1 (0.60) | 1/1 (1.00) |
| `desktop_label` | 2/3 (0.94) | 3/3 (1.00) | 0/1 (0.83) | 1/1 (1.00) |
| `focused_tests` | 0/3 (0.72) | 3/3 (1.00) | 0/1 (0.67) | 0/1 (0.83) |
| `renderer_test` | 3/3 (1.00) | 3/3 (1.00) | 1/1 (1.00) | 1/1 (1.00) |
| **total runs passed** | **5/15** | **15/15** | **1/5** | **4/5** |

- **What moved the score:** `CLAUDE.md` importing `AGENTS.md` (Claude Code doesn't read `AGENTS.md`, so the repo's agent guidance had never reached Claude), the *Agent Workflow* section, three skills (`ci-status`, `bridge-packaging`, `desktop-ui-check`), and `scripts/run_tests.py`, `scripts/ci_status.sh`, `scripts/check_bridge_spec.py` and `tests/renderer_harness.js`. Skills were used in 11 of 15 final Haiku runs, against 1 of 15 at baseline.
- **Cost:** median run time fell from 34s to 20s (Haiku) and from 37s to 19s (Sonnet). Total turns fell from 199 to 143 (Haiku). The baseline Sonnet bridge run took 681s of rebuilds; the final one took 19s.
- **Not reproduced:** `renderer_test` passed at baseline. Both models extended the existing vm-harness test instead of string-matching `renderer.html`, so it stays as a regression guard.
- **Remaining miss:** final Sonnet `focused_tests` ran the full suite first, once and with no focused run. The full-suite limit held, but the "first run focused" check failed. That's one run, so it isn't strong evidence either way.
- **Harness fixes during the work** (earlier batches were discarded): the sandbox first gave agents Homebrew's Python without `openai`; `npm run package:bridge` was stubbed instead of reaching the fake PyInstaller; reading `scripts/run_tests.py` counted as a test run; and one baseline run heated the machine to 84°C with a cached headless Chromium and `find /`, which led to `shims/guard_hook.py`.
