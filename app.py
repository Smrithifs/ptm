"""Udaan: Streamlit app. Thin router.

Default, APP_MODE=demo or DEMO_MODE=1 -> the synthetic demo (no auth, SQLite
CaseStore). APP_MODE=pilot, or a DATABASE_URL -> authenticated pilot mode
(OIDC or local dev_fake identities, SQLAlchemy + Alembic schema).
"""
from __future__ import annotations

import os

import streamlit as st

from pilot import config as pilot_config
from ui.theme import cover
from ui import splash

st.set_page_config(page_title="Udaan", layout="wide")

splash.gate()

mode = pilot_config.app_mode()

if mode == "demo":
    from ai.store import CaseStore
    from ui import admin, auth, demo_case, merchant, offers

    cover("")
    if not (st.session_state.get("identity") or st.session_state.get("is_admin")):
        auth.sign_in()
    with st.container(horizontal=True, horizontal_alignment="right"):
        st.button("Sign out", icon=":material/logout:", on_click=auth.sign_out)
    if st.session_state.get("is_admin"):
        admin.render()
    elif st.session_state.get("identity"):
        details = auth.profile()
        shop = auth.as_merchant(details) | {"demo": bool(details["sample_upi"])}
        kind, _, number = details["identity"].partition(":")
        if kind == "phone":
            with CaseStore(demo_case.DB_PATH) as store:
                store.set_phone(shop["id"], number)
        offers.merchant_panel(shop)
        merchant.render(shop)
else:
    # ---------------- pilot mode: fail closed on bad config -------------
    cfg = None
    try:
        cfg = pilot_config.PilotConfig.load()
    except pilot_config.ConfigError as exc:
        st.error(f"Pilot configuration error: {exc}")
        st.stop()
    if cfg is None:
        st.stop()

    from pilot import db
    from pilot import web
    from sqlalchemy import inspect

    db.configure(cfg.database_url)
    # schema must exist via Alembic — never auto-create in pilot mode
    try:
        tables = set(inspect(db.engine()).get_table_names())
    except Exception as exc:
        st.error(f"Cannot reach pilot database: {type(exc).__name__}. "
                 "Check DATABASE_URL.")
        st.stop()
    if "users" not in tables:
        st.error("Pilot schema is not initialised. Run "
                 "`alembic upgrade head` with DATABASE_URL set, then reload.")
        st.stop()

    cover("Pilot, test identities only")
    st.caption("Authenticated pilot for synthetic and test identities only. "
               "NOT production-ready; see docs/COMPLIANCE_NOTES.md.")

    try:
        principal = web.current_principal(cfg)
    except pilot_config.ConfigError as exc:
        st.error(str(exc))
        st.stop()
    except Exception as exc:
        from pilot.policy import Forbidden
        if isinstance(exc, Forbidden):
            st.error(str(exc))
            st.stop()
        raise
    if principal is None:
        st.stop()

    if principal.role_family == "merchant":
        from ui import pilot_merchant
        pilot_merchant.render(principal, cfg)
    elif principal.role_family in {"lender", "org_admin"}:
        from ui import pilot_lender
        pilot_lender.render(principal, cfg)
    else:
        st.info("platform_admin accounts manage users/orgs/audit via "
                "`scripts/admin.py` — there is no admin UI in Phase A.")
