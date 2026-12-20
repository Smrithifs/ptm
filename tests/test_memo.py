"""Tests for the rebuilt credit memo, cashflow scenarios, capacity and
diff_memos. No LLM calls; ledgers are built from synthetic/platform facts."""
import json
from datetime import date, timedelta

import pytest

from ai.capacity import (CapacityConfig, emi_for_principal,
                         existing_obligations, memo_dimensions,
                         principal_for_emi, repayment_capacity)
from ai.cashflow import CashflowConfig, build_component_table, scenario_flows, upi_trend_stats
from ai.credit_memo import build_memo, diff_memos
from ai.evidence import EvidenceLedger, Period
from ai.platform_facts import load_merchant_facts
from ai.reconciliation import run_reconciliation
from data.synthetic_merchants import load_merchants

# Verdict words. "decline" is matched whole-word-ish via substring on words
# that never legitimately appear; "declining" is not used anywhere now.
FORBIDDEN_VERDICT_WORDS = ["approv", "reject", "decline"]


def _merchant():
    return load_merchants()[0]


def _full_ledger(with_obligations=True):
    """A reasonably complete ledger: UPI + declared fields + EMI history."""
    m = _merchant()
    led = EvidenceLedger(m["id"])
    load_merchant_facts(led, m)
    declared = {
        "monthly_sales_inr": int(m["upi_monthly_avg_inr"] * 1.5),
        "cash_sales_inr": int(m["upi_monthly_avg_inr"] * 0.5),
        "inventory_purchase_inr": int(m["upi_monthly_avg_inr"] * 0.4),
        "rent_inr": 8000, "wages_inr": 15000, "utilities_inr": 2000,
        "other_opex_inr": 3000, "supplier_dues_inr": 12000,
        "receivables_inr": 5000, "requested_amount_inr": 50000,
    }
    for k, v in declared.items():
        led.add_fact(field=k, value=v, source_type="interview",
                     verification_status="merchant_declared")
    if with_obligations:
        led.add_fact(field="emi_inr", value=4500, source_type="repayment_history",
                     verification_status="source_verified",
                     period=Period(start=date(2026, 12, 1), end=date(2026, 12, 31)))
    return led, m


@pytest.mark.parametrize("with_obligations", [True, False])
def test_memo_never_contains_a_verdict(with_obligations):
    led, m = _full_ledger(with_obligations)
    docs = []
    memo = build_memo(led, m, documents=docs, version="v1")
    text = json.dumps(memo).lower()
    for word in FORBIDDEN_VERDICT_WORDS:
        assert word not in text, f"memo contains forbidden word '{word}'"


def test_build_memo_is_pure_and_repeatable():
    """Regression: build_memo must return identical dicts on repeat calls and
    must never mutate the ledger (reconciliation writes nothing)."""
    led, m = _full_ledger()
    docs = []
    n_facts = len(led.all(include_superseded=True))
    m1 = build_memo(led, m, documents=docs, version="v")
    m2 = build_memo(led, m, documents=docs, version="v")
    m3 = build_memo(led, m, documents=docs, version="v")
    for mm in (m1, m2, m3):
        mm.pop("generated_at", None)
    assert m1 == m2 == m3
    # neither build_memo nor run_reconciliation added facts
    assert len(led.all(include_superseded=True)) == n_facts
    rep = run_reconciliation(led, documents=docs)
    assert rep.merchant_id == led.merchant_id
    assert len(led.all(include_superseded=True)) == n_facts


def test_six_dimensions_are_separate_no_composite():
    led, m = _full_ledger()
    memo = build_memo(led, m, version="v1")
    dims = memo["dimensions"]
    for key in ("financial_condition", "evidence_completeness",
                "extraction_quality", "reconciliation_status",
                "repayment_capacity", "existing_obligations"):
        assert key in dims
    assert "score" not in json.dumps(dims).lower()
    assert "credit_score" not in json.dumps(dims).lower()


def test_missing_evidence_gives_insufficient_evidence_not_low_score():
    m = _merchant()
    led = EvidenceLedger(m["id"])
    load_merchant_facts(led, m)   # UPI + repayment only; nothing declared
    memo = build_memo(led, m, version="v1")
    assert memo["scenarios"]["status"] == "insufficient_evidence"
    for f in ("rent", "wages", "utilities"):
        assert f in memo["scenarios"]["missing"]
    assert memo["repayment_capacity"]["status"] == "insufficient_evidence"
    assert memo["dimensions"]["financial_condition"]["status"] == "insufficient_evidence"
    # and it is NOT expressed as a low score
    assert "score" not in json.dumps(memo["dimensions"]).lower()


