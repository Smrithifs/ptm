"""pilot schema: users, orgs, cases, documents, engine payloads, audit

Revision ID: 0001_pilot
Revises:
Create Date: 2026-01-01
"""
from alembic import op
import sqlalchemy as sa

revision = "0001_pilot"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("user_id", sa.String(36), primary_key=True),
        sa.Column("issuer", sa.String(512), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("email_verified", sa.Boolean, nullable=False),
        sa.Column("name", sa.String(255)),
        sa.Column("role_family", sa.String(32), nullable=False),
        sa.Column("account_status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("issuer", "subject", name="uq_users_issuer_subject"),
    )
    op.create_table(
        "merchant_profiles",
        sa.Column("merchant_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("business_name", sa.String(255)),
        sa.Column("business_category", sa.String(128)),
        sa.Column("city", sa.String(128)),
        sa.Column("state", sa.String(128)),
        sa.Column("preferred_language", sa.String(8)),
        sa.Column("contact", sa.String(255)),
        sa.Column("years_in_business", sa.Integer),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("user_id", name="uq_merchant_profile_user"),
    )
    op.create_table(
        "organisations",
        sa.Column("organisation_id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("type", sa.String(64)),
        sa.Column("status", sa.String(16)),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "memberships",
        sa.Column("membership_id", sa.String(36), primary_key=True),
        sa.Column("organisation_id", sa.String(36),
                  sa.ForeignKey("organisations.organisation_id"),
                  nullable=False),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("org_wide", sa.Boolean),
        sa.Column("status", sa.String(16)),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("organisation_id", "user_id",
                            name="uq_membership_org_user"),
    )
    op.create_table(
        "invitations",
        sa.Column("invitation_id", sa.String(36), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("organisation_id", sa.String(36),
                  sa.ForeignKey("organisations.organisation_id"),
                  nullable=False),
        sa.Column("proposed_role", sa.String(32), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(16)),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "consents",
        sa.Column("consent_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("case_id", sa.String(36)),
        sa.Column("consent_type", sa.String(32), nullable=False),
        sa.Column("policy_version", sa.String(32), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True)),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_consents_lookup", "consents",
                    ["user_id", "consent_type", "case_id"])
    op.create_table(
        "cases",
        sa.Column("case_id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36),
                  sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("merchant_id", sa.String(36)),
        sa.Column("lang", sa.String(8)),
        sa.Column("status", sa.String(32)),
        sa.Column("shared_with_org_id", sa.String(36),
                  sa.ForeignKey("organisations.organisation_id")),
        sa.Column("sharing_consent_id", sa.String(36),
                  sa.ForeignKey("consents.consent_id")),
        sa.Column("assigned_lender_user_id", sa.String(36),
                  sa.ForeignKey("users.user_id")),
        sa.Column("legal_hold", sa.Boolean),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_cases_owner", "cases", ["owner_user_id"])
    op.create_index("ix_cases_org", "cases", ["shared_with_org_id"])
    op.create_table(
        "documents",
        sa.Column("document_id", sa.String(36), primary_key=True),
        sa.Column("case_id", sa.String(36),
                  sa.ForeignKey("cases.case_id"), nullable=False),
        sa.Column("owner_user_id", sa.String(36),
                  sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("storage_key", sa.String(512), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer, nullable=False),
        sa.Column("detected_mime", sa.String(128)),
        sa.Column("original_filename_meta", sa.String(255)),
        sa.Column("kind", sa.String(32)),
        sa.Column("extraction_json", sa.Text),
        sa.Column("uploaded_at", sa.DateTime(timezone=True)),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("case_id", "sha256", name="uq_doc_case_sha"),
    )
    op.create_index("ix_documents_case", "documents", ["case_id"])
    op.create_table(
        "case_turns",
        sa.Column("turn_id", sa.String(36), primary_key=True),
        sa.Column("case_id", sa.String(36),
                  sa.ForeignKey("cases.case_id"), nullable=False),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("slot", sa.String(64)),
        sa.Column("question", sa.Text),
        sa.Column("answer_text", sa.Text),
        sa.Column("status", sa.String(32)),
        sa.Column("fact_id", sa.String(64)),
        sa.Column("note", sa.Text),
        sa.Column("ts", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_turns_case", "case_turns", ["case_id"])
    op.create_table(
        "case_facts",
        sa.Column("case_id", sa.String(36),
                  sa.ForeignKey("cases.case_id"), nullable=False),
        sa.Column("fact_id", sa.String(64), nullable=False),
        sa.Column("fact_json", sa.Text, nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("case_id", "fact_id", name="uq_fact_case_id"),
    )
    op.create_index("ix_facts_case", "case_facts", ["case_id"])
    op.create_table(
        "memo_versions",
        sa.Column("memo_id", sa.String(36), primary_key=True),
        sa.Column("case_id", sa.String(36),
                  sa.ForeignKey("cases.case_id"), nullable=False),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("memo_json", sa.Text, nullable=False),
        sa.Column("created_by", sa.String(36)),
        sa.Column("ts", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_memos_case", "memo_versions", ["case_id"])
    op.create_table(
        "lender_notes",
        sa.Column("note_id", sa.String(36), primary_key=True),
        sa.Column("case_id", sa.String(36),
                  sa.ForeignKey("cases.case_id"), nullable=False),
        sa.Column("author_user_id", sa.String(36), nullable=False),
        sa.Column("organisation_id", sa.String(36), nullable=False),
        sa.Column("note", sa.Text, nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_notes_case", "lender_notes", ["case_id"])
    op.create_table(
        "decisions",
        sa.Column("decision_id", sa.String(36), primary_key=True),
        sa.Column("case_id", sa.String(36),
                  sa.ForeignKey("cases.case_id"), nullable=False),
        sa.Column("author_user_id", sa.String(36), nullable=False),
        sa.Column("organisation_id", sa.String(36), nullable=False),
        sa.Column("memo_version_id", sa.String(36),
                  sa.ForeignKey("memo_versions.memo_id")),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("reason_code", sa.String(64)),
        sa.Column("note", sa.Text),
        sa.Column("ts", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_decisions_case", "decisions", ["case_id"])
    op.create_table(
        "ai_usage",
        sa.Column("usage_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("count", sa.Integer, nullable=False),
        sa.UniqueConstraint("user_id", "day", "kind", name="uq_usage_user_day_kind"),
    )
    op.create_table(
        "audit_log",
        sa.Column("audit_id", sa.String(36), primary_key=True),
        sa.Column("actor_user_id", sa.String(36)),
        sa.Column("actor_role", sa.String(32)),
        sa.Column("organisation_id", sa.String(36)),
        sa.Column("target_type", sa.String(64)),
        sa.Column("target_id", sa.String(64)),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("detail_json", sa.Text),
        sa.Column("ts", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_audit_target", "audit_log", ["target_type", "target_id"])
    op.create_index("ix_audit_actor", "audit_log", ["actor_user_id"])


def downgrade() -> None:
    for t in ("audit_log", "ai_usage", "decisions", "lender_notes",
              "memo_versions", "case_facts", "case_turns", "documents",
              "cases", "consents", "invitations", "memberships",
              "organisations", "merchant_profiles", "users"):
        op.drop_table(t)
