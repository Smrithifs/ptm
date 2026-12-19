"""Case helpers for demo mode: persistence, AI consent, sample journey."""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from ai import llm
from ai.bill_reader import ingest_document, read_document
from ai.credit_memo import build_memo
from ai.evidence import EvidenceLedger
from ai.interview import InterviewEngine
from ai.platform_facts import load_merchant_facts
from ai.store import CaseStore

DB_PATH = "bolo_credit.db"
ASSETS = Path(__file__).resolve().parent.parent / "demo_assets"
SAMPLE_DOCS = {"Supplier invoice": ASSETS / "demo_invoice.png",
               "Khata page": ASSETS / "demo_khata.png"}
# Scripted answers for the DEMO01 walkthrough (synthetic).
SAMPLE_ANSWERS = {
    "monthly_sales": "200000", "cash_sales": "90000", "other_digital": "don't know",
    "inventory_purchases": "70000", "supplier_credit_days": "30",
    "supplier_dues": "40000", "rent": "12000", "wages": "18000",
    "utilities": "3500", "receivables": "6000", "existing_debt": "54000",
    "monthly_instalment": "4500", "loan_purpose": "Restock before festival season",
    "requested_amount": "50000"}


def offline() -> bool:
    return llm.demo_mode() or llm.provider_name() == "mock" or not llm.api_key()


def demo_answer_for(q) -> str:
    """The scripted answer for a demo question (clarifies -> 'don't know')."""
    return "don't know" if getattr(q, "clarify", False) \
        else SAMPLE_ANSWERS.get(q.slot_id, "don't know")


def reset_case(store: CaseStore, merchant: dict, case_id: str) -> None:
    """Reset the demo case: close it and drop all session state so the next
    render starts a fresh case. Demo mode only — never wired for real data."""
    store.set_case_status(case_id, "closed")
    for k in (f"case_{merchant['id']}", f"engine_{case_id}",
              f"doc_{case_id}", "doc_note"):
        st.session_state.pop(k, None)


def ai_context(case_id: str) -> llm.ProcessingContext:
    """Consent given on screen for this case, passed to the provider gate."""
    return llm.ProcessingContext(
        ai_processing_consent=bool(st.session_state.get(f"consent_{case_id}")),
        provider_enabled=True, case_id=case_id)


def documents(store: CaseStore, case_id: str) -> list[dict]:
    """Stored document readings in the shape the reconciler expects."""
    return [d["extraction"] for d in store.documents(case_id)]


def snapshot(store: CaseStore, case_id: str, ledger: EvidenceLedger,
             merchant: dict, name: str) -> None:
    store.save_memo(case_id, name, build_memo(
        ledger, merchant, documents=documents(store, case_id), version=name))


def new_case(store: CaseStore, merchant: dict, lang: str) -> tuple[str, EvidenceLedger]:
    case_id = store.create_case(merchant["id"], lang)
    ledger = EvidenceLedger(merchant["id"])
    load_merchant_facts(ledger, merchant)
    store.save_facts(case_id, ledger.all())
    snapshot(store, case_id, ledger, merchant, "UPI records only")
    return case_id, ledger


def submit(store: CaseStore, case_id: str, eng: InterviewEngine, merchant: dict,
           answer: str, via: str = "") -> dict:
    """Answer the current question and persist the turn and any new fact."""
    q = eng.next_question()
    if q is None:
        return {"status": "done"}
    res = eng.answer(answer)
    if res["status"] != "confirm":      # a pending confirmation is not an answer yet
        store.add_turn(case_id, {
            "seq": q.seq, "slot": q.slot_id, "question": q.text, "answer_text": answer,
            "status": res["status"], "fact_id": res.get("fact_id"),
            "note": via or res.get("note", "")})
        store.save_facts(case_id, eng.ledger.all())
        if eng.done_reason:
            snapshot(store, case_id, eng.ledger, merchant, "After interview")
    return res


def fill_sample_answers(store, case_id, eng, merchant) -> None:
    for _ in range(40):
        q = eng.next_question()
        if q is None:
            return
        # a one-time "which is right?" re-ask keeps the first answer
        submit(store, case_id, eng, merchant,
               "don't know" if q.clarify else SAMPLE_ANSWERS.get(q.slot_id, "don't know"),
               via="sample answer")


def read(store, case_id, merchant, data: bytes, mime: str,
         recorded: bool = False) -> dict:
    return read_document(data, mime, merchant["id"],
                         known_documents=documents(store, case_id),
                         ctx=ai_context(case_id), use_recorded=recorded)


def accept_document(store, case_id, ledger, merchant, out: dict) -> None:
    """The merchant has checked the values: record them as evidence."""
    out = {**out, "facts": [f.model_copy(update={"merchant_confirmation": "confirmed"})
                            for f in out["facts"]]}
    ingest_document(out, ledger)
    store.save_document(case_id, out)
    store.save_facts(case_id, ledger.all())
    kind = "khata" if out["document_type"] == "khata" else "invoice"
    snapshot(store, case_id, ledger, merchant, f"After {kind}")


def build_sample_case(store: CaseStore, merchant: dict) -> str:
    """Complete DEMO01 journey from recorded document readings (no network)."""
    case_id, ledger = new_case(store, merchant, "en")
    eng = InterviewEngine(ledger, "en")
    fill_sample_answers(store, case_id, eng, merchant)
    for path in SAMPLE_DOCS.values():
        out = read(store, case_id, merchant, path.read_bytes(), "image/png",
                   recorded=True)
        accept_document(store, case_id, ledger, merchant, out)
    return case_id
