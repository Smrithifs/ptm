"""Memo building blocks shared by the demo and pilot screens.

Everything here only *displays* numbers produced by the engine in ai/. No
financial figure is calculated in the UI beyond adding up displayed parts.
"""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from ai.bill_reader import khata_analysis
from ui.theme import CLAIM, FONT, INK, MUTED, PAPER, PROVEN, html, inr, text

FIELD_LABELS = {
    "upi_sales_30d_inr": "UPI sales, last 30 days",
    "upi_sales_90d_inr": "UPI sales, last 90 days",
    "monthly_sales_inr": "Monthly sales", "cash_sales_inr": "Monthly cash sales",
    "other_digital_sales_inr": "Other app and card sales",
    "inventory_purchase_inr": "Monthly stock purchases",
    "supplier_credit_days": "Supplier credit days",
    "supplier_dues_inr": "Owed to suppliers", "rent_inr": "Rent",
    "wages_inr": "Wages", "utilities_inr": "Utilities",
    "receivables_inr": "Owed by customers",
    "existing_debt_inr": "Outstanding loans",
    "monthly_debt_service_inr": "Monthly instalments",
    "loan_purpose": "Loan purpose", "requested_amount_inr": "Amount requested",
    "emi_inr": "Loan instalment on record", "repayment_status": "Repayment record",
    "vendor_name": "Supplier", "invoice_number": "Invoice number",
    "invoice_total_inr": "Invoice total", "invoice_subtotal_inr": "Subtotal",
    "invoice_tax_inr": "Tax", "invoice_amount_paid_inr": "Paid so far",
    "invoice_amount_outstanding_inr": "Still to pay",
    "khata_outstanding_inr": "Closing cash balance",
    "khata_debit_total_inr": "Cash received",
    "khata_credit_total_inr": "Cash paid out",
}
STATUS_LABELS = {
    "source_verified": "Verified by platform", "document_extracted": "From a document",
    "merchant_declared": "Merchant's word", "cross_source_corroborated": "Corroborated",
    "unverified": "Unverified", "contradictory": "Contradictory"}
ISSUE_TITLES = {
    "unexplained_sales_gap": "Sales are higher than the evidence shows",
    "declared_below_observed": "Stated sales are lower than UPI receipts",
    "stock_spend_vs_invoice": "Stock spending does not match invoices",
    "unexplained_supplier_dues": "Supplier dues are only partly documented",
    "dues_contradicted_by_documents": "Documents contradict the stated dues"}


def label(field: str) -> str:
    return FIELD_LABELS.get(field, field.replace("_inr", "").replace("_", " ").capitalize())


def money(field: str, value) -> str:
    if isinstance(value, (int, float)) and field.endswith("_inr"):
        return inr(value)
    return str(value)


def _component(memo: dict, name: str):
    return next((c.get("value_inr") for c in memo.get("component_table", [])
                 if c.get("name") == name), None)


def _gap(memo: dict) -> dict | None:
    return next((d for d in memo.get("reconciliation", {}).get("data_inconsistencies", [])
                 if d["type"] == "unexplained_sales_gap"), None)


def _declared_sales(memo: dict):
    gap = _gap(memo)
    if gap:
        return gap["compared"].get("declared_monthly_inr")
    return next((d["value"] for d in memo.get("reconciliation", {})
                 .get("unresolved_declarations", [])
                 if d["field"] == "monthly_sales_inr"), None)


# ------------------------------------------------------------- proof bar

