from __future__ import annotations

import importlib.util
import json
import os
import random
import ssl
import time
import urllib.error
import urllib.request
from typing import Any

import certifi

from fluent_ai.agent import current_level
from fluent_ai.config import load_env_file, openai_model
from fluent_ai.state import active_language, conversation_memory, language_state, profile_state


ALLOWED_QUIZ_ERROR_CATEGORIES = {
    "vocabulary_missing",
    "wrong_conjugation",
    "wrong_tense",
    "word_order",
    "comprehension",
    "too_short",
    "unnatural",
}

ALLOWED_QUIZ_SEVERITIES = {"low", "medium", "high"}

# Network deadline policy for SDK calls. The read timeout matches the previous 30s budget so
# slow-but-alive responses behave exactly as before; connect is short so dropped Wi-Fi fails fast.
OPENAI_READ_TIMEOUT_S = 30.0
OPENAI_CONNECT_TIMEOUT_S = 10.0
# Same retry budget as the SDK default (2), applied to retryable HTTP statuses and non-timeout
# connection errors. Timeouts are never retried: on a hanging network each retry costs a full timeout.
OPENAI_MAX_RETRIES = 2
# After a timeout or exhausted connection retries, later calls on this provider skip the network.
NETWORK_CIRCUIT_COOLDOWN_S = 60.0


VOICE_TURN_POLICY = """
- Do not interrupt the learner. Treat short pauses, filler words, self-corrections, and thinking sounds as part of their turn.
- Wait for a real pause of about 2.5 seconds before responding. If the learner sounds mid-sentence, keep listening.
- If the learner is silent for several seconds after your question, give one short check-in such as "Take your time" or "¿Quieres una pista?". Do not monologue.
""".strip()

HELP_POLICY = """
- If the learner says they did not understand, asks you to repeat, asks what something means, or falls back to English, respond in the language they used for that help request.
- For English help, explain the meaning in English first, then offer one simple target-language phrase and gently invite them back into the target language.
- After two failed attempts or repeated confusion, use more English scaffolding briefly, then continue in the target language when they are ready.
""".strip()

# Voice sessions need the pause/turn-taking rules; typed turns only need the help rules.
NATURAL_TURN_POLICY = "Natural conversation policy:\n" + VOICE_TURN_POLICY + "\n" + HELP_POLICY


