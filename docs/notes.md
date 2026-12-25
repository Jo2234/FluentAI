# Project decisions and historical evidence

Current behavior is documented in [architecture](GAP_AND_DESIGN.md), [curriculum](CURRICULUM_DESIGN.md), [privacy](ONBOARDING_HOME_DESIGN.md), and [packaging](PACKAGING_DESIGN.md). Pending work lives in the [roadmap](FLUENTAI_LIMITLESS_IDEAL.md).

## Durable decisions

- The project began with a CLI demo and evolved into a shared Electron/browser tutor. The early deterministic user-facing fallback was removed on 2026-06-30; real lesson/conversation runs require OpenAI, while tests mock providers.
- The user selected the red Duolingo-inspired Demo Studio direction in May, followed by an aurora UI overhaul in July. Retain the original mockups and screenshots in `mockups/duolingo-inspired/` as design provenance; they are not all screenshots of today's UI.
- Per-language schema v2 replaced flat memory; lesson and conversation mistakes share review scheduling. Avoid reintroducing compatibility mirrors or overwriting one language during another's session.
- Keep demo learner data intact during development. Use temporary files/profiles for tests and paid API experiments.

## Historical validation, not a fresh acceptance claim

- July 2026 packaging acceptance was attempted with isolated user data and fake media. Host GUI capture/control failed, so full screenshot-based clean-account acceptance was incomplete. Bridge checks exercised onboarding, placement, home, lesson adaptation, checkpoint resume, and secret-safe state. Certificate verification and structured conversation mistake recording defects found in that run were fixed.
- The 2026-09-06 audit recorded 131 Python tests, 11 renderer VM scenarios, JS checks, Ruff, and mocked smoke passing. A wheel installed outside the checkout loaded all three curricula and passed transactional status smoke. No paid API calls were used for that audit. Physical camera and packaged-window lifecycle acceptance remained manual.
- The September audit added transactional writes, reset generations, complete managed-memory deletion, duplicate-submission protection, retryable call finalization, and camera inference filtering. Tests and code are the current authority; old test counts are historical snapshots.

## Cleanup validation (2026-09-10)

- After retiring the Tk launcher and condensing these documents, `npm run check` passed 133 Python tests without skips, 11 renderer scenarios, JS syntax/redaction checks, and mocked smoke. Ruff and relative documentation links passed.
- The PyInstaller bridge passed its outside-checkout status/missing-key/SDK-import smokes. Electron packaging succeeded using the installed lockfile-matching Electron distribution; ad-hoc signing and strict deep signature verification passed. The host required Command Line Tools via a per-command `DEVELOPER_DIR` because its selected Xcode loader was broken. The default Electron download was blocked by sandbox DNS; no source/build-config workaround was committed.
- No paid API calls or physical-camera/clean-account GUI acceptance were performed.

## Local web request security (2026-10-04)

