// Persistent bridge client: a long-lived `desktop_bridge serve` child answers
// commands over newline-delimited JSON. main.js runs two: one for light,
// local-only commands and one (`serve-model`) for model and network commands.
// A failure before a request is sent rejects the call so main.js can fall back
// to the spawn-per-call bridge.

// Keep in sync with SERVE_COMMANDS in fluent_ai/desktop_bridge.py. Each command
// only reads/writes local state; anything that can call a model or the network
// stays on spawn-per-call.
const PERSISTENT_COMMANDS = new Set([
  "onboarding_status",
  "status",
  "home_summary",
  "session_checkpoints",
  "memory_inspect",
  "lesson_checkpoint",
  "lesson_checkpoint_discard",
  "call_checkpoint",
  "call_checkpoint_discard"
]);

// Keep in sync with MODEL_SERVE_COMMANDS in fluent_ai/desktop_bridge.py.
const MODEL_COMMANDS = new Set([
  "lesson_start",
  "lesson_submit",
  "conversation_start",
  "conversation_reply",
  "conversation_end",
  "vision_analyze_frame",
  "phrase_audio",
  "realtime_client_secret",
  "call_checkpoint_summarize"
]);

class PersistentBridge {
  // busyFallback: reject (so the caller spawns) instead of queueing behind a running request.
  // retrySent: false resolves an error result for a request already sent when the server
  //   fails, instead of rejecting into a fallback that would run a non-idempotent command twice.
  // idleMs: close the server after this long without requests (0 keeps it running).
  constructor({
    spawnServer, enabled = true, timeoutMs = 10000, maxFailures = 3, log = console.log, commands = PERSISTENT_COMMANDS,
    busyFallback = false, retrySent = true, idleMs = 0, name = "Persistent bridge"
  }) {
    this.spawnServer = spawnServer;
    this.enabled = Boolean(enabled);
    this.timeoutMs = timeoutMs;
    this.maxFailures = maxFailures;
    this.log = log;
    this.commands = commands;
    this.failures = 0;
    this.child = null;
    this.pending = new Map();
    this.buffer = "";
    this.nextId = 1;
    this.stopped = false;
    this.busyFallback = busyFallback;
    this.retrySent = retrySent;
    this.idleMs = idleMs;
    this.idleTimer = null;
    this.name = name;
  }

  handles(command) {
    return this.enabled && !this.stopped && this.commands.has(command);
  }

  start() {
    if (this.child || !this.enabled || this.stopped) {
      return this.child;
    }
    let child;
    try {
      child = this.spawnServer();
    } catch (error) {
      this._recordFailure(`could not start server: ${error.message}`);
      return null;
    }
    this.child = child;
    this.buffer = "";
    const startedAt = Date.now();
    this.log(`[Bridge] ${this.name} server starting (pid ${child.pid ?? "?"}).`);
    child.stdout.setEncoding?.("utf8");
    child.stdout.on("data", (chunk) => this._onData(child, chunk));
    child.stderr?.on("data", (chunk) => {
      for (const line of String(chunk).split(/\r?\n/)) {
        if (line.trim()) {
          this.log(`[Bridge] server stderr: ${line}`);
        }
      }
    });
    child.stdin.on("error", (error) => this._abort(child, `stdin error: ${error.message}`));
    child.on("error", (error) => this._abort(child, `process error: ${error.message}`));
    child.on("close", (code, signal) => {
      const uptime = Date.now() - startedAt;
      this._abort(child, `server exited (code ${code}, signal ${signal}) after ${uptime}ms`, { expected: this.stopped });
    });
    return child;
  }

