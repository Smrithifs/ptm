"""Pilot admin CLI (Phase A — no admin UI). Every action is audited.

Usage (DATABASE_URL must be set; run `alembic upgrade head` first):

  python scripts/admin.py bootstrap-admin --email admin@example.test \
      --name "Platform Admin" --issuer <oidc-issuer> --subject <sub> \
      --email-verified
  python scripts/admin.py create-org --name "Acme Finance" --type lender
  python scripts/admin.py invite-lender --org <org_id> --email l@x.test \
      --role lender [--org-wide]
  python scripts/admin.py assign-case --case <case_id> --lender <user_id> \
      [--org <org_id>]
  python scripts/admin.py disable-user --user <user_id>
  python scripts/admin.py enable-user --user <user_id>
  python scripts/admin.py list-audit [--target-type case] [--target-id X]
  python scripts/admin.py list-users
  python scripts/admin.py list-orgs

The CLI acts with a synthetic platform_admin Principal; pass --actor-user
<user_id> to attribute audit rows to a real admin account instead.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pilot import db                                   # noqa: E402
from pilot.config import PilotConfig, ConfigError      # noqa: E402
from pilot.identity import Identity, Principal         # noqa: E402
from pilot.repo import Repo                            # noqa: E402


def _cli_principal(actor_user: str | None) -> Principal:
    return Principal(user_id=actor_user or "cli",
                     issuer="cli", subject="admin-cli",
                     email="", role_family="platform_admin",
                     account_status="active", memberships={})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="admin.py")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("bootstrap-admin")
    p.add_argument("--email", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--issuer", required=True,
                   help="OIDC issuer the admin will sign in with")
    p.add_argument("--subject", required=True,
                   help="OIDC subject the admin will sign in with")
    p.add_argument("--email-verified", action="store_true",
                   help="Assert the email was verified out-of-band")

    p = sub.add_parser("create-org")
    p.add_argument("--name", required=True)
    p.add_argument("--type", default="lender")

    p = sub.add_parser("invite-lender")
    p.add_argument("--org", required=True)
    p.add_argument("--email", required=True)
    p.add_argument("--role", default="lender",
                   choices=["lender", "org_admin"])

    p = sub.add_parser("assign-case")
    p.add_argument("--case", required=True)
    p.add_argument("--lender", required=True)
    p.add_argument("--org", default=None,
                   help="org_admin scope; omit for platform_admin")

    p = sub.add_parser("set-account-status")
    p.add_argument("--user", required=True)
    p.add_argument("--status", required=True,
                   choices=["active", "disabled"])

    p = sub.add_parser("list-audit")
    p.add_argument("--target-type", default="")
    p.add_argument("--target-id", default="")
    p.add_argument("--limit", type=int, default=100)

    p = sub.add_parser("list-users")
    p = sub.add_parser("list-orgs")

    for sp in sub.choices.values():
        sp.add_argument("--actor-user", default=None,
                        help="user_id to attribute audit rows to")

    args = ap.parse_args(argv)

    try:
        cfg = PilotConfig.load()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    db.configure(cfg.database_url)
    principal = _cli_principal(getattr(args, "actor_user", None))

    with db.session() as s:
        repo = Repo(s)
        if args.cmd == "bootstrap-admin":
            if repo.platform_admin_exists():
                print("A platform_admin already exists; bootstrap refused.")
                return 1
            if not args.email_verified:
                print("Refused: --email-verified required (assert the IdP "
                      "verified this email out-of-band).")
                return 1
            ident = Identity(issuer=args.issuer, subject=args.subject,
                             email=args.email.lower(),
                             email_verified=True, name=args.name)
            row = repo.upsert_user(ident, "platform_admin")
            s.commit()
            print(f"platform_admin created: user_id={row['user_id']} "
                  f"email={args.email}")
        elif args.cmd == "create-org":
            org = repo.create_organisation(principal, args.name, args.type)
            s.commit()
            print(f"organisation_id={org['organisation_id']} name={args.name}")
        elif args.cmd == "invite-lender":
            inv = repo.create_invitation(principal, args.org, args.email,
                                         args.role)
            s.commit()
            print(f"invitation_id={inv['invitation_id']}")
            print(f"RAW TOKEN (shown once, store it now): {inv['raw_token']}")
            print(f"expires in 7 days; only sha256 hash is stored.")
        elif args.cmd == "assign-case":
            case = repo.get_case(principal, args.case)
            fields = {"assigned_lender_user_id": args.lender}
            repo.update_case(principal, args.case, **fields)
            s.commit()
            print(f"case {args.case} assigned to lender {args.lender}")
        elif args.cmd == "set-account-status":
            repo.set_account_status(principal, args.user, args.status)
            s.commit()
            print(f"user {args.user} -> {args.status}")
        elif args.cmd == "list-audit":
            for a in repo.audit_entries(principal,
                                        target_type=args.target_type,
                                        target_id=args.target_id,
                                        limit=args.limit):
                print(f"{a['ts']} {a['action']} actor={a['actor_user_id']} "
                      f"role={a['actor_role']} target={a['target_type']}:"
                      f"{a['target_id']}")
        elif args.cmd == "list-users":
            for u in repo.list_users(principal):
                print(f"{u['user_id']} {u['email']} {u['role_family']} "
                      f"{u['account_status']}")
        elif args.cmd == "list-orgs":
            for o in repo.list_organisations(principal):
                print(f"{o['organisation_id']} {o['name']} ({o['type']}) "
                      f"{o['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
