"""ALL database access for the pilot schema lives here.

Rules enforced in this layer:
- Every public function takes a Principal first.
- Every query is scoped by owner or organisation membership.
- Missing and forbidden resources raise the SAME NotFound (no ID probing).
- No raw SQL strings anywhere in this package (static test enforces).
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update

from pilot import models as m
from pilot.identity import Principal
from pilot.policy import NotFound

INVITE_TTL_DAYS = 7


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _env_flag(name: str) -> bool:
    import os
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _row(table, **kw):
    return {c.name: kw[c.name] for c in table.c}


def _get_user_by_identity(sess, issuer: str, subject: str):
    return sess.execute(
        select(m.users).where(m.users.c.issuer == issuer,
                              m.users.c.subject == subject)).mappings().first()


def _get_user(sess, user_id: str):
    return sess.execute(
        select(m.users).where(m.users.c.user_id == user_id)).mappings().first()


def _audit(sess, principal: Principal | None, action: str,
           target_type: str = "", target_id: str = "", detail: dict | None = None,
           org_id: str | None = None):
    """Audit rows NEVER contain financial values, transcripts or tokens."""
    sess.execute(m.audit_log.insert().values(
        actor_user_id=principal.user_id if principal else None,
        actor_role=principal.role_family if principal else None,
        organisation_id=org_id,
        target_type=target_type, target_id=target_id, action=action,
        detail_json=json.dumps(detail or {}, default=str)))


class Repo:
    """Session-bound repository. Construct per-request:
        with db.session() as s: repo = Repo(s)"""

    def __init__(self, sess):
        self.s = sess

    @staticmethod
    def _check_active(principal: Principal) -> None:
        """Disabled accounts are denied on every repository call, not just
        at login — account_status is re-checked each rerun."""
        if not principal.is_active:
            from pilot.policy import Forbidden
            raise Forbidden("Account is disabled.")

    # ---------------------------------------------------------- users

    def upsert_user(self, principal_identity, role_family: str) -> dict:
        """Create or fetch the user row for a validated identity.
        `principal_identity` is a pilot.identity.Identity."""
        row = _get_user_by_identity(self.s, principal_identity.issuer,
                                    principal_identity.subject)
        if row:
            return dict(row)
        uid = str(__import__("uuid").uuid4())
        vals = dict(user_id=uid, issuer=principal_identity.issuer,
                    subject=principal_identity.subject,
                    email=(principal_identity.email or "").strip().lower(),
                    email_verified=principal_identity.email_verified,
                    name=principal_identity.name,
                    role_family=role_family, account_status="active",
                    created_at=_now(), updated_at=_now())
        self.s.execute(m.users.insert().values(**vals))
        _audit(self.s, None, "user_created",
               target_type="user", target_id=uid,
               detail={"role_family": role_family})
        return vals

    def get_principal(self, user_id: str) -> Principal | None:
        """Rebuild a Principal from the DB — account_status is always fresh."""
        row = _get_user(self.s, user_id)
        if not row:
            return None
        mems = self.s.execute(
            select(m.memberships.c.organisation_id,
                   m.memberships.c.role, m.memberships.c.org_wide)
            .where(m.memberships.c.user_id == user_id,
                   m.memberships.c.status == "active")).all()
        return Principal(
            user_id=row["user_id"], issuer=row["issuer"],
            subject=row["subject"], email=row["email"],
            role_family=row["role_family"],
            account_status=row["account_status"],
            memberships={r[0]: {"role": r[1], "org_wide": bool(r[2])}
                         for r in mems})

    def require_active(self, principal: Principal) -> None:
        fresh = self.get_principal(principal.user_id)
        if fresh is None or not fresh.is_active:
            from pilot.policy import Forbidden
            raise Forbidden("This account is disabled.")

    def set_account_status(self, actor: Principal, user_id: str,
                           status: str) -> None:
        self._check_active(actor)
        if actor.role_family != "platform_admin":
            from pilot.policy import Forbidden
            raise Forbidden("Only platform_admin may change account status.")
        self.s.execute(update(m.users).where(m.users.c.user_id == user_id)
                       .values(account_status=status, updated_at=_now()))
        _audit(self.s, actor, "account_status_changed",
               target_type="user", target_id=user_id,
               detail={"status": status})

    def platform_admin_exists(self) -> bool:
        return self.s.execute(
            select(m.users.c.user_id)
            .where(m.users.c.role_family == "platform_admin")
            .limit(1)).first() is not None

    def user_display(self, user_id: str) -> tuple[str, str]:
        row = self.s.execute(
            select(m.users.c.name, m.users.c.email)
            .where(m.users.c.user_id == user_id)).first()
        return (row[0] or "", row[1] or "") if row else ("", "")

    def list_users(self, actor: Principal) -> list[dict]:
        self._check_active(actor)
        if actor.role_family != "platform_admin":
            from pilot.policy import Forbidden
            raise Forbidden("Only platform_admin may list users.")
        return [dict(r) for r in self.s.execute(select(m.users)).mappings()]

    # --------------------------------------------------- merchant profile

    def upsert_merchant_profile(self, principal: Principal, data: dict) -> dict:
        self._check_active(principal)
        if principal.role_family != "merchant":
            from pilot.policy import Forbidden
            raise Forbidden("Only merchant accounts have profiles.")
        row = self.s.execute(select(m.merchant_profiles)
                             .where(m.merchant_profiles.c.user_id
                                    == principal.user_id)).mappings().first()
        if row:
            self.s.execute(update(m.merchant_profiles)
                           .where(m.merchant_profiles.c.merchant_id
                                  == row["merchant_id"]).values(**data))
            return {**dict(row), **data}
        vals = dict(merchant_id=str(__import__("uuid").uuid4()),
                    user_id=principal.user_id, created_at=_now(), **data)
        self.s.execute(m.merchant_profiles.insert().values(**vals))
        _audit(self.s, principal, "profile_saved",
               target_type="merchant_profile", target_id=vals["merchant_id"])
        return vals

    def get_merchant_profile(self, principal: Principal) -> dict | None:
        self._check_active(principal)
        row = self.s.execute(select(m.merchant_profiles)
                             .where(m.merchant_profiles.c.user_id
                                    == principal.user_id)).mappings().first()
        return dict(row) if row else None

    # ---------------------------------------------------------- orgs

    def _require_org_admin(self, actor: Principal, org_id: str) -> None:
        """Org-management actions require an org_admin membership in THAT
        organisation. platform_admin is deliberately NOT accepted: org
        administration is the org_admin's job — platform_admin only creates
        organisations and invitations."""
        self._check_active(actor)
        self.get_organisation(actor, org_id)  # NotFound for non-members
        mem = actor.memberships.get(org_id)
        if not mem or mem.get("role") != "org_admin":
            from pilot.policy import Forbidden
            raise Forbidden(
                "Requires org_admin membership in this organisation.")

    def create_organisation(self, actor: Principal, name: str,
                            org_type: str = "lender") -> dict:
        self._check_active(actor)
        if actor.role_family != "platform_admin":
            from pilot.policy import Forbidden
            raise Forbidden("Only platform_admin may create organisations.")
        vals = dict(organisation_id=str(__import__("uuid").uuid4()),
                    name=name, type=org_type, status="active",
                    created_at=_now())
        self.s.execute(m.organisations.insert().values(**vals))
        _audit(self.s, actor, "org_created",
               target_type="organisation", target_id=vals["organisation_id"])
        return vals

    def get_organisation(self, actor: Principal, org_id: str) -> dict:
        self._check_active(actor)
        row = self.s.execute(select(m.organisations)
                             .where(m.organisations.c.organisation_id
                                    == org_id)).mappings().first()
        if not row:
            raise NotFound("Organisation")
        if actor.role_family == "platform_admin":
            return dict(row)
        if org_id not in actor.memberships:
            raise NotFound("Organisation")
        return dict(row)

    def get_shareable_org(self, org_id: str) -> dict:
        """Minimal public view of an ACTIVE org — used when a merchant picks
        a share target. No member data exposed."""
        row = self.s.execute(select(m.organisations.c.organisation_id,
                                    m.organisations.c.name,
                                    m.organisations.c.type,
                                    m.organisations.c.status)
                             .where(m.organisations.c.organisation_id == org_id,
                                    m.organisations.c.status == "active")
                             ).mappings().first()
        if not row:
            raise NotFound("Organisation")
        return dict(row)

    def list_shareable_orgs(self) -> list[dict]:
        return [dict(r) for r in self.s.execute(
            select(m.organisations.c.organisation_id, m.organisations.c.name,
                   m.organisations.c.type)
            .where(m.organisations.c.status == "active")).mappings()]

    def list_organisations(self, actor: Principal) -> list[dict]:
        self._check_active(actor)
        if actor.role_family == "platform_admin":
            return [dict(r) for r in self.s.execute(select(m.organisations))
                    .mappings()]
        ids = list(actor.memberships)
        if not ids:
            return []
        return [dict(r) for r in self.s.execute(
            select(m.organisations).where(
                m.organisations.c.organisation_id.in_(ids))).mappings()]

    # ------------------------------------------------------- memberships

    def add_membership(self, actor: Principal, org_id: str, user_id: str,
                       role: str, org_wide: bool = False) -> dict:
        self._require_org_admin(actor, org_id)
        target = _get_user(self.s, user_id)
        if not target:
            raise NotFound("User")
        if target["role_family"] not in {"lender", "org_admin"}:
            from pilot.policy import Forbidden
            raise Forbidden("Memberships are only for lender/org_admin roles.")
        existing = self.s.execute(
            select(m.memberships).where(
                m.memberships.c.organisation_id == org_id,
                m.memberships.c.user_id == user_id)).mappings().first()
        if existing:
            # Nobody can change their OWN role or org_wide flag.
            if user_id == actor.user_id and (
                    role != existing["role"]
                    or org_wide != bool(existing["org_wide"])):
                from pilot.policy import Forbidden
                raise Forbidden(
                    "Cannot change your own role or org-wide access.")
            self.s.execute(update(m.memberships)
                           .where(m.memberships.c.membership_id
                                  == existing["membership_id"])
                           .values(role=role, org_wide=org_wide,
                                   status="active"))
            return {**dict(existing), "role": role, "org_wide": org_wide}
        if user_id == actor.user_id:
            from pilot.policy import Forbidden
            raise Forbidden("Cannot modify your own membership.")
        return self._insert_membership(org_id, user_id, role, org_wide,
                                       actor=actor)

    def _insert_membership(self, org_id: str, user_id: str, role: str,
                           org_wide: bool, actor: Principal | None = None,
                           audit: bool = True) -> dict:
        vals = dict(membership_id=str(__import__("uuid").uuid4()),
                    organisation_id=org_id, user_id=user_id, role=role,
                    org_wide=org_wide, status="active", created_at=_now())
        self.s.execute(m.memberships.insert().values(**vals))
        if audit:
            _audit(self.s, actor, "membership_added",
                   target_type="membership",
                   target_id=vals["membership_id"], org_id=org_id,
                   detail={"user_id": user_id, "role": role})
        return vals

    def list_members(self, actor: Principal, org_id: str) -> list[dict]:
        self._require_org_admin(actor, org_id)
        rows = self.s.execute(
            select(m.memberships, m.users.c.email, m.users.c.name,
                   m.users.c.role_family)
            .select_from(m.memberships.join(m.users,
                          m.memberships.c.user_id == m.users.c.user_id))
            .where(m.memberships.c.organisation_id == org_id,
                   m.memberships.c.status == "active")).mappings().all()
        return [dict(r) for r in rows]

    # ------------------------------------------------------- invitations

    def create_invitation(self, actor: Principal, org_id: str, email: str,
                          proposed_role: str) -> dict:
        self._check_active(actor)
        self.get_organisation(actor, org_id)
        # org_admin of THIS org, or platform_admin (bootstrap path — an org
        # may have no org_admin yet).
        mem = actor.memberships.get(org_id)
        if actor.role_family != "platform_admin" and (
                not mem or mem.get("role") != "org_admin"):
            from pilot.policy import Forbidden
            raise Forbidden(
                "Requires org_admin membership in this organisation.")
        if proposed_role not in {"lender", "org_admin"}:
            from pilot.policy import Forbidden
            raise Forbidden("Invalid proposed role.")
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        vals = dict(invitation_id=str(__import__("uuid").uuid4()),
                    email=email.strip().lower(), organisation_id=org_id,
                    proposed_role=proposed_role, token_hash=token_hash,
                    expires_at=_now() + timedelta(days=INVITE_TTL_DAYS),
                    status="pending", created_at=_now())
        self.s.execute(m.invitations.insert().values(**vals))
        _audit(self.s, actor, "invitation_created",
               target_type="invitation",
               target_id=vals["invitation_id"], org_id=org_id,
               detail={"email": vals["email"], "role": proposed_role})
        # Raw token is returned ONCE to the caller; only the hash is stored.
        return {**vals, "raw_token": token}

    def _merchant_account_has_content(self, user_id: str) -> bool:
        """True if the account owns cases or has a merchant profile — such
        an account may NOT be converted to a lender family by invitation."""
        if self.s.execute(select(m.merchant_profiles.c.merchant_id)
                          .where(m.merchant_profiles.c.user_id == user_id)
                          .limit(1)).first() is not None:
            return True
        return self.s.execute(select(m.cases.c.case_id)
                              .where(m.cases.c.owner_user_id == user_id)
                              .limit(1)).first() is not None

    def pending_invitations(self, principal: Principal) -> list[dict]:
        """Pending, unexpired invitations addressed to THIS account's email.
        Returns display fields only — never the token or its hash."""
        self._check_active(principal)
        rows = self.s.execute(
            select(m.invitations, m.organisations.c.name.label("org_name"))
            .select_from(m.invitations.join(
                m.organisations,
                m.invitations.c.organisation_id
                == m.organisations.c.organisation_id))
            .where(m.invitations.c.email == principal.email,
                   m.invitations.c.status == "pending")).mappings().all()
        now = _now()
        out = []
        for r in rows:
            exp = r["expires_at"]
            exp = exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
            if exp < now:
                continue
            out.append({"invitation_id": r["invitation_id"],
                        "org_name": r["org_name"],
                        "proposed_role": r["proposed_role"],
                        "expires_at": exp.isoformat()})
        return out

    def _invitation_by_token(self, token: str) -> dict | None:
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        row = self.s.execute(select(m.invitations).where(
            m.invitations.c.token_hash == token_hash)).mappings().first()
        return dict(row) if row else None

    def accept_invitation(self, principal: Principal, token: str) -> dict:
        self._check_active(principal)
        inv = self._invitation_by_token(token)
        if not inv or inv["status"] != "pending":
            raise NotFound("Invitation")
        if inv["expires_at"].tzinfo is None:
            exp = inv["expires_at"].replace(tzinfo=timezone.utc)
        else:
            exp = inv["expires_at"]
        if exp < _now():
            self.s.execute(update(m.invitations)
                           .where(m.invitations.c.invitation_id
                                  == inv["invitation_id"])
                           .values(status="expired"))
            raise NotFound("Invitation")
        if (principal.email or "").strip().lower() != inv["email"]:
            raise NotFound("Invitation")  # same NotFound: no probing
        # Role-family rules:
        # - lender/org_admin accounts accept into their existing family.
        # - a MERCHANT account may be converted to the invited family ONLY
        #   if it is brand-new and empty (no cases, no merchant profile).
        # - anything else (platform_admin, non-empty merchant) is refused.
        if principal.role_family == "merchant":
            if self._merchant_account_has_content(principal.user_id):
                from pilot.policy import Forbidden
                raise Forbidden(
                    "This account already has cases or a profile; "
                    "it cannot accept an invitation.")
            self.s.execute(update(m.users)
                           .where(m.users.c.user_id == principal.user_id)
                           .values(role_family=inv["proposed_role"],
                                   updated_at=_now()))
            _audit(self.s, principal, "role_family_converted",
                   target_type="user", target_id=principal.user_id,
                   detail={"to": inv["proposed_role"],
                           "via": "invitation"})
            principal = self.get_principal(principal.user_id)
        elif principal.role_family not in {"lender", "org_admin"}:
            from pilot.policy import Forbidden
            raise Forbidden("This account type cannot accept this invitation.")
        # The invitation itself is the authorisation — the invitee is not
        # (yet) an org member, so bypass the admin membership path.
        existing = self.s.execute(
            select(m.memberships).where(
                m.memberships.c.organisation_id == inv["organisation_id"],
                m.memberships.c.user_id == principal.user_id)).mappings().first()
        if not existing:
            self._insert_membership(inv["organisation_id"], principal.user_id,
                                    inv["proposed_role"], org_wide=False,
                                    actor=principal)
        self.s.execute(update(m.invitations)
                       .where(m.invitations.c.invitation_id
                              == inv["invitation_id"])
                       .values(status="accepted", used_at=_now()))
        _audit(self.s, principal, "invitation_accepted",
               target_type="invitation",
               target_id=inv["invitation_id"],
               org_id=inv["organisation_id"])
        return inv

    # ---------------------------------------------------------- consents

    def grant_consent(self, principal: Principal, consent_type: str,
                      policy_version: str, case_id: str | None = None) -> dict:
        self._check_active(principal)
        if consent_type not in {"account_terms", "ai_processing",
                                "case_sharing", "contact_sharing"}:
            from pilot.policy import Forbidden
            raise Forbidden("Unknown consent type.")
        if case_id is not None:
            # case-scoped consent may only be granted by the case owner —
            # a foreign/invisible case_id gets the same NotFound.
            self._merchant_own_case(principal, case_id)
        vals = dict(consent_id=str(__import__("uuid").uuid4()),
                    user_id=principal.user_id, case_id=case_id,
                    consent_type=consent_type, policy_version=policy_version,
                    granted_at=_now())
        self.s.execute(m.consents.insert().values(**vals))
        _audit(self.s, principal, "consent_granted",
               target_type="consent", target_id=vals["consent_id"],
               detail={"type": consent_type, "version": policy_version})
        return vals

    def withdraw_consent(self, principal: Principal, consent_id: str,
                         case_id: str | None = None) -> None:
        self._check_active(principal)
        row = self.s.execute(select(m.consents).where(
            m.consents.c.consent_id == consent_id,
            m.consents.c.user_id == principal.user_id)).mappings().first()
        if not row:
            raise NotFound("Consent")
        if row["case_id"] is not None:
            # withdrawing case-scoped consent still requires owning the
            # case — a stale/foreign case_id gets the same NotFound.
            self._merchant_own_case(principal, row["case_id"])
        self.s.execute(update(m.consents)
                       .where(m.consents.c.consent_id == consent_id)
                       .values(withdrawn_at=_now()))
        _audit(self.s, principal, "consent_withdrawn",
               target_type="consent", target_id=consent_id,
               detail={"type": row["consent_type"]})

    def has_consent(self, user_id: str, consent_type: str,
                    case_id: str | None = None) -> bool:
        """Active (not withdrawn) consent of the given type. For
        case-scoped types, a case-level consent OR an account-level one
        counts (case_id NULL matches any case of that type)."""
        q = select(m.consents.c.consent_id).where(
            m.consents.c.user_id == user_id,
            m.consents.c.consent_type == consent_type,
            m.consents.c.withdrawn_at.is_(None))
        if case_id is not None:
            q = q.where((m.consents.c.case_id == case_id)
                        | (m.consents.c.case_id.is_(None)))
        else:
            q = q.where(m.consents.c.case_id.is_(None))
        return self.s.execute(q.limit(1)).first() is not None

    # ------------------------------------------------------------ cases

    def _visible_case(self, principal: Principal, case_id: str) -> dict:
        self._check_active(principal)
        """Fetch a case the principal may see, else NotFound."""
        row = self.s.execute(select(m.cases).where(
            m.cases.c.case_id == case_id)).mappings().first()
        if not row:
            raise NotFound("Case")
        c = dict(row)
        if principal.role_family == "merchant":
            if c["owner_user_id"] != principal.user_id:
                raise NotFound("Case")
            return c
        if principal.role_family == "platform_admin":
            return c
        # lender / org_admin: must be shared with one of their orgs and
        # (assigned to them OR org-wide membership)
        org_id = c.get("shared_with_org_id")
        if not org_id or org_id not in principal.memberships:
            raise NotFound("Case")
        mem = principal.memberships[org_id]
        if mem.get("role") == "org_admin":
            return c
        if c.get("assigned_lender_user_id") == principal.user_id:
            return c
        if mem.get("org_wide"):
            return c
        raise NotFound("Case")

    def create_case(self, principal: Principal, lang: str = "en") -> dict:
        self._check_active(principal)
        if principal.role_family != "merchant":
            from pilot.policy import Forbidden
            raise Forbidden("Only merchants create cases.")
        profile = self.get_merchant_profile(principal)
        vals = dict(case_id=str(__import__("uuid").uuid4()),
                    owner_user_id=principal.user_id,
                    merchant_id=profile["merchant_id"] if profile else None,
                    lang=lang, status="draft", created_at=_now(),
                    updated_at=_now())
        self.s.execute(m.cases.insert().values(**vals))
        _audit(self.s, principal, "case_created",
               target_type="case", target_id=vals["case_id"])
        return vals

    def get_case(self, principal: Principal, case_id: str) -> dict:
        c = self._visible_case(principal, case_id)
        if c.get("merchant_id"):
            prof = self.s.execute(select(m.merchant_profiles).where(
                m.merchant_profiles.c.merchant_id == c["merchant_id"])
                ).mappings().first()
            if prof:
                p = dict(prof)
                # platform_admin gets case metadata only — no profile PII
                if principal.role_family == "platform_admin":
                    c["merchant_profile"] = {"redacted": True}
                else:
                    # merchant contact is consent-gated for non-owner viewers
                    if not (principal.role_family == "merchant"
                            and c["owner_user_id"] == principal.user_id):
                        if not self.has_consent(c["owner_user_id"],
                                                "contact_sharing",
                                                case_id=case_id):
                            p.pop("contact", None)
                    c["merchant_profile"] = p
        return c

    def list_cases(self, principal: Principal) -> list[dict]:
        self._check_active(principal)
        if principal.role_family == "merchant":
            return [dict(r) for r in self.s.execute(
                select(m.cases).where(m.cases.c.owner_user_id
                                      == principal.user_id)
                .order_by(m.cases.c.updated_at.desc())).mappings()]
        if principal.role_family == "platform_admin":
            return [dict(r) for r in self.s.execute(
                select(m.cases).order_by(m.cases.c.updated_at.desc()))
                .mappings()]
        org_ids = list(principal.memberships)
        if not org_ids:
            return []
        rows = [dict(r) for r in self.s.execute(
            select(m.cases).where(m.cases.c.shared_with_org_id.in_(org_ids))
            .order_by(m.cases.c.updated_at.desc())).mappings()]
        # apply the same visibility rule as _visible_case: org_admin sees
        # all org cases; a lender sees assigned cases or all if org_wide.
        out = []
        for c in rows:
            mem = principal.memberships.get(c["shared_with_org_id"], {})
            if mem.get("role") == "org_admin" or mem.get("org_wide") \
                    or c.get("assigned_lender_user_id") == principal.user_id:
                out.append(c)
        return out

    def update_case(self, principal: Principal, case_id: str,
                    **fields) -> dict:
        c = self.get_case(principal, case_id)
        if principal.role_family == "merchant":
            allowed = {"lang", "status"}
        elif principal.role_family in {"lender", "org_admin"}:
            allowed = {"status", "assigned_lender_user_id"}
        else:
            # platform_admin: legal_hold only — no workflow/content writes
            allowed = {"legal_hold"}
        bad = set(fields) - allowed
        if bad:
            from pilot.policy import Forbidden
            raise Forbidden(f"Cannot update fields: {sorted(bad)}")
        if "assigned_lender_user_id" in fields and \
                principal.role_family not in {"org_admin", "platform_admin"}:
            from pilot.policy import Forbidden
            raise Forbidden("Only org_admin/platform_admin assign lenders.")
        new_assignee = fields.get("assigned_lender_user_id")
        if new_assignee is not None:
            # the assignee must be an ACTIVE lender-family member of the
            # org this case is shared with — validate BEFORE writing so a
            # rejected reassignment leaves the previous assignee intact.
            org_id = c.get("shared_with_org_id")
            target = _get_user(self.s, new_assignee)
            mem = self.s.execute(
                select(m.memberships).where(
                    m.memberships.c.organisation_id == org_id,
                    m.memberships.c.user_id == new_assignee,
                    m.memberships.c.status == "active")).mappings().first() \
                if org_id else None
            if not org_id or not target or not mem or \
                    target["role_family"] not in {"lender", "org_admin"} or \
                    target["account_status"] != "active":
                from pilot.policy import Forbidden
                raise Forbidden(
                    "Assignee must be an active lender member of the "
                    "organisation this case is shared with.")
        fields["updated_at"] = _now()
        self.s.execute(update(m.cases).where(m.cases.c.case_id == case_id)
                       .values(**fields))
        _audit(self.s, principal, "case_updated",
               target_type="case", target_id=case_id,
               detail={k: str(v) for k, v in fields.items()
                       if k != "updated_at"})
        return self.get_case(principal, case_id)

    def share_case(self, principal: Principal, case_id: str, org_id: str,
                   consent: dict) -> dict:
        """Merchant submits a case to an org with per-case consent."""
        c = self.get_case(principal, case_id)
        if principal.role_family != "merchant" or c["owner_user_id"] \
                != principal.user_id:
            raise NotFound("Case")
        org = self.get_shareable_org(org_id)
        self.s.execute(update(m.cases).where(m.cases.c.case_id == case_id)
                       .values(shared_with_org_id=org_id,
                               sharing_consent_id=consent["consent_id"],
                               status="submitted", updated_at=_now()))
        _audit(self.s, principal, "case_shared",
               target_type="case", target_id=case_id, org_id=org_id)
        return self.get_case(principal, case_id)

    def withdraw_sharing(self, principal: Principal, case_id: str) -> dict:
        c = self.get_case(principal, case_id)
        if principal.role_family != "merchant" \
                or c["owner_user_id"] != principal.user_id:
            raise NotFound("Case")
        if c.get("sharing_consent_id"):
            self.withdraw_consent(principal, c["sharing_consent_id"],
                                  case_id=case_id)
        self.s.execute(update(m.cases).where(m.cases.c.case_id == case_id)
                       .values(shared_with_org_id=None,
                               sharing_consent_id=None,
                               status="draft", updated_at=_now()))
        _audit(self.s, principal, "sharing_withdrawn",
               target_type="case", target_id=case_id)
        return self.get_case(principal, case_id)

    # ------------------------------------------------------- documents

    def _case_owned(self, principal: Principal, case_id: str) -> dict:
        # platform_admin has no financial-content access in Phase A
        # (users/orgs/audit only); case content functions deny them the
        # same NotFound as a foreign id so nothing can be probed.
        if principal.role_family == "platform_admin":
            raise NotFound("Case")
        # org_admin defaults to case METADATA only (get_case/list_cases);
        # facts, turns, memos and documents require the explicit opt-in
        # ORG_ADMIN_CAN_VIEW_CONTENT=true.
        if principal.role_family == "org_admin" and not _env_flag(
                "ORG_ADMIN_CAN_VIEW_CONTENT"):
            raise NotFound("Case")
        return self.get_case(principal, case_id)  # visibility-checked

    def _merchant_own_case(self, principal: Principal, case_id: str) -> dict:
        """Only the merchant who owns the case may write interview state,
        facts, memos or documents to it."""
        c = self._case_owned(principal, case_id)
        if principal.role_family != "merchant" \
                or c["owner_user_id"] != principal.user_id:
            raise NotFound("Case")
        return c

    def find_document_by_sha(self, principal: Principal, case_id: str,
                             sha256: str) -> dict | None:
        self._case_owned(principal, case_id)
        row = self.s.execute(select(m.documents).where(
            m.documents.c.case_id == case_id,
            m.documents.c.sha256 == sha256,
            m.documents.c.deleted_at.is_(None))).mappings().first()
        return dict(row) if row else None

    def add_document(self, principal: Principal, case_id: str, *,
                     storage_key: str, sha256: str, size: int,
                     detected_mime: str, filename_meta: str,
                     kind: str = "document",
                     extraction: dict | None = None) -> dict:
        self._merchant_own_case(principal, case_id)
        existing = self.find_document_by_sha(principal, case_id, sha256)
        if existing:
            return existing  # dedupe by (case, sha256)
        vals = dict(document_id=str(__import__("uuid").uuid4()),
                    case_id=case_id, owner_user_id=principal.user_id,
                    storage_key=storage_key, sha256=sha256, size=size,
                    detected_mime=detected_mime,
                    original_filename_meta=filename_meta, kind=kind,
                    extraction_json=json.dumps(extraction or {},
                                               ensure_ascii=False, default=str),
                    uploaded_at=_now())
        self.s.execute(m.documents.insert().values(**vals))
        _audit(self.s, principal, "document_uploaded",
               target_type="document", target_id=vals["document_id"],
               detail={"size": size, "mime": detected_mime})
        return vals

    def get_document(self, principal: Principal, document_id: str) -> dict:
        row = self.s.execute(select(m.documents).where(
            m.documents.c.document_id == document_id,
            m.documents.c.deleted_at.is_(None))).mappings().first()
        if not row:
            raise NotFound("Document")
        d = dict(row)
        # authorise via the owning case's visibility rules
        self._case_owned(principal, d["case_id"])
        return d

    def list_documents(self, principal: Principal, case_id: str) -> list[dict]:
        self._case_owned(principal, case_id)
        return [dict(r) for r in self.s.execute(
            select(m.documents).where(m.documents.c.case_id == case_id,
                                      m.documents.c.deleted_at.is_(None))
            .order_by(m.documents.c.uploaded_at)).mappings()]

    def document_extractions(self, principal: Principal,
                             case_id: str) -> list[dict]:
        """Stored read_document() outputs for reconciliation's document
        rules (duplicate detection etc.)."""
        self._case_owned(principal, case_id)
        rows = self.s.execute(
            select(m.documents.c.extraction_json)
            .where(m.documents.c.case_id == case_id,
                   m.documents.c.deleted_at.is_(None))).scalars().all()
        out = []
        for r in rows:
            try:
                out.append(json.loads(r or "{}"))
            except json.JSONDecodeError:
                continue
        return out

    def mark_document_deleted(self, principal: Principal,
                              document_id: str) -> dict:
        d = self.get_document(principal, document_id)
        # only the owning merchant may delete a document
        if principal.role_family != "merchant" \
                or d["owner_user_id"] != principal.user_id:
            raise NotFound("Document")
        self.s.execute(update(m.documents)
                       .where(m.documents.c.document_id == document_id)
                       .values(deleted_at=_now()))
        _audit(self.s, principal, "document_deleted",
               target_type="document", target_id=document_id)
        return d

    # ------------------------------------------------- turns / facts / memos

    def add_turn(self, principal: Principal, case_id: str, turn: dict) -> dict:
        self._merchant_own_case(principal, case_id)
        vals = dict(turn_id=str(__import__("uuid").uuid4()), case_id=case_id,
                    seq=turn.get("seq"), slot=turn.get("slot"),
                    question=turn.get("question"),
                    answer_text=turn.get("answer_text"),
                    status=turn.get("status"), fact_id=turn.get("fact_id"),
                    note=turn.get("note", ""), ts=_now())
        self.s.execute(m.case_turns.insert().values(**vals))
        _audit(self.s, principal, "turn_added",
               target_type="case", target_id=case_id,
               detail={"seq": turn.get("seq"), "slot": turn.get("slot"),
                       "status": turn.get("status")})
        return vals

    def turns(self, principal: Principal, case_id: str) -> list[dict]:
        self._case_owned(principal, case_id)
        return [dict(r) for r in self.s.execute(
            select(m.case_turns).where(m.case_turns.c.case_id == case_id)
            .order_by(m.case_turns.c.seq, m.case_turns.c.ts)).mappings()]

    def save_facts(self, principal: Principal, case_id: str,
                   facts: list) -> int:
        """Append engine Fact objects not already stored (append-only).
        Merchant-owner only: lenders can never write facts."""
        self._merchant_own_case(principal, case_id)
        added = 0
        for f in facts:
            exists = self.s.execute(select(m.case_facts.c.fact_id).where(
                m.case_facts.c.case_id == case_id,
                m.case_facts.c.fact_id == f.id)).first()
            if exists:
                continue
            self.s.execute(m.case_facts.insert().values(
                case_id=case_id, fact_id=f.id,
                fact_json=json.dumps(f.to_dict(), ensure_ascii=False,
                                     default=str)))
            added += 1
        if added:
            _audit(self.s, principal, "facts_added",
                   target_type="case", target_id=case_id,
                   detail={"count": added})
        return added

    def facts(self, principal: Principal, case_id: str) -> list[dict]:
        self._case_owned(principal, case_id)
        rows = self.s.execute(
            select(m.case_facts.c.fact_json)
            .where(m.case_facts.c.case_id == case_id)
            .order_by(m.case_facts.c.ts)).scalars().all()
        return [json.loads(r) for r in rows]

    def save_memo(self, principal: Principal, case_id: str, version: str,
                  memo: dict) -> dict:
        self._merchant_own_case(principal, case_id)
        vals = dict(memo_id=str(__import__("uuid").uuid4()), case_id=case_id,
                    version=version,
                    memo_json=json.dumps(memo, ensure_ascii=False,
                                         default=str),
                    created_by=principal.user_id, ts=_now())
        self.s.execute(m.memo_versions.insert().values(**vals))
        _audit(self.s, principal, "memo_saved",
               target_type="case", target_id=case_id,
               detail={"version": version})
        return vals

    def memos(self, principal: Principal, case_id: str) -> list[dict]:
        self._case_owned(principal, case_id)
        rows = self.s.execute(
            select(m.memo_versions).where(m.memo_versions.c.case_id == case_id)
            .order_by(m.memo_versions.c.ts)).mappings().all()
        return [{"memo_id": r["memo_id"], "version": r["version"],
                 "ts": r["ts"].isoformat() if r["ts"] else None,
                 "memo": json.loads(r["memo_json"])} for r in rows]

    # ------------------------------------------------------ notes/decisions

    def add_lender_note(self, principal: Principal, case_id: str,
                        note: str) -> dict:
        if principal.role_family == "platform_admin":
            raise NotFound("Case")
        c = self._visible_case(principal, case_id)
        if principal.role_family not in {"lender", "org_admin"}:
            from pilot.policy import Forbidden
            raise Forbidden("Only lenders may add review notes.")
        org_id = c.get("shared_with_org_id") or ""
        vals = dict(note_id=str(__import__("uuid").uuid4()), case_id=case_id,
                    author_user_id=principal.user_id,
                    organisation_id=org_id, note=note, ts=_now())
        self.s.execute(m.lender_notes.insert().values(**vals))
        _audit(self.s, principal, "lender_note_added",
               target_type="case", target_id=case_id, org_id=org_id or None)
        return vals

    def lender_notes(self, principal: Principal, case_id: str) -> list[dict]:
        if principal.role_family == "platform_admin":
            raise NotFound("Case")
        c = self._visible_case(principal, case_id)
        if principal.role_family == "merchant":
            from pilot.policy import Forbidden
            raise Forbidden("Merchants cannot read lender notes.")
        return [dict(r) for r in self.s.execute(
            select(m.lender_notes).where(m.lender_notes.c.case_id == case_id)
            .order_by(m.lender_notes.c.ts)).mappings()]

    def record_decision(self, principal: Principal, case_id: str,
                        decision: str, reason_code: str = "",
                        note: str = "", memo_version_id: str | None = None
                        ) -> dict:
        if principal.role_family == "platform_admin":
            raise NotFound("Case")
        c = self._visible_case(principal, case_id)
        if principal.role_family not in {"lender", "org_admin"}:
            from pilot.policy import Forbidden
            raise Forbidden("Only lenders may record decisions.")
        if decision not in {"approve", "decline", "more_info", "escalate"}:
            from pilot.policy import Forbidden
            raise Forbidden("Invalid decision.")
        vals = dict(decision_id=str(__import__("uuid").uuid4()),
                    case_id=case_id, author_user_id=principal.user_id,
                    organisation_id=c.get("shared_with_org_id") or "",
                    memo_version_id=memo_version_id, decision=decision,
                    reason_code=reason_code, note=note, ts=_now())
        self.s.execute(m.decisions.insert().values(**vals))
        self.s.execute(update(m.cases).where(m.cases.c.case_id == case_id)
                       .values(status="completed" if decision == "approve"
                               else "under_review", updated_at=_now()))
        _audit(self.s, principal, "decision_recorded",
               target_type="case", target_id=case_id,
               org_id=vals["organisation_id"] or None,
               detail={"decision": decision, "reason_code": reason_code})
        return vals

    def decisions(self, principal: Principal, case_id: str) -> list[dict]:
        if principal.role_family == "platform_admin":
            raise NotFound("Case")
        c = self._visible_case(principal, case_id)
        if principal.role_family == "merchant":
            from pilot.policy import Forbidden
            raise Forbidden("Merchants cannot read lender decisions.")
        return [dict(r) for r in self.s.execute(
            select(m.decisions).where(m.decisions.c.case_id == case_id)
            .order_by(m.decisions.c.ts)).mappings()]

    # ------------------------------------------------------------- usage

    def consume_quota(self, principal: Principal, kind: str,
                      limit: int) -> bool:
        self._check_active(principal)
        """Increment today's counter for (user, kind); False if over limit."""
        day = _now().date().isoformat()
        row = self.s.execute(select(m.ai_usage).where(
            m.ai_usage.c.user_id == principal.user_id,
            m.ai_usage.c.day == day, m.ai_usage.c.kind == kind)
            ).mappings().first()
        if row and row["count"] >= limit:
            return False
        if row:
            self.s.execute(update(m.ai_usage)
                           .where(m.ai_usage.c.usage_id == row["usage_id"])
                           .values(count=row["count"] + 1))
        else:
            self.s.execute(m.ai_usage.insert().values(
                usage_id=str(__import__("uuid").uuid4()),
                user_id=principal.user_id, day=day, kind=kind, count=1))
        return True

    # -------------------------------------------------------------- audit

    def audit_entries(self, actor: Principal, *, target_type: str = "",
                      target_id: str = "", limit: int = 500) -> list[dict]:
        self._check_active(actor)
        if actor.role_family != "platform_admin":
            from pilot.policy import Forbidden
            raise Forbidden("Only platform_admin may read the audit log.")
        q = select(m.audit_log).order_by(m.audit_log.c.ts.desc()).limit(limit)
        if target_type:
            q = q.where(m.audit_log.c.target_type == target_type)
        if target_id:
            q = q.where(m.audit_log.c.target_id == target_id)
        return [dict(r) for r in self.s.execute(q).mappings()]

    # --------------------------------------------------- deletion/export

    def _scrub_case_documents(self, case_id: str) -> int:
        """Clear filename metadata, sha256 and extraction payloads from ALL
        document rows of a case (deleted or not). sha256 is non-nullable and
        unique per case, so each row gets a non-financial tombstone hash of
        its own document_id. Returns rows touched."""
        rows = self.s.execute(
            select(m.documents.c.document_id)
            .where(m.documents.c.case_id == case_id)).all()
        for (doc_id,) in rows:
            tomb = hashlib.sha256(f"deleted:{doc_id}".encode()).hexdigest()
            self.s.execute(update(m.documents)
                           .where(m.documents.c.document_id == doc_id)
                           .values(deleted_at=func.coalesce(
                               m.documents.c.deleted_at, _now()),
                               original_filename_meta="",
                               sha256=tomb, extraction_json="{}"))
        return len(rows)

    def redact_case(self, principal: Principal, case_id: str) -> dict:
        """Deletion request: revoke sharing, redact financial content, clear
        document metadata, keep non-financial tombstones. Caller must have
        already removed stored files and checked legal_hold."""
        c = self.get_case(principal, case_id)
        if c.get("legal_hold"):
            from pilot.policy import Forbidden
            raise Forbidden("Case is under legal hold; deletion is blocked.")
        if principal.role_family != "merchant" \
                or c["owner_user_id"] != principal.user_id:
            raise NotFound("Case")
        # 1. revoke sharing: withdraw the case_sharing consent and clear the
        #    org link — lenders (notes/decisions included) lose access at
        #    once because visibility requires shared_with_org_id.
        if c.get("sharing_consent_id"):
            self.withdraw_consent(principal, c["sharing_consent_id"],
                                  case_id=case_id)
        # 2. scrub document metadata (stored objects are deleted by the
        #    caller; rows stay as tombstones)
        n_docs = self._scrub_case_documents(case_id)
        # 3. redact financial content, keep tombstones
        n_facts = self.s.execute(delete(m.case_facts).where(
            m.case_facts.c.case_id == case_id)).rowcount
        n_turns = self.s.execute(update(m.case_turns).where(
            m.case_turns.c.case_id == case_id).values(
                question="[redacted]", answer_text="[redacted]")).rowcount
        n_memos = self.s.execute(update(m.memo_versions).where(
            m.memo_versions.c.case_id == case_id).values(
                memo_json='{"redacted": true}')).rowcount
        _audit(self.s, principal, "case_redacted",
               target_type="case", target_id=case_id,
               detail={"facts": n_facts, "turns": n_turns, "memos": n_memos,
                       "documents": n_docs})
        # 4. close the case and drop the org link
        self.s.execute(update(m.cases).where(m.cases.c.case_id == case_id)
                       .values(status="closed", shared_with_org_id=None,
                               sharing_consent_id=None, updated_at=_now()))
        return {"facts_redacted": n_facts, "turns_redacted": n_turns,
                "memos_redacted": n_memos, "documents_scrubbed": n_docs,
                "sharing_revoked": True}

    def export_case(self, principal: Principal, case_id: str) -> dict:
        """JSON export of the merchant's OWN data for a case. Merchant only —
        lenders have no export right in Phase A."""
        c = self.get_case(principal, case_id)
        if principal.role_family != "merchant" \
                or c["owner_user_id"] != principal.user_id:
            raise NotFound("Case")
        return {
            "case": {k: v for k, v in c.items()
                     if k != "merchant_profile"},
            "merchant_profile": c.get("merchant_profile"),
            "turns": self.turns(principal, case_id),
            "facts": self.facts(principal, case_id),
            "documents": self.list_documents(principal, case_id),
            "memos": self.memos(principal, case_id),
            "consents": [dict(r) for r in self.s.execute(
                select(m.consents).where(m.consents.c.user_id
                                          == principal.user_id)).mappings()],
        }

    # ------------------------------------------------------------- purge

    def purge_expired(self, actor: Principal, retention_days: int,
                      filestore=None, dry_run: bool = False) -> dict:
        """Retention purge (platform_admin only): for cases closed longer
        than `retention_days` ago and NOT under legal hold, delete stored
        document objects and redact financial content, keeping tombstones
        (ids, action, time). Returns a summary; never touches legal holds.
        """
        self._check_active(actor)
        if actor.role_family != "platform_admin":
            from pilot.policy import Forbidden
            raise Forbidden("Only platform_admin may run retention purge.")
        cutoff = _now() - timedelta(days=int(retention_days))
        rows = self.s.execute(select(m.cases).where(
            m.cases.c.status == "closed",
            m.cases.c.legal_hold.is_not(True),
            m.cases.c.updated_at < cutoff)).mappings().all()
        summary = {"scanned": len(rows), "purged": 0, "skipped_hold": 0,
                   "dry_run": dry_run}
        hold_rows = self.s.execute(select(m.cases.c.case_id).where(
            m.cases.c.status == "closed",
            m.cases.c.legal_hold.is_(True),
            m.cases.c.updated_at < cutoff)).all()
        summary["skipped_hold"] = len(hold_rows)
        for row in rows:
            cid = row["case_id"]
            if dry_run:
                summary["purged"] += 1
                continue
            docs = self.s.execute(select(m.documents).where(
                m.documents.c.case_id == cid,
                m.documents.c.deleted_at.is_(None))).mappings().all()
            if filestore is not None:
                for d in docs:
                    try:
                        filestore.delete(d["storage_key"])
                    except Exception:
                        pass  # missing object must not block the purge
            n_docs = self._scrub_case_documents(cid)
            # purge is a system action: revoke any lingering share + consent
            self.s.execute(update(m.consents).where(
                m.consents.c.case_id == cid,
                m.consents.c.withdrawn_at.is_(None)
            ).values(withdrawn_at=_now()))
            self.s.execute(update(m.cases).where(
                m.cases.c.case_id == cid).values(
                    shared_with_org_id=None, sharing_consent_id=None))
            n_facts = self.s.execute(delete(m.case_facts).where(
                m.case_facts.c.case_id == cid)).rowcount
            n_turns = self.s.execute(update(m.case_turns).where(
                m.case_turns.c.case_id == cid).values(
                    question="[redacted]", answer_text="[redacted]")).rowcount
            n_memos = self.s.execute(update(m.memo_versions).where(
                m.memo_versions.c.case_id == cid).values(
                    memo_json='{"redacted": true}')).rowcount
            _audit(self.s, actor, "retention_purge",
                   target_type="case", target_id=cid,
                   detail={"facts": n_facts, "turns": n_turns,
                           "memos": n_memos, "documents": n_docs})
            summary["purged"] += 1
        return summary
