"""Regressions found by scripts/learner_stress.py. See docs/notes.md."""
import copy
import io
import json
import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from fluent_ai import agent, curriculum, desktop_bridge as bridge
from fluent_ai.agent import QuizResult, choose_topic_with_reason, current_level, evaluate_answers, generate_lesson, generate_quiz, update_progress
from fluent_ai.conversation import (
    apply_turn_progress,
    asks_for_english_help,
    choose_conversation_topic,
    conversation_topics_for,
    evaluate_reply_with_metadata,
)
from fluent_ai.openai_provider import OpenAIProvider
from fluent_ai.state import (
    add_event,
    conversation_memory,
    default_state,
    language_state,
    load_state,
    profile_state,
    record_mistake,
    record_practice_session,
    review_queue,
    save_state,
)

PAST = "2000-01-01T00:00:00+00:00"
OPINIONS = {"topic": "opinions", "complexity": "intermediate", "support": "Give a reason with porque.", "keywords": ["prefiero", "porque"]}


class FakeProvider:
    available = True
    api_key = "test"
    last_error = None

    def status(self):
        return "fake"

    def enhance_lesson(self, state, lesson):
        return {**copy.deepcopy(lesson), "source": "openai"}


class VoiceGradingProvider(FakeProvider):
    calls = 0

    def evaluate_voice_turns(self, state, topic, turns):
        type(self).calls += 1
        fixed = {"score": 0.5, "understandable": True, "correction": "Yo soy de Canadá.", "incorrect_form": "Yo es de Canadá.",
                 "corrected_form": "Yo soy de Canadá.", "error_category": "wrong_conjugation", "feedback": "Use soy.", "blocked_meaning": False}
        fine = {"score": 0.9, "understandable": True, "correction": None, "incorrect_form": None, "corrected_form": None,
                "error_category": None, "feedback": "Clear.", "blocked_meaning": False}
        return [fixed if "Yo es" in turn["learner_text"] else fine for turn in turns]


def results_for(topic, correct, total=6):
    return [
        QuizResult(prompt=f"Q{i}", expected=f"a{i}", actual=f"a{i}" if i < correct else "x", skill="vocabulary", topic=topic,
                   question_type="fill_blank", correct=i < correct, feedback="")
        for i in range(total)
    ]


def finish(state, correct, total=6):
    lesson = generate_lesson(state)
    update_progress(state, lesson, results_for(lesson["topic"], correct, total))
    return lesson


