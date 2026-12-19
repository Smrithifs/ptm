"""Scripted DEMO01 snapshot flow (D12).

Runs the full offline journey and snapshots the credit memo at three points:

  1. ``before_cash_sales``  - immediately BEFORE the merchant answers the
     cash-sales question (the clarification at the heart of the demo).
  2. ``after_cash_sales``   - immediately AFTER that answer is committed.
     The diff between 1 and 2 isolates the effect of the clarification.
  3. ``after_documents``    - after the supplier invoice + khata page are
     uploaded, extracted, validated and reconciled.

Prints the repayment-capacity range at each snapshot and writes the three
memo dicts to ``demo_data/memo_snapshots.json``. Runs fully offline via the
recorded MockProvider responses in ``demo_assets/``.

Usage:  python scripts/demo_snapshots.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ai.bill_reader import ingest_document, read_document      # noqa: E402
from ai.credit_memo import build_memo                          # noqa: E402
from ai.evidence import EvidenceLedger                          # noqa: E402
from ai.interview import InterviewEngine                       # noqa: E402
from ai.platform_facts import load_merchant_facts              # noqa: E402
from ai.reconciliation import run_reconciliation               # noqa: E402
from data.synthetic_merchants import load_merchants            # noqa: E402

DEMO_ID = "DEMO01"
ASSETS = ROOT / "demo_assets"
OUT = ROOT / "demo_data" / "memo_snapshots.json"

# Same scripted answers as tests/test_e2e.py — slot-keyed, order-independent.
DEMO_ANSWERS = {
    "monthly_sales": "200000",
    "cash_sales": "90000",
    "other_digital": "don't know",
    "inventory_purchases": "70000",
    "supplier_credit_days": "30",
    "supplier_dues": "40000",
    "rent": "12000",
    "wages": "18000",
    "utilities": "3500",
    "receivables": "6000",
    "existing_debt": "54000",
    "monthly_instalment": "4500",
    "loan_purpose": "restock before festival season",
    "requested_amount": "50000",
}


def _capacity_summary(memo: dict) -> str:
    cap = memo.get("repayment_capacity", {})
    status = cap.get("status")
    rng = cap.get("indicative_principal_inr")
    if status == "indicative_range" and rng:
        return f"{status}: Rs {rng['low']:,} - {rng['high']:,}"
    return f"{status}: {cap.get('missing', cap.get('reason', ''))}"


def run_demo_snapshots(lang: str = "en") -> dict:
    """Drive the DEMO01 journey; return {label: memo_dict}."""
    demo = next(m for m in load_merchants() if m["id"] == DEMO_ID)
    ledger = EvidenceLedger(DEMO_ID)
    load_merchant_facts(ledger, demo)
    eng = InterviewEngine(ledger, lang)

    snaps: dict[str, dict] = {}
    cash_seen = False
    for _ in range(60):
        q = eng.next_question()
        if q is None:
            break
        answer = DEMO_ANSWERS.get(q.slot_id, "don't know")
        if q.slot_id == "cash_sales" and not cash_seen:
            snaps["before_cash_sales"] = build_memo(
                ledger, demo, version="before_cash_sales")
            res = eng.answer(answer)
            snaps["after_cash_sales"] = build_memo(
                ledger, demo, version="after_cash_sales")
            cash_seen = True
            if res.get("status") == "confirm":
                # scripted answers are plain digits; defensive only
                eng.answer("yes")
            continue
        eng.answer(answer)

    # ---- documents -----------------------------------------------------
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
    snaps["after_documents"] = build_memo(ledger, demo, documents=docs,
                                          version="after_documents")
    return snaps


def main() -> None:
    snaps = run_demo_snapshots()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(snaps, indent=2, default=str))
    print(f"DEMO01 snapshot flow -> {OUT}\n")
    order = ["before_cash_sales", "after_cash_sales", "after_documents"]
    for label in order:
        memo = snaps[label]
        dims = memo.get("dimensions", {})
        fin = dims.get("financial_condition", {})
        rec = dims.get("reconciliation_status", {})
        print(f"[{label}]")
        print(f"  capacity : {_capacity_summary(memo)}")
        print(f"  fin_cond : {fin.get('status')}")
        print(f"  reconcil : {rec.get('status')} "
              f"(open={rec.get('open_discrepancies')})")
        print()


if __name__ == "__main__":
    main()
