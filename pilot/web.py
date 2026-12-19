"""Streamlit-facing auth helpers. Resolves the current Principal on every
rerun (account_status is always re-read from the DB)."""
from __future__ import annotations

from contextlib import contextmanager

import streamlit as st

from pilot import db
from pilot.config import PilotConfig
from pilot.identity import (DEV_FAKE_IDENTITIES, Identity,
                            identity_from_claims)
from pilot.policy import Forbidden, NotFound
from pilot.repo import Repo
from pilot import services


@contextmanager
def unit_of_work():
    """One DB transaction per screen render.

    st.rerun()/st.stop() leave the block by raising a BaseException, so a
    plain `commit()` at the end of the block is skipped and the write is
    lost. Commit on those; roll back only on real errors."""
    with db.session() as s:
        try:
            yield s
        except Exception:
            s.rollback()
            raise
        except BaseException:
            s.commit()
            raise
        s.commit()


def _dev_fake_identity() -> Identity | None:
    """Local-only test identity picker (AUTH_MODE=dev_fake)."""
    keys = [d["key"] for d in DEV_FAKE_IDENTITIES]
    labels = {d["key"]: f"{d['name']} ({d['role_family']})"
              for d in DEV_FAKE_IDENTITIES}
    if "dev_fake_key" not in st.session_state:
        st.session_state["dev_fake_key"] = keys[0]
    choice = st.sidebar.selectbox("Sign in as (local test identity)",
                                  keys, format_func=lambda k: labels[k],
                                  key="dev_fake_picker")
    st.session_state["dev_fake_key"] = choice
    if st.sidebar.button("Sign out (dev_fake)"):
        st.session_state.clear()
        st.rerun()
    spec = next(d for d in DEV_FAKE_IDENTITIES if d["key"] == choice)
    return Identity(issuer=spec["issuer"], subject=spec["subject"],
                    email=spec["email"], email_verified=True,
                    name=spec["name"])


def current_identity(cfg: PilotConfig) -> Identity | None:
    """Return the validated Identity for this rerun, or None when the user
    must log in first. Raises nothing — callers render the login prompt."""
    if cfg.auth_mode == "dev_fake":
        return _dev_fake_identity()
    # OIDC via Streamlit native auth
    if not st.user.is_logged_in:
        st.login("oidc")
        st.stop()
    try:
        return identity_from_claims(st.user.to_dict())
    except Exception as exc:
        st.error(str(exc))
        if st.button("Sign out"):
            st.logout()
        st.stop()


def current_principal(cfg: PilotConfig):
    """Build the Principal for this rerun. Account status is re-checked
    against the DB on every call; disabled accounts are denied."""
    ident = current_identity(cfg)
    if ident is None:
        return None
    with unit_of_work() as s:       # first login creates the user row
        repo = Repo(s)
        principal = services.ensure_user(repo, ident)
    return principal


def with_repo(fn, *args, **kwargs):
    """Run fn(repo, principal, *args) inside a committed session."""
    with db.session() as s:
        repo = Repo(s)
        out = fn(repo, *args, **kwargs)
        s.commit()
        return out


def session_case_id() -> str | None:
    return st.session_state.get("pilot_case_id")


def set_session_case(case_id: str | None) -> None:
    if case_id is None:
        st.session_state.pop("pilot_case_id", None)
    else:
        st.session_state["pilot_case_id"] = case_id


def get_case_or_none(repo: Repo, principal, case_id: str):
    """Session-state case ids are re-validated against the Principal on
    every rerun — a stale/foreign id yields None, never data."""
    try:
        return repo.get_case(principal, case_id)
    except NotFound:
        return None
