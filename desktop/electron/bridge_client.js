// Persistent bridge client: one long-lived `desktop_bridge serve` child answers
// light, local-only commands over newline-delimited JSON. Every failure rejects
// the call so main.js can fall back to the spawn-per-call bridge.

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

class PersistentBridge {
  constructor({ spawnServer, enabled = true, timeoutMs = 10000, maxFailures = 3, log = console.log, commands = PERSISTENT_COMMANDS }) {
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
    this.log(`[Bridge] Persistent bridge server starting (pid ${child.pid ?? "?"}).`);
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
    const child = this.start();
    if (!child) {
      return Promise.reject(new Error("persistent bridge unavailable"));
    }
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this._abort(child, `${command} timed out after ${this.timeoutMs}ms`);
      }, this.timeoutMs);
      this.pending.set(id, { resolve, reject, timer, command, child });
      try {
        child.stdin.write(JSON.stringify({ id, command, payload, env }) + "\n");
      } catch (error) {
        this._abort(child, `write failed: ${error.message}`);
      }
    });
  }

  stop() {
    this.stopped = true;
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
    this.log("[Bridge] Persistent bridge server stopped.");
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
      entry.reject(error);
    }
  }

  _recordFailure(reason) {
    this.failures += 1;
    if (this.failures >= this.maxFailures) {
      this.enabled = false;
      this.log(`[Bridge] Persistent bridge failed (${reason}); disabled for this session after ${this.failures} failures. Using spawn-per-call.`);
    } else {
      this.log(`[Bridge] Persistent bridge failed (${reason}); will restart on next light call.`);
    }
  }
}

function persistentBridgeEnabled(env = process.env) {
  return env.FLUENTAI_PERSISTENT_BRIDGE !== "0";
}

module.exports = { PersistentBridge, PERSISTENT_COMMANDS, persistentBridgeEnabled };
