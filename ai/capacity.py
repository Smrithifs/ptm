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


def _round5k(x: float) -> int:
    return int(round(x / 5000.0) * 5000)


def existing_obligations(ledger: EvidenceLedger) -> dict[str, Any]:
    """Monthly debt service actually evidenced, plus declared-but-unverified
    debt. Existing obligations MUST reduce capacity."""
    emi_facts = ledger.query(field="emi_inr")
    latest_emi = emi_facts[-1] if emi_facts else None
    monthly_service = latest_emi.value if latest_emi else 0
    late = sum(1 for f in ledger.query(field="repayment_status")
               if f.value == "late")
    missed = sum(1 for f in ledger.query(field="repayment_status")
                 if f.value == "missed")
    declared_debt = _latest(ledger, "existing_debt_inr")
    return {
        "monthly_service_inr": monthly_service,
        "monthly_service_source": "repayment_records" if latest_emi else None,
        "fact_ids": [latest_emi.id] if latest_emi else [],
        "declared_existing_debt_inr": declared_debt.value if declared_debt else None,
        "declared_debt_fact_id": declared_debt.id if declared_debt else None,
        "late_count_12m": late,
        "missed_count_12m": missed,
        "note": ("Declared outstanding debt is not subtracted monthly unless a "
                 "monthly service figure exists; it is reported, not assumed."),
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
    oblig = existing_obligations(ledger)
    service = oblig["monthly_service_inr"]
    # DSCR-style: obligations are grossed up by the safety buffer.
    required = service * (1 + cfg.safety_buffer_pct / 100)
    available = cons_fcf - required
    if available <= 0:
        return {
            "status": "no_headroom",
            "conservative_fcf_inr": cons_fcf,
            "existing_obligations_inr": service,
            "safety_buffer_pct": cfg.safety_buffer_pct,
            "available_for_new_debt_inr": max(0, available),
            "indicative_principal_inr": {"low": 0, "high": 0},
            "assumptions": [cfg.LABEL,
                            "Conservative cash flow does not cover existing "
                            "obligations plus the safety buffer."],
        }
    principal = principal_for_emi(available, cfg.annual_rate_pct, cfg.tenure_months)
    high = _round5k(principal)
    low = _round5k(high * cfg.indicative_low_factor)
    return {
        "status": "indicative_range",
        "conservative_fcf_inr": cons_fcf,
        "existing_obligations_inr": service,
        "safety_buffer_pct": cfg.safety_buffer_pct,
        "available_for_new_debt_inr": int(round(available)),
        "indicative_principal_inr": {"low": low, "high": high},
        "emi_check_inr": round(emi_for_principal(high, cfg.annual_rate_pct,
                                                 cfg.tenure_months), 2),
        "assumptions": [
            cfg.LABEL,
            f"EMI tenor {cfg.tenure_months} months at {cfg.annual_rate_pct:.0f}% "
            f"p.a. illustrative; safety buffer {cfg.safety_buffer_pct:.0f}% over "
            f"existing obligations.",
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
          "late_count_12m": oblig["late_count_12m"],
          "missed_count_12m": oblig["missed_count_12m"],
          "declared_existing_debt_inr": oblig["declared_existing_debt_inr"],
          "detail": oblig["note"]}

    return {"financial_condition": fin, "evidence_completeness": ev,
            "extraction_quality": eq, "reconciliation_status": rec,
            "repayment_capacity": rep, "existing_obligations": ob}
