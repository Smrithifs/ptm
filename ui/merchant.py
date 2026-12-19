"""Merchant-facing view: language pick, chat-style adaptive interview,
document upload with extraction confirmation, progress.

Voice input is record-and-transcribe (not a live voice conversation): the
transcript is shown for the merchant to confirm before it is used.
"""
from __future__ import annotations

import streamlit as st

from ai import llm
from ai.bill_reader import read_document, ingest_document
from ai.credit_memo import build_memo
from ai.evidence import EvidenceLedger
from ai.interview import InterviewEngine, LANG_NAMES, transcribe
from ai.platform_facts import load_merchant_facts
from ai.store import CaseStore
from data.synthetic_merchants import load_merchants

DB_PATH = "bolo_credit.db"


def _store() -> CaseStore:
    return CaseStore(DB_PATH)


def _get_or_create_case(store: CaseStore, merchant_id: str, lang: str) -> str:
    """One open case per merchant in this prototype (session-cached)."""
    key = f"case_{merchant_id}"
    if key in st.session_state:
        return st.session_state[key]
    # reuse an existing open case for this merchant if present
    for c in store.list_cases():
        if c["merchant_id"] == merchant_id and c["status"] == "open":
            st.session_state[key] = c["case_id"]
            return c["case_id"]
    case_id = store.create_case(merchant_id, lang)
    st.session_state[key] = case_id
    return case_id


def _engine(store: CaseStore, merchant: dict, case_id: str, lang: str):
    """Rebuild engine state from the persisted ledger + turns."""
    key = f"engine_{case_id}"
    if key in st.session_state:
        return st.session_state[key]
    ledger = store.load_ledger(case_id, merchant["id"])
    if not ledger.all():
        load_merchant_facts(ledger, merchant)
        store.save_facts(case_id, ledger.all())
    eng = InterviewEngine(ledger, lang)
    # replay answered slots so the selector resumes where it left off
    for t in store.turns(case_id):
        if t["status"] == "answered" and t.get("fact_id"):
            slot = t["slot"]
            eng.answered[slot] = t["fact_id"]
            eng._asked_slots.append(slot)
        elif t["status"] == "declined":
            eng.declined.add(t["slot"])
            eng.answered[t["slot"]] = "declined"
            eng._asked_slots.append(t["slot"])
        elif t["status"] in ("extract_failed", "handoff"):
            eng._asked_slots.append(t["slot"])
            eng.extract_failures[t["slot"]] = eng.extract_failures.get(t["slot"], 0) + 1
    st.session_state[key] = eng
    return eng


