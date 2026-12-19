"""Lender-facing view: case profile, UPI trend, evidence table with
provenance, component table, reconciliation results, six separate
dimensions, capacity scenarios, before/after memo diff, export, notes and
the human-only decision."""
from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from ai.bill_reader import read_document  # noqa: F401  (kept for parity)
from ai.capacity import CapacityConfig
from ai.cashflow import CashflowConfig
from ai.credit_memo import build_memo, diff_memos
from ai.evidence import EvidenceLedger
from ai.platform_facts import load_merchant_facts
from ai.reconciliation import run_reconciliation
from ai.store import CaseStore
from data.synthetic_merchants import load_merchants

DB_PATH = "bolo_credit.db"
SEVERITY_DISPLAY = {"high": st.error, "medium": st.warning, "low": st.info}
DECISION_OPTIONS = ["Not decided yet", "Approve", "Decline",
                    "Refer back for more information"]


def render() -> None:
    st.header("Lender view")
    st.caption("The AI does not decide. The lender records their own decision. "
               "Role selector is a convenience, not access control.")

    store = CaseStore(DB_PATH)
    cases = store.list_cases()
    if not cases:
        st.info("No cases yet. Run the merchant interview first.")
        return
    merchants = {m["id"]: m for m in load_merchants()}
    case = st.selectbox(
        "Case", cases,
        format_func=lambda c: f"{c['case_id']} · {c['merchant_id']} · "
                             f"{c['status']} · {c['updated_at'][:16]}")
    case_id = case["case_id"]
    merchant = merchants.get(case["merchant_id"], {})

    ledger = store.load_ledger(case_id, case["merchant_id"])
    if not ledger.all() and merchant:
        load_merchant_facts(ledger, merchant)
    docs = store.documents(case_id)

    # ---- profile + UPI trend ----------------------------------------
    c1, c2, c3 = st.columns(3)
    c1.metric("Merchant", f"{merchant.get('name', case['merchant_id'])}")
    c2.metric("UPI monthly avg", f"₹{merchant.get('upi_monthly_avg_inr', 0):,.0f}")
    c3.metric("Facts in ledger", len(ledger.all()))
    if merchant.get("upi_daily"):
        upi_df = pd.DataFrame(merchant["upi_daily"])
        upi_df["date"] = pd.to_datetime(upi_df["date"])
        st.line_chart(upi_df.set_index("date")["amount_inr"],
                      height=180, width="stretch")

    # ---- evidence table ----------------------------------------------
    st.subheader("Evidence (every number traces to fact IDs)")
    rows = []
    for f in ledger.all():
        rows.append({
            "fact_id": f.id, "field": f.field, "value": str(f.value),
            "status": f.verification_status, "source": f.source_type,
            "method": f.extraction_method, "period":
                "unknown" if f.period.unknown else
                f"{f.period.start}..{f.period.end}",
            "confidence": ("" if f.extraction_confidence is None
                           else str(f.extraction_confidence)),
            "confirmed": f.merchant_confirmation or "-",
            "supersedes": f.supersedes or "-",
        })
    if rows:
        st.dataframe(pd.DataFrame(rows), width="stretch", height=280)
    else:
        st.info("No facts yet.")

    # ---- component table + scenarios ---------------------------------
    from ai.cashflow import build_component_table, scenario_flows, upi_trend_stats
    comps, _ = build_component_table(ledger)
    flows = scenario_flows(comps, ledger)
    st.subheader("Component table")
    comp_rows = [{"component": c.label, "kind": c.kind, "status": c.status,
                  "value_inr": c.value_inr, "fact_ids": ",".join(c.fact_ids),
                  "note": c.note} for c in comps]
    st.dataframe(pd.DataFrame(comp_rows), width="stretch")

    st.subheader("Capacity scenarios")
    if flows.get("status") == "ok":
        for name, sc in flows["scenarios"].items():
            st.markdown(f"**{name.title()}** — revenue ₹{sc['revenue_inr']:,}, "
                        f"free cash ₹{sc['free_cash_flow_inr']:,} "
                        f"({sc['cash_basis']})")
            if sc.get("document_supported_cash_inr"):
                st.caption(f"↳ of which ₹{sc['document_supported_cash_inr']:,} "
                           f"cash is supported by documents (derived estimate, "
                           f"not verified)")
    else:
        st.warning(f"Insufficient evidence: {flows.get('missing')}")
    cap = __import__("ai.capacity", fromlist=["repayment_capacity"]) \
        .repayment_capacity(ledger, flows, CapacityConfig())
    if cap.get("indicative_principal_inr"):
        rng = cap["indicative_principal_inr"]
        st.metric("Indicative principal range",
                  f"₹{rng['low']:,} – ₹{rng['high']:,}")
        for a in cap.get("assumptions", []):
            st.caption(f"• {a}")

    # ---- reconciliation ----------------------------------------------
    st.subheader("Reconciliation")
    report = run_reconciliation(ledger, documents=docs)
    if report.data_inconsistencies:
        for d in report.data_inconsistencies:
            icon = {"open": st.warning, "partially_explained": st.info,
                    "explained": st.success, "unresolvable": st.error}
            icon.get(d.resolution_status, st.info)(
                f"**{d.type}** ({d.resolution_status}): {d.explanation} "
                f"[facts: {', '.join(d.fact_ids[:4])}]")
    else:
        st.success("No data inconsistencies.")
    if report.missing_information:
        with st.expander(f"Missing information ({len(report.missing_information)})"):
            for m in report.missing_information:
                st.write(f"- {m['field']}: {m['reason']}")
    if report.potential_risks:
        for r in report.potential_risks:
            SEVERITY_DISPLAY.get(r.get("severity", "low"), st.info)(
                f"**{r['type']}**: {r['reason']}")
    if report.extraction_issues:
        with st.expander(f"Extraction issues ({len(report.extraction_issues)})"):
            for e in report.extraction_issues:
                st.write(f"- {e}")

    # ---- dimensions ---------------------------------------------------
    st.subheader("Six dimensions (no composite score)")
    from ai.capacity import memo_dimensions
    dims = memo_dimensions(ledger, comps, flows, report, cap)
    for name, d in dims.items():
        st.markdown(f"**{name.replace('_', ' ').title()}**: "
                    f"`{d.get('status', '')}` — {d.get('detail', '')}")

    # ---- before/after memo -------------------------------------------
    st.subheader("Memo versions")
    memos = store.memos(case_id)
    if st.button("Generate memo snapshot", key=f"gen_{case_id}"):
        memo = build_memo(ledger, merchant, documents=docs,
                          version=f"v{len(memos) + 1}")
        store.save_memo(case_id, memo["version"], memo)
        st.rerun()
    if len(memos) >= 2:
        before, after = memos[-2]["memo"], memos[-1]["memo"]
        changes = diff_memos(before, after)
        st.markdown(f"**Diff {before['version']} → {after['version']}** "
                    f"({len(changes)} changed numbers)")
        for ch in changes[:50]:
            st.write(f"- `{ch['path']}`: {ch['before']} → {ch['after']}"
                     + (f"  _facts: {', '.join(ch['fact_ids'][:3])}_"
                        if ch.get("fact_ids") else ""))
    for m in memos:
        st.caption(f"snapshot {m['version']} · {m['ts']}")
    latest = memos[-1]["memo"] if memos else build_memo(
        ledger, merchant, documents=docs, version="preview")
    st.download_button("Export memo JSON", json.dumps(latest, indent=2,
                       ensure_ascii=False),
                       file_name=f"{case_id}_memo.json", mime="application/json")

    # ---- lender note + decision (human only) --------------------------
    st.subheader("Lender note & decision")
    st.caption("Recorded by a human lender. The AI never fills this in.")
    note = st.text_area("Lender note", key=f"ln_{case_id}")
    if st.button("Save note", key=f"sv_{case_id}") and note.strip():
        store.add_lender_note(case_id, note.strip())
        st.rerun()
    for n in store.lender_notes(case_id):
        st.write(f"- _{n['ts']}_: {n['note']}")
    decision = st.selectbox("Decision", DECISION_OPTIONS,
                            key=f"dec_{case_id}")
    dnote = st.text_area("Decision reasoning", key=f"dn_{case_id}")
    if st.button("Record decision", type="primary", key=f"rd_{case_id}") \
            and decision != DECISION_OPTIONS[0]:
        store.record_decision(case_id, decision, dnote)
        st.success(f"Recorded: {decision}")
        st.rerun()
    for d in store.decisions(case_id):
        st.info(f"Decision on record: **{d['decision']}** ({d['ts']})")
    store.close()