class OpenAIProvider:
    def __init__(self) -> None:
        load_env_file()
        self.api_key = os.getenv("OPENAI_API_KEY")
        self.model = openai_model()
        self.reasoning_effort = os.getenv("OPENAI_REASONING_EFFORT", "low")
        self.verbosity = os.getenv("OPENAI_VERBOSITY", "low")
        self.last_error: str | None = None
        self.network_logs: list[str] = []
        self._client = None
        self._client_error: str | None = None
        self._network_circuit_open_until = 0.0

    @property
    def available(self) -> bool:
        return bool(self.api_key) and self._load_client() is not None

    def status(self) -> str:
        # Status is attached to nearly every bridge response. Importing the SDK here would add
        # ~0.2s CPU and ~36 MB RSS to commands that never call it, so only check it is installed.
        if not self.api_key:
            return "OpenAI required: OPENAI_API_KEY is not set."
        if self._client is None and self._client_error is None and importlib.util.find_spec("openai") is None:
            self._client_error = "OpenAI SDK import failed: ModuleNotFoundError"
        if self._client_error:
            return f"OpenAI disabled: {self._client_error}"
        return f"OpenAI enabled: model {self.model}."

    def realtime_client_secret(
        self,
        state: dict[str, Any],
        *,
        video_on: bool = False,
        video_context: str | None = None,
    ) -> dict[str, Any]:
        if not self.api_key:
            return {"ok": False, "error": "OPENAI_API_KEY is not set."}

        realtime_model = os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime")
        voice = os.getenv("OPENAI_REALTIME_VOICE", "alloy")
        target_language = active_language(state)
        visual = f" If video context is enabled, use this camera analysis: {video_context}." if video_on and video_context else ""
        goal_instruction = _next_conversation_goal_instruction(state)
        instructions = _realtime_instructions(
            target_language=target_language,
            level=current_level(state),
            weak_topics=language_state(state).get("weak_topics", []),
            visual=visual,
            goal_instruction=goal_instruction,
        )
        turn_detection = _realtime_turn_detection(state)
        payload = {
            "expires_after": {"anchor": "created_at", "seconds": 600},
            "session": {
                "type": "realtime",
                "model": realtime_model,
                "instructions": instructions,
                "output_modalities": ["audio"],
                "audio": {
                    "input": {
                        "turn_detection": turn_detection,
                        # Learner turns are recorded from input transcription events; they are
                        # only emitted when transcription is enabled for the session.
                        "transcription": {"model": os.getenv("OPENAI_REALTIME_TRANSCRIBE_MODEL", "gpt-4o-mini-transcribe")},
                    },
                    "output": {
                        "voice": voice,
                    },
                },
            },
        }
        request = urllib.request.Request(
            "https://api.openai.com/v1/realtime/client_secrets",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20, context=_certifi_ssl_context()) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            return {"ok": False, "error": f"Realtime client secret failed: HTTP {exc.code}: {detail[:300]}"}
        except Exception as exc:
            return {"ok": False, "error": f"Realtime client secret failed: {exc.__class__.__name__}: {exc}"}

        secret_value = data.get("value")
        if not secret_value and isinstance(data.get("client_secret"), dict):
            secret_value = data["client_secret"].get("value")

        return {
            "ok": True,
            "client_secret": secret_value,
            "expires_at": data.get("expires_at")
            or (data.get("client_secret", {}).get("expires_at") if isinstance(data.get("client_secret"), dict) else None),
            "session": data.get("session", {}),
            "model": realtime_model,
            "voice": voice,
            "turn_detection": turn_detection,
            "instructions": instructions,
        }

    def analyze_camera_frame(self, state: dict[str, Any], image_data_url: str) -> dict[str, Any]:
        if not self.api_key:
            return {"ok": False, "error": "OPENAI_API_KEY is not set."}
        if not image_data_url.startswith("data:image/"):
            return {"ok": False, "error": "Camera frame must be an image data URL."}

        vision_model = os.getenv("OPENAI_VISION_MODEL", "gpt-4.1-mini")
        target_language = active_language(state)
        prompt = (
            f"You are the Vision Context Agent for a live {target_language} tutoring call. "
            "The image is a camera frame from the learner's current video feed. "
            "Look at the camera frame and return JSON only with keys: "
            "summary, primary_object, spanish_prompt, confidence. "
            "summary should be one short English phrase about what is visible right now. "
            "primary_object should be the main object or scene, or empty string if unclear. "
            "Prefer being uncertain over being wrong: if you cannot clearly identify the object, set confidence to low and say unclear instead of guessing. "
            f"spanish_prompt should be one beginner-friendly {target_language} tutor prompt using what you see. "
            "If the frame looks like a synthetic webcam test pattern or fake media source, say "
            '"synthetic test camera feed" in summary, leave primary_object empty, and do not invent an object. '
            "Do not identify private or sensitive personal attributes."
        )
        payload = {
            "model": vision_model,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": prompt},
                        {"type": "input_image", "image_url": image_data_url, "detail": "low"},
                    ],
                }
            ],
        }
        request = urllib.request.Request(
            "https://api.openai.com/v1/responses",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=12, context=_certifi_ssl_context()) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            return {"ok": False, "error": f"Vision analysis failed: HTTP {exc.code}: {detail[:300]}"}
        except Exception as exc:
            return {"ok": False, "error": f"Vision analysis failed: {exc.__class__.__name__}: {exc}"}

        output_text = _response_output_text(data)
        parsed = _extract_json(output_text)
        if not isinstance(parsed, dict):
            parsed = {
                "summary": "camera frame analyzed",
                "primary_object": "",
                "spanish_prompt": output_text[:220],
                "confidence": "medium",
            }

        return {
            "ok": True,
            "model": vision_model,
            "summary": str(parsed.get("summary") or "camera frame analyzed")[:180],
            "primary_object": str(parsed.get("primary_object") or "")[:80],
            "spanish_prompt": str(parsed.get("spanish_prompt") or "")[:220],
            "confidence": str(parsed.get("confidence") or "medium")[:40],
        }

    def health_check(self) -> bool:
        if not self.available:
            return False
        text = self._text_response("Return exactly: FLUENTAI_OK")
        return "FLUENTAI_OK" in text

    def enhance_lesson(self, state: dict[str, Any], lesson: dict[str, Any]) -> dict[str, Any]:
        if not self.available:
            return lesson

        profile = profile_state(state)
        pronunciation_hints = lesson.get("pronunciation_hints") or []
        cultural_note = lesson.get("cultural_note") or ""
        prompt = f"""
You are the Lesson Generator Agent for FluentAI.
Return JSON only. Do not use Markdown.

Learner profile:
- target language: {active_language(state)}
- level: {current_level(state)}
- weak topics: {', '.join(language_state(state).get('weak_topics', []))}
- learning goals: {'; '.join(profile.get('learning_goals', []))}

Keep this lesson topic and focus:
- topic: {lesson['topic']}
- focus skill: {lesson['focus_skill']}
- duration minutes: {lesson['minutes']}
- selection reason: {lesson.get('reason', 'No selection reason provided.')}
- pronunciation hints to preserve as context: {json.dumps(pronunciation_hints, ensure_ascii=True)}
- cultural note to preserve as context: {json.dumps(cultural_note, ensure_ascii=True)}

Return exactly these keys:
{{
  "vocabulary": [["target-language phrase", "English meaning"], ... five items],
  "grammar_explanation": "one concise explanation",
  "examples": [["target-language sentence", "English meaning"], ... three items],
  "micro_task": "one short speaking task"
}}

Requirements:
- Keep the target language natural and level-appropriate.
- For A1/A2, keep sentences very short.
- Prefer practical conversation examples.
"""
        text = self._text_response(prompt)
        data = _extract_json(text)
        if not isinstance(data, dict):
            return lesson

        enhanced = lesson.copy()
        if _valid_pairs(data.get("vocabulary"), 5):
            enhanced["vocabulary"] = data["vocabulary"]
        if isinstance(data.get("grammar_explanation"), str):
            enhanced["grammar_explanation"] = data["grammar_explanation"]
        if _valid_pairs(data.get("examples"), 3):
            enhanced["examples"] = data["examples"]
        if isinstance(data.get("micro_task"), str):
            enhanced["micro_task"] = data["micro_task"]
        for field in ("pronunciation_hints", "cultural_note"):
            if lesson.get(field):
                enhanced[field] = lesson[field]
        enhanced["source"] = "openai"
        return enhanced

    def synthesize_speech(self, phrase: str, language: str, voice: str) -> bytes | None:
        if not self.available:
            return None
        phrase = " ".join(str(phrase or "").strip().split())
        language = " ".join(str(language or "Spanish").strip().split()) or "Spanish"
        voice = " ".join(str(voice or "alloy").strip().split()) or "alloy"
        if not phrase:
            return None

        client = self._load_client()
        if client is None:
            return None
        try:
            response = self._network_call(
                client.audio.speech.create,
                model=os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
                voice=voice,
                input=phrase,
                instructions=f"This is {language}. Speak only the phrase, naturally, for language listening practice.",
                response_format="mp3",
            )
            return response.read()
        except TypeError:
            try:
                response = self._network_call(
                    client.audio.speech.create,
                    model=os.getenv("OPENAI_TTS_MODEL", "tts-1"),
                    voice=voice,
                    input=phrase,
                    response_format="mp3",
                )
                return response.read()
            except Exception as exc:
                self.last_error = _safe_error(exc)
                return None
        except Exception as exc:
            self.last_error = _safe_error(exc)
            return None

    def evaluate_quiz_answers(
        self,
        state: dict[str, Any],
        lesson: dict[str, Any],
        items: list[dict[str, Any]],
    ) -> list[dict[str, Any] | None] | None:
        if not self.available:
            return None
        if not items:
            return []

        prompt = f"""
You are FluentAI's Quiz Evaluator Agent.
Return strict JSON only. Do not use Markdown.

Allowed error_category values for incorrect answers, plus advisory "unnatural" on correct answers:
{", ".join(sorted(ALLOWED_QUIZ_ERROR_CATEGORIES))}

Return a strict JSON array with one object per item, in the same order.
Each object must be exactly:
{{
  "correct": true or false,
  "error_category": null or one allowed value,
  "feedback": "one specific learner-facing sentence",
  "corrected_form": null or "the corrected target-language form",
  "severity": "low" or "medium" or "high",
  "confidence": number from 0 to 1
}}

Use correct=true and error_category="unnatural" only when the answer is understandable but not the native phrasing.

Lesson context:
- language: {active_language(state)}
- level: {current_level(state)}
- topic: {lesson.get('topic')}
- focus skill: {lesson.get('focus_skill')}
- reason: {lesson.get('reason', '')}

Items:
{json.dumps(items, ensure_ascii=True)}
"""
        data = _extract_json(self._text_response(prompt))
        if not isinstance(data, list) or len(data) != len(items):
            return None
        return [_validate_quiz_grade(item) for item in data]

    def evaluate_conversation_reply(
        self,
        state: dict[str, Any],
        topic: dict[str, Any],
        learner_text: str,
    ) -> dict[str, Any] | None:
        if not self.available:
            return None

        prompt = f"""
You are FluentAI's Conversation Evaluator Agent.
Return strict JSON only. Do not use Markdown.

Judge one learner reply for grammar and meaning at the learner's level.
Be lenient about missing accents, capitalization, punctuation, and casual wording.
Only flag real errors. If the reply is correct or naturally understandable for this level, set correction, incorrect_form, corrected_form, error_category to null.

Allowed error_category values:
{", ".join(sorted(ALLOWED_QUIZ_ERROR_CATEGORIES))}

Return exactly this JSON object:
{{
  "score": number from 0 to 1,
  "understandable": true or false,
  "correction": null or "one short learner-facing corrected sentence",
  "incorrect_form": null or "the exact incorrect learner phrase",
  "corrected_form": null or "the corrected target-language form",
  "error_category": null or one allowed value,
  "feedback": "one specific learner-facing sentence",
  "blocked_meaning": true or false
}}

Learner context:
- target language: {active_language(state)}
- level: {current_level(state)}
- current topic: {topic.get('topic')}
- complexity: {topic.get('complexity')}
- support/model phrase: {topic.get('support', '')}
- expected keywords: {json.dumps(topic.get('keywords', []), ensure_ascii=True)}

Learner reply:
{learner_text}
"""
        data = _extract_json(self._text_response(prompt))
        return _validate_conversation_grade(data)

    def conversation_tutor_reply(
        self,
        topic: dict[str, Any],
        state: dict[str, Any],
        transcript: list[Any],
        phase: str,
        fallback: str,
    ) -> str | None:
        if not self.available:
            return None

        target_language = active_language(state)
        recent_turns = "\n".join(
            f"Tutor: {turn.tutor_text}\nLearner: {turn.learner_text}\nFeedback: {turn.feedback}"
            for turn in transcript[-3:]
        )
        visual = topic.get("visual", {})
        goal_guidance = _topic_goal_guidance(topic)
        prompt = f"""
You are FluentAI's Conversation Tutor Agent.
Return only the next tutor utterance. No labels. No Markdown.

Product behavior:
- You initiate and steer the conversation.
- The selected target language is {target_language}.
- Detect whether the learner's latest reply is in Hindi, Spanish, French, or English.
- If the learner replies in Hindi, Spanish, or French, answer in that same language.
- If the learner asks what a phrase means, asks for English, says they do not understand, or asks for help, answer the question directly in English first. Then give one simple {target_language} model phrase and a tiny follow-up.
- Match the learner's level: {current_level(state)}.
- Current topic: {topic['topic']}.
- Complexity: {topic['complexity']}.
- Tutor guidance: {goal_guidance or 'No lesson-specific goal for this call.'}
- If beginner, use one short sentence plus one simple question.
- If advanced, ask for opinions, reasons, tradeoffs, or examples.
- If video context exists, use it naturally.
- Be warm, conversational, and specific.
- Help policy:
{HELP_POLICY}

Video context:
{json.dumps(visual, ensure_ascii=True)}

Recent turns:
{recent_turns or "No prior turns. Start the call now."}

Fallback utterance to improve if useful:
{fallback}

Phase: {phase}
"""
        text = self._text_response(prompt)
        cleaned = " ".join(text.strip().split())
        if not cleaned:
            return None
        return cleaned[:500]

    def _load_client(self):
        if self._client is not None:
            return self._client
        try:
            from openai import OpenAI
        except Exception as exc:  # pragma: no cover - depends on local package state.
            self.last_error = self._client_error = f"OpenAI SDK import failed: {exc.__class__.__name__}"
            return None

        try:
            self._client = OpenAI(api_key=self.api_key, timeout=_openai_timeout(), max_retries=0)
        except Exception as exc:  # pragma: no cover - defensive.
            self.last_error = self._client_error = f"OpenAI client setup failed: {exc.__class__.__name__}"
            return None
        return self._client

    def _text_response(self, prompt: str) -> str:
        client = self._load_client()
        if client is None:
            return ""

        kwargs: dict[str, Any] = {
            "model": self.model,
            "input": prompt,
            "reasoning": {"effort": self.reasoning_effort},
            "text": {"verbosity": self.verbosity},
        }
        try:
            try:
                response = self._network_call(client.responses.create, **kwargs)
            except TypeError:
                response = self._network_call(client.responses.create, model=self.model, input=prompt)
        except Exception as exc:
            self.last_error = _safe_error(exc)
            return ""

        output_text = getattr(response, "output_text", None)
        if output_text:
            return output_text
        return str(response)


    def _network_call(self, create: Any, **kwargs: Any) -> Any:
        """Call an SDK method with the SDK's status retries, but fail fast on a dead network.

        A timeout (or connection errors that survive retries) opens a per-provider circuit, so the
        remaining model calls in the same bridge command or web request return to their existing
        fallback immediately instead of each waiting out their own timeouts.
        """
        if time.monotonic() < self._network_circuit_open_until:
            raise NetworkCircuitOpen(
                "Skipped OpenAI call: the network failed earlier in this request (circuit open)."
            )
        for attempt in range(OPENAI_MAX_RETRIES + 1):
            try:
                return create(**kwargs)
            except Exception as exc:
                kind = _network_error_kind(exc)
                retries_left = attempt < OPENAI_MAX_RETRIES
                if kind == "timeout" or (kind == "connection" and not retries_left):
                    self._open_network_circuit(exc)
                    raise
                if not retries_left or not (kind == "connection" or _retryable_status(exc)):
                    raise
                time.sleep(_retry_delay(exc, attempt))
        raise AssertionError("unreachable")  # pragma: no cover

    def _open_network_circuit(self, exc: Exception) -> None:
        self._network_circuit_open_until = time.monotonic() + NETWORK_CIRCUIT_COOLDOWN_S
        self.network_logs.append(
            f"[Network Agent] {exc.__class__.__name__}: skipping further OpenAI calls for "
            f"{NETWORK_CIRCUIT_COOLDOWN_S:.0f}s and using local fallbacks."
        )


