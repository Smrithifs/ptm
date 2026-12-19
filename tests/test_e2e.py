"""End-to-end headless test of the whole Bolo Credit journey on the mock
offline path: DEMO01 -> platform facts -> adaptive interview -> document
upload -> discrepancy -> follow-up -> reconciliation -> before/after memo ->
SQLite save/restore/replay. No network, no API keys."""
import os
from pathlib import Path

import pytest

from ai.bill_reader import read_document, ingest_document
from ai.credit_memo import build_memo, diff_memos
from ai.evidence import EvidenceLedger
from ai.interview import InterviewEngine
from ai.platform_facts import load_merchant_facts
from ai.reconciliation import run_reconciliation
from ai.store import CaseStore
from data.synthetic_merchants import load_merchants

# Demo-scripted answers keyed by SLOT (order-independent).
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
    "existing_debt": "54000",        # total outstanding, NOT an instalment
    "monthly_instalment": "4500",    # declared monthly EMI across loans
    "loan_purpose": "restock before festival season",
    "requested_amount": "50000",
}

ASSETS = Path(__file__).resolve().parent.parent / "demo_assets"


def _run_interview(eng: InterviewEngine, store=None, case_id=None):
    """Answer every question the selector asks, using slot-keyed answers."""
    asked = []
    for _ in range(40):
        q = eng.next_question()
        if q is None:
            break
        answer = DEMO_ANSWERS.get(q.slot_id, "don't know")
        res = eng.answer(answer)
        asked.append((q.slot_id, res["status"]))
        if store and case_id:
            store.add_turn(case_id, {
                "seq": q.seq, "slot": q.slot_id, "question": q.text,
                "answer_text": answer, "status": res["status"],
                "fact_id": res.get("fact_id"), "note": res.get("note", "")})
            store.save_facts(case_id, eng.ledger.all())
    return asked


