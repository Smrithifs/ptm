# Progress log

## M0 — Baseline
- Read all existing files; ran `pytest`: 43 passed on Python 3.10, pytest 8.3.5.
- Pinned all dependency versions in requirements.txt after a verified install.
- Added docs/ARCHITECTURE.md (modules, data flow, dependency justifications).
- Environment note: system python3 is 3.10 (not 3.11); code must stay 3.10-compatible.
- Open: pytest 9.x crashes internally on this interpreter; pinned 8.3.5.

## M1 — Evidence model + LLM hardening
- Added ai/evidence.py: Pydantic Fact/Period, integer-INR money, NaN/inf/negative/ceiling
  rejection, unknown periods, derived-fact input requirement, append-only EvidenceLedger
  with supersession and JSON round-trip.
- Rewrote ai/llm.py: retries+backoff on 429/5xx/timeouts only, error bodies never leaked,
  configurable LLM_MAX_TOKENS (Anthropic was hardcoded 1024), Gemini concatenates all
  text parts, schema-validated complete_json/parse_json_model, MockProvider with
  recorded responses in demo_data/recorded/ (auto-used when DEMO_MODE=1, provider=mock,
  or no API key).
- tests: +test_evidence.py (16), +test_llm.py (13). Suite: 74 passed.
- Open: model IDs left unchanged (could not verify against live provider docs offline).

## M2 — Document intelligence
- Rewrote ai/bill_reader.py: classify (supplier_invoice|khata|other) then per-type
  Pydantic extraction; deterministic arithmetic checks (line totals, subtotal+tax,
  paid+outstanding, khata running balance); period = stated billing period or khata
  covered range, else unknown; duplicates via vendor+number+total+date fingerprint;
  low confidence/failed checks -> needs_verification; invalid extracted values are
  dropped with an issue note, never corrected.
- Demo mode reads recorded extractions from demo_data/extractions/<sha>.json; unknown
  files return an honest no_recording outcome.
- tests: +test_bill_reader.py (13). Suite: 87 passed.
- Open: khata debit/credit sign convention is heuristic (debit-udhaar minus credit).

## M3 — Reconciliation
- Added ai/platform_facts.py: UPI window facts (30d/90d/full, source_verified) and
  per-month EMI + repayment_status facts from synthetic records.
- Added ai/reconciliation.py: deterministic engine, ReconConfig tolerances, typed
  Discrepancy with resolution_status (open/partially_explained/explained/
  unresolvable), separate output lists, monthly normalisation only over known
  periods, khata->monthly extrapolation recorded once as a labelled derived fact.
- Rules: unexplained_sales_gap (with supported/unsupported split), declared_below_
  observed, stock_spend_vs_invoice (known periods only), unexplained_supplier_dues,
  dues_contradicted_by_documents, duplicate_document, missing info, repayment
  risks, unresolved declarations.
- tests: +test_reconciliation.py (12). Suite: 99 passed.
- Open: khata credit column treated as receipts proxy (documented assumption).

## M4 — Financial analysis + credit intelligence
- Added ai/cashflow.py: component table (available/estimated/missing + fact ids),
  conservative/base/upside scenarios (conservative excludes unverified cash),
  insufficient_evidence instead of point estimates, weekday-aware UPI trend
  (ISO-week median/MAD, last-4w vs prior-4w).
- Added ai/capacity.py: EMI math (verified roundtrip), obligations grossed up by
  safety buffer, indicative principal range, all defaults in CapacityConfig
  labelled illustrative; six separate dimensions, no composite score.
- Rewrote ai/credit_memo.py: build_memo over ledger+merchant, diff_memos with
  name-keyed component paths and fact-id tracing.
- Fixed a real double-count: debt service was subtracted in scenario FCF AND as
  an obligation; now FCF is pre-debt-service and capacity subtracts once.
- tests: rewrote test_memo.py (10 tests). Changed tests vs old suite (see final
  report). Suite: 68 passed.

