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

# Fingerprint everything that ends up inside the frozen bridge: the Python
# package, the packaging spec/entry point, project metadata, the interpreter and
# every installed distribution version. If it matches the last successful build,
# reuse the existing bridge instead of re-running PyInstaller (~8-10s).
# Set FLUENTAI_BRIDGE_REBUILD=1 to force a clean rebuild.
STAMP="$DIST_DIR/.bridge-inputs.sha256"
INPUTS_HASH="$("$PYTHON" - "$ROOT_DIR" <<'PY'
import hashlib
import importlib.metadata
import sys
from pathlib import Path

root = Path(sys.argv[1])
digest = hashlib.sha256()
paths = [root / "pyproject.toml"]
for folder in ("fluent_ai", "packaging"):
    paths.extend(p for p in (root / folder).rglob("*") if p.is_file() and "__pycache__" not in p.parts)
for path in sorted(paths):
    digest.update(path.relative_to(root).as_posix().encode())
    digest.update(b"\0")
    digest.update(path.read_bytes())
    digest.update(b"\0")
digest.update(sys.version.encode())
dists = sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions())
digest.update("\n".join(dists).encode())
print(digest.hexdigest())
PY
)"

if [[ "${FLUENTAI_BRIDGE_REBUILD:-}" != "1" && -x "$BRIDGE" && -f "$STAMP" && "$(cat "$STAMP")" == "$INPUTS_HASH" ]]; then
  echo "Bridge inputs unchanged; reusing $BRIDGE (FLUENTAI_BRIDGE_REBUILD=1 forces a rebuild)."
else
  rm -f "$STAMP"
  "$PYTHON" -m PyInstaller "$SPEC" --noconfirm --clean --distpath "$DIST_DIR" --workpath "$ROOT_DIR/build"
fi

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

run_status_smoke "self-contained"
run_status_smoke "missing-key"
run_status_smoke "sdk-import"

# Only record the fingerprint once the freshly built (or reused) bridge passed its smokes.
printf '%s\n' "$INPUTS_HASH" >"$STAMP"

du -sh "$DIST_DIR/fluentai-bridge"
