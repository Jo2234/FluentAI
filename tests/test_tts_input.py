"""Phrase audio sends only the phrase as speech input; no network."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from fluent_ai.desktop_bridge import _tts_cache_path
from fluent_ai.openai_provider import OpenAIProvider


class RecordingSpeech:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return type("Audio", (), {"read": lambda self: b"mp3"})()


class TtsInputTests(unittest.TestCase):
    def test_speech_input_is_the_bare_phrase_with_language_in_instructions(self):
        speech = RecordingSpeech()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=False):
            provider = OpenAIProvider()
        provider._client = type("Client", (), {"audio": type("Audio", (), {"speech": speech})()})()
        self.assertEqual(provider.synthesize_speech("  ¿Dónde está   el mercado? ", "Spanish", "alloy"), b"mp3")
        call = speech.calls[0]
        self.assertEqual(call["input"], "¿Dónde está el mercado?")
        self.assertIn("Spanish", call["instructions"])

    def test_cache_key_changed_so_labelled_clips_are_not_replayed(self):
        path = _tts_cache_path(Path("/tmp/cache"), "Spanish", "Hola", "alloy")
        # sha256 of the v1 key {"language":"Spanish","phrase":"Hola","voice":"alloy"}
        import hashlib, json
        v1 = hashlib.sha256(json.dumps({"language": "Spanish", "phrase": "Hola", "voice": "alloy"}, sort_keys=True,
                                       separators=(",", ":")).encode()).hexdigest()
        self.assertNotEqual(path.name, f"{v1}.mp3")
        self.assertEqual(path, _tts_cache_path(Path("/tmp/cache"), "Spanish", "Hola", "alloy"))


if __name__ == "__main__":
    unittest.main()
