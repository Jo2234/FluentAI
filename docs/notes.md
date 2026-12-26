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

## Test purge (2026-12-25)

- Baseline at `28c77e2`: 10 of 10 sequential local runs green, no flakes (145 Python tests, median 10.15s; JS 0.17s). CI: 36 runs in 90 days, 0 failures. The only CI failure on record (2026-09-06, a missing `certifi` dependency) was real.
- Removed 15 tests: renderer source-string checks, a hand-copied `spanish.json` snapshot, a web test that repeated the token-bootstrap test, and a test of a one-line forwarder. Learner-state tests and every test an open PR touches stayed. After: 130 tests, median 9.65s, 10 of 10 green.
- About 7s of the remaining time is the 0.5s web-server teardown poll that open PR #8 fixes.

## Storage read/write cost (2026-12-25)

- Decision: `_write_state` writes compact JSON (`indent=2` forced the pure-Python encoder: 26 ms vs 5 ms at 2.3 MB, and compact files are 32-34% smaller). `load_state` caches one parsed snapshot per process, keyed by exact file bytes plus language, and hands out `marshal` copies (about 2.7x cheaper than `json.loads` plus migration). Locks, atomic write+fsync, revision/generation checks, and corrupt-state recovery are unchanged. `due_review_items` builds the lesson bank once per call instead of once per review item.
- Validation: real `python -m fluent_ai.desktop_bridge` spawns with a fake provider, best of 3. `lesson_submit` wall time: 84 to 71 ms at 432 KB, 143 to 99 ms at 2.3 MB, 316 to 185 ms at 8.8 MB, 703 to 394 ms at 21.6 MB. CPU time matched wall within 5 ms. Parses per `lesson_submit` dropped from 6 to 2, with 1 fsync. In-process, at 2.3 MB: `lesson_submit` 84 to 39 ms, `home_summary` 25 to 11 ms, `conversation_reply` 59 to 24 ms. About 45 ms of every spawn is Python start-up and imports, which this change does not touch. Tests cover compact round trips, legacy indented input, independent copies, same-size in-place rewrites with mtime restored, writes from another process, corruption after a cached load, and parse counts.
- Limits: no packaged-app or slow-device run. In a long-lived process the cache holds the raw bytes plus one marshal snapshot of the latest state file.

## Network deadline (2026-12-25)

- Decision: SDK calls use a 30s read / 10s connect timeout and no SDK retries; the provider retries 408/409/429/5xx and non-timeout connection errors (budget 2, as the SDK did) but never timeouts. A timeout or exhausted connection retries opens a per-provider circuit for 60s, so later model calls in the same bridge command or web request skip straight to existing fallbacks and log `[Network Agent]`. Providers are per command/request, so one blip does not disable later requests.
- Validation (fake key, local fake servers, timeouts scaled 1/30, HTTP attempts counted): `conversation_reply` on an endpoint that accepts but never answers fell from 9 attempts (~274s at real timeouts) to 1 (~30s); connect blackhole (10.255.255.1) from ~274s to ~10s; refused from 4.3s to 1.5s; `lesson_start` hang from ~91s to ~30s. Slow-but-alive (27s) and healthy servers kept identical call counts and replies. 154 Python tests, Ruff, and mocked smoke passed.
- Limits: a single transient timeout is no longer retried (fallback after ~30s instead of another 30s wait). Electron `runBridge` still has no outer deadline.

## Provenance

