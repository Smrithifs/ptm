# Bolo Credit — Authenticated Multi-User Pilot (Phase A) Design

Status: design for the pilot branch `pilot-mvp`. This is a prototype for
synthetic and test identities only. It is NOT production-ready and NOT
regulation-compliant; see docs/COMPLIANCE_NOTES.md.

## 1. Modes

| Mode | Trigger | Behaviour |
|------|---------|-----------|
| demo | `DEMO_MODE=1` or `APP_MODE=demo` | Exactly the existing app: SQLite `CaseStore`, synthetic merchants, MockProvider, no auth, no SQLAlchemy import. All 108 pre-pilot tests unchanged. |
| pilot | `APP_MODE=pilot` (default when not demo) | Authenticated multi-user path described here. Fails closed on missing config. |

`app.py` stays a thin router: it picks demo or pilot and delegates.

## 2. Authentication

- **OIDC (pilot default):** Streamlit native `st.login("oidc")` /
  `st.user` / `st.logout`. Streamlit 1.65.0 already ships these — no
  upgrade was needed (the auth extra requires >= 1.42; we are on 1.65.0).
  One managed provider (Auth0 or Google) configured in `.streamlit/secrets.toml`
  under `[auth]`. The provider owns signup, passwords and email
  verification. We store no passwords, no cookies, no sessions.
- **Identity key:** `(issuer, subject)` = `(claims["iss"], claims["sub"])`.
  Email is an attribute, never a key. Login is blocked unless
  `email_verified` is true.
- **dev_fake:** `AUTH_MODE=dev_fake` is honoured ONLY when
  `APP_MODE=pilot` AND `ENV=local`. Any other combination refuses to start.
  It exposes a fixed list of test identities (sidebar picker, local only).
- **Principal:** rebuilt from the validated identity on EVERY Streamlit
  rerun (`pilot.identity.principal_from_claims` + DB `account_status`
  re-check). A disabled account is denied immediately.

## 3. Database

- SQLAlchemy 2.x Core (no ORM) + Alembic. Portable SQL; tests run on
  in-memory SQLite, pilot uses `DATABASE_URL` (PostgreSQL).
- `pilot/db.py` is the ONLY module that creates engines/sessions.
- `pilot/models.py` defines Core tables; `alembic/versions/0001_pilot.py`
  creates them. The demo SQLite schema (`ai/store.py`) is untouched.
- All queries live in `pilot/repo.py` and take a `Principal` first.
  No raw SQL strings outside `repo.py` (enforced by a static test).

### Tables (Phase A)

users, merchant_profiles, organisations, memberships, invitations,
consents, cases, documents, turns, facts, memo_versions, lender_notes,
decisions, ai_usage, audit_log — as specified in the task, adapted only in
naming (`case_turns`, `case_facts`, ... avoided; plain names are fine
because they live in the pilot schema, separate from the demo DB).

`lender_notes`/`decisions` carry `author_user_id` + `organisation_id`;
`decisions` also carry `memo_version_id` + `reason_code`.
`audit_log` carries `actor_user_id`, `actor_role`, `organisation_id`,
`target_type`, `target_id` — never financial values, transcripts or tokens.

## 4. Access control

- `pilot/policy.py`: `authorize(principal, action, resource)` and a single
  `NotFound` for both missing and forbidden resources (no ID probing).
- Every service/repo function signature: `fn(principal, ...)`.
- Role families: `merchant`, `lender`, `org_admin`, `platform_admin`
  (one family per account). Memberships give lenders/org_admins org scope.
- Merchants never see lender notes/decisions internals or the indicative
  financing range (config flag `SHOW_FINANCING_RANGE_TO_MERCHANT`, default
  off). Lenders see a case only when `shared_with_org_id` matches their org
  AND (assigned to them OR org-wide membership). Contact fields hidden
  unless `contact_sharing` consent exists.
- Session hygiene: any `case_id` in `st.session_state` is re-validated
  against the Principal on every rerun. No `unsafe_allow_html` with
  user/LLM text.

## 5. Case workflow (engine integration)

- Pilot cases reuse `ai/interview.py`, `ai/bill_reader.py`,
  `ai/reconciliation.py`, `ai/cashflow.py`, `ai/capacity.py`,
  `ai/credit_memo.py` unchanged, driven through `pilot/engine_bridge.py`:
  load `EvidenceLedger` from `case_facts`, run one engine step, persist new
  facts + turns, re-run reconciliation, save memo versions.
- `PlatformDataProvider` (`ai/platform_data.py`):
  `SyntheticProvider` (demo only, wraps `load_merchant_facts`),
  `UploadedStatementProvider` (pilot: CSV deterministically; image/PDF via
  the LLM wrapper under consent), `NullProvider` (placeholder).
- Uploaded statement rows become facts with `source_type=
  uploaded_statement`, `verification_status=document_extracted` — never
  `source_verified`. With no observed baseline, reconciliation emits
  `missing_information`, not a discrepancy. **DEFAULT POLICY (flagged):** a
  validated, merchant-confirmed uploaded statement counts as observed
  digital revenue in the conservative scenario, labelled "document-
  extracted, not platform-verified". No statement → `insufficient_evidence`.
  DEMO01 numbers are unchanged (it has real platform UPI facts).

## 6. Documents & files

`pilot/filestore.py`: `FileStore` interface; `LocalFileStore` (dev, private
 dir outside static paths, random keys) and `S3FileStore` (pilot; bucket
 must have SSE-S3/SSE-KMS enabled — documented, not enforced in code).
Validation by extension AND magic bytes, size cap, allowlist; sha256 +
dedupe by (case, sha256); downloads only via authorised service call;
deletion removes the object and marks the row.

## 7. Consent, AI gate, quotas, privacy

- `ai/llm.py` gains an optional `ProcessingContext` parameter on
  `complete`/`complete_json`. When the resolved provider is a real HTTP
  provider, a ctx proving `ai_processing` consent AND
  `AI_PROVIDER_ENABLED` is required or the call raises before any network
  I/O. MockProvider (demo/tests) is exempt — it makes no external call.
- Per-user daily quotas (`ai_usage` table) on uploads and AI calls.
- Deletion: removes stored files, redacts fact values/turn text/transcripts
  for the case, keeps a non-financial tombstone; `legal_hold` blocks it.
  Export = JSON of the merchant's own data. Retention configurable +
  `scripts/purge.py`.
- Bootstrap: `scripts/admin.py bootstrap-admin` or
  `BOOTSTRAP_ADMIN_EMAILS`, honoured only when no platform_admin exists and
  only for a verified identity.
- Invitations: single-use, 7-day expiry, sha256 hash stored (raw token
  shown once), accepted only by a logged-in verified account whose email
  matches.

## 8. Admin

`scripts/admin.py` (CLI only in Phase A): bootstrap-admin, create-org,
invite-lender, assign-case, disable-user, list-audit. Every action audited.
No admin/org-admin UI in Phase A (Phase B).

## 9. Deviations from the task spec

- Pilot fact/turn/memo tables mirror the demo store's JSON-blob approach
  (`fact_json`, `memo_json`) rather than normalising financial rows —
  justified: the engine owns Fact semantics; the DB only needs ownership
  scoping and audit.
- `S3FileStore` is implemented but only exercised in unit tests with a
  fake client; no live S3 in this environment.
- Postgres integration test skips unless `DATABASE_URL_TEST` is set.
