"""The ONLY place that talks to LLM providers.

Swap providers by changing LLM_PROVIDER in .env (gemini | openai | anthropic).
To add a provider, write one _call_<name> function and add it to PROVIDERS.
Keys come from LLM_API_KEY and are sent in headers, never in URLs or logs.
"""
from __future__ import annotations

import base64
import json
import os
import re
from typing import Callable, Sequence

import requests
from dotenv import load_dotenv

load_dotenv()

TIMEOUT_S = 60
DEFAULT_MODELS = {
    "gemini": "gemini-3.5-flash-lite",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-5-5",
}


class LLMError(RuntimeError):
    """Any failure talking to the model. Its message is safe to show in the UI."""


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _check(resp: requests.Response, provider: str) -> dict:
    if resp.status_code >= 400:
        raise LLMError(f"{provider} API returned HTTP {resp.status_code}: {resp.text[:300]}")
    try:
        return resp.json()
    except ValueError as exc:
        raise LLMError(f"{provider} API returned a non-JSON response") from exc


def _call_gemini(prompt, images, audio, json_output, key, model) -> str:
    parts: list[dict] = [{"text": prompt}]
    for mime, data in images:
        parts.append({"inline_data": {"mime_type": mime, "data": _b64(data)}})
    if audio is not None:
        parts.append({"inline_data": {"mime_type": "audio/wav", "data": _b64(audio)}})
    body: dict = {"contents": [{"parts": parts}]}
    if json_output:
        body["generationConfig"] = {"responseMimeType": "application/json"}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    resp = requests.post(url, headers={"x-goog-api-key": key}, json=body, timeout=TIMEOUT_S)
    data = _check(resp, "gemini")
    try:
        return data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("gemini returned no text (possibly blocked by safety filters)") from exc


def _call_openai(prompt, images, audio, json_output, key, model) -> str:
    content: list[dict] = [{"type": "text", "text": prompt}]
    for mime, data in images:
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{_b64(data)}"}})
    body: dict = {"model": model, "messages": [{"role": "user", "content": content}]}
    if json_output:
        body["response_format"] = {"type": "json_object"}
    resp = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"}, json=body, timeout=TIMEOUT_S,
    )
    data = _check(resp, "openai")
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("openai returned no text") from exc


def _call_anthropic(prompt, images, audio, json_output, key, model) -> str:
    content: list[dict] = []
    for mime, data in images:
        content.append({"type": "image",
                        "source": {"type": "base64", "media_type": mime, "data": _b64(data)}})
    content.append({"type": "text", "text": prompt})
    body = {"model": model, "max_tokens": 1024, "messages": [{"role": "user", "content": content}]}
    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        json=body, timeout=TIMEOUT_S,
    )
    data = _check(resp, "anthropic")
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


PROVIDERS: dict[str, Callable] = {
    "gemini": _call_gemini,
    "openai": _call_openai,
    "anthropic": _call_anthropic,
}


def complete(
    prompt: str,
    *,
    images: Sequence[tuple[str, bytes]] = (),
    audio: bytes | None = None,
    json_output: bool = True,
) -> str:
    """Send one prompt (optionally with images or WAV audio) and return the model's text."""
    provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    key = os.getenv("LLM_API_KEY", "").strip()
    if provider not in PROVIDERS:
        raise LLMError(f"Unknown LLM_PROVIDER '{provider}'. Use gemini, openai or anthropic.")
    if not key:
        raise LLMError("LLM_API_KEY is not set. Add it to .env (see .env.example).")
    if audio is not None and provider != "gemini":
        raise LLMError("Voice input is only wired for LLM_PROVIDER=gemini. Use typed answers instead.")
    model = os.getenv("LLM_MODEL", "").strip() or DEFAULT_MODELS[provider]
    try:
        return PROVIDERS[provider](prompt, list(images), audio, json_output, key, model)
    except requests.RequestException as exc:
        # Report only the exception type: its text can include the request URL.
        raise LLMError(f"Network error calling {provider}: {type(exc).__name__}") from exc


def parse_json_object(text: str) -> dict:
    """Parse a model reply that should be one JSON object (tolerates code fences)."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        obj = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if not match:
            raise LLMError("Model reply did not contain a JSON object")
        try:
            obj = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise LLMError("Model reply was not valid JSON") from exc
    if not isinstance(obj, dict):
        raise LLMError("Model reply JSON was not an object")
    return obj
