'use strict';
// Call finalization discards the checkpoint only when the backend did not commit a summary. No network.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const html = fs.readFileSync(path.join(__dirname, '../desktop/electron/renderer.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const marker = '    updateVideoPreview();\n    syncAgentLogPanel();';
assert.ok(script.includes(marker), 'renderer bootstrap marker moved');

function harness() {
  const elements = new Map();
  const node = () => ({ listeners: {}, value: '', disabled: false, textContent: '', style: {}, classList: { toggle() {}, add() {}, remove() {} }, replaceChildren() {}, append() {}, prepend() {}, addEventListener(type, fn) { this.listeners[type] = fn; }, querySelector() { return null; }, pause() {}, play() { return Promise.resolve(); }, focus() {} });
  const document = { getElementById(id) { if (!elements.has(id)) elements.set(id, node()); return elements.get(id); }, createElement: node, querySelector() { return null; }, addEventListener() {} };
  const window = { listeners: {}, addEventListener() {}, fluentAI: {}, setTimeout() { return 0; }, clearTimeout() {}, setInterval() { return 0; }, clearInterval() {} };
  const context = vm.createContext({ window, document, crypto: { randomUUID }, console, Date, setTimeout, clearTimeout, Uint8ClampedArray, navigator: {} });
  const body = script.slice(0, script.lastIndexOf(marker));
  vm.runInContext(body + `\n globalThis.api = { state, endRealtimeCall };\nrenderCallMedia = renderChat = appendLogs = showError = () => {};\nrenderProfile = p => { state.profile = p; };\nloadHomeSummary = refreshStatus = async () => {};`, context);
  const api = context.api;
  api.state.profile = { language: 'Spanish', memory_generation: 'epoch-1' };
  return { ...api, bridge: window.fluentAI };
}

async function endWith(result) {
  const h = harness(); let discards = 0;
  h.state.mode = 'conversation'; h.state.callActive = true;
  h.state.realtimeIdentity = Object.freeze({ session_id: 'call-1', language: 'Spanish', memory_generation: 'epoch-1' });
  h.state.realtimeTurns = [{ learner_text: 'hola', tutor_text: 'hi' }];
  h.state.realtimeTopic = { topic: 'greetings' };
  h.bridge.callCheckpoint = async () => ({ ok: true });
  h.bridge.endConversation = async () => result;
  h.bridge.discardCallCheckpoint = async () => { discards++; return { ok: true }; };
  assert.equal(await h.endRealtimeCall(), true);
  return discards;
}

async function run() {
  assert.equal(await endWith({ ok: true, post_call_summary: { topic: 'greetings' }, logs: [] }), 0,
    'the backend already removed the checkpoint when it committed the call');
  assert.equal(await endWith({ ok: true, post_call_summary: null, logs: [] }), 1,
    'a call with no scored turns still clears its flushed checkpoint');
  console.log('Renderer call discard tests passed (2 scenarios).');
}

run().catch((error) => { console.error(error); process.exit(1); });
