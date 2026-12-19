"""Headless UI walkthrough of demo mode (offline, temp database)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from ui import demo_case
from ui.theme import inr

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_case, "DB_PATH", str(tmp_path / "ui.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    return AppTest.from_file(APP, default_timeout=60).run()


def _click(at, label):
    next(b for b in at.button if b.label == label).click()
    at.run()
    assert not at.exception, at.exception
    return at


def _html(at):
    return " ".join(h.proto.body for h in at.get("html"))


def test_inr_uses_indian_grouping():
    assert [inr(x) for x in (0, 999, 200000, 12345678, -4500)] == \
        ["₹0", "₹999", "₹2,00,000", "₹1,23,45,678", "−₹4,500"]


def test_spoken_style_amount_is_confirmed_then_saved(app):
    assert not app.exception
    app.text_input[0].set_value("2 lakh")
    _click(app, "Save answer")
    assert "₹2,00,000" in _html(app)
    _click(app, "ಹೌದು, ಸರಿ")
    assert "says ₹2,00,000 a month" in _html(app)


def test_full_demo_merchant_to_lender_decision(app):
    _click(app, "Fill sample answers")
    for doc in ("Sample supplier invoice", "Sample khata page"):
        _click(app, doc)
        _click(app, "These are right, add them")
    assert "Evidence supports ₹1,55,972" in _html(app)
    app.session_state["role"] = "Lender"
    app.run()
    assert not app.exception, app.exception
    body = _html(app)
    assert "Sales are higher than the evidence shows" in body
    # supplier credit is timing, not an outflow: dues within the normal
    # float no longer zero out capacity -> indicative range is shown
    assert "₹45,000 to ₹70,000" in body


def test_lender_empty_state_opens_sample_case(app):
    app.session_state["role"] = "Lender"
    app.run()
    from ai.store import CaseStore
    with CaseStore(demo_case.DB_PATH) as s:      # the merchant view opens a case
        s._conn.execute("DELETE FROM cases")
        s._conn.commit()
    app.run()
    _click(app, "Open the sample case")
    assert "Ravi Kirana Stores says ₹2,00,000" in _html(app)
