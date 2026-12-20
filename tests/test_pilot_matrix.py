"""P2.8: auto-discovered role matrix.

Every public function in pilot.repo.Repo, pilot.services and
pilot.engine_bridge is enumerated by introspection and exercised against
merchant A's shared case as each actor shape. EXPECTED_OUTCOMES must contain
an entry for EVERY discovered function — the test FAILS if a new public
function ships without a declared expected outcome.

Actors (world fixture):
  ma    merchant owner of case_a
  mb    other merchant (owns case_b only)
  oa_x  org_admin of org X (case_a is shared with org X)
  lx    org-wide lender in org X
  lpx   plain lender in org X — not org-wide, unassigned
  ly    lender in org Y — foreign org, not org-wide
  lxy   org-wide lender in org Y — foreign org
  oa_y  org_admin of org Y — foreign org
  admin platform_admin

Expected values: "ok" (no exception), "notfound", "forbidden",
"skip" (function takes no Principal — not authz-scoped).
"""
from __future__ import annotations

import inspect

import pytest

from pilot import engine_bridge as eb
from pilot import services
from pilot.repo import Repo
from tests.test_pilot_isolation import world  # noqa: F401  (fixture)

ACTORS = ["ma", "mb", "oa_x", "lx", "lpx", "ly", "lxy", "oa_y", "admin"]

# case_a is shared with org X. Visibility: owner + org-X members who are
# org_admin / org-wide / assigned. Everyone else -> NotFound.
_CASE_READ = {"ma": "ok", "mb": "notfound", "oa_x": "ok", "lx": "ok",
              "lpx": "notfound", "ly": "notfound", "lxy": "notfound",
              "oa_y": "notfound", "admin": "notfound"}
# merchant-owner writes: only ma; lenders get the same NotFound as strangers
_MERCHANT_WRITE = {"ma": "ok", "mb": "notfound", "oa_x": "notfound",
                   "lx": "notfound", "lpx": "notfound", "ly": "notfound",
                   "lxy": "notfound", "oa_y": "notfound", "admin": "notfound"}
# lender-workspace content: visible lenders ok; merchant sees it exists but
# is Forbidden; invisible principals NotFound
_LENDER_CONTENT = {"ma": "forbidden", "mb": "notfound", "oa_x": "ok",
                   "lx": "ok", "lpx": "notfound", "ly": "notfound",
                   "lxy": "notfound", "oa_y": "notfound", "admin": "notfound"}
# lender-workspace writes (notes/decisions): merchant Forbidden AFTER the
# case resolves; invisible -> NotFound
_LENDER_WRITE = dict(_LENDER_CONTENT)
# org_admin sees case METADATA only by default (ORG_ADMIN_CAN_VIEW_CONTENT
# off): every content read that goes through _case_owned is NotFound,
# identical to a foreign id.
_ORG_ADMIN_CONTENT = dict(_CASE_READ, oa_x="notfound")
# org-management on org X: only oa_x
_ORG_X_ADMIN = {"ma": "notfound", "mb": "notfound", "oa_x": "ok",
                "lx": "forbidden", "lpx": "forbidden", "ly": "notfound",
                "lxy": "notfound", "oa_y": "notfound", "admin": "forbidden"}
# org-management on org X where platform_admin IS allowed (invitations)
_ORG_X_INVITE = dict(_ORG_X_ADMIN, admin="ok")
_PLATFORM_ONLY = {"ma": "forbidden", "mb": "forbidden", "oa_x": "forbidden",
                  "lx": "forbidden", "lpx": "forbidden", "ly": "forbidden",
                  "lxy": "forbidden", "oa_y": "forbidden", "admin": "ok"}
# self-scoped / harmless for every authenticated principal
_ALL_OK = {a: "ok" for a in ACTORS}
_SKIP = {a: "skip" for a in ACTORS}

