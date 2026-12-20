"""Tests for the evidence model and ledger (no LLM calls)."""
import math

import pytest
from pydantic import ValidationError

from ai.evidence import EvidenceLedger, Fact, Period


def _fact(**kw):
    base = dict(merchant_id="M01", field="monthly_sales_inr", value=100000,
                source_type="interview", verification_status="merchant_declared",
                period=Period(start=__import__("datetime").date(2026, 11, 1),
                              end=__import__("datetime").date(2026, 11, 30)))
    base.update(kw)
    return Fact(**base)


def test_valid_fact():
    f = _fact()
    assert f.id.startswith("f_")
    assert f.currency == "INR"


@pytest.mark.parametrize("bad", [-1, -5000])
def test_negative_money_rejected(bad):
    with pytest.raises(ValidationError):
        _fact(value=bad)


def test_nan_and_inf_rejected():
    with pytest.raises(ValidationError):
        _fact(value=float("nan"))
    with pytest.raises(ValidationError):
        _fact(value=float("inf"))


def test_huge_amount_rejected():
    with pytest.raises(ValidationError):
        _fact(value=200_000_000)


def test_non_integral_money_rejected():
    with pytest.raises(ValidationError):
        _fact(value=1000.5)


def test_integral_float_money_accepted_as_int():
    f = _fact(value=1000.0)
    assert f.value == 1000 and isinstance(f.value, int)


def test_signed_field_may_be_negative():
    f = _fact(field="trend_pct", value=-12.5)
    assert f.value == -12.5


def test_bad_period_rejected():
    with pytest.raises(ValidationError):
        Period(start=__import__("datetime").date(2026, 12, 1),
               end=__import__("datetime").date(2026, 11, 1))
    with pytest.raises(ValidationError):
        Period(start=__import__("datetime").date(2026, 11, 1))


def test_unknown_period_has_no_dates():
    p = Period.unknown_period()
    assert p.unknown and p.start is None
    assert not p.overlaps(Period(start=__import__("datetime").date(2026, 1, 1),
                                 end=__import__("datetime").date(2026, 1, 31)))


def test_derived_fact_requires_inputs():
    with pytest.raises(ValidationError):
        _fact(source_type="derived", input_fact_ids=[])
    f = _fact(source_type="derived", input_fact_ids=["f_abc"],
              verification_status="unverified")
    assert f.input_fact_ids == ["f_abc"]


def test_non_derived_rejects_input_ids():
    with pytest.raises(ValidationError):
        _fact(input_fact_ids=["f_x"])


def test_confidence_bounds():
    assert _fact(extraction_confidence=0.8).extraction_confidence == 0.8
    with pytest.raises(ValidationError):
        _fact(extraction_confidence=1.5)


def test_confidence_and_status_are_separate():
    # high extraction confidence does not change verification status
    f = _fact(extraction_confidence=0.99, verification_status="unverified")
    assert f.extraction_confidence == 0.99
    assert f.verification_status == "unverified"


def test_ledger_add_get_query():
    led = EvidenceLedger("M01")
    f1 = led.add_fact(field="monthly_sales_inr", value=50000,
                      source_type="interview", verification_status="merchant_declared")
    f2 = led.add_fact(field="upi_sales_inr", value=40000,
                      source_type="upi", verification_status="source_verified")
    assert led.get(f1.id).value == 50000
    assert len(led.query(field="monthly_sales_inr")) == 1
    assert len(led.query(status="source_verified")) == 1
    assert led.latest("upi_sales_inr").id == f2.id


def test_ledger_rejects_other_merchant_and_dup_id():
    led = EvidenceLedger("M01")
    with pytest.raises(ValueError):
        led.add(Fact(merchant_id="M02", field="rent_inr", source_type="interview"))
    f = led.add_fact(field="utilities_inr", value=1, source_type="interview")
    with pytest.raises(ValueError):
        led.add(f)


