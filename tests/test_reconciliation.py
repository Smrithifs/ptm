"""Tests for deterministic reconciliation: comparability, resolution_status
transitions, separate output lists, no invented monthly figures."""
from datetime import date, timedelta

import pytest

from ai.evidence import EvidenceLedger, Period
from ai.platform_facts import load_merchant_facts
from ai.reconciliation import ReconConfig, run_reconciliation

END = date(2026, 12, 15)


def _merchant(upi_last30=110_000, upi_prior60=180_000):
    """90 days of UPI: last 30 days total `upi_last30`, prior 60 total `upi_prior60`."""
    daily = []
    start = END - timedelta(days=89)
    for i in range(90):
        d = start + timedelta(days=i)
        if i < 60:
            amt = upi_prior60 / 60
        else:
            amt = upi_last30 / 30
        daily.append({"date": d.isoformat(), "amount_inr": round(amt, 2),
                      "txn_count": 5})
    return {"id": "M01", "upi_daily": daily, "repayment_history": []}


def _ledger_with_upi(**kw):
    led = EvidenceLedger("M01")
    load_merchant_facts(led, _merchant(**kw))
    return led


def _declared(led, field, value, status="merchant_declared", **kw):
    return led.add_fact(field=field, value=value, source_type="interview",
                        verification_status=status, **kw)


def _khata(led, credit_total, days=14, start=date(2026, 12, 1)):
    return led.add_fact(field="khata_debit_total_inr", value=credit_total,
                        source_type="khata", verification_status="document_extracted",
                        period=Period(start=start, end=start + timedelta(days=days - 1)))


def _gap_report(led):
    rep = run_reconciliation(led)
    return rep, [d for d in rep.data_inconsistencies
                 if d.type == "unexplained_sales_gap"]


def test_declared_sales_gap_is_open_without_cash_evidence():
    led = _ledger_with_upi()
    _declared(led, "monthly_sales_inr", 200_000)
    rep, gaps = _gap_report(led)
    assert len(gaps) == 1
    g = gaps[0]
    assert g.resolution_status == "open"
    assert g.needs_followup
    assert g.difference == pytest.approx(90_000, abs=2000)
    assert g.compared["observed_range_inr"][1] == pytest.approx(110_000, abs=2000)


def test_gap_becomes_partially_explained_with_partial_khata():
    led = _ledger_with_upi()
    _declared(led, "monthly_sales_inr", 200_000)
    _declared(led, "cash_sales_inr", 90_000)
    _khata(led, 18_750)  # ~40k/month equivalent over 14 days
    rep, gaps = _gap_report(led)
    g = gaps[0]
    assert g.resolution_status == "partially_explained"
    # supported ≈ khata monthly estimate (~40k), unsupported ≈ 50k
    assert g.supported_amount_inr == pytest.approx(40_178, abs=500)
    assert g.unsupported_amount_inr == pytest.approx(90_000 - 40_178, abs=2500)
    # the extrapolation is reported as a labelled derived estimate in the
    # discrepancy — reconciliation never writes it into the ledger
    assert g.compared["khata_monthly_estimate_inr"] == pytest.approx(40_178, abs=500)
    assert g.compared["khata_estimate_is_derived"] is True
    assert led.query(field="khata_monthly_equiv_inr") == []


def test_gap_explained_when_khata_covers_it():
    led = _ledger_with_upi()
    _declared(led, "monthly_sales_inr", 200_000)
    _declared(led, "cash_sales_inr", 90_000)
    _khata(led, 42_000)  # ~90k/month equivalent
    rep, gaps = _gap_report(led)
    assert gaps[0].resolution_status == "explained"
    assert gaps[0].unsupported_amount_inr <= 10_000


def test_rerun_is_pure_and_repeatable():
    led = _ledger_with_upi()
    _declared(led, "monthly_sales_inr", 200_000)
    _khata(led, 18_750)
    n_facts = len(led.all(include_superseded=True))
    run_reconciliation(led)
    run_reconciliation(led)
    # reconciliation must never write derived facts into the ledger
    assert len(led.all(include_superseded=True)) == n_facts
    assert led.query(field="khata_monthly_equiv_inr") == []


def test_declared_below_observed_is_inconsistency_not_fraud():
    led = _ledger_with_upi()
    _declared(led, "monthly_sales_inr", 50_000)  # far below UPI
    rep = run_reconciliation(led)
    types = [d.type for d in rep.data_inconsistencies]
    assert "declared_below_observed" in types
    assert "unexplained_sales_gap" not in types
    text = str(rep.to_dict()).lower()
    assert "fraud" not in text or "not fraud" in text


def test_sales_within_tolerance_no_discrepancy():
    led = _ledger_with_upi()
    _declared(led, "monthly_sales_inr", 115_000)  # within 10% of ~110k
    rep, gaps = _gap_report(led)
    assert gaps == []


