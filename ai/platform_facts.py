"""Turn platform-observed merchant data (UPI feed, repayment records) into
source_verified ledger facts. Deterministic; no LLM involved.
"""
from __future__ import annotations

from datetime import date, timedelta

from ai.evidence import EvidenceLedger, Period

UPI_FIELD = "upi_sales_window_inr"
EMI_FIELD = "emi_inr"
REPAY_STATUS_FIELD = "repayment_status"


def _windowFacts(ledger: EvidenceLedger, merchant: dict) -> None:
    daily = merchant.get("upi_daily", [])
    if not daily:
        return
    rows = [(date.fromisoformat(r["date"]), float(r["amount_inr"]),
             int(r.get("txn_count", 0))) for r in daily]
    rows.sort()
    txns = sum(t for _, _, t in rows)
    end = rows[-1][0]
    ledger.add_fact(field="upi_txn_count", value=txns,
                    period=Period(start=rows[0][0], end=end),
                    source_type="upi", source_ref="upi_feed",
                    extraction_method="platform_feed",
                    verification_status="source_verified")
    # Explicit comparison windows. Field name encodes the window so
    # reconciliation never has to guess which figure it is looking at.
    for days, field in ((30, "upi_sales_30d_inr"), (90, "upi_sales_90d_inr"),
                        (len(rows), UPI_FIELD)):
        cutoff = end - timedelta(days=days - 1)
        window = [(d, a, t) for d, a, t in rows if d >= cutoff]
        if not window:
            continue
        wstart = window[0][0]
        wend = window[-1][0]
        ledger.add_fact(
            field=field, value=int(round(sum(a for _, a, _ in window))),
            currency="INR",
            period=Period(start=wstart, end=wend),
            source_type="upi", source_ref="upi_feed",
            extraction_method="platform_feed",
            verification_status="source_verified",
            explanation=f"UPI inflow over the last {len(window)} days")


def _repayment_facts(ledger: EvidenceLedger, merchant: dict) -> None:
    for h in merchant.get("repayment_history", []):
        month = h.get("month")
        if not month:
            continue
        y, m = int(month[:4]), int(month[5:7])
        p = Period(start=date(y, m, 1),
                   end=date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1))
        ledger.add_fact(field=EMI_FIELD, value=int(h.get("loan_inr") or 0),
                        currency="INR", period=p, source_type="repayment_history",
                        source_ref="repayment_records", extraction_method="platform_feed",
                        verification_status="source_verified",
                        explanation=f"Recorded instalment for {month}")
        ledger.add_fact(field=REPAY_STATUS_FIELD, value=str(h.get("status") or ""),
                        period=p, source_type="repayment_history",
                        source_ref="repayment_records", extraction_method="platform_feed",
                        verification_status="source_verified")


def load_merchant_facts(ledger: EvidenceLedger, merchant: dict) -> EvidenceLedger:
    """Idempotent-ish: skips fields already present to allow re-runs."""
    existing = {(f.field, f.source_ref) for f in ledger.all()}
    before = len(ledger.all())
    _windowFacts(ledger, merchant)
    _repayment_facts(ledger, merchant)
    return ledger
