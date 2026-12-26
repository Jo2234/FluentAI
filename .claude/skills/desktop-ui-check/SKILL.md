---
name: desktop-ui-check
description: Verify or test a change to the FluentAI Electron desktop renderer (desktop/electron/renderer.html): button labels, copy, layout, lesson/quiz/call behaviour. Use when asked to confirm something shows up in the desktop app, or to add a renderer regression test.
---

# Verify desktop renderer changes without Electron loops

The renderer is one HTML file with an inline script. `tests/renderer_harness.js` compiles that script in a Node `vm` with only browser and bridge edges stubbed, so you can check behaviour in well under a second.

## Confirming a change shows up
1. Make the edit in `desktop/electron/renderer.html`.
2. Confirm the markup: `grep -n 'id="startLessonBtn"' desktop/electron/renderer.html` (or the element you changed).
3. Run `python scripts/run_tests.py renderer_sessions renderer_ui renderer_web_token`. All must pass. Update any test that pinned the old text.
4. That is the confirmation. The tests load the shipped `renderer.html`, so passing tests plus the markup check prove the change is in the app. Say so in your reply, and say the user can see it with `npm run desktop`.
5. Don't launch Electron or take screenshots for copy, label or style changes. In an agent session nobody sees the window, and screenshots of it are unreliable (blank, wrong window, wrong focus), which is what led to relaunch loops before. Launch only if the user explicitly asks for a screenshot or a visual layout judgement. Then launch once (`npm run desktop`), take **one** screenshot, and report what you got, even if it's unclear. Never retry, cycle `pkill Electron`, or switch to headless Chrome.

## Writing a renderer regression test
- Create `tests/test_renderer_<topic>.js`:
  ```js
  'use strict';
  const assert = require('node:assert/strict');
  const { harness, deferred } = require('./renderer_harness');
  (async () => {
    const h = harness();
    h.state.lessonSession = { lesson: { language: 'Spanish' }, quiz: [], submitting: false, completed: false };
    const pending = deferred(); let calls = 0;
    h.bridge.submitLesson = () => { calls++; return pending.promise; };
    const first = h.submitQuiz({ preventDefault() {} });
    await h.submitQuiz({ preventDefault() {} });
    assert.equal(calls, 1);
    pending.resolve({ ok: false, error: 'x' }); await first;
    console.log('Renderer <topic> regression passed.');
  })().catch(error => { console.error(error); process.exitCode = 1; });
  ```
- The harness exposes `state`, `els`, `setMode`, `submitQuiz`, `startLesson`, `startConversation`, `endRealtimeCall`, `deleteAllMemory`, camera helpers and `bridge` (the `window.fluentAI` stubs). If you need another function, add it to the `globalThis.api` list in the harness.
- Add `node tests/test_renderer_<topic>.js` to `test:js` in `package.json` so CI runs it.
- Check the test fails when the behaviour breaks: temporarily remove the guard, run it, then restore the file.
- Don't assert on `renderer.html` source strings (`assertIn(..., html)`): those tests break on harmless refactors and miss real regressions.
