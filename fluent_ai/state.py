from __future__ import annotations

import copy
import json
import hashlib
import marshal
import os
import shutil
import tempfile
import threading
import uuid
import fcntl
from contextlib import contextmanager
import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any


LEVELS = ["A1", "A2", "B1", "B2", "C1", "C2"]

DEFAULT_SKILLS = {
    "vocabulary": 0.34,
    "grammar": 0.28,
    "conjugations": 0.26,
    "listening": 0.30,
    "speaking": 0.30,
    "pronunciation": 0.30,
    "reading": 0.32,
    "writing": 0.30,
    "translation": 0.30,
    "fluency": 0.30,
}

DEFAULT_TOPIC_MASTERY = {
    "cafe orders": 0.34,
    "introductions": 0.36,
    "daily routines": 0.32,
    "past tense": 0.24,
    "conjugations": 0.25,
    "vocabulary": 0.34,
}

DEFAULT_GOALS = [
    "Hold a simple 5-minute conversation",
    "Build useful daily vocabulary",
    "Improve conjugation accuracy",
]

class StateConflict(RuntimeError):
    """A stale snapshot must never replace newer learner progress."""


class SessionExpired(StateConflict):
    """The learner deleted memory while this session was running."""


_lock_local = threading.local()


@contextmanager
def state_lock(path: Path, *, session_id: str | None = None):
    """Cross-process, thread-reentrant lock; session locks never block other sessions.

    Lock files contain no learner data and remain in place across resets, since
    unlinking a locked file would let another process lock a different inode.
    """
    path = Path(path).resolve()
    lock_path = path.with_name(path.name + ".lock")
    if session_id is not None:
        digest = hashlib.sha256(session_id.encode()).hexdigest()
        lock_path = path.parent / ".session-locks" / (digest + ".lock")
    held = getattr(_lock_local, "held", None)
    if held is None:
        held = _lock_local.held = {}
    key = str(lock_path)
    if key in held:
        yield
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        held[key] = handle
        try:
            yield
        finally:
            del held[key]
            fcntl.flock(handle, fcntl.LOCK_UN)