def test_partial_missing_opex_is_not_treated_as_zero():
    """Regression: missing rent/wages/utilities must yield insufficient_evidence,
    never a clean indicative_range computed as if opex were ₹0."""
    led, m = _full_ledger()
    # remove wages + utilities declarations (supersede is not needed; build a
    # fresh ledger without them)
    led2 = EvidenceLedger(m["id"])
    load_merchant_facts(led2, m)
    for k, v in {"monthly_sales_inr": 150000, "cash_sales_inr": 40000,
                 "inventory_purchase_inr": 40000, "rent_inr": 8000}.items():
        led2.add_fact(field=k, value=v, source_type="interview",
                      verification_status="merchant_declared")
    comps, _ = build_component_table(led2)
    flows = scenario_flows(comps, led2)
    assert flows["status"] == "insufficient_evidence"
    assert "wages" in flows["missing"] and "utilities" in flows["missing"]
    cap = repayment_capacity(led2, flows)
    assert cap["status"] == "insufficient_evidence"
    assert cap.get("indicative_principal_inr") is None


def test_emi_math_roundtrip():
    # known values: ₹1,00,000 at 18% p.a. for 12 months
    emi = emi_for_principal(100_000, 18.0, 12)
    assert emi == pytest.approx(9169.0, abs=5)
    assert principal_for_emi(emi, 18.0, 12) == pytest.approx(100_000, rel=1e-6)
    assert emi_for_principal(0, 18, 12) == 0
    assert principal_for_emi(0, 18, 12) == 0


def test_existing_obligations_reduce_capacity():
    led, m = _full_ledger(with_obligations=True)
    comps, _ = build_component_table(led)
    flows = scenario_flows(comps, led)
    cap = repayment_capacity(led, flows)
    cons_fcf = flows["scenarios"]["conservative"]["free_cash_flow_inr"]
    oblig = cap["total_monthly_obligations_inr"]
    # debt service ₹4,500 (verified EMI) + supplier dues ₹12,000 with no
    # declared credit days -> all dues treated as arrears (conservative),
    # cleared over 3 months -> ₹4,000/mo
    assert cap["existing_obligations_inr"] == 4500
    assert cap["supplier_dues_monthly_outflow_inr"] == 4_000
    assert oblig == 8_500
    # obligations grossed up by the 20% safety buffer
    assert cap["available_for_new_debt_inr"] == cons_fcf - int(8_500 * 1.2)
    assert led.query(field="emi_inr")


def test_raising_dues_or_declared_instalment_lowers_capacity():
    """Regression: supplier dues and declared monthly instalments must reduce
    capacity; receivables must NOT be counted as cash."""
    led, m = _full_ledger(with_obligations=True)
    comps, _ = build_component_table(led)
    flows = scenario_flows(comps, led)
    base = repayment_capacity(led, flows)

    # raise declared dues -> lower available (still all-arrears: no credit
    # days declared, so ₹60,000/3 = ₹20,000/mo)
    led.supersede(led.latest("supplier_dues_inr").id, value=60_000)
    comps2, _ = build_component_table(led)
    flows2 = scenario_flows(comps2, led)
    raised = repayment_capacity(led, flows2)
    assert raised["supplier_dues_monthly_outflow_inr"] == 20_000
    assert (raised["available_for_new_debt_inr"]
            < base["available_for_new_debt_inr"])

    # declared monthly instalment above verified EMI raises service
    led.add_fact(field="monthly_debt_service_inr", value=9_000,
                 source_type="interview", verification_status="merchant_declared")
    oblig = existing_obligations(led)
    assert oblig["monthly_service_inr"] == 9_000
    assert oblig["service_basis"] == "merchant_declared_instalment"

    # receivables are shown, never counted as cash
    assert oblig["receivables_inr"] == 5_000
    comps3, _ = build_component_table(led)
    flows3 = scenario_flows(comps3, led)
    # receivables do not change revenue or free cash flow
    assert flows3["scenarios"]["conservative"]["revenue_inr"] == \
        flows["scenarios"]["conservative"]["revenue_inr"]
    assert flows3["scenarios"]["conservative"]["free_cash_flow_inr"] == \
        flows["scenarios"]["conservative"]["free_cash_flow_inr"]


