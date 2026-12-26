"""Persistent `desktop_bridge serve` mode: protocol, env isolation, and cross-process state; no network."""
import io
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fluent_ai import desktop_bridge as bridge

ROOT = Path(__file__).resolve().parents[1]


def _child_env(**extra):
    env = {key: value for key, value in os.environ.items() if not key.startswith("OPENAI_")}
    env["PYTHONPATH"] = str(ROOT)
    env.update(extra)
    return env


class ServeProcess:
    """A real `python -m fluent_ai.desktop_bridge serve` child driven over pipes."""

    def __init__(self, cwd, args=("-m", "fluent_ai.desktop_bridge", "serve")):
        self.proc = subprocess.Popen(
            [sys.executable, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
            env=_child_env(),
        )
        self.next_id = 0

    def call(self, command, payload, env=None):
        self.next_id += 1
        request = {"id": self.next_id, "command": command, "payload": payload, "env": env or {"OPENAI_API_KEY": None}}
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        response = json.loads(line)
        assert response["id"] == self.next_id, response
        return response

    def close(self):
        self.proc.stdin.close()
        stderr = self.proc.stderr.read()
        self.proc.wait(timeout=10)
        self.proc.stdout.close()
        self.proc.stderr.close()
        return stderr


def spawn_call(command, payload, cwd, **env):
    out = subprocess.run(
        [sys.executable, "-m", "fluent_ai.desktop_bridge", command],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=cwd,
        env=_child_env(**env),
        timeout=60,
    )
    return json.loads(out.stdout)


class ServeModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state_path = str(self.dir / "progress.json")
        self.server = ServeProcess(self.dir)

    def tearDown(self):
        if self.server.proc.poll() is None:
            self.server.close()
        self.tmp.cleanup()

    def test_one_process_serves_many_requests_identically_to_spawn(self):
        payload = {"state_path": self.state_path, "language": "Spanish"}
        first = self.server.call("onboarding_status", payload)["result"]
        self.assertTrue(first["is_first_launch"])
        for command in ("status", "home_summary", "session_checkpoints", "memory_inspect", "onboarding_status"):
            served = self.server.call(command, payload)["result"]
            spawned = spawn_call(command, payload, self.dir)
            self.assertTrue(served["ok"], command)
            self.assertEqual(served, spawned, command)
        self.assertIsNone(self.server.proc.poll())

    def test_model_server_serves_model_commands_and_refuses_the_rest(self):
        model = ServeProcess(self.dir, args=("-m", "fluent_ai.desktop_bridge", "serve-model"))
        try:
            for command in ("memory_delete_all", "memory_export", "validate_key", "onboarding_submit", "status"):
                response = model.call(command, {"state_path": self.state_path})
                self.assertNotIn("result", response)
                self.assertIn("not served", response["error"])
            # No key: the command runs and returns its normal "OpenAI required" result.
            response = model.call("lesson_start", {"state_path": self.state_path, "language": "Spanish"})
            self.assertEqual(response["result"], spawn_call("lesson_start", {"state_path": self.state_path, "language": "Spanish"}, self.dir))
            self.assertFalse(response["result"]["ok"])
        finally:
            model.close()

    def test_model_server_runs_a_lesson_with_a_mocked_provider(self):
        class FakeProvider:
            model = "test-model"
            last_error = None
            available = True
            api_key = "sk-test"

            def status(self):
                return "OpenAI enabled: model test-model."

            def enhance_lesson(self, state, lesson):
                return {**lesson, "source": "openai"}

            def evaluate_quiz_answers(self, state, lesson, items):
                return None

        allowed = bridge.MODEL_SERVE_COMMANDS
        payload = {"state_path": self.state_path, "language": "Spanish"}
        with patch("fluent_ai.desktop_bridge.OpenAIProvider", FakeProvider):
            start = bridge.handle_serve_request(json.dumps({"id": 1, "command": "lesson_start", "payload": payload}), allowed)["result"]
            answers = [question["answer"] for question in start["quiz"]]
            submit = bridge.handle_serve_request(
                json.dumps({"id": 2, "command": "lesson_submit", "payload": {**payload, "lesson": start["lesson"], "quiz": start["quiz"], "answers": answers}}),
                allowed,
            )
        self.assertEqual(submit["id"], 2)
        self.assertTrue(submit["result"]["ok"], submit)
        self.assertGreater(submit["result"]["profile"]["xp"], 0)

    def test_model_and_network_commands_are_refused(self):
        for command in ("lesson_start", "lesson_submit", "conversation_reply", "phrase_audio", "validate_key", "nope"):
            response = self.server.call(command, {"state_path": self.state_path})
            self.assertNotIn("result", response)
            self.assertIn("not served", response["error"])
        self.server.proc.stdin.write("{not json\n")
        self.server.proc.stdin.flush()
        self.assertIn("Malformed request", json.loads(self.server.proc.stdout.readline())["error"])
        self.assertTrue(self.server.call("status", {"state_path": self.state_path})["result"]["ok"])

    def test_command_error_returns_spawn_error_shape_and_server_survives(self):
        bad = {"state_path": self.state_path, "lesson": "not-a-dict"}
        served = self.server.call("lesson_checkpoint", bad)["result"]
        self.assertEqual(served, spawn_call("lesson_checkpoint", bad, self.dir))
        self.assertFalse(served["ok"])
        self.assertTrue(served["error"].startswith("AttributeError: "))
        self.assertTrue(self.server.call("status", {"state_path": self.state_path})["result"]["ok"])

    def test_request_env_is_applied_then_restored(self):
        payload = {"state_path": self.state_path}
        keyed = self.server.call("status", payload, env={"OPENAI_API_KEY": "sk-test-not-real-0000"})["result"]
        self.assertNotIn("OPENAI_API_KEY is not set", keyed["profile"]["openai_status"])
        self.assertNotIn("sk-test-not-real", json.dumps(keyed))
        removed = self.server.call("status", payload)["result"]
        self.assertIn("OPENAI_API_KEY is not set", removed["profile"]["openai_status"])

    def test_dotenv_written_into_environ_does_not_stick(self):
        dotenv = self.dir / ".env"
        dotenv.write_text("OPENAI_API_KEY=sk-dotenv-not-real-0000\n", encoding="utf-8")
        payload = {"state_path": self.state_path}
        self.assertNotIn("is not set", self.server.call("status", payload)["result"]["profile"]["openai_status"])
        dotenv.unlink()
        self.assertIn("is not set", self.server.call("status", payload)["result"]["profile"]["openai_status"])

    def test_state_written_by_another_process_is_seen(self):
        payload = {"state_path": self.state_path, "language": "Spanish"}
        self.assertIsNone(self.server.call("session_checkpoints", payload)["result"]["checkpoints"]["lesson"])
        written = spawn_call(
            "lesson_checkpoint",
            {**payload, "lesson": {"session_id": "external-1", "topic": "food"}, "quiz": [], "answers": ["hola"]},
            self.dir,
        )
        self.assertTrue(written["ok"])
        seen = self.server.call("session_checkpoints", payload)["result"]["checkpoints"]["lesson"]
        self.assertEqual(seen["session_id"], "external-1")
        self.server.call("lesson_checkpoint_discard", {**payload, "session_id": "external-1"})
        self.assertIsNone(spawn_call("session_checkpoints", payload, self.dir)["checkpoints"]["lesson"])

    def test_stray_python_and_native_stdout_never_corrupt_protocol(self):
        self.server.close()
        script = (
            "import os, sys\n"
            "from fluent_ai import desktop_bridge as d\n"
            "def noisy(payload):\n"
            "    print('stray python print')\n"
            "    os.write(1, b'stray native write\\n')\n"
            "    return {'ok': True}\n"
            "d.COMMANDS['status'] = noisy\n"
            "sys.argv = ['fluentai-bridge', 'serve']\n"
            "d.main()\n"
        )
        self.server = ServeProcess(self.dir, args=("-c", script))
        for _ in range(2):
            self.assertEqual(self.server.call("status", {})["result"], {"ok": True})
        stderr = self.server.close()
        self.assertIn("stray python print", stderr)
        self.assertIn("stray native write", stderr)


class ServeInProcessTests(unittest.TestCase):
    def test_env_mutation_by_command_is_rolled_back(self):
        def mutating(payload):
            os.environ["FLUENTAI_SERVE_TEST_LEAK"] = "1"
            return {"ok": True, "key": os.environ.get("OPENAI_API_KEY")}

        stdin = io.StringIO(
            json.dumps({"id": 1, "command": "status", "env": {"OPENAI_API_KEY": "sk-a"}}) + "\n"
            + json.dumps({"id": 2, "command": "status", "env": {"OPENAI_API_KEY": None}}) + "\n"
        )
        stdout = io.StringIO()
        with patch.dict(bridge.COMMANDS, {"status": mutating}), patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENAI_API_KEY", None)
            before = dict(os.environ)
            with patch("sys.stderr", io.StringIO()):
                self.assertEqual(bridge.serve(stdin, stdout), 0)
            self.assertEqual(dict(os.environ), before)
        lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual([line["result"]["key"] for line in lines], ["sk-a", None])

    def test_allowlist_matches_desktop_client(self):
        source = (ROOT / "desktop" / "electron" / "bridge_client.js").read_text(encoding="utf-8")
        block = re.search(r"PERSISTENT_COMMANDS = new Set\(\[(.*?)\]\)", source, re.S).group(1)
        self.assertEqual(set(re.findall(r'"([a-z_]+)"', block)), set(bridge.SERVE_COMMANDS))
        self.assertTrue(bridge.SERVE_COMMANDS <= set(bridge.COMMANDS))
        model_block = re.search(r"MODEL_COMMANDS = new Set\(\[(.*?)\]\)", source, re.S).group(1)
        self.assertEqual(set(re.findall(r'"([a-z_]+)"', model_block)), set(bridge.MODEL_SERVE_COMMANDS))
        self.assertTrue(bridge.MODEL_SERVE_COMMANDS <= set(bridge.COMMANDS))
        self.assertFalse(bridge.MODEL_SERVE_COMMANDS & bridge.SERVE_COMMANDS)


if __name__ == "__main__":
    unittest.main()
