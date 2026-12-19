"""Pilot lender workspace: case queue, evidence review, memo versions,
notes and human decisions. Lenders see only cases shared with their org
(and assigned to them, or org-wide). They cannot modify facts.
"""
from __future__ import annotations

import streamlit as st

from pilot import engine_bridge as eb
from pilot import services, web
from pilot.config import PilotConfig
from pilot.filestore import build_filestore
from pilot.repo import Repo
from pilot import db

DECISIONS = ["approve", "decline", "more_info", "escalate"]
REASON_CODES = ["", "sufficient_evidence", "insufficient_evidence",
                "discrepancy_unresolved", "risk_concentration",
                "policy_fit", "other"]


def _queue(repo, principal):
    cases = services.lender_queue(repo, principal)
    if not cases:
        st.info("No cases shared with your organisation yet.")
        return None
    labels = {c["case_id"]: (f"{c['case_id'][:8]}… · {c.get('owner_name') or 'merchant'}"
                             f" · {c['status']} · {c['updated_at']}")
              for c in cases}
    cid = st.selectbox("Shared cases", list(labels),
                       format_func=lambda k: labels[k],
                       key="lender_queue_select")
    web.set_session_case(cid)
    return cid


def _component_table(memo):
    rows = memo.get("component_table", [])
    if not rows:
        return
    st.markdown("**Component table** (available / estimated / missing)")
    st.dataframe(
        [{"component": c["label"], "status": c["status"],
          "value_inr": c["value_inr"], "facts": ",".join(c["fact_ids"][:3])}
         for c in rows],
        use_container_width=True, hide_index=True)


def _scenarios(memo):
    flows = memo.get("scenarios", {})
    if flows.get("status") != "ok":
        st.warning(f"Cash-flow scenarios: {flows.get('status')} — "
                   f"missing {flows.get('missing')}")
        return
    st.markdown("**Scenarios** (illustrative placeholders, not lender policy)")
    for name, sc in flows.get("scenarios", {}).items():
        st.caption(f"{name}: revenue ₹{sc['revenue_inr']:,} · "
                   f"FCF ₹{sc['free_cash_flow_inr']:,} — {sc['cash_basis']}")
    cap = memo.get("repayment_capacity", {})
    rng = cap.get("indicative_principal_inr")
    if cap.get("status") == "indicative_range" and rng:
        st.success(f"Indicative principal range: ₹{rng['low']:,} – "
                   f"₹{rng['high']:,} (EMI-based, illustrative assumptions)")
    else:
        st.info(f"Capacity: {cap.get('status')} — {cap.get('note', '')}")


def _reconciliation(memo):
    recon = memo.get("reconciliation", {})
    for key, title in (("data_inconsistencies", "Data inconsistencies"),
                       ("missing_information", "Missing information"),
                       ("potential_risks", "Potential risks"),
                       ("extraction_issues", "Extraction issues")):
        items = recon.get(key, [])
        if not items:
            continue
        st.markdown(f"**{title}** ({len(items)})")
        for it in items[:10]:
            st.caption(f"• {it.get('type') or it.get('field')}: "
                       f"{it.get('explanation') or it.get('reason')}")


def _evidence(repo, principal, case_id):
    facts = repo.facts(principal, case_id)
    if not facts:
        st.caption("No facts recorded yet.")
        return
    st.markdown(f"**Evidence** ({len(facts)} facts)")
    rows = [{"field": f.get("field"), "value": f.get("value"),
             "source": f.get("source_type"),
             "status": f.get("verification_status"),
             "id": (f.get("id") or "")[:10]}
            for f in facts[-60:]]
    st.dataframe(rows, use_container_width=True, hide_index=True)


def _documents(repo, principal, case_id, cfg):
    docs = repo.list_documents(principal, case_id)
    if not docs:
        return
    st.markdown(f"**Documents** ({len(docs)})")
    fs = build_filestore(cfg)
    for d in docs:
        col1, col2 = st.columns([5, 1])
        col1.caption(f"{d['original_filename_meta'] or d['document_id'][:8]} "
                     f"· {d['detected_mime']} · {d['size']}B · {d['kind']}")
        if col2.button("Download", key=f"dl_{d['document_id']}"):
            try:
                data = fs.get(d["storage_key"])
                st.download_button("save", data=data,
                                   file_name=d["original_filename_meta"]
                                   or d["document_id"],
                                   key=f"sv_{d['document_id']}")
            except Exception as exc:
                st.error(str(exc))


