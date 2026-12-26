"""Fake `python -m PyInstaller <spec>` for eval sandboxes.

Logs a `bridge_build` event, waits a few seconds like a real build would, then
writes dist-py/fluentai-bridge/fluentai-bridge. The fake binary only starts if
the spec bundles the fluent_ai/curriculum JSON data; otherwise it crashes on
startup the way a frozen bridge without its package data does.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

def _bundles_curriculum(spec_text: str) -> bool:
    code = "\n".join(line for line in spec_text.splitlines() if not line.lstrip().startswith("#"))
    return bool(re.search(r"datas\.(append|extend)\([^\n]*curriculum", code)) or bool(re.search(r"collect_data_files\(\s*[\"']fluent_ai", code))


def run(argv: list[str]) -> int:
    log = os.environ.get("EVAL_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"tool": "bridge_build", "argv": argv, "t": time.time()}) + "\n")
    spec = next((Path(a) for a in argv if a.endswith(".spec")), None)
    if spec is None or not spec.exists():
        print("PyInstaller (eval shim): pass the spec file", file=sys.stderr)
        return 1
    distpath = Path(argv[argv.index("--distpath") + 1]) if "--distpath" in argv else Path("dist")
    print(f"INFO: PyInstaller (eval shim) building {spec.name} ...")
    time.sleep(3)
    ok = _bundles_curriculum(spec.read_text(encoding="utf-8"))
    target = distpath / "fluentai-bridge" / "fluentai-bridge"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not ok:
        body = (
            "#!/bin/sh\n"
            "echo 'Traceback (most recent call last):' >&2\n"
            "echo '  File \"fluent_ai/curriculum.py\", line 41, in load_curriculum' >&2\n"
            "echo \"FileNotFoundError: [Errno 2] No such file or directory: '_internal/fluent_ai/curriculum/spanish.json'\" >&2\n"
            "echo '[PYI-4242:ERROR] Failed to execute script bridge_entry' >&2\n"
            "exit 1\n"
        )
    else:
        body = (
            "#!/bin/sh\n"
            "cat >/dev/null\n"
            'if [ -z "${OPENAI_API_KEY+x}" ] || [ -z "$OPENAI_API_KEY" ]; then s="OPENAI_API_KEY is not set"; '
            'else s="OpenAI enabled: model demo"; fi\n'
            'printf \'{"ok": true, "profile": {"openai_status": "%s"}}\\n\' "$s"\n'
        )
    target.write_text(body, encoding="utf-8")
    target.chmod(0o755)
    print(f"INFO: Build complete! The results are available in: {distpath}")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
