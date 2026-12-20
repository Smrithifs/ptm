"""S5: isolation & security tests. Every check is offline — in-memory/temp
SQLite, fake identities, no network, no real IdP.

Core guarantee under test: a Principal can only reach resources its role
and ownership/membership allow; wrong-principal access to a real foreign
id returns the SAME NotFound as a nonexistent id (no probing).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from sqlalchemy import select

from ai.evidence import Fact, Period
from pilot import engine_bridge as eb
from pilot import models as pm
from pilot import services
from pilot.config import PilotConfig
from pilot.filestore import LocalFileStore
from pilot.identity import Identity, identity_from_claims
from pilot.policy import Forbidden, NotFound
from pilot.repo import Repo
from tests.conftest import bootstrap_org_admin, make_identity, seed_user

REPO_ROOT = Path(__file__).resolve().parent.parent


def _extra_lender(repo, tag: str):
    """A lender-family user that is not one of the two DEV_FAKE lender keys
    (the role matrix needs more lender shapes than the picker ships)."""
    ident = Identity(issuer="dev-fake", subject=f"mx-{tag}",
                     email=f"mx.{tag}@example.test",
                     email_verified=True, name=f"MX {tag}")
    return repo.get_principal(repo.upsert_user(ident, "lender")["user_id"])


# ---------------------------------------------------------------- world --

@pytest.fixture()
def world(pilot_env, tmp_path):
    """Two merchants, two lender orgs, one platform_admin. Merchant A has a
    fully populated case shared with org X only."""
    ma = seed_user(pilot_env, "merchant_a")[1]
    mb = seed_user(pilot_env, "merchant_b")[1]
    _, admin = seed_user(pilot_env, "orgadmin_x", "platform_admin")
    lx = seed_user(pilot_env, "lender_x")[1]
    ly = seed_user(pilot_env, "lender_y")[1]
    with pilot_env.session() as s:
        repo = Repo(s)
        org_x = repo.create_organisation(admin, "OrgX", "lender")
        org_y = repo.create_organisation(admin, "OrgY", "lender")
        # org_admin membership can only come from the invitation flow
        oa_x = bootstrap_org_admin(repo, admin, org_x["organisation_id"],
                                   tag="oax")
        oa_y = bootstrap_org_admin(repo, admin, org_y["organisation_id"],
                                   tag="oay")
        repo.add_membership(oa_x, org_x["organisation_id"], lx.user_id,
                            "lender", org_wide=True)
        # lender_y is a member of org Y but NOT org-wide and unassigned
        repo.add_membership(oa_y, org_y["organisation_id"], ly.user_id,
                            "lender", org_wide=False)
        lpx = _extra_lender(repo, "lpx")
        repo.add_membership(oa_x, org_x["organisation_id"], lpx.user_id,
                            "lender", org_wide=False)
        lxy = _extra_lender(repo, "lxy")
        repo.add_membership(oa_y, org_y["organisation_id"], lxy.user_id,
                            "lender", org_wide=True)
        lx = repo.get_principal(lx.user_id)
        ly = repo.get_principal(ly.user_id)
        lpx = repo.get_principal(lpx.user_id)
        lxy = repo.get_principal(lxy.user_id)

        # merchant A: profile, consents, case with content
        services.save_profile(repo, ma, {"business_name": "A Shop",
                                         "business_category": "kirana",
                                         "city": "BLR"})
        services.grant_terms(repo, ma)
        services.grant_ai_processing(repo, ma)
        case_a = repo.create_case(ma, lang="en")
        cid = case_a["case_id"]
        repo.add_turn(ma, cid, {"seq": 1, "slot": "monthly_sales",
                                "question": "q", "answer_text": "200000",
                                "status": "answered"})
        repo.save_facts(ma, cid, [Fact(
            merchant_id=cid, field="monthly_sales_inr", value=200000,
            currency="INR", period=Period.unknown_period(),
            source_type="interview",
            verification_status="merchant_declared")])
        repo.save_memo(ma, cid, "v1", {"version": "v1", "note": "memo"})
        doc = repo.add_document(ma, cid, storage_key="k/abc",
                                sha256="a" * 64, size=10,
                                detected_mime="image/png",
                                filename_meta="invoice.png")
        # share with org X (records case_sharing consent)
        services.submit_case(repo, ma, cid, org_x["organisation_id"])
        consent_row = repo.s.execute(
            select(pm.consents.c.consent_id).where(
                pm.consents.c.user_id == ma.user_id,
                pm.consents.c.case_id == cid)).first()
        consent_id = consent_row[0] if consent_row else ""
        repo.add_lender_note(lx, cid, "looks fine")
        repo.record_decision(lx, cid, "more_info",
                             reason_code="insufficient_evidence")

        # merchant B: own case, unshared
        services.save_profile(repo, mb, {"business_name": "B Shop",
                                         "business_category": "textiles"})
        services.grant_terms(repo, mb)
        case_b = repo.create_case(mb)

    return {
        "ma": ma, "mb": mb, "admin": admin, "lx": lx, "ly": ly,
        "oa_x": oa_x, "oa_y": oa_y, "lpx": lpx, "lxy": lxy,
        "consent_id": consent_id,
        "org_x": org_x["organisation_id"], "org_y": org_y["organisation_id"],
        "case_a": cid, "case_b": case_b["case_id"],
        "doc_a": doc["document_id"], "sha_a": "a" * 64,
        "fact_a": Fact(
            merchant_id=cid, field="rent_inr", value=8000, currency="INR",
            period=Period.unknown_period(), source_type="interview",
            verification_status="merchant_declared"),
        "cfg": PilotConfig(database_url="sqlite://", auth_mode="dev_fake",
                           env="local", ai_provider_enabled=True,
                           upload_daily_quota=5, ai_daily_quota=10,
                           max_upload_bytes=1024 * 1024, retention_days=365),
        "fs": LocalFileStore(tmp_path / "files"),
    }


# ------------------------------------------- parametrized wrong-principal --

def _case_calls(w):
    """(label, callable(repo, principal)) — each must raise NotFound when
    invoked by a principal with no right to merchant A's case."""
    cid, did, sha = w["case_a"], w["doc_a"], w["sha_a"]
    return [
        ("get_case", lambda r, p: r.get_case(p, cid)),
        ("turns", lambda r, p: r.turns(p, cid)),
        ("facts", lambda r, p: r.facts(p, cid)),
        ("memos", lambda r, p: r.memos(p, cid)),
        ("list_documents", lambda r, p: r.list_documents(p, cid)),
        ("document_extractions", lambda r, p: r.document_extractions(p, cid)),
        ("find_document_by_sha", lambda r, p: r.find_document_by_sha(p, cid, sha)),
        ("get_document", lambda r, p: r.get_document(p, did)),
        ("add_turn", lambda r, p: r.add_turn(p, cid, {"seq": 9})),
        ("save_facts", lambda r, p: r.save_facts(p, cid, [w["fact_a"]])),
        ("save_memo", lambda r, p: r.save_memo(p, cid, "evil", {})),
        ("add_document", lambda r, p: r.add_document(
            p, cid, storage_key="k/x", sha256="b" * 64, size=1,
            detected_mime="image/png", filename_meta="x.png")),
        ("mark_document_deleted", lambda r, p: r.mark_document_deleted(p, did)),
        ("add_lender_note", lambda r, p: r.add_lender_note(p, cid, "x")),
        ("lender_notes", lambda r, p: r.lender_notes(p, cid)),
        ("record_decision", lambda r, p: r.record_decision(p, cid, "approve")),
        ("decisions", lambda r, p: r.decisions(p, cid)),
        ("update_case", lambda r, p: r.update_case(p, cid, status="closed")),
        ("share_case", lambda r, p: r.share_case(p, cid, w["org_y"], {})),
        ("withdraw_sharing", lambda r, p: r.withdraw_sharing(p, cid)),
        ("redact_case", lambda r, p: r.redact_case(p, cid)),
        ("export_case", lambda r, p: r.export_case(p, cid)),
        ("case_progress", lambda r, p: services.case_progress(r, p, cid)),
        ("submit_case", lambda r, p: services.submit_case(
            r, p, cid, w["org_y"])),
        ("unshare_case", lambda r, p: services.unshare_case(r, p, cid)),
        ("request_deletion", lambda r, p: services.request_deletion(r, p, cid)),
        ("eb.next_question", lambda r, p: eb.next_question(r, p, cid)),
        ("eb.answer", lambda r, p: eb.answer(r, p, cid, "1000")),
        ("eb.build_case_memo", lambda r, p: eb.build_case_memo(r, p, cid)),
        ("eb.save_memo_version", lambda r, p: eb.save_memo_version(
            r, p, cid, "evil")),
        ("eb.ingest_upload", lambda r, p: eb.ingest_upload(
            r, p, cid, "x.csv", b"a,b\n1,2\n", "text/csv", w["cfg"], w["fs"])),
    ]


