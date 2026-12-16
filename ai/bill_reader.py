"""Read a khata (ledger) or supplier-bill photo into totals and dates.

Uses the same provider call as the interview (ai.llm.complete).
"""
from __future__ import annotations

import re

from ai.interview import _to_number
from ai.llm import complete, parse_json_object

ALLOWED_MIME = {"image/jpeg", "image/png"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

PROMPT = """You are reading a photo of an Indian khata (ledger) page or a supplier bill.
Return ONLY a JSON object with these keys:
- document_type: "khata", "supplier_bill" or "other"
- vendor_name: string or null
- document_dates: array of dates as YYYY-MM-DD (empty array if none readable)
- total_amount_inr: number or null (the grand total, in INR, plain number)
- line_item_count: integer or null
- confidence: "low", "medium" or "high" (how legible the photo is)
- notes: short string describing anything unclear

Use null when something is unreadable. Do not guess numbers or dates."""


def read_bill(image_bytes: bytes, mime_type: str) -> dict:
    """Return extracted totals and dates. Raises LLMError (or ValueError) on failure."""
    if mime_type not in ALLOWED_MIME:
        raise ValueError("Upload a JPG or PNG photo.")
    if not image_bytes:
        raise ValueError("The uploaded file is empty.")
    raw = parse_json_object(
        complete(PROMPT, images=[(mime_type, image_bytes)], json_output=True)
    )
    dates = raw.get("document_dates") or []
    line_items = _to_number(raw.get("line_item_count"))
    confidence = str(raw.get("confidence") or "low").lower()
    return {
        "document_type": str(raw.get("document_type") or "other"),
        "vendor_name": raw.get("vendor_name") or None,
        "document_dates": [d for d in dates if isinstance(d, str) and DATE_RE.match(d)],
        "total_amount_inr": _to_number(raw.get("total_amount_inr")),
        "line_item_count": int(line_items) if line_items is not None else None,
        "confidence": confidence if confidence in {"low", "medium", "high"} else "low",
        "notes": str(raw.get("notes") or "").strip(),
        "source": "llm",
    }