class VoiceMemoryTests(unittest.TestCase):
    def test_realtime_session_enables_learner_transcription(self):
        """Transcription is off by default in the Realtime API, so no learner turn was ever delivered or saved."""
        sent = {}

        def fake_open(request, **_kwargs):
            sent.update(json.loads(request.data))
            return io.BytesIO(b'{"value": "ek_test"}')

        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}), patch("urllib.request.urlopen", fake_open):
            result = OpenAIProvider().realtime_client_secret(default_state("Spanish"))
        self.assertTrue(result["ok"])
        self.assertTrue(sent["session"]["audio"]["input"]["transcription"]["model"])

    def end_call(self, path, turns, provider, language="Spanish"):
        state = default_state(language)
        profile_state(state)["current_level"] = "B1"
        save_state(path, state)
        goal = conversation_memory(state)["next_speaking_goal"]
        with patch.object(bridge, "OpenAIProvider", provider):
            result = bridge.conversation_end({
                "state_path": str(path), "language": language, "session_id": "call-1",
                "topic": {"topic": "introductions", "complexity": "live conversation", "support": f"Model answer: {goal}", "keywords": []},
                "turns": [{"tutor_text": "?", "learner_text": text} for text in turns],
            })
        return result, language_state(load_state(path, language), language)

    def test_voice_errors_are_graded_and_remembered(self):
        VoiceGradingProvider.calls = 0
        with TemporaryDirectory() as tmp:
            result, data = self.end_call(Path(tmp) / "progress.json", ["Me llamo Tom.", "Yo es de Canadá."], VoiceGradingProvider)
        self.assertTrue(result["ok"])
        self.assertEqual(VoiceGradingProvider.calls, 1, "one model request per call, not one per turn")
        self.assertEqual([m["corrected_form"] for m in data["mistake_memory"].values()], ["Yo soy de Canadá."])

    def test_voice_grader_makes_one_bounded_request_and_checks_the_reply(self):
        grade = {"score": 0.9, "understandable": True, "correction": None, "incorrect_form": None, "corrected_form": None,
                 "error_category": None, "feedback": "Clear.", "blocked_meaning": False}
        turns = [{"tutor_text": "?", "learner_text": "Me llamo Tom."}, {"tutor_text": "?", "learner_text": "Soy de Canadá."}]
        provider = OpenAIProvider()
        provider.api_key = "sk-test"
        client = provider._client = MagicMock()
        create = client.with_options.return_value.responses.create
        create.return_value.output_text = json.dumps([grade, {"score": 7}])
        self.assertEqual([bool(g) for g in provider.evaluate_voice_turns(default_state("Spanish"), {"topic": "introductions"}, turns)], [True, False])
        self.assertEqual(create.call_count, 1)
        self.assertEqual(client.with_options.call_args.kwargs, {"timeout": 15, "max_retries": 0})
        create.return_value.output_text = json.dumps([grade])
        self.assertIsNone(provider.evaluate_voice_turns(default_state("Spanish"), {"topic": "introductions"}, turns))

    def test_ungraded_voice_call_does_not_invent_corrections(self):
        with TemporaryDirectory() as tmp:
            result, data = self.end_call(Path(tmp) / "progress.json", ["Aprendo más hablando con gente.", "No sé"], FakeProvider)
        self.assertEqual(result["post_call_summary"]["turn_count"], 2)
        self.assertEqual(data["mistake_memory"], {}, "an English speaking goal is not a corrected sentence")
        self.assertEqual(data["conversation_memory"]["missed_phrases"], [])

    def test_french_call_summary_does_not_offer_a_spanish_phrase(self):
        with TemporaryDirectory() as tmp:
            result, _ = self.end_call(Path(tmp) / "progress.json", ["Je m'appelle Tom."], FakeProvider, "French")
        self.assertNotIn("Puedes responder", json.dumps(result["post_call_summary"], ensure_ascii=False))


class LocalFallbackGradingTests(unittest.TestCase):
    def grade(self, text, topic, level="A1", language="Spanish"):
        state = default_state(language)
        profile_state(state)["current_level"] = level
        return evaluate_reply_with_metadata(topic, text, state)

    def test_correct_replies_without_keywords_are_not_corrected(self):
        intro = {"topic": "introductions", "support": "Model answer: Me llamo Ana.", "keywords": ["me", "llamo", "soy"]}
        for text in ("Mi hermano se llama Juan.", "No, señor.", "No se habla lo suficiente de los residuos."):
            with self.subTest(text=text):
                self.assertIsNone(self.grade(text, intro)[2])
        self.assertIsNone(self.grade("Aprendo más hablando con gente.", OPINIONS, "B1")[2])

    def test_non_answers_still_get_the_model_sentence(self):
        weather = {"topic": "weather", "support": "Model answer: Hace sol.", "keywords": ["hace", "sol"]}
        for text in ("No sé", "No se todavia", "I don't know"):
            with self.subTest(text=text):
                self.assertEqual(self.grade(text, weather)[2], "Hace sol.")
        hindi = {"topic": "weather", "support": "Model answer: आज धूप है।", "keywords": ["धूप"]}
        self.assertEqual(self.grade("मुझे नहीं पता", hindi, language="Hindi")[2], "आज धूप है।")

    def test_teaching_note_is_never_stored_as_a_correction(self):
        self.assertIsNone(self.grade("No sé", OPINIONS, "B1")[2])

    def test_ordinary_sentence_with_otra_vez_is_not_a_help_request(self):
        self.assertFalse(asks_for_english_help("Ayer fui otra vez al mercado con mi hermana"))
        self.assertTrue(asks_for_english_help("¿Otra vez, por favor?"))


