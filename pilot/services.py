"""Pilot business services. Every public function takes a Principal (or a
validated Identity for login) first. All DB access goes through Repo.
"""
from __future__ import annotations

import os

from pilot.identity import Identity, Principal
from pilot.policy import Forbidden, NotFound
from pilot.repo import Repo

POLICY_VERSION = "pilot-2026-01"


def _bootstrap_admin_emails() -> set[str]:
    raw = os.getenv("BOOTSTRAP_ADMIN_EMAILS", "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def ensure_user(repo: Repo, identity: Identity) -> Principal:
    """Login/registration: fetch-or-create the user row, rebuild the
    Principal (fresh account_status), enforce bootstrap-admin rule."""
    # Bootstrap: verified identities listed in BOOTSTRAP_ADMIN_EMAILS become
    # platform_admin ONLY while no platform_admin exists yet.
    role = "merchant"
    if identity.email_verified and identity.email.lower() in _bootstrap_admin_emails():
        if not repo.platform_admin_exists():
            role = "platform_admin"
    row = repo.upsert_user(identity, role)
    principal = repo.get_principal(row["user_id"])
    repo.require_active(principal)
    return principal


def save_profile(repo: Repo, principal: Principal, data: dict) -> dict:
    allowed = {"business_name", "business_category", "city", "state",
               "preferred_language", "contact", "years_in_business"}
    bad = set(data) - allowed
    if bad:
        raise Forbidden(f"Unknown profile fields: {sorted(bad)}")
    return repo.upsert_merchant_profile(principal, data)


def grant_terms(repo: Repo, principal: Principal) -> dict:
    return repo.grant_consent(principal, "account_terms", POLICY_VERSION)


def grant_ai_processing(repo: Repo, principal: Principal) -> dict:
    return repo.grant_consent(principal, "ai_processing", POLICY_VERSION)


def case_progress(repo: Repo, principal: Principal, case_id: str) -> dict:
    """Merchant-facing plain-language progress: counts + open items only.
    Never includes the indicative financing range."""
    case = repo.get_case(principal, case_id)
    turns = repo.turns(principal, case_id)
    docs = repo.list_documents(principal, case_id)
    answered = [t for t in turns if t.get("status") == "answered"]
    declined = [t for t in turns if t.get("status") == "declined"]
    return {
        "case_id": case_id,
        "status": case["status"],
        "questions_answered": len(answered),
        "questions_declined": len(declined),
        "documents_uploaded": len(docs),
        "shared": bool(case.get("shared_with_org_id")),
    }


def submit_case(repo: Repo, principal: Principal, case_id: str,
                org_id: str) -> dict:
    """Merchant explicitly submits a case to an organisation. Requires an
    active account-level ai_processing consent is NOT required here, but a
    per-case case_sharing consent is granted as part of submission."""
    case = repo.get_case(principal, case_id)
    if principal.role_family != "merchant" \
            or case["owner_user_id"] != principal.user_id:
        raise NotFound("Case")
    consent = repo.grant_consent(principal, "case_sharing", POLICY_VERSION,
                                 case_id=case_id)
    return repo.share_case(principal, case_id, org_id, consent)


def unshare_case(repo: Repo, principal: Principal, case_id: str) -> dict:
    return repo.withdraw_sharing(principal, case_id)


def lender_queue(repo: Repo, principal: Principal) -> list[dict]:
    """Cases visible to this lender/org_admin, with owner display name."""
    cases = repo.list_cases(principal)
    out = []
    for c in cases:
        name, _email = repo.user_display(c["owner_user_id"])
        # merchant contact details are only visible with contact_sharing
        # consent for this case (or account-level)
        email = ""
        if repo.has_consent(c["owner_user_id"], "contact_sharing",
                            case_id=c["case_id"]):
            _, email = repo.user_display(c["owner_user_id"])
        out.append({**c, "owner_name": name, "owner_email": email})
    return out


def request_deletion(repo: Repo, principal: Principal, case_id: str,
                     filestore=None) -> dict:
    """Delete stored files, then redact case content. legal_hold blocks."""
    case = repo.get_case(principal, case_id)
    if case.get("legal_hold"):
        raise Forbidden("Case is under legal hold; deletion is blocked.")
    if filestore is not None:
        for d in repo.list_documents(principal, case_id):
            filestore.delete(d["storage_key"])
            repo.mark_document_deleted(principal, d["document_id"])
    return repo.redact_case(principal, case_id)