  request(command, payload, env = {}) {
    if (!this.handles(command)) {
      return Promise.reject(new Error(`command ${command} is not routed to the persistent bridge`));
    }
    if (this.busyFallback && this.pending.size > 0) {
      return Promise.reject(new Error("persistent bridge busy"));
    }
    clearTimeout(this.idleTimer);
    const child = this.start();
    if (!child) {
      return Promise.reject(new Error("persistent bridge unavailable"));
    }
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this._abort(child, `${command} timed out after ${this.timeoutMs}ms`);
      }, this.timeoutMs);
      const entry = { resolve, reject, timer, command, child, sent: false };
      this.pending.set(id, entry);
      try {
        child.stdin.write(JSON.stringify({ id, command, payload, env }) + "\n");
        entry.sent = true;
      } catch (error) {
        this._abort(child, `write failed: ${error.message}`);
      }
    });
  }

  stop() {
    this.stopped = true;
    clearTimeout(this.idleTimer);
    const child = this.child;
    if (!child) {
      return;
    }
    this._rejectAll(child, new Error("persistent bridge stopped"));
    this.child = null;
    try {
      child.stdin.end();
    } catch (_error) {
      // already closed
    }
    try {
      child.kill();
    } catch (_error) {
      // already exited
    }
    this.log(`[Bridge] ${this.name} server stopped.`);
  }

  _scheduleIdle(child) {
    if (!this.idleMs || this.pending.size > 0) {
      return;
    }
    clearTimeout(this.idleTimer);
    this.idleTimer = setTimeout(() => {
      if (child !== this.child || this.pending.size > 0) {
        return;
      }
      this.child = null;
      this.buffer = "";
      try {
        child.stdin.end();
      } catch (_error) {
        // already closed
      }
      this.log(`[Bridge] ${this.name} server closed after ${this.idleMs}ms idle.`);
    }, this.idleMs);
    this.idleTimer.unref?.();
  }

  _onData(child, chunk) {
    if (child !== this.child) {
      return;
    }
    this.buffer += String(chunk);
    let index;
    while ((index = this.buffer.indexOf("\n")) >= 0) {
      const line = this.buffer.slice(0, index);
      this.buffer = this.buffer.slice(index + 1);
      if (!line.trim()) {
        continue;
      }
      let message;
      try {
        message = JSON.parse(line);
      } catch (_error) {
        this._abort(child, "malformed response line");
        return;
      }
      const entry = message && this.pending.get(message.id);
      if (!entry) {
        this._abort(child, "response did not match a pending request");
        return;
      }
      this.pending.delete(message.id);
      clearTimeout(entry.timer);
      if (message.error || !message.result || typeof message.result !== "object") {
        // Protocol refusal (e.g. command not served): fall back for this call only.
        entry.reject(new Error(`server refused ${entry.command}: ${message.error || "missing result"}`));
        continue;
      }
      entry.resolve(message.result);
    }
    this._scheduleIdle(child);
  }

  _abort(child, reason, { expected = false } = {}) {
    if (child !== this.child) {
      return;
    }
    this.child = null;
    this.buffer = "";
    this._rejectAll(child, new Error(reason));
    try {
      child.kill("SIGKILL");
    } catch (_error) {
      // already exited
    }
    if (!expected) {
      this._recordFailure(reason);
    }
  }

  _rejectAll(child, error) {
    for (const [id, entry] of this.pending) {
      if (entry.child !== child) {
        continue;
      }
      clearTimeout(entry.timer);
      this.pending.delete(id);
      if (entry.sent && !this.retrySent) {
        entry.resolve({ ok: false, error: `Agent process failed: ${error.message}` });
      } else {
        entry.reject(error);
      }
    }
  }

  _recordFailure(reason) {
    this.failures += 1;
    if (this.failures >= this.maxFailures) {
      this.enabled = false;
      this.log(`[Bridge] ${this.name} failed (${reason}); disabled for this session after ${this.failures} failures. Using spawn-per-call.`);
    } else {
      this.log(`[Bridge] ${this.name} failed (${reason}); will restart on the next call.`);
    }
  }
}

function persistentBridgeEnabled(env = process.env) {
  return env.FLUENTAI_PERSISTENT_BRIDGE !== "0";
}

module.exports = { PersistentBridge, PERSISTENT_COMMANDS, MODEL_COMMANDS, persistentBridgeEnabled };