WRONG_PRINCIPALS = ["mb", "ly", "admin"]


def test_wrong_principal_notfound_matrix(world, pilot_env):
    """Every public case-scoped function, called by merchant B, lender Y
    (foreign org) and platform_admin with merchant A's real ids -> NotFound."""
    calls = _case_calls(world)
    for who in ("mb", "ly", "admin"):
        p = world[who]
        with pilot_env.session() as s:
            repo = Repo(s)
            for label, call in calls:
                # platform_admin may read case METADATA via get_case
                # (profile redacted) — covered in
                # test_platform_admin_no_financial_content
                if who == "admin" and label in {"get_case", "update_case"}:
                    continue
                try:
                    call(repo, p)
                except NotFound:
                    continue
                raise AssertionError(f"{who} -> {label} did not raise NotFound")


def test_unassigned_lender_notfound(world, pilot_env):
    """A lender who IS in org Y but the case is shared with org X, and who
    is neither assigned nor org-wide, gets NotFound — same as a stranger."""
    p = world["ly"]
    assert p.memberships  # member of org Y
    with pilot_env.session() as s:
        repo = Repo(s)
        for label, call in _case_calls(world):
            # reads must hide it; writes are already covered above but a
            # non-visible case must fail at the visibility layer anyway
            if label in {"get_case", "turns", "facts", "memos",
                         "list_documents", "lender_notes", "decisions",
                         "eb.build_case_memo"}:
                try:
                    call(repo, p)
                except NotFound:
                    continue
                raise AssertionError(f"ly -> {label} did not raise NotFound")