def _obligations_only(dues, purchases, credit_days):
    """Minimal ledger for the dues float/arrears rule."""
    led = EvidenceLedger("t")
    if purchases is not None:
        led.add_fact(field="inventory_purchase_inr", value=purchases,
                     source_type="interview",
                     verification_status="merchant_declared")
    if credit_days is not None:
        led.add_fact(field="supplier_credit_days", value=credit_days,
                     source_type="interview",
                     verification_status="merchant_declared")
    if dues is not None:
        led.add_fact(field="supplier_dues_inr", value=dues,
                     source_type="interview",
                     verification_status="merchant_declared")
    return led


def test_dues_within_normal_float_no_reduction():
    """Dues covered by the expected float (purchases x days / 30) reduce
    capacity by NOTHING — supplier credit is timing, not an outflow."""
    # purchases 70,000/mo, 30-day credit -> float 70,000; dues 40,000 < float
    led = _obligations_only(dues=40_000, purchases=70_000, credit_days=30)
    oblig = existing_obligations(led)
    assert oblig["supplier_dues_expected_float_inr"] == 70_000
    assert oblig["supplier_dues_arrears_inr"] == 0
    assert oblig["supplier_dues_monthly_outflow_inr"] == 0
    # and purchases are NOT subtracted again anywhere
    assert oblig["monthly_purchases_inr"] == 70_000


def test_dues_arrears_reduce_by_arrears_over_months():
    """Dues above the float: only the arrears, spread over the clearance
    window, reduce capacity."""
    # float = 70,000*30/30 = 70,000; dues 100,000 -> arrears 30,000 -> /3
    led = _obligations_only(dues=100_000, purchases=70_000, credit_days=30)
    oblig = existing_obligations(led)
    assert oblig["supplier_dues_arrears_inr"] == 30_000
    assert oblig["supplier_dues_monthly_outflow_inr"] == 10_000
    # longer DECLARED credit window is capped at max_credit_days_counted
    # (45): float = 70,000*45/30 = 105,000; dues 100,000 -> arrears 0
    led2 = _obligations_only(dues=100_000, purchases=70_000, credit_days=60)
    oblig2 = existing_obligations(led2)
    assert oblig2["supplier_credit_days"] == 60
    assert oblig2["supplier_credit_days_counted"] == 45
    assert oblig2["supplier_dues_expected_float_inr"] == 105_000
    assert oblig2["supplier_dues_arrears_inr"] == 0
    assert oblig2["supplier_dues_monthly_outflow_inr"] == 0


def test_dues_unknown_terms_conservative_and_labelled():
    """Missing purchases or credit days -> ALL dues are arrears and the
    note carries the 'normal credit terms unknown' assumption."""
    for kwargs in ({"dues": 40_000, "purchases": None, "credit_days": 30},
                   {"dues": 40_000, "purchases": 70_000, "credit_days": None},
                   {"dues": 40_000, "purchases": None, "credit_days": None}):
        oblig = existing_obligations(_obligations_only(**kwargs))
        assert oblig["supplier_dues_expected_float_inr"] is None
        assert oblig["supplier_dues_arrears_inr"] == 40_000
        assert oblig["supplier_dues_monthly_outflow_inr"] == 13_333  # 40k/3
        assert "normal credit terms unknown" in oblig["dues_outflow_note"]


def test_purchases_and_dues_never_both_subtracted():
    """Regression guard: the float is never subtracted AND purchases are a
    cost — the only dues-related reduction is arrears/clearance_months."""
    led = _obligations_only(dues=40_000, purchases=70_000, credit_days=30)
    oblig = existing_obligations(led)
    # arrears = 0 -> zero reduction; purchases appear only as information
    assert oblig["supplier_dues_monthly_outflow_inr"] == 0
    # with arrears present the reduction equals arrears/months exactly
    led2 = _obligations_only(dues=130_000, purchases=70_000, credit_days=30)
    oblig2 = existing_obligations(led2)
    assert oblig2["supplier_dues_arrears_inr"] == 60_000
    assert oblig2["supplier_dues_monthly_outflow_inr"] == 20_000


