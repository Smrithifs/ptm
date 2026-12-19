"""Tests for the synthetic merchant generator: reproducibility, DEMO01
scenario numbers, khata arithmetic, repayment correlation."""
from datetime import date

from data.synthetic_merchants import generate_merchants, load_merchants


def test_merchants_reproducible_and_count():
    first = load_merchants()
    second = generate_merchants()
    assert first == second
    assert len(first) == 21            # 20 generated + DEMO01
    assert all(len(m["upi_daily"]) == 90 for m in first)


def test_demo01_scenario_numbers():
    demo = next(m for m in load_merchants() if m["id"] == "DEMO01")
    assert demo["shop_type"] == "Kirana store"
    assert demo["city"] == "Bengaluru"
    # UPI ~ ₹1.1L/month; declared sales ₹2L -> ~₹90k gap
    assert 95_000 < demo["upi_monthly_avg_inr"] < 125_000
    assert demo["declared"]["monthly_sales_inr"] == 200_000
    assert demo["declared"]["cash_sales_inr"] == 90_000
    # one invoice ~₹38k, part unpaid, mid-month, no stated period
    inv = demo["supplier_ledger"][0]
    assert inv["total_inr"] == 38_000
    assert inv["amount_outstanding_inr"] == 18_000
    assert date.fromisoformat(inv["date"]).day in range(8, 20)
    # khata covers 14 days; debit (receipts) ~₹18.8k -> ~₹40k monthly estimate
    kh = demo["khata"]
    span = (date.fromisoformat(kh["covered_end"])
            - date.fromisoformat(kh["covered_start"])).days + 1
    assert span == 14
    debits = sum(e["debit_inr"] for e in kh["entries"])
    assert 17_000 < debits < 20_000
    est = round(debits * 30 / span)
    assert 35_000 < est < 45_000
    # running balances are arithmetically consistent (debit - credit)
    bal = 0
    for e in kh["entries"]:
        bal += e["debit_inr"] - e["credit_inr"]
        assert bal == e["running_balance_inr"]
    # obligations + opex present
    assert demo["obligations"]["emi_inr"] == 4_500
    assert demo["declared"]["supplier_dues_inr"] == 40_000
    assert demo["opex"]["rent_inr"] > 0


def test_repayment_correlates_with_stress_not_random():
    merchants = load_merchants()
    # declining merchants should show more late/missed on average
    def stress(m):
        amounts = [r["amount_inr"] for r in m["upi_daily"]]
        last = sum(amounts[-30:]) / 30
        prior = sum(amounts[-60:-30]) / 30
        return last < prior * 0.9
    declining = [m for m in merchants if stress(m)]
    stable = [m for m in merchants if not stress(m)]
    def badness(m):
        return sum(1 for h in m["repayment_history"] if h["status"] != "on_time")
    if declining and stable:
        assert sum(badness(m) for m in declining) / len(declining) >= \
            sum(badness(m) for m in stable) / len(stable)


def test_all_merchants_have_required_sections():
    for m in load_merchants():
        for key in ("cash_sales_monthly_inr", "supplier_ledger", "receivables_inr",
                    "opex", "obligations", "repayment_history"):
            assert key in m, f"{m['id']} missing {key}"
        for inv in m["supplier_ledger"]:
            assert inv["amount_paid_inr"] + inv["amount_outstanding_inr"] \
                == inv["total_inr"]
