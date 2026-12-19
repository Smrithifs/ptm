"""Credit memo assembly: deterministic, traceable, never a verdict.

Every lender-facing number traces to fact IDs via the component table and
discrepancies. Memo versions are comparable — diff_memos() lists every changed
number and the facts behind it. The lender makes the final decision.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from ai.capacity import (CapacityConfig, memo_dimensions, repayment_capacity)
from ai.cashflow import (CashflowConfig, build_component_table, scenario_flows,
                         upi_trend_stats)
from ai.evidence import EvidenceLedger
from ai.reconciliation import ReconConfig, run_reconciliation

LENDER_NOTE = ("Decision support only. This memo reports facts, flags and an "
               "indicative range computed from stated assumptions. The lender "
               "makes the final decision.")

SYNTHETIC_NOTE = ("All underlying data is synthetic. Capacity figures use "
                  "illustrative placeholder assumptions, not lender policy. "
                  "No validated prediction accuracy is claimed.")


def build_memo(ledger: EvidenceLedger, merchant: Optional[dict] = None,
               documents: Optional[list[dict]] = None,
               version: str = "final",
               cashflow_config: Optional[CashflowConfig] = None,
               capacity_config: Optional[CapacityConfig] = None,
               recon_config: Optional[ReconConfig] = None) -> dict:
    merchant = merchant or {}
    comps, assumptions = build_component_table(ledger, cashflow_config)
    flows = scenario_flows(comps, ledger, cashflow_config)
    cap_cfg = capacity_config or CapacityConfig()
    capacity = repayment_capacity(ledger, flows, cap_cfg)
    report = run_reconciliation(ledger, recon_config, documents=documents)
    dims = memo_dimensions(ledger, comps, flows, report, capacity)

    return {
        "merchant_id": ledger.merchant_id,
        "merchant_name": merchant.get("name", ledger.merchant_id),
        "shop_type": merchant.get("shop_type", ""),
        "city": merchant.get("city", ""),
        "version": version,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "upi_trend": upi_trend_stats(merchant.get("upi_daily", [])),
        "component_table": [c.to_dict() for c in comps],
        "scenarios": flows,
        "repayment_capacity": capacity,
        "reconciliation": report.to_dict(),
        "dimensions": dims,
        "assumptions": assumptions + capacity.get("assumptions", []),
        "lender_note": LENDER_NOTE,
        "synthetic_note": SYNTHETIC_NOTE,
    }


def _walk_numbers(obj: Any, path: str = "") -> dict[str, Any]:
    """Flatten numeric leaves to {path: value} for diffing."""
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(_walk_numbers(v, f"{path}.{k}" if path else k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(_walk_numbers(v, f"{path}[{i}]"))
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out[path] = obj
    return out


def _component_fact_ids(memo: dict, name: str) -> list[str]:
    table = memo.get("component_table", {})
    rows = table.values() if isinstance(table, dict) else table
    for c in rows:
        if c.get("name") == name:
            return c.get("fact_ids", [])
    return []


def _name_components(memo: dict) -> dict:
    """Return a copy of the memo with component_table keyed by component name
    so diff paths are human-readable (component_table.rent.value_inr)."""
    m = dict(memo)
    m["component_table"] = {c.get("name", f"#{i}"): c
                            for i, c in enumerate(memo.get("component_table", []))}
    return m


def diff_memos(before: dict, after: dict) -> list[dict]:
    """Every changed number between two memo versions, with the facts that
    caused it where the component table identifies them."""
    before, after = _name_components(before), _name_components(after)
    b = _walk_numbers(before)
    a = _walk_numbers(after)
    paths = sorted(set(b) | set(a))
    changes = []
    for p in paths:
        bv, av = b.get(p), a.get(p)
        if bv == av:
            continue
        entry = {"path": p, "before": bv, "after": av}
        parts = p.split(".")
        if "component_table" in parts:
            name = parts[parts.index("component_table") + 1]
            entry["fact_ids"] = _component_fact_ids(after, name) or \
                _component_fact_ids(before, name)
        changes.append(entry)
    return changes
