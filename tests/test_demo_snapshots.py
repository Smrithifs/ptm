"""D12: the scripted DEMO01 snapshot flow produces three memo snapshots —
before the cash-sales answer, immediately after it (a clarification-only
diff), and after document upload — each with a well-formed capacity block."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from demo_snapshots import run_demo_snapshots          # noqa: E402
from ai.credit_memo import diff_memos                  # noqa: E402


def test_three_snapshots_exist_with_capacity():
    snaps = run_demo_snapshots()
    assert set(snaps) == {"before_cash_sales", "after_cash_sales",
                          "after_documents"}
    for label, memo in snaps.items():
        cap = memo["repayment_capacity"]
        assert cap["status"] in {"indicative_range", "no_headroom",
                                 "insufficient_evidence"}
        assert "assumptions" in memo


def test_central_diff_is_clarification_only():
    """before/after cash-sales must differ ONLY through the cash_sales
    answer: declared cash appears, nothing else material changes."""
    snaps = run_demo_snapshots()
    changes = diff_memos(snaps["before_cash_sales"], snaps["after_cash_sales"])
    paths = {c["path"] for c in changes}
    assert paths, "answering cash_sales changed nothing"
    # every change is attributable to the cash_sales fact / its consequences
    allowed = ("cash_revenue_declared", "cogs_estimate",
               "reconciliation", "dimensions.reconciliation_status")
    assert all(any(a in p for a in allowed) for p in paths), paths
    # and the declared cash value itself is the new fact
    comp = {c["name"]: c for c in
            snaps["after_cash_sales"]["component_table"]}
    assert comp["cash_revenue_declared"]["value_inr"] == 90000


def test_documents_snapshot_has_document_evidence():
    snaps = run_demo_snapshots()
    after = snaps["after_documents"]
    comps = {c["name"]: c for c in after["component_table"]}
    # khata-supported cash now corroborates part of the declared cash
    assert comps["cash_revenue_corroborated"]["value_inr"] > 0
    assert comps["cash_in_hand"]["value_inr"] is not None
    # capacity is an honest outcome, never a clean range with hidden gaps
    assert after["repayment_capacity"]["status"] in {
        "indicative_range", "no_headroom", "insufficient_evidence"}
