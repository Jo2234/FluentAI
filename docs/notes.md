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

## Simulated-learner stress test (2026-12-24)

`scripts/learner_stress.py` drives the real bridge commands with 243 scripted learners (3 languages, A0-C2, 13 behaviours plus language switchers) for 20 sessions each, and 42 damaged-state files. Learner sentences are synthetic (`tests/fixtures_learner_corpus.py`). The model is replaced by a gold-label grader, so "error caught" measures whether the app keeps a correct grade, not how well OpenAI grades. No network, API key, microphone, or real learner data was used.

| Default learner model | 28c77e2 | After |
| --- | --- | --- |
| Voice: correct reply given a false correction | 37.3% | 0% |
| Voice: real error kept with its right correction | 0% | 100% |
| Text, grader failing: correct reply given a false correction | 24.0% | 0% |
| Caught mistake asked in a later quiz | 8.3% | 99.6% |
| Hindi mistakes overwritten by another | 15.8% | 0% |
| Lessons repeating the previous topic | 66.5% | 1.3% |
| Chats repeating the previous topic | 66.3% | 6.0% |
| B1+ learner demoted by the first lesson | 54.8% | 0.9% |
| Final level within one of the truth | 77.2% | 98.9% |
| Placement exact (truth capped at B1) | 58.7% | 79.4% |
| True A1 or below placed too high | 82.6% | 47.8% |
| Damaged-state files that crash commands | 29 of 42 | 0 of 42 |
- Two learner models that were not used for tuning (`--model gradual`, `--model sharp`) improved in the same direction.
- Decision: tests that expected greetings content in a Hindi "past tense" lesson were corrected; that was the topic-name bug.
- Unverified: live transcription (`OPENAI_REALTIME_TRANSCRIBE_MODEL`), real voice grading, and how OpenAI phrases lessons. These need a live call.
- Known limits: see the follow-up below for placement. When the grader fails, real errors in that turn are missed rather than guessed.

### Follow-up: placement, reviews, lesson reasons (2026-12-24)

Same simulator, before (977d1d8) and after. Default model: 20 sessions; gradual and sharp: 12.

| | Default | Gradual | Sharp |
| --- | --- | --- | --- |
| Placement exact | 79.4 -> 85.7% | 74.6 -> 83.6% | 77.2 -> 88.9% |
| True A1 or below placed too high | 47.8 -> 21.7% | 43.5 -> 28.3% | 50.0 -> 10.9% |
| True A2 placed too low | 12.0 -> 28.0% | 20.0 -> 24.0% | 4.0 -> 12.0% |
| True A2 placed too high | 48.0 -> 24.0% | 32.0 -> 20.0% | 76.0 -> 52.0% |
| Caught mistake named in a lesson reason | 17.0 -> 85.0% | 20.0 -> 84.2% | 21.8 -> 83.7% |
| Spanish B1+ lessons on lower-level topics | 28.7 -> 18.7% | 17.0 -> 10.1% | 25.5 -> 9.2% |

- Decision: nine questions, scored by total with a guessing correction. It prefers starting an A2 learner low, since three perfect quizzes move them up. Final level accuracy after the journeys did not improve.
- "Named" now also counts quoting the learner's own wrong sentence; the reason does not reveal the correction before the quiz.
- (Fixed below.) French and Hindi content stops at B1, so B2+ learners there still get lower-level topics in over half of default-model lessons. Selection cannot fix that.
- Correction: the first run's "7.6% of correct placement sentences rejected" was a simulator error. Placement already ignored those local rejections; the measured rate is 0%.

### Follow-up: missing lessons and quiz quality (2026-12-25)

An audit of the content itself (`scripts/quiz_audit.py`) found that 21 declared topics had no lesson: Spanish B2-C2 and French/Hindi B1. They silently served beginner starter words such as "bonjour". OpenAI normally rewrites a lesson, but placement never does, and a failed call fell back to the starter words.

| Question audit, every topic, 6 visits | 60fdeb1 | After |
| --- | --- | --- |
| Topics serving starter words | 21 of 74 | 0 of 104 |
| Typed answers copyable from another question | 66.7% | 0% |
| Multiple choice with fewer than two believable wrong options | 100% | 0% |
| Lesson words ever asked | 40.3% | 100% |
| Same quiz twice in a row | 100% | 0.2% |

| Journeys (60fdeb1 -> after) | Default | Gradual | Sharp |
| --- | --- | --- | --- |
| Placement exact | 82.5 -> 85.7% | 79.9 -> 83.6% | 77.8 -> 88.9% |
| Final level within one of the truth | 75.1 -> 98.9% | 88.4 -> 88.9% | 87.3 -> 97.9% |
| B1+ lessons on lower-level topics | 57.1 -> 12.9% | 37.8 -> 7.3% | 44.2 -> 9.6% |
| Final level bias, true C1-C2 | 0.29 -> -0.14 | -0.76 -> -1.37 | -0.25 -> -0.53 |

- Correction: earlier runs believed the level label on starter words, so the French/Hindi placement and the final-level figures above this section were too good. The simulator now treats starter words as A1.
- The simulator never rewrites lessons, so journeys show the no-OpenAI content. With OpenAI working, starter-word lessons were rarer than here.
- The 51 new lessons and 22 conversation openings are AI drafts (`review_status` in the JSON). A fluent speaker has not checked them.
- Worse: under the gradual model, C1-C2 learners now end further below their level, because promotion no longer comes from beginner questions.
