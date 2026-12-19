"""Tests for bill_reader: schemas, arithmetic validation, period inference,
duplicates, ledger facts. No network — LLM calls are mocked or bypassed."""
import hashlib
import io
import json
from datetime import date

import pytest
from PIL import Image

import ai.bill_reader as br
from ai.evidence import EvidenceLedger, Period


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buf, format="PNG")
    return buf.getvalue()


PNG = _png()
MIME = "image/png"


def _recording(tmp_path, monkeypatch, payload: dict):
    digest = hashlib.sha256(PNG).hexdigest()[:16]
    (tmp_path / f"{digest}.json").write_text(json.dumps(payload))
    monkeypatch.setattr(br, "RECORDED_DIR", tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEMO_MODE", raising=False)


def _invoice_raw(**kw):
    raw = {
        "vendor_name": "Sharma Traders", "invoice_number": "INV-1042",
        "invoice_date": "2026-12-10",
        "billing_period": None,
        "line_items": [
            {"description": "Rice 25kg", "qty": 10, "unit_price_inr": 3000,
             "line_total_inr": 30000},
            {"description": "Oil 1L", "qty": 20, "unit_price_inr": 200,
             "line_total_inr": 4000},
        ],
        "subtotal_inr": 34000, "tax_inr": 0, "grand_total_inr": 34000,
        "amount_paid_inr": 20000, "amount_outstanding_inr": 14000,
        "payment_status": "part_paid", "confidence": "high", "notes": "",
    }
    raw.update(kw)
    return raw


def _khata_raw(**kw):
    raw = {
        "entries": [
            {"date": "2026-12-01", "description": "udhaar sale", "debit_inr": 3000,
             "credit_inr": 0, "running_balance_inr": 3000, "counterparty": "Walk-in"},
            {"date": "2026-12-05", "description": "payment received", "debit_inr": 0,
             "credit_inr": 1500, "running_balance_inr": 1500, "counterparty": "Walk-in"},
            {"date": "2026-12-14", "description": "udhaar sale", "debit_inr": 2500,
             "credit_inr": 0, "running_balance_inr": 4000, "counterparty": "Ramesh"},
        ],
        "outstanding_inr": 4000,
        "covered_start": "2026-12-01", "covered_end": "2026-12-14",
        "confidence": "medium", "notes": "",
    }
    raw.update(kw)
    return raw


def test_invoice_single_date_is_unknown_period(tmp_path, monkeypatch):
    _recording(tmp_path, monkeypatch,
               {"document_type": "supplier_invoice", "raw": _invoice_raw()})
    out = br.read_document(PNG, MIME, "M01")
    assert out["document_type"] == "supplier_invoice"
    assert out["status"] == "ok"
    inv = out["result"]
    assert inv["period"]["unknown"] is True          # single date != period
    fields = {f.field: f for f in out["facts"]}
    assert fields["invoice_total_inr"].value == 34000
    assert fields["invoice_total_inr"].verification_status == "document_extracted"
    assert fields["invoice_total_inr"].extraction_method == "llm_vision"
    assert fields["invoice_amount_outstanding_inr"].value == 14000
    # invoice outstanding must NOT shadow the declared supplier_dues field
    assert "supplier_dues_inr" not in fields
    assert fields["vendor_name"].value == "Sharma Traders"
    # invoice must NOT produce a monthly inventory purchase fact
    assert "inventory_purchase_inr" not in fields


def test_invoice_with_stated_period_gets_known_period(tmp_path, monkeypatch):
    _recording(tmp_path, monkeypatch, {"document_type": "supplier_invoice",
        "raw": _invoice_raw(billing_period={"start": "2026-11-01", "end": "2026-11-30"})})
    out = br.read_document(PNG, MIME, "M01")
    p = out["result"]["period"]
    assert p["unknown"] is False and p["start"] == "2026-11-01"


def test_invoice_arithmetic_failure_flagged_not_corrected(tmp_path, monkeypatch):
    bad = _invoice_raw(grand_total_inr=99999)  # subtotal+tax != grand total
    _recording(tmp_path, monkeypatch, {"document_type": "supplier_invoice", "raw": bad})
    out = br.read_document(PNG, MIME, "M01")
    assert out["status"] == "needs_verification"
    assert any("grand total" in i for i in out["issues"])
    # value is still recorded as extracted (not corrected)
    fields = {f.field: f for f in out["facts"]}
    assert fields["invoice_total_inr"].value == 99999


def test_invoice_qty_mismatch_flagged(tmp_path, monkeypatch):
    raw = _invoice_raw(line_items=[{"description": "x", "qty": 2,
        "unit_price_inr": 100, "line_total_inr": 999}],
        subtotal_inr=999, grand_total_inr=999, amount_paid_inr=0,
        amount_outstanding_inr=999)
    _recording(tmp_path, monkeypatch, {"document_type": "supplier_invoice", "raw": raw})
    out = br.read_document(PNG, MIME, "M01")
    assert any("qty x unit price" in i for i in out["issues"])


def test_khata_never_becomes_inventory_spend(tmp_path, monkeypatch):
    _recording(tmp_path, monkeypatch, {"document_type": "khata", "raw": _khata_raw()})
    out = br.read_document(PNG, MIME, "M01")
    assert out["status"] == "ok"
    fields = {f.field: f for f in out["facts"]}
    assert fields["khata_outstanding_inr"].value == 4000
    assert fields["khata_debit_total_inr"].value == 5500
    assert fields["khata_credit_total_inr"].value == 1500
    assert "inventory_purchase_inr" not in fields
    # khata period is its covered range, not a month
    p = fields["khata_outstanding_inr"].period
    assert p.start == date(2026, 12, 1) and p.end == date(2026, 12, 14)


def test_khata_running_balance_mismatch_flagged(tmp_path, monkeypatch):
    raw = _khata_raw(entries=[{"date": "2026-12-01", "description": "x",
        "debit_inr": 100, "credit_inr": 0, "running_balance_inr": 999,
        "counterparty": None}])
    _recording(tmp_path, monkeypatch, {"document_type": "khata", "raw": raw})
    out = br.read_document(PNG, MIME, "M01")
    assert out["status"] == "needs_verification"
    assert any("running balances" in i for i in out["issues"])


def test_low_confidence_invoice_needs_verification(tmp_path, monkeypatch):
    _recording(tmp_path, monkeypatch,
               {"document_type": "supplier_invoice", "raw": _invoice_raw(confidence="low")})
    out = br.read_document(PNG, MIME, "M01")
    assert out["status"] == "needs_verification"


def test_duplicate_invoice_detected(tmp_path, monkeypatch):
    _recording(tmp_path, monkeypatch,
               {"document_type": "supplier_invoice", "raw": _invoice_raw()})
    known = [{"document_id": "doc_old", "document_type": "supplier_invoice",
              "fingerprint": br._fingerprint("Sharma Traders", "INV-1042", 34000,
                                             date(2026, 12, 10))}]
    out = br.read_document(PNG, MIME, "M01", known_documents=known)
    assert out["status"] == "duplicate"
    assert out["duplicate_of"] == "doc_old"


def test_unknown_document_type(tmp_path, monkeypatch):
    _recording(tmp_path, monkeypatch, {"document_type": "other", "raw": {}})
    out = br.read_document(PNG, MIME, "M01")
    assert out["document_type"] == "other"
    assert out["facts"] == []


def test_demo_mode_without_recording_is_honest(tmp_path, monkeypatch):
    monkeypatch.setattr(br, "RECORDED_DIR", tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEMO_MODE", raising=False)
    out = br.read_document(PNG, MIME, "M01")
    assert out["status"] == "no_recording"
    assert "live mode" in out["issues"][0].lower()


def test_rejects_bad_mime_and_empty():
    with pytest.raises(ValueError):
        br.read_document(PNG, "application/pdf", "M01")
    with pytest.raises(ValueError):
        br.read_document(b"", MIME, "M01")


def test_ingest_adds_facts_to_ledger(tmp_path, monkeypatch):
    _recording(tmp_path, monkeypatch,
               {"document_type": "supplier_invoice", "raw": _invoice_raw()})
    out = br.read_document(PNG, MIME, "M01")
    led = EvidenceLedger("M01")
    br.ingest_document(out, led)
    assert led.latest("invoice_total_inr").value == 34000
    assert led.latest("invoice_total_inr").source_type == "supplier_invoice"
    assert led.latest("invoice_total_inr").verification_status == "document_extracted"


def test_negative_extracted_amount_dropped_not_corrected(tmp_path, monkeypatch):
    raw = _invoice_raw(grand_total_inr=-500, amount_outstanding_inr=-100)
    _recording(tmp_path, monkeypatch, {"document_type": "supplier_invoice", "raw": raw})
    out = br.read_document(PNG, MIME, "M01")
    fields = {f.field for f in out["facts"]}
    assert "invoice_total_inr" not in fields      # negative dropped, not flipped
    assert any("failed validation" in i for i in out["issues"])
