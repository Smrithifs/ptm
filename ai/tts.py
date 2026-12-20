"""Read a question aloud with Gemini speech, for languages the device can't speak.

Only the question text is sent, behind the same consent gate as other calls.
"""
from __future__ import annotations

import base64
import hashlib
import io
import os
import wave
from pathlib import Path

import requests

from ai import llm, sarvam

DEFAULT_MODEL = "gemini-3.8-flash-lite-tts"
CACHE = Path(__file__).resolve().parent.parent / ".speech_cache"   # git-ignored


def speak(text: str, ctx: llm.ProcessingContext | None, lang: str = "en") -> bytes:
    """WAV audio of `text`; the model picks the language from the script.
    Each sentence is fetched once, then played from disk."""
    saved = CACHE / f"{hashlib.sha256(text.encode()).hexdigest()[:20]}.wav"
    if saved.exists():
        return saved.read_bytes()
    if sarvam.enabled():
        return _keep(saved, sarvam.speak(text, lang, ctx))
    if llm.demo_mode() or llm.provider_name() != "gemini" or not llm.api_key():
        raise llm.LLMError("Spoken questions need a Gemini key.")
    if ctx is None or not ctx.ai_processing_consent or not ctx.provider_enabled:
        raise llm.ConsentRequired("Turn on voice to hear this through the AI provider.")
    model = os.getenv("TTS_MODEL", "").strip() or DEFAULT_MODEL
    body = {"contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}}}}
    try:
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": llm.api_key()}, json=body, timeout=20)
        if resp.status_code >= 400:
            raise llm.LLMError("Gemini speech limit reached. Add a Sarvam key, or try again later."
                               if resp.status_code == 429 else
                               f"Speech service returned HTTP {resp.status_code}")
        part = resp.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
        data = base64.b64decode(part["data"])
    except requests.RequestException as exc:
        raise llm.LLMError(f"Network error: {type(exc).__name__}") from exc
    except (KeyError, IndexError, ValueError) as exc:
        raise llm.LLMError("Speech service returned no audio") from exc
    if data[:4] != b"RIFF":
        data = _wav(data)
    return _keep(saved, data)


def _keep(saved: Path, data: bytes) -> bytes:
    CACHE.mkdir(exist_ok=True)
    saved.write_bytes(data)
    return data


def _wav(data: bytes) -> bytes:
    out = io.BytesIO()                      # raw 16-bit mono PCM
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(data)
    return out.getvalue()
