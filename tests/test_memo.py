"""Tests for the credit memo, using synthetic merchants and synthetic bill dicts (no LLM calls)."""
import json

import pytest

from ai.credit_memo import build_memo
from data.synthetic_merchants import generate_merchants, load_merchants

# Verdict words. "decline" is matched whole, so "declining_sales" is not a false hit.
FORBIDDEN_VERDICT_WORDS = ["approv", "reject", "decline"]


def _interview(merchant, stock_cost, requested=50000):
    return {
        "monthly_sales_inr": round(merchant["upi_monthly_avg_inr"]),
        "monthly_stock_cost_inr": round(stock_cost),
        "supplier_credit_days": 15,
        "supplier_credit_outstanding_inr": 10000,
        "loan_purpose": "restock",
        "requested_amount_inr": requested,
        "missing_fields": [],
        "summary_en": "Synthetic interview.",
    }


def _bill(total):
    return {"document_type": "supplier_bill", "vendor_name": "Synthetic Vendor",
            "document_dates": ["2026-12-01"], "total_amount_inr": round(total),
            "line_item_count": 6, "confidence": "high", "notes": "", "source": "llm"}


def test_mismatched_bill_total_gets_risk_flag():
    merchant = load_merchants()[0]
    stock = merchant["upi_monthly_avg_inr"] * 0.40
    # Bill total is double the stated monthly stock cost.
    memo = build_memo(merchant, _interview(merchant, stock), _bill(stock * 2))
    categories = [f["category"] for f in memo["risk_flags"]]
    assert "bill_mismatch" in categories
    flag = next(f for f in memo["risk_flags"] if f["category"] == "bill_mismatch")
    assert flag["severity"] == "high"
    assert "differs" in flag["reason"]


def test_matching_bill_total_has_no_mismatch_flag():
    merchant = load_merchants()[0]
    stock = merchant["upi_monthly_avg_inr"] * 0.40
    memo = build_memo(merchant, _interview(merchant, stock), _bill(stock * 1.05))
    categories = [f["category"] for f in memo["risk_flags"]]
    assert "bill_mismatch" not in categories


@pytest.mark.parametrize("merchant", load_merchants(), ids=lambda m: m["id"])
def test_memo_never_contains_a_verdict(merchant):
    stock = merchant["upi_monthly_avg_inr"] * 0.5
    memo = build_memo(merchant, _interview(merchant, stock), _bill(stock * 1.3))
    text = json.dumps(memo).lower()
    for word in FORBIDDEN_VERDICT_WORDS:
        assert word not in text, f"memo contains forbidden word '{word}'"


@pytest.mark.parametrize("merchant", load_merchants(), ids=lambda m: m["id"])
def test_memo_has_three_to_five_flags_and_a_confidence_level(merchant):
    stock = merchant["upi_monthly_avg_inr"] * 0.5
    memo = build_memo(merchant, _interview(merchant, stock), _bill(stock))
    assert 3 <= len(memo["risk_flags"]) <= 5
    assert memo["confidence"]["level"] in {"high", "medium", "low"}
    assert all(f["reason"] for f in memo["risk_flags"])


def test_synthetic_merchants_are_reproducible():
    first = load_merchants()
    second = generate_merchants()
    assert first == second
    assert len(first) == 20
    assert all(len(m["upi_daily"]) == 90 for m in first)
