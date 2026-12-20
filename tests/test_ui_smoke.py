"""Headless UI walkthrough of demo mode (offline, temp database)."""
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from ui import auth, demo_case
from ui.theme import inr

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_case, "DB_PATH", str(tmp_path / "ui.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ADMIN_ID", "test-admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-only-password")
    at = AppTest.from_file(APP, default_timeout=60).run()
    return _click(at, "Start")


def _click(at, label):
    next(b for b in at.button if b.label == label).click()
    at.run()
    assert not at.exception, at.exception
    return at


def _field(at, label):
    return next(t for t in at.text_input if t.label == label)


def _html(at):
    return " ".join(h.proto.body for h in at.get("html"))


def _sign_up(at, sample=True, language="en"):
    _field(at, "Mobile number").set_value("9876543210")
    _click(at, "Send code")
    code = re.search(r"\*\*(\d{6})\*\*", at.info[0].value).group(1)
    _field(at, "Enter the 6-digit code").set_value(code)
    _click(at, "Verify and continue")
    _field(at, "Your name").set_value("Test Owner")
    _field(at, "Business name").set_value("Test Kirana")
    _field(at, "Aadhaar number").set_value("1234 5678 9012")
    at.checkbox[0].set_value(sample)
    at.checkbox[1].check()
    return _click(at, "Continue")


def _admin(at, password="test-only-password"):
    _field(at, "Mobile number").set_value("test-admin")
    at.run()
    _field(at, "Password").set_value(password)
    return _click(at, "Sign in")


def test_inr_uses_indian_grouping():
    assert [inr(x) for x in (0, 999, 200000, 12345678, -4500)] == \
        ["₹0", "₹999", "₹2,00,000", "₹1,23,45,678", "−₹4,500"]


def test_login_screen_does_not_show_admin(app):
    assert [b.label for b in app.button] == ["Continue with Google", "Send code"]


def test_only_last_four_aadhaar_digits_are_stored(app):
    _sign_up(app)
    assert auth.profiles()[0]["aadhaar_last4"] == "9012"
    assert "123456789012" not in Path(demo_case.DB_PATH).read_bytes().decode("latin1")


def test_merchant_without_upi_history_can_start(app):
    _sign_up(app, sample=False)
    assert "Test Kirana" in [h.value for h in app.header]


def test_merchant_journey_then_admin_sees_it(app):
    _sign_up(app)
    app.text_input[0].set_value("2 lakh")
    _click(app, "Save answer")
    _click(app, "Yes, correct")
    _click(app, "Fill sample answers")
    for doc in ("Sample supplier invoice", "Sample khata page"):
        _click(app, doc)
        _click(app, "These are right, add them")
    assert "Evidence supports ₹1,55,972" in _html(app)
    _click(app, "Sign out")
    _admin(app)
    body = _html(app)
    assert "Test Kirana" in body and "XXXX XXXX 9012" in body
    assert "Final review" in body and "Lending partners" not in body.split("Final review")[1]
    assert "Add sample case" not in [b.label for b in app.button]
    assert len(app.selectbox[0].options) == 1
    assert "Sales are higher than the evidence shows" in _html(app)


def test_wrong_admin_password_is_refused(app):
    _admin(app, "nope")
    assert app.error and "is_admin" not in app.session_state


def test_admin_can_open_sample_case(app):
    _admin(app)
    _click(app, "Open the sample case")
    assert "Ravi Kirana Stores says ₹2,00,000" in _html(app)


def test_restarting_a_case_keeps_one_entry_per_shop(app):
    _sign_up(app)
    _click(app, "Fill sample answers")
    assert "Final review" in _html(app)
    _click(app, "Start a new case")
    _click(app, "Sign out")
    _admin(app)
    assert len(app.selectbox[0].options) == 1


def test_two_approvals_one_accept(app):
    _sign_up(app)
    _click(app, "Sign out")
    _admin(app)
    for lender in ("Federal Bank", "Tata Capital"):
        next(s for s in app.selectbox if s.label == "Lender").set_value(lender)
        next(c for c in app.checkbox if c.label.startswith("This lender")).check()
        _click(app, "Record approval")
        app.run()
        assert any(lender in str(m.value) for m in app.markdown), ([w.value for w in app.warning], [i.value for i in app.info])
    _click(app, "Sign out")
    _field(app, "Mobile number").set_value("9876543210")
    _click(app, "Send code")
    _field(app, "Enter the 6-digit code").set_value(
        re.search(r"\*\*(\d{6})\*\*", app.info[0].value).group(1))
    _click(app, "Verify and continue")
    _click(app, "Accept this offer")
    from ai.store import CaseStore
    with CaseStore(demo_case.DB_PATH) as s:
        offers = s.offers(auth.profiles()[0]["merchant_id"])
    assert [o["status"] for o in offers] == ["accepted", "closed"]


def test_whatsapp_without_keys_sends_nothing():
    from ai import whatsapp
    assert whatsapp.send("9876543210", "x").startswith("Not sent")


def test_whatsapp_link_carries_the_message():
    from ai import whatsapp
    assert whatsapp.chat_link("9876543210", "a b&c") == "https://wa.me/919876543210?text=a%20b%26c"