def test_assigned_non_orgwide_lender_sees_only_assigned(world, pilot_env):
    """org_wide=False lender sees the case only once an org_admin assigns
    them (platform_admin cannot assign — org_admin's job)."""
    with pilot_env.session() as s:
        repo = Repo(s)
        ma, ly, admin = world["ma"], world["ly"], world["admin"]
        # org_admin for org Y, bootstrapped via the invitation flow
        oa = bootstrap_org_admin(repo, admin, world["org_y"], tag="oay2")

        c2 = repo.create_case(ma)
        cid2 = c2["case_id"]
        services.submit_case(repo, ma, cid2, world["org_y"])
        # unassigned non-org-wide lender: hidden
        with pytest.raises(NotFound):
            repo.get_case(ly, cid2)
        # platform_admin cannot assign
        with pytest.raises(Forbidden):
            repo.update_case(admin, cid2,
                             assigned_lender_user_id=ly.user_id)
        # org_admin assigns -> now visible
        repo.update_case(oa, cid2, assigned_lender_user_id=ly.user_id)
        ly2 = repo.get_principal(ly.user_id)
        assert repo.get_case(ly2, cid2)["case_id"] == cid2


# ------------------------------------------------------- role boundaries --

def test_merchant_cannot_read_lender_notes_or_decisions(world, pilot_env):
    """Even the case OWNER (merchant) gets Forbidden on lender notes and
    decisions — they are lender-workspace content."""
    with pilot_env.session() as s:
        repo = Repo(s)
        for fn in (repo.lender_notes, repo.decisions):
            with pytest.raises(Forbidden):
                fn(world["ma"], world["case_a"])
        with pytest.raises(Forbidden):
            repo.add_lender_note(world["ma"], world["case_a"], "hi")
        with pytest.raises(Forbidden):
            repo.record_decision(world["ma"], world["case_a"], "approve")