def render(merchant: dict) -> None:
    st.header("Merchant view")
    st.caption("Role selector is a convenience, not access control. "
               "All data is synthetic.")

    lang_label = st.radio("Interview language",
                          ["English", "Hindi", "Kannada"], horizontal=True,
                          index=["English", "Hindi", "Kannada"].index(
                              {"en": "English", "hi": "Hindi", "kn": "Kannada"}
                              .get(merchant.get("language", "en"), "English")))
    lang = {"English": "en", "Hindi": "hi", "Kannada": "kn"}[lang_label]

    store = _store()
    case_id = _get_or_create_case(store, merchant["id"], lang)
    eng = _engine(store, merchant, case_id, lang)

    c1, c2 = st.columns(2)
    c1.metric("UPI monthly average", f"₹{merchant['upi_monthly_avg_inr']:,.0f}")
    c2.metric("Case", case_id)

    # ---- interview -------------------------------------------------
    st.subheader("Interview")
    if eng.done_reason:
        st.success(f"Interview complete ({eng.done_reason}). "
                   f"{len(eng.answered)} slots answered, "
                   f"{len(eng.declined)} declined.")
        for note in eng.handoff_notes:
            st.warning(note)
    else:
        q = eng.next_question()
        if q is not None:
            st.markdown(f"**AI:** {q.text}")
            if q.reason == "followup":
                st.caption("This follow-up was triggered by a discrepancy found "
                           "in your documents/answers.")
            answer = st.text_area("Your answer", key=f"ans_{case_id}_{q.seq}",
                                  height=80)
            b1, b2, b3 = st.columns([2, 1, 1])
            if b1.button("Submit answer", type="primary",
                         key=f"sub_{case_id}_{q.seq}"):
                if not answer.strip():
                    st.warning("Type an answer or choose 'I don't know'.")
                else:
                    res = eng.answer(answer)
                    store.add_turn(case_id, {
                        "seq": q.seq, "slot": q.slot_id, "question": q.text,
                        "answer_text": answer, "status": res["status"],
                        "fact_id": res.get("fact_id"), "note": res.get("note", "")})
                    store.save_facts(case_id, eng.ledger.all())
                    st.rerun()
            if b2.button("I don't know", key=f"dk_{case_id}_{q.seq}"):
                res = eng.answer("don't know")
                store.add_turn(case_id, {
                    "seq": q.seq, "slot": q.slot_id, "question": q.text,
                    "answer_text": "don't know", "status": res["status"],
                    "note": res.get("note", "")})
                store.save_facts(case_id, eng.ledger.all())
                st.rerun()
            # voice: record -> transcribe -> confirm -> submit as text
            audio = st.audio_input("Record answer (transcribed, not live voice)",
                                   key=f"au_{case_id}_{q.seq}")
            if audio is not None and st.button("Transcribe",
                                               key=f"tr_{case_id}_{q.seq}"):
                try:
                    st.session_state[f"tx_{case_id}_{q.seq}"] = transcribe(
                        audio.getvalue(), lang)
                except Exception as exc:
                    st.error(f"Transcription failed: {type(exc).__name__}")
            tx = st.session_state.get(f"tx_{case_id}_{q.seq}")
            if tx:
                st.info(f"Transcript: {tx}")
                if st.button("Use this transcript as my answer",
                             key=f"use_{case_id}_{q.seq}"):
                    res = eng.answer(tx)
                    store.add_turn(case_id, {
                        "seq": q.seq, "slot": q.slot_id, "question": q.text,
                        "answer_text": tx, "status": res["status"],
                        "fact_id": res.get("fact_id"),
                        "note": "via voice transcript"})
                    store.save_facts(case_id, eng.ledger.all())
                    st.rerun()

    # ---- documents -------------------------------------------------
    st.subheader("Upload documents")
    st.caption("Khata page or supplier invoice (JPG/PNG). In demo mode only "
               "pre-recorded demo files can be read.")
    up = st.file_uploader("Document photo", type=["jpg", "jpeg", "png"],
                          key=f"up_{case_id}")
    if up is not None and st.button("Read document", key=f"rd_{case_id}"):
        known = [{"document_id": d["document_id"],
                  "document_type": d.get("extraction", {}).get("document_type"),
                  "fingerprint": d.get("fingerprint")}
                 for d in store.documents(case_id)]
        try:
            out = read_document(up.getvalue(), up.type, merchant["id"],
                                known_documents=known)
        except Exception as exc:
            st.error(f"Read failed: {type(exc).__name__}: {exc}")
            out = None
        if out is not None:
            st.session_state[f"docout_{case_id}"] = out
            store.save_document(case_id, out)
            st.rerun()

    out = st.session_state.get(f"docout_{case_id}")
    if out:
        st.markdown(f"**Extracted:** {out['document_type']} "
                    f"(status: {out['status']}, confidence: {out['confidence']})")
        for issue in out.get("issues", []):
            st.warning(issue)
        if out.get("facts"):
            st.write("Confirm the extracted values:")
            for f in out["facts"]:
                if f.field in ("vendor_name", "invoice_number"):
                    continue
                c1, c2 = st.columns([3, 1])
                c1.write(f"- `{f.field}` = **{f.value}** "
                         f"({_status_icon(f.verification_status)})")
                if c2.button("Confirm", key=f"cf_{case_id}_{f.id}"):
                    eng.ledger.supersede(f.id,
                                         merchant_confirmation="confirmed")
                    store.save_facts(case_id, eng.ledger.all())
                    st.rerun()
        if st.button("Add to evidence", type="primary", key=f"ing_{case_id}"):
            ingest_document(out, eng.ledger)
            store.save_facts(case_id, eng.ledger.all())
            st.session_state.pop(f"docout_{case_id}", None)
            st.success("Document facts added; reconciliation re-run.")
            st.rerun()

    # ---- progress + memo --------------------------------------------
    st.subheader("Progress")
    answered = len([s for s in eng.answered.values() if s != "declined"])
    declined = len(eng.declined)
    st.progress(min(1.0, answered / max(1, len(SLOT_COUNT_HINT))),
                text=f"{answered} answered · {declined} declined · "
                     f"{len(eng.handoff_notes)} need human follow-up")
    if eng.report is not None:
        inc = eng.report.data_inconsistencies
        st.caption(f"Open discrepancies: "
                   f"{sum(1 for d in inc if d.needs_followup)} · "
                   f"missing info: {len(eng.report.missing_information)}")

    if st.button("Save & build memo snapshot", key=f"memo_{case_id}"):
        docs = store.documents(case_id)
        memo = build_memo(eng.ledger, merchant, documents=docs,
                          version=f"snap_{len(store.memos(case_id)) + 1}")
        store.save_memo(case_id, memo["version"], memo)
        store.save_facts(case_id, eng.ledger.all())
        st.success(f"Memo snapshot '{memo['version']}' saved.")


def _status_icon(status: str) -> str:
    return {"source_verified": "platform-verified",
            "document_extracted": "document-extracted",
            "merchant_declared": "you declared",
            "cross_source_corroborated": "corroborated",
            "unverified": "unverified",
            "contradictory": "contradictory"}.get(status, status)


SLOT_COUNT_HINT = 13
