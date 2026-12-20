"""Sarvam speech for Indian languages. Used when SARVAM_API_KEY is set."""
from __future__ import annotations

import base64
import os

import requests

from ai import llm

BASE = "https://api.sarvam.ai"
CODES = {"en": "en-IN", "hi": "hi-IN", "kn": "kn-IN", "ta": "ta-IN"}


def enabled() -> bool:
    return bool(os.getenv("SARVAM_API_KEY", "").strip()) and not llm.demo_mode()


def _post(path: str, ctx, **kwargs) -> dict:
    if ctx is None or not ctx.ai_processing_consent or not ctx.provider_enabled:
        raise llm.ConsentRequired("Turn on voice before sending audio or text.")
    try:
        resp = requests.post(f"{BASE}/{path}", timeout=30, headers={
            "api-subscription-key": os.getenv("SARVAM_API_KEY", "").strip()}, **kwargs)
        if resp.status_code >= 400:          # never echo the body
            raise llm.LLMError(f"Sarvam returned HTTP {resp.status_code}")
        return resp.json()
    except requests.RequestException as exc:
        raise llm.LLMError(f"Network error: {type(exc).__name__}") from exc
    except ValueError as exc:
        raise llm.LLMError("Sarvam returned an unreadable reply") from exc


def speak(text: str, lang: str, ctx) -> bytes:
    out = _post("text-to-speech", ctx, json={
        "text": text, "language_code": CODES[lang], "model": "bulbul:v3"})
    try:
        return base64.b64decode(out["audios"][0])
    except (KeyError, IndexError, ValueError) as exc:
        raise llm.LLMError("Sarvam returned no audio") from exc


def transcribe(audio: bytes, lang: str, ctx) -> str:
    out = _post("speech-to-text", ctx,
                files={"file": ("answer.wav", audio, "audio/wav")},
                data={"model": "saaras:v4", "language_code": CODES[lang]})
    text = str(out.get("transcript") or "").strip()
    if not text:
        raise llm.LLMError("No speech was heard in the recording.")
    return text