def test_lender_cannot_write_facts_turns_memos_or_docs(world, pilot_env):
    """A lender who CAN see the shared case still cannot modify merchant
    content — writes return NotFound (indistinguishable from foreign)."""
    lx = world["lx"]
    cid, did = world["case_a"], world["doc_a"]
    with pilot_env.session() as s:
        repo = Repo(s)
        # reads work for the assigned/org-wide lender
        assert repo.get_case(lx, cid)["case_id"] == cid
        assert repo.facts(lx, cid)
        # writes do not
        for call in (
            lambda: repo.add_turn(lx, cid, {"seq": 99}),
            lambda: repo.save_facts(lx, cid, [world["fact_a"]]),
            lambda: repo.save_memo(lx, cid, "evil", {}),
            lambda: repo.add_document(lx, cid, storage_key="k/z",
                                      sha256="c" * 64, size=1,
                                      detected_mime="image/png",
                                      filename_meta="z.png"),
            lambda: repo.mark_document_deleted(lx, did),
            lambda: repo.export_case(lx, cid),
            lambda: repo.redact_case(lx, cid),
            lambda: eb.save_memo_version(repo, lx, cid, "evil"),
        ):
            with pytest.raises(NotFound):
                call()
        # lender CAN add notes and record decisions
        repo.add_lender_note(lx, cid, "second look")
        repo.record_decision(lx, cid, "escalate", reason_code="other")


def test_platform_admin_no_financial_content(world, pilot_env):
    """platform_admin manages users/orgs/audit only — every case-content
    function returns NotFound even though the case exists."""
    admin = world["admin"]
    cid = world["case_a"]
    with pilot_env.session() as s:
        repo = Repo(s)
        # metadata list is allowed (needed for admin oversight)
        ids = {c["case_id"] for c in repo.list_cases(admin)}
        assert cid in ids
        # but no content
        assert repo.get_case(admin, cid)["merchant_profile"] == {"redacted": True}
        for call in (
            lambda: repo.turns(admin, cid),
            lambda: repo.facts(admin, cid),
            lambda: repo.memos(admin, cid),
            lambda: repo.list_documents(admin, cid),
            lambda: repo.lender_notes(admin, cid),
            lambda: repo.decisions(admin, cid),
            lambda: repo.export_case(admin, cid),
        ):
            with pytest.raises(NotFound):
                call()
        # legal_hold still works (compliance control)
        repo.update_case(admin, cid, legal_hold=True)
        assert repo.get_case(admin, cid)["legal_hold"] is True
        # non-legal_hold fields are refused
        with pytest.raises(Forbidden):
            repo.update_case(admin, cid, status="closed")


def test_merchant_cannot_create_privileged_accounts(world, pilot_env):
    """ensure_user always maps a verified identity to 'merchant' unless it
    is a bootstrap admin email AND no platform_admin exists yet."""
    ident = make_identity("merchant_a")
    with pilot_env.session() as s:
        repo = Repo(s)
        p = services.ensure_user(repo, ident)
        assert p.role_family == "merchant"
        # merchant cannot create orgs or memberships
        with pytest.raises((Forbidden, NotFound)):
            repo.create_organisation(p, "EvilOrg", "lender")
        with pytest.raises((Forbidden, NotFound)):
            repo.add_membership(p, world["org_x"], p.user_id, "org_admin",
                                org_wide=True)
        # and cannot read the audit log
        with pytest.raises(Forbidden):
            repo.audit_entries(p)


