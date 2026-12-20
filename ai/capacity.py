"""Repayment-capacity estimate and the six separate memo dimensions.

Capacity = conservative monthly free cash flow, minus existing obligations,
with a configurable safety buffer (DSCR-style), converted to an illustrative
principal via the standard EMI formula. ALL defaults live in CapacityConfig and
are labelled "illustrative placeholders, not lender policy".

The output is an indicative range or "insufficient_evidence" — never an offer.
There is no composite credit score; the six dimensions stay separate.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from ai.cashflow import Component
from ai.evidence import EvidenceLedger
from ai.reconciliation import ReconReport, _latest


@dataclass
class CapacityConfig:
    safety_buffer_pct: float = 20.0     # headroom over existing obligations
    annual_rate_pct: float = 18.0       # illustrative interest rate
    tenure_months: int = 12             # illustrative tenure
    indicative_low_factor: float = 0.7  # low end of the indicative principal range
    dues_clearance_months: int = 3      # months allowed to clear supplier arrears
    max_credit_days_counted: int = 45   # declared days above this are clamped
                                        # for the float calc (implausible terms)
    LABEL: str = "illustrative placeholders, not lender policy"


def emi_for_principal(principal_inr: float, annual_rate_pct: float,
                      tenure_months: int) -> float:
    """Standard EMI: P*r(1+r)^n / ((1+r)^n - 1), r = annual/12."""
    if principal_inr <= 0 or tenure_months <= 0:
        return 0.0
    r = annual_rate_pct / 100 / 12
    if r == 0:
        return principal_inr / tenure_months
    f = (1 + r) ** tenure_months
    return principal_inr * r * f / (f - 1)


def principal_for_emi(emi_inr: float, annual_rate_pct: float,
                      tenure_months: int) -> float:
    """Invert the EMI formula: largest principal whose EMI fits `emi_inr`."""
    if emi_inr <= 0 or tenure_months <= 0:
        return 0.0
    r = annual_rate_pct / 100 / 12
    if r == 0:
        return emi_inr * tenure_months
    f = (1 + r) ** tenure_months
    return emi_inr * (f - 1) / (r * f)


def _floor5k(x: float) -> int:
    """Round DOWN to a ₹5,000 step — the indicative range must never promise
    a principal whose EMI exceeds the available monthly amount."""
    return int(x // 5000.0) * 5000


def existing_obligations(ledger: EvidenceLedger,
                         config: Optional["CapacityConfig"] = None
                         ) -> dict[str, Any]:
    """Monthly obligations that MUST reduce capacity:

    - debt service: the larger of the platform-verified EMI (repayment
      records) and the merchant-declared total monthly instalment
      (`monthly_debt_service_inr`). When both exist we take the larger so a
      single loan is never double-counted but extra declared burden is not
      understated. `existing_debt_inr` is a TOTAL outstanding balance, not an
      instalment, and is never subtracted monthly.
    - supplier arrears: in steady state supplier credit is TIMING, not an
      extra outflow — monthly purchases already carry the cost. The normal
      float is expected_float = monthly_purchases x credit_days / 30 and
      only the excess of dues over that float is arrears:
          arrears = max(0, dues - expected_float)
          monthly_reduction = arrears / dues_clearance_months
      If purchases or credit days are unknown, ALL dues are treated as
      arrears (conservative) and the result is labelled
      "assumption: normal credit terms unknown". The float itself is
      never subtracted — purchases are already a cost.
    """
    cfg = config or CapacityConfig()
    emi_facts = ledger.query(field="emi_inr")
    latest_emi = emi_facts[-1] if emi_facts else None
    verified_service = latest_emi.value if latest_emi else 0
    declared_service_f = _latest(ledger, "monthly_debt_service_inr")
    declared_service = (declared_service_f.value
                        if declared_service_f else 0)
    service = max(verified_service, declared_service)
    if service == 0:
        service_basis = "none"
    elif verified_service >= declared_service:
        service_basis = "verified_repayment_records"
    else:
        service_basis = "merchant_declared_instalment"

    # --- supplier dues -> monthly outflow -------------------------------
    dues_f = (_latest(ledger, "supplier_dues_inr")
              or _latest(ledger, "supplier_credit_outstanding_inr"))
    dues_source = "merchant_declared"
    dues_fact_ids: list[str] = []
    if dues_f is not None:
        dues_value = dues_f.value
        dues_fact_ids = [dues_f.id]
    else:
        doc_out_facts = [f for f in ledger.query(
            field="invoice_amount_outstanding_inr")
            if isinstance(f.value, int)]
        dues_value = sum(f.value for f in doc_out_facts)
        dues_source = "invoice_documents"
        dues_fact_ids = [f.id for f in doc_out_facts]
    credit_f = _latest(ledger, "supplier_credit_days")
    declared_days = credit_f.value if credit_f else None
    # Plausibility cap: merchant-DECLARED credit days above
    # max_credit_days_counted are clamped for the float calculation —
    # anything beyond the cap cannot justify extra float and surfaces as
    # arrears instead. Document-extracted terms (an uploaded supplier
    # invoice stating longer terms) are evidence, not say-so, and are NOT
    # capped.
    doc_backed_days = credit_f is not None and credit_f.source_type in {
        "supplier_invoice", "khata", "uploaded_statement", "derived"}
    if declared_days is not None and declared_days > cfg.max_credit_days_counted \
            and not doc_backed_days:
        counted_days = cfg.max_credit_days_counted
        days_clamped = True
    else:
        counted_days = declared_days
        days_clamped = False
    credit_days = counted_days
    purch_f = (_latest(ledger, "inventory_purchase_inr")
               or _latest(ledger, "monthly_stock_cost_inr"))
    monthly_purchases = purch_f.value if purch_f else None
    if dues_value:
        terms_known = (credit_days is not None and monthly_purchases is not None)
        if terms_known:
            expected_float = monthly_purchases * credit_days / 30
            arrears = max(0, dues_value - expected_float)
            clamp_txt = (f"declared {declared_days} days, counted "
                         f"{counted_days} (cap {cfg.max_credit_days_counted}); "
                         if days_clamped else "")
            float_note = (f"{clamp_txt}normal float ~₹{expected_float:,.0f} "
                          f"(₹{monthly_purchases:,}/mo purchases x "
                          f"{credit_days}-day credit / 30)")
        else:
            expected_float = None
            arrears = dues_value
            float_note = ("assumption: normal credit terms unknown — all "
                          "outstanding dues treated as arrears (conservative).")
        dues_outflow = int(round(arrears / cfg.dues_clearance_months)) \
            if arrears else 0
        dues_note = (f"supplier dues ₹{dues_value:,}; {float_note}; "
                     f"arrears ₹{arrears:,.0f} cleared over "
                     f"{cfg.dues_clearance_months} months -> "
                     f"~₹{dues_outflow:,}/month reduction.")
    else:
        expected_float = arrears = None
        dues_outflow, dues_note = 0, ""

    late = sum(1 for f in ledger.query(field="repayment_status")
               if f.value == "late")
    missed = sum(1 for f in ledger.query(field="repayment_status")
                 if f.value == "missed")
    declared_debt = _latest(ledger, "existing_debt_inr")
    receivables = _latest(ledger, "receivables_inr")
    return {
        "monthly_service_inr": service,
        "service_basis": service_basis,
        "verified_monthly_service_inr": verified_service,
        "declared_monthly_instalment_inr": declared_service,
        "monthly_service_source": ("repayment_records" if verified_service
                                   else "merchant_declared" if declared_service
                                   else None),
        "fact_ids": ([f.id for f in (latest_emi, declared_service_f) if f]
                     + dues_fact_ids),
        "declared_existing_debt_inr": declared_debt.value if declared_debt else None,
        "declared_debt_fact_id": declared_debt.id if declared_debt else None,
        "supplier_dues_monthly_outflow_inr": dues_outflow,
        "supplier_dues_value_inr": dues_value or None,
        "supplier_dues_source": dues_source if dues_value else None,
        "supplier_credit_days": declared_days,
        "supplier_credit_days_counted": counted_days,
        "supplier_credit_days_clamped": days_clamped,
        "monthly_purchases_inr": monthly_purchases,
        "supplier_dues_expected_float_inr": (
            int(round(expected_float)) if expected_float is not None else None),
        "supplier_dues_arrears_inr": (
            int(round(arrears)) if arrears is not None else None),
        "dues_clearance_months": cfg.dues_clearance_months,
        "dues_outflow_note": dues_note,
        "receivables_inr": receivables.value if receivables else None,
        "receivables_note": ("Receivables are shown for information only; they "
                             "are NOT counted as cash available for debt service."),
        "late_count_12m": late,
        "missed_count_12m": missed,
        "note": ("Declared outstanding debt (`existing_debt_inr`) is a total "
                 "balance, not an instalment — it is reported, never "
                 "subtracted monthly. Monthly debt service uses the larger of "
                 "verified EMI and declared instalment; supplier credit is "
                 "timing — only arrears above the normal float reduce "
                 "capacity, spread over the clearance window."),
    }


def repayment_capacity(ledger: EvidenceLedger, flows: dict[str, Any],
                       config: Optional[CapacityConfig] = None) -> dict[str, Any]:
    cfg = config or CapacityConfig()
    if flows.get("status") != "ok":
        return {"status": "insufficient_evidence",
                "missing": flows.get("missing", []),
                "indicative_principal_inr": None,
                "assumptions": [cfg.LABEL]}
    cons_fcf = flows["scenarios"]["conservative"]["free_cash_flow_inr"]
    oblig = existing_obligations(ledger, cfg)
    service = oblig["monthly_service_inr"]
    dues_outflow = oblig["supplier_dues_monthly_outflow_inr"]
    total_obligations = service + dues_outflow
    # DSCR-style: obligations are grossed up by the safety buffer.
    required = total_obligations * (1 + cfg.safety_buffer_pct / 100)
    available = cons_fcf - required
    if available <= 0:
        return {
            "status": "no_headroom",
            "conservative_fcf_inr": cons_fcf,
            "existing_obligations_inr": service,
            "supplier_dues_monthly_outflow_inr": dues_outflow,
            "total_monthly_obligations_inr": total_obligations,
            "safety_buffer_pct": cfg.safety_buffer_pct,
            "available_for_new_debt_inr": max(0, available),
            "indicative_principal_inr": {"low": 0, "high": 0},
            "assumptions": [cfg.LABEL,
                            oblig.get("dues_outflow_note") or
                            "Conservative cash flow does not cover existing "
                            "obligations plus the safety buffer."],
        }
    principal = principal_for_emi(available, cfg.annual_rate_pct, cfg.tenure_months)
    high = _floor5k(principal)
    # Guarantee: EMI(high) <= available_for_new_debt. Flooring the principal
    # can only reduce the EMI, but verify anyway and step down if needed.
    while high > 0 and emi_for_principal(high, cfg.annual_rate_pct,
                                         cfg.tenure_months) > available:
        high -= 5000
    low = _floor5k(high * cfg.indicative_low_factor)
    return {
        "status": "indicative_range",
        "conservative_fcf_inr": cons_fcf,
        "existing_obligations_inr": service,
        "supplier_dues_monthly_outflow_inr": dues_outflow,
        "total_monthly_obligations_inr": total_obligations,
        "safety_buffer_pct": cfg.safety_buffer_pct,
        "available_for_new_debt_inr": int(round(available)),
        "indicative_principal_inr": {"low": low, "high": high},
        "emi_check_inr": round(emi_for_principal(high, cfg.annual_rate_pct,
                                                 cfg.tenure_months), 2),
        "assumptions": [
            cfg.LABEL,
            f"EMI tenor {cfg.tenure_months} months at {cfg.annual_rate_pct:.0f}% "
            f"p.a. illustrative; safety buffer {cfg.safety_buffer_pct:.0f}% over "
            f"total monthly obligations (debt service ₹{service:,} + supplier "
            f"arrears ₹{dues_outflow:,}/mo).",
            "Indicative range only — not a credit offer or decision.",
        ],
    }


def memo_dimensions(ledger: EvidenceLedger, comps: list[Component],
                    flows: dict[str, Any], report: ReconReport,
                    capacity: dict[str, Any]) -> dict[str, Any]:
    """Six separate dimensions. No composite score is ever produced."""
    by = {c.name: c for c in comps}

    def val(n):
        c = by.get(n)
        return c.value_inr if c and c.status != "missing" else None

    # 1. financial_condition
    if flows.get("status") != "ok":
        fin = {"status": "insufficient_evidence",
               "detail": "Essential cash-flow inputs missing.",
               "missing": flows.get("missing", [])}
    else:
        cons = flows["scenarios"]["conservative"]["free_cash_flow_inr"]
        rev = flows["scenarios"]["conservative"]["revenue_inr"]
        margin = (cons / rev * 100) if rev else 0
        level = "negative" if cons < 0 else ("tight" if margin < 10 else "stable")
        fin = {"status": level,
               "conservative_fcf_inr": cons,
               "conservative_margin_pct": round(margin, 1),
               "detail": "Based on the conservative scenario (verified UPI "
                         "revenue only; no declared or estimated cash)."}

    # 2. evidence_completeness
    essential = ["upi_revenue", "cash_revenue_declared", "inventory_purchases",
                 "rent", "wages", "utilities"]
    present = [n for n in essential if by.get(n) and by[n].status != "missing"]
    completeness = len(present) / len(essential)
    ev = {"status": ("high" if completeness >= 0.85 else
                     "medium" if completeness >= 0.6 else "low"),
          "present": present,
          "missing": [n for n in essential if n not in present],
          "note": "Missing evidence is not weak finances."}

    # 3. extraction_quality
    doc_facts = [f for f in ledger.all()
                 if f.extraction_method == "llm_vision"]
    confs = [f.extraction_confidence for f in doc_facts
             if f.extraction_confidence is not None]
    n_issues = len(report.extraction_issues)
    if not doc_facts:
        eq = {"status": "no_documents", "detail": "No document facts in ledger."}
    else:
        avg = sum(confs) / len(confs) if confs else 0
        eq = {"status": ("good" if avg >= 0.7 and n_issues == 0 else
                         "fair" if avg >= 0.4 else "poor"),
              "mean_confidence": round(avg, 2),
              "open_extraction_issues": n_issues,
              "detail": "Extraction quality is separate from credit risk."}

    # 4. reconciliation_status
    inc = report.data_inconsistencies
    counts = {}
    for d in inc:
        counts[d.resolution_status] = counts.get(d.resolution_status, 0) + 1
    rec = {"status": ("clean" if not inc else
                      "partially_explained" if counts.get("partially_explained")
                      else "open_items"),
           "open_discrepancies": len([d for d in inc if d.needs_followup]),
           "by_resolution": counts,
           "missing_information_items": len(report.missing_information)}

    # 5. repayment_capacity — pass through capacity result
    rep = {"status": capacity.get("status"),
           "available_for_new_debt_inr":
               capacity.get("available_for_new_debt_inr"),
           "indicative_principal_inr": capacity.get("indicative_principal_inr"),
           "assumptions": capacity.get("assumptions", [])}

    # 6. existing_obligations
    oblig = existing_obligations(ledger)
    ob = {"monthly_service_inr": oblig["monthly_service_inr"],
          "service_basis": oblig["service_basis"],
          "supplier_dues_monthly_outflow_inr":
              oblig["supplier_dues_monthly_outflow_inr"],
          "supplier_dues_value_inr": oblig["supplier_dues_value_inr"],
          "supplier_dues_expected_float_inr":
              oblig["supplier_dues_expected_float_inr"],
          "supplier_dues_arrears_inr": oblig["supplier_dues_arrears_inr"],
          "supplier_dues_source": oblig["supplier_dues_source"],
          "supplier_credit_days_declared": oblig["supplier_credit_days"],
          "supplier_credit_days_counted": oblig["supplier_credit_days_counted"],
          "supplier_credit_days_clamped": oblig["supplier_credit_days_clamped"],
          "monthly_purchases_inr": oblig["monthly_purchases_inr"],
          "dues_clearance_months": oblig["dues_clearance_months"],
          "dues_outflow_note": oblig["dues_outflow_note"],
          "receivables_inr": oblig["receivables_inr"],
          "late_count_12m": oblig["late_count_12m"],
          "missed_count_12m": oblig["missed_count_12m"],
          "declared_existing_debt_inr": oblig["declared_existing_debt_inr"],
          "detail": oblig["note"] + " " + oblig["receivables_note"]}

    return {"financial_condition": fin, "evidence_completeness": ev,
            "extraction_quality": eq, "reconciliation_status": rec,
            "repayment_capacity": rep, "existing_obligations": ob}
