"""Pilot screens, driven headlessly: every step must survive st.rerun()."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from pilot import models
from pilot.identity import Identity
from pilot.repo import Repo
from tests.conftest import bootstrap_org_admin, make_identity

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def _click(at, label):
    next(b for b in at.button if b.label == label).click()
    at.run()
    assert not at.exception, at.exception
    return at


def test_merchant_submits_and_lender_decides(tmp_path, monkeypatch, pilot_env):
    url = str(pilot_env.db.engine().url)
    for k, v in {"APP_MODE": "pilot", "ENV": "local", "AUTH_MODE": "dev_fake",
                 "DATABASE_URL": url, "PILOT_FILE_DIR": str(tmp_path / "f")}.items():
        monkeypatch.setenv(k, v)
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.text_input[0].set_value("Test Kirana")
    for step in ("Save profile", "Agree to pilot terms", "Consent to AI processing", "New case"):
        _click(at, step)
    at.text_input[0].set_value("2 lakh")
    _click(at, "Send")
    _click(at, "Yes, that's right")
    with pilot_env.session() as s:
        facts = s.execute(models.case_facts.select()).mappings().all()
    assert len(facts) == 1 and "200000" in facts[0]["fact_json"]

    # an organisation with one lender who may see all of its cases
    with pilot_env.session() as s:
        repo = Repo(s)
        admin = repo.get_principal(repo.upsert_user(
            Identity(issuer="t", subject="adm", email="a@example.test",
                     email_verified=True, name="Admin"), "platform_admin")["user_id"])
        org = repo.create_organisation(admin, "Test Bank", "lender")
        lender = repo.upsert_user(make_identity("lender_x"), "lender")
        oa = bootstrap_org_admin(repo, admin, org["organisation_id"],
                                 tag="uia")
        repo.add_membership(oa, org["organisation_id"], lender["user_id"],
                            "lender", org_wide=True)
    at.run()
    _click(at, "Submit case for review")
    at.session_state["dev_fake_picker"] = "lender_x"
    del at.session_state["pilot_case_id"]
    at.run()
    assert not at.exception, at.exception
    _click(at, "Record decision")
    with pilot_env.session() as s:
        assert len(s.execute(models.decisions.select()).all()) == 1
        assert len(s.execute(models.memo_versions.select()).all()) == 1
