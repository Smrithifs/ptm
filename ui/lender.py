"""Lender screen: the answer first, then the evidence behind it, then a
decision that only a person can record."""
from __future__ import annotations

import json

import streamlit as st

from ai.credit_memo import build_memo, diff_memos
from ai.store import CaseStore
from data.synthetic_merchants import load_merchants
from ui import components as c
from ui import demo_case as dc
from ui.theme import html, inr, text

DECISIONS = ["Approve", "Decline", "Ask for more information"]


def _changes(memos: list[dict], live: dict) -> None:
    versions = {m["version"]: m["memo"] for m in memos}
    versions["Now"] = live
    names = list(versions)
    if len(names) < 3:
        st.info("Changes appear here once the interview is finished or a document is added.")
        return
    a, b = st.columns(2)
    before = a.selectbox("From", names[:-1], index=min(1, len(names) - 2))
    after = b.selectbox("To", names, index=len(names) - 1)
    c.what_changed(versions[before], versions[after])
    raw = diff_memos(versions[before], versions[after])
    with st.expander(f"Every changed number, with fact IDs ({len(raw)})"):
        st.dataframe([{"Figure": r["path"], "Before": r["before"], "After": r["after"],
                       "Facts": ", ".join(r.get("fact_ids", []))} for r in raw],
                     hide_index=True, width="stretch")


def _decide(store: CaseStore, case_id: str) -> None:
    st.subheader("Your decision")
    st.caption("Recorded by a person. Udaan never recommends approving or declining.")
    with st.form(f"dec_{case_id}", border=False, clear_on_submit=True):
        pick = st.segmented_control("Decision", DECISIONS, key=f"pick_{case_id}")
        why = st.text_area("Reason", key=f"why_{case_id}", height=100,
                           placeholder="What in the evidence led you here?")
        if st.form_submit_button("Record decision", type="primary"):
            if pick and why.strip():
                store.record_decision(case_id, pick, why.strip())
                st.toast("Decision recorded")
            else:
                st.warning("Choose a decision and give a reason.")
    for d in reversed(store.decisions(case_id)):
        html(f'<div class="bc-issue"><h4>{text(d["decision"])}</h4><p>{text(d["note"])}</p>'
             f'<p class="bc-sub">{text(d["ts"][:16].replace("T", " "))} UTC</p></div>')


def _notes(store: CaseStore, case_id: str) -> None:
    st.subheader("Review notes")
    with st.form(f"note_{case_id}", border=False, clear_on_submit=True):
        note = st.text_area("Add a note", height=100)
        if st.form_submit_button("Save note") and note.strip():
            store.add_lender_note(case_id, note.strip())
    for n in reversed(store.lender_notes(case_id)):
        html(f'<div class="bc-issue"><p>{text(n["note"])}</p>'
             f'<p class="bc-sub">{text(n["ts"][:16].replace("T", " "))} UTC</p></div>')


def render(merchants: dict | None = None) -> None:
    store = CaseStore(dc.DB_PATH)
    merchants = merchants or {m["id"]: m for m in load_merchants()}
    cases = sorted(store.list_cases(), key=lambda x: x["updated_at"], reverse=True)

    def add_sample() -> None:
        with CaseStore(dc.DB_PATH) as s:
            st.session_state["lender_case"] = dc.build_sample_case(s, merchants["DEMO01"])

    if not any(x["merchant_id"] in merchants for x in cases):
        st.header("No cases to review yet")
        st.write("Run an interview in the merchant view, or open a finished sample case.")
        st.button("Open the sample case", type="primary", on_click=add_sample)
        return
    newest: dict = {}                      # one entry per shop: its current case
    for x in sorted(cases, key=lambda x: (x["status"] == "open", x["updated_at"]), reverse=True):
        shop = merchants.get(x["merchant_id"])
        if shop:
            newest.setdefault((shop["name"].strip().lower(), shop["city"]), x)
    info = {x["case_id"]: x for x in sorted(newest.values(), key=lambda x: x["updated_at"], reverse=True)}
    if st.session_state.get("lender_case") not in info:
        st.session_state.pop("lender_case", None)
    case_id = st.selectbox("Shop", list(info), key="lender_case", format_func=lambda k: (
        f"{merchants.get(info[k]['merchant_id'], {}).get('name', info[k]['merchant_id'])}"
        f", updated {info[k]['updated_at'][:16].replace('T', ' ')} UTC"))

    merchant = merchants.get(info[case_id]["merchant_id"], {})
    ledger = store.load_ledger(case_id, info[case_id]["merchant_id"])
    memo = build_memo(ledger, merchant, documents=dc.documents(store, case_id), version="now")
    asked, purpose = ledger.latest("requested_amount_inr"), ledger.latest("loan_purpose")

    st.header(merchant.get("name", case_id))
    st.caption(f"{merchant.get('shop_type', '')}, {merchant.get('city', '')}."
               + (f" Loan purpose: {purpose.value}." if purpose else "") + " Synthetic data.")
    left, right = st.columns([6, 5], gap="medium")
    with left, st.container(key="proof"):
        c.proof_bar(memo, merchant.get("name", "The merchant"))
    with right, st.container(key="sheet"):
        c.range_block(memo, asked.value if asked else None)
        c.capacity_khata(memo)

    review, cash, evidence, changes, decide = st.tabs(
        ["Review", "Cash flow", "Evidence", "What changed", "Decide"])
    with review:
        c.closing_review(memo)
        st.subheader("Needs your attention")
        c.issues(memo)
        st.subheader("Six separate checks, no combined score")
        c.dimensions(memo)
    with cash:
        st.subheader("Monthly sales under three assumptions")
        c.scenario_chart(memo)
        if merchant.get("upi_daily"):
            st.subheader("Daily UPI sales, 90 days")
            c.upi_chart(merchant["upi_daily"])
        with st.expander("Assumptions behind these figures"):
            for x in memo["assumptions"]:
                st.markdown(f"- {text(x)}", unsafe_allow_html=False)
    with evidence:
        st.subheader("Every figure and where it came from")
        c.evidence_table([f.to_dict() for f in ledger.all()])
        for reading in dc.documents(store, case_id):
            c.stock_table(reading.get("result", {}))
        with st.expander("Audit trail"):
            st.dataframe([{"When": e["ts"], "Action": e["action"].replace("_", " "),
                           "Detail": e["detail_json"]} for e in store.audit_entries(case_id)],
                         hide_index=True, width="stretch")
    with changes:
        _changes(store.memos(case_id), memo)
    with decide:
        x, y = st.columns(2, gap="medium")
        with x, st.container(key="decide"):
            _decide(store, case_id)
        with y:
            _notes(store, case_id)
        st.download_button("Download memo (JSON)", json.dumps(memo, indent=2, ensure_ascii=False),
                           file_name=f"{case_id}_memo.json", mime="application/json",
                           icon=":material/download:")
    store.close()