EXPECTED_OUTCOMES: dict[str, dict[str, str]] = {
    # ---------------------------------------------------------- Repo: users
    "upsert_user": _SKIP,               # takes Identity, not Principal
    "get_principal": _SKIP,             # internal rebuild, no authz arg
    "require_active": _ALL_OK,
    "set_account_status": _PLATFORM_ONLY,
    "platform_admin_exists": _SKIP,
    "user_display": _SKIP,
    "list_users": _PLATFORM_ONLY,
    # ------------------------------------------------- Repo: merchant profile
    "upsert_merchant_profile": {"ma": "ok", "mb": "ok", "oa_x": "forbidden",
                                "lx": "forbidden", "lpx": "forbidden",
                                "ly": "forbidden", "lxy": "forbidden",
                                "oa_y": "forbidden", "admin": "forbidden"},
    "get_merchant_profile": _ALL_OK,    # self-scoped; None for non-merchants
    # ------------------------------------------------------------- Repo: orgs
    "create_organisation": _PLATFORM_ONLY,
    "get_organisation": {"ma": "notfound", "mb": "notfound", "oa_x": "ok",
                         "lx": "ok", "lpx": "ok", "ly": "notfound",
                         "lxy": "notfound", "oa_y": "notfound",
                         "admin": "ok"},
    "get_shareable_org": _SKIP,         # public minimal view, no Principal
    "list_shareable_orgs": _SKIP,
    "list_organisations": _ALL_OK,      # scoped; empty for merchants
    # ------------------------------------------------------- Repo: memberships
    "add_membership": _ORG_X_ADMIN,
    "list_members": _ORG_X_ADMIN,
    # ----------------------------------------------------- Repo: invitations
    "create_invitation": _ORG_X_INVITE,
    "accept_invitation": {a: "notfound" for a in ACTORS},  # bogus token
    "pending_invitations": _ALL_OK,     # scoped to own email
    # ------------------------------------------------------------- Repo: consent
    "grant_consent": _ALL_OK,           # self-service consent
    "withdraw_consent": {"ma": "ok", "mb": "notfound", "oa_x": "notfound",
                         "lx": "notfound", "lpx": "notfound",
                         "ly": "notfound", "lxy": "notfound",
                         "oa_y": "notfound", "admin": "notfound"},
    "has_consent": _SKIP,               # takes user_id, not Principal
    # -------------------------------------------------------------- Repo: cases
    "create_case": {"ma": "ok", "mb": "ok", "oa_x": "forbidden",
                    "lx": "forbidden", "lpx": "forbidden", "ly": "forbidden",
                    "lxy": "forbidden", "oa_y": "forbidden",
                    "admin": "forbidden"},
    "get_case": {"ma": "ok", "mb": "notfound", "oa_x": "ok", "lx": "ok",
                 "lpx": "notfound", "ly": "notfound", "lxy": "notfound",
                 "oa_y": "notfound", "admin": "ok"},  # metadata, redacted
    "list_cases": _ALL_OK,              # scoped per role
    "update_case": {"ma": "ok", "mb": "notfound", "oa_x": "ok", "lx": "ok",
                    "lpx": "notfound", "ly": "notfound", "lxy": "notfound",
                    "oa_y": "notfound", "admin": "forbidden"},
    "share_case": _MERCHANT_WRITE,
    "withdraw_sharing": _MERCHANT_WRITE,
    "redact_case": _MERCHANT_WRITE,
    "export_case": _MERCHANT_WRITE,
    # ------------------------------------------------------- Repo: documents
    "find_document_by_sha": _ORG_ADMIN_CONTENT,
    "add_document": _MERCHANT_WRITE,
    "get_document": _ORG_ADMIN_CONTENT,
    "list_documents": _ORG_ADMIN_CONTENT,
    "document_extractions": _ORG_ADMIN_CONTENT,
    "mark_document_deleted": _MERCHANT_WRITE,
    # ------------------------------------------------- Repo: turns/facts/memos
    "add_turn": _MERCHANT_WRITE,
    "turns": _ORG_ADMIN_CONTENT,
    "save_facts": _MERCHANT_WRITE,
    "facts": _ORG_ADMIN_CONTENT,
    "save_memo": _MERCHANT_WRITE,
    "memos": _ORG_ADMIN_CONTENT,
    # ------------------------------------------------- Repo: notes/decisions
    "add_lender_note": _LENDER_WRITE,
    "lender_notes": _LENDER_CONTENT,
    "record_decision": _LENDER_WRITE,
    "decisions": _LENDER_CONTENT,
    # ------------------------------------------------------------- Repo: usage
    "consume_quota": _ALL_OK,           # self-scoped counter
    "audit_entries": _PLATFORM_ONLY,
    "purge_expired": _PLATFORM_ONLY,    # dry_run=True in the call args
    # ------------------------------------------------------------ services
    "ensure_user": _SKIP,               # takes Identity, not Principal
    "save_profile": {"ma": "ok", "mb": "ok", "oa_x": "forbidden",
                     "lx": "forbidden", "lpx": "forbidden", "ly": "forbidden",
                     "lxy": "forbidden", "oa_y": "forbidden",
                     "admin": "forbidden"},
    "grant_terms": _ALL_OK,
    "grant_ai_processing": _ALL_OK,
    "case_progress": {"ma": "ok", "mb": "notfound", "oa_x": "notfound",
                      "lx": "ok", "lpx": "notfound", "ly": "notfound",
                      "lxy": "notfound", "oa_y": "notfound",
                      "admin": "notfound"},
    "submit_case": _MERCHANT_WRITE,
    "unshare_case": _MERCHANT_WRITE,
    "lender_queue": _ALL_OK,            # scoped; may be empty
    "request_deletion": _MERCHANT_WRITE,
    # ------------------------------------------------------- engine_bridge
    "load_ledger": _ORG_ADMIN_CONTENT,
    "next_question": _ORG_ADMIN_CONTENT,
    "answer": _MERCHANT_WRITE,
    "ingest_upload": _MERCHANT_WRITE,
    "build_case_memo": _ORG_ADMIN_CONTENT,
    "save_memo_version": _MERCHANT_WRITE,
}