def proof_bar(memo: dict, who: str = "The merchant") -> None:
    """Claimed monthly sales split into verified, documented and unsupported."""
    upi = _component(memo, "upi_revenue")
    declared, gap = _declared_sales(memo), _gap(memo)
    verified_label = ("UPI, verified by platform"
                      if memo.get("scenarios", {}).get("observed_revenue_basis",
                                                       "platform_verified") == "platform_verified"
                      else "From uploaded statement")
    if gap:
        paper = gap.get("supported_amount_inr") or 0
        word = gap.get("unsupported_amount_inr") or 0
        proven = declared - paper - word
        claim = (f"{who} says {inr(declared)} a month. "
                 f"Evidence supports {inr(proven + paper)}.")
        parts = [("proven", proven, verified_label),
                 ("paper", paper, "Cash book, estimated monthly"),
                 ("word", word, "No evidence yet")]
    elif upi is not None:
        if declared is None:
            claim = f"UPI shows {inr(upi)} a month. {who} has not stated sales yet."
        else:
            claim = f"{who} says {inr(declared)} a month. UPI shows {inr(upi)}."
        parts = [("proven", upi, verified_label)]
    else:
        html('<p class="bc-claim">No sales evidence yet.</p>'
             '<p class="bc-sub">Upload a statement or connect UPI records to start.</p>')
        return
    parts = [p for p in parts if p[1]]
    bar = "".join(f'<i class="bc-{k}" style="flex:{v} 1 0" title="{text(n)}: {inr(v)}"></i>'
                  for k, v, n in parts)
    key = "".join(f'<div><i class="bc-{k}"></i><b>{inr(v)}</b><span>{text(n)}</span></div>'
                  for k, v, n in parts)
    html(f'<p class="bc-claim">{text(claim)}</p><div class="bc-bar" role="img" '
         f'aria-label="{text(claim)}">{bar}</div><div class="bc-key">{key}</div>')


def stock_table(result: dict) -> None:
    """Quantities written in the khata's stock register. Context only, not money."""
    rows = result.get("stock") or []
    if not rows:
        khata_notes(result)
        return
    body = "".join(
        f"<tr><td>{text(str(s['item']))}</td>" + "".join(
            f"<td>{s[k]:g} {text(str(s['unit'] or ''))}</td>" if s[k] is not None else "<td>-</td>"
            for k in ("opening", "received", "sold", "left")) + "</tr>"
        for s in rows)
    html('<p><b>Stock register</b></p><table style="width:100%;text-align:left">'
         "<tr><th>Item</th><th>At start</th><th>Received</th><th>Sold</th><th>Left</th></tr>"
         f"{body}</table>")
    khata_notes(result)


def khata_notes(result: dict) -> None:
    lines = khata_analysis(result)
    if lines:
        html("<p><b>What the khata shows</b></p><ul>"
             + "".join(f"<li>{text(x)}</li>" for x in lines) + "</ul>")


# ------------------------------------------------------ closing review

def next_steps(memo: dict) -> list[str]:
    """What would strengthen the file. Never an approve or decline."""
    steps = []
    gap = _gap(memo)
    if gap and gap.get("unsupported_amount_inr"):
        steps.append(f"Back up the remaining {inr(gap['unsupported_amount_inr'])} a month: "
                     "a longer khata record, cash receipts or a bank statement.")
    recon = memo.get("reconciliation", {})
    open_items = [d for d in recon.get("data_inconsistencies", [])
                  if d["resolution_status"] != "explained" and d["type"] != "unexplained_sales_gap"]
    steps += [f"Clear up: {ISSUE_TITLES.get(d['type'], label(d['type'])).lower()}." for d in open_items]
    cap = memo.get("repayment_capacity", {})
    if cap.get("status") == "insufficient_evidence":
        missing = ", ".join(str(m).replace("_", " ") for m in cap.get("missing", []))
        steps.append(f"Answer or document: {missing or 'the essential costs'}.")
    elif cap.get("status") == "no_headroom":
        steps.append("Verified cash does not yet cover this month's dues. Look again after "
                     "supplier dues are paid down or more sales are verified.")
    return steps or ["The figures are consistent. A lender can now review the file."]


def closing_review(memo: dict) -> None:
    upi, declared, gap = _component(memo, "upi_revenue"), _declared_sales(memo), _gap(memo)
    if gap and declared:
        backed = declared - (gap.get("unsupported_amount_inr") or 0)
        summary = (f"Of the {inr(declared)} a month stated, {inr(backed)} is backed by evidence "
                   f"({backed / declared:.0%}).")
    elif upi is not None:
        summary = f"UPI shows {inr(upi)} a month" + (f" against {inr(declared)} stated." if declared else ".")
    else:
        summary = "There is no sales evidence yet."
    html(f'<div class="bc-issue"><h4>Final review</h4><p>{text(summary)}</p>'
         '<p><b>Suggested next steps</b></p><ul>'
         + "".join(f"<li>{text(s)}</li>" for s in next_steps(memo))
         + '</ul><p class="bc-sub">A person makes the lending decision.</p></div>')


