"""Credit memo: cross-checks interview answers and bill totals against UPI sales.

This module is deterministic (no LLM call), so every number and flag can be traced.
It never outputs an approve/reject verdict. The lender makes that decision.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

SALES_OVERSTATED_PCT = 20.0      # stated sales above UPI average by more than this
BILL_TOLERANCE_PCT = 20.0        # bill total vs stated stock cost
PURCHASE_TO_SALES_LIMIT = 0.70   # bill total / UPI monthly average
VOLATILITY_CV_PCT = 35.0         # coefficient of variation of daily UPI sales
TREND_DROP_PCT = -15.0           # last 30 days vs the 60 days before
DEFAULT_COST_RATIO = 0.65        # stock cost assumed when none is stated
LOAN_MONTHS = 2                  # working-capital months of positive cash flow
CONFIDENCE_FACTOR = {"high": 1.0, "medium": 0.85, "low": 0.70}
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
INTERVIEW_FIELDS = ["monthly_sales_inr", "monthly_stock_cost_inr",
                    "supplier_credit_days", "supplier_credit_outstanding_inr",
                    "loan_purpose", "requested_amount_inr"]

LENDER_NOTE = ("Decision support only. This memo reports facts, flags and a suggested range. "
               "The lender makes the final decision.")


def _pct(a: float, b: float | None) -> float | None:
    return (a - b) / b * 100.0 if b else None


def _round5k(x: float) -> int:
    return int(round(x / 5000.0) * 5000)


def upi_stats(daily: list[dict]) -> dict:
    amounts = [float(r["amount_inr"]) for r in daily]
    n = len(amounts)
    if n == 0:
        return {"days": 0, "monthly_avg_inr": 0.0, "last_30_days_inr": 0.0,
                "daily_cv_pct": 0.0, "trend_last30_vs_prior_pct": None}
    total = sum(amounts)
    mean = total / n
    sd = math.sqrt(sum((a - mean) ** 2 for a in amounts) / n)
    last30 = amounts[-30:]
    prior = amounts[:-30]
    trend = None
    if prior:
        trend = _pct(sum(last30) / len(last30), sum(prior) / len(prior))
    return {
        "days": n,
        "monthly_avg_inr": round(total / (n / 30), 2),
        "last_30_days_inr": round(sum(last30), 2),
        "daily_cv_pct": round(sd / mean * 100, 1) if mean else 0.0,
        "trend_last30_vs_prior_pct": None if trend is None else round(trend, 1),
    }


def build_memo(merchant: dict, interview: dict | None, bill: dict | None) -> dict:
    interview = interview or {}
    stats = upi_stats(merchant.get("upi_daily", []))
    upi_avg = stats["monthly_avg_inr"]
    stated_sales = interview.get("monthly_sales_inr")
    stated_stock = interview.get("monthly_stock_cost_inr")
    bill_total = bill.get("total_amount_inr") if bill else None
    requested = interview.get("requested_amount_inr")
    history = merchant.get("repayment_history", [])
    late = sum(1 for h in history if h.get("status") == "late")
    missed = sum(1 for h in history if h.get("status") == "missed")
    missing = [f for f in INTERVIEW_FIELDS if interview.get(f) in (None, "")]

    # Estimated cash flow: UPI sales (verified channel) minus the more conservative cost figure.
    assumptions = ["Sales basis: UPI monthly average (the verified channel)."]
    if stated_stock and bill_total:
        cost = max(stated_stock, bill_total)
        assumptions.append("Stock cost: higher of stated figure and bill total (conservative).")
    elif stated_stock:
        cost = stated_stock
        assumptions.append("Stock cost: stated by merchant, not yet verified by a bill.")
    elif bill_total:
        cost = bill_total
        assumptions.append("Stock cost: bill total used because none was stated.")
    else:
        cost = DEFAULT_COST_RATIO * upi_avg
        assumptions.append(f"Stock cost: none stated or billed; assumed {DEFAULT_COST_RATIO:.0%} of UPI sales.")
    est_cf = upi_avg - cost

    # Confidence: starts at 3 and loses a point per gap.
    score = 3
    conf_reasons = []
    if bill is None:
        score -= 1
        conf_reasons.append("No bill uploaded; costs rest on the interview.")
    if len(missing) >= 2:
        score -= 1
        conf_reasons.append(f"{len(missing)} interview fields left blank.")
    stock_gap = _pct(bill_total, stated_stock) if (bill_total and stated_stock) else None
    mismatch = stock_gap is not None and abs(stock_gap) > BILL_TOLERANCE_PCT
    if mismatch:
        score -= 1
        conf_reasons.append("Bill total and stated stock cost do not agree.")
    sales_gap = _pct(stated_sales, upi_avg) if (stated_sales and upi_avg) else None
    if sales_gap is not None and sales_gap > SALES_OVERSTATED_PCT:
        score -= 1
        conf_reasons.append("Stated sales are well above UPI-recorded sales.")
    if score >= 3:
        level = "high"
    elif score == 2:
        level = "medium"
    else:
        level = "low"
    if not conf_reasons:
        conf_reasons.append("Interview, bill and UPI data broadly agree.")

    # Suggested range: positive cash flow times LOAN_MONTHS, scaled by confidence.
    if est_cf <= 0:
        rng = {"low": 0, "high": 0}
        assumptions.append("Estimated cash flow is not positive, so no range is suggested.")
    else:
        high = _round5k(est_cf * LOAN_MONTHS * CONFIDENCE_FACTOR[level])
        rng = {"low": _round5k(high * 0.6), "high": high}

    # Candidate risk flags.
    flags: list[dict] = []

    def add(category: str, severity: str, reason: str) -> None:
        flags.append({"category": category, "severity": severity, "reason": reason})

    if mismatch:
        add("bill_mismatch", "high",
            f"Bill total ₹{bill_total:,.0f} differs from stated monthly stock cost "
            f"₹{stated_stock:,.0f} by {stock_gap:+.0f}%. One of the two figures is wrong or incomplete.")
    if bill_total and upi_avg:
        ratio = bill_total / upi_avg
        if ratio > PURCHASE_TO_SALES_LIMIT:
            add("thin_margin", "medium",
                f"Bill total is {ratio:.0%} of average monthly UPI sales (limit "
                f"{PURCHASE_TO_SALES_LIMIT:.0%}), which leaves little room for rent, wages and repayment.")
    if sales_gap is not None and sales_gap > SALES_OVERSTATED_PCT:
        add("sales_overstated", "high",
            f"Stated monthly sales ₹{stated_sales:,.0f} are {sales_gap:.0f}% above the UPI "
            f"average of ₹{upi_avg:,.0f}.")
    if stats["daily_cv_pct"] > VOLATILITY_CV_PCT:
        add("volatile_sales", "medium",
            f"Daily UPI sales vary widely (coefficient of variation {stats['daily_cv_pct']:.0f}%).")
    trend = stats["trend_last30_vs_prior_pct"]
    if trend is not None and trend < TREND_DROP_PCT:
        add("declining_sales", "medium",
            f"UPI sales in the last 30 days are {abs(trend):.0f}% below the 60 days before.")
    if missed or late:
        add("repayment_history", "high" if missed else "medium",
            f"Past 12 months: {late} late and {missed} missed repayment(s).")
    if missing:
        add("interview_gaps", "low",
            f"Interview left {len(missing)} field(s) blank: {', '.join(missing)}.")
    # Always-present, informational flags so the memo has honest caveats.
    add("cash_not_verified", "low", "Only UPI sales are verified; cash sales are not captured in the data.")
    add("limited_history", "low", f"Only {stats['days']} days of UPI data are available.")
    add("self_reported", "low", "Interview figures are self-reported and not verified against documents.")

    flags.sort(key=lambda f: SEVERITY_RANK[f["severity"]])
    chosen = flags[:5]

    if requested and rng["high"] and requested > rng["high"]:
        chosen.append({"category": "amount_above_range", "severity": "medium",
                       "reason": f"Requested ₹{requested:,.0f} is above the suggested high of "
                                 f"₹{rng['high']:,.0f}."})
        chosen.sort(key=lambda f: SEVERITY_RANK[f["severity"]])
        chosen = chosen[:5]

    return {
        "merchant_id": merchant.get("id"),
        "merchant_name": merchant.get("name"),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "upi_summary": stats,
        "interview_summary": interview.get("summary_en", ""),
        "stated": {"monthly_sales_inr": stated_sales, "monthly_stock_cost_inr": stated_stock,
                   "requested_amount_inr": requested, "loan_purpose": interview.get("loan_purpose")},
        "bill_summary": None if bill is None else {"total_amount_inr": bill_total,
                                                   "dates": bill.get("document_dates", [])},
        "estimated_monthly_cash_flow_inr": round(est_cf),
        "cash_flow_assumptions": assumptions,
        "suggested_loan_range_inr": rng,
        "risk_flags": chosen,
        "confidence": {"level": level, "reasons": conf_reasons},
        "lender_note": LENDER_NOTE,
    }
