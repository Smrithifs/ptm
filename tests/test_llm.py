"""Tests for ai.llm: mock provider, retries, JSON validation, error hygiene."""
import json
import os

import pytest
import requests

import ai.llm as llm
from ai.llm import (LLMError, MockProvider, ProcessingContext, complete,
                    parse_json_model, parse_json_object)


def _ctx():
    # pilot consent gate: these tests exercise retry logic, so they
    # present a valid ProcessingContext (consent + provider enabled).
    return ProcessingContext(ai_processing_consent=True,
                             provider_enabled=True)
from pydantic import BaseModel


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ("LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL", "DEMO_MODE", "LLM_MAX_TOKENS"):
        monkeypatch.delenv(var, raising=False)


def test_no_key_routes_to_mock():
    # no LLM_API_KEY -> mock provider; with no recording it must fail cleanly
    with pytest.raises(LLMError, match="no recorded response"):
        complete("hi", task="nonexistent_task")


def test_demo_mode_env_routes_to_mock(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("LLM_API_KEY", "should-be-ignored")
    mock = MockProvider({"t": ["ok"]})
    monkeypatch.setattr(llm, "PROVIDERS", {**llm.PROVIDERS, "mock": mock})
    assert complete("x", task="t") == "ok"


def test_mock_provider_queue_and_repeat():
    mock = MockProvider({"doc": ["first", "second"]})
    args = ("p", [], None, True, "", "m")
    kw = {"task": "doc"}
    assert mock(*args, **kw) == "first"
    assert mock(*args, **kw) == "second"
    assert mock(*args, **kw) == "second"  # last repeats


def test_mock_provider_loads_recorded_files(tmp_path):
    (tmp_path / "invoice.json").write_text(json.dumps({"responses": ["{\"a\": 1}"]}))
    mock = MockProvider(directory=tmp_path)
    assert mock("p", [], None, True, "", "m", task="invoice") == '{"a": 1}'


def test_parse_json_object_fences_and_junk():
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('prefix {"a": 2} suffix') == {"a": 2}
    with pytest.raises(LLMError):
        parse_json_object("no json here")
    with pytest.raises(LLMError):
        parse_json_object("[1,2,3]")


def test_parse_json_model_validates_schema():
    class S(BaseModel):
        total: int

    assert parse_json_model('{"total": 5}', S).total == 5
    with pytest.raises(LLMError, match="schema validation"):
        parse_json_model('{"total": "abc"}', S)
    with pytest.raises(LLMError):
        parse_json_model('{"wrong": 1}', S)


class _FakeResp:
    def __init__(self, status, body="{}"):
        self.status_code = status
        self.text = body
        self._body = body

    def json(self):
        return json.loads(self._body)


def test_error_has_no_body_leakage():
    resp = _FakeResp(400, body='{"error": "key sk-secret-123 rejected"}')
    with pytest.raises(LLMError) as ei:
        llm._check(resp, "gemini")
    assert "sk-secret" not in str(ei.value)
    assert "HTTP 400" in str(ei.value)
    assert ei.value.retryable is False


def test_429_is_retryable_5xx_too():
    for code, retryable in ((429, True), (500, True), (503, True), (404, False), (400, False)):
        with pytest.raises(LLMError) as ei:
            llm._check(_FakeResp(code), "openai")
        assert ei.value.retryable is retryable
        assert ei.value.status == code


def test_retries_on_retryable_then_succeeds(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    calls = {"n": 0}

    def flaky(prompt, images, audio, json_output, key, model, task=None, max_tokens=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise LLMError("HTTP 429", status=429, retryable=True)
        return "done"

    monkeypatch.setitem(llm.PROVIDERS, "gemini", flaky)
    assert complete("p", ctx=_ctx()) == "done"
    assert calls["n"] == 3


def test_no_retry_on_non_retryable(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    calls = {"n": 0}

    def bad(prompt, images, audio, json_output, key, model, task=None, max_tokens=None):
        calls["n"] += 1
        raise LLMError("HTTP 400", status=400, retryable=False)

    monkeypatch.setitem(llm.PROVIDERS, "gemini", bad)
    with pytest.raises(LLMError):
        complete("p", ctx=_ctx())
    assert calls["n"] == 1


def test_network_error_retried_and_wrapped(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)

    def neterr(prompt, images, audio, json_output, key, model, task=None, max_tokens=None):
        raise requests.ConnectionError("https://api.example.com/?key=secret")

    monkeypatch.setitem(llm.PROVIDERS, "gemini", neterr)
    with pytest.raises(LLMError) as ei:
        complete("p", ctx=_ctx())
    assert "secret" not in str(ei.value)
    assert "ConnectionError" in str(ei.value)


def test_anthropic_max_tokens_configurable(monkeypatch):
    captured = {}

    class R:
        status_code = 200
        text = "{}"

        def json(self):
            return {"content": [{"type": "text", "text": "hi"}]}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["body"] = json
        return R()

    monkeypatch.setattr(llm.requests, "post", fake_post)
    llm._call_anthropic("p", [], None, False, "k", "claude-x", max_tokens=777)
    assert captured["body"]["max_tokens"] == 777
    monkeypatch.setenv("LLM_MAX_TOKENS", "123")
    llm._call_anthropic("p", [], None, False, "k", "claude-x")
    assert captured["body"]["max_tokens"] == 123
