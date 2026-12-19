"""Tests for the adaptive interview engine: selection order, don't-know,
answer->ledger facts, follow-up priority, cap, handoff, templates."""
from datetime import date, timedelta

import pytest

from ai.evidence import EvidenceLedger, Period
from ai.interview import (InterviewEngine, SLOT_BY_ID, SLOTS, parse_slot_value,
                          is_dont_know)
from ai.platform_facts import load_merchant_facts


def _ledger():
    # minimal UPI data so reconciliation has something to compare against
    daily = []
    start = date(2026, 9, 17)
    for i in range(90):
        daily.append({"date": (start + timedelta(days=i)).isoformat(),
                      "amount_inr": 3000.0, "txn_count": 5})
    led = EvidenceLedger("M01")
    load_merchant_facts(led, {"id": "M01", "upi_daily": daily,
                              "repayment_history": []})
    return led


def _answer_all_but(engine, skip=()):
    """Answer every question with a plausible value until done."""
    answers = {
        "monthly_sales": "200000", "cash_sales": "90000",
        "other_digital": "don't know", "inventory_purchases": "80000",
        "supplier_credit_days": "30", "supplier_dues": "40000",
        "rent": "10000", "wages": "20000", "utilities": "3000",
        "receivables": "don't know", "existing_debt": "don't know",
        "loan_purpose": "restock inventory", "requested_amount": "50000",
    }
    steps = 0
    while steps < 30:
        q = engine.next_question()
        if q is None:
            break
        if q.slot_id in skip:
            engine.answer("don't know")
        else:
            engine.answer(answers.get(q.slot_id, "don't know"))
        steps += 1
    return steps


def test_first_question_is_monthly_sales():
    eng = InterviewEngine(_ledger(), "en")
    q = eng.next_question()
    assert q.slot_id == "monthly_sales"
    assert "sales" in q.text.lower()


def test_answer_creates_merchant_declared_fact():
    eng = InterviewEngine(_ledger(), "en")
    eng.next_question()
    # word-amounts are uncertain parses -> confirm-before-save first
    res = eng.answer("one lakh fifty thousand")
    assert res["status"] == "confirm" and res["value"] == 150_000
    assert eng.ledger.query(field="monthly_sales_inr") == []   # not saved yet
    res = eng.answer("yes")
    assert res["status"] == "answered" and res.get("confirmed")
    fact = eng.ledger.get(res["fact_id"])
    assert fact.field == "monthly_sales_inr"
    assert fact.value == 150_000          # "lakh" = 100,000
    assert fact.verification_status == "merchant_declared"
    assert fact.source_type == "interview"
    assert fact.extraction_method == "merchant_said"
    # never silently promoted
    assert fact.verification_status != "source_verified"


def test_lakh_and_thousand_parsing():
    slot = SLOT_BY_ID["monthly_sales"]
    assert parse_slot_value(slot, "2 lakh")["value"] == 200_000
    assert parse_slot_value(slot, "50 thousand")["value"] == 50_000
    assert parse_slot_value(slot, "₹45,000")["value"] == 45_000
    assert parse_slot_value(slot, "no idea")["status"] == "declined"


# ------------------------------------------------------- D8 parser tests

def test_compound_amounts_parse():
    slot = SLOT_BY_ID["monthly_sales"]
    r = parse_slot_value(slot, "2 lakh 90 thousand")
    assert r["status"] == "ok" and r["value"] == 290_000
    assert r["needs_confirm"] is True
    r = parse_slot_value(slot, "one lakh fifty thousand")
    assert r["value"] == 150_000
    r = parse_slot_value(slot, "₹1,50,000")
    assert r["value"] == 150_000 and r["needs_confirm"] is False  # plain digits


def test_ambiguous_multi_number_rejected():
    slot = SLOT_BY_ID["monthly_sales"]
    for text in ("50000 60000", "200000 or 300000", "sales 50000 cost 20000"):
        r = parse_slot_value(slot, text)
        assert r["status"] == "ambiguous", f"{text!r} should be ambiguous"


def test_hindi_kannada_number_words():
    slot = SLOT_BY_ID["monthly_sales"]
    assert parse_slot_value(slot, "do lakh nabbe hazaar")["value"] == 290_000
    assert parse_slot_value(slot, "पचास हज़ार")["value"] == 50_000
    # ondu=1 lakh + aidu=5 savira(1000) = 105000
    assert parse_slot_value(slot, "ondu lakh aidu savira")["value"] == 105_000


