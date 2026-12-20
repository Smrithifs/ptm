"""SQLite persistence for cases, turns, facts, documents, memo versions,
lender notes/decisions, and an append-only audit log.

This is a prototype store: it makes cases saveable, restorable and replayable
so a "before" and "after" memo can be compared. It is NOT production-hardened
security — no encryption, no access control.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from ai.evidence import EvidenceLedger, Fact

SCHEMA = """
CREATE TABLE IF NOT EXISTS offers (
    id INTEGER PRIMARY KEY AUTOINCREMENT, merchant_id TEXT NOT NULL, lender TEXT NOT NULL,
    amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'open', ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contacts (merchant_id TEXT PRIMARY KEY, phone TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profiles (
    identity TEXT PRIMARY KEY, merchant_id TEXT NOT NULL, owner TEXT, business TEXT,
    shop_type TEXT, city TEXT, language TEXT, aadhaar_last4 TEXT, sample_upi INTEGER
);
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    merchant_id TEXT NOT NULL,
    lang TEXT DEFAULT 'en',
    status TEXT DEFAULT 'open',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    slot TEXT, question TEXT, answer_text TEXT,
    status TEXT, fact_id TEXT, note TEXT,
    ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
    case_id TEXT NOT NULL,
    fact_id TEXT NOT NULL,
    fact_json TEXT NOT NULL,
    ts TEXT NOT NULL,
    PRIMARY KEY (case_id, fact_id)
);
CREATE TABLE IF NOT EXISTS documents (
    case_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    document_type TEXT, status TEXT, fingerprint TEXT,
    extraction_json TEXT, ts TEXT NOT NULL,
    PRIMARY KEY (case_id, document_id)
);
CREATE TABLE IF NOT EXISTS memo_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    version TEXT NOT NULL,
    memo_json TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lender_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    note TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    note TEXT DEFAULT '',
    ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    action TEXT NOT NULL,
    detail_json TEXT DEFAULT '{}',
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_turns_case ON turns(case_id);
CREATE INDEX IF NOT EXISTS idx_facts_case ON facts(case_id);
CREATE INDEX IF NOT EXISTS idx_audit_case ON audit_log(case_id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CaseStore:
    def __init__(self, path: str | Path = "bolo_credit.db"):
        self.path = str(path)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "CaseStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------ audit

    def _audit(self, case_id: str, action: str, detail: Optional[dict] = None) -> None:
        self._conn.execute(
            "INSERT INTO audit_log(case_id, action, detail_json, ts) VALUES (?,?,?,?)",
            (case_id, action, json.dumps(detail or {}, ensure_ascii=False), _now()))
        self._conn.commit()

    def audit_entries(self, case_id: str) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM audit_log WHERE case_id=? ORDER BY id", (case_id,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ cases

    def save_profile(self, p: dict) -> None:
        """Demo-mode sign-up details. Only the last 4 Aadhaar digits are kept."""
        cols = ("identity", "merchant_id", "owner", "business", "shop_type", "city",
                "language", "aadhaar_last4", "sample_upi")
        self._conn.execute(
            f"INSERT OR REPLACE INTO profiles ({', '.join(cols)}) "
            f"VALUES ({', '.join('?' * len(cols))})", [p[c] for c in cols])
        self._conn.commit()

    def profiles(self) -> list[dict]:
        return [dict(r) for r in
                self._conn.execute("SELECT * FROM profiles ORDER BY rowid")]

    def offers(self, merchant_id: str) -> list[dict]:
        return [dict(r) for r in self._conn.execute(
            "SELECT * FROM offers WHERE merchant_id=? ORDER BY id", (merchant_id,))]

    def accepted_offer(self, merchant_id: str) -> Optional[dict]:
        return next((o for o in self.offers(merchant_id) if o["status"] == "accepted"), None)

    def add_offer(self, merchant_id: str, lender: str, amount: int) -> bool:
        if any(o["lender"] == lender and o["status"] == "open" for o in self.offers(merchant_id)):
            return False
        self._conn.execute("INSERT INTO offers(merchant_id, lender, amount, ts) VALUES (?,?,?,?)",
                           (merchant_id, lender, amount, _now()))
        self._conn.commit()
        return True

    def accept_offer(self, merchant_id: str, offer_id: int) -> None:
        """One offer is taken; every other open one closes in the same write."""
        if self.accepted_offer(merchant_id):
            return
        self._conn.execute(
            "UPDATE offers SET status = CASE WHEN id=? THEN 'accepted' ELSE 'closed' END "
            "WHERE merchant_id=? AND status='open' AND EXISTS "
            "(SELECT 1 FROM offers WHERE id=? AND merchant_id=? AND status='open')",
            (offer_id, merchant_id, offer_id, merchant_id))
        self._conn.commit()

    def phone(self, merchant_id: str) -> Optional[str]:
        row = self._conn.execute("SELECT phone FROM contacts WHERE merchant_id=?",
                                 (merchant_id,)).fetchone()
        return row["phone"] if row else None

    def set_phone(self, merchant_id: str, phone: str) -> None:
        self._conn.execute("INSERT OR REPLACE INTO contacts VALUES (?,?)", (merchant_id, phone))
        self._conn.commit()

    def create_case(self, merchant_id: str, lang: str = "en") -> str:
        case_id = f"case_{uuid.uuid4().hex[:10]}"
        now = _now()
        self._conn.execute(
            "INSERT INTO cases(case_id, merchant_id, lang, created_at, updated_at)"
            " VALUES (?,?,?,?,?)", (case_id, merchant_id, lang, now, now))
        self._conn.commit()
        self._audit(case_id, "case_created", {"merchant_id": merchant_id, "lang": lang})
        return case_id

    def get_case(self, case_id: str) -> Optional[dict]:
        row = self._conn.execute("SELECT * FROM cases WHERE case_id=?",
                                 (case_id,)).fetchone()
        return dict(row) if row else None

    def list_cases(self) -> list[dict]:
        return [dict(r) for r in self._conn.execute(
            "SELECT * FROM cases ORDER BY updated_at DESC").fetchall()]

    def set_case_status(self, case_id: str, status: str) -> None:
        self._conn.execute("UPDATE cases SET status=?, updated_at=? WHERE case_id=?",
                           (status, _now(), case_id))
        self._conn.commit()
        self._audit(case_id, "status_changed", {"status": status})

    # ------------------------------------------------------------ turns

    def _touch(self, case_id: str) -> None:
        self._conn.execute("UPDATE cases SET updated_at=? WHERE case_id=?",
                           (_now(), case_id))

    def add_turn(self, case_id: str, turn: dict) -> None:
        self._conn.execute(
            "INSERT INTO turns(case_id, seq, slot, question, answer_text, status,"
            " fact_id, note, ts) VALUES (?,?,?,?,?,?,?,?,?)",
            (case_id, turn.get("seq"), turn.get("slot"), turn.get("question"),
             turn.get("answer_text"), turn.get("status"), turn.get("fact_id"),
             turn.get("note"), _now()))
        self._touch(case_id)
        self._conn.commit()
        self._audit(case_id, "turn_added",
                    {"seq": turn.get("seq"), "slot": turn.get("slot"),
                     "status": turn.get("status")})

    def turns(self, case_id: str) -> list[dict]:
        return [dict(r) for r in self._conn.execute(
            "SELECT * FROM turns WHERE case_id=? ORDER BY seq", (case_id,)).fetchall()]

    # ------------------------------------------------------------ facts

    def save_facts(self, case_id: str, facts: list[Fact]) -> int:
        """Append facts not already stored (append-only; facts are immutable)."""
        added = 0
        for f in facts:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO facts(case_id, fact_id, fact_json, ts)"
                " VALUES (?,?,?,?)",
                (case_id, f.id, json.dumps(f.to_dict(), ensure_ascii=False), _now()))
            added += cur.rowcount
        if added:
            self._touch(case_id)
        self._conn.commit()
        if added:
            self._audit(case_id, "facts_added", {"count": added})
        return added

    def load_ledger(self, case_id: str, merchant_id: str) -> EvidenceLedger:
        rows = self._conn.execute(
            "SELECT fact_json FROM facts WHERE case_id=? ORDER BY rowid",
            (case_id,)).fetchall()
        ledger = EvidenceLedger(merchant_id)
        superseded = {}
        for r in rows:
            fact = Fact.from_dict(json.loads(r["fact_json"]))
            if fact.id in ledger._facts:
                continue
            ledger._facts[fact.id] = fact
            ledger._order.append(fact.id)
            if fact.supersedes:
                superseded[fact.supersedes] = fact.id
        ledger._superseded_by.update(superseded)
        return ledger

    # ------------------------------------------------------------ documents

    def save_document(self, case_id: str, doc: dict) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO documents(case_id, document_id, document_type,"
            " status, fingerprint, extraction_json, ts) VALUES (?,?,?,?,?,?,?)",
            (case_id, doc.get("document_id"), doc.get("document_type"),
             doc.get("status"), doc.get("fingerprint"),
             json.dumps({k: v for k, v in doc.items()
                         if k != "facts"}, ensure_ascii=False, default=str),
             _now()))
        self._touch(case_id)
        self._conn.commit()
        self._audit(case_id, "document_saved",
                    {"document_id": doc.get("document_id"),
                     "type": doc.get("document_type"), "status": doc.get("status")})

    def documents(self, case_id: str) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM documents WHERE case_id=? ORDER BY ts", (case_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["extraction"] = json.loads(d.pop("extraction_json") or "{}")
            out.append(d)
        return out

    # ------------------------------------------------------------ memos

    def save_memo(self, case_id: str, version: str, memo: dict) -> None:
        self._conn.execute(
            "INSERT INTO memo_versions(case_id, version, memo_json, ts) VALUES (?,?,?,?)",
            (case_id, version, json.dumps(memo, ensure_ascii=False, default=str),
             _now()))
        self._conn.commit()
        self._audit(case_id, "memo_saved", {"version": version})

    def memos(self, case_id: str) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM memo_versions WHERE case_id=? ORDER BY id",
            (case_id,)).fetchall()
        return [{"version": r["version"], "ts": r["ts"],
                 "memo": json.loads(r["memo_json"])} for r in rows]

    # ------------------------------------------------------------ lender

    def add_lender_note(self, case_id: str, note: str) -> None:
        self._conn.execute(
            "INSERT INTO lender_notes(case_id, note, ts) VALUES (?,?,?)",
            (case_id, note, _now()))
        self._conn.commit()
        self._audit(case_id, "lender_note", {"note": note[:200]})

    def lender_notes(self, case_id: str) -> list[dict]:
        return [dict(r) for r in self._conn.execute(
            "SELECT * FROM lender_notes WHERE case_id=? ORDER BY id",
            (case_id,)).fetchall()]

    def record_decision(self, case_id: str, decision: str, note: str = "") -> None:
        self._conn.execute(
            "INSERT INTO decisions(case_id, decision, note, ts) VALUES (?,?,?,?)",
            (case_id, decision, note, _now()))
        self._conn.commit()
        self.set_case_status(case_id, "decided")
        self._audit(case_id, "decision_recorded", {"decision": decision})

    def decisions(self, case_id: str) -> list[dict]:
        return [dict(r) for r in self._conn.execute(
            "SELECT * FROM decisions WHERE case_id=? ORDER BY id",
            (case_id,)).fetchall()]