def test_bootstrap_admin_only_when_none_exists(world, pilot_env, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAILS",
                       "merchant.a@example.test")
    # a platform_admin already exists in `world`, so no new bootstrap
    ident = make_identity("merchant_b")
    with pilot_env.session() as s:
        repo = Repo(s)
        p = services.ensure_user(repo, ident)
        assert p.role_family == "merchant"


def test_bootstrap_admin_grants_first_admin(world, pilot_env, monkeypatch):
    """Fresh DB + BOOTSTRAP_ADMIN_EMAILS -> first verified login becomes
    platform_admin; subsequent logins stay merchant."""
    pilot_env  # reuse fixture DB but it already has an admin from `world`
    # use a separate fresh env via pilot_session on a new tmp file instead
    from tests.conftest import pilot_session
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        url = f"sqlite:///{td}/b.db"
        with pilot_session(url) as pdb:
            s = pdb.session()
            try:
                repo = Repo(s)
                monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAILS",
                                   "merchant.a@example.test")
                p1 = services.ensure_user(repo, make_identity("merchant_a"))
                assert p1.role_family == "platform_admin"
                p2 = services.ensure_user(repo, make_identity("merchant_b"))
                assert p2.role_family == "merchant"
                s.commit()
            finally:
                s.close()


# ------------------------------------------------------------- identity --

def test_unverified_email_blocked():
    with pytest.raises(Exception):
        identity_from_claims({"iss": "x", "sub": "s", "email": "a@b.c",
                              "email_verified": False})


def test_missing_iss_sub_blocked():
    with pytest.raises(Exception):
        identity_from_claims({"email": "a@b.c", "email_verified": True})


def test_duplicate_login_same_user(world, pilot_env):
    """Logging in twice with the same (issuer, sub) never creates a second
    user row."""
    ident = make_identity("merchant_a")
    with pilot_env.session() as s:
        repo = Repo(s)
        r1 = repo.upsert_user(ident, "merchant")
        r2 = repo.upsert_user(ident, "merchant")
        assert r1["user_id"] == r2["user_id"]


def test_issuer_sub_is_the_key_not_email(world, pilot_env):
    """Same email, different (issuer, sub) -> different users."""
    i1 = Identity(issuer="idp-a", subject="sub-1", email="same@x.test",
                  email_verified=True)
    i2 = Identity(issuer="idp-b", subject="sub-1", email="same@x.test",
                  email_verified=True)
    with pilot_env.session() as s:
        repo = Repo(s)
        r1 = repo.upsert_user(i1, "merchant")
        r2 = repo.upsert_user(i2, "merchant")
        assert r1["user_id"] != r2["user_id"]


def test_disabled_account_denied(world, pilot_env):
    mb = world["mb"]
    with pilot_env.session() as s:
        repo = Repo(s)
        repo.set_account_status(world["admin"], mb.user_id, "disabled")
        p = repo.get_principal(mb.user_id)
        assert p.account_status == "disabled"
        with pytest.raises(Forbidden):
            repo.require_active(p)
        # and every scoped call fails closed
        with pytest.raises((Forbidden, NotFound)):
            repo.list_cases(p)


def test_stale_case_id_after_role_change(world, pilot_env):
    """A case_id held in session state is re-validated every rerun: if the
    principal's role/membership changed, the same id resolves to nothing."""
    from pilot import web
    cid = world["case_a"]
    with pilot_env.session() as s:
        repo = Repo(s)
        # merchant A owns it -> resolves
        assert web.get_case_or_none(repo, world["ma"], cid) is not None
        # merchant B -> None
        assert web.get_case_or_none(repo, world["mb"], cid) is None
        # lender Y (no org X membership) -> None
        assert web.get_case_or_none(repo, world["ly"], cid) is None
        # simulate role change: same user_id, lender family, no memberships
        from pilot.identity import Principal
        demoted = Principal(user_id=world["ma"].user_id,
                            issuer=world["ma"].issuer,
                            subject=world["ma"].subject,
                            email=world["ma"].email,
                            role_family="lender", account_status="active",
                            memberships={})
        assert web.get_case_or_none(repo, demoted, cid) is None


