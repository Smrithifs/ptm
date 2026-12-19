"""Adaptive interview engine: deterministic state machine + slot extraction.

The selector is pure rules — an LLM never chooses which question is asked.
Question text comes from static templates (en/hi/kn); an LLM may optionally
rephrase but the asked field is validated to be unchanged. Answers are parsed
deterministically (numbers, lakh/thousand units, "don't know" phrases); an
optional LLM extractor can be plugged in per slot but output is validated
before it becomes a merchant_declared ledger fact.

Voice input is record-and-transcribe, NOT a real-time conversation: audio is
recorded, transcribed, and the transcript is surfaced for the merchant to
confirm before it is used as an answer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ai.evidence import EvidenceLedger, Fact, Period
from ai.llm import LLMError, complete
from ai.reconciliation import ReconReport, run_reconciliation

LANG_NAMES = {"en": "English", "hi": "Hindi", "kn": "Kannada"}
MAX_QUESTIONS_DEFAULT = 24   # 14 slots + follow-ups + one clarify re-ask each
MAX_EXTRACT_FAILURES = 2


# ------------------------------------------------------------------ slots

@dataclass(frozen=True)
class Slot:
    slot_id: str
    ledger_fields: tuple[str, ...]     # primary field first
    kind: str                          # money | days | text
    questions: dict[str, str]          # lang -> template
    optional: bool = True


# NOTE on translations: hi/kn strings are first-draft and need native-speaker
# review before any real use (see README). Where a kn template is still English
# text it is an explicit placeholder, not a translation.
SLOTS: list[Slot] = [
    Slot("monthly_sales", ("monthly_sales_inr",), "money", {
        "en": "What are your total sales in a typical month (in rupees)?",
        "hi": "एक सामान्य महीने में आपकी कुल बिक्री कितनी होती है (रुपयों में)?",
        "kn": "ಒಂದು ಸಾಮಾನ್ಯ ತಿಂಗಳಿನಲ್ಲಿ ನಿಮ್ಮ ಒಟ್ಟು ಮಾರಾಟ ಎಷ್ಟು (ರೂಗಳಲ್ಲಿ)?",
    }, False),
    Slot("cash_sales", ("cash_sales_inr",), "money", {
        "en": "How much of that is cash sales (notes/coins, not UPI)?",
        "hi": "उसमें से कितनी नकद बिक्री है (नोट/सिक्के, UPI नहीं)?",
        "kn": "ಅದರಲ್ಲಿ ಎಷ್ಟು ನಗದು ಮಾರಾಟ (ನೋಟು/ನಾಣ್ಯ, UPI ಅಲ್ಲ)?",
    }, False),
    Slot("other_digital", ("other_digital_sales_inr",), "money", {
        "en": "Any sales on other apps like Paytm, PhonePe or card? How much per month?",
        "hi": "Paytm, PhonePe या कार्ड जैसी अन्य ऐप्स पर कितनी बिक्री? महीने में कितनी?",
        "kn": "Any sales on other apps like Paytm, PhonePe or card? How much per month?",  # TODO-kn: English placeholder pending native review
    }),
    Slot("inventory_purchases", ("inventory_purchase_inr",), "money", {
        "en": "How much do you spend on stock/inventory purchases in a typical month?",
        "hi": "एक सामान्य महीने में आप स्टॉक/माल की खरीद पर कितना खर्च करते हैं?",
        "kn": "ಒಂದು ಸಾಮಾನ್ಯ ತಿಂಗಳಿನಲ್ಲಿ ಸರಕು/ಸ್ಟಾಕ್ ಖರೀದಿಗೆ ಎಷ್ಟು ಖರ್ಚು?",
    }, False),
    Slot("supplier_credit_days", ("supplier_credit_days",), "days", {
        "en": "Do suppliers give you credit? For how many days? (Say 'no' if not)",
        "hi": "क्या सप्लायर आपको उधार (क्रेडिट) देते हैं? कितने दिन का? ('नहीं' कहें यदि नहीं)",
        "kn": "Do suppliers give you credit? For how many days? (Say 'no' if not)",  # TODO-kn: English placeholder pending native review
    }),
    Slot("supplier_dues", ("supplier_dues_inr", "supplier_credit_outstanding_inr"), "money", {
        "en": "How much do you currently owe your suppliers in total?",
        "hi": "आप अभी अपने सप्लायर को कुल कितना बकाया है?",
        "kn": "ನೀವು ಪ್ರಸ್ತುತ ಪೂರೈಕೆದಾರರಿಗೆ ಒಟ್ಟು ಎಷ್ಟು ಬಾಕಿ",
    }),
    Slot("rent", ("rent_inr",), "money", {
        "en": "What is your monthly rent or shop license fee?",
        "hi": "आपका मासिक किराया या दुकान का लाइसेंस शुल्क कितना है?",
        "kn": "ನಿಮ್ಮ ಮಾಸಿಕ ಬಾಡಿಗೆ ಎಷ್ಟು?",
    }, False),
    Slot("wages", ("wages_inr",), "money", {
        "en": "Monthly wages/salary you pay to staff?",
        "hi": "कर्मचारियों को दिया जाने वाला मासिक वेतन कितना है?",
        "kn": "Monthly wages/salary you pay to staff?",  # TODO-kn: English placeholder pending native review
    }, False),
    Slot("utilities", ("utilities_inr",), "money", {
        "en": "Monthly electricity, water and phone/internet bills roughly?",
        "hi": "बिजली, पानी और फोन/इंटरनेट के मासिक बिल लगभग कितने?",
        "kn": "Monthly electricity, water and phone/internet bills roughly?",  # TODO-kn: English placeholder pending native review
    }, False),
    Slot("receivables", ("receivables_inr",), "money", {
        "en": "How much do customers currently owe you (udhaar/credit you gave)?",
        "hi": "ग्राहक आप पर कुल कितना उधार है?",
        "kn": "How much do customers currently owe you (udhaar/credit you gave)?",  # TODO-kn: English placeholder pending native review
    }),
    Slot("existing_debt", ("existing_debt_inr",), "money", {
        "en": "Any other loans or borrowings you are repaying? Total outstanding amount?",
        "hi": "क्या आप कोई और लोन चुका रहे हैं? कुल बाकी राशि कितनी है?",
        "kn": "You have other loans? Total outstanding amount?",  # TODO-kn: pending native review
    }),
    Slot("monthly_instalment", ("monthly_debt_service_inr",), "money", {
        "en": "What is the total monthly instalment (EMI) you pay on all loans?",
        "hi": "आप सभी लोन की कुल मासिक किस्त (EMI) कितनी है?",
        "kn": "ನಿಮ್ಮ ಎಲ್ಲಾ ಸಾಲಗಳ ಮಾಸಿಕ ಕಂತು (EMI) ಎಷ್ಟು?",
    }),
    Slot("loan_purpose", ("loan_purpose",), "text", {
        "en": "What is this loan for? (e.g. restock, expand, equipment)",
        "hi": "यह लोन किस काम के लिए है? (जैसे माल भरना, विस्तार, उपकरण)",
        "kn": "What is this loan for? (e.g. restock, expand, equipment)",  # TODO-kn: English placeholder pending native review
    }),
    Slot("requested_amount", ("requested_amount_inr",), "money", {
        "en": "How much money do you want to borrow, in rupees?",
        "hi": "आपको कितनी रकम (रुपयों में) चाहिए?",
        "kn": "How much money do you want to borrow, in rupees?",  # TODO-kn: English placeholder pending native review
    }),
]


SLOT_BY_ID = {s.slot_id: s for s in SLOTS}

# Which slot a follow-up discrepancy points at.
FOLLOWUP_MAP = {
    "unexplained_sales_gap": "cash_sales",
    "declared_below_observed": "monthly_sales",
    "stock_spend_vs_invoice": "inventory_purchases",
    "unexplained_supplier_dues": "supplier_dues",
    "dues_contradicted_by_documents": "supplier_dues",
}

FIELD_TO_SLOT = {f: s.slot_id for s in SLOTS for f in s.ledger_fields}
FIELD_TO_SLOT.update({
    "monthly_stock_cost_inr": "inventory_purchases",
    "supplier_credit_outstanding_inr": "supplier_dues",
    "monthly_debt_service_inr": "monthly_instalment",
})

# Phrases that mean "I don't know / not sure" — valid answers, recorded once.
DONKEY_PHRASES = {
    "en": {"don't know", "dont know", "do not know", "not sure", "no idea",
           "can't say", "cannot say", "don't remember", "not sure"},
    "hi": {"pata nahi", "nahi pata", "pata nahin", "sure nahi", "nahin pata",
           "en jaanna nahin"},
    "kn": {"gottilla", "tiledilla", "telli", "saarilla", "ella"},
}
NO_CREDIT_PHRASES = {
    "en": {"no", "no credit", "none", "nahi", "nahin"},
    "hi": {"nahi", "nahin", "no", "nahi dete"},
    "kn": {"illa", "barle", "illa baruttare"},
}

NUM_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)")
WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
            "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
            "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
            "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
            "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
UNIT_WORDS = {
    "lakh": 100_000, "lakhs": 100_000, "lac": 100_000,
    "thousand": 1_000, "thousands": 1_000, "hazaar": 1_000, "hazars": 1_000,
    "saavira": 100_000, "k": 1_000,
}


def _words_to_number(text: str) -> Optional[float]:
    """Parse spoken-style amounts like 'one lakh fifty thousand' or
    'twenty five thousand'. Returns None when no number words are found."""
    tokens = re.findall(r"[a-z]+", text.lower())
    total, current, seen = 0, 0, False
    for w in tokens:
        if w in WORD_NUM:
            current += WORD_NUM[w]
            seen = True
        elif w == "hundred":
            current = (current or 1) * 100
            seen = True
        elif w in ("thousand", "hazaar", "hazars"):
            total += (current or 1) * 1_000
            current, seen = 0, True
        elif w in ("lakh", "lakhs", "lac", "saavira"):
            total += (current or 1) * 100_000
            current, seen = 0, True
    if not seen:
        return None
    return float(total + current)


# ------------------------------------------------------------ extraction

def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def is_dont_know(text: str, lang: str) -> bool:
    t = _normalize_text(text)
    phrases = DONKEY_PHRASES.get(lang, set()) | DONKEY_PHRASES["en"]
    return any(p in t for p in phrases)


def _parse_number(text: str) -> Optional[float]:
    cleaned = text.replace("₹", "").replace("rs", "").replace("rupees", "")
    m = NUM_RE.search(cleaned)
    if m:
        try:
            return float(m.group(1).replace(",", ""))
        except ValueError:
            pass
    return _words_to_number(cleaned)


def parse_slot_value(slot: Slot, text: str, lang: str = "en") -> dict[str, Any]:
    """Deterministic answer -> value. Returns {status, value, note}.
    status: ok | declined | no_credit | unparseable."""
    t = _normalize_text(text)
    if is_dont_know(text, lang):
        return {"status": "declined", "value": None, "note": "merchant said 'don't know'"}
    if slot.slot_id == "supplier_credit_days" and t in NO_CREDIT_PHRASES.get(lang, set()):
        return {"status": "ok", "value": 0, "note": "merchant said no supplier credit"}
    if slot.kind == "text":
        cleaned = text.strip()
        return {"status": "ok", "value": cleaned[:200] if cleaned else None,
                "note": "free text"}
    num = _parse_number(text)
    if num is None:
        return {"status": "unparseable", "value": None,
                "note": "no number found in answer"}
    if slot.kind == "days":
        value = int(round(num))
        if value < 0 or value > 365:
            return {"status": "unparseable", "value": None,
                    "note": "days out of sane range"}
        return {"status": "ok", "value": value, "note": "parsed days"}
    # money: apply lakh/thousand unit words only to digit answers —
    # word-parsed amounts already include their units.
    multiplier = 1
    if NUM_RE.search(text):
        for word, mult in UNIT_WORDS.items():
            if re.search(rf"\b{word}\b", t):
                multiplier = mult
                break
    value = int(round(num * multiplier))
    if value < 0:
        return {"status": "unparseable", "value": None, "note": "negative amount"}
    return {"status": "ok", "value": value, "note": f"parsed ₹{value:,}"}


def transcribe(audio_bytes: bytes, lang: str) -> str:
    """Record-and-transcribe: returns transcript text for the merchant to
    confirm. This is NOT a real-time voice conversation."""
    prompt = (f"Transcribe this audio. The speaker is talking in {LANG_NAMES[lang]}. "
              "Return only the transcript text, with no commentary.")
    return complete(prompt, audio=audio_bytes, json_output=False,
                    task="transcribe").strip()


# ------------------------------------------------------------- engine

@dataclass
class Question:
    slot_id: str
    text: str
    seq: int
    reason: str = ""
    clarify: bool = False        # re-ask of an answered slot for clarification
    discrepancy: Optional[Any] = None


# Generic clarification wording (en/hi/kn). {evidence} and {declared} are
# filled with formatted rupee figures by the engine.
CLARIFY_TEMPLATES = {
    "en": ("Our records show {evidence}, but you told us {declared}. "
           "Which figure is correct?"),
    "hi": ("हमारे रिकॉर्ड में {evidence} दिखता है, लेकिन आपने {declared} बताया। "
           "कौन सा आंकड़ा सही है?"),
    "kn": ("ನಮ್ಮ ದಾಖಲೆಗಳಲ್ಲಿ {evidence} ತೋರಿಸುತ್ತದೆ, ಆದರೆ ನೀವು {declared} "
           "ಹೇಳಿದ್ದೀರಿ. ಯಾವ ಸಂಖ್ಯೆ ಸರಿಯಾಗಿದೆ?"),
}


class InterviewEngine:
    """Deterministic interview state machine over an EvidenceLedger.

    Answered/declined state is DERIVED from the ledger facts and persisted
    turns — a restored engine never re-asks what the ledger already knows.
    A follow-up discrepancy may re-ask an already-answered slot exactly once,
    with clarification wording, and the new answer supersedes the old fact.
    """

    def __init__(self, ledger: EvidenceLedger, lang: str = "en",
                 max_questions: int = MAX_QUESTIONS_DEFAULT,
                 rephrase_fn: Optional[Callable[[str, str, str], str]] = None,
                 turns: Optional[list[dict]] = None):
        if lang not in LANG_NAMES:
            raise ValueError(f"Unsupported language: {lang}")
        self.ledger = ledger
        self.lang = lang
        self.max_questions = max_questions
        self.rephrase_fn = rephrase_fn
        self.answered: dict[str, str] = {}       # slot_id -> fact_id | "declined"
        self.declined: set[str] = set()
        self.extract_failures: dict[str, int] = {}
        self.history: list[dict] = []
        self.report: Optional[ReconReport] = None
        self._current: Optional[Question] = None
        self._asked_slots: list[str] = []
        self._clarify_asked: set[str] = set()    # slots already re-asked once
        self.done_reason: Optional[str] = None
        self.handoff_notes: list[str] = []
        self._derive_state(turns or [])

    # -- state derivation ----------------------------------------------

    def _derive_state(self, turns: list[dict]) -> None:
        """Rebuild answered/declined/failure state from ledger facts first,
        then overlay persisted turns (which carry declined/failed outcomes
        that leave no fact behind)."""
        # 1. ledger facts answer slots directly — covers facts added by any
        #    path (interview, restore, manual entry).
        for slot in SLOTS:
            for fname in slot.ledger_fields:
                f = self.ledger.latest(fname)
                if f is not None:
                    self.answered[slot.slot_id] = f.id
                    break
        # 2. persisted turns restore declined slots, failures and history.
        for t in sorted(turns, key=lambda x: x.get("seq") or 0):
            sid = t.get("slot")
            if not sid:
                continue
            status = t.get("status")
            if status == "answered" and t.get("fact_id"):
                self.answered[sid] = t["fact_id"]
            elif status == "declined":
                self.declined.add(sid)
                self.answered[sid] = "declined"
            elif status == "extract_failed":
                self.extract_failures[sid] = \
                    self.extract_failures.get(sid, 0) + 1
            elif status == "handoff":
                self.declined.add(sid)
                self.extract_failures[sid] = \
                    self.extract_failures.get(sid, 0) + 1
                self.handoff_notes.append(
                    t.get("note") or f"Slot '{sid}' handed off to a human.")
            if status == "clarify":
                self._clarify_asked.add(sid)
            self._asked_slots.append(sid)
            self.history.append({
                "seq": t.get("seq"), "slot": sid,
                "question": t.get("question", ""),
                "answer_text": t.get("answer_text", ""),
                "status": status or "restored",
                "note": t.get("note", ""),
                "fact_id": t.get("fact_id"),
                "reason": t.get("reason") or "restored",
            })

    # -- selection -----------------------------------------------------

    def _ensure_report(self) -> ReconReport:
        if self.report is None:
            self.report = run_reconciliation(self.ledger)
        return self.report

    def _sales_gap_discrepancy(self) -> bool:
        """True when declared sales diverge from observed UPI beyond
        tolerance — the only situation where asking about cash sales helps."""
        rep = self._ensure_report()
        return any(d.type in ("unexplained_sales_gap", "declared_below_observed")
                   for d in rep.data_inconsistencies)

    def _open_followups(self) -> list[tuple[str, Any]]:
        rep = self._ensure_report()
        out: list[tuple[str, Any]] = []
        seen: set[str] = set()
        for d in rep.data_inconsistencies:
            if not d.needs_followup:
                continue
            sid = FOLLOWUP_MAP.get(d.type)
            if not sid or sid in seen or sid in self.declined \
                    or sid in self._clarify_asked:
                continue
            # an answered slot may be re-asked ONCE for clarification;
            # an unanswered slot only if never asked
            if sid not in self.answered and sid in self._asked_slots:
                continue
            seen.add(sid)
            out.append((sid, d))
        return out

    def _missing_slots(self) -> list[str]:
        """Unanswered slots: non-optional (capacity-blocking) first, then the
        rest, each tier in fixed slot order."""
        missing = []
        for slot in SLOTS:
            sid = slot.slot_id
            if sid in self.answered or sid in self.declined:
                continue
            if any(self.ledger.latest(f) for f in slot.ledger_fields):
                continue
            # cash_sales is pointless when declared sales already match the
            # observed UPI window within tolerance — nothing to explain.
            if sid == "cash_sales" and not self._sales_gap_discrepancy() \
                    and self.ledger.latest("monthly_sales_inr") is not None:
                continue
            missing.append((slot.optional, sid))
        missing.sort(key=lambda t: (t[0], [s.slot_id for s in SLOTS].index(t[1])))
        return [sid for _, sid in missing]

    def _clarify_text(self, slot: Slot, d: Any) -> str:
        def inr(v):
            return f"₹{int(v):,}" if isinstance(v, (int, float)) else str(v)
        declared_f = next((self.ledger.latest(fn)
                           for fn in slot.ledger_fields
                           if self.ledger.latest(fn)), None)
        declared_v = declared_f.value if declared_f else "?"
        comp = getattr(d, "compared", {}) or {}
        # pick the most informative evidence figure available
        ev = (comp.get("upi_30d_monthly_inr") or comp.get("observed_range_inr")
              or comp.get("invoice_outstanding_total_inr")
              or comp.get("document_outstanding_inr"))
        if isinstance(ev, list):
            ev = f"₹{ev[0]:,}–₹{ev[1]:,}"
        elif isinstance(ev, (int, float)):
            ev = inr(ev)
        else:
            ev = "the documents"
        return CLARIFY_TEMPLATES[self.lang].format(
            evidence=ev, declared=inr(declared_v) if isinstance(
                declared_v, (int, float)) else str(declared_v))

    def next_question(self) -> Optional[Question]:
        if self.done_reason:
            return None
        if self._current is not None:
            return self._current
        asked = len(self._asked_slots)
        if asked >= self.max_questions:
            self.done_reason = "question_cap"
            return None
        followups = self._open_followups()
        missing = self._missing_slots()
        if followups:
            sid, disc = followups[0]
            slot = SLOT_BY_ID[sid]
            already = sid in self.answered
            if already:
                # one-time clarification re-ask with new wording
                self._clarify_asked.add(sid)
                text = self._clarify_text(slot, disc)
                self._current = Question(slot_id=sid, text=text,
                                         seq=asked + 1, reason="clarify",
                                         clarify=True, discrepancy=disc)
                return self._current
            text = slot.questions[self.lang]
            if self.rephrase_fn is not None:
                try:
                    text = self.rephrase_fn(slot.ledger_fields[0], self.lang, text)
                except Exception:
                    pass
            self._current = Question(slot_id=sid, text=text,
                                     seq=asked + 1, reason="followup",
                                     discrepancy=disc)
            return self._current
        if not missing:
            self.done_reason = "complete"
            return None
        sid = missing[0]
        slot = SLOT_BY_ID[sid]
        text = slot.questions[self.lang]
        if self.rephrase_fn is not None:
            try:
                text = self.rephrase_fn(slot.ledger_fields[0], self.lang, text)
            except Exception:
                pass
        self._current = Question(slot_id=sid, text=text,
                                 seq=asked + 1, reason="missing_slot")
        return self._current

    # -- answering -----------------------------------------------------

    def answer(self, text: str) -> dict[str, Any]:
        """Answer the current question. Returns what happened + next question."""
        if self._current is None:
            q = self.next_question()
            if q is None:
                return {"status": "done", "reason": self.done_reason}
        q = self._current
        slot = SLOT_BY_ID[q.slot_id]
        parsed = parse_slot_value(slot, text, self.lang)
        result: dict[str, Any] = {"slot": q.slot_id, "seq": q.seq,
                                  "parse": parsed["status"]}

        if parsed["status"] == "declined":
            if q.clarify:
                # declining a clarification keeps the original answer
                self._record(q, text, "declined", parsed["note"])
                result.update(status="declined", note=parsed["note"])
            else:
                self.declined.add(q.slot_id)
                self.answered[q.slot_id] = "declined"
                self._record(q, text, "declined", parsed["note"])
                result.update(status="declined", note=parsed["note"])
        elif parsed["status"] == "ok" and parsed["value"] is not None:
            if q.clarify:
                # clarification re-ask: the new answer supersedes the old fact
                old_id = self.answered.get(q.slot_id)
                fact = self._to_fact(slot, parsed["value"], parsed["note"])
                if fact is not None and old_id and old_id != "declined":
                    try:
                        fact = self.ledger.supersede(
                            old_id, value=parsed["value"],
                            explanation=parsed["note"])
                    except Exception:
                        pass  # fall back to a plain new fact
                if fact is None:
                    self._register_failure(q, result, "value failed fact validation")
                else:
                    if fact.id not in {f.id for f in self.ledger.all()}:
                        self.ledger.add(fact)
                    self.answered[q.slot_id] = fact.id
                    self._record(q, text, "answered", parsed["note"], fact.id)
                    result.update(status="answered", fact_id=fact.id,
                                  value=parsed["value"], clarified=True)
            else:
                fact = self._to_fact(slot, parsed["value"], parsed["note"])
                if fact is None:
                    self._register_failure(q, result, "value failed fact validation")
                else:
                    self.ledger.add(fact)
                    self.answered[q.slot_id] = fact.id
                    self._record(q, text, "answered", parsed["note"], fact.id)
                    result.update(status="answered", fact_id=fact.id,
                                  value=parsed["value"])
        else:
            self._register_failure(q, result, parsed["note"])

        # reconciliation re-runs after every accepted answer
        self.report = run_reconciliation(self.ledger)
        self._asked_slots.append(q.slot_id)
        self._current = None
        nxt = self.next_question()
        result["next_question"] = (None if nxt is None else
                                   {"slot": nxt.slot_id, "text": nxt.text,
                                    "seq": nxt.seq, "reason": nxt.reason})
        result["done_reason"] = self.done_reason
        return result

    def _to_fact(self, slot: Slot, value: Any, note: str) -> Optional[Fact]:
        field_name = slot.ledger_fields[0]
        try:
            return Fact(
                merchant_id=self.ledger.merchant_id, field=field_name, value=value,
                currency="INR" if slot.kind == "money" else "",
                period=Period.unknown_period(),
                source_type="interview", source_ref=f"interview:{self.lang}",
                extraction_method="merchant_said",
                verification_status="merchant_declared",
                explanation=note)
        except Exception:
            return None

    def _record(self, q: Question, text: str, status: str, note: str,
                fact_id: Optional[str] = None) -> None:
        self.history.append({
            "seq": q.seq, "slot": q.slot_id, "question": q.text,
            "answer_text": text[:500], "status": status, "note": note,
            "fact_id": fact_id, "reason": q.reason,
        })

    def _register_failure(self, q: Question, result: dict, note: str) -> None:
        n = self.extract_failures.get(q.slot_id, 0) + 1
        self.extract_failures[q.slot_id] = n
        self._record(q, "", "extract_failed", note)
        if n >= MAX_EXTRACT_FAILURES:
            self.declined.add(q.slot_id)
            self.handoff_notes.append(
                f"Slot '{q.slot_id}' failed extraction {n} times; handing off to a "
                f"human follow-up instead of re-asking.")
            result["status"] = "handoff"
            result["note"] = note
        else:
            result["status"] = "extract_failed"
            result["note"] = note
        # NOTE: _asked_slots is appended by answer() for every outcome.
        self._current = None
        self.report = run_reconciliation(self.ledger)
        nxt = self.next_question()
        result["next_question"] = (None if nxt is None else
                                   {"slot": nxt.slot_id, "text": nxt.text,
                                    "seq": nxt.seq, "reason": nxt.reason})
        result["done_reason"] = self.done_reason

    # -- introspection -------------------------------------------------

    def state_dict(self) -> dict:
        return {
            "merchant_id": self.ledger.merchant_id, "lang": self.lang,
            "answered": dict(self.answered), "declined": sorted(self.declined),
            "history": list(self.history),
            "extract_failures": dict(self.extract_failures),
            "handoff_notes": list(self.handoff_notes),
            "done_reason": self.done_reason,
            "questions_asked": len(self._asked_slots),
        }
