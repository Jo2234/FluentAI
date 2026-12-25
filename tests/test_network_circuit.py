import importlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import openai

from fluent_ai import openai_provider
from fluent_ai.desktop_bridge import conversation_reply
from fluent_ai.openai_provider import OpenAIProvider

# The SDK's HTTP client is httpx in openai 1.x and httpx2 in 3.x; use whichever it ships.
try:
    httpx = importlib.import_module("httpx2")
except ImportError:
    httpx = importlib.import_module("httpx")

REQUEST = httpx.Request("POST", "https://api.openai.test/v1/responses")
GRADE = json.dumps(
    {
        "score": 0.8,
        "understandable": True,
        "correction": None,
        "incorrect_form": None,
        "corrected_form": None,
        "error_category": None,
        "feedback": "Muy bien.",
        "blocked_meaning": False,
    }
)


def timeout_error():
    return openai.APITimeoutError(request=REQUEST)


def connection_error():
    return openai.APIConnectionError(request=REQUEST)


def status_error(code):
    response = httpx.Response(code, request=REQUEST, headers={"retry-after": "0.01"})
    return openai.APIStatusError("server error", response=response, body=None)


class ScriptedClient:
    """Fake OpenAI client: each responses.create call pops the next scripted outcome."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.responses = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if isinstance(outcome, Exception):
            raise outcome
        if outcome == "grade-or-text":
            outcome = GRADE if "Conversation Evaluator" in kwargs.get("input", "") else "¿Qué comida te gusta?"
        return SimpleNamespace(output_text=outcome)


def provider_with(client):
    provider = OpenAIProvider()
    provider.api_key = "sk-test"
    provider._client = client
    return provider


class NetworkCircuitTests(unittest.TestCase):
    def setUp(self):
        sleep = patch("fluent_ai.openai_provider.time.sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def test_client_uses_short_connect_timeout_and_no_sdk_retries(self):
        provider = OpenAIProvider()
        provider.api_key = "sk-test"
        with patch("openai.OpenAI") as factory:
            provider._load_client()
        kwargs = factory.call_args.kwargs
        self.assertEqual(kwargs["max_retries"], 0)
        self.assertEqual(kwargs["timeout"].read, openai_provider.OPENAI_READ_TIMEOUT_S)
        self.assertEqual(kwargs["timeout"].read, 30.0)
        self.assertEqual(kwargs["timeout"].connect, openai_provider.OPENAI_CONNECT_TIMEOUT_S)

    def test_timeout_is_not_retried_and_short_circuits_later_calls(self):
        client = ScriptedClient([timeout_error(), "never reached"])
        provider = provider_with(client)

        self.assertEqual(provider._text_response("first"), "")
        self.assertEqual(provider._text_response("second"), "")
        self.assertEqual(provider._text_response("third"), "")

        self.assertEqual(client.calls, 1)
        self.assertIn("circuit open", provider.last_error)
        self.assertEqual(len(provider.network_logs), 1)
        self.assertIn("APITimeoutError", provider.network_logs[0])

    def test_connection_errors_keep_sdk_retry_budget_then_open_circuit(self):
        client = ScriptedClient([connection_error()] * 3)
        provider = provider_with(client)

        self.assertEqual(provider._text_response("first"), "")
        self.assertEqual(client.calls, 3)
        self.assertEqual(provider._text_response("second"), "")
        self.assertEqual(client.calls, 3)
        self.assertEqual(len(provider.network_logs), 1)

    def test_transient_connection_error_recovers_without_opening_circuit(self):
        client = ScriptedClient([connection_error(), "hola"])
        provider = provider_with(client)

        self.assertEqual(provider._text_response("first"), "hola")
        self.assertEqual(provider._text_response("second"), "ok")
        self.assertEqual(client.calls, 3)
        self.assertEqual(provider.network_logs, [])

    def test_retryable_status_is_retried_like_sdk_default(self):
        client = ScriptedClient([status_error(500), status_error(429), "hola"])
        provider = provider_with(client)

        self.assertEqual(provider._text_response("prompt"), "hola")
        self.assertEqual(client.calls, 3)
        self.assertEqual(provider.network_logs, [])
        self.sleep.assert_called_with(0.01)

    def test_non_network_errors_do_not_trip_circuit(self):
        client = ScriptedClient([status_error(400), ValueError("bad payload"), "not json", "ok"])
        provider = provider_with(client)

        self.assertEqual(provider._text_response("a"), "")
        self.assertEqual(provider._text_response("b"), "")
        self.assertIsNone(provider.evaluate_conversation_reply(*grade_args()))
        self.assertEqual(provider._text_response("d"), "ok")
        self.assertEqual(client.calls, 4)
        self.assertEqual(provider.network_logs, [])

    def test_circuit_resets_after_cooldown_and_per_provider(self):
        client = ScriptedClient([timeout_error(), "back"])
        provider = provider_with(client)
        with patch("fluent_ai.openai_provider.time.monotonic", return_value=1000.0):
            self.assertEqual(provider._text_response("first"), "")
            self.assertEqual(provider._text_response("blocked"), "")
        self.assertEqual(client.calls, 1)

        # A new provider (one per bridge command / web request) starts with a closed circuit.
        fresh = provider_with(ScriptedClient(["fresh"]))
        self.assertEqual(fresh._text_response("x"), "fresh")

        later = 1000.0 + openai_provider.NETWORK_CIRCUIT_COOLDOWN_S + 1
        with patch("fluent_ai.openai_provider.time.monotonic", return_value=later):
            self.assertEqual(provider._text_response("after cooldown"), "back")
        self.assertEqual(client.calls, 2)

    def test_conversation_reply_on_hanging_network_makes_one_model_call(self):
        client = ScriptedClient([timeout_error()] * 9)
        result = run_conversation_reply(client)

        self.assertTrue(result["ok"])
        self.assertEqual(client.calls, 1)
        self.assertTrue(result["tutor_message"])
        self.assertTrue(any(log.startswith("[Network Agent] APITimeoutError") for log in result["logs"]))
        self.assertIn("[Conversation Orchestrator] Used recovery prompt after empty model response.", result["logs"])

    def test_conversation_reply_on_healthy_network_is_unchanged(self):
        client = ScriptedClient(["grade-or-text"] * 2)
        result = run_conversation_reply(client)

        self.assertTrue(result["ok"])
        self.assertEqual(client.calls, 2)
        self.assertEqual(result["tutor_message"], "¿Qué comida te gusta?")
        self.assertFalse(any("Network Agent" in log or "recovery" in log for log in result["logs"]))
        self.sleep.assert_not_called()


def grade_args():
    from fluent_ai.state import default_state

    return default_state("Spanish"), {"topic": "food", "complexity": "beginner"}, "Me gusta la pizza."


def run_conversation_reply(client):
    class InjectedProvider(OpenAIProvider):
        def __init__(self):
            super().__init__()
            self.api_key = "sk-test"
            self._client = client

    with TemporaryDirectory() as tmpdir, patch("fluent_ai.desktop_bridge.OpenAIProvider", InjectedProvider):
        return conversation_reply(
            {
                "state_path": str(Path(tmpdir) / "progress.json"),
                "language": "Spanish",
                "session": {
                    "topic": {
                        "topic": "food",
                        "complexity": "beginner",
                        "prompt": "¿Qué comida te gusta?",
                        "support": "Me gusta la pizza.",
                        "keywords": ["gusta", "comida"],
                    },
                    "turns": [],
                    "video_on": False,
                    "video_object": None,
                    "max_turns": 4,
                },
                "message": "Me gusta la pizza.",
                "tutor_message": "¿Qué comida te gusta?",
            }
        )


if __name__ == "__main__":
    unittest.main()
