"""Turn platform-observed merchant data (UPI feed, repayment records) into
source_verified ledger facts. Deterministic; no LLM involved.
"""
from __future__ import annotations

from datetime import date, timedelta

from ai.evidence import EvidenceLedger, Period

UPI_FIELD = "upi_sales_window_inr"
EMI_FIELD = "emi_inr"
REPAY_STATUS_FIELD = "repayment_status"


def _candidates(merchant: dict) -> list[dict]:
    """Build the fact kwargs this merchant's platform data implies."""
    out: list[dict] = []
    daily = merchant.get("upi_daily", [])
    if daily:
        rows = [(date.fromisoformat(r["date"]), float(r["amount_inr"]),
                 int(r.get("txn_count", 0))) for r in daily]
        rows.sort()
        txns = sum(t for _, _, t in rows)
        end = rows[-1][0]
        out.append(dict(
            field="upi_txn_count", value=txns,
            period=Period(start=rows[0][0], end=end),
            source_type="upi", source_ref="upi_feed",
            extraction_method="platform_feed",
            verification_status="source_verified"))
        # Explicit comparison windows. Field name encodes the window so
        # reconciliation never has to guess which figure it is looking at.
        for days, field in ((30, "upi_sales_30d_inr"), (90, "upi_sales_90d_inr"),
                            (len(rows), UPI_FIELD)):
            cutoff = end - timedelta(days=days - 1)
            window = [(d, a, t) for d, a, t in rows if d >= cutoff]
            if not window:
                continue
            out.append(dict(
                field=field, value=int(round(sum(a for _, a, _ in window))),
                currency="INR",
                period=Period(start=window[0][0], end=window[-1][0]),
                source_type="upi", source_ref="upi_feed",
                extraction_method="platform_feed",
                verification_status="source_verified",
                explanation=f"UPI inflow over the last {len(window)} days"))
    for h in merchant.get("repayment_history", []):
        month = h.get("month")
        if not month:
            continue
        y, m = int(month[:4]), int(month[5:7])
        p = Period(start=date(y, m, 1),
                   end=date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1))
        out.append(dict(
            field=EMI_FIELD, value=int(h.get("loan_inr") or 0),
            currency="INR", period=p, source_type="repayment_history",
            source_ref="repayment_records", extraction_method="platform_feed",
            verification_status="source_verified",
            explanation=f"Recorded instalment for {month}"))
        out.append(dict(
            field=REPAY_STATUS_FIELD, value=str(h.get("status") or ""),
            period=p, source_type="repayment_history",
            source_ref="repayment_records", extraction_method="platform_feed",
            verification_status="source_verified"))
    return out


def load_merchant_facts(ledger: EvidenceLedger, merchant: dict) -> EvidenceLedger:
    """Idempotent: re-running with the same merchant adds no duplicate facts.
    A fact is considered already loaded when field, source_ref, value and
    period all match an existing fact."""
    existing = {(f.field, f.source_ref, f.value, f.period.start, f.period.end)
                for f in ledger.all()}
    for kw in _candidates(merchant):
        probe = dict(kw)
        # compute the same key without mutating the ledger
        period = probe["period"]
        key = (probe["field"], probe["source_ref"], probe["value"],
               period.start, period.end)
        if key not in existing:
            ledger.add_fact(**kw)
            existing.add(key)
    return ledger