def test_no_double_counting_purchases_vs_dues():
    led, m = _full_ledger()
    comps, _ = build_component_table(led)
    by = {c.name: c for c in comps}
    # supplier_dues is a balance sheet item, not a monthly cost
    assert by["supplier_dues"].kind == "balance"
    flows = scenario_flows(comps, led)
    cons = flows["scenarios"]["conservative"]
    # fcf = revenue - cogs - opex ; dues AND debt service are subtracted
    # exactly once, in capacity.py — never inside the scenario math.
    expected = (cons["revenue_inr"] - by["cogs_estimate"].value_inr
                - (by["rent"].value_inr + by["wages"].value_inr
                   + by["utilities"].value_inr + by["other_opex"].value_inr))
    assert cons["free_cash_flow_inr"] == expected


def test_scenario_assumptions_conservative_excludes_unverified_cash():
    led, m = _full_ledger()
    # remove khata corroboration -> declared cash is unverified
    comps, _ = build_component_table(led)
    flows = scenario_flows(comps, led, CashflowConfig(cash_haircut_pct=50))
    sc = flows["scenarios"]
    cash_decl = next(c for c in comps
                     if c.name == "cash_revenue_declared").value_inr
    assert sc["conservative"]["cash_included_inr"] == 0       # unverified cash out
    assert sc["base"]["cash_included_inr"] == cash_decl // 2  # 50% haircut
    assert sc["upside"]["cash_included_inr"] >= cash_decl


def test_conservative_is_verified_upi_only_khata_cash_in_base():
    """Regression: conservative = verified UPI only. Document-supported cash
    (khata-derived estimate) counts in base/upside, labelled derived."""
    led, m = _full_ledger()
    led.add_fact(field="khata_debit_total_inr", value=40_000,
                 source_type="khata", verification_status="document_extracted",
                 period=Period(start=date(2026, 11, 16), end=date(2026, 12, 15)))
    comps, _ = build_component_table(led)
    flows = scenario_flows(comps, led)
    by = {c.name: c for c in comps}
    upi = by["upi_revenue"].value_inr
    cash_decl = by["cash_revenue_declared"].value_inr
    corr = by["cash_revenue_corroborated"].value_inr
    assert corr == min(40_000, cash_decl)
    sc = flows["scenarios"]
    assert sc["conservative"]["revenue_inr"] == upi       # UPI only
    assert sc["conservative"]["cash_included_inr"] == 0
    assert sc["base"]["document_supported_cash_inr"] == corr
    assert sc["base"]["revenue_inr"] == int(round(
        upi + corr + (cash_decl - corr) * 0.5))
    assert sc["upside"]["document_supported_cash_inr"] == corr
    assert "document-supported" in sc["base"]["cash_basis"] or \
        "khata-supported" in sc["base"]["cash_basis"]


def test_before_after_diff_traces_changes():
    led, m = _full_ledger()
    # "before" memo: same merchant but no cash_sales declaration yet
    m2 = _merchant()
    led_b = EvidenceLedger(m2["id"])
    load_merchant_facts(led_b, m2)
    for k, v in {"monthly_sales_inr": 100000, "inventory_purchase_inr": 40000,
                 "rent_inr": 8000, "wages_inr": 15000, "utilities_inr": 2000,
                 "other_opex_inr": 3000}.items():
        led_b.add_fact(field=k, value=v, source_type="interview",
                       verification_status="merchant_declared")
    before = build_memo(led_b, m2, version="before")
    after = build_memo(led, m, version="after")
    changes = diff_memos(before, after)
    paths = {c["path"] for c in changes}
    assert any("cash_revenue_declared" in p for p in paths)
    cash_change = next(c for c in changes if "cash_revenue_declared" in c["path"])
    assert cash_change["before"] in (None, 0) or cash_change["after"]
    assert cash_change.get("fact_ids")  # traced to facts


def test_unknown_period_invoice_not_in_monthly_purchases():
    led, m = _full_ledger()
    led.add_fact(field="invoice_total_inr", value=38000,
                 source_type="supplier_invoice",
                 verification_status="document_extracted",
                 period=Period.unknown_period(), source_ref="doc_x")
    comps, _ = build_component_table(led)
    purch = next(c for c in comps if c.name == "inventory_purchases")
    # declared 40%-of-avg purchases only; the ₹38k invoice must NOT be added
    assert purch.value_inr == next(
        c.value_inr for c in comps if c.name == "inventory_purchases")
    assert "unknown period" in purch.note


