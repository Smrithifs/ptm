"""S2: merchant onboarding, consent, owned cases, orgs/invitations/sharing."""
import pytest
from sqlalchemy import update

from pilot import models as m
from pilot.policy import Forbidden, NotFound
from pilot.repo import Repo
from pilot import services
from tests.conftest import make_identity, seed_user


def _merchant(pilot_env, key="merchant_a"):
    return seed_user(pilot_env, key)[1]


def _lender_with_org(pilot_env):
    """platform_admin creates org + lender membership; returns (admin, lender)."""
    _, admin = seed_user(pilot_env, "orgadmin_x", "platform_admin")
    _, lender = seed_user(pilot_env, "lender_x")
    with pilot_env.session() as s:
        repo = Repo(s)
        org = repo.create_organisation(admin, "OrgX", "lender")
        repo.add_membership(admin, org["organisation_id"],
                            lender.user_id, "lender", org_wide=True)
        # fresh principal now carries the membership
        lender = repo.get_principal(lender.user_id)
    return admin, lender, org["organisation_id"]


def test_merchant_onboarding_and_case(pilot_env):
    m = _merchant(pilot_env)
    with pilot_env.session() as s:
        repo = Repo(s)
        prof = services.save_profile(repo, m, {
            "business_name": "Sharma Kirana", "business_category": "kirana",
            "city": "Bengaluru", "state": "Karnataka",
            "preferred_language": "kn", "contact": "+91-000",
            "years_in_business": 6})
        assert prof["business_name"] == "Sharma Kirana"
        services.grant_terms(repo, m)
        c1 = repo.create_case(m, lang="kn")
        c2 = repo.create_case(m, lang="en")
        cases = repo.list_cases(m)
        assert {c["case_id"] for c in cases} == {c1["case_id"], c2["case_id"]}
        # progress is plain-language, no financing range
        prog = services.case_progress(repo, m, c1["case_id"])
        assert prog["questions_answered"] == 0
        assert "indicative" not in str(prog).lower()


def test_merchant_cannot_read_foreign_case(pilot_env):
    ma = _merchant(pilot_env, "merchant_a")
    mb = _merchant(pilot_env, "merchant_b")
    with pilot_env.session() as s:
        repo = Repo(s)
        case = repo.create_case(ma)
        with pytest.raises(NotFound):
            repo.get_case(mb, case["case_id"])
        with pytest.raises(NotFound):
            repo.turns(mb, case["case_id"])
        with pytest.raises(NotFound):
            repo.facts(mb, case["case_id"])
        with pytest.raises(NotFound):
            repo.memos(mb, case["case_id"])
        # even listing doesn't leak it
        assert all(c["owner_user_id"] == mb.user_id
                   for c in repo.list_cases(mb))


def test_sharing_requires_consent_and_org(pilot_env):
    m = _merchant(pilot_env)
    admin, lender, org_id = _lender_with_org(pilot_env)
    with pilot_env.session() as s:
        repo = Repo(s)
        case = repo.create_case(m)
        # share to a real org -> consent recorded, lender can now see it
        shared = services.submit_case(repo, m, case["case_id"], org_id)
        assert shared["shared_with_org_id"] == org_id
        assert shared["status"] == "submitted"
        # lender sees it in queue
        visible = {c["case_id"] for c in repo.list_cases(lender)}
        assert case["case_id"] in visible
        # unshare -> lender loses access immediately
        services.unshare_case(repo, m, case["case_id"])
        assert case["case_id"] not in {
            c["case_id"] for c in repo.list_cases(lender)}


def test_lender_from_other_org_sees_nothing(pilot_env):
    m = _merchant(pilot_env)
    _, lender_x, org_x = _lender_with_org(pilot_env)
    # second org + lender
    with pilot_env.session() as s:
        repo = Repo(s)
        admin2 = repo.upsert_user(make_identity("orgadmin_x"),
                                  "platform_admin")
        pa2 = repo.get_principal(admin2["user_id"])
        org_y = repo.create_organisation(pa2, "OrgY", "lender")
    with pilot_env.session() as s:
        repo = Repo(s)
        ident_y = make_identity("lender_y")
        row = repo.upsert_user(ident_y, "lender")
        repo.add_membership(pa2, org_y["organisation_id"], row["user_id"],
                            "lender", org_wide=True)
        lender_y = repo.get_principal(row["user_id"])
        case = repo.create_case(m)
        services.submit_case(repo, m, case["case_id"], org_x)
        # lender_y (org Y) must not see org X's case
        assert case["case_id"] not in {
            c["case_id"] for c in repo.list_cases(lender_y)}
        with pytest.raises(NotFound):
            repo.get_case(lender_y, case["case_id"])