class LevelTests(unittest.TestCase):
    def test_placed_level_survives_a_good_first_lesson(self):
        state = default_state("Spanish")
        profile_state(state)["current_level"] = "B1"
        finish(state, 5)
        self.assertEqual(current_level(state), "B1")

    def test_level_moves_one_step_on_sustained_evidence(self):
        state = default_state("Spanish")
        profile_state(state)["current_level"] = "B1"
        for _ in range(5):
            finish(state, 6)
        self.assertEqual(current_level(state), "B2")
        for _ in range(5):
            finish(state, 2)
        self.assertEqual(current_level(state), "B1")

    def test_mixed_results_do_not_change_level(self):
        state = default_state("Spanish")
        for _ in range(12):
            finish(state, 4)
        self.assertEqual(current_level(state), "A1")


class RepetitionTests(unittest.TestCase):
    def test_ordinary_learner_is_not_locked_to_one_topic(self):
        state = default_state("Spanish")
        topics = []
        for _ in range(12):
            for item in review_queue(state).values():
                item["due_at"] = (datetime.fromisoformat(item["due_at"]) - timedelta(days=1)).isoformat()
            topics.append(finish(state, 5)["topic"])
        self.assertFalse(any(a == b for a, b in zip(topics, topics[1:])), topics)
        self.assertGreaterEqual(len(set(topics)), 6, topics)

    def test_passing_review_lengthens_the_interval(self):
        state = default_state("Spanish")
        lesson = generate_lesson(state)
        intervals = []
        for _ in range(4):
            update_progress(state, lesson, results_for(lesson["topic"], 5))
            intervals.append(next(i["interval_days"] for i in review_queue(state).values() if i["item_type"] == "topic"))
        self.assertGreater(intervals[-1], intervals[0])

    def test_advanced_learner_is_not_sent_unpracticed_beginner_topics(self):
        state = default_state("Spanish")
        profile_state(state)["current_level"] = "B1"
        self.assertNotIn(choose_topic_with_reason(state).topic, {"past tense", "conjugations", "vocabulary"})

    def test_b1_mistake_does_not_force_a_beginner_topic_but_is_still_asked(self):
        state = default_state("Spanish")
        profile_state(state)["current_level"] = "B2"
        record_mistake(state, {"incorrect_form": "más mejor", "corrected_form": "mejor", "skill": "grammar", "topic": "vocabulary",
                               "source": "conversation", "next_review": PAST})
        lesson = generate_lesson(state)
        self.assertNotEqual(lesson["topic"], "vocabulary")
        self.assertIn("mejor", [q["answer"] for q in generate_quiz(state, lesson)])

    def test_conversation_goal_is_used_once(self):
        state = default_state("Spanish")
        conversation_memory(state)["next_conversation_goal"] = {"source": "placement", "topic": "introductions", "instruction": "Say your name."}
        topics = []
        for _ in range(3):
            topic = choose_conversation_topic(state, False, None)
            topics.append(topic["topic"])
            apply_turn_progress(state, topic, {"score": 0.8, "learner_text": "Me llamo Tom."}, is_first_turn=True)
        self.assertEqual(topics[0], "introductions")
        self.assertEqual(len(set(topics)), 3, topics)

    def test_beginner_goal_does_not_drag_an_advanced_learner_down(self):
        state = default_state("Spanish")
        profile_state(state)["current_level"] = "C1"
        conversation_memory(state)["next_conversation_goal"] = {"source": "lesson", "topic": "vocabulary", "skill": "vocabulary", "instruction": "Recycle vocabulary."}
        topic = choose_conversation_topic(state, False, None)
        self.assertIn(topic["topic"], {"politics and civic life", "nuance", "persuasion"})
        self.assertEqual(topic["goal"]["instruction"], "Recycle vocabulary.")


