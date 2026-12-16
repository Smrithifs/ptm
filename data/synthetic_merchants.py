"""Synthetic merchant generator. All names, cities and figures are fake.

Seeded, so the same 20 merchants come out on every run.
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


def _daily_sales(rng: random.Random, base: float, volatility: float, declining: bool) -> list[dict]:
    start = END_DATE - timedelta(days=DAYS - 1)
    rows = []
    for i in range(DAYS):
        d = start + timedelta(days=i)
        weekday_factor = {6: 1.3, 5: 1.15, 0: 0.9}.get(d.weekday(), 1.0)
        trend = 0.8 if (declining and i >= DAYS - 30) else 1.0
        noise = max(0.05, rng.gauss(1.0, volatility))
        amount = round(base * weekday_factor * trend * noise, 2)
        txn_count = max(1, int(amount / rng.uniform(180, 320)))
        rows.append({"date": d.isoformat(), "amount_inr": amount, "txn_count": txn_count})
    return rows


def _repayment_history(rng: random.Random) -> list[dict]:
    history = []
    for back in range(12, 0, -1):
        # Month label, 12 months before END_DATE, oldest first.
        year, month = END_DATE.year, END_DATE.month - back
        while month <= 0:
            month += 12
            year -= 1
        r = rng.random()
        status = "on_time" if r < 0.80 else ("late" if r < 0.95 else "missed")
        history.append({
            "month": f"{year}-{month:02d}",
            "loan_inr": rng.randrange(20, 150) * 1000,
            "status": status,
        })
    return history


def generate_merchants(seed: int = SEED, n: int = N_MERCHANTS) -> list[dict]:
    rng = random.Random(seed)
    merchants = []
    for i in range(1, n + 1):
        base = rng.uniform(1500, 9000)
        volatility = rng.uniform(0.10, 0.45)
        declining = rng.random() < 0.25
        upi_daily = _daily_sales(rng, base, volatility, declining)
        total = sum(r["amount_inr"] for r in upi_daily)
        merchants.append({
            "id": f"M{i:02d}",
            "name": f"Merchant {i:02d}",
            "shop_type": rng.choice(SHOP_TYPES),
            "city": rng.choice(CITIES),
            "language": rng.choice(LANGUAGES),
            "upi_daily": upi_daily,
            "upi_monthly_avg_inr": round(total / (DAYS / 30), 2),
            "repayment_history": _repayment_history(rng),
        })
    return merchants


@lru_cache(maxsize=1)
def load_merchants() -> list[dict]:
    """Cached, seeded merchant list. Treat the returned data as read-only."""
    return generate_merchants()


if __name__ == "__main__":
    print(f"{'ID':<5}{'Shop':<17}{'City':<12}{'Lang':<6}{'UPI/month':>12}  Late/Missed (12m)")
    for m in load_merchants():
        h = m["repayment_history"]
        late = sum(1 for x in h if x["status"] == "late")
        missed = sum(1 for x in h if x["status"] == "missed")
        print(f"{m['id']:<5}{m['shop_type']:<17}{m['city']:<12}{m['language']:<6}"
              f"{m['upi_monthly_avg_inr']:>12,.0f}  {late}/{missed}")