class NetworkCircuitOpen(Exception):
    """Raised instead of a network call while the provider's circuit is open."""


def _openai_timeout() -> Any:
    # openai re-exports its HTTP client's Timeout (httpx in 1.x, httpx2 in 3.x), so use that
    # rather than importing either client directly. Imported lazily like the SDK itself.
    try:
        from openai import Timeout
    except Exception:  # pragma: no cover - depends on local package state.
        return OPENAI_READ_TIMEOUT_S
    return Timeout(OPENAI_READ_TIMEOUT_S, connect=OPENAI_CONNECT_TIMEOUT_S)


def _network_error_kind(exc: Exception) -> str | None:
    """Classify SDK network failures by class name so no module-level openai import is needed."""
    names = {cls.__name__ for cls in type(exc).__mro__}
    if "APITimeoutError" in names or isinstance(exc, TimeoutError):
        return "timeout"
    if "APIConnectionError" in names or isinstance(exc, ConnectionError):
        return "connection"
    return None


def _retryable_status(exc: Exception) -> bool:
    # Mirrors the SDK's default policy: 408, 409, 429 and 5xx responses are retried.
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and (status in (408, 409, 429) or status >= 500)


def _retry_delay(exc: Exception, attempt: int) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    try:
        retry_after = float(headers.get("retry-after", ""))
    except (TypeError, ValueError, AttributeError):
        retry_after = -1.0
    if 0 < retry_after <= 60:
        return retry_after
    return min(0.5 * (2**attempt), 8.0) * (1 - 0.25 * random.random())


