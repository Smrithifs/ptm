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
