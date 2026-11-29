"""Sarvam AI clients: speech-to-text, text-to-speech and a question classifier.

The language model is used ONLY to map a spoken question to one of the patient's own
medicines and a question type. It never writes text that is spoken or shown; every
answer is assembled from stored prescription fields and confirmed notes (assistant.py).
"""

import base64
import json
import os

import httpx

from .keys import key as env_key


class SarvamError(Exception):
    """Any failure talking to Sarvam. Messages never contain the API key."""


def _env(name: str, default: str) -> str:
    return os.getenv(name) or default  # Compose passes unset variables as ""


def enabled() -> bool:
    return bool(env_key("SARVAM_API_KEY"))


def _client() -> httpx.Client:
    return httpx.Client(
        base_url=_env("SARVAM_BASE_URL", "https://api.sarvam.ai"), timeout=30
    )


def _key() -> str:
    key = env_key("SARVAM_API_KEY")
    if not key:
        raise SarvamError("SARVAM_API_KEY is not set")
    return key


def _reason(response: httpx.Response) -> str:
    """Sarvam's own error message, so failures are diagnosable. Never includes the key."""
    try:
        message = str(response.json()["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return ""
    return ": " + message.replace(os.getenv("SARVAM_API_KEY") or "\0", "<key>")[:200]


def _send(method: str, path: str, **kwargs) -> dict:
    try:
        with _client() as client:
            response = client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise SarvamError(f"Sarvam request failed: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise SarvamError(f"Sarvam returned HTTP {response.status_code}{_reason(response)}")
    try:
        return response.json()
    except ValueError as exc:
        raise SarvamError("Sarvam returned a non-JSON response") from exc


def transcribe(audio: bytes, filename: str, content_type: str) -> tuple[str, str | None]:
    """Speech to text: (transcript, detected language code). Auto-detected unless
    SARVAM_STT_LANGUAGE is set."""
    body = _send(
        "POST",
        "/speech-to-text",
        headers={"api-subscription-key": _key()},
        # Sarvam rejects "audio/webm;codecs=opus"; it accepts the bare type.
        files={"file": (filename, audio, content_type.split(";")[0].strip() or "application/octet-stream")},
        data={
            "model": _env("SARVAM_STT_MODEL", "saaras:v4"),
            "mode": "transcribe",
            "language_code": _env("SARVAM_STT_LANGUAGE", "unknown"),
        },
    )
    transcript = body.get("transcript")
    if not isinstance(transcript, str):
        raise SarvamError("Sarvam returned no transcript")
    language = body.get("language_code")
    return transcript.strip(), language if isinstance(language, str) else None


def synthesize(text: str, language: str = "hi-IN") -> bytes:
    """Text to speech. Returns WAV bytes."""
    body = _send(
        "POST",
        "/text-to-speech",
        headers={"api-subscription-key": _key()},
        json={
            "text": text,
            "language_code": language,
            "model": _env("SARVAM_TTS_MODEL", "bulbul:v3"),
            "speaker": _env("SARVAM_TTS_SPEAKER", "shubh"),
            "output_audio_codec": "wav",
            "speech_sample_rate": 22050,
        },
    )
    audios = body.get("audios")
    # One WAV per request (our text is capped at 500 characters). Several WAV files
    # cannot be joined by concatenation, so refuse rather than return broken audio.
    if not isinstance(audios, list) or len(audios) != 1:
        raise SarvamError("Sarvam returned unexpected audio")
    try:
        return base64.b64decode(audios[0], validate=True)
    except ValueError as exc:
        raise SarvamError("Sarvam returned invalid audio") from exc


def translate(text: str, target: str) -> str:
    """English to a supported language. sarvam-translate keeps protected tokens intact."""
    body = _send(
        "POST",
        "/translate",
        headers={"api-subscription-key": _key()},
        json={
            "input": text,
            "source_language_code": "en-IN",
            "target_language_code": f"{target}-IN",
            "model": _env("SARVAM_TRANSLATE_MODEL", "sarvam-translate:v1"),
            "mode": "formal",
            "numerals_format": "international",
        },
    )
    translated = body.get("translated_text")
    if not isinstance(translated, str) or not translated.strip():
        raise SarvamError("Sarvam returned no translation")
    return translated


def identify_language(text: str) -> str | None:
    body = _send(
        "POST", "/text-lid", headers={"api-subscription-key": _key()}, json={"input": text[:1000]}
    )
    code = body.get("language_code")
    return code if isinstance(code, str) else None


def classify(system: str, user: str, schema: dict) -> dict:
    """One structured-output call. The caller must validate the result."""
    key = _key()
    body = _send(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}", "api-subscription-key": key},
        json={
            "model": _env("SARVAM_LLM_MODEL", "sarvam-105b-conversations"),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "max_tokens": 400,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "question_map", "schema": schema, "strict": True},
            },
        },
    )
    try:
        content = body["choices"][0]["message"]["content"]
        result = json.loads(content)
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise SarvamError("Sarvam returned an unreadable classification") from exc
    if not isinstance(result, dict):
        raise SarvamError("Sarvam returned an unreadable classification")
    return result
