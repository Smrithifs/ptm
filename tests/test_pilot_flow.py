"""S2: merchant onboarding, consent, owned cases, orgs/invitations/sharing."""
import pytest
from sqlalchemy import select, update

from pilot import models as m
from pilot.policy import Forbidden, NotFound
from pilot.repo import Repo
from pilot import services
from tests.conftest import make_identity, org_with_admin, seed_user


def _merchant(pilot_env, key="merchant_a"):
    return seed_user(pilot_env, key)[1]


def _lender_with_org(pilot_env):
    """platform_admin creates org + bootstraps its org_admin via invitation;
    the org_admin adds the lender membership. Returns
    (admin, org_admin, lender, org_id)."""
    _, admin = seed_user(pilot_env, "orgadmin_x", "platform_admin")
    org, oa = org_with_admin(pilot_env, admin, "OrgX")
    _, lender = seed_user(pilot_env, "lender_x")
    with pilot_env.session() as s:
        repo = Repo(s)
        repo.add_membership(oa, org["organisation_id"],
                            lender.user_id, "lender", org_wide=True)
        # fresh principal now carries the membership
        lender = repo.get_principal(lender.user_id)
    return admin, oa, lender, org["organisation_id"]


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
    admin, oa, lender, org_id = _lender_with_org(pilot_env)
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
    _, _, lender_x, org_x = _lender_with_org(pilot_env)
    # second org + its org_admin + lender (memberships need an org_admin)
    _, admin = seed_user(pilot_env, "orgadmin_x", "platform_admin")
    org_y, oa_y = org_with_admin(pilot_env, admin, "OrgY")
    _, lender_y0 = seed_user(pilot_env, "lender_y")
    with pilot_env.session() as s:
        repo = Repo(s)
        repo.add_membership(oa_y, org_y["organisation_id"],
                            lender_y0.user_id, "lender", org_wide=True)
        lender_y = repo.get_principal(lender_y0.user_id)
        case = repo.create_case(m)
        services.submit_case(repo, m, case["case_id"], org_x)
        # lender_y (org Y) must not see org X's case
        assert case["case_id"] not in {
            c["case_id"] for c in repo.list_cases(lender_y)}
        with pytest.raises(NotFound):
            repo.get_case(lender_y, case["case_id"])


def test_unassigned_lender_denied(pilot_env):
    merch = _merchant(pilot_env)
    admin, oa, lender, org_id = _lender_with_org(pilot_env)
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
        repo.update_case(oa, case["case_id"],
                         assigned_lender_user_id=lender.user_id)
        lender3 = repo.get_principal(lender.user_id)
        assert case["case_id"] in {
            c["case_id"] for c in repo.list_cases(lender3)}


def test_org_management_requires_org_admin(pilot_env):
    """P2.6: add_membership / create_invitation / list_members require an
    org_admin membership in THAT org. platform_admin gets only
    create-organisation + invitations. Nobody changes their own role or
    org_wide."""
    merch = _merchant(pilot_env)
    admin, oa, lender, org_id = _lender_with_org(pilot_env)
    _, other = seed_user(pilot_env, "lender_y")
    with pilot_env.session() as s:
        repo = Repo(s)
        # make the lender non-org-wide so case reads are assignment-gated
        repo.s.execute(update(m.memberships)
                       .where(m.memberships.c.user_id == lender.user_id)
                       .values(org_wide=False))
        lender = repo.get_principal(lender.user_id)
        case = repo.create_case(merch)
        services.submit_case(repo, merch, case["case_id"], org_id)
        assert case["case_id"] not in {
            c["case_id"] for c in repo.list_cases(lender)}
        with pytest.raises(NotFound):
            repo.get_case(lender, case["case_id"])
        # self-promotion -> Forbidden; case read still NotFound after
        with pytest.raises(Forbidden):
            repo.add_membership(lender, org_id, lender.user_id, "org_admin",
                                org_wide=True)
        for call in (
            lambda: repo.add_membership(lender, org_id, other.user_id,
                                        "lender"),
            lambda: repo.create_invitation(lender, org_id, "x@y.test",
                                           "lender"),
            lambda: repo.list_members(lender, org_id),
        ):
            with pytest.raises((Forbidden, NotFound)):
                call()
        lender2 = repo.get_principal(lender.user_id)
        with pytest.raises(NotFound):
            repo.get_case(lender2, case["case_id"])
        # platform_admin: orgs + invitations only — no membership/member mgmt
        with pytest.raises((Forbidden, NotFound)):
            repo.add_membership(admin, org_id, other.user_id, "lender")
        with pytest.raises((Forbidden, NotFound)):
            repo.list_members(admin, org_id)
        repo.create_organisation(admin, "OrgZ", "lender")
        repo.create_invitation(admin, org_id, "z@x.test", "lender")
        # org_admin: manages own org, cannot create orgs or self-change
        with pytest.raises(Forbidden):
            repo.create_organisation(oa, "Nope", "lender")
        repo.list_members(oa, org_id)
        repo.add_membership(oa, org_id, other.user_id, "lender",
                            org_wide=True)
        repo.create_invitation(oa, org_id, "w@x.test", "lender")
        with pytest.raises(Forbidden):
            repo.add_membership(oa, org_id, oa.user_id, "lender",
                                org_wide=True)


