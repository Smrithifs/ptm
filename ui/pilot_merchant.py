"""Pilot merchant UI: onboarding, consent, dashboard, case wizard.

Reuses the existing interview engine and document pipeline through
pilot/engine_bridge. Manual text answers always work; uploads and voice
require recorded ai_processing consent. The financing range is never shown
to merchants (config flag, default off).
"""
from __future__ import annotations

import json

import streamlit as st

from pilot import engine_bridge as eb
from pilot import services, web
from pilot.config import PilotConfig
from pilot.filestore import build_filestore
from pilot.repo import Repo
from ui import components as c
from ui.theme import html, text

CONSENT_TEXT = {
    "account_terms": ("I agree to the pilot terms of service (synthetic/test "
                      "data only; not a real credit offer)."),
    "ai_processing": ("I consent to my uploads and voice notes being sent to "
                      "an external AI provider for extraction. I can withdraw "
                      "this consent at any time; withdrawal stops future AI "
                      "processing but does not undo past processing."),
}


def _consent_banner(repo, principal):
    has_terms = repo.has_consent(principal.user_id, "account_terms")
    has_ai = repo.has_consent(principal.user_id, "ai_processing")
    if not has_terms:
        st.info(CONSENT_TEXT["account_terms"])
        if st.button("Agree to pilot terms"):
            services.grant_terms(repo, principal)
            st.rerun()
    elif not has_ai:
        st.info(CONSENT_TEXT["ai_processing"])
        col1, col2 = st.columns(2)
        if col1.button("Consent to AI processing"):
            services.grant_ai_processing(repo, principal)
            st.rerun()
        if col2.button("Continue without AI (manual entry only)"):
            st.session_state["ai_declined"] = True
            st.rerun()
    return has_terms and (has_ai or st.session_state.get("ai_declined"))


def _onboarding(repo, principal):
    st.subheader("Business onboarding")
    st.caption("Only what a lender needs to know about the business. "
               "Nothing more.")
    with st.form("onboard"):
        name = st.text_input("Business name")
        cat = st.text_input("Business category", "kirana")
        city = st.text_input("City")
        state = st.text_input("State")
        lang = st.selectbox("Preferred language", ["en", "hi", "kn"])
        contact = st.text_input("Contact (phone/email)")
        years = st.number_input("Years in business", 0, 80, 1)
        if st.form_submit_button("Save profile"):
            services.save_profile(repo, principal, {
                "business_name": name, "business_category": cat,
                "city": city, "state": state, "preferred_language": lang,
                "contact": contact, "years_in_business": int(years)})
            st.rerun()


def _dashboard(repo, principal, cfg):
    st.subheader("Your cases")
    if st.button("New case"):
        case = repo.create_case(principal, lang="en")
        web.set_session_case(case["case_id"])
        st.rerun()
    cases = repo.list_cases(principal)
    if not cases:
        st.caption("No cases yet — create one to start.")
        return
    for c in cases:
        prog = services.case_progress(repo, principal, c["case_id"])
        col1, col2, col3 = st.columns([4, 2, 2])
        col1.write(f"**{c['case_id'][:8]}…** — {c['status']} · "
                   f"{prog['questions_answered']} answered · "
                   f"{prog['documents_uploaded']} documents")
        if col2.button("Open", key=f"open_{c['case_id']}"):
            web.set_session_case(c["case_id"])
            st.rerun()
        if col3.button("Delete data", key=f"del_{c['case_id']}"):
            try:
                services.request_deletion(repo, principal, c["case_id"],
                                          filestore=build_filestore(cfg))
                st.success("Case data deleted (tombstone retained).")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))


def _interview_step(repo, principal, case_id, cfg):
    q = eb.next_question(repo, principal, case_id)
    if q is None:
        st.success("Interview complete — all questions answered or declined.")
        return
    html(f'<p class="bc-q">{text(q["text"])}</p>')
    if q.get("reason") == "confirm":
        y, n = st.columns(2)
        if y.button("Yes, that's right", type="primary", key=f"y_{case_id}_{q['seq']}"):
            eb.answer(repo, principal, case_id, "yes")
            st.rerun()
        if n.button("No, ask again", key=f"n_{case_id}_{q['seq']}"):
            eb.answer(repo, principal, case_id, "no")
            st.rerun()
        return
    if q.get("clarify"):
        st.caption("Follow-up: documents and your earlier answer differ — "
                   "please clarify.")
    answer = st.text_input("Your answer", key=f"ans_{case_id}_{q['seq']}")
    if st.button("Send", key=f"send_{case_id}_{q['seq']}") and answer.strip():
        try:
            res = eb.answer(repo, principal, case_id, answer)
        except Exception as exc:
            st.error(f"Could not record answer: {exc}")
            return
        if res.get("status") in {"extract_failed", "handoff"}:
            st.warning(res.get("note") or "That answer wasn't clear. "
                       "Try again or say 'I don't know'.")
            return
        st.rerun()