def test_unassigned_lender_denied(pilot_env):
    merch = _merchant(pilot_env)
    admin, lender, org_id = _lender_with_org(pilot_env)
    with pilot_env.session() as s:
        repo = Repo(s)
        # lender without org_wide and not assigned -> no access
        repo.s.execute(update(m.memberships)
                       .where(m.memberships.c.user_id == lender.user_id)
                       .values(org_wide=False))
        lender2 = repo.get_principal(lender.user_id)
        case = repo.create_case(merch)
        services.submit_case(repo, merch, case["case_id"], org_id)
        assert case["case_id"] not in {
            c["case_id"] for c in repo.list_cases(lender2)}
        # platform_admin cannot assign cases — that is the org_admin's job
        with pytest.raises(Forbidden):
            repo.update_case(admin, case["case_id"],
                             assigned_lender_user_id=lender.user_id)
        # org_admin assigns -> now visible
        from pilot.identity import Identity
        oa_ident = Identity(issuer="dev-fake", subject="orgadmin-flow",
                            email="orgadmin.flow@example.test",
                            email_verified=True, name="OrgAdmin Flow")
        oa = repo.get_principal(
            repo.upsert_user(oa_ident, "org_admin")["user_id"])
        repo.add_membership(admin, org_id, oa.user_id, "org_admin",
                            org_wide=True)
        oa = repo.get_principal(oa.user_id)
        repo.update_case(oa, case["case_id"],
                         assigned_lender_user_id=lender.user_id)
        lender3 = repo.get_principal(lender.user_id)
        assert case["case_id"] in {
            c["case_id"] for c in repo.list_cases(lender3)}


def test_invitation_flow(pilot_env):
    admin, lender, org_id = _lender_with_org(pilot_env)
    with pilot_env.session() as s:
        repo = Repo(s)
        inv = repo.create_invitation(admin, org_id, "new.lender@example.test",
                                     "lender")
        # token hash stored, raw token only in return value
        assert inv["raw_token"]
        assert len(inv["token_hash"]) == 64
        # wrong email cannot accept
        wrong = repo.upsert_user(make_identity("merchant_b"), "merchant")
        wp = repo.get_principal(wrong["user_id"])
        with pytest.raises(NotFound):
            repo.accept_invitation(wp, inv["raw_token"])
        # matching email accepts -> membership created
        ident = make_identity("lender_y")
        # lender_y email is lender.y@example.test; invite was for
        # new.lender@example.test -> still NotFound; invite the right email
        inv2 = repo.create_invitation(admin, org_id, "lender.y@example.test",
                                      "lender")
        row = repo.upsert_user(ident, "lender")
        lp = repo.get_principal(row["user_id"])
        repo.accept_invitation(lp, inv2["raw_token"])
        lp2 = repo.get_principal(lp.user_id)
        assert org_id in lp2.memberships
        # single-use: second accept fails
        with pytest.raises(NotFound):
            repo.accept_invitation(lp, inv2["raw_token"])


def test_merchant_cannot_read_lender_notes(pilot_env):
    m = _merchant(pilot_env)
    admin, lender, org_id = _lender_with_org(pilot_env)
    with pilot_env.session() as s:
        repo = Repo(s)
        case = repo.create_case(m)
        services.submit_case(repo, m, case["case_id"], org_id)
        repo.add_lender_note(lender, case["case_id"], "looks fine")
        with pytest.raises(Forbidden):
            repo.lender_notes(m, case["case_id"])
        with pytest.raises(Forbidden):
            repo.decisions(m, case["case_id"])
        # merchant also cannot add notes/decisions
        with pytest.raises(Forbidden):
            repo.add_lender_note(m, case["case_id"], "hi")
        with pytest.raises(Forbidden):
            repo.record_decision(m, case["case_id"], "approve")


def test_bootstrap_admin_email_rule(pilot_env, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAILS", "boss@example.test")
    ident = make_identity("merchant_a")
    # craft identity with the bootstrap email
    from pilot.identity import Identity
    bid = Identity(issuer=ident.issuer, subject="boss-sub",
                   email="boss@example.test", email_verified=True)
    with pilot_env.session() as s:
        repo = Repo(s)
        p = services.ensure_user(repo, bid)
        assert p.role_family == "platform_admin"
        # second bootstrap email does NOT become admin (one exists now)
        bid2 = Identity(issuer="x", subject="y2",
                        email="other@example.test", email_verified=True)
        monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAILS",
                           "boss@example.test,other@example.test")
        p2 = services.ensure_user(repo, bid2)
        assert p2.role_family == "merchant"


def test_consent_versioning_and_withdrawal(pilot_env):
    m = _merchant(pilot_env)
    with pilot_env.session() as s:
        repo = Repo(s)
        assert not repo.has_consent(m.user_id, "ai_processing")
        c = services.grant_ai_processing(repo, m)
        assert repo.has_consent(m.user_id, "ai_processing")
        assert c["policy_version"] == services.POLICY_VERSION
        repo.withdraw_consent(m, c["consent_id"])
        assert not repo.has_consent(m.user_id, "ai_processing")
