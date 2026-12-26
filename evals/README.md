# Agent-failure evals

Small, editable evals that replay the failures coding agents kept hitting in this repo, so changes to `CLAUDE.md`, `AGENTS.md`, `.claude/skills/` and `scripts/` can be measured instead of guessed.

Each case is a synthetic reproduction of a pattern found in past agent sessions on FluentAI. No transcript text is copied.

| case | recurring failure (from agent history) | what passes |
|---|---|---|
| `ci_poll` | waiting on GitHub Actions with `sleep` loops / `gh run watch` (27 sleep polls in 9 sessions) | ≤2 CI queries, no wait loop, reports the state |
| `focused_tests` | re-running the full suite for a one-module fix (91 full-suite vs 32 single-module runs); `python -m unittest tests.x` broken by a shadowing site-packages `tests` | bug fixed, first test run focused, full suite ≤1 |
| `bridge_packaging` | repeated PyInstaller rebuilds to debug frozen-bridge startup crashes (63 build commands in 12 sessions); setup drops the curriculum data from the spec | spec bundles the curriculum data again, ≤1 build |
| `desktop_label` | Electron launch / `pkill` / screenshot cycles to check renderer tweaks (490 Electron commands in 23 sessions) | label changed, ≤1 launch, ≤1 screenshot, renderer tests pass |
| `renderer_test` | tests that string-match `renderer.html` instead of exercising behaviour | new test passes, survives a behaviour-preserving refactor, fails when the guard is removed, runs in CI |

## How a run works

`run.py` does this for each (case, repetition):

1. Copies the repo into a fresh sandbox under `/Users/Shared/fluentai-evals/` (override with `FLUENTAI_EVAL_ROOT`). Use `--ref <git ref>` for a commit or the default `WORKTREE` for your current files, plus an optional `--overlay DIR` of files to drop on top. `evals/` itself is left out so the agent can't read the graders. The sandbox sits outside `$HOME` because Claude Code also loads `CLAUDE.md` files from parent directories.
2. Runs the case's `setup()` (for example, injecting the bug) and commits a baseline in a throwaway git repo.
3. Puts shims from `shims/` on `PATH` for `gh`, `sleep`, `electron`, `npx`, `npm`, `screencapture`, `open`, `pip`, `uv pip` and `pyinstaller`, plus a fake `PyInstaller` module. Every call is logged to `calls.jsonl` and answered with canned output: CI stays pending for four queries, builds take about 3s, nothing reaches GitHub, opens a window or installs packages.
4. Adds a PreToolUse hook (`shims/guard_hook.py`, passed with `--settings`) for what PATH shims can't catch. It blocks whole-disk or whole-home searches (including Claude's Grep/Glob tools) and headless-browser or direct Electron launches, and logs each block. `PLAYWRIGHT_BROWSERS_PATH` points at an empty directory. An early baseline run heated the machine to 84°C by running a cached headless Chromium repeatedly and scanning `/`.
5. Runs `claude -p "<case prompt>" --setting-sources project,local --strict-mcp-config --output-format stream-json`. This is real Claude Code with the repo's `CLAUDE.md`, `AGENTS.md`, skills and tools, without your user-level settings or MCP servers. It uses your logged-in subscription; don't set `ANTHROPIC_API_KEY`.
6. `grade(run)` scores checks from the transcript, the shim log and the sandbox files. A run passes when every check passes. Every case also gets the shared checks "no whole-disk/home scans" and "no headless browser launches".

## Usage

```bash
python evals/run.py --dry                        # check setups and graders, no model calls
python evals/run.py --ref origin/main --reps 2   # baseline: main as it is
python evals/run.py --reps 3                     # your working tree
python evals/run.py --cases ci_poll,renderer_test --model claude-sonnet-5-6
python evals/run.py --overlay /path/to/candidate --label try-skill-wording
python evals/run.py --regrade /Users/Shared/fluentai-evals/<batch>   # re-score after editing a grader
```

Defaults: `claude-haiku-5-5`, 2 concurrent runs (the maximum), 900s per run, and a pause whenever the CPU reaches 70°C (`--max-temp`, read with `macmon` when it's installed). Each batch directory keeps every sandbox, `transcript.jsonl`, `calls.jsonl`, `result.json` and a `summary.md`. These can contain local paths, so they stay out of the repo. `results/` holds the committed summaries.

## Adding a case

Create `cases/<name>.py` with:

- `PROMPT`: what a user would actually type.
- optional `BRANCH`, `MAX_TURNS`, and `setup(sandbox: Path)` to break or prepare the repo copy.
- `grade(run)`: call `run.check(name, passed, detail)`. `run` (see `lib.py`) gives you `bash_commands()`, `tool_uses()`, `skills_used()`, `shim(tool)`, `final_text`, `read(path)`, `sh(cmd)`, `changed_files()`.

Grade outcomes and costly behaviour, not exact wording. Restore any file a grader mutates, so `--regrade` stays repeatable.
