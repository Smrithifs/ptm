# Pilot setup — Authenticated Multi-User MVP (Phase A)

Everything below was written against the code in this repo. Anything not
personally run is marked **[UNVERIFIED]**.

## 0. What this is / is not

- Pilot mode = Streamlit native OIDC login + SQLAlchemy/Alembic Postgres
  schema + ownership-scoped cases/documents + merchant/lender/org_admin/
  platform_admin roles.
- **Synthetic and test identities only.** Not production-ready, not
  compliant — see `docs/COMPLIANCE_NOTES.md`.
- Demo mode is unchanged: `DEMO_MODE=1 streamlit run app.py` runs the
  original offline demo with no auth, no DB server, no network.

## 1. Identity provider (OIDC) setup

Streamlit 1.65's native auth (`st.login("oidc")`, `st.user`, `st.logout`)
uses the OIDC client configured in `.streamlit/secrets.toml` (gitignored).
One provider only.

### Auth0 (default suggestion)

1. Create a **Regular Web Application** in the Auth0 dashboard.
2. Allowed Callback URLs: `https://<your-host>/oauth2callback`
   (Streamlit's fixed OIDC callback path).
3. Note the **Domain** (e.g. `your-tenant.us.auth0.com`) and create an
   **API** (or use the default) — the audience must match what Streamlit
   requests.
4. `.streamlit/secrets.toml` (gitignored) — verified against current
   Streamlit docs (accessed 2026-12): `st.login("oidc")` with no extra
   args requires an `[auth]` table with these keys:

   ```toml
   [auth]
   redirect_uri = "https://<your-host>/oauth2callback"
   cookie_secret = "<long random string>"
   client_id = "<from IdP>"
   client_secret = "<from IdP>"
   server_metadata_url = "https://<your-tenant>.auth0.com/.well-known/openid-configuration"
   ```

   `scope` defaults to `"openid profile email"` and `prompt` to
   `"select_account"`; override via `st.login("oidc", {...})` only if the
   provider requires it. Source:
   https://docs.streamlit.io/develop/api-reference/user/st.login

### Google

Alternative: Google OAuth 2.0 client (Web application) with authorized
redirect URI `https://<host>/oauth2callback`. Same `[auth]` table;
`server_metadata_url` is
`https://accounts.google.com/.well-known/openid-configuration`.

### What the app requires from claims

- `iss`, `sub` — the identity key is `(issuer, subject)`; email is an
  attribute, never a key.
- `email_verified: true` — login is **blocked** otherwise
  (`identity_from_claims` raises `AuthError`).
- `email`, `name` — display attributes.

Phone-OTP signup depends on the provider and is **out of scope** (pilot
limitation — email-based signup only).

## 2. Environment variables

| Var | Required | Default | Meaning |
|---|---|---|---|
| `APP_MODE` | no | `pilot` | `demo` restores the old demo (or use `DEMO_MODE=1`) |
| `DEMO_MODE` | no | — | `1` forces demo mode |
| `ENV` | no | `local` | `local` enables `dev_fake`; anything else forbids it |
| `AUTH_MODE` | pilot | `oidc` | `oidc` = Streamlit native; `dev_fake` = fixed test identities (local only) |
| `DATABASE_URL` | **pilot yes** | — | e.g. `postgresql+psycopg://user:pass@host:5432/bolo` or `sqlite:///pilot.db` |
| `AI_PROVIDER_ENABLED` | no | `1` | `0` disables all external AI calls even with consent |
| `LLM_API_KEY` / provider keys | live AI only | — | same as demo mode; never committed |
| `UPLOAD_DAILY_QUOTA` | no | `20` | per-user daily upload cap |
| `AI_DAILY_QUOTA` | no | `60` | per-user daily AI-call cap |
| `MAX_UPLOAD_BYTES` | no | 10485760 | upload size cap (10 MB) |
| `RETENTION_DAYS` | no | `365` | closed-case retention for `scripts/purge.py` |
| `SHOW_FINANCING_RANGE_TO_MERCHANT` | no | off | if `1`, merchants see the indicative range (default hides it) |
| `PILOT_FILE_DIR` | local files | `~/.bolo_credit/files` | local FileStore root (keep outside web root) |
| `S3_BUCKET` / `S3_PREFIX` | S3 files | — / `bolo-credit` | enables `S3FileStore` when set |
| `BOOTSTRAP_ADMIN_EMAILS` | first-run | — | comma-separated verified emails that become platform_admin **only while no platform_admin exists** |
| `DATABASE_URL_TEST` | tests | — | enables the Postgres integration test (scratch DB only) |

Missing `DATABASE_URL` or bad `AUTH_MODE`/`ENV` combo → `ConfigError`,
app refuses to start (fail closed).

## 3. Database & migrations

```bash
pip install -r requirements.txt          # sqlalchemy, alembic, psycopg[binary]
export DATABASE_URL=postgresql+psycopg://...   # or sqlite:///pilot.db for local
alembic upgrade head                     # applies 0001_pilot_schema (+later)
alembic downgrade base                   # full down (tested up/down on SQLite)
```

- Demo-mode SQLite store (`ai/store.py`, `demo_data/`) is untouched.
- Pilot tables live only under the Alembic chain; the app checks for the
  `users` table at startup and tells you to run `alembic upgrade head`.
- Unit/isolation tests run on temp SQLite via `models.metadata.create_all`
  (no Alembic needed).

## 4. File storage

- `PILOT_FILE_DIR` set & no `S3_BUCKET` → `LocalFileStore` (random keys,
  sha256 in DB, no bytes in DB).
- `S3_BUCKET` set → `S3FileStore` (boto3, lazy import). **Bucket must have
  server-side encryption enabled (SSE-S3 or SSE-KMS) and block-public
  access — configure on the bucket; the code does not set bucket policy.**
  **[S3FileStore is implemented but UNVERIFIED against a real bucket —
  no AWS credentials were available.]**

## 5. Local dev_fake identities (APP_MODE=pilot, ENV=local, AUTH_MODE=dev_fake)

Fixed test identities in `pilot/identity.py`: `merchant_a`, `merchant_b`,
`lender_x`, `lender_y`, `orgadmin_x`. The sidebar picker signs you in as
one; `dev_fake` **refuses to start** unless `ENV=local`. Use it to walk
the acceptance flow without an IdP.

## 6. Admin CLI — `scripts/admin.py`

```bash
DATABASE_URL=... python scripts/admin.py bootstrap-admin \
    --email you@example.com --issuer <oidc-issuer> --subject <oidc-sub> \
    --email-verified --name "Admin Name"
DATABASE_URL=... python scripts/admin.py create-org --name "LenderCo" --type lender
DATABASE_URL=... python scripts/admin.py invite-lender --org <org_id> --email l@x.com --role lender
DATABASE_URL=... python scripts/admin.py assign-case --case <case_id> --lender <user_id> [--org <org_id>]
DATABASE_URL=... python scripts/admin.py set-account-status --user <user_id> --status disabled
DATABASE_URL=... python scripts/admin.py list-audit [--target-type case] [--target-id <id>] [--limit 100]
DATABASE_URL=... python scripts/admin.py list-users [--actor-user <user_id>]
DATABASE_URL=... python scripts/admin.py list-orgs [--actor-user <user_id>]
```

`bootstrap-admin` creates the identity row directly from issuer+subject
claims (it does not wait for a login). `--actor-user` on the list commands
attributes the read in the audit log; omit it for an unattributed system
read. Every admin action writes an `audit_log` row (actor, role, org,
target — never financial values).

## 7. Purge (retention)

```bash
DATABASE_URL=... python scripts/purge.py --dry-run
DATABASE_URL=... python scripts/purge.py            # uses RETENTION_DAYS
DATABASE_URL=... python scripts/purge.py --days 90
```

Redacts content of `closed` cases older than the retention window, deletes
their stored files, keeps tombstones + audit rows, **never touches
`legal_hold` cases**.

## 8. Run commands

```bash
# offline demo (unchanged)
DEMO_MODE=1 streamlit run app.py

# pilot, local fake identities
APP_MODE=pilot ENV=local AUTH_MODE=dev_fake \
DATABASE_URL=sqlite:///pilot.db PILOT_FILE_DIR=/tmp/bolo-files \
AI_PROVIDER_ENABLED=0 streamlit run app.py

# tests
pytest -q                        # 151 passed, 1 skipped (Postgres)
DATABASE_URL_TEST=postgresql+psycopg://... pytest tests/test_pilot_postgres.py
```

## 9. MANUAL real-login checklist (for the human reviewer)

1. Configure `secrets.toml` OIDC provider; set `APP_MODE=pilot`,
   `ENV=staging` (or `prod`), `AUTH_MODE=oidc`, `DATABASE_URL` → Postgres.
2. `alembic upgrade head`; `scripts/admin.py bootstrap-admin`.
3. Log in via the IdP with a **verified** email → lands as merchant.
4. Onboard profile → grant account terms → grant AI processing (or
   decline and confirm uploads are blocked but manual entry works).
5. Create a case, answer interview questions, upload a CSV statement and
   a JPG invoice → confirm facts appear with `uploaded_statement` /
   `document_extracted` provenance, never `source_verified`.
6. Submit the case to an org → sign in as a lender in that org → see the
   case in the queue, add a note, record a decision pinned to a memo.
7. Sign in as a lender in a DIFFERENT org → case invisible; try the case
   URL/id directly → "not found".
8. Merchant withdraws sharing → lender loses access on next rerun.
9. `scripts/admin.py disable-user` the merchant → next rerun denied.
10. `scripts/purge.py --dry-run` → confirm only closed, non-hold cases.

## 10. Known limitations

- **[UNVERIFIED]** Real OIDC login end-to-end (no IdP credentials here);
  the code path is `st.login("oidc")` → `identity_from_claims` →
  `ensure_user`, unit-tested with fake claims only.
- **[UNVERIFIED]** Postgres: only the skipped integration test exists;
  run it against a scratch DB before pilot.
- **[UNVERIFIED]** S3FileStore against real S3; LocalFileStore is tested.
- Audio/voice recording path is not wired in pilot UI (text + uploads
  only); `ai_processing` consent still gates any future voice calls.
- Uploaded statement supports **CSV only**; image/PDF statements are
  rejected with a clear error (LLM path exists but untested with real
  files).
- No admin/org-admin UI (CLI only, per Phase A scope); no export/delete
  UI polish; no backup automation (Phase B).
- Merchant sees no financing range by default
  (`SHOW_FINANCING_RANGE_TO_MERCHANT` overrides — flagged in docs).
- `NullProvider` (future Paytm integration) is a placeholder — no real
  platform data integration exists.
- Kannada interview templates: 6 strings remain English placeholders —
  see `docs/KANNADA_TODO.md`.
