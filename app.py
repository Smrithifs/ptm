"""Bolo Credit: Streamlit flow for a voice-assisted credit memo. SYNTHETIC DATA ONLY."""
from __future__ import annotations

import json
import os

import pandas as pd
import streamlit as st

from ai import interview as interview_ai
from ai.bill_reader import read_bill
from ai.credit_memo import build_memo
from data.synthetic_merchants import load_merchants

st.set_page_config(page_title="Bolo Credit", layout="wide")
st.title("Bolo Credit")
st.caption("Voice-assisted credit memo for small merchants. SYNTHETIC DATA ONLY. "
           "The lender makes the final decision.")

LANG_OPTIONS = {"English": "en", "Hindi": "hi", "Kannada": "kn"}
DECISION_OPTIONS = ["Not decided yet", "Approve", "Decline", "Refer back for more information"]
SEVERITY_DISPLAY = {"high": st.error, "medium": st.warning, "low": st.info}

merchants = load_merchants()
by_id = {m["id"]: m for m in merchants}

with st.sidebar:
    st.header("Setup")
    st.write(f"Provider: `{os.getenv('LLM_PROVIDER', 'gemini')}`")
    st.write("LLM_API_KEY: " + ("set" if os.getenv("LLM_API_KEY") else "**not set**"))
    st.caption("Keys are read from .env and never displayed.")

# Step 1: merchant
st.header("1 · Pick a synthetic merchant")
merchant_id = st.selectbox(
    "Merchant",
    list(by_id),
    format_func=lambda k: f"{by_id[k]['name']} · {by_id[k]['shop_type']}, {by_id[k]['city']}",
)
m = by_id[merchant_id]
cases = st.session_state.setdefault("cases", {})
case = cases.setdefault(merchant_id, {
    "interview": None, "bill": None,
    "decision": DECISION_OPTIONS[0], "decision_note": "",
})

c1, c2, c3 = st.columns(3)
c1.metric("UPI monthly average", f"₹{m['upi_monthly_avg_inr']:,.0f}")
c2.metric("Days of UPI data", len(m["upi_daily"]))
c3.metric("Preferred language", {"en": "English", "hi": "Hindi", "kn": "Kannada"}[m["language"]])
upi_df = pd.DataFrame(m["upi_daily"])
upi_df["date"] = pd.to_datetime(upi_df["date"])
st.line_chart(upi_df.set_index("date")["amount_inr"])

# Step 2: interview
st.header("2 · Interview")
lang_label = st.radio("Interview language", list(LANG_OPTIONS), horizontal=True,
                      index=list(LANG_OPTIONS.values()).index(m["language"]))
lang = LANG_OPTIONS[lang_label]
for question in interview_ai.QUESTIONS[lang]:
    st.markdown(f"- {question}")

audio = st.audio_input("Record your answers (voice needs LLM_PROVIDER=gemini)", key=f"audio_{merchant_id}")
transcript_key = f"transcript_{merchant_id}"
if audio is not None and st.button("Transcribe recording", key=f"tx_{merchant_id}"):
    try:
        st.session_state[transcript_key] = interview_ai.transcribe(audio.getvalue(), lang)
    except Exception as exc:  # show the error, keep the app running
        st.error(f"Transcription failed: {type(exc).__name__}: {exc}")

typed = st.text_area("Answers (type here, or record above and transcribe)",
                     key=f"answers_{merchant_id}", height=150)
transcript = st.session_state.get(transcript_key, "")
if transcript:
    st.info(f"Transcript: {transcript}")

if st.button("Run interview", type="primary", key=f"run_iv_{merchant_id}"):
    combined = "\n".join(part for part in [typed.strip(), transcript.strip()] if part)
    if not combined:
        st.warning("Type or record your answers first.")
    else:
        try:
            case["interview"] = interview_ai.run_interview(lang, combined)
        except Exception as exc:
            st.error(f"Interview call failed: {type(exc).__name__}: {exc}")
if case["interview"]:
    st.subheader("Structured interview")
    st.json(case["interview"])

# Step 3: bill
st.header("3 · Upload a khata or supplier bill photo")
bill_file = st.file_uploader("Photo (JPG or PNG, synthetic only)", type=["jpg", "jpeg", "png"],
                             key=f"bill_{merchant_id}")
if bill_file is not None and st.button("Read bill", key=f"rb_{merchant_id}"):
    try:
        case["bill"] = read_bill(bill_file.getvalue(), bill_file.type)
    except Exception as exc:
        st.error(f"Bill read failed: {type(exc).__name__}: {exc}")
if case["bill"]:
    st.subheader("Extracted from bill")
    st.json(case["bill"])

# Step 4: memo
st.header("4 · Credit memo")
if not case["interview"]:
    st.info("Run the interview first. A bill is optional but strengthens the memo.")
else:
    memo = build_memo(m, case["interview"], case["bill"])
    cf = memo["estimated_monthly_cash_flow_inr"]
    rng = memo["suggested_loan_range_inr"]
    k1, k2, k3 = st.columns(3)
    k1.metric("Est. monthly cash flow", f"₹{cf:,.0f}")
    k2.metric("Suggested loan range", f"₹{rng['low']:,} – ₹{rng['high']:,}")
    k3.metric("Confidence", memo["confidence"]["level"].title())

    st.subheader("Risk flags")
    for flag in memo["risk_flags"]:
        label = flag["category"].replace("_", " ").title()
        SEVERITY_DISPLAY[flag["severity"]](f"**{label}** ({flag['severity']}): {flag['reason']}")

    with st.expander("Assumptions and confidence reasons"):
        for item in memo["cash_flow_assumptions"] + memo["confidence"]["reasons"]:
            st.write(f"- {item}")
    st.caption(memo["lender_note"])
    st.download_button("Download memo (JSON)", json.dumps(memo, indent=2, ensure_ascii=False),
                       file_name=f"{merchant_id}_credit_memo.json", mime="application/json",
                       key=f"dl_{merchant_id}")

    st.subheader("Lender decision (human only)")
    st.caption("The AI does not decide. The lender records their own decision here.")
    case["decision"] = st.selectbox("Lender decision", DECISION_OPTIONS,
                                    index=DECISION_OPTIONS.index(case["decision"]),
                                    key=f"dec_{merchant_id}")
    case["decision_note"] = st.text_area("Lender's reasoning", value=case["decision_note"],
                                         key=f"note_{merchant_id}")
    if case["decision"] != DECISION_OPTIONS[0]:
        st.success(f"Recorded by lender: {case['decision']}")
