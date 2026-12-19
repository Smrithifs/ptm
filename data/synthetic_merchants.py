"""Synthetic merchant generator. All names, cities and figures are fake.

Seeded, so the same merchants come out on every run. This is synthetic data
for a prototype — NOT a trained or validated model of real merchants.

Each merchant carries:
  upi_daily               90 days of UPI inflow (weekday-seasoned)
  cash_sales_monthly_inr  typical monthly cash sales (what a merchant would declare)
  supplier_ledger         supplier invoices with paid/outstanding splits
  receivables_inr         customer udhaar outstanding
  opex                    rent / wages / utilities / other monthly costs
  obligations             existing loan + monthly EMI
  repayment_history       12 months, correlated with business activity

DEMO01 is a hand-crafted Bengaluru kirana store for the demo journey.
Run `python -m data.synthetic_merchants` to print a summary table.
"""
from __future__ import annotations

import random
from datetime import date, timedelta
from functools import lru_cache

SEED = 42
N_MERCHANTS = 20
DAYS = 90
END_DATE = date(2026, 12, 15)

SHOP_TYPES = ["Kirana store", "Tea stall", "Garment shop", "Medical store",
              "Stationery shop", "Hardware shop"]
CITIES = ["Bengaluru", "Pune", "Lucknow", "Jaipur", "Coimbatore"]
LANGUAGES = ["kn", "hi", "en"]
VENDORS = ["Sharma Traders", "Patel Distributors", "Reddy Wholesale",
           "Gupta & Sons", "Iyer Suppliers", "Khan Trading Co"]


def _daily_sales(rng: random.Random, base: float, volatility: float,
                 declining: bool) -> list[dict]:
    start = END_DATE - timedelta(days=DAYS - 1)
    rows = []
    for i in range(DAYS):
        d = start + timedelta(days=i)
        weekday_factor = {6: 1.3, 5: 1.15, 0: 0.9}.get(d.weekday(), 1.0)
        trend = 0.8 if (declining and i >= DAYS - 30) else 1.0
        noise = max(0.05, rng.gauss(1.0, volatility))
        amount = round(base * weekday_factor * trend * noise, 2)
        txn_count = max(1, int(amount / rng.uniform(180, 320)))
        rows.append({"date": d.isoformat(), "amount_inr": amount,
                     "txn_count": txn_count})
    return rows


def _repayment_history(rng: random.Random, stress: float) -> list[dict]:
    """12 monthly records. `stress` in [0,1] raises late/missed probability —
    correlated with business stress (declining sales / high volatility),
    not independent random noise."""
    history = []
    for back in range(12, 0, -1):
        year, month = END_DATE.year, END_DATE.month - back
        while month <= 0:
            month += 12
            year -= 1
        r = rng.random()
        p_late = 0.10 + 0.25 * stress
        p_missed = 0.03 + 0.12 * stress
        status = ("on_time" if r < 1 - p_late - p_missed
                  else "late" if r < 1 - p_missed else "missed")
        history.append({
            "month": f"{year}-{month:02d}",
            # monthly instalment sized to the business (~4-9% of monthly sales)
            "loan_inr": None,  # filled by caller after sales are known
            "status": status,
        })
    return history


def _supplier_ledger(rng: random.Random, monthly_sales: float) -> list[dict]:
    n = rng.choice([1, 2, 2, 3])
    ledger = []
    for i in range(n):
        total = round(monthly_sales * rng.uniform(0.10, 0.30))
        paid_ratio = rng.choice([1.0, 1.0, 0.6, 0.4])
        paid = round(total * paid_ratio)
        d = END_DATE - timedelta(days=rng.randrange(5, 60))
        ledger.append({
            "date": d.isoformat(),
            "vendor": rng.choice(VENDORS),
            "invoice_no": f"INV-{rng.randrange(1000, 9999)}",
            "total_inr": total,
            "amount_paid_inr": paid,
            "amount_outstanding_inr": total - paid,
            "payment_status": ("paid" if paid == total
                               else "part_paid" if paid else "unpaid"),
        })
    return ledger


