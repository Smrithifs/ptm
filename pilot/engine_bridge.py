"""Engine bridge: drives the existing financial engine (ai/interview,
bill_reader, reconciliation, credit_memo) over pilot-owned cases.

Persistence model: facts/turns/memos live in the pilot DB (case_facts,
case_turns, memo_versions) scoped by case_id. Each call loads the ledger,
runs one engine step, persists what changed. The engine itself is
untouched — this module only moves data across the boundary.
"""
from __future__ import annotations

import json
from typing import Optional

from ai.bill_reader import ingest_document, read_document
from ai.credit_memo import build_memo
from ai.evidence import EvidenceLedger, Fact
from ai.interview import InterviewEngine
from ai.llm import ProcessingContext
from ai.platform_data import UploadedStatementProvider
from ai.reconciliation import run_reconciliation
from pilot import models as m
from pilot.filestore import (FileStoreError, sha256_of, validate_upload)
from pilot.identity import Principal
from pilot.policy import Forbidden, NotFound
from pilot.repo import Repo


def _merchant_dict(repo: Repo, case: dict) -> dict:
    """Minimal merchant dict for build_memo — pilot has no synthetic
    upi_daily, so trend stats are empty (honest)."""
    prof = case.get("merchant_profile") or {}
    return {"name": prof.get("business_name") or case.get("merchant_id") or "",
            "shop_type": prof.get("business_category", ""),
            "city": prof.get("city", "")}


def load_ledger(repo: Repo, principal: Principal, case_id: str
                ) -> tuple[EvidenceLedger, dict]:
    case = repo.get_case(principal, case_id)
    ledger = EvidenceLedger(case.get("merchant_id") or principal.user_id)
    superseded = {}
    # case_facts rows are JSON; replay in insertion order
    rows = repo.facts(principal, case_id)
    for fd in rows:
        try:
            f = Fact.from_dict(fd)
        except Exception:
            continue  # redacted tombstones etc.
        if f.id in ledger._facts:
            continue
        ledger._facts[f.id] = f
        ledger._order.append(f.id)
        if f.supersedes:
            superseded[f.supersedes] = f.id
    ledger._superseded_by.update(superseded)
    return ledger, case


def _persist_engine_state(repo: Repo, principal: Principal, case_id: str,
                          eng: InterviewEngine, n_prior_turns: int) -> int:
    """Persist every NEW history entry the engine produced (restored entries
    are the first n_prior_turns and are already in the DB)."""
    added = 0
    for e in eng.history[n_prior_turns:]:
        repo.add_turn(principal, case_id, {
            "seq": e.get("seq"), "slot": e.get("slot"),
            "question": e.get("question"),
            "answer_text": e.get("answer_text"),
            "status": e.get("status"), "fact_id": e.get("fact_id"),
            "note": e.get("note", "")})
        added += 1
    return added


def _restore_pending_confirm(eng: InterviewEngine, prior_turns: list[dict]
                             ) -> None:
    """Re-open a "You said X, correct?" step after the engine is rebuilt.

    The engine keeps the proposed value in memory only, so without this a
    later "yes" would be parsed as a fresh (number-less) answer and lost.
    The replayed history entry is dropped: that turn is already stored."""
    q = eng.next_question()
    asked = [t for t in prior_turns if t.get("slot") != "statement_upload"]
    if q is None or not asked:
        return
    last = asked[-1]
    if last.get("status") == "confirm_pending" \
            and last.get("slot") == q.slot_id:
        n = len(eng.history)
        eng.answer(last.get("answer_text") or "")
        del eng.history[n:]


def next_question(repo: Repo, principal: Principal, case_id: str,
                  lang: Optional[str] = None) -> Optional[dict]:
    """Return the next interview question for the merchant, or None when
    the engine is done. Persists nothing."""
    ledger, case = load_ledger(repo, principal, case_id)
    eng = InterviewEngine(ledger, lang or case.get("lang") or "en",
                          turns=(turns := repo.turns(principal, case_id)))
    _restore_pending_confirm(eng, turns)
    q = eng.next_question()
    if q is None:
        repo.update_case(principal, case_id, status="in_progress")
        return None
    return {"slot_id": q.slot_id, "text": q.text, "seq": q.seq,
            "clarify": getattr(q, "clarify", False),
            "reason": q.reason,
            "done_reason": eng.done_reason}


def answer(repo: Repo, principal: Principal, case_id: str, text: str
           ) -> dict:
    """Submit one interview answer; persist turn + new facts."""
    ledger, case = load_ledger(repo, principal, case_id)
    prior_turns = repo.turns(principal, case_id)
    before = {f.id for f in ledger.all()}
    eng = InterviewEngine(ledger, case.get("lang") or "en",
                          turns=prior_turns)
    # The selector is deterministic given ledger+turns: rebuilding the
    # engine and calling next_question() reproduces the exact pending
    # question the merchant was shown.
    _restore_pending_confirm(eng, prior_turns)
    q = eng.next_question()
    if q is None:
        return {"status": "done", "done_reason": eng.done_reason}
    res = eng.answer(text)
    new_facts = [f for f in eng.ledger.all() if f.id not in before]
    repo.save_facts(principal, case_id, new_facts)
    _persist_engine_state(repo, principal, case_id, eng, len(prior_turns))
    repo.update_case(principal, case_id, status="in_progress")
    return {"status": res.get("status", "answered"),
            "fact_id": res.get("fact_id"),
            "note": res.get("note", ""),
            "clarified": res.get("clarified", False),
            "needs_confirm": res.get("status") == "confirm",
            "proposed": res.get("value") if res.get("status") == "confirm"
            else None,
            "done": eng.done_reason is not None,
            "done_reason": eng.done_reason,
            "next_question": res.get("next_question")}