- Decision: the browser server is loopback-only. It validates Host/Origin/fetch metadata and requires a per-launch token for every API request, plus strict JSON bodies. This closes foreign-page `text/plain` POSTs to delete-all, provider, and other bridge routes, and DNS rebinding. Contract and migration: [architecture](GAP_AND_DESIGN.md#local-web-security).
- Validation: socket-level tests cover every bridge command and the legacy lesson/conversation routes. They exercise foreign/null/cross-port/wrong-scheme Origin, cross-site fetch metadata, missing/wrong/stale/duplicate tokens, rebinding/invalid/duplicate Host, unsupported media types, bad/oversize/5,000-digit/superscript lengths, chunked bodies, malformed/non-object/NaN/deep JSON, and OPTIONS/PUT/DELETE/PATCH. Spies show rejected requests never reach state, providers, or dispatch, and files stay byte-identical. Unauthenticated malformed lengths keep their 403/421 status.
- Authorized browser-shaped and originless requests persist disposable state. VM tests check that both the shared and fallback browser renderers send the token, and that Electron IPC makes no HTTP calls. 145 Python tests, JS checks, Ruff, and mocked smoke passed.
- Limits: no real-browser, Electron window, camera, or paid-provider run was part of this validation. Intentional breaks are non-loopback `--host`, tokenless scripts, empty or non-object POST bodies, and plain `ThreadingHTTPServer` embedding.

## Provenance

The full construction log and original five design proposals remain available in [the pre-cleanup Git snapshot](https://github.com/Jo2234/FluentAI/tree/d923a6a49243ed19cbad3c3470e165157f2c34b0). In that snapshot, `notes.md` records dated work and validation, and `docs/` contains the original north-star, schema, onboarding, curriculum, and packaging proposals. Their work-package assignments, future-tense descriptions, and old source line numbers are historical, not current implementation instructions. Git history retains authorship and the evolution of those decisions.

## Portfolio recording (2026-09-11)

Added a current-app screenshot and 83-second workflow recording using a labelled mock-provider harness and temporary learner data. Real bridge/UI checks verify quiz XP, review scheduling, and persistence after reload. The recording is not evidence of live model, voice, camera, or signed-app quality. Python/JS regressions and Ruff passed; see [demo reproduction and provenance](DEMO.md).

The same recording gained explanatory synthetic narration and captions on 2026-09-13. Video packets and timing remain unchanged; AAC audio, ten cue windows, and source/output hashes were verified. This is a media edit, not acceptance of the app's Realtime voice feature.

## Live API recording (2026-09-13)

Replaced the portfolio video and screenshot with a continuous real-provider capture: five completed GPT-5.5 Responses calls, generated lesson, specific quiz/tutor feedback, and persistence of 55 XP plus three reviews. Used a disposable A1 profile, with no existing private learner data. Nine explanatory narration cues accompany the 93-second video. Validation passed 133 Python tests and 11 JavaScript renderer scenarios; microphone, camera, and Realtime voice were outside this recording's scope. See [capture provenance](DEMO.md).

## Persistent light bridge (2026-12-25)

- Decision: Electron keeps one `desktop_bridge serve` child for nine light, local-only commands. Model/network, placement, onboarding submit, and destructive memory commands stay on spawn per call. Failures fall back to spawning. Contract: [architecture](GAP_AND_DESIGN.md#runtime).
- Measured on Apple silicon, dev mode (`python -m`), median of 15 served calls vs 3 spawns, through the real Node client. With the demo-size state: 0.4–3.6 ms served vs 42–44 ms spawned, 12–93x. With a fake key, provider-status commands take 1.8–4.0 ms vs 238–243 ms, 60–136x; the SDK import (about 190 ms) is paid once, while the window loads. Served and spawned responses were byte-identical for all nine commands.
- Hidden-window Electron launch to home data, 3 runs each with a fake key: 1.03 s with `FLUENTAI_PERSISTENT_BRIDGE=0`, 0.42 s with the server. Each IPC call took 241–264 ms before; after, onboarding/status/home took 139 ms (first request), 2 ms, and 5 ms.
- Large synthetic states: at 2.3 MB, 7–25 ms vs 50–69 ms (3–7x). At 21.6 MB, 58–182 ms vs 100–234 ms, saving about 45 ms of process start per call. Server RSS: 26 MB idle, 61 MB after the SDK import, 49 MB after 2.3 MB calls, 184 MB plateau after 21.6 MB calls. That memory is retained until restart.
- Failure modes: a SIGKILL between calls restarted the server on the next call (182 ms on the 21.6 MB state). A SIGKILL mid-request fell back to spawning (197 ms). A SIGSTOPped server timed out after 10 s, was killed, and the call succeeded by spawn. The third failure disabled the server. No orphan servers remained after `app.quit()` or `app.exit()`.
- Concurrency: a spawned `lesson_submit` racing served `home_summary` reads gave only old or new XP, never torn. Reads waited on the shared lock (max 87 ms on 2.3 MB). 20 served reads interleaved with 5 spawned checkpoint writes all succeeded.
- Validation: 154 Python tests (9 new serve-mode tests), JS checks including new bridge-client fallback tests, Ruff, and mocked smoke passed.
- Limits: the frozen PyInstaller server was not rebuilt or timed here; the build script now smoke-tests it. No packaged-window or paid-provider run.
