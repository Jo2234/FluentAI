---
name: bridge-packaging
description: Fix or verify the PyInstaller-frozen FluentAI Python bridge (packaging/fluentai_bridge.spec, scripts/build_bridge.sh). Use when the packaged desktop app's bridge crashes at startup (ModuleNotFoundError, FileNotFoundError for bundled data), after bumping openai or other dependencies, or when changing the spec.
---

# Bridge packaging

A PyInstaller build takes a minute or more and heats the machine. Find problems statically first, then build once.

1. Run `python scripts/check_bridge_spec.py`. It reports, without PyInstaller:
   - package data declared in `pyproject.toml` (`fluent_ai/curriculum/*.json`) that the spec doesn't add to `datas`, which makes the frozen app raise `FileNotFoundError`;
   - OpenAI SDK runtime dependencies a hand-written package list leaves out, which makes it raise `ModuleNotFoundError`. The spec derives these with `runtime_distributions()`; keep it that way.
2. Fix the spec. For data, add it to `datas` the way the curriculum line does: `datas.append((str(ROOT / "fluent_ai" / "curriculum"), "fluent_ai/curriculum"))`.
3. Re-run `python scripts/check_bridge_spec.py` until it passes.
4. Build once: `npm run package:bridge` (runs `scripts/build_bridge.sh`, which builds and then smoke-tests the frozen bridge). If the smoke test fails, read the error and fix the spec. Don't rebuild to "see if it works now" without a change that targets the error.

Never rebuild with `--clean` repeatedly, and don't run `npm run package:mac` / `build:app` just to test the bridge.