def test_dont_know_whole_phrase_not_substring():
    # 'ella' must not trigger don't-know; phrases match on word boundaries
    assert is_dont_know("I sell 50000", "kn") is False
    assert is_dont_know(" ella ", "kn") is False          # removed phrase
    assert is_dont_know("naan gottilla", "kn") is True
    assert is_dont_know(" mujhe pata nahi ", "hi") is True
    assert is_dont_know("not sure about it", "en") is True


def test_confirm_denied_reasks_question():
    eng = InterviewEngine(_ledger(), "en")
    eng.next_question()
    res = eng.answer("do lakh")               # -> confirm
    assert res["status"] == "confirm"
    res = eng.answer("no")                    # merchant rejects
    assert res["status"] == "confirm_denied"
    assert eng.ledger.query(field="monthly_sales_inr") == []
    q = eng.next_question()
    assert q.slot_id == "monthly_sales"       # asked again
    res = eng.answer("100000")                # plain digits: no confirm
    assert res["status"] == "answered"


def test_dont_know_recorded_and_not_reasked():
    eng = InterviewEngine(_ledger(), "en")
    asked = _answer_all_but(eng)
    # every NON-clarify asked slot appears once in history; a slot may appear
    # a second time only as a one-time clarification re-ask (reason=clarify)
    first_asks = [h["slot"] for h in eng.history if h.get("reason") != "clarify"]
    assert len(first_asks) == len(set(first_asks))
    clarifies = [h["slot"] for h in eng.history if h.get("reason") == "clarify"]
    assert len(clarifies) == len(set(clarifies))   # at most one per slot
    declined = [h["slot"] for h in eng.history if h["status"] == "declined"]
    assert "other_digital" in declined
    # declined slots are never re-asked even though unanswered
    eng2 = InterviewEngine(_ledger(), "en")
    eng2.next_question()
    eng2.answer("don't know")
    later = _answer_all_but(eng2)
    assert eng2.history[0]["slot"] == "monthly_sales"
    assert all(h["slot"] != "monthly_sales" for h in eng2.history[1:])


def test_sales_gap_triggers_cash_followup_priority():
    led = _ledger()
    # declare sales way above UPI (~270k/month observed: 3000*30)
    led.add_fact(field="monthly_sales_inr", value=400_000,
                 source_type="interview", verification_status="merchant_declared")
    eng = InterviewEngine(led, "en")
    q = eng.next_question()
    # open discrepancy -> cash_sales follow-up should outrank other missing slots
    assert q.slot_id == "cash_sales", f"got {q.slot_id} ({q.reason})"
    assert q.reason == "followup"


def test_selection_order_essentials_before_optional():
    eng = InterviewEngine(_ledger(), "en")
    seen = []
    while True:
        q = eng.next_question()
        if q is None:
            break
        eng.answer("don't know")
        seen.append(q.slot_id)
    # non-optional slots all come before optional ones
    order = [s.slot_id for s in SLOTS]
    nonopt = [s.slot_id for s in SLOTS if not s.optional]
    opt = [s.slot_id for s in SLOTS if s.optional]
    positions = [seen.index(s) for s in seen]
    last_nonopt = max(positions[i] for i, s in enumerate(seen) if s in nonopt)
    first_opt = min(positions[i] for i, s in enumerate(seen) if s in opt)
    assert last_nonopt < first_opt


def test_question_cap_respected():
    eng = InterviewEngine(_ledger(), "en", max_questions=3)
    for _ in range(3):
        q = eng.next_question()
        assert q is not None
        eng.answer("1000")
    assert eng.next_question() is None
    assert eng.done_reason == "question_cap"


def test_extract_failure_hands_off_after_two():
    eng = InterviewEngine(_ledger(), "en")
    eng.next_question()
    r1 = eng.answer("banana")       # unparseable
    assert r1["status"] == "extract_failed"
    # next question is a different slot; come back isn't possible, but failure count recorded
    assert eng.extract_failures["monthly_sales"] == 1
    # force second failure on same slot via direct call
    eng2 = InterviewEngine(_ledger(), "en")
    eng2.next_question()
    eng2.answer("banana")
    # simulate asking same slot again by resetting current
    eng2._current = eng2._current.__class__(slot_id="monthly_sales", text="q", seq=9)
    r2 = eng2.answer("still banana")
    assert r2["status"] == "handoff"
    assert eng2.handoff_notes