def _require_ai_consent(repo: Repo, principal: Principal) -> None:
    if not repo.has_consent(principal.user_id, "ai_processing"):
        raise Forbidden(
            "AI processing consent is required before uploads or voice. "
            "Grant consent on the dashboard first.")


def _llm_ctx(repo: Repo, principal: Principal, case_id: str,
             cfg) -> Optional[ProcessingContext]:
    consent = repo.has_consent(principal.user_id, "ai_processing")
    return ProcessingContext(ai_processing_consent=consent,
                             provider_enabled=cfg.ai_provider_enabled,
                             user_id=principal.user_id, case_id=case_id)


def ingest_upload(repo: Repo, principal: Principal, case_id: str,
                  filename: str, data: bytes, declared_mime: str,
                  cfg, filestore, kind_hint: str = "auto"
                  ) -> dict:
    """Validate, store and process one upload for an owned pilot case.

    - ai_processing consent + daily upload quota enforced first.
    - kind_hint 'statement' forces the transaction-statement path (CSV);
      'document' forces bill_reader; 'auto' picks by extension.
    """
    # ownership first: foreign/invisible case ids get NotFound before any
    # consent or quota state can be observed
    case = repo.get_case(principal, case_id)
    if principal.role_family != "merchant" \
            or case["owner_user_id"] != principal.user_id:
        raise NotFound("Case")
    _require_ai_consent(repo, principal)
    if not repo.consume_quota(principal, "upload", cfg.upload_daily_quota):
        raise Forbidden("Daily upload quota reached. Try again tomorrow.")
    ext, mime = validate_upload(filename, data, declared_mime,
                                cfg.max_upload_bytes)
    sha = sha256_of(data)
    existing = repo.find_document_by_sha(principal, case_id, sha)
    if existing:
        return {"status": "duplicate", "document": existing,
                "facts_added": 0}

    kind = kind_hint
    if kind == "auto":
        kind = "statement" if ext == ".csv" else "document"

    storage_key = filestore.put(data, ext)
    ledger, _case = load_ledger(repo, principal, case_id)
    before = {f.id for f in ledger.all()}
    extraction: dict = {}
    new_facts: list[Fact] = []

    if kind == "statement":
        if ext != ".csv":
            filestore.delete(storage_key)
            raise FileStoreError("Transaction statements must be CSV uploads.")
        try:
            provider = UploadedStatementProvider.from_csv(
                data.decode("utf-8-sig", "replace"),
                source_ref=f"case:{case_id}")
        except Exception as exc:
            filestore.delete(storage_key)
            raise FileStoreError(f"Could not parse statement CSV: {exc}")
        provider.load(ledger)
        extraction = {"kind": "statement",
                      "rows": len(provider.rows),
                      "credits": sum(1 for r in provider.rows
                                     if r.direction == "credit"),
                      "span_days": (provider.rows[-1].day
                                    - provider.rows[0].day).days + 1
                      if provider.rows else 0}
        # merchant confirmation of totals is recorded as a turn marker
        repo.add_turn(principal, case_id, {
            "seq": 10_000 + len(repo.turns(principal, case_id)),
            "slot": "statement_upload",
            "question": "Statement totals",
            "answer_text": f"{extraction['credits']} credit rows, "
                           f"{extraction['rows']} total rows",
            "status": "answered",
            "fact_id": None,
            "note": "merchant_confirmation=pending"})
    else:
        # image document via bill_reader (jpg/png only)
        if mime not in {"image/jpeg", "image/png"}:
            filestore.delete(storage_key)
            raise FileStoreError(
                "Document uploads support JPG/PNG images and CSV statements.")
        ctx = _llm_ctx(repo, principal, case_id, cfg)
        try:
            out = read_document(data, mime, case.get("merchant_id")
                                or principal.user_id,
                                known_documents=repo.document_extractions(
                                    principal, case_id),
                                ctx=ctx)
        except Exception as exc:
            filestore.delete(storage_key)
            raise
        extraction = {k: v for k, v in out.items() if k != "facts"}
        ingest_document(out, ledger)

    new_facts = [f for f in ledger.all() if f.id not in before]
    repo.save_facts(principal, case_id, new_facts)
    doc = repo.add_document(
        principal, case_id, storage_key=storage_key, sha256=sha,
        size=len(data), detected_mime=mime,
        filename_meta=filename[:200], kind=kind, extraction=extraction)
    repo.update_case(principal, case_id, status="in_progress")
    return {"status": "ok", "document": doc, "facts_added": len(new_facts),
            "extraction": extraction}


def build_case_memo(repo: Repo, principal: Principal, case_id: str,
                    version: str = "latest",
                    show_financing_range: bool = False) -> dict:
    """Assemble the memo. Merchants never see the indicative range unless
    the caller explicitly passes show_financing_range=True (config flag,
    default off)."""
    ledger, case = load_ledger(repo, principal, case_id)
    docs = repo.document_extractions(principal, case_id)
    memo = build_memo(ledger, _merchant_dict(repo, case), documents=docs,
                      version=version)
    if principal.role_family == "merchant" and not show_financing_range:
        cap = memo.get("repayment_capacity") or {}
        memo["repayment_capacity"] = {
            "status": cap.get("status"),
            "note": ("Indicative financing range is shown to lenders only "
                     "in this pilot.")}
    return memo


def save_memo_version(repo: Repo, principal: Principal, case_id: str,
                      version: str,
                      show_financing_range: bool = False) -> dict:
    memo = build_case_memo(repo, principal, case_id, version=version,
                           show_financing_range=show_financing_range)
    row = repo.save_memo(principal, case_id, version, memo)
    return {"memo_id": row["memo_id"], "version": version}
