"""Bolo Credit: Streamlit app. Thin router between merchant and lender views.

SYNTHETIC DATA ONLY. The demo-role selector is a convenience, not access
control. The lender makes the final decision.
"""
from __future__ import annotations

import os

import streamlit as st

from ai import llm
from data.synthetic_merchants import load_merchants
from ui import lender, merchant

st.set_page_config(page_title="Bolo Credit", layout="wide")
st.title("Bolo Credit")

# ---- mode banner -------------------------------------------------------
offline = llm.demo_mode() or llm.provider_name() == "mock" or not llm.api_key()
if offline:
    st.warning("OFFLINE DEMO MODE — MockProvider with recorded responses. "
               "No network calls are made. Set LLM_API_KEY and unset DEMO_MODE "
               "for live mode.")
else:
    st.info(f"LIVE MODE — provider `{llm.provider_name()}`. Keys are read from "
            ".env and never displayed.")
st.caption("Merchant financial-evidence prototype. SYNTHETIC DATA ONLY. "
           "The lender makes the final decision.")

merchants = load_merchants()
by_id = {m["id"]: m for m in merchants}

role = st.sidebar.radio("View as (demo convenience, not access control)",
                        ["Merchant", "Lender"])

if role == "Merchant":
    merchant_id = st.sidebar.selectbox(
        "Merchant",
        list(by_id),
        format_func=lambda k: f"{by_id[k]['name']} · {by_id[k]['shop_type']}, "
                             f"{by_id[k]['city']}" + ("  [DEMO]" if by_id[k].get("demo") else ""))
    merchant.render(by_id[merchant_id])
else:
    lender.render()
