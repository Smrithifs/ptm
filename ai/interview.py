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
# review before any real use (see README + docs/KANNADA_TODO.md).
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
        "kn": "Paytm, PhonePe ಅಥವಾ ಕಾರ್ಡ್‌ನಂತಹ ಇತರ ಆ್ಯಪ್‌ಗಳಲ್ಲಿ ನಿಮಗೆ ಮಾರಾಟಗಳಿವೆಯೇ? ತಿಂಗಳಿಗೆ ಎಷ್ಟು?",
    }),
    Slot("inventory_purchases", ("inventory_purchase_inr",), "money", {
        "en": "How much do you spend on stock/inventory purchases in a typical month?",
        "hi": "एक सामान्य महीने में आप स्टॉक/माल की खरीद पर कितना खर्च करते हैं?",
        "kn": "ಒಂದು ಸಾಮಾನ್ಯ ತಿಂಗಳಿನಲ್ಲಿ ಸರಕು/ಸ್ಟಾಕ್ ಖರೀದಿಗೆ ಎಷ್ಟು ಖರ್ಚು?",
    }, False),
    Slot("supplier_credit_days", ("supplier_credit_days",), "days", {
        "en": "Do suppliers give you credit? For how many days? (Say 'no' if not)",
        "hi": "क्या सप्लायर आपको उधार (क्रेडिट) देते हैं? कितने दिन का? ('नहीं' कहें यदि नहीं)",
        "kn": "ಸರಬರಾಜುದಾರರು ನಿಮಗೆ ಸಾಲ (ಕ್ರೆಡಿಟ್) ನೀಡುತ್ತಾರೆಯೇ? ಎಷ್ಟು ದಿನಗಳವರೆಗೆ? ('ಇಲ್ಲ' ಎಂದು ಹೇಳಿ.)",
    }),
    Slot("supplier_dues", ("supplier_dues_inr", "supplier_credit_outstanding_inr"), "money", {
        "en": "How much do you currently owe your suppliers in total?",
        # hi rewritten so direction is unambiguous: the MERCHANT owes the
        # suppliers (not the other way round).
        "hi": "आपको अपने सप्लायर्स को अभी कुल कितनी राशि चुकानी बाकी है?",
        "kn": "ನೀವು ಸರಬರಾಜುದಾರರಿಗೆ ಈಗ ಪಾವತಿಸಬೇಕಾದ ಒಟ್ಟು ಮೊತ್ತ ಎಷ್ಟು?",
    }),
    Slot("rent", ("rent_inr",), "money", {
        "en": "What is your monthly rent or shop license fee?",
        "hi": "आपका मासिक किराया या दुकान का लाइसेंस शुल्क कितना है?",
        "kn": "ನಿಮ್ಮ ಮಾಸಿಕ ಬಾಡಿಗೆ ಎಷ್ಟು?",
    }, False),
    Slot("wages", ("wages_inr",), "money", {
        "en": "Monthly wages/salary you pay to staff?",
        "hi": "कर्मचारियों को दिया जाने वाला मासिक वेतन कितना है?",
        "kn": "ನಿಮ್ಮ ಸಿಬ್ಬಂದಿಗೆ ತಿಂಗಳಿಗೆ ಎಷ್ಟು ಸಂಬಳ ಕೊಡುತ್ತೀರಿ?",
    }, False),
    Slot("utilities", ("utilities_inr",), "money", {
        "en": "Monthly electricity, water and phone/internet bills roughly?",
        "hi": "बिजली, पानी और फोन/इंटरनेट के मासिक बिल लगभग कितने?",
        "kn": "ವಿದ್ಯುತ್, ನೀರು ಮತ್ತು ಫೋನ್/ಇಂಟರ್ನೆಟ್ ಬಿಲ್ ತಿಂಗಳಿಗೆ ಸುಮಾರು ಎಷ್ಟು?",
    }, False),
    Slot("receivables", ("receivables_inr",), "money", {
        "en": "How much do customers currently owe you (udhaar/credit you gave)?",
        # hi rewritten so direction is unambiguous: customers owe the MERCHANT.
        "hi": "आपके ग्राहकों ने आपसे उधार (credit) में कुल कितनी राशि ली है?",
        "kn": "ಗ್ರಾಹಕರು ನಿಮಗೆ ಕೊಡಬೇಕಾದ ಉದ್ರಿ (ಸಾಲ) ಈಗ ಒಟ್ಟು ಎಷ್ಟು?",
    }),
    Slot("existing_debt", ("existing_debt_inr",), "money", {
        "en": "Any other loans or borrowings you are repaying? Total outstanding amount?",
        "hi": "क्या आप कोई और लोन चुका रहे हैं? कुल बाकी राशि कितनी है?",
        "kn": "ನೀವು ಬೇರೆ ಯಾವುದಾದರೂ ಸಾಲ ತೀರಿಸುತ್ತಿದ್ದೀರಾ? ಒಟ್ಟು ಎಷ್ಟು ಬಾಕಿ ಇದೆ?",
    }),
    Slot("monthly_instalment", ("monthly_debt_service_inr",), "money", {
        "en": "What is the total monthly instalment (EMI) you pay on all loans?",
        "hi": "आप सभी लोन की कुल मासिक किस्त (EMI) कितनी है?",
        "kn": "ನಿಮ್ಮ ಎಲ್ಲಾ ಸಾಲಗಳ ಮಾಸಿಕ ಕಂತು (EMI) ಎಷ್ಟು?",
    }),
    Slot("loan_purpose", ("loan_purpose",), "text", {
        "en": "What is this loan for? (e.g. restock, expand, equipment)",
        "hi": "यह लोन किस काम के लिए है? (जैसे माल भरना, विस्तार, उपकरण)",
        "kn": "ಈ ಸಾಲ ಯಾವ ಉದ್ದೇಶಕ್ಕೆ ಬೇಕು? (ಉದಾ: ಸರಕು ಖರೀದಿ, ಅಂಗಡಿ ವಿಸ್ತರಣೆ, ಉಪಕರಣ)",
    }),
    Slot("requested_amount", ("requested_amount_inr",), "money", {
        "en": "How much money do you want to borrow, in rupees?",
        "hi": "आपको कितनी रकम (रुपयों में) चाहिए?",
        "kn": "ನಿಮಗೆ ಎಷ್ಟು ಸಾಲ ಬೇಕು (ರೂಪಾಯಿಗಳಲ್ಲಿ)?",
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
# NOTE: 'ella' was removed — it is an ambiguous substring, not a phrase.
# All matching is whole-phrase (word boundaries), never substring.
DONKEY_PHRASES = {
    "en": {"don't know", "dont know", "do not know", "not sure", "no idea",
           "can't say", "cannot say", "don't remember", "no idea"},
    "hi": {"pata nahi", "nahi pata", "pata nahin", "sure nahi", "nahin pata",
           "en jaanna nahin", "पता नहीं", "नहीं पता", "पता नही"},
    "kn": {"gottilla", "tiledilla", "telli", "saarilla", "gotilla",
           "ಗೊತ್ತಿಲ್ಲ", "ತಿಳಿದಿಲ್ಲ"},
}
NO_CREDIT_PHRASES = {
    "en": {"no", "no credit", "none", "nahi", "nahin"},
    "hi": {"nahi", "nahin", "no", "nahi dete", "नहीं", "नही"},
    "kn": {"illa", "barle", "illa baruttare", "ಇಲ್ಲ"},
}

# Yes/no for the confirm-before-save step.
AFFIRM_PHRASES = {
    "en": {"yes", "yeah", "yep", "correct", "right", "sure", "haan", "han",
           "ji", "exactly"},
    "hi": {"haan", "han", "ji", "sahi", "हां", "हाँ", "जी", "सही"},
    "kn": {"sari", "haudu", "ಹೌದು", "ಸರಿ", "ಹೌದು"},
}
NEGATE_PHRASES = {
    "en": {"no", "nope", "wrong", "incorrect", "nahi", "nahin"},
    "hi": {"nahi", "nahin", "galat", "नहीं", "नही", "गलत"},
    "kn": {"illa", "incorrect", "ಇಲ್ಲ", "ತಪ್ಪು"},
}

CONFIRM_TEMPLATES = {
    "en": "You said {amount}, correct? (answer yes/no, or type the right amount)",
    "hi": "आपने {amount} कहा, क्या यह सही है? (हाँ/नहीं कहें, या सही रकम लिखें)",
    "kn": "ನೀವು {amount} ಎಂದು ಹೇಳಿದ್ದೀರಿ, ಸರಿಯೇ? (ಹೌದು/ಇಲ್ಲ ಎಂದು ಹೇಳಿ, ಅಥವಾ ಸರಿಯಾದ ಮೊತ್ತ ಬರೆಯಿರಿ)",
}

# ------------------------------------------------------- number parsing

# Number words: English + Hindi (romanized + Devanagari) + Kannada
# (romanized + script). hi/kn entries need native-speaker review (see docs).
WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
            "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
            "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
            "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
            "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
WORD_NUM_HI = {  # romanized Hindi + Devanagari
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5,
    "panch": 5, "chhe": 6, "che": 6, "saat": 7, "aath": 8, "nau": 9,
    "das": 10, "gyarah": 11, "barah": 12, "terah": 13, "chaudah": 14,
    "pandrah": 15, "solah": 16, "satrah": 17, "atharah": 18, "bees": 20,
    "tees": 30, "chaalis": 40, "pachaas": 50, "sattar": 70, "assi": 80,
    "nabbe": 90,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5,
    "छह": 6, "सात": 7, "आठ": 8, "नौ": 9, "दस": 10,
    "बीस": 20, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60,
    "सत्तर": 70, "अस्सी": 80, "नब्बे": 90,
}
WORD_NUM_KN = {  # romanized Kannada + script (native review pending)
    "ondu": 1, "eradu": 2, "mooru": 3, "naalku": 4, "aidu": 5, "aaru": 6,
    "elu": 7, "entu": 8, "omtu": 9, "hattu": 10,
    "ಒಂದು": 1, "ಎರಡು": 2, "ಮೂರು": 3, "ನಾಲ್ಕು": 4, "ಐದು": 5, "ಆರು": 6,
    "ಏಳು": 7, "ಎಂಟು": 8, "ಒಂಬತ್ತು": 9, "ಹತ್ತು": 10,
    "ಇಪ್ಪತ್ತು": 20, "ಮೂವತ್ತು": 30, "ನಲವತ್ತು": 40, "ಐವತ್ತು": 50,
    "ಅರವತ್ತು": 60, "ಎಪ್ಪತ್ತು": 70, "ಎಂಬತ್ತು": 80, "ತೊಂಬತ್ತು": 90,
}
NUM_WORDS = {**WORD_NUM, **WORD_NUM_HI, **WORD_NUM_KN}

SCALE_WORDS = {
    "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "laksha": 100_000,
    "thousand": 1_000, "thousands": 1_000,
    "hazaar": 1_000, "hazar": 1_000, "hazars": 1_000, "k": 1_000,
    "savira": 1_000, "savra": 1_000, "saavira": 1_000,
    "hundred": 100, "sau": 100, "nooru": 100,
    "लाख": 100_000, "हज़ार": 1_000, "हजार": 1_000, "सौ": 100,
    "ಲಕ್ಷ": 100_000, "ಸಾವಿರ": 1_000, "ನೂರು": 100,
}

_DEV_DIGITS = str.maketrans("०१२३४५६७८९೦೧೨೩೪೫೬೭೮೯", "0123456789" * 2)
# letter tokens may contain combining marks (Devanagari vowel signs, nukta)
# so conjuncts like 'पचास' stay one token
_TOKEN_RE = re.compile(
    r"\d[\d,]*(?:\.\d+)?|[^\W\d_](?:[^\W\d_]|[\u0300-\u036f]|"
    r"[\u0900-\u097f]|[\u0c80-\u0cff])*", re.UNICODE)
_NUM_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?$")


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _phrase_match(text: str, phrases: set) -> bool:
    """Whole-phrase match: the phrase must appear bounded by non-alphanumerics,
    never as a substring of a longer word."""
    for p in phrases:
        if re.search(r"(?<![\w])" + re.escape(p) + r"(?![\w])", text):
            return True
    return False


def is_dont_know(text: str, lang: str) -> bool:
    t = _normalize_text(text)
    phrases = DONKEY_PHRASES.get(lang, set()) | DONKEY_PHRASES["en"]
    return _phrase_match(t, phrases)


def _tokens(text: str) -> list:
    """Tokenize into ('num', value) / ('scale', scale) / None separators."""
    t = _normalize_text(text).translate(_DEV_DIGITS)
    out = []
    for tok in _TOKEN_RE.findall(t):
        if _NUM_TOKEN_RE.fullmatch(tok):
            try:
                out.append(("num", float(tok.replace(",", ""))))
            except ValueError:
                out.append(None)
        elif tok in NUM_WORDS:
            out.append(("num", float(NUM_WORDS[tok])))
        elif tok in SCALE_WORDS:
            out.append(("scale", float(SCALE_WORDS[tok])))
        else:
            out.append(None)
    return out


def _eval_amount_run(run: list) -> tuple[float, bool]:
    """Evaluate one run of num/scale tokens -> (value, ambiguous).

    Grammar: [num] [scale] repeated (compound: '2 lakh 90 thousand' =
    290000); adjacent small number-words add ('twenty five' = 25);
    two adjacent numbers >= 100 are AMBIGUOUS, never summed."""
    total, cur, i, ambiguous = 0.0, 0.0, 0, False
    while i < len(run):
        kind, v = run[i]
        if kind == "num":
            if i + 1 < len(run) and run[i + 1][0] == "num":
                v2 = run[i + 1][1]
                if v < 100 and v2 < 100:
                    cur += v + v2
                    i += 2
                    continue
                ambiguous = True
                i += 1
                continue
            cur += v
            i += 1
        else:  # scale
            if v >= 1000:
                total += (cur or 1) * v
                cur = 0.0
            else:  # hundred-style scale
                cur = (cur or 1) * v
            i += 1
    return total + cur, ambiguous


def _extract_amounts(text: str) -> dict[str, Any]:
    """Extract money amounts. Returns {status, value, needs_confirm}.

    status: ok | ambiguous | unparseable.
    Compound amounts ('2 lakh 90 thousand') and number-words are parsed;
    multiple separate amounts or adjacent large numbers are REJECTED as
    ambiguous rather than guessed. needs_confirm is True whenever the parse
    relied on words/units rather than a single plain digit string."""
    tokens = _tokens(text)
    runs: list[list] = []
    cur_run: list = []
    for t in tokens:
        if t is not None:
            cur_run.append(t)
        elif cur_run:
            runs.append(cur_run)
            cur_run = []
    if cur_run:
        runs.append(cur_run)
    values = []
    for run in runs:
        val, amb = _eval_amount_run(run)
        if amb:
            return {"status": "ambiguous", "value": None,
                    "note": "answer contains ambiguous multiple numbers"}
        values.append(val)
    if not values:
        return {"status": "unparseable", "value": None,
                "note": "no number found in answer"}
    if len(values) > 1:
        return {"status": "ambiguous", "value": None,
                "note": ("answer contains multiple separate amounts "
                         f"({', '.join(f'₹{int(v):,}' for v in values)}); "
                         "please give one figure")}
    # needs_confirm unless the answer was a single plain digit string
    # (optionally with ₹/commas/currency words) — words and compounds are
    # confirmed first.
    cleaned = re.sub(r"(rupees?|rs\.?|inr|₹)", " ",
                     _normalize_text(text))
    plain_digits = bool(re.fullmatch(r"[\d\s,.]+", cleaned)) \
        and any(c.isdigit() for c in cleaned)
    return {"status": "ok", "value": values[0],
            "needs_confirm": not plain_digits}


def parse_slot_value(slot: Slot, text: str, lang: str = "en") -> dict[str, Any]:
    """Deterministic answer -> value. Returns {status, value, note,
    needs_confirm}. status: ok | declined | unparseable | ambiguous."""
    t = _normalize_text(text)
    if is_dont_know(text, lang):
        return {"status": "declined", "value": None, "note": "merchant said 'don't know'"}
    if slot.slot_id == "supplier_credit_days" and _phrase_match(
            t, NO_CREDIT_PHRASES.get(lang, set()) | NO_CREDIT_PHRASES["en"]):
        return {"status": "ok", "value": 0, "note": "merchant said no supplier credit"}
    if slot.kind == "text":
        cleaned = text.strip()
        return {"status": "ok", "value": cleaned[:200] if cleaned else None,
                "note": "free text"}
    amt = _extract_amounts(text)
    if amt["status"] != "ok":
        return {"status": amt["status"], "value": None, "note": amt["note"]}
    num = amt["value"]
    if slot.kind == "days":
        value = int(round(num))
        if value < 0 or value > 365:
            return {"status": "unparseable", "value": None,
                    "note": "days out of sane range"}
        return {"status": "ok", "value": value, "note": "parsed days",
                "needs_confirm": amt.get("needs_confirm", False)}
    value = int(round(num))
    if value < 0:
        return {"status": "unparseable", "value": None, "note": "negative amount"}
    return {"status": "ok", "value": value, "note": f"parsed ₹{value:,}",
            "needs_confirm": amt.get("needs_confirm", False)}


def transcribe(audio_bytes: bytes, lang: str, ctx=None) -> str:
    """Record-and-transcribe: returns transcript text for the merchant to
    confirm. This is NOT a real-time voice conversation."""
    prompt = (f"Transcribe this audio. The speaker is talking in {LANG_NAMES[lang]}. "
              "Return only the transcript text, with no commentary.")
    return complete(prompt, audio=audio_bytes, json_output=False,
                    task="transcribe", ctx=ctx).strip()


# ------------------------------------------------------------- engine

@dataclass
class Question:
    slot_id: str
    text: str
    seq: int
    reason: str = ""
    clarify: bool = False        # re-ask of an answered slot for clarification
    discrepancy: Optional[Any] = None


# Clarification wording (en/hi/kn), one template per discrepancy type so the
# re-ask is worded FROM the new evidence. {evidence} and {declared} are filled
# with formatted rupee figures by the engine. "default" is the fallback.
# NOTE: hi/kn wording is written but NOT yet reviewed by a native speaker
# (see docs/KANNADA_TODO.md).
CLARIFY_TEMPLATES = {
    "default": {
        "en": ("Our records show {evidence}, but you told us {declared}. "
               "Which figure is correct?"),
        "hi": ("हमारे रिकॉर्ड में {evidence} दिखता है, लेकिन आपने {declared} बताया। "
               "कौन सा आंकड़ा सही है?"),
        "kn": ("ನಮ್ಮ ದಾಖಲೆಗಳಲ್ಲಿ {evidence} ತೋರಿಸುತ್ತದೆ, ಆದರೆ ನೀವು {declared} "
               "ಹೇಳಿದ್ದೀರಿ. ಯಾವ ಸಂಖ್ಯೆ ಸರಿಯಾಗಿದೆ?"),
    },
    "unexplained_sales_gap": {
        "en": ("Your records show {evidence}; you told us {declared}. "
               "Is the rest from other days, or not written down?"),
        "hi": ("आपके रिकॉर्ड में {evidence} दिखता है; आपने {declared} बताया। "
               "क्या बाकी रकम 다른 दिनों की है, या लिखी नहीं गई?"),
        "kn": ("ನಮ್ಮ ದಾಖಲೆಗಳಲ್ಲಿ {evidence} ತೋರಿಸುತ್ತದೆ, ಆದರೆ ನೀವು {declared} "
               "ಹೇಳಿದ್ದೀರಿ. ಯಾವ ಸಂಖ್ಯೆ ಸರಿಯಾಗಿದೆ?"),  # TODO-kn: generic wording pending native review
    },
    "declared_below_observed": {
        "en": ("Observed sales look like {evidence} a month; you told us "
               "{declared}. Did some sales go through another channel, or is "
               "the figure incomplete?"),
        "hi": ("दिखाई देने वाली बिक्री लगभग {evidence} महीना है; आपने "
               "{declared} बताया। क्या कुछ बिक्री दूसरी जगह से हुई, या आंकड़ा "
               "अधूरा है?"),
        "kn": ("ನಮ್ಮ ದಾಖಲೆಗಳಲ್ಲಿ {evidence} ತೋರಿಸುತ್ತದೆ, ಆದರೆ ನೀವು {declared} "
               "ಹೇಳಿದ್ದೀರಿ. ಯಾವ ಸಂಖ್ಯೆ ಸರಿಯಾಗಿದೆ?"),  # TODO-kn: generic wording pending native review
    },
    "unexplained_supplier_dues": {
        "en": ("Invoices show {evidence} still owed to suppliers; you told us "
               "{declared}. Are some dues already paid, or not on these "
               "invoices?"),
        "hi": ("इनवॉइस में सप्लायर को {evidence} बाकी दिखता है; आपने "
               "{declared} बताया। क्या कुछ owed चुका दिया गया, या ये इनवॉइस "
               "में नहीं हैं?"),
        "kn": ("ನಮ್ಮ ದಾಖಲೆಗಳಲ್ಲಿ {evidence} ತೋರಿಸುತ್ತದೆ, ಆದರೆ ನೀವು {declared} "
               "ಹೇಳಿದ್ದೀರಿ. ಯಾವ ಸಂಖ್ಯೆ ಸರಿಯಾಗಿದೆ?"),  # TODO-kn: generic wording pending native review
    },
    "dues_contradicted_by_documents": {
        "en": ("No invoice shows any supplier balance, but you told us "
               "{declared} is still owed. Have these been paid, or are they "
               "not on the invoices?"),
        "hi": ("किसी इनवॉइस में सप्लायर का कोई बाकी रकम नहीं दिखती, लेकिन "
               "आपने {declared} बताया। क्या ये चुका दिए गए हैं, या इनवॉइस "
               "में नहीं हैं?"),
        "kn": ("ನಮ್ಮ ದಾಖಲೆಗಳಲ್ಲಿ {evidence} ತೋರಿಸುತ್ತದೆ, ಆದರೆ ನೀವು {declared} "
               "ಹೇಳಿದ್ದೀರಿ. ಯಾವ ಸಂಖ್ಯೆ ಸರಿಯಾಗಿದೆ?"),  # TODO-kn: generic wording pending native review
    },
    "stock_spend_vs_invoice": {
        "en": ("A supplier invoice works out to {evidence} a month; you told "
               "us you spend {declared}. Is the invoice for a one-off "
               "purchase, or is one figure wrong?"),
        "hi": ("एक सप्लायर इनवॉइस से महीने का खर्च लगभग {evidence} बनता है; "
               "आपने {declared} बताया। क्या इनवॉइस एक बार की खरीद का है, या "
               "कोई आंकड़ा गलत है?"),
        "kn": ("ನಮ್ಮ ದಾಖಲೆಗಳಲ್ಲಿ {evidence} ತೋರಿಸುತ್ತದೆ, ಆದರೆ ನೀವು {declared} "
               "ಹೇಳಿದ್ದೀರಿ. ಯಾವ ಸಂಖ್ಯೆ ಸರಿಯಾಗಿದೆ?"),  # TODO-kn: generic wording pending native review
    },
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
        self._pending_confirm: Optional[dict] = None  # confirm-before-save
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
            # a pending "you said X, correct?" is not a new question, so it
            # must not use up the question cap
            if status != "confirm_pending":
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
            # an answered slot may be re-asked ONCE for clarification — and
            # ONLY when evidence NEWER than the answer exists (a document or
            # a corrected fact). An unanswered slot is asked only if never
            # asked before.
            if sid in self.answered:
                if not self._newer_evidence(sid, d):
                    continue
            elif sid in self._asked_slots:
                continue
            seen.add(sid)
            out.append((sid, d))
        return out

    def _newer_evidence(self, sid: str, d: Any) -> bool:
        """True when the discrepancy cites a fact created AFTER the slot's
        answer — i.e. a document upload or a corrected fact arrived later.
        Ledger insertion order is the clock (facts are append-only)."""
        slot = SLOT_BY_ID.get(sid)
        if slot is None:
            return False
        order = {f.id: i for i, f in enumerate(self.ledger.all())}
        ans_pos = -1
        for fname in slot.ledger_fields:
            lf = self.ledger.latest(fname)
            if lf is not None:
                ans_pos = max(ans_pos, order.get(lf.id, -1))
        for fid in getattr(d, "fact_ids", None) or []:
            pos = order.get(fid)
            if pos is not None and pos > ans_pos:
                return True
        return False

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
        templates = CLARIFY_TEMPLATES.get(getattr(d, "type", ""),
                                           CLARIFY_TEMPLATES["default"])
        return templates[self.lang].format(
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

    def _commit_answer(self, q: Question, slot: Slot, value: Any,
                       note: str) -> tuple[Optional[Fact], bool]:
        """Write the parsed value to the ledger. Returns (fact, clarified).
        A clarification re-ask supersedes the previous fact for the slot."""
        fact = self._to_fact(slot, value, note)
        if fact is None:
            return None, False
        if q.clarify:
            old_id = self.answered.get(q.slot_id)
            if old_id and old_id != "declined":
                try:
                    return self.ledger.supersede(
                        old_id, value=value, explanation=note), True
                except Exception:
                    pass  # fall back to a plain new fact
        self.ledger.add(fact)
        return fact, False

    def _finish(self, q: Question, result: dict) -> dict:
        """Shared tail: re-run reconciliation, advance to next question."""
        self.report = run_reconciliation(self.ledger)
        self._asked_slots.append(q.slot_id)
        self._current = None
        nxt = self.next_question()
        result["next_question"] = (None if nxt is None else
                                   {"slot": nxt.slot_id, "text": nxt.text,
                                    "seq": nxt.seq, "reason": nxt.reason})
        result["done_reason"] = self.done_reason
        return result

    def answer(self, text: str) -> dict[str, Any]:
        """Answer the current question. Returns what happened + next question."""
        if self._current is None:
            q = self.next_question()
            if q is None:
                return {"status": "done", "reason": self.done_reason}
        q = self._current
        slot = SLOT_BY_ID[q.slot_id]
        result: dict[str, Any] = {"slot": q.slot_id, "seq": q.seq}

        # --- confirm-before-save for uncertain parses -------------------
        if self._pending_confirm is not None:
            p = self._pending_confirm
            t = _normalize_text(text)
            affirm = AFFIRM_PHRASES.get(self.lang, set()) | AFFIRM_PHRASES["en"]
            negate = NEGATE_PHRASES.get(self.lang, set()) | NEGATE_PHRASES["en"]
            if _phrase_match(t, affirm):
                self._pending_confirm = None
                fact, clarified = self._commit_answer(q, slot, p["value"],
                                                      p["note"])
                if fact is None:
                    self._register_failure(q, result,
                                           "confirmed value failed fact validation")
                    return self._finish(q, result)
                self._record(q, text, "answered",
                             "merchant confirmed parsed value", fact.id)
                self.answered[q.slot_id] = fact.id
                result.update(status="answered", fact_id=fact.id,
                              value=p["value"], confirmed=True,
                              clarified=clarified or None)
                return self._finish(q, result)
            if _phrase_match(t, negate):
                self._pending_confirm = None
                self._record(q, text, "confirm_denied",
                             "merchant rejected the parsed value")
                result.update(status="confirm_denied",
                              note="rejected parsed value; the question is asked again")
                return self._finish(q, result)
            # anything else: fall through and treat as a fresh answer
            self._pending_confirm = None

        parsed = parse_slot_value(slot, text, self.lang)
        result["parse"] = parsed["status"]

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
            if parsed.get("needs_confirm") and not q.reason == "confirm":
                # uncertain parse (words/compound): confirm before saving
                self._pending_confirm = {"slot_id": q.slot_id,
                                         "value": parsed["value"],
                                         "note": parsed["note"],
                                         "clarify": q.clarify}
                self._record(q, text, "confirm_pending", parsed["note"])
                self._current = Question(
                    slot_id=q.slot_id,
                    text=CONFIRM_TEMPLATES[self.lang].format(
                        amount=f"₹{int(parsed['value']):,}"),
                    seq=len(self._asked_slots) + 1, reason="confirm",
                    clarify=q.clarify)
                result.update(status="confirm", value=parsed["value"],
                              note="please confirm the parsed amount")
                result["next_question"] = {
                    "slot": self._current.slot_id, "text": self._current.text,
                    "seq": self._current.seq, "reason": "confirm"}
                return result
            fact, clarified = self._commit_answer(q, slot, parsed["value"],
                                                  parsed["note"])
            if fact is None:
                self._register_failure(q, result,
                                       "value failed fact validation")
            else:
                self.answered[q.slot_id] = fact.id
                self._record(q, text, "answered", parsed["note"], fact.id)
                result.update(status="answered", fact_id=fact.id,
                              value=parsed["value"],
                              clarified=clarified or None)
        else:
            self._register_failure(q, result, parsed.get("note", ""))
        return self._finish(q, result)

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