def test_all_three_languages_have_templates():
    for lang in ("en", "hi", "kn"):
        eng = InterviewEngine(_ledger(), lang)
        q = eng.next_question()
        assert q is not None and q.text.strip()
        slot = SLOT_BY_ID[q.slot_id]
        assert slot.questions[lang].strip()
    # unsupported language rejected
    with pytest.raises(ValueError):
        InterviewEngine(_ledger(), "fr")


def test_no_credit_answer_records_zero_days():
    eng = InterviewEngine(_ledger(), "en")
    # skip to supplier_credit_days
    while True:
        q = eng.next_question()
        if q is None:
            break
        if q.slot_id == "supplier_credit_days":
            res = eng.answer("no")
            assert res["status"] == "answered" and res["value"] == 0
            fact = eng.ledger.get(res["fact_id"])
            assert fact.field == "supplier_credit_days" and fact.value == 0
            break
        eng.answer("don't know")


def test_reconciliation_reruns_after_answer():
    led = _ledger()
    eng = InterviewEngine(led, "en")
    eng.next_question()
    eng.answer("400000")   # creates big gap vs UPI
    assert eng.report is not None
    types = [d.type for d in eng.report.data_inconsistencies]
    assert "unexplained_sales_gap" in types


def test_state_dict_roundtrip_info():
    eng = InterviewEngine(_ledger(), "hi")
    eng.next_question()
    eng.answer("do lakh")          # -> confirm
    eng.answer("haan")             # confirm -> fact saved
    st = eng.state_dict()
    assert st["lang"] == "hi"
    assert st["answered"]["monthly_sales"]
    assert st["history"]


# ------------------------------------------------------- D7 regressions

def test_engine_derives_answered_state_from_ledger():
    """A slot whose fact exists in the ledger is never re-asked, even with
    no interview history."""
    led = _ledger()
    led.add_fact(field="monthly_sales_inr", value=95000,
                 source_type="interview", verification_status="merchant_declared")
    led.add_fact(field="rent_inr", value=10000,
                 source_type="interview", verification_status="merchant_declared")
    eng = InterviewEngine(led, "en")
    assert eng.answered["monthly_sales"]
    assert eng.answered["rent"]
    seen = []
    while True:
        q = eng.next_question()
        if q is None:
            break
        seen.append(q.slot_id)
        eng.answer("don't know")
    assert "monthly_sales" not in seen and "rent" not in seen


def test_restored_engine_never_reasks_answered_or_declined():
    led = _ledger()
    eng = InterviewEngine(led, "en")
    eng.next_question()
    r1 = eng.answer("200000")                       # monthly_sales
    q2 = eng.next_question()
    r2 = eng.answer("don't know")                   # cash_sales declined
    turns = [
        {"seq": 1, "slot": "monthly_sales", "status": "answered",
         "fact_id": r1["fact_id"], "question": "q1", "answer_text": "200000"},
        {"seq": 2, "slot": "cash_sales", "status": "declined",
         "question": "q2", "answer_text": "don't know"},
    ]
    eng2 = InterviewEngine(led, "en", turns=turns)
    assert eng2.answered["monthly_sales"] == r1["fact_id"]
    assert eng2.answered["cash_sales"] == "declined"
    assert "cash_sales" in eng2.declined
    seen = []
    while True:
        q = eng2.next_question()
        if q is None:
            break
        seen.append(q.slot_id)
        eng2.answer("don't know")
    # neither slot was re-asked as a fresh question; cash_sales may only
    # appear as a one-time clarification (reason=clarify)
    fresh = [h["slot"] for h in eng2.history if h.get("reason") == "missing_slot"]
    assert "monthly_sales" not in fresh
    assert "cash_sales" not in fresh


def test_answered_slot_reasked_once_for_clarification_and_supersedes():
    """An open discrepancy may re-ask an answered slot ONCE — but only when
    evidence NEWER than the answer exists. Here a khata document fact is
    added after the cash-sales answer, which is what unlocks the re-ask.
    The new answer supersedes the old fact, never duplicates."""
    led = _ledger()   # UPI ~₹90k/month
    f_sales = led.add_fact(field="monthly_sales_inr", value=200_000,
                           source_type="interview",
                           verification_status="merchant_declared")
    f_cash = led.add_fact(field="cash_sales_inr", value=90_000,
                          source_type="interview",
                          verification_status="merchant_declared")
    # NEW evidence arriving after the answer: a khata page (document fact)
    led.add_fact(field="khata_debit_total_inr", value=20_000,
                 source_type="khata",
                 verification_status="document_extracted",
                 source_ref="doc:khata1",
                 period=Period(start=date(2026, 1, 1),
                               end=date(2026, 1, 30)))
    eng = InterviewEngine(led, "en")
    q = eng.next_question()
    assert q.slot_id == "cash_sales"
    assert q.reason == "clarify" and q.clarify
    assert "records show" in q.text.lower()     # new wording, not the template
    res = eng.answer("100000")
    assert res["status"] == "answered" and res.get("clarified")
    new_fact = led.get(res["fact_id"])
    assert new_fact.value == 100_000
    assert new_fact.supersedes == f_cash.id
    assert led.get(f_cash.id) is None            # old fact superseded
    assert led.latest("cash_sales_inr").value == 100_000
    # the slot is never clarified a second time
    clarifies = 0
    while True:
        qq = eng.next_question()
        if qq is None:
            break
        if qq.clarify and qq.slot_id == "cash_sales":
            clarifies += 1
        eng.answer("don't know")
    assert clarifies == 0


