'use strict';
// Realtime session lifetime: no rebuild at secret expiry, rebuild on connection loss. No network.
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
  const timers = [];
  const window = { listeners: {}, addEventListener() {}, fluentAI: {}, setTimeout(fn, delay) { timers.push({ fn, delay }); return timers.length; }, clearTimeout() {}, setInterval() { return 0; }, clearInterval() {} };
  class FakePeer {
    constructor() { this.connectionState = 'new'; }
    addTrack() {}
    createDataChannel() { return { readyState: 'open', send() {}, close() {} }; }
    async createOffer() { return { sdp: 'offer' }; }
    async setLocalDescription() {}
    async setRemoteDescription() {}
    close() {}
  }
  class FakeAudio { pause() {} play() { return Promise.resolve(); } }
  const context = vm.createContext({ window, document, crypto: { randomUUID }, console, Date, setTimeout, clearTimeout, Uint8ClampedArray, navigator: {}, RTCPeerConnection: FakePeer, Audio: FakeAudio });
  const body = script.slice(0, script.lastIndexOf(marker));
  vm.runInContext(body + `\n globalThis.api = { state, scheduleRealtimeRefresh, connectRealtimePeer, watchRealtimeConnection, closeRealtimeTransport };\nrenderCallMedia = appendLogs = setCallStatus = () => {};\nfetchWithTimeout = async () => ({ ok: true, text: async () => 'answer' });\nglobalThis.rebuilds = 0;\nrefreshRealtimeSession = async () => { rebuilds++; };`, context);
  return { ...context.api, context, timers };
}

async function run() {
  {
    const h = harness();
    h.scheduleRealtimeRefresh();
    assert.equal(h.timers.length, 1);
    assert.ok(h.timers[0].delay >= 50 * 60 * 1000, 'a 10-minute secret no longer forces a rebuild at ~9 minutes');
    assert.ok(h.timers[0].delay < 60 * 60 * 1000, 'rebuild lands before the 60-minute session cap');
  }
  {
    const h = harness();
    const media = { getTracks: () => [] };
    const connection = await h.connectRealtimePeer({ client_secret: 'ek-test' }, media, 'Start.');
    h.state.realtimePeer = connection.peer; h.state.realtimeChannel = connection.channel; h.state.callActive = true;
    h.watchRealtimeConnection(connection.peer, connection.channel);
    connection.peer.connectionState = 'disconnected';
    connection.peer.onconnectionstatechange();
    assert.equal(h.context.rebuilds, 0, 'transient disconnects are left to recover');
    connection.peer.connectionState = 'failed';
    connection.peer.onconnectionstatechange();
    assert.equal(h.context.rebuilds, 1, 'a failed connection rebuilds the session');
    connection.channel.onclose();
    assert.equal(h.context.rebuilds, 2, 'a server-closed data channel rebuilds the session');

    const stale = await h.connectRealtimePeer({ client_secret: 'ek-test' }, media, 'Start.');
    h.watchRealtimeConnection(stale.peer, stale.channel);
    stale.peer.connectionState = 'closed';
    stale.peer.onconnectionstatechange();
    assert.equal(h.context.rebuilds, 2, 'a replaced peer closing does not trigger a rebuild');

    h.closeRealtimeTransport();
    connection.channel.onclose();
    assert.equal(h.context.rebuilds, 2, 'ending the call does not rebuild');
  }
  console.log('Renderer realtime lifetime tests passed (2 scenarios).');
}

run().catch((error) => { console.error(error); process.exit(1); });