def _call_args(w):
    """(args, kwargs) per function name — real ids from the world fixture."""
    cid, did, sha = w["case_a"], w["doc_a"], w["sha_a"]
    return {
        "accept_invitation": (("bogus-token",), {}),
        "add_document": ((cid,), {"storage_key": "k/mx", "sha256": "d" * 64,
                              "size": 1, "detected_mime": "image/png",
                              "filename_meta": "x.png"}),
        "add_lender_note": ((cid, "matrix note"), {}),
        "add_membership": ((w["org_x"], w["ly"].user_id, "lender"), {}),
        "add_turn": ((cid, {"seq": 900, "slot": "mx", "status": "answered"}), {}),
        "audit_entries": ((), {}),
        "consume_quota": (("ai_call", 1000), {}),
        "create_case": ((), {}),
        "create_invitation": ((w["org_x"], "mx@x.test", "lender"), {}),
        "create_organisation": (("Matrix Org",), {}),
        "decisions": ((cid,), {}),
        "document_extractions": ((cid,), {}),
        "export_case": ((cid,), {}),
        "facts": ((cid,), {}),
        "find_document_by_sha": ((cid, sha), {}),
        "get_case": ((cid,), {}),
        "get_document": ((did,), {}),
        "get_merchant_profile": ((), {}),
        "get_organisation": ((w["org_x"],), {}),
        "grant_consent": (("account_terms", "matrix-v1"), {}),
        "lender_notes": ((cid,), {}),
        "list_cases": ((), {}),
        "list_documents": ((cid,), {}),
        "list_members": ((w["org_x"],), {}),
        "list_organisations": ((), {}),
        "mark_document_deleted": ((did,), {}),
        "memos": ((cid,), {}),
        "pending_invitations": ((), {}),
        "purge_expired": ((365, None, True), {}),
        "record_decision": ((cid, "more_info"), {"reason_code": "mx"}),
        "redact_case": ((cid,), {}),
        "require_active": ((), {}),
        "save_facts": ((cid, [w["fact_a"]]), {}),
        "save_memo": ((cid, "mx", {"v": 1}), {}),
        "set_account_status": ((w["mb"].user_id, "active"), {}),
        "share_case": ((cid, w["org_y"], {"consent_id": "mx"}), {}),
        "turns": ((cid,), {}),
        "update_case": ((cid,), {"status": "under_review"}),
        "upsert_merchant_profile": (({"business_name": "MX"},), {}),
        "withdraw_consent": ((w["consent_id"],), {}),
        "withdraw_sharing": ((cid,), {}),
        # services — signature (repo, principal, ...)
        "save_profile": (({"business_name": "MX"},), {}),
        "grant_terms": ((), {}),
        "grant_ai_processing": ((), {}),
        "case_progress": ((cid,), {}),
        "submit_case": ((cid, w["org_y"]), {}),
        "unshare_case": ((cid,), {}),
        "lender_queue": ((), {}),
        "request_deletion": ((cid,), {}),
        # engine_bridge — signature (repo, principal, ...)
        "load_ledger": ((cid,), {}),
        "next_question": ((cid,), {}),
        "answer": ((cid, "1000"), {}),
        "ingest_upload": ((cid, "mx.csv",
                           b"date,amount,type\n2025-01-01,100.00,credit\n"
                           b"2025-01-02,50.00,debit\n",
                           "text/csv", w["cfg"], w["fs"]), {}),
        "build_case_memo": ((cid,), {}),
        "save_memo_version": ((cid, "mx"), {}),
    }