def _certifi_ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=certifi.where())


def _realtime_instructions(
    *,
    target_language: str,
    level: str,
    weak_topics: list[Any],
    visual: str = "",
    goal_instruction: str = "",
) -> str:
    weak = ", ".join(str(topic) for topic in weak_topics) or "none"
    goal = f" Today, steer toward: {goal_instruction}. " if goal_instruction else ""
    return (
        f"You are FluentAI, a warm live {target_language} tutor in a FaceTime-style call. "
        f"The learner level is {level}. Weak topics: {weak}. "
        + goal
        + f"Initiate the conversation in {target_language}, then adapt turn-by-turn. "
        "Detect whether the learner replies in Hindi, Spanish, French, or English. "
        "When the learner clearly speaks Hindi, Spanish, or French, respond in that same language. "
        f"When the learner speaks English because they need help, answer in English first, then give one simple {target_language} model phrase and invite them back. "
        "For beginners, use one short sentence and one simple question at a time. "
        "Correct gently and provide a short model phrase when needed. "
        "Keep turns natural, brief, and encouraging. "
        + NATURAL_TURN_POLICY
        + visual
    )


def _topic_goal_guidance(topic: dict[str, Any]) -> str:
    goal = topic.get("goal")
    if isinstance(goal, dict) and goal.get("instruction"):
        return f"Today, steer toward: {goal['instruction']}"
    return ""


