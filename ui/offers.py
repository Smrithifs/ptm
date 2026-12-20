"""Lender offers: a person at a lender approves, the merchant picks one."""
from __future__ import annotations

import re

import streamlit as st

from ai import whatsapp
from ai.store import CaseStore
from ui import demo_case as dc
from ui.theme import inr


def approve_form(merchant: dict, partners: tuple) -> None:
    """Admin side. Stands in for each lender approving from its own system."""
    st.subheader("Lender approvals")
    st.caption("Demo: record what a lender decided. These are not real offers from these companies.")
    with st.form(f"offer_{merchant['id']}", clear_on_submit=True):
        a, b = st.columns(2)
        who = a.selectbox("Lender", partners)
        amount = b.number_input("Amount (₹)", min_value=1000, max_value=1_000_000,
                                value=50_000, step=5000)
        sure = st.checkbox("This lender has approved it. Alert the merchant on WhatsApp.")
        sent = st.form_submit_button("Record approval", type="primary")
    with CaseStore(dc.DB_PATH) as store:
        if sent:
            if not sure:
                st.warning("Tick the box to confirm the approval.")
            elif store.accepted_offer(merchant["id"]):
                st.warning("This merchant has already accepted an offer.")
            elif not store.add_offer(merchant["id"], who, int(amount)):
                st.warning(f"{who} already has an open offer for this merchant.")
            else:
                status = whatsapp.send(store.phone(merchant["id"]), whatsapp.message(
                    merchant.get("language", "en"), merchant["name"], who, inr(amount)))
                st.info(status)
        if taken := store.accepted_offer(merchant["id"]):
            st.error(f"{merchant['name']} accepted {taken['lender']}. "
                     "Every other lender: do not pay out.", icon=":material/block:")
        for o in store.offers(merchant["id"]):
            state = {"open": "waiting for the merchant", "accepted": "accepted",
                     "closed": "closed, do not pay out"}[o["status"]]
            st.write(f"{o['lender']}: {inr(o['amount'])}, {state}")
            phone = store.phone(merchant["id"])
            if o["status"] == "open" and phone:
                st.link_button(f"Send {o['lender']} alert on WhatsApp", whatsapp.chat_link(
                    phone, whatsapp.message(merchant.get("language", "en"), merchant["name"],
                                            o["lender"], inr(o["amount"]))),
                    icon=":material/chat:")
        if store.offers(merchant["id"]) and not store.phone(merchant["id"]):
            st.caption("To send an alert, the merchant first saves a WhatsApp number.")


def merchant_panel(merchant: dict) -> None:
    """Merchant side: compare offers, accept one, the others close."""
    with CaseStore(dc.DB_PATH) as store:
        offers = store.offers(merchant["id"])
        if not store.phone(merchant["id"]):
            with st.form("wa_number", border=False):
                raw = st.text_input("WhatsApp number for approval alerts (optional)",
                                    placeholder="10-digit mobile number")
                if st.form_submit_button("Save number"):
                    number = re.sub(r"^\+91|\s|-", "", raw.strip())
                    if re.fullmatch(r"[6-9]\d{9}", number):
                        store.set_phone(merchant["id"], number)
                        st.rerun()
                    st.error("Enter a valid 10-digit mobile number.")
        if not offers:
            return
        st.subheader("Your offers")
        taken = store.accepted_offer(merchant["id"])
        st.caption("Accept one. The others close and nothing is borrowed from them.")
        for o in offers:
            with st.container(border=True, horizontal=True, vertical_alignment="center"):
                st.markdown(f"**{o['lender']}**  \n{inr(o['amount'])} (demo offer)")
                if o["status"] == "open" and not taken:
                    if st.button("Accept this offer", key=f"acc_{o['id']}"):
                        store.accept_offer(merchant["id"], o["id"])
                        st.rerun()
                else:
                    st.markdown("**Accepted**" if o["status"] == "accepted" else "Closed")
