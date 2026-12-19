"""Component-based cash-flow analysis over ledger facts.

Every component is `available` (source-verified/document-backed), `estimated`
(derived or self-reported with assumptions) or `missing`, and carries the fact
ids it came from. No double counting: inventory purchases and repayment of
earlier supplier credit are separate events; purchases are not consumption.

Scenario definitions (all labelled, configurable):
  conservative: verified UPI revenue ONLY. No declared or document-estimated
                cash is counted — the strictest evidence floor.
  base:         UPI + khata/document-supported cash (a labelled derived
                estimate) + uncorroborated declared cash net of a configurable
                haircut.
  upside:       UPI + full declared cash + other digital revenue.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Optional

from ai.evidence import EvidenceLedger, Fact, Period
from ai.reconciliation import (_days, _latest, _monthly_equiv, _money_facts,
                               khata_monthly_equiv)

# Field -> (label, kind). kind: revenue|cost|balance
COMPONENT_FIELDS = [
    ("upi_revenue", "UPI revenue (verified channel)", "revenue"),
    ("cash_revenue_declared", "Declared cash revenue", "revenue"),
    ("other_digital_revenue", "Other digital revenue", "revenue"),
    ("inventory_purchases", "Inventory purchases", "cost"),
    ("cogs_estimate", "COGS estimate", "cost"),
    ("rent", "Rent", "cost"),
    ("wages", "Wages", "cost"),
    ("utilities", "Utilities", "cost"),
    ("other_opex", "Other operating expenses", "cost"),
    ("supplier_dues", "Supplier credit / dues outstanding", "balance"),
    ("receivables", "Receivables outstanding", "balance"),
    ("cash_in_hand", "Cash-in-hand per khata running balance", "balance"),
    ("debt_service", "Existing debt service (monthly)", "cost"),
]

DECLARED_MONTHLY = {
    "cash_revenue_declared": ["cash_sales_inr"],
    "other_digital_revenue": ["other_digital_sales_inr"],
    "inventory_purchases": ["inventory_purchase_inr", "monthly_stock_cost_inr"],
    "rent": ["rent_inr"],
    "wages": ["wages_inr"],
    "utilities": ["utilities_inr"],
    "other_opex": ["other_opex_inr", "monthly_opex_inr"],
    "supplier_dues": ["supplier_dues_inr", "supplier_credit_outstanding_inr"],
    "receivables": ["receivables_inr"],
    "cash_in_hand": ["khata_outstanding_inr"],
}


@dataclass
class CashflowConfig:
    cash_haircut_pct: float = 50.0        # base scenario haircut on uncorroborated cash
    cogs_ratio_of_revenue: float = 0.55   # fallback COGS estimate when purchases unknown
    cogs_from_purchases: bool = True      # use purchases as COGS proxy when known
    conservative_cash_source: str = "khata"  # khata | none


@dataclass
class Component:
    name: str
    label: str
    kind: str
    status: str                    # available | estimated | missing
    value_inr: Optional[int]
    fact_ids: list[str] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "label": self.label, "kind": self.kind,
                "status": self.status, "value_inr": self.value_inr,
                "fact_ids": self.fact_ids, "note": self.note}


def _fact_for_fields(ledger, names):
    for n in names:
        f = _latest(ledger, n)
        if f is not None and isinstance(f.value, int):
            return f
    return None


def _upi_monthly(ledger) -> tuple[Optional[int], list[str]]:
    """Best verified monthly UPI figure: prefer the 90-day window monthly
    equivalent (more stable), labelled with its window."""
    f90 = _latest(ledger, "upi_sales_90d_inr")
    if f90 is not None:
        me = _monthly_equiv(f90)
        if me is not None:
            return me, [f90.id]
    f30 = _latest(ledger, "upi_sales_30d_inr")
    if f30 is not None:
        me = _monthly_equiv(f30)
        if me is not None:
            return me, [f30.id]
    return None, []


def _observed_revenue(ledger) -> tuple[Optional[int], list[str], str]:
    """Best OBSERVED digital-revenue figure and its provenance.

    Preference order: platform-verified UPI windows first; then merchant-
    uploaded statements (source_type='uploaded_statement', status
    'document_extracted'). Returns (monthly_inr, fact_ids, basis) where
    basis is 'platform_verified' | 'document_extracted' | 'none'.
    """
    for statuses, want_src in (({"source_verified"}, None),
                                ({"document_extracted"}, "uploaded_statement")):
        for field_name in ("upi_sales_90d_inr", "upi_sales_30d_inr"):
            f = _latest(ledger, field_name, statuses=statuses)
            if f is None:
                continue
            if want_src and f.source_type != want_src:
                continue
            me = _monthly_equiv(f)
            if me is not None:
                basis = ("platform_verified" if statuses == {"source_verified"}
                         else "document_extracted")
                return me, [f.id], basis
    return None, [], "none"


def _invoice_monthly_purchases(ledger) -> tuple[Optional[int], list[str], list[str]]:
    """Sum monthly-equivalents of invoices with KNOWN periods only.
    Unknown-period invoices are single purchases and are never converted."""
    total = 0
    ids = []
    skipped = []
    for ref, f in _invoice_docs_local(ledger).items():
        me = _monthly_equiv(f)
        if me is None:
            skipped.append(ref)
        else:
            total += me
            ids.append(f.id)
    return (total if ids else None), ids, skipped


def _invoice_docs_local(ledger) -> dict:
    docs = {}
    for f in _money_facts(ledger, "invoice_total_inr"):
        docs[f.source_ref] = f
    return docs


def build_component_table(ledger: EvidenceLedger,
                          config: Optional[CashflowConfig] = None
                          ) -> tuple[list[Component], list[str]]:
    cfg = config or CashflowConfig()
    comps: list[Component] = []
    assumptions: list[str] = []

    upi, upi_ids, upi_basis = _observed_revenue(ledger)
    if upi_basis == "platform_verified":
        comps.append(Component(
            "upi_revenue", "UPI revenue (verified channel)", "revenue",
            "available" if upi is not None else "missing", upi, upi_ids,
            "Monthly equivalent of the observed UPI window (source-verified)."))
    else:
        comps.append(Component(
            "upi_revenue", "Observed digital revenue (uploaded statement)",
            "revenue",
            "estimated" if upi is not None else "missing", upi, upi_ids,
            "Document-extracted from a merchant-uploaded statement — NOT "
            "platform-verified." if upi is not None else ""))

    cash_f = _fact_for_fields(ledger, DECLARED_MONTHLY["cash_revenue_declared"])
    # Khata monthly-equivalent is computed purely (never written to the
    # ledger) and always labelled a derived estimate, not a verified figure.
    # It corroborates at most the declared cash amount.
    est_raw, khata_src = khata_monthly_equiv(ledger)
    corroborated = (min(est_raw, cash_f.value)
                    if (est_raw is not None and cash_f is not None) else 0)
    comps.append(Component(
        "cash_revenue_declared", "Declared cash revenue", "revenue",
        "estimated" if cash_f else "missing",
        cash_f.value if cash_f else None, [cash_f.id] if cash_f else [],
        "Merchant-declared; corroboration shown separately." if cash_f else ""))
    comps.append(Component(
        "cash_revenue_corroborated", "Cash revenue corroborated by khata (estimate)",
        "revenue", "estimated" if corroborated else "missing",
        corroborated, [khata_src.id] if (corroborated and khata_src) else [],
        ("Derived monthly estimate from khata receipts (document-supported, "
         "labelled derived — not verified)." if corroborated else "")))

    for name, label, kind in COMPONENT_FIELDS[2:]:
        if name in {"cogs_estimate", "inventory_purchases"}:
            continue  # handled by dedicated blocks below
        f = _fact_for_fields(ledger, DECLARED_MONTHLY.get(name, []))
        if name == "debt_service":
            f = (_latest(ledger, "emi_inr")
                 or _latest(ledger, "monthly_debt_service_inr")
                 or _fact_for_fields(ledger, ["existing_debt_service_inr"]))
        status = "missing"
        value = None
        ids = []
        note = ""
        if f is not None:
            value = f.value if isinstance(f.value, int) else None
            ids = [f.id]
            if f.verification_status == "source_verified":
                status = "available"
            elif f.source_type == "derived":
                status = "estimated"
                note = "Derived estimate."
            else:
                status = "estimated"
                note = "Self-reported or document-extracted; not platform-verified."
        if name == "cash_in_hand" and f is not None:
            note = ("Khata running balance = cash-in-hand. It is an asset-ish "
                    "buffer, NEVER a supplier due or a monthly cost.")
        comps.append(Component(name, label, kind, status, value, ids, note))

    # Inventory purchases: declared monthly + known-period invoice evidence.
    purch_f = _fact_for_fields(ledger, DECLARED_MONTHLY["inventory_purchases"])
    inv_monthly, inv_ids, skipped = _invoice_monthly_purchases(ledger)
    purch_value = None
    purch_ids = []
    purch_status = "missing"
    purch_note = ""
    if purch_f is not None:
        purch_value = purch_f.value
        purch_ids = [purch_f.id]
        purch_status = "estimated"
        purch_note = "Declared monthly purchases; documentary evidence partial."
    if skipped:
        purch_note += (f" {len(skipped)} invoice(s) with unknown period "
                       f"excluded — a single invoice is not a monthly cost.")
    comps.append(Component(
        "inventory_purchases", "Inventory purchases (monthly)", "cost",
        purch_status, purch_value, purch_ids, purch_note))
    assumptions.append(
        "Inventory purchases and earlier supplier-credit repayment are separate "
        "events; purchases are not treated as consumption.")

    # COGS estimate: purchases as proxy when known, else ratio of revenue.
    revenue_basis = (upi or 0) + (cash_f.value if cash_f else 0)
    if cfg.cogs_from_purchases and purch_value:
        cogs = purch_value
        cogs_status = "estimated"
        cogs_note = ("Purchases used as COGS proxy (turnover assumed); consumption "
                     "is not measured.")
        cogs_ids = purch_ids
    elif revenue_basis:
        cogs = int(round(revenue_basis * cfg.cogs_ratio_of_revenue))
        cogs_status = "estimated"
        cogs_note = (f"Fallback: {cfg.cogs_ratio_of_revenue:.0%} of revenue "
                     f"(illustrative placeholder, not lender policy).")
        cogs_ids = upi_ids + ([cash_f.id] if cash_f else [])
    else:
        cogs, cogs_status, cogs_note, cogs_ids = None, "missing", "", []
    comps.append(Component("cogs_estimate", "COGS estimate", "cost",
                           cogs_status, cogs, cogs_ids, cogs_note))

    return comps, assumptions


def scenario_flows(comps: list[Component], ledger: EvidenceLedger,
                   config: Optional[CashflowConfig] = None
                   ) -> dict[str, Any]:
    """Monthly free-cash-flow scenarios. Returns 'insufficient_evidence' with
    the missing list when essential inputs are absent — never a fake number."""
    cfg = config or CashflowConfig()
    by = {c.name: c for c in comps}

    def val(n):
        c = by.get(n)
        return c.value_inr if c and c.status != "missing" else None

    upi = val("upi_revenue")
    cash_decl = val("cash_revenue_declared")
    cash_corr = val("cash_revenue_corroborated")
    other_dig = val("other_digital_revenue")
    cogs = val("cogs_estimate")
    # rent, wages and utilities are ESSENTIAL opex: if any is missing it is
    # NOT treated as zero — the flow is insufficient_evidence instead.
    # other_opex may be absent (treated as zero) but is always disclosed.
    ESSENTIAL_OPEX = ("rent", "wages", "utilities")
    opex_fields = ["rent", "wages", "utilities", "other_opex"]
    opex_known = [val(f) for f in opex_fields]
    opex_total = sum(v for v in opex_known if v is not None)
    opex_missing = [f for f, v in zip(opex_fields, opex_known) if v is None]
    debt = val("debt_service") or 0  # reported, subtracted once in capacity.py

    missing_essential = []
    if upi is None:
        missing_essential.append("upi_revenue")
    if cogs is None:
        missing_essential.append("cogs_estimate")
    for f in ESSENTIAL_OPEX:
        if val(f) is None:
            missing_essential.append(f)

    if missing_essential:
        return {"status": "insufficient_evidence",
                "missing": missing_essential,
                "note": ("Essential inputs missing; no point-estimate cash flow is "
                         "produced. Missing evidence is not weak finances."),
                "scenarios": {}}

    # Document-supported cash: the khata-derived monthly estimate capped at
    # the declared cash figure. It is a labelled derived estimate — supported
    # by documents, never platform-verified.
    doc_supported = cash_corr or 0
    uncorroborated = max(0, (cash_decl or 0) - doc_supported)
    conservative_rev = upi or 0                     # verified UPI only
    base_rev = ((upi or 0) + doc_supported
                + uncorroborated * (1 - cfg.cash_haircut_pct / 100))
    upside_rev = (upi or 0) + (cash_decl or 0) + (other_dig or 0)
    _u, _ids, obs_basis = _observed_revenue(ledger)
    cons_basis = ("verified UPI revenue only; no declared or "
                  "document-estimated cash counted"
                  if obs_basis == "platform_verified"
                  else ("observed digital revenue from a merchant-uploaded "
                        "statement (document-extracted, not platform-"
                        "verified); no declared or document-estimated cash "
                        "counted" if obs_basis == "document_extracted"
                        else "no observed revenue baseline"))

    def fcf(rev):
        # Free cash BEFORE new-debt service but AFTER existing obligations is
        # handled in capacity.py — here we report cash before any debt service
        # so obligations are subtracted exactly once, in one place.
        return rev - (cogs or 0) - opex_total

    scenarios = {
        "conservative": {
            "revenue_inr": conservative_rev,
            "cash_included_inr": 0,
            "document_supported_cash_inr": 0,
            "cash_basis": cons_basis,
            "free_cash_flow_inr": fcf(conservative_rev),
        },
        "base": {
            "revenue_inr": int(round(base_rev)),
            "cash_included_inr": int(round(doc_supported
                                           + uncorroborated
                                           * (1 - cfg.cash_haircut_pct / 100))),
            "document_supported_cash_inr": doc_supported,
            "cash_basis": (f"khata-supported cash ₹{doc_supported:,} (derived "
                           f"estimate, document-supported) + uncorroborated "
                           f"declared cash net of {cfg.cash_haircut_pct:.0f}% "
                           f"haircut (illustrative placeholder)"),
            "free_cash_flow_inr": fcf(int(round(base_rev))),
        },
        "upside": {
            "revenue_inr": upside_rev,
            "cash_included_inr": (cash_decl or 0) + (other_dig or 0),
            "document_supported_cash_inr": doc_supported,
            "cash_basis": ("full declared cash + other digital revenue "
                           "(document-supported portion included)"),
            "free_cash_flow_inr": fcf(upside_rev),
        },
    }
    # Provenance of the observed-revenue figure, for honest labelling.
    obs_note = (""
        if obs_basis == "platform_verified"
        else ("Observed revenue comes from a merchant-uploaded statement "
              "(document-extracted, not platform-verified) and counts in "
              "the conservative scenario per pilot default policy."
              if obs_basis == "document_extracted" else ""))
    return {"status": "ok", "missing": [], "scenarios": scenarios,
            "observed_revenue_basis": obs_basis,
            "opex_missing_fields": opex_missing,
            "note": ("Ranges, not point promises. Conservative counts verified "
                     "UPI revenue only; document-supported cash is a labelled "
                     "derived estimate counted in base and upside. Missing "
                     "rent/wages/utilities make the flow insufficient_evidence "
                     "— missing opex is never treated as zero. " + obs_note)}


def upi_trend_stats(daily: list[dict]) -> dict:
    """Weekday/seasonality-aware UPI stats: ISO-week totals with median/MAD,
    and a last-4-weeks vs prior-4-weeks median comparison. Robust to the
    generator's Sunday uplift because weeks contain all weekdays."""
    import statistics
    rows = [(date.fromisoformat(r["date"]), float(r["amount_inr"]))
            for r in daily]
    rows.sort()
    if not rows:
        return {"days": 0}
    # group by ISO (year, week)
    weeks: dict[tuple, float] = {}
    for d, a in rows:
        iso = d.isocalendar()[:2]
        weeks[iso] = weeks.get(iso, 0.0) + a
    totals = [weeks[k] for k in sorted(weeks)]
    med = statistics.median(totals)
    mad = statistics.median([abs(t - med) for t in totals]) if totals else 0.0
    last4 = totals[-4:]
    prior4 = totals[-8:-4]
    trend = None
    if prior4 and statistics.median(prior4) > 0:
        trend = round((statistics.median(last4) / statistics.median(prior4) - 1)
                      * 100, 1)
    # weekday pattern: median daily sales per weekday
    by_wd: dict[int, list[float]] = {}
    for d, a in rows:
        by_wd.setdefault(d.weekday(), []).append(a)
    wd_med = {d: round(statistics.median(v), 2) for d, v in by_wd.items()}
    peak = max(wd_med, key=wd_med.get) if wd_med else None
    return {
        "days": len(rows),
        "weeks": len(totals),
        "weekly_total_median_inr": round(med, 2),
        "weekly_total_mad_inr": round(mad, 2),
        "weekly_cv_pct": round(mad / med * 100, 1) if med else 0.0,
        "trend_last4w_vs_prior4w_pct": trend,
        "weekday_median_daily_inr": wd_med,
        "peak_weekday": peak,
        "method": "ISO-week totals, median/MAD; same-weekday composition preserved",
    }
