"""SQLAlchemy Core table definitions for the pilot schema.

Portable SQL only. This module defines tables; ALL queries live in
pilot/repo.py. Timestamps are timezone-aware datetimes stored as
DateTime(timezone=True) — portable across SQLite and Postgres.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (Boolean, Column, DateTime, Float, ForeignKey, Index,
                        Integer, MetaData, String, Table, Text, UniqueConstraint)

metadata = MetaData()


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


users = Table(
    "users", metadata,
    Column("user_id", String(36), primary_key=True, default=_uuid),
    Column("issuer", String(512), nullable=False),
    Column("subject", String(255), nullable=False),
    Column("email", String(320), nullable=False),
    Column("email_verified", Boolean, nullable=False, default=False),
    Column("name", String(255), default=""),
    Column("role_family", String(32), nullable=False),  # merchant|lender|org_admin|platform_admin
    Column("account_status", String(16), nullable=False, default="active"),  # active|disabled
    Column("created_at", DateTime(timezone=True), default=_now),
    Column("updated_at", DateTime(timezone=True), default=_now),
    UniqueConstraint("issuer", "subject", name="uq_users_issuer_subject"),
)

merchant_profiles = Table(
    "merchant_profiles", metadata,
    Column("merchant_id", String(36), primary_key=True, default=_uuid),
    Column("user_id", String(36), ForeignKey("users.user_id"), nullable=False),
    Column("business_name", String(255), default=""),
    Column("business_category", String(128), default=""),
    Column("city", String(128), default=""),
    Column("state", String(128), default=""),
    Column("preferred_language", String(8), default="en"),
    Column("contact", String(255), default=""),
    Column("years_in_business", Integer),
    Column("created_at", DateTime(timezone=True), default=_now),
    UniqueConstraint("user_id", name="uq_merchant_profile_user"),
)

organisations = Table(
    "organisations", metadata,
    Column("organisation_id", String(36), primary_key=True, default=_uuid),
    Column("name", String(255), nullable=False),
    Column("type", String(64), default="lender"),
    Column("status", String(16), default="active"),
    Column("created_at", DateTime(timezone=True), default=_now),
)

memberships = Table(
    "memberships", metadata,
    Column("membership_id", String(36), primary_key=True, default=_uuid),
    Column("organisation_id", String(36), ForeignKey("organisations.organisation_id"),
           nullable=False),
    Column("user_id", String(36), ForeignKey("users.user_id"), nullable=False),
    Column("role", String(32), nullable=False),  # lender | org_admin
    Column("org_wide", Boolean, default=False),   # lender sees all org cases vs assigned only
    Column("status", String(16), default="active"),
    Column("created_at", DateTime(timezone=True), default=_now),
    UniqueConstraint("organisation_id", "user_id", name="uq_membership_org_user"),
)

invitations = Table(
    "invitations", metadata,
    Column("invitation_id", String(36), primary_key=True, default=_uuid),
    Column("email", String(320), nullable=False),
    Column("organisation_id", String(36),
           ForeignKey("organisations.organisation_id"), nullable=False),
    Column("proposed_role", String(32), nullable=False),  # lender | org_admin
    Column("token_hash", String(64), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("used_at", DateTime(timezone=True)),
    Column("status", String(16), default="pending"),  # pending|accepted|revoked|expired
    Column("created_at", DateTime(timezone=True), default=_now),
)

consents = Table(
    "consents", metadata,
    Column("consent_id", String(36), primary_key=True, default=_uuid),
    Column("user_id", String(36), ForeignKey("users.user_id"), nullable=False),
    Column("case_id", String(36)),   # NULL = account-level consent
    Column("consent_type", String(32), nullable=False),
    # account_terms | ai_processing | case_sharing | contact_sharing
    Column("policy_version", String(32), nullable=False),
    Column("granted_at", DateTime(timezone=True), default=_now),
    Column("withdrawn_at", DateTime(timezone=True)),
)
Index("ix_consents_lookup", consents.c.user_id, consents.c.consent_type,
      consents.c.case_id)

cases = Table(
    "cases", metadata,
    Column("case_id", String(36), primary_key=True, default=_uuid),
    Column("owner_user_id", String(36), ForeignKey("users.user_id"),
           nullable=False),
    Column("merchant_id", String(36)),          # merchant_profiles.merchant_id
    Column("lang", String(8), default="en"),
    Column("status", String(32), default="draft"),
    # draft|in_progress|submitted|under_review|needs_more_information|
    # completed|closed
    Column("shared_with_org_id", String(36),
           ForeignKey("organisations.organisation_id")),
    Column("sharing_consent_id", String(36),
           ForeignKey("consents.consent_id")),
    Column("assigned_lender_user_id", String(36), ForeignKey("users.user_id")),
    Column("legal_hold", Boolean, default=False),
    Column("created_at", DateTime(timezone=True), default=_now),
    Column("updated_at", DateTime(timezone=True), default=_now),
)
Index("ix_cases_owner", cases.c.owner_user_id)
Index("ix_cases_org", cases.c.shared_with_org_id)

documents = Table(
    "documents", metadata,
    Column("document_id", String(36), primary_key=True, default=_uuid),
    Column("case_id", String(36), ForeignKey("cases.case_id"), nullable=False),
    Column("owner_user_id", String(36), ForeignKey("users.user_id"),
           nullable=False),
    Column("storage_key", String(512), nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("size", Integer, nullable=False),
    Column("detected_mime", String(128), default=""),
    Column("original_filename_meta", String(255), default=""),
    Column("kind", String(32), default="document"),  # document|statement
    Column("extraction_json", Text, default="{}"),
    Column("uploaded_at", DateTime(timezone=True), default=_now),
    Column("deleted_at", DateTime(timezone=True)),
    UniqueConstraint("case_id", "sha256", name="uq_doc_case_sha"),
)
Index("ix_documents_case", documents.c.case_id)

# Engine-owned payloads (JSON blobs), scoped by case. Mirrors demo store.
case_turns = Table(
    "case_turns", metadata,
    Column("turn_id", String(36), primary_key=True, default=_uuid),
    Column("case_id", String(36), ForeignKey("cases.case_id"), nullable=False),
    Column("seq", Integer, nullable=False),
    Column("slot", String(64)),
    Column("question", Text),
    Column("answer_text", Text),
    Column("status", String(32)),
    Column("fact_id", String(64)),
    Column("note", Text, default=""),
    Column("ts", DateTime(timezone=True), default=_now),
)
Index("ix_turns_case", case_turns.c.case_id)

case_facts = Table(
    "case_facts", metadata,
    Column("case_id", String(36), ForeignKey("cases.case_id"),
           nullable=False),
    Column("fact_id", String(64), nullable=False),
    Column("fact_json", Text, nullable=False),
    Column("ts", DateTime(timezone=True), default=_now),
    UniqueConstraint("case_id", "fact_id", name="uq_fact_case_id"),
)
Index("ix_facts_case", case_facts.c.case_id)

memo_versions = Table(
    "memo_versions", metadata,
    Column("memo_id", String(36), primary_key=True, default=_uuid),
    Column("case_id", String(36), ForeignKey("cases.case_id"), nullable=False),
    Column("version", String(64), nullable=False),
    Column("memo_json", Text, nullable=False),
    Column("created_by", String(36)),
    Column("ts", DateTime(timezone=True), default=_now),
)
Index("ix_memos_case", memo_versions.c.case_id)

lender_notes = Table(
    "lender_notes", metadata,
    Column("note_id", String(36), primary_key=True, default=_uuid),
    Column("case_id", String(36), ForeignKey("cases.case_id"), nullable=False),
    Column("author_user_id", String(36), nullable=False),
    Column("organisation_id", String(36), nullable=False),
    Column("note", Text, nullable=False),
    Column("ts", DateTime(timezone=True), default=_now),
)
Index("ix_notes_case", lender_notes.c.case_id)

decisions = Table(
    "decisions", metadata,
    Column("decision_id", String(36), primary_key=True, default=_uuid),
    Column("case_id", String(36), ForeignKey("cases.case_id"), nullable=False),
    Column("author_user_id", String(36), nullable=False),
    Column("organisation_id", String(36), nullable=False),
    Column("memo_version_id", String(36),
           ForeignKey("memo_versions.memo_id")),
    Column("decision", String(32), nullable=False),  # approve|decline|more_info|escalate
    Column("reason_code", String(64), default=""),
    Column("note", Text, default=""),
    Column("ts", DateTime(timezone=True), default=_now),
)
Index("ix_decisions_case", decisions.c.case_id)

ai_usage = Table(
    "ai_usage", metadata,
    Column("usage_id", String(36), primary_key=True, default=_uuid),
    Column("user_id", String(36), ForeignKey("users.user_id"), nullable=False),
    Column("day", String(10), nullable=False),   # YYYY-MM-DD (UTC)
    Column("kind", String(16), nullable=False),  # upload | ai_call
    Column("count", Integer, nullable=False, default=0),
    UniqueConstraint("user_id", "day", "kind", name="uq_usage_user_day_kind"),
)

audit_log = Table(
    "audit_log", metadata,
    Column("audit_id", String(36), primary_key=True, default=_uuid),
    Column("actor_user_id", String(36)),
    Column("actor_role", String(32)),
    Column("organisation_id", String(36)),
    Column("target_type", String(64)),
    Column("target_id", String(64)),
    Column("action", String(64), nullable=False),
    Column("detail_json", Text, default="{}"),   # NEVER financial values/tokens
    Column("ts", DateTime(timezone=True), default=_now),
)
Index("ix_audit_target", audit_log.c.target_type, audit_log.c.target_id)
Index("ix_audit_actor", audit_log.c.actor_user_id)