class MistakeMemoryTests(unittest.TestCase):
    def remember(self, state, wrong, right, topic="introductions", **extra):
        return record_mistake(state, {"incorrect_form": wrong, "corrected_form": right, "skill": "conjugations", "topic": topic,
                                      "error_category": "wrong_conjugation", "source": "conversation", "next_review": PAST, **extra})

    def test_due_mistake_is_asked_in_the_next_quiz(self):
        for source in (None, "openai"):
            with self.subTest(source=source):
                state = default_state("Spanish")
                mistake = self.remember(state, "Yo es de Canadá.", "Yo soy de Canadá.")
                lesson = generate_lesson(state)
                if source:
                    lesson["source"] = source
                asked = [q for q in generate_quiz(state, lesson) if q.get("mistake_id") == mistake["id"]]
                self.assertEqual([q["answer"] for q in asked], ["Yo soy de Canadá."])
                self.assertIn("Yo es de Canadá.", asked[0]["prompt"])

    def test_mistake_review_spaces_out_then_retires(self):
        state = default_state("Spanish")
        mistake = self.remember(state, "Yo es de Canadá.", "Yo soy de Canadá.")
        gaps = []
        for _ in range(5):
            record = language_state(state)["mistake_memory"][mistake["id"]]
            if not record["next_review"]:
                break
            record["next_review"] = PAST
            lesson = generate_lesson(state)
            quiz = generate_quiz(state, lesson)
            update_progress(state, lesson, evaluate_answers(quiz, [q["answer"] for q in quiz]))
            record = language_state(state)["mistake_memory"][mistake["id"]]
            if record["next_review"]:
                gaps.append((datetime.fromisoformat(record["next_review"]) - datetime.now(timezone.utc)).days)
        self.assertEqual(gaps, sorted(set(gaps)), "each success waits longer")
        self.assertTrue(record["mastered_at"])

    def test_hindi_mistakes_do_not_overwrite_each_other(self):
        state = default_state("Hindi")
        self.remember(state, "मैं कनाडा से है।", "मैं कनाडा से हूँ।")
        self.remember(state, "आज धूप हूँ।", "आज धूप है।")
        self.assertEqual(len(language_state(state)["mistake_memory"]), 2)

    def test_mistake_saved_under_an_old_id_is_updated_not_duplicated(self):
        state = default_state("Hindi")
        old = self.remember(state, "आज धूप हूँ।", "आज धूप है।", id="mistake_conjugations_introductions")
        again = self.remember(state, "आज धूप हूँ।", "आज धूप है।")
        self.assertEqual(again["id"], old["id"])
        self.assertEqual(again["frequency"], 2)


class LanguageContentTests(unittest.TestCase):
    def test_french_and_hindi_topic_names_resolve_to_their_own_content(self):
        for language, word in (("French", "hier"), ("Hindi", "कल")):
            with self.subTest(language=language):
                state = default_state(language)
                record_mistake(state, {"incorrect_form": "a", "corrected_form": "b", "skill": "conjugations", "topic": "past tense",
                                       "source": "conversation", "next_review": PAST})
                lesson = generate_lesson(state)
                self.assertEqual(lesson["topic"].replace("_", " "), "past tense")
                self.assertIn(word, json.dumps(lesson["vocabulary"] + lesson["examples"], ensure_ascii=False).lower())

    def test_every_level_has_its_own_content_in_every_language(self):
        for language in ("Spanish", "French", "Hindi"):
            starter = curriculum._topic_to_lesson(curriculum._load_language(language.lower())["generic"])
            topics = curriculum.topics_by_level(language)
            self.assertEqual(list(topics), ["A1", "A2", "B1", "B2", "C1", "C2"])
            for level, names in topics.items():
                state = default_state(language)
                profile_state(state)["current_level"] = level
                self.assertTrue(all(t["topic"] for t in conversation_topics_for(state, level)))
                self.assertIn(level, curriculum.conversation_ladder(language))
                for name in names:
                    self.assertNotEqual(curriculum.topic_lesson(language, level, name)["vocabulary"], starter["vocabulary"], (language, level, name))

    def test_level_without_topics_uses_the_nearest_one(self):
        self.assertEqual(curriculum.nearest_level("C1", {"A1": 1, "B1": 1}), "B1")


