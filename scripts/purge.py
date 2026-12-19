#!/usr/bin/env python3
"""Retention purge for the pilot schema.

Deletes stored document objects and redacts financial content (turns,
facts, memo bodies) for cases that have been `closed` for longer than
RETENTION_DAYS. Cases under legal_hold are never touched. Tombstones
(ids, action, timestamps, audit rows) are kept.

Usage:
    DATABASE_URL=... python scripts/purge.py [--dry-run] [--days N]

Requires a platform_admin to exist; the purge is performed under a
synthetic system principal with role_family=platform_admin (the script
itself is the privileged entry point, like scripts/admin.py).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pilot import db
from pilot.config import PilotConfig
from pilot.filestore import build_filestore
from pilot.identity import Principal
from pilot.repo import Repo


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true",
                    help="report what would be purged without changing anything")
    ap.add_argument("--days", type=int, default=None,
                    help="override RETENTION_DAYS")
    args = ap.parse_args()

    cfg = PilotConfig.load()
    days = args.days if args.days is not None else cfg.retention_days
    db.configure(cfg.database_url)
    fs = build_filestore(cfg)

    # system principal: platform_admin scope, no user identity — every
    # purge action is written to audit_log with actor_role=platform_admin
    system = Principal(user_id="system:purge", issuer="system",
                       subject="purge", email="", role_family="platform_admin",
                       account_status="active")
    with db.session() as s:
        repo = Repo(s)
        summary = repo.purge_expired(system, days, filestore=fs,
                                     dry_run=args.dry_run)
        s.commit()
    print(f"retention purge (dry_run={summary['dry_run']}, "
          f"retention_days={days}): {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