# -------------------------------------------------------------- capacity

def range_block(memo: dict, requested=None) -> None:
    cap = memo.get("repayment_capacity", {})
    rng = cap.get("indicative_principal_inr") or {}
    if cap.get("status") == "indicative_range" and rng.get("high"):
        head = f"{inr(rng['low'])} to {inr(rng['high'])}"
        sub = "Indicative range from verified cash flow. Not an offer."
    elif cap.get("status") == "insufficient_evidence":
        head = "Not enough evidence"
        missing = ", ".join(str(m).replace("_", " ") for m in cap.get("missing", []))
        sub = f"Still needed: {missing}." if missing else "Essential figures are missing."
    else:
        head = "No room shown yet"
        sub = ("Verified cash flow does not cover current obligations plus the "
               "safety buffer. Unverified cash is not counted.")
    ask = f"Requested: <b>{inr(requested)}</b>. " if requested else ""
    html(f'<div class="bc-range">{text(head)}</div><p class="bc-sub">{ask}{text(sub)}</p>')


def capacity_khata(memo: dict) -> None:
    """The capacity calculation, written out like a page of the khata."""
    cap = memo.get("repayment_capacity", {})
    if "conservative_fcf_inr" not in cap:
        return
    fcf, emi = cap["conservative_fcf_inr"], cap["existing_obligations_inr"]
    dues = cap["supplier_dues_monthly_outflow_inr"]
    buffer_ = round((emi + dues) * cap["safety_buffer_pct"] / 100)
    left = fcf - emi - dues - buffer_
    rows = [("head", "Each month", "₹"),
            ("", "Left after costs, verified sales only", inr(fcf)),
            ("", "Loan instalments", inr(-emi)),
            ("", "Supplier dues falling due", inr(-dues)),
            ("", f"Safety buffer, {cap['safety_buffer_pct']:.0f}%", inr(-buffer_)),
            ("total", "Available for a new instalment" if left > 0 else "Short by",
             inr(abs(left)))]
    html('<div class="bc-khata">' + "".join(
        f'<div class="{c}"><span>{text(a)}</span><span>{b}</span></div>'
        for c, a, b in rows) + "</div>")


# ---------------------------------------------------------------- charts

def _style(chart, height):
    return (chart.properties(height=height).configure_view(strokeWidth=0)
            .configure(font=FONT.replace("'", ""), background="transparent")
            .configure_axis(labelColor=MUTED, titleColor=MUTED, gridColor="#8E1B2E",
                            domain=False, ticks=False, labelFontSize=13, labelPadding=8))


def upi_chart(daily: list[dict], height: int = 220) -> None:
    df = pd.DataFrame(daily)
    df["date"] = pd.to_datetime(df["date"])
    df["shown"] = df["amount_inr"].map(inr)
    x = alt.X("date:T", title=None, axis=alt.Axis(format="%d %b", grid=False, tickCount=6))
    y = alt.Y("amount_inr:Q", title=None,
              axis=alt.Axis(tickCount=4, labelExpr="'₹' + format(datum.value, ',')"))
    tip = [alt.Tooltip("date:T", format="%a %d %b", title="Day"),
           alt.Tooltip("shown:N", title="UPI sales"),
           alt.Tooltip("txn_count:Q", title="Payments")]
    hover = alt.selection_point(fields=["date"], nearest=True, on="pointerover", empty=False)
    base = alt.Chart(df)
    area = base.mark_area(color=PROVEN, opacity=.1).encode(x=x, y=y)
    line = base.mark_line(color=PROVEN, strokeWidth=2).encode(x=x, y=y)
    dot = base.mark_circle(color=PROVEN, size=90).encode(
        x=x, y=y, tooltip=tip,
        opacity=alt.condition(hover, alt.value(1), alt.value(0))).add_params(hover)
    st.altair_chart(_style(area + line + dot, height), theme=None, width="stretch")