def _upload(repo, principal, case_id, cfg):
    st.subheader("Upload documents")
    st.caption("CSV transaction statements and JPG/PNG document photos. "
               "Files go to encrypted storage; only metadata is in the DB.")
    up = st.file_uploader("Choose file", type=["csv", "png", "jpg", "jpeg"],
                          key=f"up_{case_id}")
    kind = st.radio("Document kind", ["auto", "statement", "document"],
                    horizontal=True, key=f"kind_{case_id}")
    if up and st.button("Upload", key=f"upl_{case_id}"):
        try:
            fs = build_filestore(cfg)
            res = eb.ingest_upload(repo, principal, case_id, up.name,
                                   up.getvalue(), up.type or "",
                                   cfg, fs, kind_hint=kind)
            if res["status"] == "duplicate":
                st.info("This exact file was already uploaded.")
            else:
                st.success(f"Uploaded — {res['facts_added']} facts extracted.")
                if res.get("extraction", {}).get("kind") == "statement":
                    st.caption("Statement rows are document-extracted, NOT "
                               "platform-verified. Please confirm the totals "
                               "shown are correct.")
            st.rerun()
        except Exception as exc:
            st.error(str(exc))
    docs = repo.list_documents(principal, case_id)
    for d in docs:
        st.caption(f"• {d['original_filename_meta'] or d['document_id'][:8]} "
                   f"({d['detected_mime']}, {d['size']} bytes, {d['kind']})")


def _sharing(repo, principal, case_id):
    st.subheader("Share with a lender organisation")
    case = repo.get_case(principal, case_id)
    if case.get("shared_with_org_id"):
        st.info("This case is shared with a lender organisation. Lenders can "
                "see evidence and memo — never your other cases.")
        if st.button("Withdraw sharing"):
            services.unshare_case(repo, principal, case_id)
            st.rerun()
        return
    orgs = repo.list_shareable_orgs()
    if not orgs:
        st.caption("No lender organisations available yet.")
        return
    choice = st.selectbox("Organisation", [o["organisation_id"] for o in orgs],
                          format_func=lambda i: next(
                              o["name"] for o in orgs
                              if o["organisation_id"] == i))
    st.caption("Sharing grants that organisation's lenders read access to "
               "this case's evidence and memo. You can withdraw anytime.")
    if st.button("Submit case for review"):
        # lenders pin their decision to a saved memo version
        n = len(repo.memos(principal, case_id)) + 1
        eb.save_memo_version(repo, principal, case_id, f"v{n}")
        services.submit_case(repo, principal, case_id, choice)
        st.rerun()


def _case_view(repo, principal, case_id, cfg):
    case = web.get_case_or_none(repo, principal, case_id)
    if case is None:
        st.error("Case not found or not accessible.")
        web.set_session_case(None)
        st.rerun()
    st.subheader(f"Case {case_id[:8]}… — {case['status']}")
    prog = services.case_progress(repo, principal, case_id)
    st.caption(f"{prog['questions_answered']} questions answered · "
               f"{prog['documents_uploaded']} documents · "
               f"shared={prog['shared']}")
    left, right = st.columns([6, 5], gap="medium")
    with left, st.container(key="talk"):
        _interview_step(repo, principal, case_id, cfg)
    with right:
        with st.container(key="proof"):
            c.proof_bar(eb.build_case_memo(repo, principal, case_id), "You")
        with st.container(key="docs"):
            _upload(repo, principal, case_id, cfg)
        with st.container(key="sheet"):
            _sharing(repo, principal, case_id)
    st.divider()
    if st.button("Back to dashboard"):
        web.set_session_case(None)
        st.rerun()


def render(principal, cfg: PilotConfig) -> None:
    st.header("Merchant workspace")
    st.caption(f"Signed in as {principal.email} "
               f"({principal.role_family}) · pilot mode")
    with web.unit_of_work() as s:
        repo = Repo(s)
        if repo.get_merchant_profile(principal) is None:
            _onboarding(repo, principal)
            return
        ok = _consent_banner(repo, principal)
    if not ok:
        st.info("Complete the consent step to continue. You can still "
                "answer questions manually — uploads and voice need AI "
                "processing consent.")
    with web.unit_of_work() as s:
        repo = Repo(s)
        cid = web.session_case_id()
        if cid:
            _case_view(repo, principal, cid, cfg)
        else:
            _dashboard(repo, principal, cfg)