def test_full_journey_demo01(tmp_path):
    demo = next(m for m in load_merchants() if m["id"] == "DEMO01")
    db = tmp_path / "case.db"
    store = CaseStore(db)
    case_id = store.create_case("DEMO01", "kn")

    ledger = EvidenceLedger("DEMO01")
    load_merchant_facts(ledger, demo)
    store.save_facts(case_id, ledger.all())

    eng = InterviewEngine(ledger, "kn")
    # snapshot "before" memo early: platform facts + whatever is declared so far
    asked = _run_interview(eng, store, case_id)
    assert eng.done_reason == "complete"
    slots_answered = {s for s, st in asked if st == "answered"}
    assert "monthly_sales" in slots_answered
    assert "cash_sales" in slots_answered
    # the sales gap must have triggered a cash_sales follow-up at some point
    followups = [h for h in eng.history if h.get("reason") == "followup"]
    assert any(h["slot"] == "cash_sales" for h in followups)

    memo_before = build_memo(ledger, demo, version="before")
    store.save_memo(case_id, "before", memo_before)

    # ---- documents ---------------------------------------------------
    docs = []
    for name in ("demo_invoice.png", "demo_khata.png"):
        img = (ASSETS / name).read_bytes()
        out = read_document(img, "image/png", "DEMO01",
                            known_documents=[{"document_id": d["document_id"],
                                              "document_type": d["document_type"],
                                              "fingerprint": d["fingerprint"]}
                                             for d in docs])
        assert out["status"] in {"ok", "needs_verification"}
        docs.append(out)
        store.save_document(case_id, out)
        ingest_document(out, ledger)
    store.save_facts(case_id, ledger.all())

    # ---- reconciliation after documents -------------------------------
    rep = run_reconciliation(ledger, documents=docs)
    gap = next((d for d in rep.data_inconsistencies
                if d.type == "unexplained_sales_gap"), None)
    assert gap is not None
    assert gap.resolution_status == "partially_explained"
    # supported ~₹40k (khata-derived estimate), unsupported remainder shown
    assert 30_000 < gap.supported_amount_inr < 50_000
    assert gap.unsupported_amount_inr > 20_000
    # khata extrapolation is a labelled derived estimate inside the
    # discrepancy — never written into the ledger as a verified figure
    assert gap.compared["khata_estimate_is_derived"] is True
    assert gap.compared["khata_monthly_estimate_inr"] is not None
    assert ledger.query(field="khata_monthly_equiv_inr") == []

    # supplier dues vs invoice outstanding -> partially explained
    dues = [d for d in rep.data_inconsistencies
            if d.type == "unexplained_supplier_dues"]
    assert dues and dues[0].resolution_status == "partially_explained"

    # ---- after memo + diff --------------------------------------------
    memo_after = build_memo(ledger, demo, documents=docs, version="after")
    store.save_memo(case_id, "after", memo_after)
    changes = diff_memos(memo_before, memo_after)
    paths = {c["path"] for c in changes}
    assert paths  # documents changed the numbers
    # every changed component value carries fact ids where identifiable
    comp_changes = [c for c in changes if "component_table" in c["path"]]
    assert all("fact_ids" in c for c in comp_changes)

    # ---- persistence: restore & replay --------------------------------
    store.save_facts(case_id, ledger.all())   # includes derived estimates
    ledger2 = store.load_ledger(case_id, "DEMO01")
    assert len(ledger2.all()) == len(ledger.all())
    # restored engine derives state from ledger + persisted turns: it must
    # not re-ask answered/declined slots; only one-time clarifications for
    # still-open discrepancies may remain.
    eng2 = InterviewEngine(ledger2, "kn", turns=store.turns(case_id))
    clarifies = 0
    for _ in range(40):
        q = eng2.next_question()
        if q is None:
            break
        assert q.slot_id not in {"monthly_sales", "inventory_purchases",
                                 "rent", "wages", "utilities",
                                 "loan_purpose", "requested_amount"}, \
            f"restored engine re-asked {q.slot_id}"
        clarifies += q.clarify
        res = eng2.answer(DEMO_ANSWERS.get(q.slot_id, "don't know"))
        if res.get("clarified"):
            pass  # superseding clarification answer recorded
    assert eng2.done_reason == "complete", eng2.done_reason
    assert clarifies <= 4          # bounded one-time re-asks only
    # every clarification superseded rather than duplicated
    superseded = [f for f in ledger2.all(include_superseded=True)
                  if f.supersedes]
    assert superseded
    # and no answered slot was re-asked as a fresh question
    fresh_reasks = [h["slot"] for h in eng2.history
                    if h.get("reason") == "missing_slot"
                    and h["slot"] in {t["slot"] for t in store.turns(case_id)
                                      if t["status"] == "answered"}]
    assert not fresh_reasks

    memos = store.memos(case_id)
    assert [m["version"] for m in memos] == ["before", "after"]
    audit = store.audit_entries(case_id)
    actions = {a["action"] for a in audit}
    assert {"case_created", "turn_added", "facts_added",
            "document_saved", "memo_saved"} <= actions
    store.close()


def test_journey_without_documents_still_works(tmp_path):
    " part 2: no uploads -> gap stays open, honest missing info."""
    demo = next(m for m in load_merchants() if m["id"] == "DEMO01")
    store = CaseStore(tmp_path / "c.db")
    cid = store.create_case("DEMO01", "en")
    ledger = EvidenceLedger("DEMO01")
    load_merchant_facts(ledger, demo)
    eng = InterviewEngine(ledger, "en")
    _run_interview(eng, store, cid)
    rep = run_reconciliation(ledger)
    gap = next((d for d in rep.data_inconsistencies
                if d.type == "unexplained_sales_gap"), None)
    # no khata -> nothing corroborates the cash claim
    assert gap is not None and gap.resolution_status == "open"
    assert gap.supported_amount_inr == 0
    memo = build_memo(ledger, demo, version="only_interview")
    assert memo["dimensions"]["reconciliation_status"]["open_discrepancies"] >= 1
    store.close()
