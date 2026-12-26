'use strict';
// Shared vm harness for desktop renderer behaviour tests (no Electron, no network).
// It compiles the shipped inline <script> from renderer.html and exposes its real
// functions with only browser/bridge edges stubbed. Use it instead of asserting on
// renderer.html source text:
//   const { harness, deferred } = require('./renderer_harness');
//   const h = harness(); h.bridge.submitLesson = async () => ({ ok: true });
//   await h.submitQuiz({ preventDefault() {} });
// Add new scenario files to `npm run test:js` in package.json so CI runs them.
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

module.exports = { harness, live, deferred, script };
