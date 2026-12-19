"""Identity -> Principal. Built fresh on every Streamlit rerun; account
status is re-checked against the DB by callers (repo.principal_check)."""
from __future__ import annotations

from dataclasses import dataclass, field

ROLE_FAMILIES = {"merchant", "lender", "org_admin", "platform_admin"}


class AuthError(RuntimeError):
    """Login/identity problem safe to show in the UI (no internals)."""


@dataclass(frozen=True)
class Identity:
    """Validated external identity claims. Email is an attribute, never a key."""
    issuer: str
    subject: str
    email: str
    email_verified: bool
    name: str = ""


@dataclass
class Principal:
    user_id: str
    issuer: str
    subject: str
    email: str
    role_family: str
    account_status: str = "active"
    # org_id -> membership role for lender/org_admin principals
    memberships: dict = field(default_factory=dict)  # {org_id: {"role":..,"org_wide":..}}

    @property
    def is_active(self) -> bool:
        return self.account_status == "active"


def identity_from_claims(claims: dict) -> Identity:
    """Map OIDC user claims (st.user.to_dict()) to an Identity.
    Raises AuthError for unverified email or missing iss/sub."""
    iss = str(claims.get("iss") or claims.get("issuer") or "").strip()
    sub = str(claims.get("sub") or "").strip()
    email = str(claims.get("email") or "").strip().lower()
    verified = bool(claims.get("email_verified", claims.get("email_verified", False)))
    if not iss or not sub:
        raise AuthError("Identity provider did not return issuer/subject claims.")
    if not verified:
        raise AuthError("Email address is not verified by the identity provider. "
                        "Verify your email, then sign in again.")
    return Identity(issuer=iss, subject=sub, email=email,
                    email_verified=True, name=str(claims.get("name") or ""))


# Fixed identities for AUTH_MODE=dev_fake (local pilot testing only).
DEV_FAKE_IDENTITIES = [
    {"key": "merchant_a", "issuer": "dev-fake", "subject": "merchant-a",
     "email": "merchant.a@example.test", "name": "Merchant A (test)",
     "role_family": "merchant"},
    {"key": "merchant_b", "issuer": "dev-fake", "subject": "merchant-b",
     "email": "merchant.b@example.test", "name": "Merchant B (test)",
     "role_family": "merchant"},
    {"key": "lender_x", "issuer": "dev-fake", "subject": "lender-x",
     "email": "lender.x@example.test", "name": "Lender X (test)",
     "role_family": "lender"},
    {"key": "lender_y", "issuer": "dev-fake", "subject": "lender-y",
     "email": "lender.y@example.test", "name": "Lender Y (test)",
     "role_family": "lender"},
    {"key": "orgadmin_x", "issuer": "dev-fake", "subject": "orgadmin-x",
     "email": "orgadmin.x@example.test", "name": "Org Admin X (test)",
     "role_family": "org_admin"},
]
