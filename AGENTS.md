# FluentAI Agent Instructions

## Product Goal
Build an agentic language learning app with two first-class modes.

Lesson Mode:
- Knows the learner's current level from local files.
- Generates personalized lessons and quizzes on its own.
- Evaluates answers, updates progress, and adapts future lessons.
- Can run visibly for a 5-10 minute judging demo.

Conversation Mode:
- Feels like a FaceTime-style language tutor session, with video optional.
- The AI initiates the conversation and steers it according to the learner's judged ability.
- Beginner learners get simple target-language conversation about names, weather, food, likes, and visible objects.
- Advanced learners get richer topics such as politics, environment, culture, work, and debate.
- When video is on, camera/image context can guide the conversation, such as identifying an apple in Spanish.
- Conversation results update `data/progress.json` so future lessons and conversations adapt.

## Goal Mode Orchestration
- Treat Goal mode as a persistent completion contract: state the outcome, evidence of success, constraints, and stopping conditions before long-running work.
- Follow the Codex Goals pattern from https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex: keep the objective visible, verify progress from artifacts or tests, and choose the next useful action from evidence.
- Keep `docs/plan.md` as the current plan and `docs/notes.md` as a concise record of durable decisions and dated validation evidence. Current architecture, privacy, curriculum, packaging, limitations, and roadmap are linked from `docs/plan.md`; update those documents when behavior changes.
- Record meaningful validation results and unresolved acceptance limits in `docs/notes.md`; avoid accumulating task-by-task construction logs or completed roadmap items.
- If another user or agent modifies `docs/plan.md` midway, stay calm, reread it, adapt Goal mode to the updated plan, and continue from the newest valid intent instead of fighting the change.
- Keep all project documents concise. Prefer short bullets with concrete facts over long narrative.

## Agent Workflow
Recurring agent failures in this repo, measured by `evals/` (see `evals/README.md`):
- **Tests:** iterate with `python scripts/run_tests.py <module>` (e.g. `agent`, `state_v2`, `renderer_sessions`); most modules finish in under 0.5s. Run the full suite (`python scripts/run_tests.py --all` or `npm run check`) at most once, right before you finish. Prefer the script to `python -m unittest tests.test_x`, which fails on machines where a site-packages `tests` package shadows `tests/`.
- **CI:** after pushing, run `scripts/ci_status.sh [PR]` once and report what it says. If checks are pending, say so and stop. Never wait on CI with `sleep`, `gh run watch`, `--watch` or repeated status queries.
- **Bridge packaging:** after changing `packaging/fluentai_bridge.spec` or the openai version, run `python scripts/check_bridge_spec.py` (about 1s, no PyInstaller). It reports package data (`fluent_ai/curriculum`) or OpenAI runtime dependencies the frozen bridge would be missing. Build (`npm run package:bridge`) at most once, after the check passes.
- **Desktop UI:** confirm renderer changes with the markup plus `python scripts/run_tests.py renderer_sessions renderer_ui`. Those tests load the shipped `renderer.html`, so that is the confirmation. Don't launch Electron or take screenshots for copy/label/style changes. Launch only when the user asks for a screenshot or a visual judgement: once, one screenshot, no retries, no `pkill`/relaunch cycles, no headless-Chrome workarounds.
- **Renderer tests:** test behaviour, not source text. Drive the real renderer functions through `tests/renderer_harness.js` in a `tests/test_renderer_*.js` file, add the file to `test:js` in `package.json`, and don't add `assertIn` checks against `renderer.html` text.

## Engineering Defaults
- Prefer small, runnable slices over speculative architecture.
- Store learner state locally under `data/`.
- Keep generated lesson, quiz, evaluation, and adaptation logic easy to inspect for demos.
- Keep Conversation Mode and Lesson Mode API-key-first for real app usage; use mocked OpenAI providers in tests rather than deterministic user-facing fallbacks.
- Make agent decisions visible in console logs so judges can see memory loading, topic choice, video-context handling, feedback, and adaptation.
- Add tests or smoke checks for behavior that changes learner state.

## Fast Tool Calls
- Set up a fresh worktree with `uv venv .venv && uv pip install -e '.[dev]'` (about 0.5s with a warm cache); `python -m pip install -e '.[dev]'` in a new venv took about 24s.
- While iterating, run only the affected module, e.g. `python scripts/run_tests.py state_v2` (most modules take 0.1-0.4s). Don't use `python -m unittest tests.test_state_v2`: it fails where a site-packages `tests` package shadows `tests/`. `web` is the slow module; run it when web, bridge, or renderer serving changes.
- Before pushing, run `npm run check` once: it runs the same steps as CI (Ruff, JS checks, Python tests, smoke demo) in about 11s. It needs no `node_modules`.
- After pushing, check CI once with `scripts/ci_status.sh`. Don't wait on CI with `sleep` loops or `gh run watch`: those took 22s per call and about 12 minutes in total in past sessions, longer than running the local checks.