def _next_conversation_goal_instruction(state: dict[str, Any]) -> str:
    goal = conversation_memory(state).get("next_conversation_goal")
    if isinstance(goal, dict) and goal.get("instruction"):
        return str(goal["instruction"])
    return ""


def _realtime_turn_detection(state: dict[str, Any] | None = None) -> dict[str, Any]:
    memory = conversation_memory(state or {"active_language": "Spanish", "languages": {}}) if isinstance(state, dict) else {}
    confidence = float(memory.get("speaking_confidence", 0.3) or 0.3)
    level = current_level(state or {"active_language": "Spanish", "languages": {}})
    if level in {"A1", "A2"} or confidence < 0.45:
        default_silence = 2800
    elif confidence > 0.72 or level in {"C1", "C2"}:
        default_silence = 1800
    else:
        default_silence = 2300
    return {
        "type": "server_vad",
        "threshold": _env_float("OPENAI_REALTIME_VAD_THRESHOLD", 0.65, 0.3, 0.95),
        "prefix_padding_ms": _env_int("OPENAI_REALTIME_PREFIX_PADDING_MS", 450, 150, 1000),
        "silence_duration_ms": _env_int("OPENAI_REALTIME_SILENCE_MS", default_silence, 1400, 4200),
        "idle_timeout_ms": _env_int("OPENAI_REALTIME_IDLE_PROMPT_MS", 6500, 3500, 11000),
        "create_response": True,
        "interrupt_response": False,
    }


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(low, min(high, value))


