"""Draw the Sri Sai Stores demo pages: a handwritten khata with a stock register,
and a supplier bill. Figures match what was entered for the shop. Every page is
marked as a demo sample. Writes the images and their recorded readings.

    python scripts/make_shop_docs.py        (macOS fonts)
"""
from __future__ import annotations

import hashlib
import io
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "demo_assets" / "sri-sai-stores"
EXTRACTIONS = ROOT / "demo_data" / "extractions"
FONTS = Path("/System/Library/Fonts/Supplemental")
INK, RED, GREY = (24, 40, 120), (170, 40, 40), (110, 110, 110)
SHOP = "Sri Sai Stores, Bengaluru"

# date, particulars, money in, money out, balance
MONEY = [("01-12", "Cash sale", 3500, 0, 3500), ("03-12", "Cash sale", 4000, 0, 7500),
         ("05-12", "Paid Sharma Traders", 0, 4000, 3500), ("07-12", "Cash sale", 3500, 0, 7000),
         ("09-12", "Credit to Anitha", 0, 1500, 5500), ("11-12", "Cash sale", 4000, 0, 9500),
         ("14-12", "Cash sale", 3850, 0, 13350)]
# item, unit, at start, received, sold, left
STOCK = [("Rice", "kg", 80, 250, 210, 120), ("Wheat", "kg", 60, 500, 340, 220),
         ("Sugar", "kg", 40, 100, 95, 45), ("Toor dal", "kg", 30, 50, 48, 32),
         ("Cooking oil", "L", 12, 40, 31, 21)]
BILL = [("Rice (25 kg bag)", 10, 2000, 20000), ("Wheat (50 kg bag)", 10, 1400, 14000)]


def hand(size):
    return ImageFont.truetype(str(FONTS / "Bradley Hand Bold.ttf"), size)


def printed(size, bold=False):
    return ImageFont.truetype(str(FONTS / ("Arial Bold.ttf" if bold else "Arial.ttf")), size)


def png(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def khata() -> bytes:
    img = Image.new("RGB", (1240, 1600), (253, 249, 235))
    d = ImageDraw.Draw(img)
    for y in range(190, 1560, 64):
        d.line([(0, y), (1240, y)], fill=(178, 205, 232), width=2)
    d.line([(70, 0), (70, 1600)], fill=(220, 120, 120), width=3)
    rnd = random.Random(7)

    def write(x, y, s, size=40, fill=INK):
        d.text((x + rnd.randint(-3, 3), y + rnd.randint(-3, 3)), str(s), font=hand(size), fill=fill)

    write(100, 40, SHOP + "  -  Khata", 56)
    write(100, 118, "Cash book, 01-12-2026 to 14-12-2026", 40)
    y = 200
    for x, s in ((100, "Date"), (270, "Particulars"), (720, "In (Rs)"), (890, "Out (Rs)"), (1060, "Balance")):
        write(x, y, s, 36, RED)
    for date, what, got, paid, bal in MONEY:
        y += 64
        write(100, y, date)
        write(270, y, what)
        write(730, y, f"{got:,}" if got else "-")
        write(900, y, f"{paid:,}" if paid else "-")
        write(1060, y, f"{bal:,}")
    y += 76
    write(270, y, "Closing balance:  Rs 13,350", 44)
    y += 130
    write(100, y, "Stock register, 01-12 to 14-12", 48, RED)
    y += 78
    for x, s in ((100, "Item"), (440, "At start"), (640, "Received"), (840, "Sold"), (1010, "Left")):
        write(x, y, s, 36, RED)
    for item, unit, start, got, sold, left in STOCK:
        y += 64
        write(100, y, item)
        for x, n in ((450, start), (660, got), (850, sold), (1010, left)):
            write(x, y, f"{n} {unit}")
    d.text((760, 1562), "DEMO SAMPLE - synthetic data", font=printed(24), fill=GREY)
    return png(img)


def bill() -> bytes:
    img = Image.new("RGB", (1240, 1500), "white")
    d = ImageDraw.Draw(img)

    def put(x, y, s, size=34, bold=False, fill=(20, 20, 20)):
        d.text((x, y), s, font=printed(size, bold), fill=fill)

    put(70, 60, "Sharma Traders", 60, True)
    put(70, 140, "Wholesale grains, Bengaluru", 32, fill=GREY)
    put(70, 220, "Invoice No: INV-2087", 36, True)
    put(800, 220, "Date: 10-12-2026", 36, True)
    put(70, 280, "Bill to: " + SHOP, 36)
    d.line([(70, 350), (1170, 350)], fill="black", width=3)
    for x, s in ((70, "Item"), (620, "Qty"), (780, "Rate (Rs)"), (1000, "Amount (Rs)")):
        put(x, 370, s, 32, True)
    y = 440
    for item, qty, rate, amount in BILL:
        put(70, y, item)
        put(630, y, str(qty))
        put(800, y, f"{rate:,}")
        put(1030, y, f"{amount:,}")
        y += 70
    d.line([(70, y), (1170, y)], fill="black", width=2)
    for label, amount in (("Subtotal", "34,000"), ("Tax and transport", "4,000"),
                          ("Grand total", "38,000"), ("Paid (UPI)", "20,000"), ("Amount due", "18,000")):
        y += 66
        put(620, y, label, 36, True)
        put(1030, y, amount, 36, True)
    put(70, y + 110, "Payment status: PART PAID", 40, True, RED)
    put(70, 1430, "DEMO SAMPLE - synthetic data, not a real bill", 28, fill=GREY)
    return png(img)


KHATA_READING = {"document_type": "khata", "raw": {
    "entries": [{"date": f"2026-12-{d[:2]}", "description": w, "debit_inr": i, "credit_inr": o,
                 "running_balance_inr": b,
                 "counterparty": {"Paid Sharma Traders": "Sharma Traders",
                                  "Credit to Anitha": "Anitha"}.get(w, "Walk-in")}
                for d, w, i, o, b in MONEY],
    "stock": [dict(zip(("item", "unit", "opening", "received", "sold", "left"), row)) for row in STOCK],
    "outstanding_inr": 13350, "covered_start": "2026-12-01", "covered_end": "2026-12-14",
    "confidence": "medium", "notes": "Cash book with a stock register."}}

BILL_READING = {"document_type": "supplier_invoice", "raw": {
    "vendor_name": "Sharma Traders", "invoice_number": "INV-2087", "invoice_date": "2026-12-10",
    "billing_period": None,
    "line_items": [{"description": i, "qty": q, "unit_price_inr": r, "line_total_inr": a}
                   for i, q, r, a in BILL],
    "subtotal_inr": 34000, "tax_inr": 4000, "grand_total_inr": 38000, "amount_paid_inr": 20000,
    "amount_outstanding_inr": 18000, "payment_status": "part_paid", "confidence": "high",
    "notes": "Single purchase invoice; no billing period stated."}}


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    for name, data, reading in (("khata.png", khata(), KHATA_READING),
                                ("invoice.png", bill(), BILL_READING)):
        (ASSETS / name).write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()[:16]
        (EXTRACTIONS / f"{digest}.json").write_text(json.dumps(reading, indent=2))
        print("wrote", ASSETS / name)


if __name__ == "__main__":
    main()
