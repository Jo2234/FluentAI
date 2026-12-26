const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { PersistentBridge, PERSISTENT_COMMANDS, MODEL_COMMANDS, persistentBridgeEnabled } = require("../desktop/electron/bridge_client");

// Fake `desktop_bridge serve` child: records request lines; tests answer them.
function fakeChild() {
  const child = new EventEmitter();
  child.pid = 4242;
  child.killed = [];
  child.requests = [];
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.stdin = new EventEmitter();
  child.stdin.write = (line) => {
    for (const part of String(line).split("\n").filter(Boolean)) {
      child.requests.push(JSON.parse(part));
    }
    return true;
  };
  child.stdin.end = () => {};
  child.kill = (signal) => {
    child.killed.push(signal || "SIGTERM");
  };
  child.reply = (request, result) => child.stdout.emit("data", JSON.stringify({ id: request.id, result }) + "\n");
  return child;
}

function harness(options = {}) {
  const children = [];
  const logs = [];
  const bridge = new PersistentBridge({
    spawnServer: () => {
      if (options.spawnThrows) {
        throw new Error("ENOENT");
      }
      const child = fakeChild();
      children.push(child);
      return child;
    },
    log: (line) => logs.push(line),
    timeoutMs: options.timeoutMs || 1000,
    maxFailures: options.maxFailures || 3,
    enabled: options.enabled ?? true,
    ...(options.model ? { name: "Model bridge", commands: MODEL_COMMANDS, busyFallback: true, retrySent: false, idleMs: options.idleMs || 0 } : {})
  });
  return { bridge, children, logs };
}

const tick = () => new Promise((resolve) => setImmediate(resolve));

