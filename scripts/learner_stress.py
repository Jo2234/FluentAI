#!/usr/bin/env python3
"""Simulated-learner stress test. No network, no API key, disposable state only.

Each learner has a hidden ability and drives the real desktop bridge commands over
many simulated days. Only the model is replaced: SimProvider grades with the gold
labels in tests/fixtures_learner_corpus.py ("oracle"), or fails like a broken model
("down"/"flaky"). Results describe app logic, NOT real model or voice quality.

    python scripts/learner_stress.py --out result.json
    python scripts/learner_stress.py --repo /path/to/other/checkout   # compare revisions
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import random
import re
import statistics
import sys
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
LEVELS = ["A1", "A2", "B1", "B2", "C1", "C2"]
LANGS = ["Spanish", "French", "Hindi"]
BEHAVIOURS = ["steady", "improver", "lazy_blank", "guesser", "copier", "overclaimer", "underclaimer",
              "code_switch", "gaps", "binge", "voice", "grader_down", "grader_flaky"]
# slope, own-level log-odds before teaching, bonus after teaching (own level: 60% -> 80%, and two variants)
LEARNER_MODELS = {"default": (1.5, 0.4, 1.0), "gradual": (0.9, 0.2, 0.8), "sharp": (2.5, 0.8, 1.2)}
LOW_EFFORT = {"lazy_blank", "guesser", "copier"}


class Clock:
    now = datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc)


class SimDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        moment = Clock.now.astimezone(tz) if tz else Clock.now.replace(tzinfo=None)
        return cls(moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second, 0, moment.tzinfo)


class SimProvider:
    """Stands in for OpenAI. `GOLD` holds the truth about what the learner just typed."""
    available = True
    api_key = "simulated"
    model = "simulated"
    last_error = None
    mode = "oracle"
    GOLD: dict = {}
    QUIZ: dict = {}

    def status(self):
        return "Simulated provider"

    def health_check(self):
        return True

    def enhance_lesson(self, state, lesson):
        return {**copy.deepcopy(lesson), "source": "openai"}

    def conversation_tutor_reply(self, topic, state, transcript, phase, fallback):
        return fallback

    def _broken(self):
        return self.mode == "down" or (self.mode == "flaky" and random.random() < 0.3)

    def evaluate_quiz_answers(self, state, lesson, items):
        if self._broken():
            return None
        out = []
        for item in items:
            ok = self.QUIZ.get((item["question"]["prompt"], item["answer"]), False)
            out.append({"correct": ok, "error_category": None if ok else "vocabulary_missing", "feedback": "Graded.",
                        "corrected_form": None if ok else item["question"]["answer"], "severity": "low" if ok else "medium",
                        "confidence": 0.95})
        return out

    def evaluate_conversation_reply(self, state, topic, text):
        if self._broken():
            return None
        gold = self.GOLD.get(text)
        if gold is None or gold["kind"] == "good":
            return {"score": 0.85, "understandable": True, "correction": None, "incorrect_form": None, "corrected_form": None,
                    "error_category": None, "feedback": "Clear.", "blocked_meaning": False}
        return {"score": 0.55 if gold["kind"] != "non" else 0.2, "understandable": gold["kind"] != "non",
                "correction": gold["fix"], "incorrect_form": text, "corrected_form": gold["fix"],
                "error_category": gold["category"], "feedback": "One fix.", "blocked_meaning": gold["kind"] == "non"}

    def evaluate_voice_turns(self, state, topic, turns):
        return [self.evaluate_conversation_reply(state, topic, t["learner_text"]) for t in turns]


def norm(text):
    text = unicodedata.normalize("NFKD", str(text).lower().replace("’", "'"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[.,!?¿¡;:।]", "", text)).strip()


def topic_key(topic):
    topic = topic.replace("_", " ")
    return {"core vocabulary": "vocabulary", "likes food": "vocabulary", "likes and food": "vocabulary",
            "directions travel": "travel plans", "health basics": "health symptoms", "past weekend": "past tense"}.get(topic, topic)


def sigmoid(x):
    return 1 / (1 + math.exp(-x))


def load_app(repo):
    sys.path.insert(0, str(repo))
    os.environ.pop("OPENAI_API_KEY", None)
    import socket

    def blocked(*_a, **_k):
        raise RuntimeError("network blocked in learner stress test")
    socket.socket.connect = blocked
    from fluent_ai import agent, conversation, curriculum, desktop_bridge, state
    assert Path(state.__file__).resolve().is_relative_to(Path(repo).resolve()), state.__file__
    for module in (agent, conversation, desktop_bridge, state):
        module.datetime = SimDatetime
    desktop_bridge.OpenAIProvider = SimProvider
    os.fsync = lambda _fd: None  # durability is covered by test_persistence
    return agent, conversation, curriculum, desktop_bridge, state


class Learner:
    def __init__(self, spec, app, tmp):
        self.agent, self.conv, self.curriculum, self.bridge, self.state = app
        self.spec, self.lang, self.behaviour = spec, spec["lang"], spec["behaviour"]
        self.theta = spec["theta"]
        self.path = Path(tmp) / "progress.json"
        self.rng = random.Random(spec["seed"])
        random.seed(spec["seed"])
        import importlib.util
        module = importlib.util.spec_from_file_location("corpus", HERE / "tests/fixtures_learner_corpus.py")
        self.corpus = importlib.util.module_from_spec(module)
        module.loader.exec_module(self.corpus)
        SimProvider.mode = {"grader_down": "down", "grader_flaky": "flaky"}.get(self.behaviour, "oracle")
        SimProvider.GOLD, SimProvider.QUIZ = {}, {}
        self.out = {"spec": spec, "crashes": [], "turns": [], "quiz": Counter(), "lessons": [], "convs": [], "levels": [],
                    "xp_errors": 0, "wrong_language": 0, "wrong_content": 0, "invariants": []}
        self.caught = []
        self.recorded = {}

    def call(self, command, **payload):
        try:
            result = self.bridge.COMMANDS[command]({"state_path": str(self.path), "language": self.lang, **payload})
        except Exception as exc:
            self.out["crashes"].append(f"{command}: {exc.__class__.__name__}: {exc}"[:160])
            return None
        if not result.get("ok"):
            self.out["crashes"].append(f"{command}: not ok: {result.get('error')}"[:160])
            return None
        return result

    def true_level(self):
        return max(0, min(5, round(self.theta)))

    # ---- what the learner writes -------------------------------------------------
    def pick(self, table, topic, slack=1):
        top = self.true_level()
        rows = [r for r in table[self.lang] if LEVELS.index(r[0]) <= top]
        near = [r for r in rows if norm(r[1]) == norm(topic)] or [r for r in rows if LEVELS.index(r[0]) >= top - slack] or rows
        return self.rng.choice(near)

    def utterance(self, topic, tutor_text=""):
        b, roll = self.behaviour, self.rng.random()
        non = {"kind": "non", "fix": self.bridge_model(topic), "category": "comprehension"}
        if b == "copier":
            return (tutor_text or "ok")[:200], {"kind": "copy"}
        if (b in LOW_EFFORT and roll < 0.7) or (self.theta < 0 and roll < 0.5) or roll < 0.03:
            return self.rng.choice(self.corpus.NON_ANSWERS[self.lang]), non
        if b == "code_switch" and roll < 0.5:
            row = self.pick(self.corpus.CODE_SWITCH, topic)
            return row[2], {"kind": "bad", "fix": row[3], "category": row[4]}
        if roll > 0.70:
            row = self.pick(self.corpus.BAD, topic)
            return row[2], {"kind": "bad", "fix": row[3], "category": row[4]}
        return self.pick(self.corpus.GOOD, topic)[2], {"kind": "good"}

    def bridge_model(self, topic):
        return next(r[2] for r in self.corpus.GOOD[self.lang])

    def starter_words(self):
        generic = self.curriculum._load_language(self.lang.lower())["generic"]
        return {norm(row[key]) for part in ("vocabulary", "examples") for row in generic[part] for key in ("target", "english")}

    def answer(self, question, level, taught):
        b, q = self.behaviour, question
        d = LEVELS.index(q.get("level") or level) if (q.get("level") or level) in LEVELS else 0
        if norm(q["answer"]) in self.starter_words():
            d = 0  # Starter words are easy whatever level label the app puts on them.
        slope, untaught, taught_bonus = LEARNER_MODELS[self.spec["model"]]
        p = sigmoid(slope * (self.theta - d) + untaught + (taught_bonus if taught else 0))
        if b in LOW_EFFORT:
            p *= 0.1
        knows = self.rng.random() < p
        if q["type"] == "multiple_choice":
            text = q["answer"] if knows else ("" if b == "lazy_blank" and self.rng.random() < 0.6 else self.rng.choice(q["choices"]))
            return text, text == q["answer"]
        if not knows:
            if b == "copier":
                quoted = re.findall(r"'([^']+)'", q["prompt"])
                text = quoted[-1] if quoted else q["prompt"]
            elif b in LOW_EFFORT:
                text = self.rng.choice(["", "", "asdf", "idk", "no se"])
            elif q["type"] == "open_ended":
                text = self.rng.choice(["No entiendo", "I don't know", ""])
            else:
                text = self.rng.choice(["no se", "?", "I forgot", ""])
            return text, norm(text) == norm(q["answer"]) and bool(text)
        if q["type"] == "open_ended":
            if self.rng.random() < 0.6 and q["prompt"].startswith("Write"):
                name = {"past tense": "past weekend", "daily routines": "daily routines", "weather": "weather",
                        "introductions": "introductions"}.get(topic_key(q["topic"]))
                rows = [r for r in self.corpus.GOOD[self.lang] if r[1] == name and LEVELS.index(r[0]) <= max(1, self.true_level())]
                if rows:
                    return self.rng.choice(rows)[2], True
            return q["answer"], True
        variant = self.rng.choice(["exact", "upper", "plain", "curly", "dot"])
        text = q["answer"]
        if variant == "upper":
            text = text[:1].upper() + text[1:]
        elif variant == "plain" and self.lang != "Hindi":
            text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
        elif variant == "curly":
            text = text.replace("'", "’")
        elif variant == "dot":
            text += "."
        return text, True

    # ---- journeys ----------------------------------------------------------------
    def level_index(self, profile):
        self.out["levels"].append((LEVELS.index(profile["level"]) if profile["level"] in LEVELS else -1, self.true_level()))

    def onboard(self):
        claim = {"overclaimer": "B1+", "underclaimer": "new"}.get(self.behaviour) or ["A1", "A2", "B1+"][min(2, self.true_level())]
        self.call("onboarding_status")
        self.call("onboarding_submit", display_name="Sim", motivation="stress", goals=["Travel"], self_reported_level=claim,
                  speaking_comfort="some", session_minutes=10)
        start = self.call("placement_start")
        if not start:
            return
        session, answers = start["session"], []
        for item in session["items"]:
            text, gold = self.answer(item, session["lesson"]["level"], False)
            answers.append(text)
            if gold:
                self.out["quiz"]["placement_right"] += 1
                if not self.agent.evaluate_answers([item], [text])[0].correct:
                    self.out["quiz"]["placement_right_rejected"] += 1
        written, wgold = self.answer(session["written_prompt"], session["lesson"]["level"], False)
        if wgold:
            self.out["quiz"]["written_right"] += 1
        talk, _ = self.utterance(session["conversation_prompt"]["topic"], session["conversation_prompt"]["prompt"])
        result = self.call("placement_submit", session=session, answers=answers, written_answer=written, conversation_answer=talk)
        if result:
            if wgold:
                events = json.loads(self.path.read_text())["events"]
                score = next(e["payload"]["written_score"] for e in reversed(events) if e["type"] == "placement_completed")
                self.out["quiz"]["written_right_rejected"] += score is not None and score < 1
            self.out["placed"] = LEVELS.index(result["placement"]["judged_level"])
            self.level_index(result["profile"])

    def lesson(self):
        before = self.call("status")
        start = self.call("lesson_start")
        if not start or not before:
            return
        lesson, quiz = start["lesson"], start["quiz"]
        self.check_lesson(lesson, quiz)
        answers = []
        for q in quiz:
            text, gold = self.answer(q, lesson["level"], True)
            answers.append(text)
            SimProvider.QUIZ[(q["prompt"], text)] = gold
        self.call("lesson_checkpoint", lesson=lesson, quiz=quiz, answers=answers)
        done = self.call("lesson_submit", lesson=lesson, quiz=quiz, answers=answers)
        if not done:
            return
        for r, text, q in zip(done["results"], answers, quiz):
            gold = SimProvider.QUIZ[(q["prompt"], text)]
            self.out["quiz"][("right" if gold else "wrong") + ("_marked_right" if r["correct"] else "_marked_wrong")] += 1
        right = sum(r["correct"] for r in done["results"])
        self.out["quiz"]["xp_checked"] += 1
        if done["profile"]["xp"] != before["profile"]["xp"] + right * 10 + 5:
            self.out["xp_errors"] += 1
        again = self.call("lesson_submit", lesson=lesson, quiz=quiz, answers=answers)
        if again and again["profile"]["xp"] != done["profile"]["xp"]:
            self.out["invariants"].append("double XP on retry")
        self.level_index(done["profile"])

    def check_lesson(self, lesson, quiz):
        topic = lesson["topic"]
        bank = self.curriculum.lesson_bank(self.lang)
        canonical = bank.get(topic) or bank.get(topic.replace(" ", "_"))
        if canonical and [tuple(v) for v in lesson["vocabulary"]] != [tuple(v) for v in canonical["vocabulary"]]:
            self.out["wrong_content"] += 1
        by_level = self.curriculum.topics_by_level(self.lang)
        if lesson["level"] not in LEVELS:
            self.out["crashes"].append(f"lesson_start: invalid level {lesson['level']!r} reached the lesson")
            lesson = {**lesson, "level": "A1"}
        homes = [LEVELS.index(lv) for lv, ts in by_level.items() if topic_key(topic) in {topic_key(t) for t in ts}]
        self.out["starter_lessons"] = self.out.get("starter_lessons", 0) + (
            lesson["level"] not in ("A1", "A2") and {norm(v[0]) for v in lesson["vocabulary"]} <= self.starter_words())
        self.out["lessons"].append({"topic": topic_key(topic), "source": lesson["selection_source"], "level": lesson["level"],
                                    "below": (LEVELS.index(lesson["level"]) - max(homes)) if homes else 0})
        answers = {norm(q["answer"]) for q in quiz}
        for m in self.caught:
            m["lessons_after"] += 1
            m["named"] |= norm(m["fix"]) in norm(lesson["reason"]) or norm(m["said"]) in norm(lesson["reason"])
            m["quizzed"] |= norm(m["fix"]) in answers

    def after_turn(self, text, gold, mode, before, after):
        new = [m for m in after.values() if isinstance(m, dict) and m["incorrect_form"] == " ".join(text.split())[:80]
               and m["source"] == "conversation" and m["last_seen"] == self.state.utc_now()]
        fixes = {norm(m["corrected_form"]) for m in new}
        row = {"kind": gold["kind"], "mode": mode, "grader": SimProvider.mode, "recorded": bool(new),
               "gold_fix": bool(gold.get("fix")) and norm(gold["fix"]) in fixes,
               "english": any(self.is_english(m["corrected_form"]) for m in new)}
        self.out["turns"].append(row)
        for m in new:
            self.recorded[(m["incorrect_form"], m["corrected_form"])] = True
        if gold["kind"] == "bad" and row["gold_fix"]:
            if not any(c["fix"] == gold["fix"] for c in self.caught):
                self.caught.append({"fix": gold["fix"], "said": " ".join(text.split())[:80], "at": Clock.now.isoformat(), "lessons_after": 0, "named": False, "quizzed": False})

    @staticmethod
    def is_english(text):
        words = set(norm(text).split())
        return len(words & {"the", "answer", "with", "your", "each", "sentences", "sentence", "opinion", "conversation", "questions", "phrases"}) >= 2

    def mistakes(self):
        try:
            found = json.loads(self.path.read_text())["languages"][self.lang]["mistake_memory"]
        except (ValueError, KeyError, TypeError):
            return {}  # damaged file: the bridge call itself reports the failure
        return {k: m for k, m in found.items() if isinstance(m, dict)} if isinstance(found, dict) else {}

    def text_chat(self):
        start = self.call("conversation_start", turns=4)
        if not start:
            return
        session, tutor = start["session"], start["tutor_message"]
        topic = session["topic"]
        other = {e["opening"] for lg in LANGS if lg != self.lang for es in self.curriculum.conversation_ladder(lg).values() for e in es}
        self.out["wrong_language"] += topic["opening"] in other
        self.out["convs"].append(topic["topic"])
        for _ in range(4):
            Clock.now += timedelta(seconds=40)
            text, gold = self.utterance(topic["topic"], tutor)
            SimProvider.GOLD[text] = gold if gold["kind"] != "copy" else {"kind": "good"}
            before = self.mistakes()
            reply = self.call("conversation_reply", session=session, message=text, tutor_message=tutor)
            if not reply:
                return
            session, tutor = reply["session"], reply["tutor_message"]
            self.after_turn(text, gold, "text", before, self.mistakes())

    def voice_call(self):
        profile = self.call("status")
        if not profile:
            return
        profile = profile["profile"]
        goal = profile.get("next_conversation_goal")
        # Mirrors renderer.html startRealtimeCall/handleRealtimeEvent payloads.
        topic = {"topic": goal["topic"] if goal else "voice call", "complexity": "live conversation",
                 "support": f"Model answer: {profile['next_speaking_goal']}" if profile.get("next_speaking_goal") else "Model answer: Answer in a complete sentence.",
                 "keywords": []}
        turns, golds = [], []
        for _ in range(4):
            text, gold = self.utterance(topic["topic"], "Tutor question?")
            SimProvider.GOLD[text] = gold if gold["kind"] != "copy" else {"kind": "good"}
            turns.append({"tutor_text": "Tutor question?", "learner_text": text, "topic": topic["topic"], "video_on": False, "video_object": None})
            golds.append((text, gold))
        payload = {"session_id": f"call-{self.rng.random()}", "memory_generation": profile["memory_generation"],
                   "turns": turns, "topic": topic, "video": "off", "video_object": None}
        self.call("call_checkpoint", **payload)
        before = self.mistakes()
        if self.call("conversation_end", **payload):
            after = self.mistakes()
            for text, gold in golds:
                self.after_turn(text, gold, "voice", before, after)

    def run(self):
        Clock.now = datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc)
        self.onboard()
        gaps = [1, 1, 21, 1, 1, 60, 1, 2, 200, 1]
        langs = LANGS if self.behaviour == "polyglot" else [self.lang]
        for index in range(self.spec["sessions"]):
            if self.behaviour == "gaps":
                Clock.now += timedelta(days=gaps[index % len(gaps)])
            elif self.behaviour == "binge":
                Clock.now += timedelta(hours=2 if index % 4 else 18)
            else:
                Clock.now += timedelta(days=1)
            self.lang = langs[index % len(langs)]
            if self.behaviour == "improver":
                self.theta = min(5, self.theta + 0.06)
            home = self.call("home_summary")
            mode = home["today"]["mode"] if home else "lesson"
            if self.rng.random() < 0.2:
                mode = "conversation" if mode == "lesson" else "lesson"
            if mode == "lesson":
                self.lesson()
            elif self.behaviour == "voice" or self.rng.random() < 0.35:
                self.voice_call()
            else:
                self.text_chat()
        for command in ("memory_inspect", "memory_export", "session_checkpoints"):
            self.call(command)
        self.finish()
        return self.out

    def finish(self):
        try:
            st = json.loads(self.path.read_text())
        except Exception as exc:
            self.out["crashes"].append(f"final read: {exc}")
            return
        ids = [e["id"] for e in st["events"]]
        if len(ids) != len(set(ids)):
            self.out["invariants"].append("duplicate event ids")
        kept = {(m["incorrect_form"], m["corrected_form"]) for d in st["languages"].values() for m in d["mistake_memory"].values()}
        self.out["mistakes_recorded"] = len(self.recorded)
        self.out["mistakes_lost"] = sum(1 for k in self.recorded if k not in kept)
        self.out["caught"] = self.caught
        self.out["file_kb"] = self.path.stat().st_size // 1024
        self.out["quiz"] = dict(self.out["quiz"])


def build_matrix(sessions, seeds, model="default"):
    specs = []
    for seed in range(seeds):
        for lang in LANGS:
            for level in range(6):
                for behaviour in BEHAVIOURS:
                    theta = 0 if behaviour == "overclaimer" else max(level, 3) if behaviour == "underclaimer" else level
                    specs.append({"lang": lang, "theta": theta, "behaviour": behaviour})
            specs.append({"lang": lang, "theta": -1.5, "behaviour": "steady", "tag": "absolute beginner"})
        specs += [{"lang": "Spanish", "theta": t, "behaviour": "polyglot"} for t in range(6)]
    for index, spec in enumerate(specs):
        spec.update(seed=1000 + index, sessions=sessions, model=model)
    return specs


APP = None


def init(repo):
    global APP
    APP = load_app(repo)


def run_one(spec):
    with tempfile.TemporaryDirectory(prefix="fluentai-sim-") as tmp:
        return Learner(spec, APP, tmp).run()


# ---- damaged and oversized state -------------------------------------------------
def damage_cases():
    def edit(fn):
        def apply(path):
            data = json.loads(path.read_text())
            fn(data)
            path.write_text(json.dumps(data))
        return apply
    L = lambda d: d["languages"]["Spanish"]
    raw = lambda b: (lambda path: path.write_bytes(b))
    return {
        "empty file": raw(b""), "truncated json": lambda p: p.write_bytes(p.read_bytes()[: p.stat().st_size // 2]),
        "invalid utf-8": lambda p: p.write_bytes(p.read_bytes()[:200] + b"\xff\xfe\x00" + p.read_bytes()[200:]),
        "utf-8 BOM": lambda p: p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes()),
        "deep nesting": raw(b"[" * 200000), "json list": raw(b"[]"), "json null": raw(b"null"),
        "languages is list": edit(lambda d: d.update(languages=[])), "language block null": edit(lambda d: d["languages"].update(Spanish=None)),
        "active_language null": edit(lambda d: d.update(active_language=None)), "active_language number": edit(lambda d: d.update(active_language=7)),
        "learner null": edit(lambda d: d.update(learner=None)), "preferences null": edit(lambda d: d.update(preferences=None)),
        "privacy list": edit(lambda d: d.update(privacy=[])), "events is dict": edit(lambda d: d.update(events={})),
        "completed_sessions null": edit(lambda d: d.update(completed_sessions=None)),
        "storage_revision text": edit(lambda d: d.update(storage_revision="x")), "memory_generation null": edit(lambda d: d.update(memory_generation=None)),
        "schema_version missing": edit(lambda d: d.pop("schema_version")), "schema_version text": edit(lambda d: d.update(schema_version="2")),
        "profile null": edit(lambda d: L(d).update(profile=None)), "xp text": edit(lambda d: L(d)["profile"].update(xp="lots")),
        "streak null": edit(lambda d: L(d)["profile"].update(streak_days=None)), "streak text": edit(lambda d: L(d)["profile"].update(streak_days="three")),
        "level unknown": edit(lambda d: L(d)["profile"].update(current_level="Z9")), "goals null": edit(lambda d: L(d)["profile"].update(learning_goals=None)),
        "skills list": edit(lambda d: L(d).update(skills=[])), "skills NaN": edit(lambda d: L(d)["skills"]["grammar"].update(score=float("nan"))),
        "topic_mastery null": edit(lambda d: L(d).update(topic_mastery=None)), "weak_topics null": edit(lambda d: L(d).update(weak_topics=None)),
        "recent_topics null": edit(lambda d: L(d).update(recent_topics=None)), "review_queue list": edit(lambda d: L(d).update(review_queue=[])),
        "review interval text": edit(lambda d: [r.update(interval_days="soon", due_at="2020-01-01T00:00:00+00:00") for r in L(d)["review_queue"].values()]),
        "mistake_memory list": edit(lambda d: L(d).update(mistake_memory=[])),
        "mistake frequency text": edit(lambda d: [m.update(frequency="many") for m in L(d)["mistake_memory"].values()]),
        "mistake entry null": edit(lambda d: L(d)["mistake_memory"].update(bad=None)),
        "history null": edit(lambda d: L(d).update(history=None)), "conversation_memory null": edit(lambda d: L(d).update(conversation_memory=None)),
        "conversation counters text": edit(lambda d: L(d)["conversation_memory"].update(total_turns="x", speaking_confidence="high", recent_topics=None)),
        "daily_summary list": edit(lambda d: L(d).update(daily_summary=[])), "quiz preference text": edit(lambda d: d["preferences"].update(daily_quiz_questions="six")),
        "lesson_minutes null": edit(lambda d: d["preferences"].update(lesson_minutes=None)),
    }


def run_damage(name):
    spec = {"lang": "Spanish", "theta": 1, "behaviour": "steady", "seed": 7, "sessions": 8, "model": "default"}
    with tempfile.TemporaryDirectory(prefix="fluentai-dmg-") as tmp:
        learner = Learner(spec, APP, tmp)
        learner.run()
        while not learner.recorded:
            learner.text_chat()
        xp_before = json.loads(learner.path.read_text())["languages"]["Spanish"]["profile"]["xp"]
        learner.out["crashes"].clear()
        damage_cases()[name](learner.path)
        for command in ("status", "onboarding_status", "home_summary", "memory_inspect"):
            learner.call(command)
        for _ in range(2):
            learner.lesson()
            learner.text_chat()
            learner.voice_call()
        learner.call("memory_export")
        backup = bool(list(learner.path.parent.glob("*.corrupt.*")))
        try:
            xp = json.loads(learner.path.read_text())["languages"]["Spanish"]["profile"]["xp"]
            kept = isinstance(xp, int) and xp >= xp_before
        except Exception:
            kept = False
        return {"case": name, "crashes": len(learner.out["crashes"]), "first": (learner.out["crashes"] or [""])[0],
                "progress_kept": kept, "backup": backup, "silent_loss": not kept and not backup and not learner.out["crashes"]}


def run_huge(_):
    spec = {"lang": "Spanish", "theta": 1, "behaviour": "steady", "seed": 9, "sessions": 6, "model": "default"}
    with tempfile.TemporaryDirectory(prefix="fluentai-huge-") as tmp:
        learner = Learner(spec, APP, tmp)
        learner.run()
        data = json.loads(learner.path.read_text())
        block = data["languages"]["Spanish"]
        template = next(iter(block["mistake_memory"].values()), None) or {"skill": "grammar", "topic": "vocabulary", "source": "conversation", "frequency": 1}
        for i in range(5000):
            block["mistake_memory"][f"m{i}"] = {**template, "id": f"m{i}", "incorrect_form": f"w{i}", "corrected_form": f"c{i}", "next_review": "2020-01-01T00:00:00+00:00"}
        sample = next(iter(data["completed_sessions"].values()), {})
        for i in range(1000):
            data["completed_sessions"][f"lesson:{i}"] = sample
        learner.path.write_text(json.dumps(data))
        size = learner.path.stat().st_size / 1e6
        learner.out["crashes"].clear()
        timings = {}
        for name, fn in (("home", lambda: learner.call("home_summary")), ("lesson", learner.lesson), ("text chat", learner.text_chat)):
            t = time.perf_counter()
            fn()
            timings[name] = round(time.perf_counter() - t, 2)
        return {"mb_before": round(size, 1), "mb_after": round(learner.path.stat().st_size / 1e6, 1), "seconds": timings, "crashes": learner.out["crashes"]}


def pct(n, d):
    return None if not d else round(100 * n / d, 1)


def longest_run(items):
    best = run = 0
    previous = None
    for item in items:
        run = run + 1 if item == previous else 1
        best, previous = max(best, run), item
    return best


def summarize(rows, placement_only=False):
    honest = [r for r in rows if r["spec"]["behaviour"] not in LOW_EFFORT]
    s = {"learners": len(rows), "lessons": sum(len(r["lessons"]) for r in rows), "turns": sum(len(r["turns"]) for r in rows)}
    placed = [(r["placed"], max(0, min(2, r["spec"]["theta"]))) for r in honest if "placed" in r]
    s["placement exact % (truth capped at B1)"] = pct(sum(a == b for a, b in placed), len(placed))
    low = [(a, b) for a, b in placed if b == 0]
    s["placement: true A1 or below placed too high %"] = pct(sum(a > b for a, b in low), len(low))
    high = [(a, b) for a, b in placed if b == 2]
    s["placement: true B1+ placed too low %"] = pct(sum(a < b for a, b in high), len(high))
    middle = [(a, b) for a, b in placed if b == 1]
    s["placement: true A2 placed too low / too high %"] = f"{pct(sum(a < b for a, b in middle), len(middle))} / {pct(sum(a > b for a, b in middle), len(middle))}"
    q = Counter()
    for r in rows:
        q.update({k: v for k, v in r["quiz"].items()})
    s["placement right item rejected %"] = pct(q["placement_right_rejected"], q["placement_right"])
    s["placement right sentence rejected %"] = pct(q["written_right_rejected"], q["written_right"])
    if placement_only:
        return s
    b1 = [r for r in honest if r.get("placed") == 2 and r["spec"]["theta"] >= 2 and len(r["levels"]) > 1]
    s["B1+ learner demoted by first lesson %"] = pct(sum(r["levels"][1][0] < 2 for r in b1), len(b1))
    final = [r for r in honest if r["levels"]]
    s["final level error (mean abs, levels)"] = round(statistics.mean(abs(r["levels"][-1][0] - r["levels"][-1][1]) for r in final), 2)
    s["final level within one %"] = pct(sum(abs(r["levels"][-1][0] - r["levels"][-1][1]) <= 1 for r in final), len(final))
    for tier, lo, hi in (("A1-A2", 0, 1), ("B1-B2", 2, 3), ("C1-C2", 4, 5)):
        group = [r for r in final if lo <= r["levels"][-1][1] <= hi]
        s[f"final level bias, true {tier}"] = round(statistics.mean(r["levels"][-1][0] - r["levels"][-1][1] for r in group), 2)
    cheats = [r for r in rows if r["spec"]["behaviour"] in LOW_EFFORT and r["levels"]]
    s["low-effort learner ends above start %"] = pct(sum(r["levels"][-1][0] > r["levels"][0][0] for r in cheats), len(cheats))
    s["level changes per learner"] = round(statistics.mean(sum(a[0] != b[0] for a, b in zip(r["levels"], r["levels"][1:])) for r in final), 2)
    turns = [t for r in rows for t in r["turns"]]
    for mode in ("text", "voice"):
        for label, graders in (("grader ok", {"oracle"}), ("grader failing", {"down", "flaky"})):
            sel = [t for t in turns if t["mode"] == mode and t["grader"] in graders]
            good, bad = [t for t in sel if t["kind"] == "good"], [t for t in sel if t["kind"] == "bad"]
            s[f"{mode}, {label}: correct reply 'corrected' %"] = pct(sum(t["recorded"] for t in good), len(good))
            s[f"{mode}, {label}: real error caught %"] = pct(sum(t["gold_fix"] for t in bad), len(bad))
    s["English instruction stored as the correction (count)"] = sum(t["english"] for t in turns)
    s["quiz: right answer marked wrong %"] = pct(q["right_marked_wrong"], q["right_marked_wrong"] + q["right_marked_right"])
    s["quiz: wrong answer marked right %"] = pct(q["wrong_marked_right"], q["wrong_marked_right"] + q["wrong_marked_wrong"])
    caught = [m for r in rows for m in r.get("caught", []) if m["lessons_after"] >= 3]
    s["caught mistakes with 3+ later lessons"] = len(caught)
    s["mistake put in a later quiz %"] = pct(sum(m["quizzed"] for m in caught), len(caught))
    s["mistake named in a later lesson reason %"] = pct(sum(m["named"] for m in caught), len(caught))
    for lang in LANGS:
        sel = [r for r in rows if r["spec"]["lang"] == lang and r["spec"]["behaviour"] != "polyglot"]
        s[f"recorded mistakes lost, {lang} %"] = pct(sum(r.get("mistakes_lost", 0) for r in sel), sum(r.get("mistakes_recorded", 0) for r in sel))
    ls = [r["lessons"] for r in honest if len(r["lessons"]) >= 6]
    s["distinct lesson topics per learner"] = round(statistics.mean(len({x["topic"] for x in l}) for l in ls), 1)
    s["lessons repeating the previous topic %"] = pct(sum(a["topic"] == b["topic"] for l in ls for a, b in zip(l, l[1:])), sum(len(l) - 1 for l in ls))
    s["longest same-topic run (median / max)"] = f"{statistics.median(longest_run([x['topic'] for x in l]) for l in ls)} / {max(longest_run([x['topic'] for x in l]) for l in ls)}"
    upper = [x for r in honest for x in r["lessons"] if x["level"] not in ("A1", "A2")]
    s["B1+ lessons on topics from a lower level %"] = pct(sum(x["below"] > 0 for x in upper), len(upper))
    s["B1+ lessons that teach beginner starter words %"] = pct(sum(r.get("starter_lessons", 0) for r in honest), len(upper))
    for lang in LANGS:
        sel = [x for r in honest for x in r["lessons"] if x["level"] not in ("A1", "A2") and r["spec"]["lang"] == lang and r["spec"]["behaviour"] != "polyglot"]
        s[f"B1+ lessons on topics from a lower level, {lang} %"] = pct(sum(x["below"] > 0 for x in sel), len(sel))
    cs = [r["convs"] for r in honest if len(r["convs"]) >= 4]
    s["chats repeating the previous topic %"] = pct(sum(a == b for c in cs for a, b in zip(c, c[1:])), sum(len(c) - 1 for c in cs))
    s["chats opened in the wrong language"] = sum(r["wrong_language"] for r in rows)
    s["lessons whose content does not match the topic"] = sum(r["wrong_content"] for r in rows)
    s["lesson sources"] = dict(Counter(x["source"] for r in rows for x in r["lessons"]))
    s["XP accounting errors"] = sum(r["xp_errors"] for r in rows)
    s["invariant failures"] = dict(Counter(i for r in rows for i in r["invariants"]))
    s["crashes in normal journeys"] = dict(Counter(re.sub(r"\d+", "#", c) for r in rows for c in r["crashes"]).most_common(8))
    s["state file KB (median / max)"] = f"{statistics.median(r['file_kb'] for r in rows)} / {max(r['file_kb'] for r in rows)}"
    return s


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(HERE))
    parser.add_argument("--sessions", type=int, default=20)
    parser.add_argument("--seeds", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--part", choices=["all", "placement", "journeys", "damage"], default="all", help="placement: onboarding only, quick with many --seeds")
    parser.add_argument("--model", choices=sorted(LEARNER_MODELS), default="default", help="how sharply ability separates levels")
    parser.add_argument("--out")
    args = parser.parse_args()
    if args.part == "placement":
        args.sessions = 0
    started = time.time()
    with Pool(args.jobs, initializer=init, initargs=(args.repo,)) as pool:
        rows, damage, summary = [], [], {}
        if args.part != "damage":
            rows = sorted(pool.imap_unordered(run_one, build_matrix(args.sessions, args.seeds, args.model), chunksize=2), key=lambda r: r["spec"]["seed"])
            summary = summarize(rows, placement_only=args.part == "placement")
        if args.part not in ("journeys", "placement"):
            huge = pool.map_async(run_huge, [0])
            damage = pool.map(run_damage, list(damage_cases()), chunksize=2)
            summary["damaged-state cases"] = len(damage)
            summary["damaged-state cases that crash"] = sum(d["crashes"] > 0 for d in damage)
            summary["damaged-state cases with silent progress loss"] = [d["case"] for d in damage if d["silent_loss"]]
            summary["huge state"] = huge.get()[0]
    for key, value in summary.items():
        print(f"{key}: {value}")
    print("damage failures:")
    for d in damage:
        if d["crashes"] or not d["progress_kept"]:
            print(f"  {d['case']}: crashes={d['crashes']} kept={d['progress_kept']} backup={d['backup']} {d['first']}")
    print(f"elapsed {time.time() - started:.0f}s")
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "damage": damage, "rows": rows}, ensure_ascii=False))


if __name__ == "__main__":
    main()
