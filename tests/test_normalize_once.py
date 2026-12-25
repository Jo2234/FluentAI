"""Hot-path guards: language normalization skips no-op rebuilds; curriculum lookups copy one topic."""

import copy
import json
import random
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fluent_ai import curriculum
from fluent_ai import state as state_module
from fluent_ai.desktop_bridge import conversation_reply, conversation_start, home_summary, lesson_start, lesson_submit, status
from fluent_ai.state import default_state, language_state, load_state, save_state, set_skill_score, set_topic_score


class FakeOpenAIProvider:
    model = "test-model"
    last_error = None
    available = True

    def status(self):
        return "OpenAI enabled: model test-model."

    def enhance_lesson(self, state, lesson):
        enhanced = lesson.copy()
        enhanced["source"] = "openai"
        return enhanced

    def conversation_tutor_reply(self, topic, state, transcript, phase, fallback):
        return fallback

    def evaluate_quiz_answers(self, state, lesson, items):
        return None


def malformed_language_state():
    data = default_state("Spanish")["languages"]["Spanish"]
    data["skills"]["vocabulary"] = 1.5
    data["skills"]["conjugation"] = data["skills"].pop("conjugations")
    data["skills"]["grammar"]["evidence"] = [{"i": index} for index in range(12)]
    data["skills"]["speaking"]["score"] = 7
    data["topic_mastery"]["past tense"] = 0.2
    del data["topic_mastery"]["introductions"]["recall"]
    del data["history"], data["daily_summary"], data["profile"]["xp"]
    data["conversation_memory"]["last_video_object"] = "manzana"
    return data


def mutate(rng, data):
    """Apply one random edit that normalization may or may not need to repair."""
    choice = rng.randrange(9)
    skills, topics = data["skills"], data["topic_mastery"]
    if choice == 0:
        # Container keys stay so later edits can reach them; their contents are mutated below.
        data.pop(rng.choice([key for key in data if key not in ("profile", "skills", "topic_mastery", "conversation_memory")]), None)
    elif choice == 1:
        skills[rng.choice(list(skills))] = rng.choice([0.5, 2, -1, None, "x", True, 0.05, 0.99])
    elif choice == 2:
        skills[rng.choice(list(skills))]["score"] = rng.choice([0.5, 1, 1.2, float("nan"), "0.4", 0.3])
    elif choice == 3:
        record = topics[rng.choice(list(topics))]
        if isinstance(record, dict):
            record[rng.choice(["recognition", "recall", "listening", "review_interval_days", "evidence"])] = rng.choice([0.4, 3, None, []])
    elif choice == 4:
        record = skills[rng.choice(list(skills))]
        if isinstance(record, dict):
            record["evidence"] = [{"n": n} for n in range(rng.choice([0, 8, 9, 20]))]
    elif choice == 5:
        data["conversation_memory"].pop(rng.choice(list(data["conversation_memory"])), None)
    elif choice == 6:
        data["profile"].pop(rng.choice(list(data["profile"])), None)
    elif choice == 7:
        topics["new topic %d" % rng.randrange(5)] = rng.choice([0.7, {"recognition": 0.6}, {"recognition": 2}])
    else:
        data["conversation_memory"]["last_video_object"] = "apple"


class LanguageNormalizationFastPathTests(unittest.TestCase):
    def test_fast_path_matches_full_normalization_for_random_states(self):
        rng = random.Random(1234)
        checked_fast = 0
        for _ in range(400):
            data = default_state("Spanish")["languages"]["Spanish"]
            for _edit in range(rng.randrange(4)):
                mutate(rng, data)
            expected = state_module._normalize_language_state_full(copy.deepcopy(data), "Spanish", "2026-01-01T00:00:00+00:00")
            if state_module._language_state_is_normalized(data):
                checked_fast += 1
                self.assertEqual(json.dumps(data), json.dumps(expected))
            actual = state_module._normalize_language_state(copy.deepcopy(data), "Spanish", "2026-01-01T00:00:00+00:00")
            self.assertEqual(json.dumps(actual), json.dumps(expected))
            # Legacy last_video_object keeps taking the full path, which re-applies it on every call.
            legacy = "last_video_object" in actual["conversation_memory"]
            self.assertEqual(state_module._language_state_is_normalized(actual), not legacy)
        self.assertGreater(checked_fast, 20)

    def test_malformed_language_state_loaded_from_disk_is_normalized(self):
        with TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "progress.json"
            state = default_state("Spanish")
            state["languages"]["Spanish"] = malformed_language_state()
            path.write_text(json.dumps(state), encoding="utf-8")

            loaded = load_state(path, "Spanish")
            data = language_state(loaded, "Spanish")

            self.assertEqual(data["skills"]["vocabulary"]["score"], 0.99)
            self.assertIn("conjugations", data["skills"])
            self.assertNotIn("conjugation", data["skills"])
            self.assertEqual(len(data["skills"]["grammar"]["evidence"]), 8)
            self.assertEqual(data["topic_mastery"]["past tense"]["recall"], 0.2)
            self.assertEqual(data["conversation_memory"]["last_video_context"]["primary_object"], "manzana")
            self.assertEqual(data["profile"]["xp"], 0)
            self.assertEqual(data["history"], [])
            self.assertEqual(data["daily_summary"]["lessons_completed"], 0)
            # Only the legacy key keeps this state off the fast path.
            del data["conversation_memory"]["last_video_object"]
            self.assertTrue(state_module._language_state_is_normalized(data))

    def test_mid_command_corruption_is_still_repaired(self):
        state = default_state("Spanish")
        data = language_state(state)
        data["skills"]["vocabulary"] = 0.5
        data.pop("review_queue")
        repaired = language_state(state)
        self.assertEqual(repaired["skills"]["vocabulary"]["score"], 0.5)
        self.assertEqual(repaired["review_queue"], {})

    def test_replaced_language_dict_is_normalized(self):
        state = default_state("Spanish")
        language_state(state)
        state["languages"]["Spanish"] = {"profile": {"current_level": "B1"}}
        data = language_state(state)
        self.assertEqual(data["profile"]["current_level"], "B1")
        self.assertTrue(state_module._language_state_is_normalized(data))

    def test_no_marker_is_added_or_persisted(self):
        with TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "progress.json"
            save_state(path, default_state("Spanish"))
            state = load_state(path, "Spanish")
            before = json.dumps(state, sort_keys=True)
            for _ in range(3):
                language_state(state)
            self.assertEqual(json.dumps(state, sort_keys=True), before)
            set_skill_score(state, "vocabulary", 0.6)
            set_topic_score(state, "cafe orders", 0.7)
            save_state(path, state)
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r'"_[^"]*":', text))
            self.assertEqual(set(json.loads(text)["languages"]["Spanish"]), set(state["languages"]["Spanish"]))


