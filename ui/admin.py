"""Admin screen: what every merchant is up to, then the full case review.

White and blue like a payments dashboard, updating as merchants answer.
"""
from __future__ import annotations

from html import escape

import streamlit as st

from ai.credit_memo import build_memo
from ai.store import CaseStore
from data.synthetic_merchants import load_merchants
from ui import auth, demo_case as dc, lender, offers
from ui.theme import inr

NAVY, SKY = "#002E6E", "#00B9F1"

# Publicly reported as lending through Paytm: names that publish One97 as their
# lending service provider, and names from April 2024 press coverage. Arrangements
# change, so the screen says where the list comes from.
PARTNERS = ("Aditya Birla Capital", "Poonawalla Fincorp", "Shriram Finance", "Federal Bank",
            "DSP Finance", "SMFG India Credit", "Tata Capital", "Hero FinCorp", "Piramal Finance")

CSS = f"""<style>
.stApp {{ background: #F5F9FE; color: {NAVY}; }}
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp li, .stApp label, .stApp summary,
.stApp [data-testid="stWidgetLabel"] * {{ color: {NAVY}; }}
.bc-cover {{ background: {NAVY}; }} .bc-cover div {{ color: #fff; }}
.st-key-proof, .st-key-decide, .st-key-sheet, .bc-issue {{ background: #fff; border-color: #D6E6F7; }}
.bc-issue p {{ color: {NAVY}; }} .bc-bar {{ background: #fff; }}
.bc-word {{ background: repeating-linear-gradient(135deg, #8FA0BC 0 2px, #fff 2px 8px); }}
.bc-sub, .bc-key span, .bc-row .why, .bc-change.flat {{ color: #52678A !important; }}
.bc-rows, .bc-row, .bc-change {{ border-color: #D6E6F7; }}
.bc-khata {{ background: repeating-linear-gradient(#fff 0 37px, #E3EEFB 37px 38px); border-color: #D6E6F7; }}
.bc-state-warn {{ color: #8A4B00 !important; }} .bc-state-bad {{ color: #B00020 !important; }}
.bc-state-ok {{ color: #116632 !important; }}
.stApp button, .stApp [data-baseweb="select"] > div, .stApp input, .stApp textarea,
.stApp [data-testid="stExpander"], .stApp [data-testid="stTextAreaRootElement"] {{
  background: #fff; color: {NAVY}; border-color: #BFD8F2; }}
.stApp button p {{ color: {NAVY}; }} .stApp [data-baseweb="select"] * {{ color: {NAVY}; }}
[data-baseweb="popover"] li {{ background: #fff; color: {NAVY}; }}
.ad-table {{ width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #D6E6F7; font-size: .95rem; }}
.ad-table th {{ background: #E8F4FD; text-align: left; }}
.ad-table th, .ad-table td {{ padding: 10px 14px; border-bottom: 1px solid #E3EEFB; color: {NAVY}; }}
.ad-scroll {{ overflow-x: auto; }}
.ad-slider {{ overflow: hidden; background: #fff; border: 1px solid #D6E6F7; border-radius: 10px; padding: 14px 0; }}
.ad-track {{ display: flex; gap: 14px; width: max-content; animation: ad-move 30s linear infinite; }}
.ad-slider:hover .ad-track {{ animation-play-state: paused; }}
.ad-track span {{ white-space: nowrap; padding: 10px 22px; border-radius: 999px; font-weight: 600;
  color: {NAVY}; border: 1.5px solid {SKY}; margin-right: 0; }}
.ad-note {{ font-size: .82rem; color: #52678A; margin: 6px 0 0; }}
@keyframes ad-move {{ to {{ transform: translateX(calc(-50% - 7px)); }} }}
@media (prefers-reduced-motion: reduce) {{ .ad-track {{ animation: none; flex-wrap: wrap; width: auto; }} }}
</style>"""


def overview(rows: list[dict]) -> list[dict]:
    out = []
    with CaseStore(dc.DB_PATH) as store:
        cases = store.list_cases()
        for p in rows:
            m = auth.as_merchant(p)
            mine = sorted((x for x in cases if x["merchant_id"] == m["id"]),
                          key=lambda x: (x["status"] == "open", x["updated_at"]), reverse=True)
            claim, answered, docs = None, 0, 0
            if mine:
                case_id = mine[0]["case_id"]
                ledger = store.load_ledger(case_id, m["id"])
                said = ledger.latest("monthly_sales_inr")
                claim = said.value if said else None
                answered = len({t["slot"] for t in store.turns(case_id)
                                if t["status"] not in ("confirm", "unparseable", "ambiguous")})
                docs = len(store.documents(case_id))
            out.append({
                "Business": p["business"], "Owner": p["owner"], "City": p["city"],
                "Signed in as": auth.mask_identity(p["identity"]),
                "Aadhaar": f"XXXX XXXX {p['aadhaar_last4']}",
                "Says a month": inr(claim) if claim else "Not answered",
                "Answers": answered, "Documents": docs,
                "Last active (UTC)": mine[0]["updated_at"][:16].replace("T", " ") if mine else ""})
    return out


def _stamp() -> str:
    with CaseStore(dc.DB_PATH) as store:
        offered = [o["status"] for p in store.profiles() for o in store.offers(p["merchant_id"])]
        return f"{len(store.profiles())}|{max((c['updated_at'] for c in store.list_cases()), default='')}|{offered}"


@st.fragment(run_every="4s")
def _live() -> None:
    """Redraws the whole page only when a merchant has changed something."""
    now = _stamp()
    before = st.session_state.get("admin_stamp")
    st.session_state["admin_stamp"] = now
    if before is not None and before != now:
        st.rerun()


def render() -> None:
    st.html(CSS)
    _live()
    st.header("Lending partners in the Paytm network")
    chips = "".join(f"<span>{escape(n)}</span>" for n in PARTNERS)
    st.html(f'<div class="ad-slider"><div class="ad-track">{chips}{chips}</div></div>'
            '<p class="ad-note">From lender disclosures and press reports; check current status. '
            'Udaan is not affiliated with these companies.</p>')
    rows = auth.profiles()
    st.header("Merchants")
    if rows:
        table = overview(rows)
        head = "".join(f"<th>{escape(k)}</th>" for k in table[0])
        body = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in r.values()) + "</tr>"
                       for r in table)
        st.html(f'<div class="ad-scroll"><table class="ad-table"><tr>{head}</tr>{body}</table></div>')
    else:
        st.caption("No merchant has signed up yet.")
    st.header("Case review")
    signed_up = {p["merchant_id"]: auth.as_merchant(p) for p in rows}
    with CaseStore(dc.DB_PATH) as store:
        have_cases = any(c["merchant_id"] in signed_up for c in store.list_cases())
    # real sign-ups only; the sample shop appears when nobody has a case yet
    lender.render(signed_up if have_cases else
                  {**{m["id"]: m for m in load_merchants()}, **signed_up})
    if signed_up:
        pick = st.selectbox("Merchant for approval", list(signed_up),
                            format_func=lambda k: signed_up[k]["name"])
        offers.approve_form(signed_up[pick], PARTNERS)