def test_invitation_flow(pilot_env):
    admin, oa, lender, org_id = _lender_with_org(pilot_env)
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


def test_invited_lender_onboarding_end_to_end(pilot_env):
    """P2.7: admin invites -> brand-new identity logs in as merchant ->
    accepts -> converted merchant->lender atomically -> sees only what is
    assigned. A merchant WITH a profile/cases is refused."""
    from pilot.identity import Identity
    merch = _merchant(pilot_env)
    _, admin = seed_user(pilot_env, "orgadmin_x", "platform_admin")
    org, oa = org_with_admin(pilot_env, admin, "OrgX")
    org_id = org["organisation_id"]

    ident = Identity(issuer="dev-fake", subject="new-lender-1",
                     email="new.lender@example.test",
                     email_verified=True, name="New Lender")
    with pilot_env.session() as s:
        repo = Repo(s)
        inv = repo.create_invitation(admin, org_id,
                                     "new.lender@example.test", "lender")
        # "login": ensure_user creates a merchant-family, empty account
        p = services.ensure_user(repo, ident)
        assert p.role_family == "merchant"
        assert repo.pending_invitations(p)  # UI shows the invite
        with pytest.raises(NotFound):
            repo.accept_invitation(p, "bogus-token")
        repo.accept_invitation(p, inv["raw_token"])
        p2 = repo.get_principal(p.user_id)
        assert p2.role_family == "lender"
        assert p2.memberships[org_id]["role"] == "lender"

    # a merchant who already onboarded may NOT be converted
    ident2 = Identity(issuer="dev-fake", subject="busy-merchant",
                      email="busy.merchant@example.test",
                      email_verified=True, name="Busy Merchant")
    with pilot_env.session() as s:
        repo = Repo(s)
        inv2 = repo.create_invitation(oa, org_id,
                                      "busy.merchant@example.test", "lender")
        p3 = services.ensure_user(repo, ident2)
        services.save_profile(repo, p3, {"business_name": "Busy Shop"})
        with pytest.raises(Forbidden):
            repo.accept_invitation(p3, inv2["raw_token"])
        assert repo.get_principal(p3.user_id).role_family == "merchant"

    # the invited lender sees only assigned cases
    with pilot_env.session() as s:
        repo = Repo(s)
        case = repo.create_case(merch)
        services.submit_case(repo, merch, case["case_id"], org_id)
        p4 = repo.get_principal(p.user_id)  # unassigned, not org_wide
        assert case["case_id"] not in {
            c["case_id"] for c in repo.list_cases(p4)}
        with pytest.raises(NotFound):
            repo.get_case(p4, case["case_id"])
        repo.update_case(oa, case["case_id"],
                         assigned_lender_user_id=p4.user_id)
        p5 = repo.get_principal(p.user_id)
        assert repo.get_case(p5, case["case_id"])["case_id"] \
            == case["case_id"]


def test_case_scoped_consent_requires_case_ownership(pilot_env):
    """P2.9: grant/withdraw consent carrying a case_id verifies the caller
    owns that case — foreign case ids get the same NotFound."""
    ma = _merchant(pilot_env, "merchant_a")
    mb = _merchant(pilot_env, "merchant_b")
    admin, oa, lender, org_id = _lender_with_org(pilot_env)
    with pilot_env.session() as s:
        repo = Repo(s)
        case_a = repo.create_case(ma)
        cid = case_a["case_id"]
        services.submit_case(repo, ma, cid, org_id)
        # merchant B cannot attach A's case_id to any consent
        for ctype in ("case_sharing", "contact_sharing", "ai_processing"):
            with pytest.raises(NotFound):
                repo.grant_consent(mb, ctype, "v1", case_id=cid)
        # a lender who can SEE the shared case still cannot consent on it
        with pytest.raises(NotFound):
            repo.grant_consent(lender, "contact_sharing", "v1", case_id=cid)
        # owner can — case_sharing consent for own case works
        c = repo.grant_consent(ma, "contact_sharing", "v1", case_id=cid)
        # withdrawing it still requires owning the case (mb gets NotFound
        # on the consent lookup anyway; lender sees the case but does not
        # own the consent row)
        repo.withdraw_consent(ma, c["consent_id"])
        # a consent row pointing at a case the user no longer owns is
        # unreachable: simulate by checking mb cannot withdraw ma's
        # remaining case_sharing consent id
        row = repo.s.execute(
            select(m.consents.c.consent_id).where(
                m.consents.c.user_id == ma.user_id,
                m.consents.c.case_id == cid)).first()
        if row:
            with pytest.raises(NotFound):
                repo.withdraw_consent(mb, row[0])