class BridgeOutputEquivalenceTests(unittest.TestCase):
    """Bridge outputs and written files match a run that always takes the full normalization path."""

    TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}(\+00:00|Z)?)?|\d{8}T\d{6}(Z|\+0000)|\d{8}_\d{6}|evt_\d{8}|[0-9a-f]{64}|[0-9a-f]{32}")

    def run_sequence(self, tmpdir, initial):
        path = Path(tmpdir) / "progress.json"
        path.write_text(json.dumps(initial), encoding="utf-8")
        base = {"state_path": str(path), "language": "Spanish"}
        outputs = []

        def record(result):
            outputs.append(self.TIMESTAMP.sub("<T>", json.dumps(result, sort_keys=True, default=str)))
            outputs.append(self.TIMESTAMP.sub("<T>", path.read_text(encoding="utf-8")))
            return result

        with patch("fluent_ai.desktop_bridge.OpenAIProvider", FakeOpenAIProvider):
            random.seed(7)
            record(status(dict(base)))
            record(home_summary(dict(base)))
            started = record(lesson_start(dict(base)))
            answers = [question.get("answer", "") for question in started["quiz"]]
            record(lesson_submit({**base, "lesson": started["lesson"], "quiz": started["quiz"], "answers": answers, "session_id": started["lesson"].get("session_id")}))
            call = record(conversation_start(dict(base)))
            record(conversation_reply({**base, "session": call["session"], "message": "Me gusta la pizza", "tutor_message": call["tutor_message"]}))
        return outputs

    def test_outputs_match_full_normalization(self):
        for name, language_data in (("default", None), ("malformed", malformed_language_state())):
            initial = default_state("Spanish")
            if language_data is not None:
                initial["languages"]["Spanish"] = language_data
            with self.subTest(state=name), TemporaryDirectory() as fast_dir, TemporaryDirectory() as full_dir:
                fast = self.run_sequence(fast_dir, copy.deepcopy(initial))
                with patch.object(state_module, "_language_state_is_normalized", return_value=False):
                    full = self.run_sequence(full_dir, copy.deepcopy(initial))
                self.assertEqual(len(fast), len(full))
                for index, (left, right) in enumerate(zip(fast, full)):
                    self.assertEqual(left.replace(fast_dir, "<D>"), right.replace(full_dir, "<D>"), index)


class LessonTopicAccessorTests(unittest.TestCase):
    def test_lesson_topic_returns_independent_copies(self):
        for language in ("Spanish", "French", "Hindi"):
            bank = curriculum.lesson_bank(language)
            self.assertEqual(curriculum.lesson_topics(language), frozenset(bank))
            topic = sorted(bank)[0]
            first = curriculum.lesson_topic(language, topic)
            self.assertEqual(first, bank[topic])
            first["vocabulary"].append(("mutated", "mutated"))
            first["answers"]["mc"] = "mutated"
            second = curriculum.lesson_topic(language, topic)
            self.assertEqual(second, bank[topic])
            self.assertIsNot(first, second)
            self.assertEqual(curriculum.lesson_bank(language)[topic], bank[topic])
            self.assertIsNone(curriculum.lesson_topic(language, "no such topic"))

    def test_topic_lesson_returns_independent_copies(self):
        lesson = curriculum.topic_lesson("Spanish", "A1", "introductions")
        lesson["vocabulary"].clear()
        again = curriculum.topic_lesson("Spanish", "A1", "introductions")
        self.assertTrue(again["vocabulary"])
        self.assertEqual(again, curriculum.lesson_bank("Spanish")["introductions"])


if __name__ == "__main__":
    unittest.main()
