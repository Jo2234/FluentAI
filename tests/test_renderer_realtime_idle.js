'use strict';
// Realtime idle check-ins pause after repeated silence and resume when the learner speaks. No network.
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
  vm.runInContext(body + `\n globalThis.api = { state, handleRealtimeEvent, requestRealtimeSecret };\nrenderCallMedia = renderChat = appendLogs = setCallStatus = () => {};\nrenderProfile = p => { state.profile = p; };`, context);
  const api = context.api;
  api.state.profile = { language: 'Spanish', memory_generation: 'epoch-1' };
  return { ...api, context, bridge: window.fluentAI };
}

async function run() {
  const h = harness();
  const turnDetection = { type: 'server_vad', silence_duration_ms: 2800, idle_timeout_ms: 6500, create_response: true, interrupt_response: false };
  h.state.realtimeIdentity = Object.freeze({ session_id: 'call-1', language: 'Spanish', memory_generation: 'epoch-1' });
  h.bridge.realtimeClientSecret = async () => ({ ok: true, client_secret: 'ek-test', turn_detection: turnDetection, profile: h.state.profile, logs: [] });
  await h.requestRealtimeSecret();
  const sent = [];
  h.state.realtimeChannel = { readyState: 'open', send(raw) { sent.push(JSON.parse(raw)); } };
  const event = (type) => h.handleRealtimeEvent(JSON.stringify({ type }));

  event('input_audio_buffer.timeout_triggered');
  assert.equal(sent.length, 0, 'the first check-in is allowed');
  event('input_audio_buffer.timeout_triggered');
  assert.equal(sent.length, 1, 'the second unanswered check-in pauses idle prompts');
  const paused = sent[0].session.audio.input.turn_detection;
  assert.equal(sent[0].type, 'session.update');
  assert.equal(sent[0].session.type, 'realtime');
  assert.equal(paused.idle_timeout_ms, null);
  assert.equal(paused.silence_duration_ms, 2800, 'the rest of turn detection is preserved');
  for (let i = 0; i < 20; i++) event('input_audio_buffer.timeout_triggered');
  assert.equal(sent.length, 1, 'no repeated updates while paused');

  event('input_audio_buffer.speech_started');
  assert.equal(sent.length, 2, 'speaking restores idle check-ins');
  assert.equal(sent[1].session.audio.input.turn_detection.idle_timeout_ms, 6500);
  event('input_audio_buffer.speech_started');
  assert.equal(sent.length, 2, 'no update when check-ins are already active');
  event('input_audio_buffer.timeout_triggered');
  assert.equal(sent.length, 2, 'the counter resets after the learner speaks');
  console.log('Renderer realtime idle check-in tests passed (1 scenario).');
}

run().catch((error) => { console.error(error); process.exit(1); });
