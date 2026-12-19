"""The ONLY place that talks to LLM providers.

Swap providers by changing LLM_PROVIDER in .env (gemini | openai | anthropic | mock).
To add a provider, write one _call_<name> function and add it to PROVIDERS.
Keys come from LLM_API_KEY and are sent in headers, never in URLs or logs.
Provider error messages never include response bodies (they can echo prompts/keys).

Demo / offline mode: set DEMO_MODE=1, use LLM_PROVIDER=mock, or simply leave
LLM_API_KEY empty — `complete()` then routes to MockProvider, which returns
recorded responses keyed by the `task` hint (see demo_data/recorded/).
"""
from __future__ import annotations

import base64
import json
import os
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence, Type

import requests
from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

load_dotenv()

TIMEOUT_S = 60
DEFAULT_MODELS = {
    "gemini": "gemini-3.5-flash-lite",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-5-5",
}
DEFAULT_MAX_TOKENS = 4096
MAX_RETRIES = 2            # extra attempts after the first, on retryable errors
BACKOFF_BASE_S = 0.5
RECORDED_DIR = Path(__file__).resolve().parent.parent / "demo_data" / "recorded"


class LLMError(RuntimeError):
    """Any failure talking to the model. Its message is safe to show in the UI."""

    def __init__(self, message: str, *, status: Optional[int] = None,
                 retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


@dataclass
class ProcessingContext:
    """Proof that external AI processing is allowed for this call.

    Required for every call that would reach a real (non-mock) provider:
    ai_processing consent AND AI_PROVIDER_ENABLED must both be true.
    MockProvider makes no external call and is exempt (demo/tests).
    """
    ai_processing_consent: bool
    provider_enabled: bool
    user_id: str = ""
    case_id: str = ""


class ConsentRequired(LLMError):
    """Raised before any network I/O when consent/provider gate fails."""


def demo_mode() -> bool:
    return os.getenv("DEMO_MODE", "").strip().lower() in {"1", "true", "yes"}


def provider_name() -> str:
    return os.getenv("LLM_PROVIDER", "gemini").strip().lower()


def api_key() -> str:
    return os.getenv("LLM_API_KEY", "").strip()


def max_tokens_default() -> int:
    try:
        return int(os.getenv("LLM_MAX_TOKENS", "") or DEFAULT_MAX_TOKENS)
    except ValueError:
        return DEFAULT_MAX_TOKENS


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _check(resp: requests.Response, provider: str) -> dict:
    """Validate an HTTP response. The body is NEVER included in the error —
    provider error bodies can echo request content."""
    if resp.status_code >= 400:
        retryable = resp.status_code == 429 or resp.status_code >= 500
        raise LLMError(f"{provider} API returned HTTP {resp.status_code}",
                       status=resp.status_code, retryable=retryable)
    try:
        return resp.json()
    except ValueError as exc:
        raise LLMError(f"{provider} API returned a non-JSON response") from exc


def _call_gemini(prompt, images, audio, json_output, key, model,
                 task=None, max_tokens=None) -> str:
    parts: list[dict] = [{"text": prompt}]
    for mime, data in images:
        parts.append({"inline_data": {"mime_type": mime, "data": _b64(data)}})
    if audio is not None:
        parts.append({"inline_data": {"mime_type": "audio/wav", "data": _b64(audio)}})
    body: dict = {"contents": [{"parts": parts}]}
    gen_config: dict = {}
    if json_output:
        gen_config["responseMimeType"] = "application/json"
    if max_tokens:
        gen_config["maxOutputTokens"] = max_tokens
    if gen_config:
        body["generationConfig"] = gen_config
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    resp = requests.post(url, headers={"x-goog-api-key": key}, json=body, timeout=TIMEOUT_S)
    data = _check(resp, "gemini")
    try:
        # Concatenate ALL text parts — models may split output across parts.
        texts = [p.get("text", "") for p in
                 data["candidates"][0]["content"]["parts"] if isinstance(p, dict)]
        return "".join(t for t in texts if t)
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("gemini returned no text (possibly blocked by safety filters)") from exc


def _call_openai(prompt, images, audio, json_output, key, model,
                 task=None, max_tokens=None) -> str:
    if audio is not None:
        raise LLMError("OpenAI provider does not accept raw WAV audio here; use typed answers.")
    content: list[dict] = [{"type": "text", "text": prompt}]
    for mime, data in images:
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{_b64(data)}"}})
    body: dict = {"model": model, "messages": [{"role": "user", "content": content}]}
    if json_output:
        body["response_format"] = {"type": "json_object"}
    if max_tokens:
        body["max_tokens"] = max_tokens
    resp = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"}, json=body, timeout=TIMEOUT_S,
    )
    data = _check(resp, "openai")
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("openai returned no text") from exc


def _call_anthropic(prompt, images, audio, json_output, key, model,
                    task=None, max_tokens=None) -> str:
    if audio is not None:
        raise LLMError("Anthropic provider does not accept raw WAV audio here; use typed answers.")
    content: list[dict] = []
    for mime, data in images:
        content.append({"type": "image",
                        "source": {"type": "base64", "media_type": mime, "data": _b64(data)}})
    content.append({"type": "text", "text": prompt})
    body = {"model": model, "max_tokens": max_tokens or max_tokens_default(),
            "messages": [{"role": "user", "content": content}]}
    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        json=body, timeout=TIMEOUT_S,
    )
    data = _check(resp, "anthropic")
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


