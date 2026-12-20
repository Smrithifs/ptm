"""Shared fixtures for pilot-mode tests. All offline: in-memory/temp
SQLite, fake identities, no network, no real IdP."""
from __future__ import annotations

import os

# Keep the suite offline whatever the developer's .env says. load_dotenv()
# never overrides variables that already exist, so set them before importing
# the app: a real LLM_API_KEY must not leak into tests.
os.environ.update(LLM_PROVIDER="mock", LLM_API_KEY="", LLM_MODEL="",
                  DEMO_MODE="", APP_MODE="", SARVAM_API_KEY="",
                  TWILIO_ACCOUNT_SID="", TWILIO_AUTH_TOKEN="", TWILIO_WHATSAPP_FROM="")

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from pilot import db, models
from pilot.identity import DEV_FAKE_IDENTITIES, Identity
from pilot.repo import Repo


@contextmanager
def pilot_session(database_url: str):
    """Configure the pilot DB engine for `database_url`, yield a Repo
    factory, then reset. Used by the `pilot_env` fixture and directly by
    tests that need a custom URL."""
    db.reset()
    db.configure(database_url)
    models.metadata.create_all(db.engine())
    try:
        yield db
    finally:
        db.reset()


@pytest.fixture()
def pilot_env(tmp_path):
    """A fresh pilot DB (temp SQLite file) + session helper."""
    url = f"sqlite:///{tmp_path}/pilot.db"
    with pilot_session(url) as _db:
        @contextmanager
        def session():
            s = _db.session()
            try:
                yield s
                s.commit()
            except Exception:
                s.rollback()
                raise
            finally:
                s.close()
        yield SimpleNamespace(db=_db, session=session)


def make_identity(key: str) -> Identity:
    spec = next(d for d in DEV_FAKE_IDENTITIES if d["key"] == key)
    return Identity(issuer=spec["issuer"], subject=spec["subject"],
                    email=spec["email"], email_verified=True,
                    name=spec["name"])


def seed_user(pilot_env, key: str, role_family: str | None = None):
    """Create a user via repo.upsert_user and return (Identity, Principal)."""
    ident = make_identity(key)
    if role_family:
        ident = Identity(issuer=ident.issuer, subject=ident.subject,
                         email=ident.email, email_verified=True,
                         name=ident.name)
    with pilot_env.session() as s:
        repo = Repo(s)
        row = repo.upsert_user(ident, role_family or
                               next(d["role_family"] for d in
                                    DEV_FAKE_IDENTITIES if d["key"] == key))
        principal = repo.get_principal(row["user_id"])
    return ident, principal