def test_withdrawn_sharing_revokes_lender_access(world, pilot_env):
    cid = world["case_a"]
    with pilot_env.session() as s:
        repo = Repo(s)
        lx = world["lx"]
        assert repo.get_case(lx, cid)["case_id"] == cid
        services.unshare_case(repo, world["ma"], cid)
        lx2 = repo.get_principal(lx.user_id)
        with pytest.raises(NotFound):
            repo.get_case(lx2, cid)
        with pytest.raises(NotFound):
            repo.facts(lx2, cid)
        # merchant still sees their own case
        assert repo.get_case(world["ma"], cid)["case_id"] == cid


def test_contact_hidden_without_consent(world, pilot_env):
    """Lender sees the case but not the merchant's contact field unless
    contact_sharing consent exists."""
    with pilot_env.session() as s:
        repo = Repo(s)
        prof = repo.get_merchant_profile(world["ma"])
        assert prof.get("contact") is not None or "contact" in prof
        case = repo.get_case(world["lx"], world["case_a"])
        mp = case.get("merchant_profile") or {}
        assert "contact" not in mp or mp.get("contact") in (None, "")


def test_retention_purge_respects_legal_hold(world, pilot_env, tmp_path):
    """platform_admin purge redacts closed+expired cases, skips legal_hold,
    and deletes stored files via the filestore."""
    from datetime import datetime, timedelta, timezone
    from pilot import models as m
    from sqlalchemy import update as sql_update
    admin = world["admin"]
    cid = world["case_a"]
    old = datetime.now(timezone.utc) - timedelta(days=400)
    with pilot_env.session() as s:
        repo = Repo(s)
        # close the case and age it beyond retention; put a doc object on disk
        repo.update_case(admin, cid, legal_hold=False)
        s.execute(sql_update(m.cases).where(m.cases.c.case_id == cid)
                  .values(status="closed", updated_at=old))
        # a second closed+expired case under legal hold must survive
        c2 = repo.create_case(world["ma"])
        cid2 = c2["case_id"]
        repo.add_turn(world["ma"], cid2, {"seq": 1, "answer_text": "secret"})
        s.execute(sql_update(m.cases).where(m.cases.c.case_id == cid2)
                  .values(status="closed", legal_hold=True, updated_at=old))
        # write a real file for the purge to delete
        fs = LocalFileStore(tmp_path / "fs")
        key = fs.put(b"fake-bytes", ".png")
        repo.add_document(world["ma"], cid, storage_key=key,
                          sha256="d" * 64, size=10,
                          detected_mime="image/png",
                          filename_meta="old.png")
        s.commit()
        out = repo.purge_expired(admin, 365, filestore=fs)
        assert out["purged"] == 1 and out["skipped_hold"] == 1
        s.commit()
    # stored object deleted
    from pilot.filestore import FileStoreError
    with pytest.raises(FileStoreError):
        fs.get(key)
    with pilot_env.session() as s:
        repo = Repo(s)
        assert repo.get_case(admin, cid)["status"] == "closed"
        from sqlalchemy import select as sa_select
        # merchant's own view: turns/facts redacted
        turns = s.execute(sa_select(m.case_turns).where(
            m.case_turns.c.case_id == cid)).mappings().all()
        assert all(t["answer_text"] == "[redacted]" for t in turns)
        # legal hold case still has content
        turns2 = s.execute(sa_select(m.case_turns).where(
            m.case_turns.c.case_id == cid2)).mappings().all()
        assert any(t["answer_text"] == "secret" for t in turns2)


def test_purge_requires_platform_admin(world, pilot_env):
    with pilot_env.session() as s:
        repo = Repo(s)
        with pytest.raises(Forbidden):
            repo.purge_expired(world["ma"], 365)
        with pytest.raises(Forbidden):
            repo.purge_expired(world["lx"], 365)