SCENARIO_NAMES = {"conservative": "Verified only", "base": "Expected", "upside": "All claims true"}


def scenario_chart(memo: dict) -> None:
    flows = memo.get("scenarios", {})
    if flows.get("status") != "ok":
        missing = ", ".join(str(m).replace("_", " ") for m in flows.get("missing", []))
        st.info(f"Cash flow can't be worked out yet. Still needed: {missing}.",
                icon=":material/pending:")
        return
    kinds = ["Verified UPI", "Cash book", "Merchant's word"]
    rows, free = [], []
    for key, name in SCENARIO_NAMES.items():
        sc = flows["scenarios"][key]
        doc = sc["document_supported_cash_inr"]
        split = [sc["revenue_inr"] - sc["cash_included_inr"], doc, sc["cash_included_inr"] - doc]
        for i, (k, v) in enumerate(zip(kinds, split)):
            if v > 0:
                rows.append({"case": name, "kind": k, "order": i, "value": v, "shown": inr(v)})
        free.append({"case": name, "value": sc["revenue_inr"],
                     "note": f"{inr(sc['free_cash_flow_inr'])} left after costs"})
    order = list(SCENARIO_NAMES.values())
    top = max(f["value"] for f in free)
    y = alt.Y("case:N", sort=order, title=None, axis=alt.Axis(labelFontSize=15, labelColor=INK))
    bars = alt.Chart(pd.DataFrame(rows)).mark_bar(size=26, stroke="#fff", strokeWidth=2).encode(
        y=y, x=alt.X("value:Q", stack="zero", title=None, scale=alt.Scale(domain=[0, top * 1.42]), axis=None),
        color=alt.Color("kind:N", scale=alt.Scale(domain=kinds, range=[PROVEN, PAPER, CLAIM]),
                        legend=alt.Legend(title=None, orient="top", labelFontSize=14, labelColor=INK)),
        order="order:Q",
        tooltip=[alt.Tooltip("case:N", title="Scenario"), alt.Tooltip("kind:N", title="Source"),
                 alt.Tooltip("shown:N", title="Monthly")])
    notes = alt.Chart(pd.DataFrame(free)).mark_text(align="left", dx=8, fontSize=14, color=INK).encode(
        y=y, x="value:Q", text="note:N")
    st.altair_chart(_style(bars + notes, 200), theme=None, width="stretch")


# ------------------------------------------------- findings and dimensions

def issues(memo: dict) -> None:
    recon = memo.get("reconciliation", {})
    found = [d for d in recon.get("data_inconsistencies", [])
             if d["resolution_status"] != "explained"]
    cards = [(ISSUE_TITLES.get(d["type"], label(d["type"])), d["explanation"]) for d in found]
    cards += [(label(r["type"]), r["reason"]) for r in recon.get("potential_risks", [])]
    if not cards:
        st.success("Nothing contradicts the merchant's answers so far.", icon=":material/check_circle:")
    for title, why in cards:
        html(f'<div class="bc-issue"><h4>{text(title)}</h4><p>{text(why)}</p></div>')
    missing = recon.get("missing_information", []) + [
        e if isinstance(e, dict) else {"field": "document", "reason": e}
        for e in recon.get("extraction_issues", [])]
    if missing:
        with st.expander(f"Missing or unclear information ({len(missing)})"):
            for m in missing:
                name = label(str(m.get("field") or m.get("type") or "document"))
                st.markdown(f"**{name}**: {m.get('reason') or m.get('explanation') or ''}")


_TONE = {"stable": "ok", "high": "ok", "good": "ok", "clean": "ok", "indicative_range": "ok",
         "negative": "bad", "poor": "bad", "low": "warn", "tight": "warn", "open_items": "warn",
         "partially_explained": "warn", "no_headroom": "warn", "insufficient_evidence": "warn",
         "medium": "warn", "fair": "warn"}
_STATE = {"indicative_range": "Range available", "no_headroom": "No room shown",
          "insufficient_evidence": "Not enough evidence", "partially_explained": "Partly explained",
          "open_items": "Open questions", "no_documents": "No documents"}


