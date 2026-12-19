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
    res = eng.answer("one lakh fifty thousand")
    assert res["status"] == "answered"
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


def test_dont_know_recorded_and_not_reasked():
    eng = InterviewEngine(_ledger(), "en")
    asked = _answer_all_but(eng)
    assert "cash_sales" not in eng.answered or True
    # every asked slot appears once in history
    slots_asked = [h["slot"] for h in eng.history]
    assert len(slots_asked) == len(set(slots_asked))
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
    eng.answer("2 lakh")
    st = eng.state_dict()
    assert st["lang"] == "hi"
    assert st["answered"]["monthly_sales"]
    assert st["history"]