class MockProvider:
    """Offline provider for tests and DEMO_MODE.

    Responses are recorded JSON/text files in demo_data/recorded/<task>.json,
    each shaped {"responses": [text, ...]} (a queue; the last entry repeats).
    `task` selects the recording; prompts are ignored.
    """

    name = "mock"

    def __init__(self, recordings: Optional[dict[str, list[str]]] = None,
                 directory: Optional[Path] = None):
        self._recordings: dict[str, list[str]] = dict(recordings or {})
        self._dir = Path(directory) if directory else RECORDED_DIR
        self._cursor: dict[str, int] = {}
        self.calls: list[dict] = []

    def _load(self, task: str) -> list[str]:
        if task in self._recordings:
            return self._recordings[task]
        path = self._dir / f"{task}.json"
        if path.exists():
            data = json.loads(path.read_text())
            responses = data.get("responses", data if isinstance(data, list) else [data])
            self._recordings[task] = [str(r) for r in responses]
            return self._recordings[task]
        return []

    def __call__(self, prompt, images, audio, json_output, key, model,
                 task=None, max_tokens=None) -> str:
        self.calls.append({"task": task, "prompt": prompt[:200],
                           "n_images": len(images), "has_audio": audio is not None})
        t = task or "default"
        responses = self._load(t)
        if not responses:
            raise LLMError(f"mock provider has no recorded response for task '{t}'")
        i = self._cursor.get(t, 0)
        self._cursor[t] = i + 1
        return responses[min(i, len(responses) - 1)]


def load_mock_provider(directory: Optional[Path] = None) -> MockProvider:
    return MockProvider(directory=directory)


PROVIDERS: dict[str, Callable] = {
    "gemini": _call_gemini,
    "openai": _call_openai,
    "anthropic": _call_anthropic,
    "mock": MockProvider(),
}


def _resolve() -> tuple[str, str, str]:
    """Return (provider_name, api_key, model). Mock is used when DEMO_MODE=1,
    when LLM_PROVIDER=mock, or when no API key is configured."""
    name = provider_name()
    key = api_key()
    if name not in PROVIDERS:
        raise LLMError(f"Unknown LLM_PROVIDER '{name}'. Use gemini, openai, anthropic or mock.")
    if name == "mock" or demo_mode() or not key:
        return "mock", "", os.getenv("LLM_MODEL", "").strip() or "mock-1"
    model = os.getenv("LLM_MODEL", "").strip() or DEFAULT_MODELS[name]
    return name, key, model


def complete(
    prompt: str,
    *,
    images: Sequence[tuple[str, bytes]] = (),
    audio: bytes | None = None,
    json_output: bool = True,
    task: Optional[str] = None,
    max_tokens: Optional[int] = None,
    ctx: Optional[ProcessingContext] = None,
) -> str:
    """Send one prompt (optionally with images or WAV audio) and return the model's text.

    Retries with exponential backoff on HTTP 429/5xx, timeouts and network
    errors only. `task` is an optional routing hint used by MockProvider.
    `ctx` is REQUIRED for real providers: it must prove ai_processing
    consent and AI_PROVIDER_ENABLED, or ConsentRequired is raised before
    any network I/O. MockProvider (demo/tests, no external call) is exempt.
    """
    name, key, model = _resolve()
    if name != "mock":
        if ctx is None or not ctx.ai_processing_consent \
                or not ctx.provider_enabled:
            raise ConsentRequired(
                "External AI processing requires recorded ai_processing "
                "consent and AI_PROVIDER_ENABLED.")
    if audio is not None and name != "gemini" and name != "mock":
        raise LLMError("Voice input is only wired for LLM_PROVIDER=gemini. Use typed answers instead.")
    fn = PROVIDERS[name]
    attempts = 1 + (0 if name == "mock" else MAX_RETRIES)
    last_exc: Optional[Exception] = None
    for attempt in range(attempts):
        try:
            return fn(prompt, list(images), audio, json_output, key, model,
                      task=task, max_tokens=max_tokens)
        except LLMError as exc:
            last_exc = exc
            if not exc.retryable or attempt == attempts - 1:
                raise
        except requests.RequestException as exc:
            # Report only the exception type: its text can include the request URL.
            last_exc = LLMError(f"Network error calling {name}: {type(exc).__name__}",
                                retryable=True)
            if attempt == attempts - 1:
                raise last_exc from exc
        if attempt < attempts - 1:
            time.sleep(BACKOFF_BASE_S * (2 ** attempt) + random.uniform(0, 0.1))
    assert last_exc is not None
    raise last_exc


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


def parse_json_model(text: str, model: Type[BaseModel]) -> BaseModel:
    """Parse model text and validate it against a Pydantic schema.
    LLM output is untrusted: validation failure raises LLMError, never partial data."""
    obj = parse_json_object(text)
    try:
        return model.model_validate(obj)
    except ValidationError as exc:
        # Surface field names only — never echo raw model output into errors.
        fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
        raise LLMError(f"Model reply failed schema validation at: {', '.join(fields)}") from exc


def complete_json(prompt: str, schema: Type[BaseModel], **kwargs: Any) -> BaseModel:
    """complete() + schema validation in one call."""
    text = complete(prompt, json_output=True, **kwargs)
    return parse_json_model(text, schema)


def processing_context(*, ai_processing_consent: bool,
                       provider_enabled: bool,
                       user_id: str = "", case_id: str = ""
                       ) -> ProcessingContext:
    """Convenience constructor for call sites."""
    return ProcessingContext(ai_processing_consent=ai_processing_consent,
                             provider_enabled=provider_enabled,
                             user_id=user_id, case_id=case_id)
