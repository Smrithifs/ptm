# Demo script — Bolo Credit (DEMO01)

The demo is fully offline: synthetic merchant, recorded document
extractions, no network, no keys needed.

## Quick health check (headless)

```bash
python scripts/demo_run.py        # exit 0 = all checkpoints pass
```

Real output (this machine, 2026-12-20):

```
  [ 0.01s] interview: OK 14 questions, done=complete
  [ 0.01s] sales gap detected: OK
  [ 0.01s] no slot asked twice (pre-docs): OK dupes=none
    sequence: monthly_sales -> cash_sales -> inventory_purchases -> rent ->
      wages -> utilities -> other_digital -> supplier_credit_days ->
      supplier_dues -> receivables -> existing_debt -> monthly_instalment ->
      loan_purpose -> requested_amount
  [ 0.00s] documents ingested: OK ['supplier_invoice', 'khata']
  [ 0.00s] reconciliation partially_explained: OK statuses={'partially_explained'}
  [ 0.00s] capacity indicative_range: OK indicative_range ₹45000-70000
  [ 0.00s] before/after diff non-empty: OK 5 changed fields

TOTAL 0.02s — 7/7 checkpoints passed
```

If `demo_run.py` exits non-zero, do NOT present the demo — fall back to a
screen recording (see bottom).

## Click path in the app

```bash
DEMO_MODE=1 streamlit run app.py      # or just: streamlit run app.py (no keys)
```

1. Role selector (sidebar): **Merchant**. Pick **Ravi Kirana Stores —
   DEMO01** (marked `[DEMO]`).
2. Language: English (हिन्दी/ಕನ್ನಡ also work; some kn strings are still
   English placeholders — see `docs/KANNADA_TODO.md`).
3. Click **Fill sample answers** — the interview runs itself (or click
   **Use demo answer** under each question to walk it manually).
4. Under "Bills and khata" click **Sample supplier invoice**, check the
   extracted values, click **These are right, add them**. Repeat for
   **Sample khata page**.
   - The screen says *"Demo mode: recorded extraction of a synthetic
     document — no live AI provider was used."* — this is expected; the
     readings are recorded, not live.
5. Switch role to **Lender** (sidebar) → the evidence table, component
   table, reconciliation items, six dimensions and the capacity khata
   are shown. Decision controls are human-only.

## Numbers to quote on screen (verified from demo_run.py)

- Capacity: **indicative range ₹45,000 – ₹70,000** (conservative FCF
  ₹12,079; obligations ₹4,500/mo verified EMI; supplier dues ₹40,000 are
  within the normal float of ₹70,000 → arrears ₹0 → no dues reduction;
  available for new debt ₹6,679/mo; EMI check ₹6,417.60 ≤ ₹6,679).
- Sales gap: declared ₹2,00,000/mo vs observed UPI ~₹1,14,755 supported /
  remainder flagged → `partially_explained` after documents.
- Supplier dues: declared ₹40,000 vs invoice outstanding ₹18,000 →
  partially explained.
- Before/after the cash-sales answer: exactly 5 changed memo fields,
  all attributable to the ₹90,000 cash-sales answer.

## If something fails

- `demo_run.py` non-zero → engine regression; do not demo live. Use a
  screen recording of a previous good run instead.
- App shows "OFFLINE DEMO MODE" warning → expected without `LLM_API_KEY`.
- Streamlit errors on start → check `pytest -q` is green first.
- For the presentation, a screen recording of `demo_run.py` output plus
  the lender view is an acceptable fallback.