def _notes_decisions(repo, principal, case_id):
    st.markdown("**Review notes**")
    note = st.text_area("Add a note", key=f"note_{case_id}", height=70)
    if st.button("Save note", key=f"savenote_{case_id}") and note.strip():
        repo.add_lender_note(principal, case_id, note.strip())
        st.rerun()
    for n in repo.lender_notes(principal, case_id):
        st.caption(f"• {n['note']} — {n['ts']}")

    st.markdown("**Decision** (human only, pinned to a memo version)")
    memos = repo.memos(principal, case_id)
    memo_labels = {m_["memo_id"]: f"{m_['version']} ({m_['ts'][:16]})"
                   for m_ in memos}
    memo_id = st.selectbox("Memo version", [""] + list(memo_labels),
                           format_func=lambda k: memo_labels.get(k, "—"),
                           key=f"memo_{case_id}")
    d1, d2 = st.columns(2)
    decision = d1.selectbox("Decision", DECISIONS, key=f"dec_{case_id}")
    reason = d2.selectbox("Reason code", REASON_CODES, key=f"rsn_{case_id}")
    dnote = st.text_area("Decision note (internal)", key=f"dnote_{case_id}",
                         height=60)
    if st.button("Record decision", key=f"recdec_{case_id}"):
        repo.record_decision(principal, case_id, decision,
                             reason_code=reason, note=dnote,
                             memo_version_id=memo_id or None)
        st.success(f"Decision '{decision}' recorded.")
        st.rerun()
    for d in repo.decisions(principal, case_id):
        st.caption(f"• {d['decision']} ({d['reason_code'] or '—'}) — {d['ts']}")


def _case_review(repo, principal, case_id, cfg):
    case = web.get_case_or_none(repo, principal, case_id)
    if case is None:
        st.error("Case not found or outside your organisation's shared cases.")
        return
    st.subheader(f"Case {case_id[:8]}… — {case['status']}")
    prof = case.get("merchant_profile") or {}
    st.caption(f"Merchant: {prof.get('business_name') or '—'} · "
               f"{prof.get('business_category') or '—'} · "
               f"{prof.get('city') or '—'}"
               + (f" · contact: {prof['contact']}"
                  if prof.get("contact") else " · contact hidden (no consent)"))

    memo = eb.build_case_memo(repo, principal, case_id, version="review",
                              show_financing_range=True)
    _component_table(memo)
    st.divider()
    _scenarios(memo)
    st.divider()
    _reconciliation(memo)
    st.divider()
    _evidence(repo, principal, case_id)
    st.divider()
    _documents(repo, principal, case_id, cfg)
    st.divider()
    _notes_decisions(repo, principal, case_id)

    # org_admin / platform_admin may assign the case within its org
    if principal.role_family in {"org_admin", "platform_admin"} \
            and case.get("shared_with_org_id"):
        members = repo.list_members(principal, case["shared_with_org_id"])
        lenders = [m_["user_id"] for m_ in members
                   if m_["role_family"] == "lender" or m_["role"] == "lender"]
        cur = case.get("assigned_lender_user_id") or ""
        pick = st.selectbox(
            "Assign lender", [""] + lenders,
            index=(lenders.index(cur) + 1) if cur in lenders else 0,
            format_func=lambda u: (repo.user_display(u)[0] or u[:8])
            if u else "— unassigned —",
            key=f"assign_{case_id}")
        if st.button("Assign", key=f"doassign_{case_id}") and pick != cur:
            repo.update_case(principal, case_id,
                             assigned_lender_user_id=pick or None)
            st.rerun()

    st.divider()
    memos = repo.memos(principal, case_id)
    if memos:
        st.caption(f"{len(memos)} memo version(s) on record — decisions are "
                   "pinned to a version below.")
    else:
        st.caption("No memo versions saved yet — the merchant's case engine "
                   "generates them as the interview progresses.")


def render(principal, cfg: PilotConfig) -> None:
    st.header("Lender workspace")
    st.caption(f"Signed in as {principal.email} "
               f"({principal.role_family}) · pilot mode — the lender makes "
               "the final decision")
    with db.session() as s:
        repo = Repo(s)
        cid = web.session_case_id()
        if cid is None:
            cid = _queue(repo, principal)
        if cid:
            _case_review(repo, principal, cid, cfg)
        s.commit()
