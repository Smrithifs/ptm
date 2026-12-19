"""Deterministic reconciliation of ledger facts into typed discrepancies.

Only semantically and temporally comparable facts are compared. A declared
"typical month" is normalised against the observed 30-day and 90-day UPI
windows as a range — never against a single point without saying so.

Output is always split into separate lists; nothing is merged into one score:
  data_inconsistencies, missing_information, potential_risks,
  extraction_issues, unresolved_declarations.

Re-running after new facts recomputes everything, so resolution_status moves
(open -> partially_explained -> explained) as evidence arrives.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

from ai.evidence import EvidenceLedger, Fact, Period


@dataclass
class ReconConfig:
    sales_gap_tolerance_pct: float = 10.0     # declared vs observed UPI
    stock_tolerance_pct: float = 20.0        # declared spend vs invoice evidence
    dues_tolerance_pct: float = 15.0         # declared dues vs documents
    invoice_vs_khata_tolerance_pct: float = 20.0
    min_khata_days_for_monthly_estimate: int = 7
    low_confidence_threshold: float = 0.5


@dataclass
class Discrepancy:
    id: str
    type: str
    field: str
    fact_ids: list[str]
    compared: dict[str, Any]
    difference: Optional[float]
    periods: dict[str, Any]
    explanation: str
    resolution_status: str = "open"      # open|partially_explained|explained|unresolvable
    needs_followup: bool = False
    supported_amount_inr: Optional[int] = None
    unsupported_amount_inr: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "type": self.type, "field": self.field,
            "fact_ids": self.fact_ids, "compared": self.compared,
            "difference": self.difference, "periods": self.periods,
            "explanation": self.explanation,
            "resolution_status": self.resolution_status,
            "needs_followup": self.needs_followup,
            "supported_amount_inr": self.supported_amount_inr,
            "unsupported_amount_inr": self.unsupported_amount_inr,
        }


@dataclass
class ReconReport:
    merchant_id: str
    data_inconsistencies: list[Discrepancy] = field(default_factory=list)
    missing_information: list[dict] = field(default_factory=list)
    potential_risks: list[dict] = field(default_factory=list)
    extraction_issues: list[dict] = field(default_factory=list)
    unresolved_declarations: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "merchant_id": self.merchant_id,
            "data_inconsistencies": [d.to_dict() for d in self.data_inconsistencies],
            "missing_information": self.missing_information,
            "potential_risks": self.potential_risks,
            "extraction_issues": self.extraction_issues,
            "unresolved_declarations": self.unresolved_declarations,
        }


# ------------------------------------------------------------------ helpers

def _days(period: Period) -> int:
    if period.unknown or period.start is None or period.end is None:
        return 0
    return (period.end - period.start).days + 1


def _monthly_equiv(fact: Fact) -> Optional[int]:
    """Normalise a windowed fact to a 30-day figure. Returns None for unknown
    periods — an unknown period is never converted into a monthly number."""
    if not isinstance(fact.value, int) or fact.period.unknown:
        return None
    d = _days(fact.period)
    if d <= 0:
        return None
    return int(round(fact.value * 30 / d))


def _latest(ledger: EvidenceLedger, field_name: str,
            statuses: Optional[set] = None) -> Optional[Fact]:
    cands = ledger.query(field=field_name)
    if statuses:
        cands = [f for f in cands if f.verification_status in statuses]
    return cands[-1] if cands else None


def _money_facts(ledger: EvidenceLedger, field_name: str) -> list[Fact]:
    return [f for f in ledger.query(field=field_name)
            if isinstance(f.value, int)]


def khata_monthly_equiv(ledger: EvidenceLedger,
                        min_days: Optional[int] = None
                        ) -> tuple[Optional[int], Optional[Fact]]:
    """Pure helper: monthly-equivalent of khata receipts (debit column = money
    in), or (None, fact) when the covered window is too short. NEVER writes to
    the ledger — callers label the result as a derived estimate themselves."""
    min_days = (min_days if min_days is not None
                else ReconConfig().min_khata_days_for_monthly_estimate)
    facts = _money_facts(ledger, "khata_debit_total_inr")
    if not facts:
        return None, None
    kf = facts[-1]
    kd = _days(kf.period)
    if kd < min_days or not isinstance(kf.value, int):
        return None, kf
    return int(round(kf.value * 30 / kd)), kf


# -------------------------------------------------------------------- rules

def _rule_sales_gap(ledger, report, cfg, seq):
    declared = _latest(ledger, "monthly_sales_inr")
    if declared is None:
        report.missing_information.append(
            {"field": "monthly_sales_inr", "reason": "monthly sales not declared"})
        return
    upi30 = _latest(ledger, "upi_sales_30d_inr")
    upi90 = _latest(ledger, "upi_sales_90d_inr")
    if upi30 is None or upi90 is None:
        report.missing_information.append(
            {"field": "upi_sales", "reason": "insufficient UPI window data to compare"})
        return
    m30 = _monthly_equiv(upi30)
    m90 = _monthly_equiv(upi90)
    if m30 is None or m90 is None:
        return
    lo, hi = min(m30, m90), max(m30, m90)
    baseline = hi  # compare against the stronger observed month-equivalent
    d = declared.value - baseline
    tol_amt = baseline * cfg.sales_gap_tolerance_pct / 100
    if d < -tol_amt:
        # declared sales BELOW observed UPI — an inconsistency, not fraud.
        report.data_inconsistencies.append(Discrepancy(
            id=f"disc_{next(seq)}", type="declared_below_observed",
            field="monthly_sales_inr",
            fact_ids=[declared.id, upi30.id, upi90.id],
            compared={"declared_monthly_inr": declared.value,
                      "upi_30d_monthly_inr": m30, "upi_90d_monthly_inr": m90},
            difference=d, periods={"declared": declared.period.to_dict(),
                                   "upi_30d": upi30.period.to_dict(),
                                   "upi_90d": upi90.period.to_dict()},
            explanation=(f"Declared monthly sales ₹{declared.value:,} are below the "
                         f"observed UPI range ₹{lo:,}–₹{hi:,}. The declaration may "
                         f"be incomplete or the UPI feed may include non-sales inflow."),
            resolution_status="open", needs_followup=True))
        return
    if d <= tol_amt:
        return  # within tolerance: consistent, nothing to report

    # --- gap exists: how much is explained by cash declarations + khata?
    cash = _latest(ledger, "cash_sales_inr")
    # khata debit column = money in (receipts); credit = money out.
    # The monthly equivalent is computed purely for this comparison — it is a
    # labelled derived estimate and is NEVER written back into the ledger.
    khata_est, khata_src = khata_monthly_equiv(
        ledger, cfg.min_khata_days_for_monthly_estimate)
    khata_fact_id = khata_src.id if khata_src else None
    gap = d
    declared_cash = cash.value if cash else 0
    supported = min(gap, declared_cash, khata_est if khata_est is not None else 0)
    unsupported = gap - supported
    tol_amt = gap * cfg.sales_gap_tolerance_pct / 100
    if supported <= tol_amt:
        status = "open"
    elif unsupported <= tol_amt:
        status = "explained"
    else:
        status = "partially_explained"
    fact_ids = [f.id for f in (declared, upi30, upi90, cash) if f]
    if khata_fact_id:
        fact_ids.append(khata_fact_id)
    report.data_inconsistencies.append(Discrepancy(
        id=f"disc_{next(seq)}", type="unexplained_sales_gap",
        field="monthly_sales_inr", fact_ids=fact_ids,
        compared={"declared_monthly_inr": declared.value,
                  "upi_30d_monthly_inr": m30, "upi_90d_monthly_inr": m90,
                  "observed_range_inr": [lo, hi],
                  "declared_cash_monthly_inr": declared_cash or None,
                  "khata_monthly_estimate_inr": khata_est,
                  "khata_estimate_is_derived": khata_est is not None},
        difference=gap,
        periods={"declared": declared.period.to_dict(),
                 "upi_30d": upi30.period.to_dict(),
                 "upi_90d": upi90.period.to_dict()},
        explanation=(f"Declared monthly sales ₹{declared.value:,} exceed the observed "
                     f"UPI range ₹{lo:,}–₹{hi:,} by ₹{gap:,}. "
                     f"Supported by evidence: ₹{supported:,}; unverified remainder: "
                     f"₹{unsupported:,}. Cash above UPI is normal for merchants; "
                     f"this flags an evidence gap, not fraud."),
        resolution_status=status, needs_followup=status != "explained",
        supported_amount_inr=supported, unsupported_amount_inr=unsupported))


def _invoice_docs(ledger) -> dict[str, Fact]:
    """Latest invoice_total fact per source document."""
    docs = {}
    for f in _money_facts(ledger, "invoice_total_inr"):
        docs[f.source_ref] = f
    return docs


def _rule_stock_spend(ledger, report, cfg, seq, documents):
    declared = (_latest(ledger, "inventory_purchase_inr")
                or _latest(ledger, "monthly_stock_cost_inr"))
    inv_docs = _invoice_docs(ledger)
    if declared is None:
        if inv_docs:
            report.missing_information.append(
                {"field": "inventory_purchase_inr",
                 "reason": "stock spend not declared; invoice evidence exists"})
        return
    comparable = []
    unknown_period = []
    for ref, f in inv_docs.items():
        me = _monthly_equiv(f)
        if me is None:
            unknown_period.append(ref)
        else:
            comparable.append((ref, f, me))
    if unknown_period and not comparable:
        report.missing_information.append(
            {"field": "inventory_purchase_inr",
             "reason": (f"{len(unknown_period)} supplier invoice(s) have unknown "
                        f"billing period; they cannot be compared to a monthly "
                        f"stock-spend figure and are NOT treated as monthly cost")})
        return
    for ref, f, me in comparable:
        diff_pct = (declared.value - me) / me * 100 if me else None
        if diff_pct is not None and abs(diff_pct) > cfg.stock_tolerance_pct:
            report.data_inconsistencies.append(Discrepancy(
                id=f"disc_{next(seq)}", type="stock_spend_vs_invoice",
                field="inventory_purchase_inr", fact_ids=[declared.id, f.id],
                compared={"declared_monthly_inr": declared.value,
                          "invoice_monthly_equiv_inr": me,
                          "invoice_period": f.period.to_dict()},
                difference=declared.value - me,
                periods={"declared": declared.period.to_dict(),
                         "invoice": f.period.to_dict()},
                explanation=(f"Declared monthly stock spend ₹{declared.value:,} vs "
                             f"invoice evidence ₹{me:,}/month (±{cfg.stock_tolerance_pct:.0f}% "
                             f"tolerance). The invoice covers a single purchase; the "
                             f"monthly figure assumes the stated period repeats."),
                resolution_status="open", needs_followup=True))
    if not inv_docs:
        report.missing_information.append(
            {"field": "inventory_purchase_inr",
             "reason": "stock spend declared but no supplier invoice evidence"})


def _rule_dues(ledger, report, cfg, seq):
    declared = (_latest(ledger, "supplier_dues_inr")
                or _latest(ledger, "supplier_credit_outstanding_inr"))
    inv_out = {}
    for f in _money_facts(ledger, "invoice_amount_outstanding_inr"):
        inv_out[f.source_ref] = f
    # Supplier-dues evidence = invoice outstanding balances (plus any recorded
    # supplier payments, which reduce them). A khata running balance / outstanding
    # figure is CASH-IN-HAND, not a supplier due, and is never summed here.
    khata_out_f = _latest(ledger, "khata_outstanding_inr")
    doc_total = sum(f.value for f in inv_out.values())
    khata_cash = khata_out_f.value if khata_out_f else 0
    if declared is None:
        if doc_total:
            report.missing_information.append(
                {"field": "supplier_dues_inr",
                 "reason": "invoice evidence shows supplier balances but dues "
                           "not declared"})
        return
    if doc_total == 0:
        report.data_inconsistencies.append(Discrepancy(
            id=f"disc_{next(seq)}", type="dues_contradicted_by_documents",
            field="supplier_dues_inr", fact_ids=[declared.id],
            compared={"declared_dues_inr": declared.value,
                      "document_outstanding_inr": 0},
            difference=declared.value,
            periods={"declared": declared.period.to_dict()},
            explanation=(f"Merchant declares ₹{declared.value:,} supplier dues but no "
                         f"invoice shows any outstanding supplier balance."),
            resolution_status="open", needs_followup=True))
        return
    diff_pct = (declared.value - doc_total) / doc_total * 100 if doc_total else None
    if diff_pct is not None and abs(diff_pct) > cfg.dues_tolerance_pct:
        supported = min(declared.value, doc_total)
        unsupported = declared.value - doc_total
        status = "partially_explained" if supported > 0 else "open"
        report.data_inconsistencies.append(Discrepancy(
            id=f"disc_{next(seq)}", type="unexplained_supplier_dues",
            field="supplier_dues_inr",
            fact_ids=[declared.id] + [f.id for f in list(inv_out.values())[:5]],
            compared={"declared_dues_inr": declared.value,
                      "invoice_outstanding_total_inr": doc_total,
                      "khata_cash_in_hand_inr": khata_cash or None,
                      "khata_is_not_a_supplier_due": True},
            difference=declared.value - doc_total,
            periods={"declared": declared.period.to_dict()},
            explanation=(f"Declared supplier dues ₹{declared.value:,} vs invoice "
                         f"outstanding ₹{doc_total:,}. (Khata balance "
                         f"₹{khata_cash:,} is cash-in-hand, not a supplier due.)"
                         if khata_cash else
                         f"Declared supplier dues ₹{declared.value:,} vs invoice "
                         f"outstanding ₹{doc_total:,}."),
            resolution_status=status, needs_followup=True,
            supported_amount_inr=max(supported, 0),
            unsupported_amount_inr=max(unsupported, 0)))


def _rule_duplicates(ledger, report, seq, documents):
    seen = {}
    for f in _money_facts(ledger, "invoice_total_inr"):
        key = f.source_ref
        if key in seen:
            report.data_inconsistencies.append(Discrepancy(
                id=f"disc_{next(seq)}", type="conflicting_invoice_facts",
                field="invoice_total_inr", fact_ids=[seen[key].id, f.id],
                compared={"first_inr": seen[key].value, "second_inr": f.value},
                difference=f.value - seen[key].value,
                periods={"first": seen[key].period.to_dict(),
                         "second": f.period.to_dict()},
                explanation="Two invoice-total facts share a document reference.",
                resolution_status="open", needs_followup=True))
        seen[key] = f
    for doc in documents or []:
        if doc.get("status") == "duplicate":
            report.data_inconsistencies.append(Discrepancy(
                id=f"disc_{next(seq)}", type="duplicate_document",
                field="document", fact_ids=[],
                compared={"document_id": doc.get("document_id"),
                          "duplicate_of": doc.get("duplicate_of"),
                          "fingerprint": doc.get("fingerprint")},
                difference=None, periods={},
                explanation=(f"Document {doc.get('document_id')} looks like a duplicate "
                             f"of {doc.get('duplicate_of')} (same vendor, number, "
                             f"total and date)."),
                resolution_status="open", needs_followup=True))


def _rule_missing_and_risks(ledger, report, documents):
    # essential evidence for capacity
    checks = [
        ("monthly_sales_inr", "monthly sales declaration"),
        ("cash_sales_inr", "cash sales declaration (may be 'don't know')"),
        ("inventory_purchase_inr", "monthly stock/inventory spend"),
        ("rent_inr", "rent"),
        ("wages_inr", "wages"),
        ("utilities_inr", "utilities"),
    ]
    for fname, label in checks:
        if fname == "inventory_purchase_inr":
            present = (_latest(ledger, "inventory_purchase_inr")
                       or _latest(ledger, "monthly_stock_cost_inr"))
        else:
            present = _latest(ledger, fname)
        if present is None:
            report.missing_information.append(
                {"field": fname, "reason": f"{label} not yet provided"})
    if _latest(ledger, "upi_sales_90d_inr") is None:
        report.missing_information.append(
            {"field": "upi_sales", "reason": "no UPI sales data available"})
    for doc in documents or []:
        if doc.get("document_type") == "supplier_invoice" and \
                (doc.get("result") or {}).get("period", {}).get("unknown"):
            report.missing_information.append(
                {"field": "invoice_period",
                 "reason": f"invoice {doc.get('document_id')} has no stated billing "
                           f"period; it is a single purchase, not a monthly cost"})
        if doc.get("status") == "needs_verification":
            report.extraction_issues.append(
                {"document_id": doc.get("document_id"),
                 "issues": doc.get("issues", []),
                 "confidence": doc.get("confidence")})
    for f in ledger.all():
        if f.extraction_confidence is not None and \
                f.extraction_confidence < 0.5:
            report.extraction_issues.append(
                {"fact_id": f.id, "field": f.field,
                 "confidence": f.extraction_confidence,
                 "reason": "low extraction confidence; needs human verification"})
        if f.verification_status == "contradictory":
            report.extraction_issues.append(
                {"fact_id": f.id, "field": f.field,
                 "reason": "fact marked contradictory"})
    # potential risks from repayment records
    late = sum(1 for f in ledger.query(field="repayment_status")
               if f.value == "late")
    missed = sum(1 for f in ledger.query(field="repayment_status")
                 if f.value == "missed")
    if late or missed:
        report.potential_risks.append({
            "type": "repayment_history",
            "severity": "high" if missed else "medium",
            "reason": f"Past 12 months: {late} late and {missed} missed instalment(s).",
            "fact_ids": [f.id for f in ledger.query(field="repayment_status")
                         if f.value in {"late", "missed"}]})
    # unresolved declarations: merchant-declared facts with no corroboration
    declared_fields = ["monthly_sales_inr", "cash_sales_inr", "other_digital_sales_inr",
                       "inventory_purchase_inr", "monthly_stock_cost_inr", "rent_inr",
                       "wages_inr", "utilities_inr", "other_opex_inr", "supplier_dues_inr",
                       "receivables_inr", "existing_debt_inr", "supplier_credit_days",
                       "requested_amount_inr"]
    for fname in declared_fields:
        f = _latest(ledger, fname)
        if f is not None and f.verification_status == "merchant_declared":
            report.unresolved_declarations.append({
                "field": fname, "fact_id": f.id, "value": f.value,
                "reason": "self-reported; not corroborated by documents or platform data"})


# -------------------------------------------------------------------- main

def run_reconciliation(ledger: EvidenceLedger,
                       config: Optional[ReconConfig] = None,
                       documents: Optional[list[dict]] = None) -> ReconReport:
    cfg = config or ReconConfig()
    report = ReconReport(merchant_id=ledger.merchant_id)
    seq = itertools.count(1)
    _rule_sales_gap(ledger, report, cfg, seq)
    _rule_stock_spend(ledger, report, cfg, seq, documents)
    _rule_dues(ledger, report, cfg, seq)
    _rule_duplicates(ledger, report, seq, documents)
    _rule_missing_and_risks(ledger, report, documents)
    return report