class QuizQualityTests(unittest.TestCase):
    def quizzes(self, language, level, topic, visits=4):
        bank = curriculum.topic_lesson(language, level, topic)
        state = default_state(language)
        lesson = {"language": language, "level": level, "topic": topic, "focus_skill": bank["focus_skill"], "difficulty": "steady",
                  "vocabulary": bank["vocabulary"], "examples": bank["examples"], "source": "openai"}
        return bank, [generate_quiz(state, lesson) for _ in range(visits)]

    def test_no_question_gives_away_another_answer(self):
        for language in ("Spanish", "French", "Hindi"):
            for level, topics in curriculum.topics_by_level(language).items():
                for topic in topics:
                    _bank, quizzes = self.quizzes(language, level, topic, visits=2)
                    for quiz in quizzes:
                        self.assertEqual(agent._leaked_answers(quiz), 0, (language, level, topic))

    def test_wrong_options_come_from_the_lesson(self):
        bank, quizzes = self.quizzes("French", "A2", "shopping")
        own = {text for pair in [*bank["vocabulary"], *bank["examples"]] for text in pair}
        for quiz in quizzes:
            for question in quiz:
                self.assertLessEqual(set(question.get("choices", [])), own)

    def test_return_visits_ask_other_words(self):
        bank, quizzes = self.quizzes("Spanish", "A2", "shopping", visits=12)
        asked = {question["answer"] for quiz in quizzes for question in quiz}
        for word, meaning in bank["vocabulary"]:
            self.assertTrue({word, meaning} & asked, word)

    def test_short_model_lesson_still_makes_a_quiz(self):
        lesson = {"language": "Hindi", "topic": "x", "difficulty": "steady", "vocabulary": [["एक", "one"]], "examples": [["एक।", "One."]]}
        self.assertGreaterEqual(len(generate_quiz(default_state("Hindi"), lesson)), 5)

    def test_offline_grading_needs_real_words(self):
        question = {"type": "open_ended", "skill": "translation", "topic": "x", "prompt": "Translate", "answer": "Hable con mi amigo.",
                    "keywords": ["hable", "amigo", "con"], "min_keywords": 2}
        for text, right in (("Hablé con un amigo", True), ("con", False), ("contigo", False), ("amigo", False)):
            self.assertEqual(evaluate_answers([question], [text])[0].correct, right, text)

    def test_english_meaning_accepts_a_missing_article(self):
        variants = agent._meaning_variants("the price")
        self.assertIn("price", variants)
        self.assertIn("hopefully", agent._meaning_variants("I wish / hopefully"))


class TypingTests(unittest.TestCase):
    def test_curly_apostrophe_is_accepted(self):
        question = {"type": "fill_blank", "skill": "vocabulary", "topic": "likes_food", "prompt": "I like", "answer": "j'aime"}
        self.assertTrue(evaluate_answers([question], ["J’aime"])[0].correct)


