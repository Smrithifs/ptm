# Bolo Credit

A hackathon prototype of a merchant financial-evidence system for a regulated
lender. It interviews a merchant in English, Hindi or Kannada, reads khata /
supplier-invoice photos, reconciles everything into an append-only evidence
ledger, and produces an explainable memo with six separate dimensions and an
indicative capacity range. **The lender makes the final decision.** The app
never outputs an approve or reject verdict.

> **Synthetic data only.** All merchants, UPI series, documents and figures are
> generated or hand-crafted for the demo. Do not upload real documents.

## Setup

Python 3.10+ (developed on 3.10; 3.11 also works).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`:

- `LLM_PROVIDER`: `gemini`, `openai`, `anthropic` or `mock`.
- `LLM_API_KEY`: your key (live mode only). Never committed; `.env` is git-ignored.
- `LLM_MODEL`: optional override for the provider model ID. Defaults live in
  `ai/llm.py` (`DEFAULT_MODELS`) and were **not re-verified against live
  provider docs** in this environment — set `LLM_MODEL` explicitly if your
  provider rejects them. Check a live key with `python scripts/live_check.py`
  (never run in tests; prints provider, model ID and pass/fail only).
- `LLM_MAX_TOKENS`: optional override.

## Run

```bash
pytest                 # full test suite (no network needed)
streamlit run app.py   # live mode if a key is set, else offline demo mode
```

**Offline demo mode**: set `DEMO_MODE=1`, use `LLM_PROVIDER=mock`, or simply
leave `LLM_API_KEY` empty. The app banner tells you which mode is active.
In demo mode the two pre-rendered documents in `demo_assets/` are the only
files that can be read (matched by content hash to recorded extractions in
`demo_data/extractions/`); the interview parser is fully deterministic and
needs no model at all.

To regenerate the demo documents:

```bash
python scripts/make_demo_docs.py
```

## Demo flow

1. **Pick a role.** The sidebar "Merchant / Lender" selector is a convenience,
   not access control — it is labelled as such on screen.
2. **Merchant view.** Pick a synthetic merchant (DEMO01 is the guided kirana
   demo). The adaptive interview asks one question at a time — follow-ups are
   triggered by discrepancies, not a fixed script. "I don't know" is a valid,
   recorded answer. Voice input records audio, transcribes it, and shows the
   transcript for confirmation — it is record-and-transcribe, not a live voice
   conversation.
3. **Upload documents.** Upload `demo_assets/demo_invoice.png` (a ₹38,000
   supplier invoice with no stated period) and `demo_assets/demo_khata.png`
   (a 14-day cash-book page). Extracted values are shown for confirmation
   before being added to the evidence ledger.
4. **Watch reconciliation.** DEMO01 declares ₹2,00,000/month sales against
   ~₹1,10,000 observed UPI — a ~₹90,000 gap. The khata supports roughly
   ₹40,000/month (a labelled *derived estimate*, never a verified figure), so
   the gap becomes `partially_explained` with supported and unsupported
   amounts shown separately.
5. **Lender view.** Pick the case to see the profile, UPI trend, the full
   evidence table with provenance (source, method, status, period,
   confidence), the component table (available/estimated/missing), the six
   separate dimensions, capacity scenarios with their assumptions, memo
   snapshots and the before/after diff, lender notes and the human-only
   decision.

## Layout

```
app.py                     thin Streamlit router (role selector)
ui/merchant.py             interview, uploads, progress
data/synthetic_merchants.py  seeded generator: 20 merchants + DEMO01
ui/lender.py               evidence, components, dimensions, memo diff, decision
ai/llm.py                  only provider code; retries, schema-validated JSON,
                           MockProvider for demo/tests
demo_data/                 recorded extractions + mock responses
ai/evidence.py             Pydantic Fact/Period + append-only EvidenceLedger
ai/platform_facts.py       UPI windows + repayment records -> verified facts
ai/bill_reader.py          classify/extract/validate documents -> facts
ai/reconciliation.py       deterministic discrepancy engine (5 output lists)
ai/interview.py            adaptive state machine, en/hi/kn templates
ai/cashflow.py             component table + conservative/base/upside scenarios
ai/capacity.py             EMI-based indicative range + six dimensions
ai/credit_memo.py          memo assembly + before/after diff (no verdict)
ai/store.py                SQLite persistence + append-only audit log
scripts/make_demo_docs.py  renders demo invoice/khata PNGs
tests/                     80+ tests, all offline
docs/ARCHITECTURE.md       module map and data flow
docs/PROGRESS.md           milestone log
```

## Honest limitations

- Financial logic is deterministic, but several judgement calls are documented
  assumptions, not lender policy: the 50% base-scenario cash haircut, the COGS
  fallback ratio, the 20% safety buffer, the 18%/12-month EMI illustration.
- Khata debit/credit columns are treated as money-in/money-out; real khata
  conventions vary.
- An invoice with no stated billing period is a single purchase — it is never
  converted into a monthly cost.
- Extraction quality and verification status are separate fields; low LLM
  confidence is not credit risk, and missing evidence is not weak finances.
- There is no composite credit score and no validated prediction accuracy.
- Hindi and Kannada question templates are **written but not yet reviewed by
  a native speaker**; several newer slots still use English placeholders
  marked `TODO-kn` (see `docs/KANNADA_TODO.md`).
- Pilot mode (`APP_MODE=pilot`) has had **no security review** and must not
  face real users; all data is synthetic/test identities only. See
  `docs/PILOT_SETUP.md` and `docs/COMPLIANCE_NOTES.md`.
- SQLite store is a prototype: no encryption, no access control.
- Default model IDs in `ai/llm.py` were **not re-verified against live
  provider docs** in this environment — set `LLM_MODEL` explicitly if needed.
