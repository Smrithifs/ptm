"""Postgres integration smoke test. Skipped unless DATABASE_URL_TEST is
set — it expects a SCRATCH database (tables are created and dropped)."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, inspect

from pilot import db, models
from pilot.repo import Repo
from pilot.identity import Identity
from tests.conftest import pilot_session

DATABASE_URL_TEST = os.getenv("DATABASE_URL_TEST", "")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL_TEST,
    reason="DATABASE_URL_TEST not set — skipping Postgres integration test")


def test_postgres_repo_smoke():
    with pilot_session(DATABASE_URL_TEST) as pdb:
        s = pdb.session()
        try:
            repo = Repo(s)
            ident = Identity(issuer="pg-test", subject="sub-1",
                             email="pg@example.test", email_verified=True)
            row = repo.upsert_user(ident, "merchant")
            principal = repo.get_principal(row["user_id"])
            repo.require_active(principal)
            case = repo.create_case(principal, lang="en")
            got = repo.get_case(principal, case["case_id"])
            assert got["owner_user_id"] == principal.user_id
            # UUIDs round-trip as strings on Postgres too
            assert len(case["case_id"]) == 36
            tables = set(inspect(pdb.engine()).get_table_names())
            assert {"users", "cases", "consents", "documents",
                    "audit_log"} <= tables
            s.commit()
        finally:
            s.close()
        # clean up the scratch schema
        models.metadata.drop_all(pdb.engine())