## M5 — Adaptive interview engine
- Rewrote ai/interview.py: InterviewEngine state machine over the ledger. Selector
  priority = open needs_followup discrepancies -> non-optional (capacity-blocking)
  slots -> optional slots; hard cap (16); "don't know" recorded once, never
  re-asked; >=2 extraction failures -> human handoff note. Answers parsed
  deterministically (digits, lakh/thousand/hazaar, number words); optional LLM
  rephrase hook validated to keep the asked field. Voice = record-and-transcribe
  with transcript confirmation surfaced by the UI.
- 13 slots mapped to ledger fields as merchant_declared/interview facts;
  reconciliation re-runs after every accepted answer.
- KN templates: several are English placeholders marked TODO-kn (native review
  needed); HI templates are first-draft. Documented in code + README pending.
- tests: +test_interview.py (12). Suite: 80 passed.

## M6 — Persistence, UI, demo mode, synthetic data
- ai/store.py: SQLite (cases, turns, facts, documents, memo_versions,
  lender_notes, decisions, append-only audit_log); ledger save/restore verified.
- data/synthetic_merchants.py: extended all merchants (cash sales, supplier
  ledger, receivables, opex, obligations, stress-correlated repayment) +
  hand-crafted DEMO01 (kirana, Bengaluru) matching the spec scenario.
- scripts/make_demo_docs.py: Pillow-rendered invoice + khata PNGs in
  demo_assets/ with matching recorded extractions in demo_data/extractions/.
- ui/merchant.py + ui/lender.py + thin app.py: role selector labelled as
  convenience-not-access-control; offline demo banner; chat interview with
  don't-know button, record->transcribe->confirm voice; doc upload with
  per-fact confirm; lender view has evidence table w/ provenance, components,
  scenarios, six dimensions, memo snapshots + diff, notes, human decision.
- Fixed real bug: invoice outstanding was written into supplier_dues_inr,
  shadowing the merchant declaration.
- Aligned khata convention: debit=money in (receipts), credit=money out;
  reconciliation uses khata_debit_total_inr for cash corroboration.
- tests: +test_data.py (4). Suite: 84 passed.

## M7: E2E, docs, report
- Added tests/test_e2e.py: headless full journey on MockProvider (DEMO01 select, interview answers, doc upload, sales-gap discrepancy -> follow-up -> cash-sales answer -> partially_explained, capacity indicative_range, memo before/after, store save/restore replay) plus AppTest smoke checks are NOT in pytest (manual). 86 tests green.
- Rewrote README to match implementation; documented DEMO_MODE, honest limitations.
- Known gap: several Kannada question templates are English placeholders marked TODO-kn; default model IDs not re-verified against live provider docs.

## D11 (partial — Kannada blocked)
- Hindi dues/receivables lines rewritten for unambiguous direction.
- 4 new real kn templates written; 6 remain English TODO-kn placeholders.
- Blocker documented in docs/KANNADA_TODO.md: agent Kannada generation was
  unreliable this pass (ASCII leakage / malformed output); needs native
  review or a verified retry.

## Pilot Phase A — S0 design
- Tagged demo-final-v1, branched pilot-mvp. Streamlit 1.65.0 already has
  st.login/st.user/st.logout (OIDC) — no upgrade needed.
- docs/PILOT_DESIGN.md: modes, OIDC+dev_fake auth, SQLAlchemy/Alembic schema,
  Principal-first repos, PlatformDataProvider + uploaded_statement policy,
  consent gate, quotas, CLI admin. Demo mode untouched.

## Pilot Phase A — S1+S2
- S1: pilot package (config fail-closed, db engine, Core models, identity,
  policy, repo) + Alembic 0001 (up/down tested on SQLite). sqlalchemy
  2.0.59 / alembic 1.20.1 pinned (pilot-only deps).
- S2: services (ensure_user/bootstrap-admin rule, profile, consents,
  submit/unshare, lender_queue with consent-gated contact), scripts/admin.py
  CLI (bootstrap-admin, create-org, invite-lender, assign-case,
  set-account-status, list-audit/users/orgs). Invitations: sha256 hash,
  7-day expiry, single-use, email-match.