The full construction log and original five design proposals remain available in [the pre-cleanup Git snapshot](https://github.com/Jo2234/FluentAI/tree/d923a6a49243ed19cbad3c3470e165157f2c34b0). In that snapshot, `notes.md` records dated work and validation, and `docs/` contains the original north-star, schema, onboarding, curriculum, and packaging proposals. Their work-package assignments, future-tense descriptions, and old source line numbers are historical, not current implementation instructions. Git history retains authorship and the evolution of those decisions.

## Portfolio recording (2026-09-11)

Added a current-app screenshot and 83-second workflow recording using a labelled mock-provider harness and temporary learner data. Real bridge/UI checks verify quiz XP, review scheduling, and persistence after reload. The recording is not evidence of live model, voice, camera, or signed-app quality. Python/JS regressions and Ruff passed; see [demo reproduction and provenance](DEMO.md).

The same recording gained explanatory synthetic narration and captions on 2026-09-13. Video packets and timing remain unchanged; AAC audio, ten cue windows, and source/output hashes were verified. This is a media edit, not acceptance of the app's Realtime voice feature.

## Live API recording (2026-09-13)

Replaced the portfolio video and screenshot with a continuous real-provider capture: five completed GPT-5.5 Responses calls, generated lesson, specific quiz/tutor feedback, and persistence of 55 XP plus three reviews. Used a disposable A1 profile, with no existing private learner data. Nine explanatory narration cues accompany the 93-second video. Validation passed 133 Python tests and 11 JavaScript renderer scenarios; microphone, camera, and Realtime voice were outside this recording's scope. See [capture provenance](DEMO.md).

## Bridge build with openai 3.x (2026-12-25)

The spec's hardcoded dependency list failed on openai 3.76 (`PackageNotFoundError: distro`; 3.x uses httpx2 and drops distro/tqdm). It now walks installed metadata from `openai` and `certifi`. Validated: `scripts/build_bridge.sh` passes all three smokes with openai 3.76.1 (24 s, 35 MB); with openai 1.109 the new and old specs both give a 32 MB bridge in ~8 s.

## Bridge status cost (2026-12-25)

`OpenAIProvider.status()` now checks the SDK is installed instead of importing it and building a client. With a key set, `status`, `home_summary` and `vision_analyze_frame` spawns fell from ~240 ms to ~45 ms CPU and from ~59 MB to ~26 MB peak RSS (median of 10, mocked/no network). Model calls still import the SDK lazily; the bridge build smoke runs `--check-openai-sdk` to prove the bundle imports it.

## Phrase replay cache (2026-12-25)

- Renderer keeps successful `phrase_audio` data URLs in a 40-entry LRU keyed by language, memory generation and normalized phrase; failures are never cached; language switch, language reset and delete-all clear it. Each replay previously spawned the bridge (~240 ms on a disk-cache hit) and returned ~40 KB of base64.
- Hidden-Electron harness with a fake bridge (240 ms simulated delay, 40 KB payload), 10 clicks on one phrase: click→`play()` replay median 242.5 ms → 0.1 ms; bridge calls 10 → 1. Not measured: real IPC/spawn and audio decode. Renderer test covers second play skipping IPC, different phrase calling it, LRU bound and delete-all clearing.

## Incremental agent logs (2026-12-25)

- `appendLogs` now appends one text node per line and keeps the newest 500 lines, instead of rewriting the whole log `textContent` on every call. Order, placeholder replacement and autoscroll are unchanged; nothing else reads the log element.
- Hidden-Electron benchmark running the real function from each `renderer.html`, 1500 calls × 4 lines: per-call cost at 6000 lines 17.2 ms → 0.2 ms; total 13.4 s → 0.47 s; retained text 504K → 42K chars. Renderer test covers order, cap, autoscroll and clearing.

## Memory inspector rendering (2026-12-25)

- Decision: inspector tables slice skills, topic mastery, mistakes, and the review queue to the 10 displayed rows before formatting. Same order and rows; the bridge payload and "Show JSON" stay complete.
- Evidence (Electron, synthetic states): first render 7 → 6 ms (432 KB state), 21 → 5 ms (8.8 MB, 1,000 mistakes), 54 → 6 ms (21 MB, 3,000 mistakes); re-render 58 → 10 ms at 21 MB. JS scenario checks identical rows, 10 date-format calls instead of 25, and a full JSON view. 145 Python tests, JS checks, Ruff, and mocked smoke passed.

## Video-call compositing (2026-12-25)

- Decision: while a live camera track is shown, `body.video-call-live` turns off `backdrop-filter` on panes/header/log panel and the video overlay; the overlay fill goes from 0.68 to 0.84 alpha. Non-video screens keep the blur.
- Evidence (Electron, synthetic camera, 15 s samples, 2 runs each): GPU process 13.5/13.8% → 6.1/5.9% of a core; renderer 2.7/2.9% → 2.8/2.7%; idle home unchanged (~0%). JS scenario asserts the class toggles on video, stop, and audio-only. 145 Python tests, JS checks, Ruff, and mocked smoke passed.

## Normalization and lesson-bank hot path (2026-12-25)

- Decision: `_normalize_language_state` first runs a content-only check and skips the deep-copying rebuild when it would change nothing. No marker is stored, so loads, replaced language dicts, and mid-command edits still get repaired; legacy `last_video_object` memories always take the full path. Curriculum hot paths use `lesson_topics()` (frozenset for membership) and `lesson_topic()` (one-entry deep copy). `lesson_bank()` still returns a full independent copy.
- Validation (in-process, mocked provider, best of 7, 432 KB / 2.3 MB states): lesson_start 15.8→2.9 / 26.9→13.4 ms, lesson_submit 28.0→13.3 / 85.8→69.4 ms, conversation_start 8.3→1.4 / 13.7→6.4 ms, conversation_reply 19.9→9.2 / 60.3→48.9 ms, home_summary 14.4→2.6 / 25.3→12.9 ms, status 6.5→1.3 / 11.8→6.3 ms. Full normalizations per command dropped from 7–45 to 0, and whole-bank copies from 8–18 to 0. Spawned bridge time changed by about 2–10 ms on roughly 250 ms. A 20-command sequence over 7 real, malformed, v1, and multi-language states produced byte-identical masked outputs and written files before and after.

## Persistent light bridge (2026-12-25)

- Decision: Electron keeps one `desktop_bridge serve` child for nine light, local-only commands. Model/network, placement, onboarding submit, and destructive memory commands stay on spawn per call. Failures fall back to spawning. Contract: [architecture](GAP_AND_DESIGN.md#runtime).
- Measured on Apple silicon, dev mode (`python -m`), median of 15 served calls vs 3 spawns, through the real Node client. With the demo-size state: 0.4–3.6 ms served vs 42–44 ms spawned, 12–93x. With a fake key, provider-status commands take 1.8–4.0 ms vs 238–243 ms, 60–136x; that run predates #17; with #17 merged, status no longer imports the SDK at all, so the server no longer pre-imports it (served commands never call the model). Served and spawned responses were byte-identical for all nine commands.
- Hidden-window Electron launch to home data, 3 runs each with a fake key: 1.03 s with `FLUENTAI_PERSISTENT_BRIDGE=0`, 0.42 s with the server. Each IPC call took 241–264 ms before; after, onboarding/status/home took 139 ms (first request), 2 ms, and 5 ms.
- Large synthetic states: at 2.3 MB, 7–25 ms vs 50–69 ms (3–7x). At 21.6 MB, 58–182 ms vs 100–234 ms, saving about 45 ms of process start per call. Server RSS: 26 MB idle, 49 MB after 2.3 MB calls, 184 MB plateau after 21.6 MB calls. That memory is retained until restart.
- Failure modes: a SIGKILL between calls restarted the server on the next call (182 ms on the 21.6 MB state). A SIGKILL mid-request fell back to spawning (197 ms). A SIGSTOPped server timed out after 10 s, was killed, and the call succeeded by spawn. The third failure disabled the server. No orphan servers remained after `app.quit()` or `app.exit()`.
- Concurrency: a spawned `lesson_submit` racing served `home_summary` reads gave only old or new XP, never torn. Reads waited on the shared lock (max 87 ms on 2.3 MB). 20 served reads interleaved with 5 spawned checkpoint writes all succeeded.
- Validation: 154 Python tests (9 new serve-mode tests), JS checks including new bridge-client fallback tests, Ruff, and mocked smoke passed.
- Limits: the frozen PyInstaller server was not rebuilt or timed here; the build script now smoke-tests it. No packaged-window or paid-provider run.

## Persistent model server (2026-12-26)

Model and network commands now use a second warm `serve-model` process (one request at a time, busy → spawn, no retry once sent, 60 s idle close). Real Electron app in dev mode, mocked provider, 30-call lesson plus video-conversation flow, two runs each: with only the light server, 19 one-shot spawns and 2.40–2.48 s Python CPU, flow wall time 2.70–2.81 s; with the model server, 0 spawns and 0.28–0.29 s, wall time 0.26 s. Model server RSS is ~59 MB while warm and is freed after 60 s idle (verified); quitting leaves no orphans. `build_bridge.sh` passes the new frozen `serve-model` smoke. Not run: a packaged window or a paid-provider call.
