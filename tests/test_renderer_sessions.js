'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const html = fs.readFileSync(path.join(__dirname, '../desktop/electron/renderer.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
// Compile the entire shipped inline script; exercise its functions with only browser/provider edges mocked.
new vm.Script(script);
function deferred() { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; }
function harness() {
  const elements = new Map();
  const node = () => ({ listeners: {}, value: '', disabled: false, textContent: '', style: {}, classList: { toggle() {}, add() {}, remove() {} }, replaceChildren() {}, append() {}, prepend() {}, addEventListener(type, fn) { this.listeners[type] = fn; }, querySelector() { return null; }, pause() {}, play() { return Promise.resolve(); }, focus() {} });
  const bodyClasses = new Set();
  const bodyNode = { classList: { toggle(name, force) { (force === undefined ? !bodyClasses.has(name) : force) ? bodyClasses.add(name) : bodyClasses.delete(name); }, add(name) { bodyClasses.add(name); }, remove(name) { bodyClasses.delete(name); }, contains(name) { return bodyClasses.has(name); } } };
  const document = { body: bodyNode, getElementById(id) { if (!elements.has(id)) elements.set(id, node()); return elements.get(id); }, createElement: node, querySelector() { return elements.get('submit'); }, addEventListener() {} };
  const timers = new Map(); let timerId = 0;
  const window = { listeners: {}, addEventListener(type, fn) { this.listeners[type] = fn; }, close() {}, fluentAI: {}, setTimeout(fn) { timers.set(++timerId, fn); return timerId; }, clearTimeout(id) { timers.delete(id); }, setInterval() {}, clearInterval() {}, prompt() { return 'DELETE ALL MEMORY'; } };
  const context = vm.createContext({ window, document, crypto: { randomUUID }, console, Date, setTimeout, clearTimeout, Uint8ClampedArray, navigator: {} });
  const body = script.slice(0, script.lastIndexOf('    updateVideoPreview();\n    syncAgentLogPanel();'));
  vm.runInContext(body + `\n globalThis.api = { state, els, setMode, endRealtimeCall, submitQuiz, deleteAllMemory, analyzeVisionInBackground, analyzeCurrentCameraFrame, cameraFrameChanged, resetVisionCapture, queueCallCheckpoint, queueLessonCheckpoint, startRealtimeCall, startLesson, startConversation, capturedCallPayload, renderMemoryInspector, renderCallMedia, stopLocalMedia };\nrenderCallMedia = renderChat = appendLogs = showError = () => {};\nrenderProfile = p => { state.profile = p; };\nloadHomeSummary = initOnboarding = refreshStatus = async () => {};\nupdateLanguageCopy = () => {};\nrenderQuizResults = () => {};\nlessonAnswers = () => ['hola'];`, context);
  const api = context.api;
  api.state.profile = { language: 'Spanish', memory_generation: 'epoch-1' };
  api.els.languageSelect.value = 'Spanish';
  elements.set('submit', node());
  return { ...api, context, bridge: window.fluentAI, timers, elements, window, bodyClasses };
}
function live(h) {
  h.state.mode = 'conversation'; h.state.callActive = true;
  h.state.realtimeIdentity = Object.freeze({ session_id: 'call-1', language: 'Spanish', memory_generation: 'epoch-1' });
  h.state.realtimeTurns = [{ learner_text: 'hola', tutor_text: 'hi' }];
  h.state.realtimeTopic = { topic: 'greetings' };
}
async function run() {
  {
    const h = harness(); live(h); const pending = deferred(); const calls = [];
    h.bridge.callCheckpoint = async p => { calls.push(['checkpoint', p]); return { ok: true }; };
    h.bridge.endConversation = p => { calls.push(['end', p]); return pending.promise; };
    h.bridge.discardCallCheckpoint = async p => { calls.push(['discard', p]); return { ok: true }; };
    h.els.languageSelect.value = 'French';
    const navigation = h.setMode('home');
    await Promise.resolve();
    const secondEnd = h.endRealtimeCall();
    assert.equal(h.state.mode, 'conversation');
    assert.equal(h.state.callActive, false, 'transport closes before persistence');
    assert.equal(h.state.realtimeTurns.length, 1);
    pending.resolve({ ok: true });
    assert.equal(await navigation, true); assert.equal(await secondEnd, true);
    assert.equal(h.state.mode, 'home');
    assert.equal(calls.filter(c => c[0] === 'end').length, 1, 'concurrent exits share one commit');
    for (const [, p] of calls) { assert.equal(p.language, 'Spanish'); assert.equal(p.session_id, 'call-1'); assert.equal(p.memory_generation, 'epoch-1'); }
    assert.equal(h.state.realtimeTurns.length, 0);
  }
  {
    const h = harness(); live(h); let discards = 0; let attempts = 0;
    h.bridge.callCheckpoint = async () => ({ ok: true });
    h.bridge.endConversation = async () => (++attempts === 1 ? { ok: false, error: 'offline' } : { ok: true });
    h.bridge.discardCallCheckpoint = async () => { discards++; };
    assert.equal(await h.setMode('lesson'), false);
    assert.equal(h.state.mode, 'conversation'); assert.equal(h.state.realtimeTurns.length, 1); assert.equal(discards, 0);
    assert.equal(await h.setMode('lesson'), true); assert.equal(discards, 1);
  }
  {
    const h = harness(); const pending = deferred(); let submissions = 0;
    h.state.lessonSession = { lesson: { language: 'Spanish', session_id: 'lesson-1', memory_generation: 'epoch-1' }, quiz: [] };
    h.bridge.submitLesson = p => { submissions++; assert.equal(p.lesson.session_id, 'lesson-1'); return pending.promise; };
    const first = h.submitQuiz({ preventDefault() {} });
    await h.submitQuiz({ preventDefault() {} });
    assert.equal(submissions, 1); assert.equal(h.elements.get('submit').disabled, true);
    pending.resolve({ ok: true, profile: h.state.profile, results: [], summary: { score: 1 } }); await first;
    await h.submitQuiz({ preventDefault() {} }); assert.equal(submissions, 1); assert.equal(h.state.lessonSession.completed, true); assert.equal(h.elements.get('submit').disabled, true);
  }
  {
    const h = harness(); let count = 0;
    h.state.lessonSession = { lesson: { language: 'Spanish' }, quiz: [] };
    h.bridge.submitLesson = async () => { count++; return { ok: false }; };
    await h.submitQuiz({ preventDefault() {} }); await h.submitQuiz({ preventDefault() {} });
    assert.equal(count, 2, 'failed submissions remain retryable'); assert.equal(h.elements.get('submit').disabled, false);
  }
  {
    const h = harness(); live(h); const pending = deferred();
    h.state.lessonSession = { lesson: {}, quiz: [] };
    h.queueCallCheckpoint(); h.queueLessonCheckpoint(); assert.equal(h.timers.size, 2);
    h.bridge.callCheckpoint = async () => ({ ok: true });
    h.bridge.endConversation = () => pending.promise;
    const ending = h.endRealtimeCall(); await Promise.resolve();
    h.bridge.memoryDeleteAll = async () => ({ ok: true, profile: { memory_generation: 'epoch-2' } });
    await h.deleteAllMemory(); assert.equal(h.timers.size, 0);
    pending.resolve({ ok: true, profile: { memory_generation: 'epoch-1' }, post_call_summary: { private: 'old' } });
    await ending; assert.equal(h.state.profile.memory_generation, 'epoch-2'); assert.equal(h.state.postCallSummary, null); assert.equal(h.state.realtimeIdentity, null); assert.equal(h.state.lessonSession, null);
  }
  {
    const h = harness(); const pending = deferred();
    h.state.lessonSession = { lesson: {}, quiz: [] };
    h.bridge.submitLesson = () => pending.promise;
    const grading = h.submitQuiz({ preventDefault() {} });
    h.bridge.memoryDeleteAll = async () => ({ ok: true, profile: { memory_generation: 'epoch-2' } });
    await h.deleteAllMemory();
    pending.resolve({ ok: true, profile: { memory_generation: 'epoch-1' }, summary: { score: 1 } });
    await grading; assert.equal(h.state.profile.memory_generation, 'epoch-2'); assert.equal(h.state.lessonSession, null);
  }
  {
    const h = harness(); let analyses = 0;
    const frame = { image: 'mock-jpeg', sample: new Uint8ClampedArray(32 * 24 * 4).fill(100) };
    h.context.frame = frame;
    vm.runInContext('captureCameraFrame = async () => frame;', h.context);
    h.state.localMediaStream = { getVideoTracks: () => [{}] };
    h.bridge.analyzeCameraFrame = async () => { analyses++; return { ok: true, summary: 'apple' }; };
    await h.analyzeVisionInBackground('connected');
    await h.analyzeVisionInBackground('loop'); await h.analyzeVisionInBackground('loop');
    assert.equal(analyses, 1, 'stationary frames are skipped before inference');
    frame.sample = new Uint8ClampedArray(frame.sample).fill(150);
    await h.analyzeVisionInBackground('loop'); assert.equal(analyses, 2, 'changed frame invokes inference');
    await h.analyzeVisionInBackground('capture'); assert.equal(analyses, 3, 'explicit capture overrides cache');
    h.state.lastVisionAt = Date.now() - 31000;
    await h.analyzeVisionInBackground('loop'); assert.equal(analyses, 4, 'bounded age forces refresh');
    h.resetVisionCapture(); await h.analyzeVisionInBackground('loop'); assert.equal(analyses, 5, 'new camera resets cache');
  }
  {
    const h = harness(); let encodes = 0; let analyses = 0;
    const sample = new Uint8ClampedArray(32 * 24 * 4).fill(100);
    h.context.makeFrame = () => ({ sample, get image() { encodes++; return 'mock-jpeg'; } });
    vm.runInContext('captureCameraFrame = async () => makeFrame();', h.context);
    h.state.localMediaStream = { getVideoTracks: () => [{}] };
    h.bridge.analyzeCameraFrame = async () => { analyses++; return { ok: true, summary: 'apple' }; };
    await h.analyzeVisionInBackground('connected');
    for (let i = 0; i < 5; i++) await h.analyzeVisionInBackground('loop');
    assert.equal(analyses, 1); assert.equal(encodes, 1, 'unchanged loop frames are never JPEG-encoded');
  }
  {
    const h = harness(); const old = deferred(); const latest = deferred(); let calls = 0;
    h.context.frame = { image: 'mock', sample: new Uint8ClampedArray(8) };
    vm.runInContext('captureCameraFrame = async () => frame;', h.context);
    h.state.localMediaStream = { getVideoTracks: () => [{}] };
    h.bridge.analyzeCameraFrame = () => { calls++; return calls === 1 ? old.promise : latest.promise; };
    const first = h.analyzeVisionInBackground('loop'); await Promise.resolve(); await Promise.resolve();
    h.resetVisionCapture();
    const second = h.analyzeVisionInBackground('loop'); await Promise.resolve(); await Promise.resolve();
    old.resolve({ ok: true, summary: 'old scene' }); await first;
    assert.equal(h.state.visionInFlight, true, 'old completion must not unlock the new request');
    assert.equal(h.state.lastVisionFrameHash, null, 'old completion must not populate the new cache');
    latest.resolve({ ok: true, summary: 'new scene' }); await second;
    assert.equal(calls, 2); assert.equal(h.state.visionInFlight, false);
  }
  {
    const h = harness(); live(h); const pending = deferred(); let payload;
    h.bridge.callCheckpoint = async () => ({ ok: true });
    h.bridge.endConversation = p => { payload = p; return pending.promise; };
    h.els.languageSelect.value = 'French';
    const changing = h.els.languageSelect.listeners.change();
    await Promise.resolve();
    assert.equal(h.els.languageSelect.value, 'Spanish', 'language remains captured until commit');
    pending.resolve({ ok: true }); await changing;
    assert.equal(payload.language, 'Spanish'); assert.equal(h.els.languageSelect.value, 'French');
  }
  {
    const h = harness(); live(h);
    h.bridge.callCheckpoint = async () => ({ ok: true });
    h.bridge.endConversation = async () => ({ ok: false, error: 'offline' });
    h.els.languageSelect.value = 'French';
    await h.els.languageSelect.listeners.change();
    assert.equal(h.els.languageSelect.value, 'Spanish'); assert.equal(h.state.realtimeTurns.length, 1);
    let closed = false; let prevented = false;
    h.window.close = () => { closed = true; };
    h.window.listeners.beforeunload({ preventDefault() { prevented = true; } });
    await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
    assert.equal(prevented, true); assert.equal(closed, false, 'failed close-time save retains the window');
  }
  {
    const h = harness(); let calls = 0;
    h.context.frame = { image: 'mock', sample: new Uint8ClampedArray(32 * 24 * 4).fill(100) };
    vm.runInContext('captureCameraFrame = async () => frame;', h.context);
    h.state.localMediaStream = { getVideoTracks: () => [{}] };
    h.bridge.analyzeCameraFrame = async () => { calls++; return calls === 1 ? { ok: false } : { ok: true, summary: 'scene' }; };
    await h.analyzeVisionInBackground('loop'); await h.analyzeVisionInBackground('loop');
    assert.equal(calls, 2, 'failed inference is not cached');
    const original = new Uint8ClampedArray(32 * 24 * 4).fill(100);
    const noise = new Uint8ClampedArray(original).fill(102);
    assert.equal(h.cameraFrameChanged(original, noise), false);
    const localized = new Uint8ClampedArray(original);
    localized.fill(220, 0, 4 * 24);
    assert.equal(h.cameraFrameChanged(original, localized), true, 'localized object changes trigger analysis');
  }
  {
    const h = harness(); const sent = []; const played = []; let reply = { ok: false, error: 'offline' };
    h.context.Audio = class { constructor(src) { this.src = src; } play() { played.push(this.src); return Promise.resolve(); } pause() {} };
    h.bridge.phraseAudio = async p => { sent.push(p); return reply; };
    const play = vm.runInContext('playPhraseAudio', h.context); const button = { textContent: 'Listen', disabled: false };
    await play('Me gusta la manzana', button);
    assert.equal(sent.length, 1); assert.equal(played.length, 0); assert.equal(button.textContent, 'Listen');
    reply = { ok: true, mime_type: 'audio/mpeg', audio_base64: 'QUJD' };
    await play('Me gusta la manzana', button);
    assert.equal(sent.length, 2, 'failed phrase audio is not cached');
    await play('  Me gusta   la manzana ', button); await play('Me gusta la manzana', button);
    assert.equal(sent.length, 2, 'replays of the same phrase skip IPC');
    assert.deepEqual(played, Array(3).fill('data:audio/mpeg;base64,QUJD'));
    await play('Hola', button); assert.equal(sent.length, 3, 'a different phrase calls the bridge');
    assert.equal(sent[2].phrase, 'Hola'); assert.equal(sent[2].language, 'Spanish');
    h.els.languageSelect.value = 'French'; await play('Hola', button);
    assert.equal(sent.length, 4, 'language is part of the cache key');
    h.state.profile.memory_generation = 'epoch-2'; await play('Hola', button);
    assert.equal(sent.length, 5, 'memory generation is part of the cache key');
    for (let i = 0; i < 45; i++) await play(`frase ${i}`, button);
    sent.length = 0; await play('frase 44', button); assert.equal(sent.length, 0);
    await play('frase 0', button); assert.equal(sent.length, 1, 'cache is LRU-bounded');
    h.bridge.memoryDeleteAll = async () => ({ ok: true, profile: { memory_generation: 'epoch-2' } });
    await h.deleteAllMemory(); h.state.profile = { language: 'French', memory_generation: 'epoch-2' };
    await play('frase 44', button); assert.equal(sent.length, 2, 'delete-all clears the replay cache');
    // appendLogs runs against a minimal text-node DOM: incremental, ordered, capped, autoscrolled.
    const source = script.match(/    const AGENT_LOG_PLACEHOLDER[\s\S]*?\n    function appendLogs[\s\S]*?\n    }\n/)[0];
    const box = { childNodes: [], scrollTop: 0, scrollHeight: 0, get firstChild() { return this.childNodes[0] || null; },
      get textContent() { return this.childNodes.map(n => n.nodeValue).join(''); },
      append(n) { for (const c of n.children || [n]) { c.remove = () => this.childNodes.splice(this.childNodes.indexOf(c), 1); this.childNodes.push(c); } this.scrollHeight = this.childNodes.length * 10; } };
    box.append({ nodeValue: 'Agent logs will appear here.' });
    const ctx = vm.createContext({ els: { agentLogs: box }, document: { createTextNode: nodeValue => ({ nodeValue }), createDocumentFragment: () => ({ children: [], append(n) { this.children.push(n); } }) } });
    vm.runInContext(source + '\nglobalThis.appendLogs = appendLogs;', ctx);
    ctx.appendLogs(['one', 'two']); ctx.appendLogs([]); ctx.appendLogs(['three']);
    assert.equal(box.textContent, 'one\ntwo\nthree', 'placeholder is replaced and order is kept');
    assert.equal(box.scrollTop, box.scrollHeight, 'log box autoscrolls');
    for (let i = 0; i < 300; i++) ctx.appendLogs([`a${i}`, `b${i}`]);
    const lines = box.textContent.split('\n');
    assert.equal(lines.length, 500, 'retained lines are capped'); assert.equal(lines[0], 'a50'); assert.equal(lines[499], 'b299');
    box.childNodes = []; ctx.appendLogs(['fresh']); assert.equal(box.textContent, 'fresh', 'cleared log starts without a blank line');
  }
  {
    // Memory tables format only the 10 displayed rows, in payload order; JSON view keeps everything.
    const h = harness();
    const el = tag => { const n = { tag, children: [], textContent: '', className: '', classList: { toggle() {} }, append(...c) { n.children.push(...c); } }; return n; };
    h.context.document.createElement = el;
    h.context.document.createTextNode = value => ({ textContent: value });
    let shown = [];
    h.els.memoryInspectorContent.replaceChildren = (...sections) => { shown = sections; };
    vm.runInContext('globalThis.fmtCalls = 0; const realFormatDueDate = formatDueDate; formatDueDate = v => { globalThis.fmtCalls++; return realFormatDueDate(v); };', h.context);
    const due = i => new Date(Date.UTC(2026, 0, 1 + i, 12)).toISOString();
    const memory = {
      review_queue: Array.from({ length: 25 }, (_, i) => ({ target: `word${i}`, skill: 'vocabulary', due_at: due(i) })),
      mistakes: Array.from({ length: 25 }, (_, i) => ({ incorrect_form: `bad${i}`, corrected_form: `good${i}`, topic: 'food' })),
      skills: Array.from({ length: 12 }, (_, i) => ({ name: `skill${i}`, score: 0.5 })),
    };
    h.renderMemoryInspector(memory);
    const rows = title => {
      const section = shown.find(s => s.children[0] && s.children[0].textContent === title);
      const tbody = section.children[1].children[1];
      return tbody.children.map(tr => tr.children.map(td => td.textContent));
    };
    const fmt = v => new Date(v).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
    assert.deepEqual(rows('Review queue'), memory.review_queue.slice(0, 10).map(i => [i.target, i.skill, fmt(i.due_at)]));
    assert.deepEqual(rows('Mistakes'), memory.mistakes.slice(0, 10).map(i => [i.incorrect_form, i.corrected_form, i.topic]));
    assert.deepEqual(rows('Skills').map(r => r[0]), memory.skills.slice(0, 10).map(i => i.name));
    assert.equal(h.context.fmtCalls, 10, 'only displayed due dates are formatted');
    assert.equal(JSON.parse(h.els.memoryJson.textContent).review_queue.length, 25, 'Show JSON keeps the full payload');
  }
  {
    // Live video drops backdrop blur (GPU re-composition per frame); voice-only and ended calls keep it.
    const h = harness();
    const track = { label: 'cam', stop() {} };
    h.els.video.value = 'on';
    h.state.localMediaStream = { getVideoTracks: () => [track], getAudioTracks: () => [], getTracks: () => [track] };
    h.renderCallMedia();
    assert.equal(h.bodyClasses.has('video-call-live'), true, 'live camera marks the call');
    h.stopLocalMedia();
    assert.equal(h.bodyClasses.has('video-call-live'), false, 'stopping media restores blur');
    h.state.localMediaStream = { getVideoTracks: () => [track], getAudioTracks: () => [], getTracks: () => [track] };
    h.renderCallMedia();
    h.els.video.value = 'off';
    h.state.localMediaStream = { getVideoTracks: () => [], getAudioTracks: () => [], getTracks: () => [] };
    h.renderCallMedia();
    assert.equal(h.bodyClasses.has('video-call-live'), false, 'audio-only call keeps blur');
  }
  console.log('Renderer session/privacy/camera regressions passed (15 scenarios).');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
