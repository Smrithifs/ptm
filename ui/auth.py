"""Demo-mode sign-in: merchants (mobile code or Google), profile form, admin.

The mobile code is shown on screen because no SMS provider is connected. The
admin signs in through the same box; its ID and password come from .env and
the admin login is off when they are unset. Only the last four Aadhaar digits
are ever stored.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets

import streamlit as st

from ai.store import CaseStore
from data.synthetic_merchants import CITIES, SHOP_TYPES, load_merchants
from ui import demo_case as dc

LANGS = {"en": "English", "hi": "हिन्दी", "kn": "ಕನ್ನಡ", "ta": "தமிழ்"}


def profiles() -> list[dict]:
    with CaseStore(dc.DB_PATH) as store:
        return store.profiles()


def as_merchant(p: dict) -> dict:
    """A signed-up business in the shape the engine expects."""
    base = next(m for m in load_merchants() if m["id"] == "DEMO01") if p["sample_upi"] else {
        "upi_daily": [], "supplier_ledger": [], "repayment_history": [],
        "opex": {}, "obligations": {}}
    return {**base, "id": p["merchant_id"], "name": p["business"],
            "shop_type": p["shop_type"], "city": p["city"], "language": p["language"]}


def mask_identity(identity: str) -> str:
    kind, _, value = identity.partition(":")
    return f"+91 {value}" if kind == "phone" else value


def sign_out() -> None:
    google = st.session_state.get("identity", "").startswith("google:")
    for key in list(st.session_state):
        if key != "splash_shown":
            del st.session_state[key]
    if google:
        st.logout()


def _google_ready() -> bool:
    try:
        return "auth" in st.secrets
    except FileNotFoundError:
        return False


def _is_admin(user: str, password: str) -> bool:
    expected = os.getenv("ADMIN_PASSWORD", "")
    return bool(expected) and user == os.getenv("ADMIN_ID") and hmac.compare_digest(
        password.encode(), expected.encode())


def sign_in() -> None:
    """Login screen. Sets session_state identity (merchant) or is_admin."""
    if _google_ready() and st.user.get("is_logged_in") and st.user.get("email"):
        st.session_state["identity"] = f"google:{st.user['email']}"
        st.rerun()
    _, mid, _ = st.columns([1, 2, 1])
    with mid, st.container(key="signin"):
        st.subheader("Sign in")
        ready = _google_ready()
        st.button("Continue with Google", on_click=st.login if ready else None,
                  disabled=not ready, width="stretch", icon=":material/account_circle:")
        if not ready:
            st.caption("Google sign-in needs setup: see scripts/google_auth_setup.py.")
        st.divider()
        user = st.text_input("Mobile number", placeholder="10-digit mobile number",
                             key="login_id").strip()
        admin_id = os.getenv("ADMIN_ID", "")
        if admin_id and user == admin_id:
            password = st.text_input("Password", type="password", key="login_pw")
            if st.button("Sign in", type="primary", width="stretch"):
                if _is_admin(user, password):
                    st.session_state["is_admin"] = True
                    st.rerun()
                st.error("Wrong password.")
            st.stop()
        number = re.sub(r"^\+91|\s|-", "", user)
        if st.button("Send code", type="primary", width="stretch"):
            if re.fullmatch(r"[6-9]\d{9}", number):
                st.session_state["otp"] = (number, f"{secrets.randbelow(10**6):06d}")
            else:
                st.error("Enter a valid 10-digit mobile number.")
        sent = st.session_state.get("otp")
        if sent and sent[0] == number:
            st.info(f"Demo mode, no SMS is sent. Your code is **{sent[1]}**")
            code = st.text_input("Enter the 6-digit code", max_chars=6, key="login_code")
            if st.button("Verify and continue", width="stretch"):
                if code == sent[1]:
                    st.session_state["identity"] = f"phone:{number}"
                    st.session_state.pop("otp")
                    st.rerun()
                st.error("That code doesn't match.")
    st.stop()


def profile() -> dict:
    """The signed-in merchant's details, asking for them the first time."""
    identity = st.session_state.get("identity")
    if not identity:
        st.stop()
    found = next((p for p in profiles() if p["identity"] == identity), None)
    if found:
        return found
    _, mid, _ = st.columns([1, 3, 1])
    with mid, st.form("profile"):
        st.subheader("Tell us about you")
        owner = st.text_input("Your name")
        business = st.text_input("Business name")
        a, b = st.columns(2)
        shop = a.selectbox("Type of business", SHOP_TYPES)
        city = b.selectbox("City", CITIES)
        lang = st.segmented_control("Language you'll speak", list(LANGS), format_func=LANGS.get,
                                    default="en", required=True)
        aadhaar = st.text_input("Aadhaar number", max_chars=14,
                                help="Use a made-up number in this demo. Only the last 4 digits are saved.")
        sample = st.checkbox("Use a sample Paytm UPI history (synthetic) for this demo", value=True)
        agree = st.checkbox("I agree to these details being saved on this computer for the demo")
        done = st.form_submit_button("Continue", type="primary", width="stretch")
        if done:
            digits = re.sub(r"[\s-]", "", aadhaar)
            if not (owner.strip() and business.strip()):
                st.error("Enter your name and business name.")
            elif not re.fullmatch(r"\d{12}", digits):
                st.error("Aadhaar number must be 12 digits.")
            elif not agree:
                st.error("Tick the agreement box to continue.")
            else:
                with CaseStore(dc.DB_PATH) as store:
                    store.save_profile({
                        "identity": identity,
                        "merchant_id": "U" + hashlib.sha256(identity.encode()).hexdigest()[:10],
                        "owner": owner.strip(), "business": business.strip(),
                        "shop_type": shop, "city": city, "language": lang,
                        "aadhaar_last4": digits[-4:], "sample_upi": int(sample)})
                st.rerun()
    st.stop()