def test_invoice_unknown_period_not_monthly_cost():
    led = EvidenceLedger("M01")
    load_merchant_facts(led, _merchant())
    _declared(led, "monthly_sales_inr", 100_000)
    _declared(led, "inventory_purchase_inr", 30_000)
    led.add_fact(field="invoice_total_inr", value=38_000, source_type="supplier_invoice",
                 verification_status="document_extracted",
                 period=Period.unknown_period(), source_ref="doc_inv1")
    rep = run_reconciliation(led)
    assert not any(d.type == "stock_spend_vs_invoice"
                   for d in rep.data_inconsistencies)
    assert any("unknown billing period" in m["reason"]
               for m in rep.missing_information)


def test_invoice_known_period_compared_to_declared_spend():
    led = EvidenceLedger("M01")
    load_merchant_facts(led, _merchant())
    _declared(led, "monthly_sales_inr", 100_000)
    _declared(led, "inventory_purchase_inr", 30_000)
    led.add_fact(field="invoice_total_inr", value=76_000, source_type="supplier_invoice",
                 verification_status="document_extracted",
                 period=Period(start=date(2026, 11, 1), end=date(2026, 11, 30)),
                 source_ref="doc_inv1")
    rep = run_reconciliation(led)
    mism = [d for d in rep.data_inconsistencies if d.type == "stock_spend_vs_invoice"]
    assert len(mism) == 1
    assert mism[0].compared["invoice_monthly_equiv_inr"] == 76_000


def test_declared_dues_vs_invoice_outstanding():
    led = EvidenceLedger("M01")
    _declared(led, "supplier_dues_inr", 40_000)
    led.add_fact(field="invoice_amount_outstanding_inr", value=14_000,
                 source_type="supplier_invoice", verification_status="document_extracted",
                 source_ref="doc_inv1")
    rep = run_reconciliation(led)
    dues = [d for d in rep.data_inconsistencies
            if d.type == "unexplained_supplier_dues"]
    assert len(dues) == 1
    # supplier-dues evidence = invoice outstanding ONLY
    assert dues[0].compared["invoice_outstanding_total_inr"] == 14_000
    assert dues[0].resolution_status == "partially_explained"


def test_khata_outstanding_is_cash_in_hand_never_a_supplier_due():
    """Regression: a khata running balance must not be summed into supplier
    dues evidence. Adding/removing it must not change the dues comparison."""
    def build(with_khata: bool):
        led = EvidenceLedger("M01")
        _declared(led, "supplier_dues_inr", 40_000)
        led.add_fact(field="invoice_amount_outstanding_inr", value=14_000,
                     source_type="supplier_invoice",
                     verification_status="document_extracted",
                     source_ref="doc_inv1")
        khata_id = None
        if with_khata:
            f = led.add_fact(field="khata_outstanding_inr", value=10_000,
                             source_type="khata",
                             verification_status="document_extracted",
                             period=Period(start=date(2026, 12, 1),
                                           end=date(2026, 12, 14)))
            khata_id = f.id
        rep = run_reconciliation(led)
        d = next(d for d in rep.data_inconsistencies
                 if d.type == "unexplained_supplier_dues")
        return d, khata_id

    without, _ = build(False)
    with_khata, khata_id = build(True)
    # identical dues comparison either way — khata balance excluded
    assert without.compared["invoice_outstanding_total_inr"] == \
        with_khata.compared["invoice_outstanding_total_inr"] == 14_000
    assert with_khata.compared["khata_cash_in_hand_inr"] == 10_000
    assert with_khata.compared["khata_is_not_a_supplier_due"] is True
    assert without.difference == with_khata.difference
    # and the khata fact is not cited as dues evidence
    assert khata_id not in with_khata.fact_ids


def test_dues_contradicted_when_documents_show_zero():
    led = EvidenceLedger("M01")
    _declared(led, "supplier_dues_inr", 25_000)
    rep = run_reconciliation(led)
    types = [d.type for d in rep.data_inconsistencies]
    assert "dues_contradicted_by_documents" in types


def test_duplicate_document_flagged():
    led = EvidenceLedger("M01")
    docs = [{"document_id": "doc_new", "status": "duplicate", "duplicate_of": "doc_old",
             "fingerprint": "x", "document_type": "supplier_invoice"}]
    rep = run_reconciliation(led, documents=docs)
    types = [d.type for d in rep.data_inconsistencies]
    assert "duplicate_document" in types


def test_missing_information_and_risks_and_unresolved():
    led = _ledger_with_upi()
    led.add_fact(field="repayment_status", value="missed",
                 source_type="repayment_history", verification_status="source_verified")
    led.add_fact(field="repayment_status", value="late",
                 source_type="repayment_history", verification_status="source_verified")
    _declared(led, "monthly_sales_inr", 100_000)
    rep = run_reconciliation(led)
    fields = {m["field"] for m in rep.missing_information}
    assert "rent_inr" in fields and "wages_inr" in fields
    assert any(r["type"] == "repayment_history" and r["severity"] == "high"
               for r in rep.potential_risks)
    unresolved = {u["field"] for u in rep.unresolved_declarations}
    assert "monthly_sales_inr" in unresolved
    # separate lists — never merged
    assert isinstance(rep.to_dict()["missing_information"], list)
    assert isinstance(rep.to_dict()["potential_risks"], list)
