"""Render the DEMO01 supplier invoice and khata page as PNG images with
Pillow, and write the matching recorded-extraction JSON that demo mode uses.

Numbers match data/synthetic_merchants.py DEMO01 exactly. Deterministic —
run `python scripts/make_demo_docs.py` to (re)generate demo_assets/ and
demo_data/extractions/.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "demo_assets"
EXTRACTIONS = ROOT / "demo_data" / "extractions"

W, H = 640, 840
BG = (255, 252, 240)
FG = (30, 30, 30)


def _canvas(title: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 56], fill=(60, 50, 30))
    d.text((16, 18), title, fill=(255, 255, 255))
    return img, d


def make_invoice() -> bytes:
    img, d = _canvas("SUPPLIER INVOICE  (synthetic demo document)")
    lines = [
        "Sharma Traders, Bengaluru",
        "Invoice No: INV-1042        Date: 10-12-2026",
        "Bill To: Ravi Kirana Stores, Bengaluru",
        "",
        "Item                Qty   Rate      Amount",
        "Rice 25kg             10   3,000     30,000",
        "Cooking Oil 1L        20     200      4,000",
        "",
        "Subtotal                        34,000",
        "Tax (GST 12%)                     4,000",
        "Grand Total                      38,000",
        "Paid (UPI)                        20,000",
        "Amount Due                        18,000",
        "Payment Status: PART PAID",
        "",
        "NOTE: single purchase invoice. No billing period stated.",
    ]
    y = 80
    for ln in lines:
        d.text((24, y), ln, fill=FG)
        y += 26
    # fake stamp
    d.rectangle([380, 560, 600, 640], outline=(180, 40, 40), width=3)
    d.text((400, 580), "PAID\n20,000", fill=(180, 40, 40))
    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_khata() -> bytes:
    img, d = _canvas("KHATA PAGE  (synthetic demo document)")
    lines = [
        "Ravi Kirana Stores - khata  |  01-12-2026 to 14-12-2026",
        "",
        "Date        Particulars              Dr        Cr      Balance",
        "01-12       Cash sale                 3,500            3,500",
        "03-12       Cash sale                 4,000            7,500",
        "05-12       Paid Sharma Traders                 4,000   3,500",
        "07-12       Cash sale                 3,500            7,000",
        "09-12       Credit to Anitha                  1,500   5,500",
        "11-12       Cash sale                 4,000            9,500",
        "14-12       Cash sale                 3,850           13,350",
        "",
        "Closing balance: 13,350",
    ]
    y = 80
    for ln in lines:
        d.text((24, y), ln, fill=FG)
        y += 30
    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


INVOICE_EXTRACTION = {
    "document_type": "supplier_invoice",
    "raw": {
        "vendor_name": "Sharma Traders",
        "invoice_number": "INV-1042",
        "invoice_date": "2026-12-10",
        "billing_period": None,
        "line_items": [
            {"description": "Rice 25kg", "qty": 10, "unit_price_inr": 3000,
             "line_total_inr": 30000},
            {"description": "Cooking Oil 1L", "qty": 20, "unit_price_inr": 200,
             "line_total_inr": 4000},
        ],
        "subtotal_inr": 34000, "tax_inr": 4000, "grand_total_inr": 38000,
        "amount_paid_inr": 20000, "amount_outstanding_inr": 18000,
        "payment_status": "part_paid",
        "confidence": "high",
        "notes": "Single purchase invoice; no billing period stated.",
    },
}

KHATA_EXTRACTION = {
    "document_type": "khata",
    "raw": {
        "entries": [
            {"date": "2026-12-01", "description": "Cash sale", "debit_inr": 3500,
             "credit_inr": 0, "running_balance_inr": 3500, "counterparty": "Walk-in"},
            {"date": "2026-12-03", "description": "Cash sale", "debit_inr": 4000,
             "credit_inr": 0, "running_balance_inr": 7500, "counterparty": "Walk-in"},
            {"date": "2026-12-05", "description": "Paid Sharma Traders",
             "debit_inr": 0, "credit_inr": 4000, "running_balance_inr": 3500,
             "counterparty": "Sharma Traders"},
            {"date": "2026-12-07", "description": "Cash sale", "debit_inr": 3500,
             "credit_inr": 0, "running_balance_inr": 7000, "counterparty": "Walk-in"},
            {"date": "2026-12-09", "description": "Credit to Anitha",
             "debit_inr": 0, "credit_inr": 1500, "running_balance_inr": 5500,
             "counterparty": "Anitha"},
            {"date": "2026-12-11", "description": "Cash sale", "debit_inr": 4000,
             "credit_inr": 0, "running_balance_inr": 9500, "counterparty": "Walk-in"},
            {"date": "2026-12-14", "description": "Cash sale", "debit_inr": 3850,
             "credit_inr": 0, "running_balance_inr": 13350, "counterparty": "Walk-in"},
        ],
        "outstanding_inr": 13350,
        "covered_start": "2026-12-01", "covered_end": "2026-12-14",
        "confidence": "medium",
        "notes": "Cash-book page; debit = money in, credit = money out.",
    },
}


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    EXTRACTIONS.mkdir(parents=True, exist_ok=True)
    docs = {
        "demo_invoice.png": make_invoice(),
        "demo_khata.png": make_khata(),
    }
    payloads = {
        "demo_invoice.png": INVOICE_EXTRACTION,
        "demo_khata.png": KHATA_EXTRACTION,
    }
    for name, data in docs.items():
        (ASSETS / name).write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()[:16]
        (EXTRACTIONS / f"{digest}.json").write_text(
            json.dumps(payloads[name], indent=2, ensure_ascii=False))
        print(f"wrote {ASSETS / name}  ({len(data)} bytes)  "
              f"extraction -> demo_data/extractions/{digest}.json")


if __name__ == "__main__":
    main()
