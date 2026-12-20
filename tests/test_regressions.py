"""Regressions found while reviewing the pilot branch."""
import pytest

from ai.interview import SLOTS, CONFIRM_TEMPLATES, parse_slot_value, SLOT_BY_ID
from pilot import config, engine_bridge as eb
from pilot.repo import Repo
from tests.conftest import seed_user


@pytest.mark.parametrize("text,value", [
    ("90 saavira", 90_000), ("ತೊಂಬತ್ತು ಸಾವಿರ", 90_000),
    ("ಎರಡು ಲಕ್ಷ", 200_000), ("೨೦೦೦೦", 20_000)])
def test_kannada_amounts(text, value):
    assert parse_slot_value(SLOT_BY_ID["cash_sales"], text, "kn")["value"] == value


def test_every_kannada_prompt_is_kannada():
    for text in [s.questions["kn"] for s in SLOTS] + [CONFIRM_TEMPLATES["kn"]]:
        assert any("\u0c80" <= ch <= "\u0cff" for ch in text), text


@pytest.mark.parametrize("env,expected", [
    ({}, "demo"), ({"DATABASE_URL": "sqlite:///x.db"}, "pilot"),
    ({"APP_MODE": "pilot"}, "pilot"),
    ({"APP_MODE": "demo", "DATABASE_URL": "sqlite:///x.db"}, "demo")])
def test_app_mode_default(monkeypatch, env, expected):
    for k in ("APP_MODE", "DEMO_MODE", "DATABASE_URL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert config.app_mode() == expected


def test_pilot_confirm_step_survives_engine_rebuild(pilot_env):
    _, p = seed_user(pilot_env, "merchant_a")
    with pilot_env.session() as s:
        repo = Repo(s)
        cid = repo.create_case(p, lang="en")["case_id"]
        first = eb.answer(repo, p, cid, "2 lakh")
        assert first["status"] == "confirm" and first["proposed"] == 200_000
        assert eb.next_question(repo, p, cid)["reason"] == "confirm"
        assert eb.answer(repo, p, cid, "yes")["status"] == "answered"
        ledger, _ = eb.load_ledger(repo, p, cid)
        assert ledger.latest("monthly_sales_inr").value == 200_000


@pytest.mark.parametrize("text,value", [
    ("2 லட்சம் ரூபாய்", 200000), ("இரண்டு லட்சம்", 200000), ("தொண்ணூறு ஆயிரம்", 90000)])
def test_tamil_amounts_keep_their_scale(text, value):
    assert parse_slot_value(SLOT_BY_ID["cash_sales"], text, "ta")["value"] == value


def test_speech_needs_consent(monkeypatch):
    from ai import llm, tts
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "not-a-real-key")
    monkeypatch.delenv("DEMO_MODE", raising=False)
    with pytest.raises(llm.ConsentRequired):
        tts.speak("hello", None)


def test_sarvam_needs_consent(monkeypatch):
    from ai import llm, sarvam
    monkeypatch.setenv("SARVAM_API_KEY", "not-a-real-key")
    with pytest.raises(llm.ConsentRequired):
        sarvam.transcribe(b"", "kn", None)
