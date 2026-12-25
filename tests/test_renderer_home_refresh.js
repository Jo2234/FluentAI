'use strict';
// Home summary is fetched when Home is shown, not after every hidden-pane action. No network.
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
  const node = () => ({ listeners: {}, value: '', disabled: false, textContent: '', style: {}, classList: { toggle() {}, add() {}, remove() {}, contains() { return false; } }, replaceChildren() {}, append() {}, prepend() {}, addEventListener(type, fn) { this.listeners[type] = fn; }, querySelector() { return null; }, pause() {}, play() { return Promise.resolve(); }, focus() {} });
  const document = { getElementById(id) { if (!elements.has(id)) elements.set(id, node()); return elements.get(id); }, createElement: node, querySelector() { return elements.get('submit'); }, addEventListener() {} };
  const window = { listeners: {}, addEventListener() {}, fluentAI: {}, setTimeout() { return 0; }, clearTimeout() {}, setInterval() { return 0; }, clearInterval() {}, close() {} };
  const context = vm.createContext({ window, document, crypto: { randomUUID }, console, Date, setTimeout, clearTimeout, Uint8ClampedArray, navigator: {} });
  const body = script.slice(0, script.lastIndexOf(marker));
  vm.runInContext(body + `\n globalThis.api = { state, els, submitQuiz, sendConversationReply, endRealtimeCall, showHome };\nrenderCallMedia = renderChat = appendLogs = showError = () => {};\nrenderProfile = p => { state.profile = p; };\nglobalThis.homeLoads = 0;\nloadHomeSummary = async () => { homeLoads++; };\nrenderQuizResults = () => {};\nlessonAnswers = () => ['hola'];`, context);
  const api = context.api;
  api.state.profile = { language: 'Spanish', memory_generation: 'epoch-1' };
  api.els.languageSelect.value = 'Spanish';
  elements.set('submit', node());
  return { ...api, context, bridge: window.fluentAI };
}

async function run() {
  {
    const h = harness();
    h.state.lessonSession = { lesson: { language: 'Spanish', session_id: 'lesson-1', memory_generation: 'epoch-1' }, quiz: [] };
    h.bridge.submitLesson = async () => ({ ok: true, profile: h.state.profile, results: [], summary: { score: '1/1' } });
    await h.submitQuiz({ preventDefault() {} });
    assert.equal(h.state.lessonSession.completed, true);
    assert.equal(h.context.homeLoads, 0, 'lesson submit does not reload the hidden Home pane');
  }
  {
    const h = harness();
    h.state.conversationSession = { session_id: 'chat-1', language: 'Spanish', memory_generation: 'epoch-1', turns: [] };
    h.els.chatInput.value = 'Me gusta la pizza';
    h.bridge.replyConversation = async () => ({ ok: true, session: { session_id: 'chat-1', turns: [{}] }, tutor_message: '¿Y tú?', turn: { feedback: 'Bien.' }, profile: h.state.profile, logs: [] });
    for (let i = 0; i < 4; i++) {
      h.els.chatInput.value = 'Me gusta la pizza';
      await h.sendConversationReply({ preventDefault() {} });
    }
    assert.equal(h.state.latestTutorMessage, '¿Y tú?');
    assert.equal(h.context.homeLoads, 0, 'chat turns do not reload the hidden Home pane');
  }
  {
    const h = harness();
    h.state.mode = 'conversation'; h.state.callActive = true;
    h.state.realtimeIdentity = Object.freeze({ session_id: 'call-1', language: 'Spanish', memory_generation: 'epoch-1' });
    h.state.realtimeTurns = [{ learner_text: 'hola', tutor_text: 'hi' }];
    h.state.realtimeTopic = { topic: 'greetings' };
    h.bridge.callCheckpoint = async () => ({ ok: true });
    h.bridge.endConversation = async () => ({ ok: true, profile: h.state.profile, post_call_summary: {} });
    h.bridge.discardCallCheckpoint = async () => ({ ok: true });
    assert.equal(await h.endRealtimeCall(), true);
    assert.equal(h.context.homeLoads, 0, 'ending a call does not reload the hidden Home pane');
    await h.showHome();
    assert.equal(h.context.homeLoads, 1, 'showing Home loads the summary exactly once');
  }
  console.log('Renderer home refresh tests passed (3 scenarios).');
}

run().catch((error) => { console.error(error); process.exit(1); });