def atomic_write(path: Path, data: bytes) -> None:
    """Readers see either the old complete file or the new complete file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def check_generation(state: dict[str, Any], generation: str | None, *, session: bool = False) -> None:
    if (generation is not None and generation != state["memory_generation"]) or (
        session and state.get("require_session_generation") and generation is None
    ):
        raise SessionExpired("This session predates the memory reset. Start a new session.")


@contextmanager
def state_transaction(path: Path, language: str | None = None, *, generation: str | None = None):
    """Reload and mutate under a short lock. Keep network calls outside this block."""
    with state_lock(path):
        state = load_state(path, language)
        check_generation(state, generation)
        loaded = (state["memory_generation"], state.get("storage_revision", 0), _write_count(path))
        if language:
            state["active_language"] = language
            language_state(state, language)
        yield state
        if (state.get("memory_generation"), state.get("storage_revision", 0), _write_count(path)) == loaded:
            # The lock has been held since the load and nothing wrote this file,
            # so the snapshot is current: skip save_state's re-read and re-parse.
            _write_state(path, state)
        else:
            save_state(path, state)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def default_state(language: str) -> dict[str, Any]:
    return _default_v2_state(language)


# One parsed snapshot per process, keyed by the exact file bytes and default
# language. A bridge command loads the same unchanged file several times; a hit
# skips json.loads + migration and returns a fresh marshal copy, never a shared
# object. Matching bytes (not mtime/inode) means any external write is a miss.
_parsed_cache: dict[str, tuple[bytes, str, bytes]] = {}
_parsed_cache_guard = threading.Lock()


def load_state(path: Path, language: str | None = None) -> dict[str, Any]:
    with state_lock(path):
        default_language = language or "Spanish"
        if not path.exists():
            state = default_state(default_language)
            _write_state(path, state)
            return state
        raw = path.read_bytes()
        key = str(Path(path).resolve())
        with _parsed_cache_guard:
            cached = _parsed_cache.get(key)
        if cached is not None and cached[0] == raw and cached[1] == default_language:
            return marshal.loads(cached[2])
        try:
            state = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            return _recover_corrupt_state(path, default_language)
        if not isinstance(state, dict):
            return _recover_corrupt_state(path, default_language)
        needs_identity = "memory_generation" not in state
        state = migrate_state(state, default_language)
        if needs_identity:
            _write_state(path, state)
        else:
            _remember_parsed(key, raw, default_language, state)
        return state


def _remember_parsed(key: str, raw: bytes, language: str, state: dict[str, Any]) -> None:
    try:
        snapshot = marshal.dumps(state)
    except ValueError:  # Non-JSON value from a migration: just skip caching.
        return
    with _parsed_cache_guard:
        _parsed_cache.clear()  # Bound memory to the most recent state file.
        _parsed_cache[key] = (raw, language, snapshot)


def _recover_corrupt_state(path: Path, language: str) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = path.with_name(f"{path.stem}.corrupt.{timestamp}{path.suffix}")
    index = 1
    while backup_path.exists():
        backup_path = path.with_name(f"{path.stem}.corrupt.{timestamp}.{index}{path.suffix}")
        index += 1
    path.replace(backup_path)
    state = default_state(language)
    state["_recovered_from_corruption"] = True
    state["_corrupt_backup_path"] = str(backup_path)
    _write_state(path, state)
    return state


def migrate_state(state: dict[str, Any], language: str) -> dict[str, Any]:
    if state.get("schema_version") == 2 and isinstance(state.get("languages"), dict):
        return _normalize_v2_state(state, language)
    return _migrate_v1_to_v2(state, language)


def active_language(state: dict[str, Any]) -> str:
    language = state.get("active_language")
    if isinstance(language, str) and language.strip():
        return language
    return "Spanish"


def language_state(state: dict[str, Any], language: str | None = None) -> dict[str, Any]:
    language = language or active_language(state)
    state.setdefault("languages", {})
    if language not in state["languages"] or not isinstance(state["languages"][language], dict):
        state["languages"][language] = _default_language_state(language)
    return _normalize_language_state(state["languages"][language], language, state.get("updated_at"))


def profile_state(state: dict[str, Any], language: str | None = None) -> dict[str, Any]:
    return language_state(state, language)["profile"]


def skill_scores(state: dict[str, Any], language: str | None = None) -> dict[str, float]:
    return {
        skill: _as_float(record.get("score"), DEFAULT_SKILLS.get(skill, 0.30))
        for skill, record in language_state(state, language).get("skills", {}).items()
        if isinstance(record, dict)
    }


def set_skill_score(
    state: dict[str, Any],
    skill: str,
    score: float,
    language: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> None:
    skill = "conjugations" if skill == "conjugation" else skill
    language_data = language_state(state, language)
    skills = language_data.setdefault("skills", {})
    record = _skill_record(skills.get(skill, DEFAULT_SKILLS.get(skill, 0.30)))
    previous = _as_float(record.get("score"), DEFAULT_SKILLS.get(skill, 0.30))
    bounded = _bounded_score(score)
    record["score"] = bounded
    if bounded > previous:
        record["trend"] = "up"
    elif bounded < previous:
        record["trend"] = "down"
    else:
        record["trend"] = "flat"
    record["last_practiced"] = utc_now()
    if evidence:
        record["evidence"] = (record.get("evidence", []) + [copy.deepcopy(evidence)])[-8:]
    else:
        record.setdefault("evidence", [])
    skills[skill] = record
    language_data["updated_at"] = utc_now()


def topic_scores(state: dict[str, Any], language: str | None = None) -> dict[str, float]:
    return {
        topic: _as_float(record.get("recognition"), DEFAULT_TOPIC_MASTERY.get(topic, 0.30))
        for topic, record in language_state(state, language).get("topic_mastery", {}).items()
        if isinstance(record, dict)
    }


def set_topic_score(
    state: dict[str, Any],
    topic: str,
    score: float,
    language: str | None = None,
    modality: str = "recognition",
    evidence: dict[str, Any] | None = None,
) -> None:
    language_data = language_state(state, language)
    topics = language_data.setdefault("topic_mastery", {})
    record = _topic_record(topics.get(topic, DEFAULT_TOPIC_MASTERY.get(topic, 0.30)))
    record[modality] = _bounded_score(score)
    if evidence:
        record["evidence"] = (record.get("evidence", []) + [copy.deepcopy(evidence)])[-8:]
    else:
        record.setdefault("evidence", [])
    topics[topic] = record
    language_data["updated_at"] = utc_now()


def conversation_memory(state: dict[str, Any], language: str | None = None) -> dict[str, Any]:
    return language_state(state, language)["conversation_memory"]


def record_practice_session(
    state: dict[str, Any],
    language: str | None = None,
    practiced_at: datetime | None = None,
) -> dict[str, Any]:
    """Update daily streak and per-day counters before recording a lesson/call.

    Streaks are language-specific because each language has its own profile and
    history. The first practice keeps the default 1-day streak, same-day
    practice does not double-count, consecutive days increment, and gaps reset
    to one active day. When a new local day starts, the language daily summary is
    reset so Home recommendations and progress copy describe today's practice.
    """

    moment = practiced_at or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    moment = moment.astimezone(timezone.utc).replace(microsecond=0)
    today = moment.date()

    data = language_state(state, language)
    profile = data["profile"]
    previous_day = _profile_practice_date(profile)
    current_streak = max(1, int(profile.get("streak_days", 1) or 1))

    if previous_day == today:
        next_streak = current_streak
    elif previous_day == today - timedelta(days=1):
        next_streak = current_streak + 1
    else:
        next_streak = 1

    if previous_day != today:
        previous_summary = data.get("daily_summary", {}) if isinstance(data.get("daily_summary"), dict) else {}
        data["daily_summary"] = {
            "last_sent_at": previous_summary.get("last_sent_at"),
            "lessons_completed": 0,
            "conversations_completed": 0,
        }

    timestamp = moment.isoformat()
    profile["streak_days"] = next_streak
    profile["last_practice_date"] = today.isoformat()
    profile["last_session_at"] = timestamp
    data["updated_at"] = timestamp
    state["updated_at"] = timestamp
    return profile


def _profile_practice_date(profile: dict[str, Any]) -> date | None:
    explicit = _parse_iso_date(profile.get("last_practice_date"))
    if explicit:
        return explicit
    last_session = profile.get("last_session_at")
    if isinstance(last_session, str) and last_session.strip():
        try:
            parsed = datetime.fromisoformat(last_session.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).date()
    return None


def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def review_queue(state: dict[str, Any], language: str | None = None) -> dict[str, Any]:
    return language_state(state, language)["review_queue"]


def append_history_event(state: dict[str, Any], event: dict[str, Any], language: str | None = None) -> None:
    add_event(state, event, language)


def record_mistake(state: dict[str, Any], mistake: dict[str, Any], language: str | None = None) -> dict[str, Any]:
    language_data = language_state(state, language)
    mistake_memory = language_data.setdefault("mistake_memory", {})
    incorrect = str(mistake.get("incorrect_form", ""))
    corrected = str(mistake.get("corrected_form", ""))
    skill = str(mistake.get("skill", "other") or "other")
    topic = str(mistake.get("topic", "general") or "general")
    mistake_id = mistake.get("id") or f"mistake_{_slugify('_'.join([incorrect, corrected, skill, topic]))}"
    now = utc_now()
    existing = mistake_memory.get(mistake_id, {})
    next_review = mistake.get("next_review", existing.get("next_review"))
    if not next_review:
        next_review = (datetime.now(timezone.utc) + timedelta(days=1)).replace(microsecond=0).isoformat()
    record = {
        "id": mistake_id,
        "incorrect_form": incorrect,
        "corrected_form": corrected,
        "context": str(mistake.get("context", existing.get("context", ""))),
        "skill": skill,
        "topic": topic,
        "error_category": str(mistake.get("error_category", existing.get("error_category", "other"))),
        "first_seen": existing.get("first_seen", now),
        "last_seen": now,
        "frequency": int(existing.get("frequency", 0) or 0) + 1,
        "severity": str(mistake.get("severity", existing.get("severity", "medium"))),
        "blocked_meaning": bool(mistake.get("blocked_meaning", existing.get("blocked_meaning", False))),
        "speech_recurrence": bool(mistake.get("speech_recurrence", existing.get("speech_recurrence", False))),
        "next_review": next_review,
    }
    if "source" in mistake:
        record["source"] = mistake["source"]
    mistake_memory[mistake_id] = record
    review_id = f"review_{mistake_id}"
    queue = language_data.setdefault("review_queue", {})
    existing_review = queue.get(review_id, {}) if isinstance(queue.get(review_id), dict) else {}
    queue[review_id] = {
        "id": review_id,
        "item_type": "mistake",
        "target": topic,
        "topic": topic,
        "skill": skill,
        "source": record.get("source", "mistake_memory"),
        "due_at": next_review,
        "mistake_id": mistake_id,
        "created_at": existing_review.get("created_at", now),
        "updated_at": now,
    }
    language_data["updated_at"] = now
    return record


def add_event(state: dict[str, Any], event: dict[str, Any], language: str | None = None) -> dict[str, Any]:
    language = language or active_language(state)
    language_data = language_state(state, language)
    event_record = copy.deepcopy(event)
    event_record.setdefault("type", "progress_updated")
    event_record.setdefault("language", language)
    event_record.setdefault("occurred_at", utc_now())
    event_record.setdefault("source", "state")
    event_record.setdefault("payload", {})
    event_record.setdefault("id", _next_event_id(state))

    language_data.setdefault("history", []).append(copy.deepcopy(event_record))
    language_data["history"] = language_data["history"][-300:]
    state.setdefault("events", []).append(copy.deepcopy(event_record))
    state["events"] = state["events"][-1000:]
    return event_record


def recalculate_weak_topics(state: dict[str, Any], limit: int = 4, language: str | None = None) -> list[str]:
    candidates: list[tuple[str, float]] = []
    candidates.extend((topic, _as_float(score, 0.30)) for topic, score in topic_scores(state, language).items())
    candidates.extend((skill, _as_float(score, 0.30)) for skill, score in skill_scores(state, language).items())
    ordered = sorted(candidates, key=lambda item: item[1])

    weak_topics: list[str] = []
    for topic, _score in ordered:
        if topic not in weak_topics:
            weak_topics.append(topic)
        if len(weak_topics) >= limit:
            break
    return weak_topics


def save_state(path: Path, state: dict[str, Any]) -> None:
    """Save a current snapshot; stale callers must replay their mutation in a transaction."""
    with state_lock(path):
        if path.exists():
            current = load_state(path)
            check_generation(current, state.get("memory_generation"))
            if current["storage_revision"] != state.get("storage_revision", 0):
                raise StateConflict("Learner progress changed. Reload before saving this update.")
        _write_state(path, state)


_write_counts: dict[str, int] = {}
_write_counts_guard = threading.Lock()


def _write_count(path: Path) -> int:
    return _write_counts.get(str(Path(path).resolve()), 0)


def _write_state(path: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = utc_now()
    language_state(state)["updated_at"] = state["updated_at"]
    state["storage_revision"] = int(state.get("storage_revision", 0)) + 1
    _normalize_event_counter(state)
    _cap_events(state)
    persisted = {key: value for key, value in state.items() if not key.startswith("_")}
    # Compact output keeps the C encoder (indent forces the pure-Python one).
    atomic_write(path, (json.dumps(persisted, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    key = str(Path(path).resolve())
    with _write_counts_guard:
        _write_counts[key] = _write_counts.get(key, 0) + 1


def reset_language_state(state: dict[str, Any], language: str) -> dict[str, Any]:
    state.setdefault("languages", {})
    state["languages"][language] = _default_language_state(language)
    if not state.get("active_language"):
        state["active_language"] = language
    return state["languages"][language]


def delete_all_memory(path: Path, language: str) -> dict[str, Any]:
    with state_lock(path):
        state = default_state(language)
        state["require_session_generation"] = True
        # Publish the new epoch first: even a failed cleanup invalidates old writers.
        _write_state(path, state)
        for directory in (path.parent / "sessions", path.parent / "cache" / "tts"):
            if directory.exists():
                shutil.rmtree(directory)
        for pattern in (f"{path.stem}.corrupt.*{path.suffix}", f".{path.name}.*.tmp"):
            for backup in path.parent.glob(pattern):
                backup.unlink()
        return state


def _default_v2_state(language: str) -> dict[str, Any]:
    now = utc_now()
    return {
        "schema_version": 2,
        "memory_generation": uuid.uuid4().hex,
        "storage_revision": 0,
        "completed_sessions": {},
        "learner": {
            "id": "local-demo-learner",
            "display_name": "Demo Learner",
            "native_language": None,
            "motivation": "",
            "active_goals": DEFAULT_GOALS.copy(),
            "preferred_session_length_minutes": 10,
            "preferred_correction_style": "gentle",
            "preferred_tutor_tone": "encouraging and specific",
            "accessibility": {"transliteration": False, "larger_text": False, "reduced_motion": False},
            "created_at": now,
            "onboarded_at": None,
            "last_onboarding_at": None,
        },
        "active_language": language,
        "languages": {language: _default_language_state(language, now)},
        "preferences": {
            "lesson_minutes": 10,
            "daily_quiz_questions": 6,
            "tone": "encouraging and specific",
            "voice": "alloy",
            "video_default": "off",
            "voice_default": None,
        },
        "privacy": {
            "local_only": True,
            "store_raw_audio": False,
            "store_raw_video": False,
            "store_camera_summaries": True,
            "local_memory_notice_seen_at": None,
            "allow_export": True,
            "allow_delete": True,
            "allow_language_reset": True,
            "last_exported_at": None,
        },
        "events": [],
        "event_counter": 0,
        "updated_at": now,
    }


def _default_language_state(language: str, now: str | None = None) -> dict[str, Any]:
    now = now or utc_now()
    return {
        "profile": {
            "target_language": language,
            "current_level": "A1",
            "level_confidence": 0.45,
            "xp": 0,
            "streak_days": 1,
            "last_practice_date": None,
            "learning_goals": DEFAULT_GOALS.copy(),
            "last_session_at": None,
            "self_reported_level": None,
            "speaking_comfort": None,
            "placement_completed_at": None,
            "placement_method": None,
            "first_practice_goal": None,
            "judged_strengths": [],
            "judged_weaknesses": [],
        },
        "skills": {skill: _skill_record(score) for skill, score in DEFAULT_SKILLS.items()},
        "topic_mastery": {topic: _topic_record(score) for topic, score in DEFAULT_TOPIC_MASTERY.items()},
        "weak_topics": ["past tense", "conjugations", "vocabulary"],
        "recent_topics": [],
        "review_queue": {},
        "conversation_memory": _default_conversation_memory(language),
        "mistake_memory": {},
        "history": [],
        "daily_summary": {"last_sent_at": None, "lessons_completed": 0},
        "updated_at": now,
    }


def _default_conversation_memory(language: str) -> dict[str, Any]:
    return {
        "sessions_completed": 0,
        "total_turns": 0,
        "fluency_score": 0.30,
        "speaking_confidence": 0.30,
        "recent_topics": [],
        "missed_phrases": [],
        "last_video_context": {"summary": None, "primary_object": None, "confidence": None, "used_at": None},
        "next_speaking_goal": f"Answer simple questions in full {language} sentences.",
        "next_conversation_goal": None,
        "post_call_summaries": [],
    }


def _normalize_v2_state(state: dict[str, Any], language: str) -> dict[str, Any]:
    default = _default_v2_state(state.get("active_language") or language)
    for key in ("skills", "topic_mastery", "weak_topics", "recent_topics", "review_queue", "conversation_memory", "history", "daily_summary"):
        state.pop(key, None)
    for key, value in default.items():
        if key not in state:
            state[key] = copy.deepcopy(value)
    state["schema_version"] = 2
    state.setdefault("active_language", language)
    state.setdefault("languages", {})
    for lang, lang_state in list(state["languages"].items()):
        if isinstance(lang_state, dict):
            state["languages"][lang] = _normalize_language_state(lang_state, lang, state.get("updated_at"))
    if state["active_language"] not in state["languages"]:
        state["languages"][state["active_language"]] = _default_language_state(state["active_language"], state.get("updated_at"))
    learner = state.setdefault("learner", {})
    for key in ("name", "target_language", "current_level", "level", "xp", "streak_days", "learning_goals"):
        learner.pop(key, None)
    for key, value in default["learner"].items():
        learner.setdefault(key, copy.deepcopy(value))
    learner.setdefault("created_at", state.get("updated_at") or utc_now())
    preferences = state.setdefault("preferences", {})
    for key, value in default["preferences"].items():
        preferences.setdefault(key, copy.deepcopy(value))
    privacy = state.setdefault("privacy", {})
    for key, value in default["privacy"].items():
        privacy.setdefault(key, copy.deepcopy(value))
    state.setdefault("events", [])
    _normalize_event_counter(state)
    return state


def _normalize_language_state(language_data: dict[str, Any], language: str, updated_at: str | None = None) -> dict[str, Any]:
    """Fill defaults and coerce records in place; skip the deep-copying rebuild when it would change nothing.

    The check is content-based (no marker is stored), so it stays correct after any
    load, replacement, or mutation of the language dict.
    """
    if _language_state_is_normalized(language_data):
        return language_data
    return _normalize_language_state_full(language_data, language, updated_at)


@lru_cache(maxsize=1)
def _required_keys() -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    default = _default_language_state("Spanish", "-")
    return tuple(default), tuple(default["profile"]), tuple(_default_conversation_memory("Spanish"))


_TOPIC_SCORE_KEYS = ("recognition", "recall", "spoken_use", "written_use", "listening")


def _is_bounded_score(value: Any) -> bool:
    # Exactly what _bounded_score() returns unchanged: a float already in [0.05, 0.99] (NaN fails).
    return type(value) is float and 0.05 <= value <= 0.99


def _has_normalized_evidence(record: dict[str, Any]) -> bool:
    evidence = record.get("evidence")
    return type(evidence) is list and len(evidence) <= 8


def _language_state_is_normalized(language_data: Any) -> bool:
    """True only when _normalize_language_state_full() would leave the content unchanged."""
    language_keys, profile_keys, memory_keys = _required_keys()
    if not isinstance(language_data, dict) or any(key not in language_data for key in language_keys):
        return False
    profile = language_data["profile"]
    if not isinstance(profile, dict) or any(key not in profile for key in profile_keys):
        return False
    skills = language_data["skills"]
    if not isinstance(skills, dict) or "conjugation" in skills or any(skill not in skills for skill in DEFAULT_SKILLS):
        return False
    for record in skills.values():
        if not (
            isinstance(record, dict)
            and _is_bounded_score(record.get("score"))
            and "trend" in record
            and "last_practiced" in record
            and _has_normalized_evidence(record)
        ):
            return False
    topics = language_data["topic_mastery"]
    if not isinstance(topics, dict) or any(topic not in topics for topic in DEFAULT_TOPIC_MASTERY):
        return False
    for record in topics.values():
        if not (
            isinstance(record, dict)
            and all(_is_bounded_score(record.get(key)) for key in _TOPIC_SCORE_KEYS)
            and "review_interval_days" in record
            and "last_success" in record
            and "last_failure" in record
            and _has_normalized_evidence(record)
        ):
            return False
    memory = language_data["conversation_memory"]
    return isinstance(memory, dict) and "last_video_object" not in memory and all(key in memory for key in memory_keys)


def _normalize_language_state_full(language_data: dict[str, Any], language: str, updated_at: str | None = None) -> dict[str, Any]:
    default = _default_language_state(language, updated_at)
    for key, value in default.items():
        language_data.setdefault(key, copy.deepcopy(value))
    profile = language_data.setdefault("profile", {})
    for key, value in default["profile"].items():
        profile.setdefault(key, copy.deepcopy(value))
    profile.setdefault("target_language", language)

    skills = language_data.setdefault("skills", {})
    if "conjugation" in skills:
        skills["conjugations"] = skills.pop("conjugation")
    for skill, score in DEFAULT_SKILLS.items():
        skills[skill] = _skill_record(skills.get(skill, score))
    for skill, record in list(skills.items()):
        skills[skill] = _skill_record(record)

    topics = language_data.setdefault("topic_mastery", {})
    for topic, score in DEFAULT_TOPIC_MASTERY.items():
        topics[topic] = _topic_record(topics.get(topic, score))
    for topic, record in list(topics.items()):
        topics[topic] = _topic_record(record)

    memory = language_data.setdefault("conversation_memory", {})
    default_memory = _default_conversation_memory(language)
    for key, value in default_memory.items():
        memory.setdefault(key, copy.deepcopy(value))
    if "last_video_object" in memory:
        memory.setdefault("last_video_context", copy.deepcopy(default_memory["last_video_context"]))
        memory["last_video_context"]["primary_object"] = memory.get("last_video_object")

    language_data.setdefault("mistake_memory", {})
    language_data.setdefault("review_queue", {})
    language_data.setdefault("history", [])
    language_data.setdefault("daily_summary", copy.deepcopy(default["daily_summary"]))
    return language_data


def _migrate_v1_to_v2(v1_state: dict[str, Any], language: str) -> dict[str, Any]:
    source = copy.deepcopy(v1_state)
    learner = source.get("learner", {}) if isinstance(source.get("learner"), dict) else {}
    preferences = source.get("preferences", {}) if isinstance(source.get("preferences"), dict) else {}
    target_language = learner.get("target_language") or language
    updated_at = source.get("updated_at") or utc_now()
    v2 = _default_v2_state(target_language)
    v2["updated_at"] = updated_at
    v2["active_language"] = target_language

    v2["learner"]["display_name"] = learner.get("name", v2["learner"]["display_name"])
    v2["learner"]["active_goals"] = copy.deepcopy(learner.get("learning_goals", v2["learner"]["active_goals"]))
    v2["learner"]["preferred_session_length_minutes"] = preferences.get("lesson_minutes", v2["learner"]["preferred_session_length_minutes"])
    v2["learner"]["preferred_tutor_tone"] = preferences.get("tone", v2["learner"]["preferred_tutor_tone"])
    v2["learner"]["created_at"] = updated_at

    language_data = v2["languages"][target_language]
    profile = language_data["profile"]
    profile["target_language"] = target_language
    profile["current_level"] = learner.get("current_level") or learner.get("level", "A1")
    profile["xp"] = int(learner.get("xp", 0) or 0)
    profile["streak_days"] = int(learner.get("streak_days", 1) or 1)
    profile["learning_goals"] = copy.deepcopy(learner.get("learning_goals", DEFAULT_GOALS))

    skills = source.get("skills", {}) if isinstance(source.get("skills"), dict) else {}
    if "conjugation" in skills and "conjugations" not in skills:
        skills["conjugations"] = skills["conjugation"]
    for skill, score in skills.items():
        if skill == "conjugation":
            continue
        language_data["skills"][skill] = _skill_record(score)

    topics = source.get("topic_mastery", {}) if isinstance(source.get("topic_mastery"), dict) else {}
    for topic, score in topics.items():
        language_data["topic_mastery"][topic] = _topic_record(score)

    language_data["weak_topics"] = copy.deepcopy(source.get("weak_topics", language_data["weak_topics"]))
    language_data["recent_topics"] = copy.deepcopy(source.get("recent_topics", []))
    language_data["daily_summary"] = copy.deepcopy(source.get("daily_summary", language_data["daily_summary"]))
    language_data["updated_at"] = updated_at

    v2["preferences"]["lesson_minutes"] = preferences.get("lesson_minutes", v2["preferences"]["lesson_minutes"])
    v2["preferences"]["daily_quiz_questions"] = preferences.get("daily_quiz_questions", v2["preferences"]["daily_quiz_questions"])
    v2["preferences"]["tone"] = preferences.get("tone", v2["preferences"]["tone"])

    _migrate_review_queue(source, language_data)
    _migrate_conversation_memory(source, language_data, target_language)
    _migrate_history(source, v2, target_language)

    recognized = {
        "learner",
        "weak_topics",
        "skills",
        "topic_mastery",
        "preferences",
        "recent_topics",
        "review_queue",
        "history",
        "daily_summary",
        "conversation_memory",
        "updated_at",
    }
    legacy_extra = {key: copy.deepcopy(value) for key, value in source.items() if key not in recognized}
    if legacy_extra:
        language_data["legacy_extra"] = legacy_extra

    return _normalize_v2_state(v2, target_language)


def _migrate_review_queue(source: dict[str, Any], language_data: dict[str, Any]) -> None:
    queue = source.get("review_queue", {}) if isinstance(source.get("review_queue"), dict) else {}
    for topic, value in queue.items():
        review_id = f"review_topic_{_slugify(topic)}"
        record = copy.deepcopy(value) if isinstance(value, dict) else {"value": value}
        record.update(
            {
                "id": review_id,
                "item_type": "topic",
                "target": topic,
                "topic": record.get("topic", topic),
                "source": "lesson",
            }
        )
        if "focus_skill" in record and "skill" not in record:
            record["skill"] = record["focus_skill"]
        language_data.setdefault("review_queue", {})[review_id] = record


def _migrate_conversation_memory(source: dict[str, Any], language_data: dict[str, Any], language: str) -> None:
    old_memory = source.get("conversation_memory", {}) if isinstance(source.get("conversation_memory"), dict) else {}
    memory = language_data["conversation_memory"]
    for key in ("sessions_completed", "total_turns", "fluency_score", "speaking_confidence", "recent_topics", "missed_phrases", "next_speaking_goal"):
        if key in old_memory:
            memory[key] = copy.deepcopy(old_memory[key])
    if "last_video_object" in old_memory:
        memory["last_video_context"]["primary_object"] = old_memory.get("last_video_object")
    if "last_session_at" in old_memory:
        memory["last_session_at"] = old_memory["last_session_at"]
        language_data["profile"]["last_session_at"] = old_memory["last_session_at"]
    if "fluency_score" in old_memory and "fluency" not in source.get("skills", {}):
        language_data["skills"]["fluency"] = _skill_record(old_memory.get("fluency_score", 0.30))
    for phrase in old_memory.get("missed_phrases", []) if isinstance(old_memory.get("missed_phrases"), list) else []:
        record_mistake(
            {"schema_version": 2, "active_language": language, "languages": {language: language_data}},
            {
                "incorrect_form": "",
                "corrected_form": str(phrase),
                "context": "Legacy missed phrase from v1 conversation memory.",
                "skill": "speaking",
                "topic": "conversation",
                "error_category": "other",
                "source": "legacy_missed_phrase",
            },
            language,
        )


def _migrate_history(source: dict[str, Any], v2: dict[str, Any], language: str) -> None:
    history = source.get("history", []) if isinstance(source.get("history"), list) else []
    for item in history:
        legacy = copy.deepcopy(item)
        if isinstance(item, dict):
            mode = item.get("mode")
            if mode == "conversation":
                event_type = "conversation_started"
            elif mode == "conversation_turn":
                event_type = "learner_replied"
            else:
                event_type = "lesson_completed"
            summary = _history_summary(item, event_type)
        else:
            event_type = "progress_updated"
            summary = "Migrated legacy history item."
        add_event(
            v2,
            {
                "type": event_type,
                "occurred_at": source.get("updated_at") or utc_now(),
                "language": language,
                "source": "legacy_migration",
                "summary": summary,
                "payload": {"legacy": legacy},
            },
            language,
        )


def _history_summary(item: dict[str, Any], event_type: str) -> str:
    topic = item.get("topic", "unknown topic")
    if event_type == "conversation_started":
        return f"Migrated conversation on {topic}."
    if event_type == "learner_replied":
        return f"Migrated conversation turn on {topic}."
    return f"Migrated lesson on {topic}."


def _legacy_history_event_type(item: Any) -> str:
    if isinstance(item, dict):
        if item.get("mode") == "conversation":
            return "conversation_started"
        if item.get("mode") == "conversation_turn":
            return "learner_replied"
        return "lesson_completed"
    return "progress_updated"


def _looks_like_event(item: Any) -> bool:
    return isinstance(item, dict) and {"id", "type", "occurred_at", "payload"}.issubset(item)


def _skill_record(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        record = copy.deepcopy(value)
        record["score"] = _bounded_score(record.get("score", 0.30))
        record.setdefault("trend", "flat")
        record.setdefault("last_practiced", None)
        record.setdefault("evidence", [])
        record["evidence"] = list(record["evidence"])[-8:] if isinstance(record["evidence"], list) else []
        return record
    return {"score": _bounded_score(value), "trend": "flat", "last_practiced": None, "evidence": []}


def _topic_record(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        base = _bounded_score(value.get("recognition", 0.30))
        record = copy.deepcopy(value)
    else:
        base = _bounded_score(value)
        record = {}
    record.setdefault("recognition", base)
    record["recognition"] = _bounded_score(record["recognition"])
    for key in ("recall", "spoken_use", "written_use", "listening"):
        record.setdefault(key, base)
        record[key] = _bounded_score(record[key])
    record.setdefault("review_interval_days", 1)
    record.setdefault("last_success", None)
    record.setdefault("last_failure", None)
    record.setdefault("evidence", [])
    record["evidence"] = list(record["evidence"])[-8:] if isinstance(record["evidence"], list) else []
    return record


def _bounded_score(value: Any) -> float:
    return max(0.05, min(0.99, _as_float(value, 0.30)))


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _slugify(value: Any) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")
    return slug or "item"


def _next_event_id(state: dict[str, Any]) -> str:
    _normalize_event_counter(state)
    state["event_counter"] = int(state.get("event_counter", 0) or 0) + 1
    return f"evt_{datetime.now(timezone.utc).strftime('%Y%m%d')}_{state['event_counter']:06d}"


def _normalize_event_counter(state: dict[str, Any]) -> None:
    events = state.get("events", [])
    count = len(events) if isinstance(events, list) else 0
    if isinstance(events, list):
        suffixes = []
        for event in events:
            if not isinstance(event, dict):
                continue
            event_id = str(event.get("id") or "")
            match = re.search(r"_(\d{6})$", event_id)
            if match:
                suffixes.append(int(match.group(1)))
        count = max([count, *suffixes] or [0])
    try:
        current = int(state.get("event_counter", count) or 0)
    except (TypeError, ValueError):
        current = count
    state["event_counter"] = max(current, count)


def _cap_events(state: dict[str, Any]) -> None:
    if isinstance(state.get("events"), list):
        state["events"] = state["events"][-1000:]
    for lang, lang_state in state.get("languages", {}).items():
        if isinstance(lang_state, dict) and isinstance(lang_state.get("history"), list):
            lang_state["history"] = lang_state["history"][-300:]