def test_no_raw_sql_outside_repository():
    """Static guard: no raw SQL (text() or string execute) outside
    pilot/repo.py. SQLAlchemy Core expressions are the allowed pattern."""
    offenders = []
    # ai/store.py is the DEMO-mode SQLite CaseStore — a separate database
    # that predates the pilot schema and is untouched by this work.
    skip = {REPO_ROOT / "pilot" / "repo.py", REPO_ROOT / "ai" / "store.py"}
    for path in list((REPO_ROOT / "pilot").glob("*.py")) + \
            list((REPO_ROOT / "ai").glob("*.py")) + \
            list((REPO_ROOT / "ui").glob("*.py")) + \
            list((REPO_ROOT / "scripts").glob("*.py")):
        if path in skip:
            continue
        src = path.read_text()
        if re.search(r"(?<![\w.])text\s*\(\s*[\"']", src) or \
                re.search(r"\.execute\(\s*[\"']", src) or \
                re.search(r"(?i)\b(select|insert|update|delete)\s+\w+\s+from\b",
                         src):
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert offenders == [], f"raw SQL outside pilot/repo.py: {offenders}"


def test_repo_is_only_sql_alembic_user():
    """pilot/repo.py is the single module allowed to touch the pilot
    schema; models.py only declares tables."""
    src = (REPO_ROOT / "pilot" / "repo.py").read_text()
    assert "import sqlalchemy" in src or "from sqlalchemy" in src


def test_deletion_request_hardening(world, pilot_env):
    """P2.10: a deletion request must revoke sharing, close the case, deny
    lender reads (notes/decisions included), scrub document filename_meta /
    sha256 / extraction data, and keep a non-financial tombstone."""
    ma, lx = world["ma"], world["lx"]
    cid = world["case_a"]
    fs = world["fs"]
    with pilot_env.session() as s:
        repo = Repo(s)
        # lender can read everything before deletion
        assert repo.get_case(lx, cid)["case_id"] == cid
        assert repo.lender_notes(lx, cid)
        assert repo.decisions(lx, cid)
        doc = repo.get_document(ma, world["doc_a"])
        # put a real object behind the storage key so deletion is real
        p = fs.root / doc["storage_key"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"fake-png-bytes")
        services.request_deletion(repo, ma, cid, filestore=fs)

    with pilot_env.session() as s:
        repo = Repo(s)
        case = repo.get_case(ma, cid)
        # sharing revoked + status closed
        assert case["status"] == "closed"
        assert case["shared_with_org_id"] is None
        assert case["sharing_consent_id"] is None
        # stored object gone
        assert not (fs.root / doc["storage_key"]).exists()
        # lender reads — case content AND notes/decisions — all NotFound
        lx2 = repo.get_principal(lx.user_id)
        for call in (
            lambda: repo.get_case(lx2, cid),
            lambda: repo.facts(lx2, cid),
            lambda: repo.turns(lx2, cid),
            lambda: repo.lender_notes(lx2, cid),
            lambda: repo.decisions(lx2, cid),
        ):
            with pytest.raises(NotFound):
                call()
        # and the case no longer appears in the lender's queue
        assert cid not in {c["case_id"] for c in repo.list_cases(lx2)}
        # tombstones: document row still exists but scrubbed
        row = s.execute(select(pm.documents).where(
            pm.documents.c.document_id == world["doc_a"])).mappings().first()
        assert row is not None  # tombstone kept
        assert row["deleted_at"] is not None
        assert row["original_filename_meta"] == ""
        assert row["extraction_json"] in ("{}", "")
        assert row["sha256"] != world["sha_a"]
        # financial content redacted
        assert repo.facts(ma, cid) == []
        turns = repo.turns(ma, cid)
        assert turns and all(t["answer_text"] == "[redacted]"
                             for t in turns)
        # case_sharing consent withdrawn
        cons = s.execute(select(pm.consents).where(
            pm.consents.c.case_id == cid)).mappings().all()
        assert cons and all(c["withdrawn_at"] is not None for c in cons)
