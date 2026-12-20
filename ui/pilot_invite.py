"""Accept-invitation screen (pilot mode). Shown to any signed-in principal
who has pending invitations addressed to their account email. The raw
token arrives out-of-band (invite email / admin CLI output) — only its
sha256 is stored."""
from __future__ import annotations

import streamlit as st

from pilot import web
from pilot.policy import Forbidden, NotFound
from pilot.repo import Repo


def render(principal, cfg) -> bool:
    """Render the accept-invitation widget. Returns True if an invitation
    was just accepted (caller should st.rerun())."""
    with web.unit_of_work() as s:
        pending = Repo(s).pending_invitations(principal)
    if not pending:
        return False

    st.subheader("You have been invited")
    for inv in pending:
        st.write(f"**{inv['org_name']}** — role: `{inv['proposed_role']}` "
                 f"(expires {inv['expires_at'][:10]})")
    token = st.text_input("Invitation token", type="password",
                          key="invite_token")
    if st.button("Accept invitation", key="accept_invite") and token.strip():
        try:
            with web.unit_of_work() as s:
                Repo(s).accept_invitation(principal, token.strip())
            st.success("Invitation accepted — your access has been updated.")
            st.rerun()
            return True
        except NotFound:
            st.error("That invitation token is invalid, expired, used, or "
                     "addressed to a different email.")
        except Forbidden as exc:
            st.error(str(exc))
    return False
