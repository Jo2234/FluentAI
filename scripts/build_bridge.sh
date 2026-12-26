#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$ROOT_DIR/.venv/bin/python"
SPEC="$ROOT_DIR/packaging/fluentai_bridge.spec"
DIST_DIR="$ROOT_DIR/dist-py"
BRIDGE="$DIST_DIR/fluentai-bridge/fluentai-bridge"

if [[ ! -x "$PYTHON" ]]; then
  echo "Missing repo virtualenv Python at $PYTHON" >&2
  echo "Create .venv before packaging the bridge." >&2
  exit 1
fi

if ! "$PYTHON" -c "import PyInstaller" >/dev/null 2>&1; then
  "$PYTHON" -m pip install pyinstaller
fi

"$PYTHON" -m PyInstaller "$SPEC" --noconfirm --clean --distpath "$DIST_DIR" --workpath "$ROOT_DIR/build"

if [[ ! -x "$BRIDGE" ]]; then
  echo "Expected bridge artifact was not created at $BRIDGE" >&2
  exit 1
fi

SMOKE_ROOT="$(mktemp -d)"
trap 'rm -rf "$SMOKE_ROOT"' EXIT
SMOKE_CWD="$SMOKE_ROOT/outside-repo"
STATE_DIR="$SMOKE_ROOT/state"
mkdir -p "$SMOKE_CWD" "$STATE_DIR"

PAYLOAD="{\"state_path\":\"$STATE_DIR/progress.json\"}"

run_status_smoke() {
  local label="$1"
  local output_file="$SMOKE_ROOT/$label.json"

  if [[ "$label" == "missing-key" ]]; then
    (
      cd "$SMOKE_CWD"
      printf '%s\n' "$PAYLOAD" | env -u PYTHONPATH -u PYTHONHOME OPENAI_API_KEY= "$BRIDGE" status >"$output_file"
    )
  elif [[ "$label" == "sdk-import" ]]; then
    (
      cd "$SMOKE_CWD"
      printf '%s\n' "$PAYLOAD" | env -u PYTHONPATH -u PYTHONHOME OPENAI_API_KEY=dummy "$BRIDGE" status >"$output_file"
    )
  else
    (
      cd "$SMOKE_CWD"
      printf '%s\n' "$PAYLOAD" | env -u PYTHONPATH -u PYTHONHOME -u OPENAI_API_KEY "$BRIDGE" status >"$output_file"
    )
  fi

  "$PYTHON" - "$output_file" "$label" <<'PY'
import json
import sys
from pathlib import Path

output_path = Path(sys.argv[1])
label = sys.argv[2]
data = json.loads(output_path.read_text(encoding="utf-8"))
profile = data.get("profile")
if data.get("ok") is not True:
    raise SystemExit(f"{label} smoke failed: ok was not true")
if not isinstance(profile, dict):
    raise SystemExit(f"{label} smoke failed: profile is missing")
status = profile.get("openai_status")
if not isinstance(status, str) or not status:
    raise SystemExit(f"{label} smoke failed: profile.openai_status is missing")
if label == "missing-key" and "OPENAI_API_KEY is not set" not in status:
    raise SystemExit(f"{label} smoke failed: missing-key status was not reported")
if label == "sdk-import" and "OpenAI enabled:" not in status:
    raise SystemExit(f"{label} smoke failed: OpenAI SDK did not initialize")
print(json.dumps({"label": label, "ok": data["ok"], "openai_status": status}, ensure_ascii=True))
PY
}

run_serve_smoke() {
  local output_file="$SMOKE_ROOT/serve.jsonl"
  local state="$STATE_DIR/progress.json"
  (
    cd "$SMOKE_CWD"
    printf '%s\n' \
      "{\"id\":1,\"command\":\"status\",\"payload\":{\"state_path\":\"$state\"},\"env\":{\"OPENAI_API_KEY\":null}}" \
      "{\"id\":2,\"command\":\"status\",\"payload\":{\"state_path\":\"$state\"},\"env\":{\"OPENAI_API_KEY\":\"dummy\"}}" \
      "{\"id\":3,\"command\":\"status\",\"payload\":{\"state_path\":\"$state\"},\"env\":{\"OPENAI_API_KEY\":null}}" \
      | env -u PYTHONPATH -u PYTHONHOME -u OPENAI_API_KEY "$BRIDGE" serve >"$output_file"
  )

  "$PYTHON" - "$output_file" <<'PY'
import json
import sys
from pathlib import Path

lines = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()]
statuses = [line["result"]["profile"]["openai_status"] for line in lines]
if [line["id"] for line in lines] != [1, 2, 3]:
    raise SystemExit("serve smoke failed: expected three ordered responses")
if "is not set" not in statuses[0] or "OpenAI enabled:" not in statuses[1] or "is not set" not in statuses[2]:
    raise SystemExit(f"serve smoke failed: per-request key was not applied and restored: {statuses}")
print(json.dumps({"label": "serve", "ok": True, "openai_status": statuses}, ensure_ascii=True))
PY
}

run_model_serve_smoke() {
  local output_file="$SMOKE_ROOT/serve-model.jsonl"
  local state="$STATE_DIR/progress.json"
  (
    cd "$SMOKE_CWD"
    printf '%s\n' \
      "{\"id\":1,\"command\":\"status\",\"payload\":{\"state_path\":\"$state\"},\"env\":{\"OPENAI_API_KEY\":null}}" \
      "{\"id\":2,\"command\":\"lesson_start\",\"payload\":{\"state_path\":\"$state\",\"language\":\"Spanish\"},\"env\":{\"OPENAI_API_KEY\":null}}" \
      | env -u PYTHONPATH -u PYTHONHOME -u OPENAI_API_KEY "$BRIDGE" serve-model >"$output_file"
  )

  "$PYTHON" - "$output_file" <<'PY'
import json
import sys
from pathlib import Path

lines = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()]
if [line["id"] for line in lines] != [1, 2] or "not served" not in lines[0].get("error", ""):
    raise SystemExit("serve-model smoke failed: light command was not refused")
if "OPENAI_API_KEY" not in lines[1]["result"].get("error", ""):
    raise SystemExit("serve-model smoke failed: lesson_start did not run")
print(json.dumps({"label": "serve-model", "ok": True}, ensure_ascii=True))
PY
}

run_status_smoke "self-contained"
run_status_smoke "missing-key"
run_status_smoke "sdk-import"
(cd "$SMOKE_CWD" && env -u PYTHONPATH -u PYTHONHOME "$BRIDGE" --check-openai-sdk)
run_serve_smoke
run_model_serve_smoke

du -sh "$DIST_DIR/fluentai-bridge"