def test_supersede_is_append_only():
    led = EvidenceLedger("M01")
    old = led.add_fact(field="rent_inr", value=8000, source_type="interview",
                       verification_status="merchant_declared")
    new = led.supersede(old.id, value=9000)
    assert new.supersedes == old.id
    assert led.get(old.id) is None                 # excluded from active view
    assert led.get(old.id, include_superseded=True).value == 8000
    assert len(led.all(include_superseded=True)) == 2  # nothing deleted
    assert led.latest("rent_inr").value == 9000


def test_ledger_json_round_trip():
    led = EvidenceLedger("M01")
    led.add_fact(field="monthly_sales_inr", value=120000, source_type="interview",
                 verification_status="merchant_declared",
                 period=Period(start=__import__("datetime").date(2026, 11, 1),
                               end=__import__("datetime").date(2026, 11, 30)))
    old = led.add_fact(field="rent_inr", value=8000, source_type="interview")
    led.supersede(old.id, value=8500)
    back = EvidenceLedger.from_json(led.to_json())
    assert back.merchant_id == "M01"
    assert len(back.all(include_superseded=True)) == 3
    assert back.latest("rent_inr").value == 8500
    assert back.latest("rent_inr").supersedes == old.id


# ------------------------------------------------------- D9 regressions

def test_source_verified_only_for_platform_sources():
    """Regression: interview/merchant_expense/document/derived facts can
    never be source_verified; only upi and repayment_history can."""
    for bad_src in ("interview", "merchant_expense", "supplier_invoice",
                    "khata", "derived"):
        with pytest.raises(ValidationError):
            _fact(source_type=bad_src, verification_status="source_verified")
    for ok_src in ("upi", "repayment_history"):
        _fact(source_type=ok_src, verification_status="source_verified")
    # and interview can never be promoted even with high confidence
    with pytest.raises(ValidationError):
        _fact(source_type="interview", verification_status="source_verified",
              extraction_confidence=0.99)


def test_str_value_rejected_for_money_fields():
    with pytest.raises(ValidationError):
        _fact(value="50000")
    with pytest.raises(ValidationError):
        _fact(field="supplier_credit_days", value="30",
              source_type="interview")
    # text fields still accept strings
    _fact(field="loan_purpose", value="restock", source_type="interview")


def test_unknown_field_name_rejected():
    with pytest.raises(ValidationError):
        _fact(field="made_up_field_inr", value=100)
    with pytest.raises(ValidationError):
        _fact(field="", value=100)


def test_query_by_period_overlap():
    from datetime import date
    led = EvidenceLedger("M01")
    nov = Period(start=date(2026, 11, 1), end=date(2026, 11, 30))
    dec = Period(start=date(2026, 12, 1), end=date(2026, 12, 31))
    led.add_fact(field="rent_inr", value=1, source_type="interview", period=nov)
    led.add_fact(field="rent_inr", value=2, source_type="interview", period=dec)
    led.add_fact(field="rent_inr", value=3, source_type="interview",
                 period=Period.unknown_period())
    assert len(led.query(field="rent_inr", period=nov)) == 1


def test_shop_sample_pages_are_read_with_stock():
    from ui import demo_case as dc
    from ai.bill_reader import read_document
    docs = dc.sample_docs({"name": "sri sai stores"})
    khata = read_document(docs["Khata page"].read_bytes(), "image/png", "U1", use_recorded=True)
    bill = read_document(docs["Supplier invoice"].read_bytes(), "image/png", "U1", use_recorded=True)
    assert khata["status"] == "ok" and not khata["issues"]
    assert [s["item"] for s in khata["result"]["stock"]][:2] == ["Rice", "Wheat"]
    assert bill["status"] == "ok" and bill["result"]["amount_outstanding_inr"] == 18000
    from ai.bill_reader import khata_analysis
    notes = " ".join(khata_analysis(khata["result"]))
    assert "₹18,850" in notes and "₹5,500" in notes and "Sugar, 68%" in notes
    assert khata_analysis(bill["result"]) == []