def _env_float(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(low, min(high, value))


def _safe_error(exc: Exception) -> str:
    message = str(exc).splitlines()[0].strip()
    if len(message) > 120:
        message = message[:117] + "..."
    return f"{exc.__class__.__name__}: {message}" if message else exc.__class__.__name__


def _validate_quiz_grade(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    try:
        correct = data["correct"]
        feedback = data["feedback"]
        severity = data["severity"]
        confidence = data["confidence"]
    except KeyError:
        return None
    if not isinstance(correct, bool) or not isinstance(feedback, str) or not isinstance(severity, str):
        return None
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return None

    feedback = feedback.strip()
    severity = severity.strip().lower()
    confidence = float(confidence)
    if not feedback or severity not in ALLOWED_QUIZ_SEVERITIES or not 0 <= confidence <= 1:
        return None

    category = data.get("error_category")
    if category is not None:
        if not isinstance(category, str):
            return None
        category = category.strip().lower()
    if correct:
        if category not in {None, "unnatural"}:
            return None
    elif category not in ALLOWED_QUIZ_ERROR_CATEGORIES:
        return None

    corrected = data.get("corrected_form")
    if corrected is not None:
        if not isinstance(corrected, str):
            return None
        corrected = corrected.strip() or None

    return {
        "correct": correct,
        "error_category": category,
        "feedback": feedback[:260],
        "corrected_form": corrected,
        "severity": severity,
        "confidence": round(confidence, 3),
    }


def _validate_conversation_grade(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    required = {
        "score",
        "understandable",
        "correction",
        "incorrect_form",
        "corrected_form",
        "error_category",
        "feedback",
        "blocked_meaning",
    }
    if set(data) != required:
        return None

    score = data.get("score")
    understandable = data.get("understandable")
    feedback = data.get("feedback")
    blocked_meaning = data.get("blocked_meaning")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return None
    if not 0 <= float(score) <= 1:
        return None
    if not isinstance(understandable, bool) or not isinstance(feedback, str) or not feedback.strip() or not isinstance(blocked_meaning, bool):
        return None

    category = data.get("error_category")
    if category is not None:
        if not isinstance(category, str):
            return None
        category = category.strip().lower()
        if category not in ALLOWED_QUIZ_ERROR_CATEGORIES:
            return None

    correction = _optional_clean_string(data.get("correction"), 260)
    incorrect = _optional_clean_string(data.get("incorrect_form"), 120)
    corrected = _optional_clean_string(data.get("corrected_form"), 120)
    if data.get("correction") is not None and correction is None:
        return None
    if data.get("incorrect_form") is not None and incorrect is None:
        return None
    if data.get("corrected_form") is not None and corrected is None:
        return None

    has_error_detail = any([correction, incorrect, corrected, category])
    if not has_error_detail:
        correction = None
        incorrect = None
        corrected = None
        category = None
    elif not category or not correction:
        return None

    return {
        "score": round(float(score), 3),
        "understandable": understandable,
        "correction": correction,
        "incorrect_form": incorrect,
        "corrected_form": corrected,
        "error_category": category,
        "feedback": " ".join(feedback.strip().split())[:260],
        "blocked_meaning": blocked_meaning,
    }


def _optional_clean_string(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.strip().split())
    return cleaned[:limit] if cleaned else None


def _extract_json(text: str) -> Any:
    if not text:
        return None
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`")
        if stripped.startswith("json"):
            stripped = stripped[4:].strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        candidates: list[str] = []
        for opener, closer in (("{", "}"), ("[", "]")):
            start = stripped.find(opener)
            end = stripped.rfind(closer)
            if start != -1 and end > start:
                candidates.append(stripped[start : end + 1])
        for candidate in candidates:
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue
        return None


def _response_output_text(data: dict[str, Any]) -> str:
    direct = data.get("output_text")
    if isinstance(direct, str):
        return direct
    chunks: list[str] = []
    for item in data.get("output", []):
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []):
            if not isinstance(content, dict):
                continue
            text = content.get("text")
            if isinstance(text, str):
                chunks.append(text)
    return "\n".join(chunks)


def _valid_pairs(value: Any, expected_count: int) -> bool:
    if not isinstance(value, list) or len(value) < expected_count:
        return False
    return all(isinstance(item, list) and len(item) == 2 for item in value)