def _full_merchant(rng: random.Random, mid: str, name: str, shop: str,
                   city: str, lang: str, base: float, volatility: float,
                   declining: bool) -> dict:
    upi_daily = _daily_sales(rng, base, volatility, declining)
    total = sum(r["amount_inr"] for r in upi_daily)
    upi_monthly = total / (DAYS / 30)
    # cash sales: 20-70% of UPI for typical small merchants
    cash_monthly = round(upi_monthly * rng.uniform(0.2, 0.7))
    total_sales = upi_monthly + cash_monthly
    stress = (0.6 if declining else 0.0) + min(0.4, volatility)
    hist = _repayment_history(rng, stress)
    emi = round(total_sales * rng.uniform(0.04, 0.09) / 1000) * 1000
    for h in hist:
        h["loan_inr"] = emi
    return {
        "id": mid,
        "name": name,
        "shop_type": shop,
        "city": city,
        "language": lang,
        "upi_daily": upi_daily,
        "upi_monthly_avg_inr": round(upi_monthly, 2),
        "cash_sales_monthly_inr": cash_monthly,
        "supplier_ledger": _supplier_ledger(rng, total_sales),
        "receivables_inr": round(total_sales * rng.uniform(0.02, 0.10)),
        "opex": {
            "rent_inr": round(total_sales * rng.uniform(0.04, 0.10) / 500) * 500,
            "wages_inr": round(total_sales * rng.uniform(0.08, 0.18) / 500) * 500,
            "utilities_inr": round(total_sales * rng.uniform(0.01, 0.03) / 100) * 100,
            "other_opex_inr": round(total_sales * rng.uniform(0.01, 0.04) / 100) * 100,
        },
        "obligations": {
            "existing_loan_inr": emi * rng.randrange(8, 20),
            "emi_inr": emi,
        },
        "repayment_history": hist,
    }


