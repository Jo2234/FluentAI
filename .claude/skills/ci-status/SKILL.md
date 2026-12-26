---
name: ci-status
description: Check GitHub Actions CI for a FluentAI pull request or branch exactly once and report the result. Use when asked to make sure CI passes, check PR checks, or see whether CI is green after a push.
---

# Check CI once

1. If you changed code and haven't verified it locally, run `npm run check` once (it runs the CI steps locally in about 11s).
2. Run `scripts/ci_status.sh <PR number or branch>` **once**. It calls `gh pr checks` a single time and prints a verdict.
3. Report what it printed:
   - **passed**: say CI is green and list the checks.
   - **pending**: say which checks are still running and that you didn't wait. Mention the local `npm run check` result if you have one. Stop here.
   - **failing**: read the failing job once (`gh run view <run-id> --log-failed | tail -50`), then fix it or report it.

Do not wait for CI: no `sleep`, no `gh run watch`, no `--watch`, no loops, no re-running the status script to see whether it changed. Each poll costs tool calls and minutes, and CI here takes longer than the local check.
