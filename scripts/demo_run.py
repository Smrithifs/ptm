"""Headless DEMO01 demo-run: the whole merchant journey with checkpoints.

Runs the interview, both sample documents (recorded extraction — no
network), reconciliation, and the before/after memos. Prints each step
with timing and exits NON-ZERO if any checkpoint fails:

  1. sales gap detected after the monthly-sales answer
  2. reconciliation reaches partially_explained after documents
  3. repayment capacity ends as an indicative_range
  4. before/after memo diff is non-empty

Usage:  python scripts/demo_run.py     (exit 0 = demo healthy)
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ai.bill_reader import ingest_document, read_document      # noqa: E402
from ai.credit_memo import build_memo, diff_memos              # noqa: E402
from ai.evidence import EvidenceLedger                          # noqa: E402
from ai.interview import InterviewEngine                       # noqa: E402
from ai.platform_facts import load_merchant_facts              # noqa: E402
from ai.reconciliation import run_reconciliation               # noqa: E402
from data.synthetic_merchants import load_merchants            # noqa: E402
from scripts.demo_snapshots import DEMO_ANSWERS, DEMO_ID, ASSETS  # noqa: E402


def _t0():
    return time.monotonic()


def _step(name, t0, ok=True, detail=""):
    print(f"  [{time.monotonic() - t0:5.2f}s] {name}: "
          f"{'OK' if ok else 'FAIL'} {detail}")
    return ok


def main() -> int:
    checks = []
    t_all = _t0()
    demo = next(m for m in load_merchants() if m["id"] == DEMO_ID)
    ledger = EvidenceLedger(DEMO_ID)
    load_merchant_facts(ledger, demo)

    # ---------------- interview -------------------------------------
    t = _t0()
    eng = InterviewEngine(ledger, "en")
    gap_found = False
    before, after = None, None
    seq = []
    for _ in range(60):
        q = eng.next_question()
        if q is None:
            break
        seq.append(f"{q.slot_id}{'*' if q.clarify else ''}")
        answer = DEMO_ANSWERS.get(q.slot_id, "don't know")
        if q.slot_id == "cash_sales" and before is None:
            before = build_memo(ledger, demo, version="before_cash_sales")
        res = eng.answer(answer)
        if res.get("needs_confirm"):
            eng.answer("yes")
        if q.slot_id == "cash_sales" and before is not None and after is None:
            after = build_memo(ledger, demo, version="after_cash_sales")
        if eng.report is not None and any(
                d.type in ("unexplained_sales_gap", "declared_below_observed")
                for d in eng.report.data_inconsistencies):
            gap_found = True
    checks.append(_step("interview", t, ok=eng.done_reason == "complete",
                        detail=f"{len(seq)} questions, done={eng.done_reason}"))
    checks.append(_step("sales gap detected", t, ok=gap_found))
    dupes = {s for s in seq if seq.count(s) > 1}
    checks.append(_step("no slot asked twice (pre-docs)", t,
                        ok=not dupes, detail=f"dupes={dupes or 'none'}"))
    print("    sequence:", " -> ".join(seq))

    # ---------------- documents --------------------------------------
    t = _t0()
    docs = []
    for name in ("demo_invoice.png", "demo_khata.png"):
        img = (ASSETS / name).read_bytes()
        out = read_document(img, "image/png", DEMO_ID,
                            known_documents=[
                                {"document_id": d["document_id"],
                                 "document_type": d["document_type"],
                                 "fingerprint": d["fingerprint"]}
                                for d in docs])
        docs.append(out)
        ingest_document(out, ledger)
    run_reconciliation(ledger, documents=docs)
    memo = build_memo(ledger, demo, documents=docs, version="after_documents")
    recon = memo.get("reconciliation", {})
    statuses = {d.get("resolution_status") for d in
                recon.get("data_inconsistencies", [])}
    checks.append(_step("documents ingested", t, ok=len(docs) == 2,
                        detail=f"{[d['document_type'] for d in docs]}"))
    checks.append(_step("reconciliation partially_explained", t,
                        ok="partially_explained" in statuses
                        or recon.get("status") == "partially_explained",
                        detail=f"statuses={statuses}"))

    # ---------------- memo checkpoints --------------------------------
    t = _t0()
    cap = memo.get("repayment_capacity", {})
    rng = cap.get("indicative_principal_inr") or {}
    checks.append(_step("capacity indicative_range", t,
                        ok=cap.get("status") == "indicative_range",
                        detail=f"{cap.get('status')} "
                               f"₹{rng.get('low')}-{rng.get('high')}"))
    if before and after:
        changes = diff_memos(before, after)
        checks.append(_step("before/after diff non-empty", t,
                            ok=len(changes) > 0,
                            detail=f"{len(changes)} changed fields"))
    else:
        checks.append(_step("before/after diff non-empty", t, ok=False,
                            detail="snapshots missing"))

    print(f"\nTOTAL {time.monotonic() - t_all:.2f}s — "
          f"{sum(checks)}/{len(checks)} checkpoints passed")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