def test_no_clarify_reask_during_plain_interview():
    """Regression: before any documents arrive, every slot is asked exactly
    once — the old behaviour re-asked cash_sales and supplier_dues right
    after the merchant's own answer."""
    eng = InterviewEngine(_ledger(), "en")
    answers = {
        "monthly_sales": "200000", "cash_sales": "90000",
        "other_digital": "don't know", "inventory_purchases": "80000",
        "supplier_credit_days": "30", "supplier_dues": "40000",
        "rent": "10000", "wages": "20000", "utilities": "3000",
        "receivables": "don't know", "existing_debt": "don't know",
        "monthly_instalment": "don't know", "loan_purpose": "restock",
        "requested_amount": "50000",
    }
    seq = []
    while True:
        q = eng.next_question()
        if q is None:
            break
        seq.append((q.slot_id, q.clarify))
        eng.answer(answers.get(q.slot_id, "don't know"))
    ids = [s for s, _ in seq]
    assert len(ids) == len(set(ids)), f"slot asked twice: {seq}"
    assert not any(c for _, c in seq), f"clarify fired without new evidence: {seq}"


def test_clarify_fires_only_after_document_evidence():
    """After the interview, uploading document evidence may produce at most
    one evidence-worded clarification per slot."""
    led = _ledger()
    eng = InterviewEngine(led, "en")
    answers = {"monthly_sales": "200000", "cash_sales": "90000",
               "inventory_purchases": "80000", "supplier_credit_days": "30",
               "supplier_dues": "40000", "rent": "10000", "wages": "20000",
               "utilities": "3000", "requested_amount": "50000"}
    while True:
        q = eng.next_question()
        if q is None:
            break
        eng.answer(answers.get(q.slot_id, "don't know"))
    # documents arrive: supplier invoice shows less outstanding than declared
    led.add_fact(field="invoice_total_inr", value=50_000,
                 source_type="supplier_invoice",
                 verification_status="document_extracted",
                 source_ref="doc:inv1",
                 period=Period(start=date(2026, 1, 1),
                               end=date(2026, 1, 30)))
    led.add_fact(field="invoice_amount_outstanding_inr", value=10_000,
                 source_type="supplier_invoice",
                 verification_status="document_extracted",
                 source_ref="doc:inv1",
                 period=Period(start=date(2026, 1, 1),
                               end=date(2026, 1, 30)))
    eng2 = InterviewEngine(led, "en")
    clarifies = []
    while True:
        q = eng2.next_question()
        if q is None:
            break
        if q.clarify:
            clarifies.append((q.slot_id, q.text))
        eng2.answer("don't know")
    # at most one clarify per slot, and it is worded from the evidence
    assert len(clarifies) <= 2
    assert all(c for c, _ in clarifies)
    dues_clarify = [t for s, t in clarifies if s == "supplier_dues"]
    assert dues_clarify and ("invoice" in dues_clarify[0].lower()
                             or "₹" in dues_clarify[0])


def test_cash_sales_skipped_when_declared_sales_within_tolerance():
    """When declared sales match observed UPI within tolerance there is no
    gap to explain, so the cash-sales question is skipped entirely."""
    led = _ledger()   # ~₹90k/month observed
    led.add_fact(field="monthly_sales_inr", value=95_000,
                 source_type="interview", verification_status="merchant_declared")
    eng = InterviewEngine(led, "en")
    seen = []
    while True:
        q = eng.next_question()
        if q is None:
            break
        seen.append(q.slot_id)
        eng.answer("don't know")
    assert "cash_sales" not in seen
    assert eng.done_reason == "complete"