- lender list_cases now enforces assigned/org-wide visibility (was leaking
  all org-shared cases). Merchant contact gated by contact_sharing consent.
- 122 tests green.

## Pilot Phase A — S3 (engine integration, part 1)
- ai/platform_data.py: PlatformDataProvider (Synthetic/UploadedStatement/
  Null). Uploaded CSV -> upi_sales_* facts, source_type=uploaded_statement,
  document_extracted only. Image/PDF statement via LLM under consent ctx.
- evidence.py: new source_type uploaded_statement (never source_verified).
- cashflow.py: _observed_revenue prefers platform-verified, falls back to
  uploaded statements labelled document-extracted; conservative scenario
  counts it per flagged default policy. DEMO01 numbers unchanged.
- llm.py: ProcessingContext + ConsentRequired gate for real providers
  (mock exempt). ctx threaded through bill_reader/interview transcribe.
- pilot/filestore.py: FileStore iface, LocalFileStore (private dir, random
  keys), S3FileStore (lazy boto3, SSE). validate_upload ext+magic+mime+size.
- pilot/engine_bridge.py: ledger<->DB bridge, interview answer/next_question,
  ingest_upload (consent+quota+dedupe), memo build/save. Merchant financing
  range hidden by default.
- repo: document extraction_json, find_by_sha dedupe, document_extractions.
- tests/test_llm.py: 3 calls now pass ctx=_ctx() (consent gate is a
  behavioural change; retry logic unchanged). 130 tests green.

## Pilot Phase A — S3b/S4 (web auth, merchant + lender UI)
- pilot/web.py: current_identity/current_principal rebuilt every rerun;
  dev_fake picker (local only), OIDC via st.login/st.user, session case_id
  re-validated each rerun (get_case_or_none -> None on stale/foreign id).
- ui/pilot_merchant.py: welcome, consent gate (terms -> AI processing,
  declinable), profile onboarding, dashboard (cases, progress, new/resume),
  case wizard reusing InterviewEngine via engine_bridge, upload ingest,
  submit-to-org sharing, withdraw sharing, deletion request, JSON export.
- ui/pilot_lender.py: shared-case queue, memo component table, scenarios,
  reconciliation, evidence, authorised document download, review notes,
  decisions pinned to memo versions, org_admin assignment control.
- app.py: thin router — APP_MODE=demo/DEMO_MODE=1 keeps the original demo
  untouched; pilot mode fails closed on bad config/missing schema.
- 130 tests green.

## Pilot Phase A — S5 (isolation/security tests + hardening)
- repo hardening found by the isolation suite: disabled accounts now denied
  on EVERY repo call (_check_active); lenders/platform_admin can no longer
  write turns/facts/memos/documents (merchant-owner only); document delete
  is merchant-owner only; platform_admin loses all case-content access
  (metadata + legal_hold retained, profile redacted); case assignment is
  org_admin-only (platform_admin removed).
- engine_bridge.ingest_upload: ownership checked before consent/quota so
  foreign ids get NotFound, not Forbidden.
- tests/test_pilot_isolation.py: 30-function wrong-principal NotFound
  matrix (merchant B, foreign-org lender, platform_admin), unassigned vs
  assigned lender, role boundaries, identity (issuer,sub) mapping,
  duplicate login, disabled account, stale session case_id, sharing
  withdrawal revocation, contact-consent gating, retention purge
  (legal_hold respected), static no-raw-SQL-outside-repo guard.
- tests/test_pilot_flow.py EDIT (behaviour change): test_unassigned_
  lender_denied now assigns via a real org_admin — platform_admin can no
  longer assign cases.
- repo.purge_expired + scripts/purge.py: retention purge for closed cases
  (RETENTION_DAYS), legal_hold skipped, tombstones kept, audited.
- tests/test_pilot_postgres.py: smoke test, skipped unless DATABASE_URL_TEST.
- 151 passed, 1 skipped (Postgres) green.