class PlacementTests(unittest.TestCase):
    def place(self, right_levels, written="El sábado visité a mis abuelos."):
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "progress.json")
            session = bridge.placement_start({"state_path": path, "language": "Spanish"})["session"]
            answers = [i["answer"] if i.get("level") in right_levels else "wrong" for i in session["items"]]
            result = bridge.placement_submit({"state_path": path, "session": session, "answers": answers, "written_answer": written,
                                              "conversation_answer": "Me llamo Tom."})
            return session, result["placement"]["judged_level"]

    def test_placement_checks_more_than_one_level(self):
        session, level = self.place({"A1", "A2", "B1"})
        self.assertEqual([i["level"] for i in session["items"]], ["A1"] * 3 + ["A2"] * 3 + ["B1"] * 3)
        self.assertEqual(level, "B1")
        self.assertEqual(self.place({"A1", "A2"})[1], "A2")
        self.assertEqual(self.place({"A1"}, "No sé")[1], "A1")
        self.assertEqual(self.place(set())[1], "A1")


    def test_lucky_guesses_do_not_raise_the_level(self):
        items = [{"level": level, "choices": list("abcd")} for level in ("A1", "A2", "B1") for _ in range(3)]
        def judge(correct, actual):
            results = [QuizResult("", "", "a" if index < correct else actual, "vocabulary", "weather", "multiple_choice", index < correct, "")
                       for index in range(9)]
            return bridge._placement_level(items, results, None)
        self.assertEqual(judge(5, ""), "A2")
        self.assertEqual(judge(5, "b"), "A1")

    def test_goal_does_not_name_a_spanish_word_in_other_languages(self):
        for language in ("French", "Hindi"):
            self.assertNotIn("porque", bridge._first_conversation_goal("B1", language)["instruction"])


class LessonFocusTests(unittest.TestCase):
    def state_with_review(self, level, score):
        state = default_state("Spanish")
        profile_state(state)["current_level"] = level
        review_queue(state)["review_topic_weather"] = {"id": "review_topic_weather", "item_type": "topic", "target": "weather",
                                                       "due_at": "2020-01-01T00:00:00+00:00", "interval_days": 2, "last_score": score}
        return state

    def test_advanced_learner_skips_mastered_beginner_review_only(self):
        self.assertEqual(agent.due_review_items(self.state_with_review("B1", "6/6")), [])
        for level, score in (("B1", "2/6"), ("B1", "not recorded"), ("A2", "6/6"), ("A1", "6/6")):
            self.assertEqual(len(agent.due_review_items(self.state_with_review(level, score))), 1, (level, score))

    def test_lesson_reason_names_the_slip_without_giving_the_answer(self):
        state = self.state_with_review("A1", "3/6")
        language_state(state)["mistake_memory"]["m1"] = {
            "id": "m1", "skill": "grammar", "topic": "weather", "source": "conversation", "incorrect_form": "Yo es Tom",
            "corrected_form": "Yo soy Tom", "next_review": "2020-01-01T00:00:00+00:00"}
        lesson = agent.generate_lesson(state)
        self.assertEqual(lesson["selection_source"], "due_review")
        self.assertIn("Yo es Tom", lesson["reason"])
        self.assertNotIn("Yo soy Tom", lesson["reason"])


