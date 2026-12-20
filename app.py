"""Bolo Credit: Streamlit app. Thin router.

Default, APP_MODE=demo or DEMO_MODE=1 -> the synthetic demo (no auth, SQLite
CaseStore). APP_MODE=pilot, or a DATABASE_URL -> authenticated pilot mode
(OIDC or local dev_fake identities, SQLAlchemy + Alembic schema).
"""
from __future__ import annotations

import os

import streamlit as st

from ai import llm
from pilot import config as pilot_config
from ui.theme import cover

st.set_page_config(page_title="Bolo Credit", layout="wide")

mode = pilot_config.app_mode()

if mode == "demo":
    from data.synthetic_merchants import load_merchants
    from ui import demo_case, lender, merchant

    offline = demo_case.offline()
    cover("Offline demo, synthetic data" if offline else
          f"Live AI ({llm.provider_name().capitalize()}), synthetic data")

    by_id = {m["id"]: m for m in sorted(load_merchants(), key=lambda m: not m.get("demo"))}
    a, b = st.columns([2, 3], vertical_alignment="bottom")
    role = a.segmented_control(
        "View as", ["Merchant", "Lender"], default="Merchant", required=True, key="role",
        help="Switches screens for the demo. It is not access control.")
    if role == "Merchant":
        merchant_id = b.selectbox(
            "Merchant", list(by_id),
            format_func=lambda k: f"{by_id[k]['name']}, {by_id[k]['shop_type'].lower()}, "
                                  f"{by_id[k]['city']}"
                                  + (" (guided demo)" if by_id[k].get("demo") else ""))
        merchant.render(by_id[merchant_id])
    else:
        lender.render()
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

    # pending invitations addressed to this account's email
    from ui import pilot_invite
    pilot_invite.render(principal, cfg)

    if principal.role_family == "merchant":
        from ui import pilot_merchant
        pilot_merchant.render(principal, cfg)
    elif principal.role_family in {"lender", "org_admin"}:
        from ui import pilot_lender
        pilot_lender.render(principal, cfg)
    else:
        st.info("platform_admin accounts manage users/orgs/audit via "
                "`scripts/admin.py` — there is no admin UI in Phase A.")
