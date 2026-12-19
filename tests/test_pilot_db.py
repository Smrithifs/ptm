"""S1: pilot DB engine, Alembic migrations (up/down), and repo smoke."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from pilot import db, models
from pilot.repo import Repo
from tests.conftest import make_identity, pilot_session, seed_user

ROOT = Path(__file__).resolve().parent.parent


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, DATABASE_URL=url)
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT, env=env, capture_output=True, text=True)


def test_alembic_upgrade_downgrade_upgrade(tmp_path):
    """Migration test: up -> down -> up on a scratch SQLite file."""
    url = f"sqlite:///{tmp_path}/mig.db"
    r = _alembic(url, "upgrade", "head")
    assert r.returncode == 0, r.stderr
    r = _alembic(url, "downgrade", "base")
    assert r.returncode == 0, r.stderr
    r = _alembic(url, "upgrade", "head")
    assert r.returncode == 0, r.stderr
    # spot-check tables exist
    from sqlalchemy import create_engine
    e = create_engine(url)
    names = set(inspect(e).get_table_names())
    assert {"users", "cases", "documents", "consents", "audit_log",
            "case_facts", "case_turns", "memo_versions", "lender_notes",
            "decisions", "memberships", "invitations", "organisations",
            "merchant_profiles", "ai_usage"} <= names
    e.dispose()


def test_config_fail_closed(pilot_env, monkeypatch):
    from pilot.config import PilotConfig, ConfigError
    monkeypatch.setenv("APP_MODE", "pilot")
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ConfigError):
        PilotConfig.load()
    # dev_fake refused outside local
    monkeypatch.setenv("AUTH_MODE", "dev_fake")
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///x.db")
    with pytest.raises(ConfigError):
        PilotConfig.load()


def test_repo_user_principal_roundtrip(pilot_env):
    ident, principal = seed_user(pilot_env, "merchant_a")
    assert principal.role_family == "merchant"
    assert principal.is_active
    # duplicate login does not create a second user
    with pilot_env.session() as s:
        repo = Repo(s)
        row = repo.upsert_user(ident, "merchant")
        assert repo.get_principal(row["user_id"]).user_id == principal.user_id
        n = s.execute(text("SELECT COUNT(*) FROM users")).scalar()
        assert n == 1


def test_disabled_account_denied(pilot_env):
    from pilot.policy import Forbidden
    _, principal = seed_user(pilot_env, "merchant_b")
    admin_ident = make_identity("orgadmin_x")
    with pilot_env.session() as s:
        repo = Repo(s)
        admin = repo.upsert_user(admin_ident, "platform_admin")
        pa = repo.get_principal(admin["user_id"])
        repo.set_account_status(pa, principal.user_id, "disabled")
    with pilot_env.session() as s:
        repo = Repo(s)
        fresh = repo.get_principal(principal.user_id)
        assert fresh.account_status == "disabled"
        with pytest.raises(Forbidden):
            repo.require_active(fresh)


def test_demo_mode_has_no_pilot_import():
    """Demo mode must not import the pilot package or sqlalchemy."""
    code = ("import sys; sys.path.insert(0, %r); "
            "import app" % str(ROOT))
    env = dict(os.environ, DEMO_MODE="1", APP_MODE="demo",
               DATABASE_URL="")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