def _public_functions():
    """{kind:name -> (kind, name)} for functions DEFINED in each module
    (re-exported imports are not the module's own API)."""
    out = {}
    for n, f in inspect.getmembers(Repo, inspect.isfunction):
        if not n.startswith("_") and f.__module__ == "pilot.repo":
            out[f"repo:{n}"] = ("repo", n)
    for kind, mod in (("svc", services), ("eb", eb)):
        for n, f in inspect.getmembers(mod, inspect.isfunction):
            if not n.startswith("_") and f.__module__ == mod.__name__:
                out[f"{kind}:{n}"] = (kind, n)
    return out


def _invoke(kind, name, repo, principal, args, kwargs):
    if kind == "repo":
        return getattr(repo, name)(principal, *args, **kwargs)
    fn = getattr(services if kind == "svc" else eb, name)
    return fn(repo, principal, *args, **kwargs)


def test_every_public_function_has_expected_outcome(world, pilot_env):
    """Discovery guard: any new public function without a table entry
    fails here before the matrix even runs."""
    discovered = set(_public_functions())
    pub = _public_functions()
    tabled = {k for k in pub if k.split(":", 1)[1] in EXPECTED_OUTCOMES}
    missing = discovered - tabled
    extra = tabled - discovered
    assert not missing, \
        f"public functions missing from EXPECTED_OUTCOMES: {sorted(missing)}"
    assert not extra, \
        f"EXPECTED_OUTCOMES entries with no such function: {sorted(extra)}"


@pytest.mark.parametrize("actor", ACTORS)
def test_role_matrix(world, pilot_env, actor):
    """Run every tabled function as `actor`; outcome must match the table.
    Each call runs in its own session that is ROLLED BACK, so write probes
    cannot pollute the shared world."""
    from pilot.policy import Forbidden, NotFound
    principal = world[actor]
    args_map = _call_args(world)
    failures = []
    for key, (kind, name) in sorted(_public_functions().items()):
        expected = EXPECTED_OUTCOMES.get(name, {}).get(actor)
        if expected is None:
            failures.append(f"{key}: no expected outcome for {actor}")
            continue
        if expected == "skip":
            continue
        args, kwargs = args_map.get(name, ((), {}))
        s = pilot_env.db.session()
        try:
            repo = Repo(s)
            _invoke(kind, name, repo, principal, args, kwargs)
            outcome = "ok"
        except NotFound:
            outcome = "notfound"
        except Forbidden:
            outcome = "forbidden"
        except Exception as exc:  # noqa: BLE001 — report, don't hide
            outcome = f"error:{type(exc).__name__}"
        finally:
            s.rollback()
            s.close()
        if outcome != expected:
            failures.append(f"{key} as {actor}: expected {expected}, "
                            f"got {outcome}")
    assert not failures, "\n".join(failures)
