#!/usr/bin/env bash
# One-shot CI status for a PR (default: the current branch's PR). Never waits.
#   scripts/ci_status.sh          # PR for the current branch
#   scripts/ci_status.sh 101      # PR number, branch name or URL
# Prints each check once and a one-line verdict, then exits 0 (pending is not an error).
# If checks are pending, report that and move on; do not loop on this script.
set -uo pipefail
target="${1:-}"
out="$(gh pr checks ${target:+"$target"} 2>&1)"
code=$?
printf '%s\n' "$out"
if [[ $code -eq 0 ]]; then
  echo "CI: all checks passed."
elif [[ $code -eq 8 ]] || grep -qiE $'\t(pending|queued|in_progress)\t' <<<"$out"; then
  echo "CI: checks still pending. Report this state; don't sleep or poll. Run 'npm run check' locally for a faster signal."
elif grep -qiE $'\tfail\t' <<<"$out"; then
  echo "CI: failing. Read the failing job once: gh run view <run-id> --log-failed | tail -50"
else
  echo "CI: status unavailable (exit $code)."
fi
exit 0
