"""OPENAI_GRADER_MODEL routes only grading calls; no network."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fluent_ai.openai_provider import OpenAIProvider
from fluent_ai.state import default_state

GRADE = {"score": 0.9, "understandable": True, "correction": None, "incorrect_form": None,
         "corrected_form": None, "error_category": None, "feedback": "Clear reply.", "blocked_meaning": False}


class RecordingClient:
    def __init__(self):
        self.calls = []
        self.responses = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if "Quiz Evaluator Agent" in kwargs["input"]:
            text = json.dumps([{"correct": True, "error_category": None, "feedback": "Good.",
                                "corrected_form": None, "severity": "low", "confidence": 0.9}])
        elif "Conversation Evaluator Agent" in kwargs["input"]:
            text = json.dumps(GRADE)
        else:
            text = "Hola, ¿cómo estás?"
        return SimpleNamespace(output_text=text)


def provider_with(env):
    client = RecordingClient()
    with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test", "OPENAI_MODEL": "gpt-5.5", **env}, clear=False):
        if "OPENAI_GRADER_MODEL" not in env:
            os.environ.pop("OPENAI_GRADER_MODEL", None)
        provider = OpenAIProvider()
    provider._client = client
    return provider, client


class GraderModelTests(unittest.TestCase):
    def run_calls(self, provider):
        state = default_state("Spanish")
        topic = {"topic": "likes and food", "complexity": "beginner", "keywords": ["gusta"]}
        provider.evaluate_quiz_answers(state, {"topic": "food"}, [{"prompt": "x", "answer": "y", "learner": "y"}])
        self.assertEqual(provider.evaluate_conversation_reply(state, topic, "Me gusta la pizza")["score"], 0.9)
        provider.conversation_tutor_reply({**topic, "visual": {}}, state, [], "opening", "Hola")

    def test_default_keeps_every_call_on_the_main_model_with_reasoning(self):
        provider, client = provider_with({})
        self.run_calls(provider)
        self.assertEqual([call["model"] for call in client.calls], ["gpt-5.5"] * 3)
        self.assertTrue(all("reasoning" in call for call in client.calls))
        self.assertEqual(provider.status(), "OpenAI enabled: model gpt-5.5.")

    def test_grader_override_routes_only_grading_and_drops_unsupported_options(self):
        provider, client = provider_with({"OPENAI_GRADER_MODEL": "gpt-4.1-mini"})
        self.run_calls(provider)
        quiz, turn, tutor = client.calls
        self.assertEqual((quiz["model"], turn["model"], tutor["model"]), ("gpt-4.1-mini", "gpt-4.1-mini", "gpt-5.5"))
        self.assertNotIn("reasoning", quiz)
        self.assertNotIn("text", turn)
        self.assertIn("reasoning", tutor)
        self.assertIn("grader gpt-4.1-mini", provider.status())


if __name__ == "__main__":
    unittest.main()
