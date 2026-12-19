# Bolo Credit — Architecture

A prototype of a merchant financial-evidence system for a regulated lender. Python +
Streamlit only. All financial figures are synthetic.

## Principles (non-negotiable)

- Deterministic financial logic. The LLM only (a) reads documents, (b) extracts
  answers into Pydantic schemas, (c) optionally rephrases questions. It never decides
  which facts count as verified, which question is asked, or any lending outcome.
- Extraction confidence and verification status are separate fields and never
  auto-convert. LLM output is untrusted until validated.
- Missing evidence is not weak finances, and low extraction confidence is not credit
  risk. These are reported as separate dimensions, never one score.
- Declared sales above UPI sales are not fraud. A supplier invoice is a single
  purchase; its period is `unknown` unless the document establishes one.
- Every lender-facing number traces to fact IDs with source, method and status.
  The memo never contains an approve/decline verdict.

## Modules

| Module | Role |
|---|---|
| `ai/llm.py` | The only provider-call code (gemini/openai/anthropic/mock). Retries with backoff on 429/5xx/timeouts; per-provider errors with no response-body leakage; Pydantic-validated JSON parsing. |
| `ai/evidence.py` | Pydantic v2 evidence model: `Fact`, `Period`, validation rules (non-negative, finite, ceiling, valid dates, `derived` facts must cite input fact ids). Append-only `EvidenceLedger` with supersession and JSON round-trip. |
| `ai/bill_reader.py` | Classifies an uploaded image as `SupplierInvoice`, `KhataLedger` or `OtherDocument`, extracts via multimodal LLM, validates arithmetic (line totals, subtotal+tax, khata running balance), infers period (never invents one), flags duplicates, emits ledger facts. |
| `ai/reconciliation.py` | Deterministic discrepancy engine over the ledger. Compares only semantically/temporally comparable facts. Outputs separate lists: `data_inconsistencies`, `missing_information`, `potential_risks`, `extraction_issues`, `unresolved_declarations`. Resolution status can move to `partially_explained` when follow-up facts arrive. |
| `ai/cashflow.py` | Component table (UPI revenue, declared cash, other digital, inventory purchases, COGS, rent, wages, utilities, opex, supplier dues, receivables, debt service). Each component is `available`/`estimated`/`missing` with fact ids. No double counting. Conservative/base/upside scenarios. `insufficient_evidence` instead of a point estimate when essential inputs are missing. |
| `ai/capacity.py` | Converts conservative monthly capacity minus existing obligations (with safety buffer) to an illustrative principal via the standard EMI formula. All defaults in one config object, labelled illustrative. Reports six separate dimensions; no composite score. |
| `ai/credit_memo.py` | Assembles the lender memo from capacity + reconciliation + evidence completeness, keeps `before`/`after` version diffs. No verdict words. |
| `ai/interview.py` | Deterministic state machine over question slots (multilingual static templates; optional LLM rephrase + extraction). Records `merchant_declared` facts, re-runs reconciliation, respects a hard question cap, honours "don't know". Voice = record-and-transcribe with transcript confirmation. |
| `ai/store.py` | SQLite persistence: cases, turns, facts, documents, discrepancies, questions, memo versions, lender notes/decisions, append-only audit log. Save/restore/replay. |
| `data/synthetic_merchants.py` | Seeded generator: 20 merchants + hand-crafted DEMO01. UPI with weekday seasonality, cash sales, supplier ledger, receivables, opex, obligations, repayment history correlated with activity. Deterministic; not a trained model. |
| `ui/merchant.py`, `ui/lender.py` | Streamlit views. `app.py` is a thin role-router. Demo-role selector is a convenience, not access control. |
| `scripts/make_demo_docs.py` | Renders the DEMO01 invoice and khata images (Pillow) into `demo_assets/` plus recorded extraction JSON. |

## Data flow

```
synthetic merchant (UPI series, obligations, history)
        │  source_verified facts
        ▼
merchant interview ──► extraction ──► merchant_declared facts ─┐
document upload ──► bill_reader ────► document_extracted facts ─┤
                                                                 ▼
                                              EvidenceLedger (append-only)
                                                                 ▼
                                        reconciliation.py ──► discrepancies
                                                                 ▼
                                              interview.py selector ──► next question
                                                                 ▼
                                        cashflow.py + capacity.py ──► memo
                                                                 ▼
                                        credit_memo.py (before/after diff)
                                                                 ▼
                                        ui/lender.py + store.py (SQLite)
```

Facts are the only currency between stages. The interview engine reads open
discrepancies and missing slots from the ledger; the memo reads only ledger facts,
never raw dicts.

## Dependencies (why each is needed)

- `streamlit` — required UI framework.
- `requests` — HTTP for LLM providers (already used).
- `python-dotenv` — loads `.env` keys.
- `pandas` — UPI trend table/chart in the UI.
- `pytest` — test runner.
- `pydantic` v2 — schema validation for facts and all LLM outputs. Justified: money
  must be integer/Decimal and every LLM reply must validate before use.
- `pillow` — renders demo document images offline. Test/dev tool only.

No vector DB, no agent framework, no microservices, no new datastore beyond SQLite.
