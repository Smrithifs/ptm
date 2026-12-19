# Compliance notes — Bolo Credit pilot (Phase A)

**This document is not legal advice.** It records what official sources say
and how they map onto this prototype. A consent record in the database is
NOT compliance. This pilot handles synthetic and test identities only and
must not process real personal data until privacy, security and legal
review are complete.

Access date for all sources: **2026-12-19**.

## Sources actually opened

| Source | URL | What was checked |
|---|---|---|
| Digital Personal Data Protection Act, 2023 (Act No. 22 of 2023), MeitY-hosted Gazette copy | https://www.meity.gov.in/static/uploads/2024/02/Digital-Personal-Data-Protection-Act-2023.pdf | Act text: definitions (Data Fiduciary, Data Principal, personal data), grounds for processing incl. consent (s.4, s.6), notice (s.5), children's data (s.9), significant-data-fiduciary duties (s.10), data-principal rights (s.11–14), penalties (Ch. VIII) |
| India Code entry for the same Act | https://www.indiacode.nic.in/handle/123456789/22037 | Confirms Act ID 2023-22, assent 11 Aug 2023, chapter/section index |
| DPDP Rules, 2025 (MeitY page) | https://www.meity.gov.in/documents/act-and-policies/digital-personal-data-protection-rules-2025-gDOxUjMtQWa | Rules notified 13 Nov 2025 (per PIB release https://www.pib.gov.in/PressReleasePage.aspx?PRID=2202901&lang=2&reg=3 — also opened); phased commencement dates (e.g. notice rule from 13 May 2027 per rule index) |
| Reserve Bank of India (Digital Lending) Directions, 2025 | https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12848 | Applicability to Regulated Entities (banks/NBFCs), Lending Service Provider (LSP) framework, data-privacy and fair-practices expectations, LSP-app directory (para 17, effective 15 Jun 2025), multi-RE LSP rules (para 6, effective 1 Nov 2025) |

Not accessed / not relied on: any RBI circular older than the 2025
Directions (superseded), state-level money-lending laws, sector-specific
NBFC directions — all out of scope for this prototype review.

## Findings, sorted

### Applies to this prototype (we are the data fiduciary for pilot data)

- **Consent must be free, specific, informed and unconditional** (DPDP
  s.6; notice content per s.5). The pilot records `consents` rows with
  `policy_version`, `granted_at`, `withdrawn_at` and gates AI processing on
  an explicit `ai_processing` consent; registration alone grants nothing.
  GAP: the in-app consent text is minimal — it must be reviewed against
  s.5 notice requirements (description of data, purpose, rights) before
  any real user.
- **Purpose limitation** (s.4/s.6): data may be processed only for the
  purpose consented to. The pilot scopes consents per case
  (`case_sharing`, `contact_sharing`) and merchants can withdraw; lender
  access is revoked on withdrawal. Verified by tests.
- **Data-principal rights** (s.11–14): access, correction/erasure,
  grievance. The pilot implements JSON export of the merchant's own case
  data and a deletion path (file deletion + content redaction + tombstone,
  legal_hold override). GAP: no in-UI erasure/correction workflow and no
  grievance channel — Phase B scope.
- **Reasonable security safeguards** (DPDP s.8(3) via Rules; breach
  intimation s.8(6)/(7)): the pilot has ownership-scoped access control,
  audited admin actions, hashed invite tokens, no document bytes in the
  DB, validated uploads. GAP: no encryption-at-rest configuration in code
  (delegated to Postgres/S3 bucket settings — must be configured and
  evidenced), no breach-response procedure, no DPO/Data Protection Board
  intimation workflow.
- **Retention**: configurable `RETENTION_DAYS` + `scripts/purge.py`
  (closed cases only, legal_hold respected, tombstones kept). Whether the
  default 365 days is defensible is a legal/policy decision, not a code
  one.

### Depends on the regulated lending partner (not ours to decide)

- **RBI Digital Lending Directions, 2025** apply to Regulated Entities
  (banks, NBFCs, etc.) and their Lending Service Providers. Whether Bolo
  Credit is an LSP, a technology service provider, or something else is a
  structural/legal question that determines which provisions bite —
  including the LSP-app directory (para 17), the ban on LSPs holding
  borrower funds, fair-lending conduct, and prescribed key-fact
  statements to borrowers.
- Credit-decision accountability, interest-rate fairness, recovery-practice
  rules, and any algorithmic-decision explainability duties sit with the
  RE and its regulators, not with this evidence-assembly prototype.
- If a Paytm/UPI data partnership is ever authorised (the `NullProvider`
  placeholder), data-sharing terms will be governed by that agreement and
  likely DPDP s.6/s.8 again — separate review needed.

### Needs legal review before any real data

- Whether the platform is a "Data Fiduciary" vs "Data Processor" for
  lender-shared case data (we store it; the lender decides on it).
- Whether merchant-uploaded financial documents constitute "personal
  data" requiring the full s.5 notice at upload time (likely yes for
  contact/business identifiers).
- Cross-border transfer implications if the AI provider or S3 region is
  outside India (DPDP s.16 restrictions on notified countries).
- Whether children can be merchants (s.9 verifiable-parental-consent) —
  presumably excluded by business context, but unverified.
- Insurance/contractual terms with the IdP (Auth0/Google) for identity
  data, and whether Streamlit Community's OIDC flow meets the pilot's
  threat model (it is a prototype-grade integration).
- Any state money-lending or fintech-sandbox requirements for the lending
  partner.

## Explicit non-claims

- We do NOT claim DPDP compliance, RBI compliance, or any regulatory
  approval. Nothing here has been reviewed by counsel.
- The `consents` table is evidence of *our* process, not proof of
  compliance — wording, timing and coverage still need legal sign-off.
- Demo mode (`DEMO_MODE=1`) uses synthetic data only and makes no network
  calls; the compliance questions above apply to pilot mode with real
  (even if test) identities.
