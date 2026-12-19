"""Central access policy. Missing and forbidden resources return the SAME
NotFound so resource IDs cannot be probed."""
from __future__ import annotations

from pilot.identity import Principal


class NotFound(Exception):
    """Resource does not exist OR is not visible to this principal."""


class Forbidden(Exception):
    """Resource exists and is visible, but the action is not permitted."""


# Actions checked by authorize(); resource-level scoping lives in repo.py.
MERCHANT_ACTIONS = {
    "profile.read", "profile.write",
    "case.create", "case.list_own", "case.read_own", "case.write_own",
    "case.submit", "case.withdraw_sharing", "case.delete_own",
    "consent.grant", "consent.withdraw", "consent.read_own",
    "document.upload_own", "document.read_own", "document.delete_own",
    "memo.read_own",
}
LENDER_ACTIONS = {
    "case.list_org", "case.read_shared", "case.review",
    "note.add", "decision.add", "document.read_shared",
    "memo.read_shared", "evidence.read_shared", "turn.read_shared",
}
ORG_ADMIN_ACTIONS = {
    "org.members.list", "org.members.manage", "case.assign_in_org",
}
PLATFORM_ADMIN_ACTIONS = {
    "admin.users", "admin.orgs", "admin.audit", "admin.invite",
}

_ACTIONS = {
    "merchant": MERCHANT_ACTIONS,
    "lender": LENDER_ACTIONS,
    "org_admin": ORG_ADMIN_ACTIONS | LENDER_ACTIONS,
    "platform_admin": PLATFORM_ADMIN_ACTIONS,
}


def authorize(principal: Principal, action: str, resource: dict | None = None) -> None:
    """Raise Forbidden if the principal's role family may not perform
    `action`. Resource visibility is enforced separately in the repo layer
    (which raises NotFound)."""
    allowed = _ACTIONS.get(principal.role_family, set())
    if action not in allowed:
        raise Forbidden(f"Action '{action}' is not permitted for this account.")
    if resource is not None:
        _check_resource(principal, action, resource)


def _check_resource(principal: Principal, action: str, resource: dict) -> None:
    """Role-specific invariants on an already-fetched resource."""
    if action.startswith("admin."):
        if principal.role_family != "platform_admin":
            raise Forbidden("Admin action requires platform_admin.")
        return
    if action.startswith("org.") or action == "case.assign_in_org":
        if principal.role_family not in {"org_admin", "platform_admin"}:
            raise Forbidden("Organisation administration requires org_admin "
                            "or platform_admin.")
        org_id = resource.get("organisation_id")
        if org_id and org_id not in principal.memberships \
                and principal.role_family != "platform_admin":
            raise NotFound("Organisation")
        return
    # merchant-owned resources: owner check happens in repo (NotFound);
    # here we only block obvious cross-role writes.
    if action.endswith("_own") and principal.role_family != "merchant":
        raise Forbidden("Merchant-owned action requires a merchant account.")
    if action.endswith("_shared") and principal.role_family not in {
            "lender", "org_admin", "platform_admin"}:
        raise Forbidden("Shared-resource action requires a lender account.")