async function main() {
  // Routing: only the light allowlist; model/network commands never routed.
  {
    const { bridge } = harness();
    for (const command of ["onboarding_status", "status", "home_summary", "lesson_checkpoint", "call_checkpoint"]) {
      assert(bridge.handles(command), command);
    }
    for (const command of [
      "lesson_start", "lesson_submit", "conversation_start", "conversation_reply", "conversation_end",
      "phrase_audio", "realtime_client_secret", "vision_analyze_frame", "validate_key", "placement_start",
      "placement_submit", "onboarding_submit", "call_checkpoint_summarize", "memory_export",
      "memory_reset_language", "memory_delete_all"
    ]) {
      assert(!bridge.handles(command), command);
      assert(!PERSISTENT_COMMANDS.has(command), command);
    }
    assert.equal(persistentBridgeEnabled({ FLUENTAI_PERSISTENT_BRIDGE: "0" }), false);
    assert.equal(persistentBridgeEnabled({}), true);
    assert.equal(harness({ enabled: false }).bridge.handles("status"), false);
  }

  // Several requests share one child; responses match by id, even out of order; env is per request.
  {
    const { bridge, children } = harness();
    const first = bridge.request("status", { state_path: "/x" }, { OPENAI_API_KEY: "sk-one" });
    const second = bridge.request("home_summary", { state_path: "/x" }, { OPENAI_API_KEY: null });
    assert.equal(children.length, 1);
    const [a, b] = children[0].requests;
    assert.deepEqual(a, { id: a.id, command: "status", payload: { state_path: "/x" }, env: { OPENAI_API_KEY: "sk-one" } });
    assert.equal(b.env.OPENAI_API_KEY, null);
    children[0].reply(b, { ok: true, which: "home" });
    children[0].reply(a, { ok: true, which: "status" });
    assert.deepEqual(await first, { ok: true, which: "status" });
    assert.deepEqual(await second, { ok: true, which: "home" });
    // Responses split across chunks are reassembled.
    const third = bridge.request("status", {});
    const line = JSON.stringify({ id: children[0].requests[2].id, result: { ok: true, n: 3 } }) + "\n";
    children[0].stdout.emit("data", line.slice(0, 7));
    children[0].stdout.emit("data", line.slice(7));
    assert.deepEqual(await third, { ok: true, n: 3 });
    assert.equal(bridge.failures, 0);
  }

  // Child death rejects every pending request (caller falls back) and the next call restarts.
  {
    const { bridge, children, logs } = harness();
    const pending = [bridge.request("status", {}), bridge.request("home_summary", {})];
    children[0].emit("close", null, "SIGKILL");
    for (const promise of pending) {
      await assert.rejects(promise, /server exited/);
    }
    assert.equal(bridge.failures, 1);
    const next = bridge.request("status", {});
    assert.equal(children.length, 2);
    children[1].reply(children[1].requests[0], { ok: true });
    assert.deepEqual(await next, { ok: true });
    assert(logs.some((line) => line.startsWith("[Bridge] Persistent bridge failed")));
  }

  // Malformed line and unknown id kill the child and reject.
  {
    const { bridge, children } = harness();
    const pending = bridge.request("status", {});
    children[0].stdout.emit("data", "not json\n");
    await assert.rejects(pending, /malformed response line/);
    assert.deepEqual(children[0].killed, ["SIGKILL"]);
    const again = bridge.request("status", {});
    children[1].stdout.emit("data", JSON.stringify({ id: 999, result: { ok: true } }) + "\n");
    await assert.rejects(again, /did not match/);
  }

  // A protocol refusal rejects only that call and keeps the child.
  {
    const { bridge, children } = harness();
    const refused = bridge.request("status", {});
    children[0].stdout.emit("data", JSON.stringify({ id: children[0].requests[0].id, error: "Command is not served" }) + "\n");
    await assert.rejects(refused, /server refused status/);
    assert.equal(bridge.failures, 0);
    assert.deepEqual(children[0].killed, []);
  }

  // Timeout kills the child and rejects; stdin/process errors do too.
  {
    const { bridge, children } = harness({ timeoutMs: 20 });
    await assert.rejects(bridge.request("lesson_checkpoint", {}), /timed out after 20ms/);
    assert.deepEqual(children[0].killed, ["SIGKILL"]);
    const write = bridge.request("status", {});
    children[1].stdin.emit("error", new Error("EPIPE"));
    await assert.rejects(write, /stdin error: EPIPE/);
    // Third failure disables the server for the session.
    const third = bridge.request("status", {});
    children[2].emit("error", new Error("spawn failed"));
    await assert.rejects(third, /process error/);
    assert.equal(bridge.handles("status"), false);
    await assert.rejects(bridge.request("status", {}), /not routed/);
    assert.equal(children.length, 3);
  }

  // Spawn throwing counts as a failure and rejects without crashing.
  {
    const { bridge } = harness({ spawnThrows: true, maxFailures: 2 });
    await assert.rejects(bridge.request("status", {}), /unavailable/);
    await assert.rejects(bridge.request("status", {}), /unavailable/);
    assert.equal(bridge.handles("status"), false);
  }

  // stop() rejects pending requests, ends the child, and is not counted as a failure.
  {
    const { bridge, children, logs } = harness();
    const pending = bridge.request("status", {});
    bridge.stop();
    await assert.rejects(pending, /stopped/);
    children[0].emit("close", 0, null);
    await tick();
    assert.equal(bridge.failures, 0);
    assert.equal(bridge.handles("status"), false);
    assert(logs.includes("[Bridge] Persistent bridge server stopped."));
  }

  // Model lane: busy hands the call back (caller spawns) instead of queueing.
  {
    const { bridge, children } = harness({ model: true });
    assert(bridge.handles("lesson_submit")); assert(!bridge.handles("status")); assert(!bridge.handles("memory_delete_all"));
    const first = bridge.request("lesson_start", {}, {});
    await assert.rejects(bridge.request("vision_analyze_frame", {}, {}), /busy/);
    assert.equal(children[0].requests.length, 1, "the busy request was never sent");
    children[0].reply(children[0].requests[0], { ok: true, n: 1 });
    assert.deepEqual(await first, { ok: true, n: 1 });
    const second = bridge.request("vision_analyze_frame", {}, {});
    children[0].reply(children[0].requests[1], { ok: true, n: 2 });
    assert.deepEqual(await second, { ok: true, n: 2 });
    assert.equal(children.length, 1, "one warm process serves sequential model calls");
  }
  // Model lane: a crash or timeout after sending resolves an error and never retries the write.
  {
    const { bridge, children } = harness({ model: true });
    const pending = bridge.request("lesson_submit", {}, {});
    children[0].emit("close", null, "SIGKILL");
    const result = await pending;
    assert.equal(result.ok, false); assert.match(result.error, /Agent process failed/);
    const timed = harness({ model: true, timeoutMs: 20 });
    const slow = await timed.bridge.request("conversation_reply", {}, {});
    assert.equal(slow.ok, false); assert.match(slow.error, /timed out/);
    // A refusal means the command never ran, so the caller may still fall back.
    const refused = bridge.request("lesson_start", {}, {});
    children[1].stdout.emit("data", JSON.stringify({ id: children[1].requests[0].id, error: "Command is not served persistently" }) + "\n");
    await assert.rejects(refused, /refused/);
  }
  // Model lane: idle close is not a failure, and the next call starts a fresh server.
  {
    const { bridge, children, logs } = harness({ model: true, idleMs: 10 });
    const pending = bridge.request("phrase_audio", {}, {});
    children[0].reply(children[0].requests[0], { ok: true });
    await pending;
    await new Promise((resolve) => setTimeout(resolve, 30));
    assert(logs.some((line) => line.includes("closed after 10ms idle")));
    children[0].emit("close", 0, null);
    assert.equal(bridge.failures, 0);
    bridge.request("phrase_audio", {}, {});
    assert.equal(children.length, 2);
  }

  console.log("bridge client tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
