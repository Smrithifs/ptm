#!/usr/bin/env python3
"""Live-provider smoke check. NEVER run in tests — requires real env keys.

Sends (1) one tiny text request and (2) the synthetic demo invoice image to
the configured provider, validates both responses against the existing
Pydantic schemas, and prints provider + model ID + pass/fail.

Never prints API keys or document text. Exits non-zero on any failure.

Usage:
    LLM_PROVIDER=gemini LLM_API_KEY=... python scripts/live_check.py
    # optional: LLM_MODEL=... to override the default model
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel

from ai import llm
from ai.bill_reader import _live_extract, Classification


class TinyReply(BaseModel):
    ok: bool
    echo: str


def _ctx() -> llm.ProcessingContext:
    # The operator running this script attests consent on behalf of the
    # check itself; no merchant data is sent — only a synthetic invoice.
    return llm.ProcessingContext(ai_processing_consent=True,
                                 provider_enabled=True,
                                 user_id="live-check", case_id="live-check")


def main() -> int:
    name = llm.provider_name()
    if name == "mock" or llm.demo_mode() or not llm.api_key():
        print("SKIP: no live provider configured "
              "(DEMO_MODE set, LLM_PROVIDER=mock, or no API key).")
        return 2
    try:
        _, _, model = llm._resolve()
    except Exception as exc:
        print(f"FAIL resolve: {type(exc).__name__}: {exc}")
        return 1
    print(f"provider={name} model={model}")
    ctx = _ctx()
    failures = []

    # 1. tiny text request, schema-validated
    try:
        reply = llm.complete_json(
            'Reply with JSON only: {"ok": true, "echo": "bolo"}',
            TinyReply, task="live_check_text", ctx=ctx)
        ok = reply.ok and reply.echo == "bolo"
        print(f"text request : {'PASS' if ok else 'FAIL (bad payload)'}")
        if not ok:
            failures.append("text")
    except Exception as exc:
        print(f"text request : FAIL {type(exc).__name__}: {exc}")
        failures.append("text")

    # 2. synthetic demo invoice image through the real extraction path
    img = (Path(__file__).resolve().parent.parent
           / "demo_assets" / "demo_invoice.png").read_bytes()
    try:
        out = _live_extract(img, "image/png", ctx=ctx)
        dtype = out.get("document_type")
        # validate the extraction payloads against their schemas
        if dtype == "supplier_invoice":
            from ai.bill_reader import SupplierInvoiceOut
            SupplierInvoiceOut.model_validate(out.get("raw") or {})
        elif dtype == "khata":
            from ai.bill_reader import KhataLedgerOut
            KhataLedgerOut.model_validate(out.get("raw") or {})
        else:
            Classification.model_validate({"document_type": dtype})
        print(f"invoice image: PASS (classified={dtype})")
    except Exception as exc:
        # sanitised: type + message only, never the image or raw output
        print(f"invoice image: FAIL {type(exc).__name__}: {exc}")
        failures.append("invoice")

    print("RESULT:", "PASS" if not failures else f"FAIL {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