def _demo01() -> dict:
    """Hand-crafted Bengaluru kirana store for the guided demo.

    UPI ~₹1,10,000/month; declares ₹2,00,000 sales; one ₹38,000 mid-month
    invoice with unknown period (part unpaid); 14-day khata whose cash
    receipts (~₹18,750 over 14 days ≈ ₹40k/month estimate) support only part
    of the declared ₹90,000 cash; declared dues ₹40,000; EMI ₹4,500.
    """
    # 90 days ending 2026-12-15, ~₹3,667/day average -> ~₹1,10,000/month.
    daily = []
    start = END_DATE - timedelta(days=DAYS - 1)
    for i in range(DAYS):
        d = start + timedelta(days=i)
        weekday_factor = {6: 1.3, 5: 1.15, 0: 0.9}.get(d.weekday(), 1.0)
        # gentle deterministic wobble, no RNG
        wobble = 1.0 + 0.08 * ((i * 7) % 5 - 2) / 2
        amount = round(3667 * weekday_factor * wobble, 2)
        daily.append({"date": d.isoformat(), "amount_inr": amount,
                      "txn_count": max(1, int(amount / 250))})
    total = sum(r["amount_inr"] for r in daily)
    hist = []
    for back in range(12, 0, -1):
        y, m = END_DATE.year, END_DATE.month - back
        while m <= 0:
            m += 12
            y -= 1
        hist.append({"month": f"{y}-{m:02d}", "loan_inr": 4500,
                     "status": "on_time" if back % 4 else "late"})
    return {
        "id": "DEMO01",
        "name": "Ravi Kirana Stores",
        "shop_type": "Kirana store",
        "city": "Bengaluru",
        "language": "kn",
        "demo": True,
        "upi_daily": daily,
        "upi_monthly_avg_inr": round(total / (DAYS / 30), 2),
        "cash_sales_monthly_inr": 90_000,
        "supplier_ledger": [{
            "date": "2026-12-10", "vendor": "Sharma Traders",
            "invoice_no": "INV-1042", "total_inr": 38_000,
            "amount_paid_inr": 20_000, "amount_outstanding_inr": 18_000,
            "payment_status": "part_paid",
        }],
        "receivables_inr": 6_000,
        "opex": {"rent_inr": 12_000, "wages_inr": 18_000,
                 "utilities_inr": 3_500, "other_opex_inr": 2_000},
        "obligations": {"existing_loan_inr": 54_000, "emi_inr": 4_500},
        "repayment_history": hist,
        "declared": {
            "monthly_sales_inr": 200_000,
            "cash_sales_inr": 90_000,
            "inventory_purchase_inr": 70_000,
            "supplier_dues_inr": 40_000,
            "rent_inr": 12_000, "wages_inr": 18_000,
            "utilities_inr": 3_500, "other_opex_inr": 2_000,
            "receivables_inr": 6_000,
            "requested_amount_inr": 50_000,
            "loan_purpose": "restock before festival season",
        },
        "khata": {
            # Cash-book convention used by bill_reader: debit = money in
            # (receipts/sales), credit = money out (payments/credit given).
            # Running balance = cumulative (debit - credit).
            "covered_start": "2026-12-01", "covered_end": "2026-12-14",
            "entries": [
                {"date": "2026-12-01", "description": "cash sale",
                 "debit_inr": 3500, "credit_inr": 0, "running_balance_inr": 3500,
                 "counterparty": "Walk-in"},
                {"date": "2026-12-03", "description": "cash sale",
                 "debit_inr": 4000, "credit_inr": 0, "running_balance_inr": 7500,
                 "counterparty": "Walk-in"},
                {"date": "2026-12-05", "description": "paid Sharma Traders",
                 "debit_inr": 0, "credit_inr": 4000, "running_balance_inr": 3500,
                 "counterparty": "Sharma Traders"},
                {"date": "2026-12-07", "description": "cash sale",
                 "debit_inr": 3500, "credit_inr": 0, "running_balance_inr": 7000,
                 "counterparty": "Walk-in"},
                {"date": "2026-12-09", "description": "customer credit to Anitha",
                 "debit_inr": 0, "credit_inr": 1500, "running_balance_inr": 5500,
                 "counterparty": "Anitha"},
                {"date": "2026-12-11", "description": "cash sale",
                 "debit_inr": 4000, "credit_inr": 0, "running_balance_inr": 9500,
                 "counterparty": "Walk-in"},
                {"date": "2026-12-14", "description": "cash sale",
                 "debit_inr": 3850, "credit_inr": 0, "running_balance_inr": 13350,
                 "counterparty": "Walk-in"},
            ],
            "outstanding_inr": 13_350,
        },
    }


def generate_merchants(seed: int = SEED, n: int = N_MERCHANTS) -> list[dict]:
    rng = random.Random(seed)
    merchants = []
    for i in range(1, n + 1):
        base = rng.uniform(1500, 9000)
        volatility = rng.uniform(0.10, 0.45)
        declining = rng.random() < 0.25
        merchants.append(_full_merchant(
            rng, f"M{i:02d}", f"Merchant {i:02d}",
            rng.choice(SHOP_TYPES), rng.choice(CITIES), rng.choice(LANGUAGES),
            base, volatility, declining))
    merchants.append(_demo01())
    return merchants


@lru_cache(maxsize=1)
def load_merchants() -> list[dict]:
    """Cached, seeded merchant list. Treat the returned data as read-only."""
    return generate_merchants()


if __name__ == "__main__":
    print(f"{'ID':<7}{'Shop':<17}{'City':<12}{'Lang':<6}{'UPI/mo':>10}"
          f"{'Cash/mo':>10}  Late/Missed (12m)")
    for m in load_merchants():
        h = m["repayment_history"]
        late = sum(1 for x in h if x["status"] == "late")
        missed = sum(1 for x in h if x["status"] == "missed")
        print(f"{m['id']:<7}{m['shop_type']:<17}{m['city']:<12}{m['language']:<6}"
              f"{m['upi_monthly_avg_inr']:>10,.0f}{m.get('cash_sales_monthly_inr', 0):>10,.0f}"
              f"  {late}/{missed}")