class StateRecoveryTests(unittest.TestCase):
    def damaged(self, change):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "progress.json"
        state = default_state("Spanish")
        profile_state(state)["xp"] = 120
        add_event(state, {"type": "lesson_completed", "payload": {"score": "4/6", "correct_count": 4, "total_questions": 6}})
        save_state(path, state)
        change(path)
        return path

    def edit(self, change):
        def apply(path):
            data = json.loads(path.read_text())
            change(data, data["languages"]["Spanish"])
            path.write_text(json.dumps(data))
        return apply

    def exercise(self, path):
        payload = {"state_path": str(path), "language": "Spanish"}
        with patch.object(bridge, "OpenAIProvider", FakeProvider):
            home = bridge.home_summary(payload)
            started = bridge.lesson_start(payload)
            done = bridge.lesson_submit({**payload, "lesson": started["lesson"], "quiz": started["quiz"], "answers": []})
            for command in ("memory_inspect", "memory_export"):
                self.assertTrue(bridge.COMMANDS[command](payload)["ok"])
        self.assertTrue(home["ok"] and done["ok"], done.get("error"))
        return done

    def test_unreadable_files_are_backed_up_and_replaced(self):
        for name, content in {"utf8": b'{"a": "\xff\xfe"}', "nesting": b"[" * 200000}.items():
            with self.subTest(name=name):
                path = self.damaged(lambda p, c=content: p.write_bytes(c))
                self.exercise(path)
                self.assertEqual([b.read_bytes() for b in path.parent.glob("*.corrupt.*")], [content])

    def test_one_damaged_section_keeps_the_rest_of_the_progress(self):
        cases = {
            "learner": lambda d, s: d.update(learner=None),
            "preferences": lambda d, s: d.update(preferences=None),
            "completed": lambda d, s: d.update(completed_sessions=None),
            "events": lambda d, s: d.update(events={}),
            "revision": lambda d, s: d.update(storage_revision="x"),
            "schema": lambda d, s: d.pop("schema_version"),
            "schema text": lambda d, s: d.update(schema_version="2"),
            "generation": lambda d, s: d.update(memory_generation=None),
            "queue": lambda d, s: s.update(review_queue=[]),
            "skills": lambda d, s: s.update(skills=[]),
            "history": lambda d, s: s.update(history=None),
            "memory": lambda d, s: s.update(conversation_memory=None),
            "streak": lambda d, s: s["profile"].update(streak_days="three"),
            "quiz size": lambda d, s: d["preferences"].update(daily_quiz_questions="six"),
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                path = self.damaged(self.edit(change))
                self.assertGreaterEqual(self.exercise(path)["profile"]["xp"], 125)

    def test_lost_section_leaves_a_backup(self):
        path = self.damaged(self.edit(lambda d, s: d["languages"].update(Spanish=None)))
        self.exercise(path)
        self.assertEqual(len(list(path.parent.glob("*.corrupt.*"))), 1)

    def test_nan_score_is_not_treated_as_mastery(self):
        path = self.damaged(self.edit(lambda d, s: s["skills"]["grammar"].update(score=float("nan"))))
        self.assertLess(language_state(load_state(path))["skills"]["grammar"]["score"], 0.5)

    def test_unknown_level_is_reset(self):
        path = self.damaged(self.edit(lambda d, s: s["profile"].update(current_level="Z9")))
        self.assertEqual(current_level(load_state(path)), "A1")

    def test_finished_session_cache_is_bounded(self):
        state = default_state("Spanish")
        for index in range(200):
            bridge._remember_result(state, {"_session_key": f"lesson:{index}"}, {"ok": True})
        self.assertLessEqual(len(state["completed_sessions"]), 50)
        self.assertIn("lesson:199", state["completed_sessions"])


@unittest.skipUnless(hasattr(time, "tzset"), "needs tzset")
class LocalDayStreakTests(unittest.TestCase):
    def test_streak_follows_the_learners_calendar_day(self):
        old = os.environ.get("TZ")

        def restore():
            os.environ.pop("TZ", None) if old is None else os.environ.__setitem__("TZ", old)
            time.tzset()
        self.addCleanup(restore)
        os.environ["TZ"] = "America/Los_Angeles"
        time.tzset()
        state = default_state("Spanish")
        # Monday 09:00, then Tuesday 21:00 local. The second is already Wednesday in UTC.
        for moment in (datetime(2027, 1, 4, 17, tzinfo=timezone.utc), datetime(2027, 1, 6, 5, tzinfo=timezone.utc)):
            class Frozen(datetime):
                @classmethod
                def now(cls, tz=None):
                    return moment.astimezone(tz)
            with patch("fluent_ai.state.datetime", Frozen):
                record_practice_session(state, "Spanish")
        self.assertEqual(profile_state(state)["streak_days"], 2)


if __name__ == "__main__":
    unittest.main()