def dimensions(memo: dict) -> None:
    d = memo.get("dimensions", {})
    if not d:
        return
    rec, ob, ev = d["reconciliation_status"], d["existing_obligations"], d["evidence_completeness"]
    fin, eq = d["financial_condition"], d["extraction_quality"]
    avail = d["repayment_capacity"].get("available_for_new_debt_inr")
    rows = [
        ("Cash flow", fin["status"], f"{fin['conservative_margin_pct']}% margin on verified sales alone"
         if "conservative_margin_pct" in fin else "Needs rent, wages and utilities"),
        ("Evidence", ev["status"], "All essential figures present" if not ev["missing"] else
         "Missing " + ", ".join(m.replace("_", " ") for m in ev["missing"])),
        ("Document reading", eq["status"], f"Average reading confidence {eq['mean_confidence']:.0%}"
         if "mean_confidence" in eq else "No documents read yet"),
        ("Agreement", rec["status"], f"{rec['open_discrepancies']} difference(s) still open"),
        ("Room to repay", d["repayment_capacity"]["status"],
         f"{inr(avail)} a month for a new instalment" if avail is not None else "Cannot be worked out yet"),
        ("Existing obligations", "", f"{inr(ob['monthly_service_inr'])} a month in instalments, "
         f"{ob['late_count_12m']} late and {ob['missed_count_12m']} missed in 12 months"),
    ]
    html('<div class="bc-rows">' + "".join(
        f'<div class="bc-row"><span>{a}</span><span class="state bc-state-{_TONE.get(s, "")}">'
        f'{text(_STATE.get(s, s.replace("_", " ").capitalize()) or "Reported")}</span>'
        f'<span class="why">{text(w)}</span></div>' for a, s, w in rows) + "</div>")


# ------------------------------------------------------ evidence and diff

def evidence_table(facts: list[dict], height: int = 430) -> None:
    rows = [{"Figure": label(f["field"]), "Value": money(f["field"], f.get("value")),
             "How we know": STATUS_LABELS.get(f.get("verification_status"), f.get("verification_status")),
             "Source": str(f.get("source_type", "")).replace("_", " "),
             "Period": ("Not stated" if (f.get("period") or {}).get("unknown", True) else
                        f"{f['period']['start']} to {f['period']['end']}"),
             "Fact ID": f.get("id")} for f in facts]
    if not rows:
        st.info("No evidence recorded yet.")
        return
    df = pd.DataFrame(rows)
    kinds = [k for k in STATUS_LABELS.values() if k in set(df["How we know"])]
    pick = st.pills("Show", kinds, selection_mode="multi", key=f"ev_{len(rows)}",
                    label_visibility="collapsed")
    if pick:
        df = df[df["How we know"].isin(pick)]
    st.dataframe(df, hide_index=True, width="stretch", height=height)


def what_changed(before: dict, after: dict) -> None:
    """Headline numbers side by side for two memo versions."""
    def flow(m, k):
        return (m.get("scenarios", {}).get("scenarios", {}).get(k) or {}).get("free_cash_flow_inr")

    def high(m):
        return (m.get("repayment_capacity", {}).get("indicative_principal_inr") or {}).get("high")

    def gap(m, k):
        return (_gap(m) or {}).get(k)

    rows = [("Monthly sales stated", _declared_sales),
            ("Sales backed by the cash book", lambda m: gap(m, "supported_amount_inr")),
            ("Sales with no evidence", lambda m: gap(m, "unsupported_amount_inr")),
            ("Left after costs, verified only", lambda m: flow(m, "conservative")),
            ("Left after costs, expected", lambda m: flow(m, "base")),
            ("Top of indicative range", high)]
    out = []
    for name, get in rows:
        b, a = get(before), get(after)
        flat = " flat" if a == b else ""
        out.append(f'<div class="bc-change{flat}"><span>{name}</span><span class="n">{inr(b)}</span>'
                   f'<span>→</span><span class="n now">{inr(a)}</span></div>')
    html('<div class="bc-rows">' + "".join(out) + "</div>")