def test_merchant_cannot_read_lender_notes(pilot_env):
    m = _merchant(pilot_env)
    admin, oa, lender, org_id = _lender_with_org(pilot_env)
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


def test_email_normalised_at_upsert_and_invite(pilot_env):
    """Item 2: emails are strip+lowercased at upsert_user and when matching
    invitations — a mixed-case IdP email must still match."""
    from pilot.identity import Identity
    _, admin = seed_user(pilot_env, "orgadmin_x", "platform_admin")
    org, oa = org_with_admin(pilot_env, admin, "OrgNorm")
    org_id = org["organisation_id"]
    mixed = Identity(issuer="dev-fake", subject="mixed-case",
                     email="  New.Lender@Example.TEST ",
                     email_verified=True, name="Mixed")
    with pilot_env.session() as s:
        repo = Repo(s)
        inv = repo.create_invitation(admin, org_id,
                                     "new.lender@example.test", "lender")
        row = repo.upsert_user(mixed, "merchant")
        assert row["email"] == "new.lender@example.test"
        p = repo.get_principal(row["user_id"])
        assert p.email == "new.lender@example.test"
        repo.accept_invitation(p, inv["raw_token"])
        assert org_id in repo.get_principal(p.user_id).memberships


def test_assign_rejects_non_member_lender(pilot_env):
    """Item 3: assigned_lender_user_id must be an ACTIVE lender member of
    the case's shared_with org; failure leaves the previous assignee."""
    merch = _merchant(pilot_env)
    admin, oa, lender, org_id = _lender_with_org(pilot_env)
    _, outsider = seed_user(pilot_env, "merchant_b")  # not in org at all
    _, foreign = seed_user(pilot_env, "lender_y")     # lender, org Y only
    with pilot_env.session() as s:
        repo = Repo(s)
        case = repo.create_case(merch)
        services.submit_case(repo, merch, case["case_id"], org_id)
        # first assign the real lender
        repo.update_case(oa, case["case_id"],
                         assigned_lender_user_id=lender.user_id)
        # non-member user -> Forbidden, assignee unchanged
        for bad in (outsider.user_id, foreign.user_id, "no-such-user"):
            with pytest.raises(Forbidden):
                repo.update_case(oa, case["case_id"],
                                 assigned_lender_user_id=bad)
            assert repo.get_case(oa, case["case_id"])[
                "assigned_lender_user_id"] == lender.user_id
        # assigning None (unassign) stays allowed
        repo.update_case(oa, case["case_id"], assigned_lender_user_id=None)
        assert repo.get_case(oa, case["case_id"])[
            "assigned_lender_user_id"] is None


def test_org_admin_metadata_only_by_default(pilot_env, monkeypatch):
    """Item 4: org_admin sees case METADATA only — no facts, documents or
    memos — unless ORG_ADMIN_CAN_VIEW_CONTENT is enabled."""
    merch = _merchant(pilot_env)
    admin, oa, lender, org_id = _lender_with_org(pilot_env)
    monkeypatch.delenv("ORG_ADMIN_CAN_VIEW_CONTENT", raising=False)
    with pilot_env.session() as s:
        repo = Repo(s)
        case = repo.create_case(merch)
        cid = case["case_id"]
        services.submit_case(repo, merch, cid, org_id)
        repo.save_facts(merch, cid, [])
        # metadata still visible
        c = repo.get_case(oa, cid)
        assert c["status"] and c["case_id"] == cid
        # content is NotFound — same as a foreign id
        for call in (repo.facts, repo.turns, repo.memos,
                     repo.list_documents, repo.document_extractions):
            with pytest.raises(NotFound):
                call(oa, cid)
        with pytest.raises(NotFound):
            repo.get_document(oa, "any-doc-id")
    # flag on -> content readable
    monkeypatch.setenv("ORG_ADMIN_CAN_VIEW_CONTENT", "true")
    with pilot_env.session() as s:
        repo = Repo(s)
        assert repo.facts(oa, cid) == []
        assert repo.turns(oa, cid) == []
