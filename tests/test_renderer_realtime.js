'use strict';
// Realtime tutor instructions and camera-context updates; browser and provider edges mocked, no network.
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
  vm.runInContext(body + `\n globalThis.api = { state, realtimeTutorInstruction, requestRealtimeSecret, analyzeVisionInBackground, closeRealtimeTransport };\nrenderCallMedia = appendLogs = setCallStatus = () => {};\nrenderProfile = p => { state.profile = p; };`, context);
  const api = context.api;
  api.state.profile = { language: 'Spanish', memory_generation: 'epoch-1' };
  return { ...api, context, bridge: window.fluentAI, elements };
}

async function run() {
  {
    // The server-built instructions (level, weak topics, goal) stay in force for responses and camera updates.
    const h = harness();
    h.state.realtimeIdentity = Object.freeze({ session_id: 'call-1', language: 'Spanish', memory_generation: 'epoch-1' });
    h.bridge.realtimeClientSecret = async () => ({ ok: true, client_secret: 'ek-test', instructions: 'BASE: learner level A2. Weak topics: food.', profile: h.state.profile, logs: [] });
    await h.requestRealtimeSecret();
    assert.equal(h.realtimeTutorInstruction('Camera: apple.'), 'BASE: learner level A2. Weak topics: food. Camera: apple.');
    assert.equal(h.realtimeTutorInstruction(), 'BASE: learner level A2. Weak topics: food.');

    const sent = [];
    h.state.callActive = true;
    h.state.realtimeChannel = { readyState: 'open', send(raw) { sent.push(JSON.parse(raw)); }, close() {} };
    h.state.localMediaStream = { getVideoTracks: () => [{ label: 'FaceTime HD Camera' }], getTracks: () => [] };
    const frames = [
      { ok: true, summary: 'a red apple on a desk', primary_object: 'apple', confidence: 'high', logs: [] },
      { ok: true, summary: 'an apple sitting on a wooden table', primary_object: 'Apple', confidence: 'high', logs: [] },
      { ok: true, summary: 'a coffee mug', primary_object: 'mug', confidence: 'high', logs: [] },
    ];
    let index = 0;
    h.context.nextFrame = () => frames[index++];
    vm.runInContext('analyzeCurrentCameraFrame = async () => nextFrame();', h.context);
    await h.analyzeVisionInBackground('connected');
    assert.equal(sent.length, 1);
    assert.equal(sent[0].type, 'session.update');
    assert.equal(sent[0].session.type, 'realtime');
    assert.ok(sent[0].session.instructions.startsWith('BASE: learner level A2. Weak topics: food. '));
    assert.match(sent[0].session.instructions, /apple/);
    await h.analyzeVisionInBackground('loop');
    assert.equal(sent.length, 1, 'rewording the same object does not resend instructions');
    await h.analyzeVisionInBackground('loop');
    assert.equal(sent.length, 2, 'a new object updates the tutor');
    assert.match(sent[1].session.instructions, /mug/);

    h.closeRealtimeTransport();
    assert.equal(h.state.realtimeBaseInstructions, '');
  }
  {
    // Without server instructions (older bridge), the local fallback still carries the essentials.
    const h = harness();
    const fallback = h.realtimeTutorInstruction('Camera: apple.');
    assert.match(fallback, /warm live Spanish tutor/);
    assert.match(fallback, /Camera: apple\./);
  }
  console.log('Renderer realtime instruction tests passed (2 scenarios).');
}

run().catch((error) => { console.error(error); process.exit(1); });