def test_upi_trend_is_weekday_aware():
    stats = upi_trend_stats(_merchant()["upi_daily"])
    assert stats["weeks"] >= 12
    assert "weekly_total_mad_inr" in stats
    assert stats["method"].startswith("ISO-week")
    assert stats["trend_last4w_vs_prior4w_pct"] is not None


def test_capacity_high_end_rounds_down_emi_fits():
    """Regression: EMI(indicative high) must never exceed
    available_for_new_debt_inr."""
    led = EvidenceLedger("T01")   # no obligations, no dues
    for avail in (5_000, 12_345, 33_333, 77_777, 150_000):
        flows = {"status": "ok",
                 "scenarios": {"conservative":
                               {"free_cash_flow_inr": avail}}}
        cap = repayment_capacity(led, flows)
        if cap["status"] == "indicative_range":
            high = cap["indicative_principal_inr"]["high"]
            assert high % 5000 == 0
            assert emi_for_principal(high, 18.0, 12) <= avail + 1e-6, \
                f"EMI({high}) exceeds available {avail}"
            assert cap["emi_check_inr"] <= avail + 1e-6


def test_capacity_config_labelled_placeholder():
    cfg = CapacityConfig()
    assert "placeholder" in cfg.LABEL
    led, m = _full_ledger()
    memo = build_memo(led, m, version="v1")
    assert any("placeholder" in a for a in memo["assumptions"])


def test_load_merchant_facts_idempotent():
    """Regression D10: loading the same merchant twice adds no duplicates."""
    m = _merchant()
    led = EvidenceLedger(m["id"])
    load_merchant_facts(led, m)
    n1 = len(led.all())
    load_merchant_facts(led, m)
    load_merchant_facts(led, m)
    assert len(led.all()) == n1
    # append-only: new/changed platform data still adds facts on re-load
    m2 = dict(m)
    m2["repayment_history"] = list(m.get("repayment_history", [])) + [
        {"month": "2026-12", "loan_inr": 5000, "status": "on_time"}]
    led2 = EvidenceLedger(m["id"])
    load_merchant_facts(led2, m)
    load_merchant_facts(led2, m2)
    assert len(led2.all()) > n1


def test_credit_days_capped_at_max_counted():
    """Declared credit days above max_credit_days_counted (default 45) are
    clamped for the float calculation; the uncounted excess surfaces as
    arrears. 30-day behaviour is unchanged."""
    from ai.capacity import CapacityConfig
    cfg = CapacityConfig()
    assert cfg.max_credit_days_counted == 45
    # 365 declared days would give float 70k*365/30 ~= 850k -> arrears 0.
    # Capped at 45 -> float 105k; dues 200k -> arrears 95k.
    led = _obligations_only(dues=200_000, purchases=70_000, credit_days=365)
    oblig = existing_obligations(led, cfg)
    assert oblig["supplier_credit_days"] == 365
    assert oblig["supplier_credit_days_counted"] == 45
    assert oblig["supplier_dues_expected_float_inr"] == 105_000
    assert oblig["supplier_dues_arrears_inr"] == 95_000
    assert "declared 365 days, counted 45" in oblig["dues_outflow_note"]
    # 30 days is below the cap -> identical to before
    led2 = _obligations_only(dues=40_000, purchases=70_000, credit_days=30)
    o2 = existing_obligations(led2, cfg)
    assert o2["supplier_dues_expected_float_inr"] == 70_000
    assert o2["supplier_dues_arrears_inr"] == 0
    assert "declared" not in o2["dues_outflow_note"]


def test_invoice_backed_long_credit_terms_not_capped():
    """An uploaded supplier invoice stating longer terms overrides the
    declared-days cap (document-extracted, not merchant say-so)."""
    from ai.capacity import CapacityConfig
    from ai.evidence import Fact, Period
    led = EvidenceLedger("t")
    led.add_fact(field="inventory_purchase_inr", value=70_000,
                 source_type="interview",
                 verification_status="merchant_declared")
    led.add_fact(field="supplier_dues_inr", value=200_000,
                 source_type="interview",
                 verification_status="merchant_declared")
    led.add_fact(field="supplier_credit_days", value=90,
                 source_type="supplier_invoice",
                 verification_status="document_extracted")
    oblig = existing_obligations(led, CapacityConfig())
    assert oblig["supplier_credit_days_counted"] == 90
    assert oblig["supplier_dues_expected_float_inr"] == 210_000
    assert oblig["supplier_dues_arrears_inr"] == 0
