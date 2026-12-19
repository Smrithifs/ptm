"""Evidence model: every financial claim is a Fact in an append-only ledger.

Rules enforced here (deterministic, no LLM):
- Money is integer rupees (INR). Floats are rejected for money fields.
- NaN / infinity are always rejected.
- Negative amounts are rejected for amount-like fields.
- Amounts above MAX_AMOUNT_INR are rejected (sanity ceiling).
- Periods are explicit: (start, end) or `unknown`. A single document date is
  not a period.
- `derived` facts must cite the input fact ids they were computed from.
- Extraction confidence and verification status are separate fields and never
  auto-convert into each other.
"""
from __future__ import annotations

import math
import uuid
from datetime import date, datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_AMOUNT_INR = 100_000_000  # ₹10 crore sanity ceiling for any single fact

SourceType = Literal[
    "upi", "interview", "supplier_invoice", "khata",
    "repayment_history", "merchant_expense", "derived",
    "uploaded_statement",
]
VerificationStatus = Literal[
    "source_verified",        # platform-observed data (UPI feed, repayment records)
    "document_extracted",     # read off a document by the LLM pipeline
    "merchant_declared",      # merchant said it; never promoted silently
    "cross_source_corroborated",
    "unverified",
    "contradictory",
]
MerchantConfirmation = Literal["pending", "confirmed", "disputed", "corrected"]

# Fields whose values are money amounts in INR (integer rupees).
MONEY_FIELDS = {
    "monthly_sales_inr", "cash_sales_inr", "upi_sales_inr", "other_digital_sales_inr",
    "inventory_purchase_inr", "cogs_inr", "rent_inr", "wages_inr", "utilities_inr",
    "other_opex_inr", "supplier_dues_inr", "receivables_inr", "existing_debt_inr",
    "emi_inr", "monthly_debt_service_inr", "supplier_credit_outstanding_inr",
    "requested_amount_inr",
    "invoice_total_inr", "invoice_amount_paid_inr", "invoice_amount_outstanding_inr",
    "invoice_subtotal_inr", "invoice_tax_inr", "khata_outstanding_inr",
    "khata_debit_total_inr", "khata_credit_total_inr",
    "khata_entry_amount_inr", "upi_daily_amount_inr", "daily_sales_inr",
    "weekly_sales_inr", "monthly_opex_inr", "loan_inr",
    "upi_sales_30d_inr", "upi_sales_90d_inr", "upi_sales_window_inr",
    "monthly_stock_cost_inr", "existing_debt_service_inr",
}
# Fields whose values are counts / days (non-negative integers).
COUNT_FIELDS = {"supplier_credit_days", "txn_count", "line_item_count", "days",
                "upi_txn_count"}
# Fields whose values are percentages and may legitimately be negative.
SIGNED_FIELDS = {"trend_pct", "difference_pct", "gap_pct"}
# Free-text fields that carry no numeric value.
TEXT_FIELDS = {"loan_purpose", "vendor_name", "invoice_number", "document_type",
               "description", "counterparty", "explanation_note",
               "repayment_status", "payment_status", "document_status"}

# Explicit registry: a Fact may only use a field name declared above.
FIELD_REGISTRY = (MONEY_FIELDS | COUNT_FIELDS | SIGNED_FIELDS | TEXT_FIELDS)

# source_type -> allowed verification_status. The hard rule: ONLY platform
# feeds (upi, repayment_history) may produce source_verified facts;
# interview/merchant_expense can never be source_verified.
ALLOWED_STATUS = {
    "upi": {"source_verified", "unverified", "contradictory"},
    "repayment_history": {"source_verified", "unverified", "contradictory"},
    "interview": {"merchant_declared", "unverified", "contradictory",
                  "cross_source_corroborated"},
    "merchant_expense": {"merchant_declared", "unverified", "contradictory",
                         "cross_source_corroborated"},
    "supplier_invoice": {"document_extracted", "unverified", "contradictory",
                         "cross_source_corroborated"},
    "khata": {"document_extracted", "unverified", "contradictory",
              "cross_source_corroborated"},
    # Merchant-uploaded bank/app statement: document-extracted only —
    # NEVER source_verified (that is reserved for platform feeds).
    "uploaded_statement": {"document_extracted", "unverified",
                           "contradictory", "cross_source_corroborated"},
    "derived": {"unverified", "contradictory", "cross_source_corroborated"},
}


class Period(BaseModel):
    """An explicit comparison window, or `unknown`.

    `unknown=True` means the period could not be established from evidence.
    It must never be silently converted into a monthly figure downstream.
    """
    start: Optional[date] = None
    end: Optional[date] = None
    unknown: bool = False

    @model_validator(mode="after")
    def _check(self) -> "Period":
        if self.unknown:
            if self.start is not None or self.end is not None:
                raise ValueError("period marked unknown must not carry dates")
            return self
        if self.start is None or self.end is None:
            raise ValueError("a known period needs both start and end")
        if self.start > self.end:
            raise ValueError("period start must not be after end")
        return self

    @classmethod
    def unknown_period(cls) -> "Period":
        return cls(unknown=True)

    def overlaps(self, other: "Period") -> bool:
        if self.unknown or other.unknown:
            return False
        assert self.start and self.end and other.start and other.end
        return self.start <= other.end and other.start <= self.end

    def to_dict(self) -> dict:
        return {"start": self.start.isoformat() if self.start else None,
                "end": self.end.isoformat() if self.end else None,
                "unknown": self.unknown}

    @classmethod
    def from_dict(cls, d: dict) -> "Period":
        return cls(start=date.fromisoformat(d["start"]) if d.get("start") else None,
                   end=date.fromisoformat(d["end"]) if d.get("end") else None,
                   unknown=bool(d.get("unknown", False)))


class Fact(BaseModel):
    id: str = Field(default_factory=lambda: f"f_{uuid.uuid4().hex[:12]}")
    merchant_id: str
    field: str
    value: Any = None
    currency: str = "INR"
    period: Period = Field(default_factory=Period.unknown_period)
    source_type: SourceType
    source_ref: str = ""            # e.g. "upi_feed", "interview:turn_3", "doc:abc"
    extraction_method: str = ""     # e.g. "platform_feed", "llm_vision", "merchant_said", "deterministic"
    extraction_confidence: Optional[float] = None  # 0-1, optional, never auto-promotes status
    verification_status: VerificationStatus = "unverified"
    merchant_confirmation: Optional[MerchantConfirmation] = None
    explanation: str = ""
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    supersedes: Optional[str] = None       # id of the fact this one replaces
    input_fact_ids: list[str] = Field(default_factory=list)  # required for derived

    @field_validator("extraction_confidence")
    @classmethod
    def _conf(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return None
        if isinstance(v, bool) or not (0.0 <= float(v) <= 1.0):
            raise ValueError("extraction_confidence must be in [0, 1]")
        return float(v)

    @field_validator("field")
    @classmethod
    def _known_field(cls, v: str) -> str:
        if v not in FIELD_REGISTRY:
            raise ValueError(f"unknown fact field '{v}' — not in the registry")
        return v

    @field_validator("value")
    @classmethod
    def _value_sane(cls, v: Any, info) -> Any:
        field = info.data.get("field", "")
        numeric_field = field in MONEY_FIELDS or field in COUNT_FIELDS
        if isinstance(v, bool):
            if numeric_field:
                raise ValueError(f"{field} must be a number, not a boolean")
            return v
        if v is None:
            return v
        if isinstance(v, str):
            if numeric_field:
                raise ValueError(f"{field} must be an integer number, not text")
            return v
        if isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                raise ValueError("NaN and infinity are not valid fact values")
            if numeric_field:
                # money/counts must be integral rupees/counts
                if not v.is_integer():
                    raise ValueError(f"{field} must be an integer number of rupees/counts")
                v = int(v)
        if isinstance(v, int) and not isinstance(v, bool):
            if numeric_field:
                if v < 0:
                    raise ValueError(f"{field} cannot be negative")
                if v > MAX_AMOUNT_INR:
                    raise ValueError(f"{field} exceeds sanity ceiling ₹{MAX_AMOUNT_INR:,}")
            elif field in SIGNED_FIELDS:
                if abs(v) > 10000:
                    raise ValueError(f"{field} out of sane percentage range")
        return v

    @model_validator(mode="after")
    def _status_matches_source(self) -> "Fact":
        allowed = ALLOWED_STATUS.get(self.source_type)
        if allowed and self.verification_status not in allowed:
            raise ValueError(
                f"source_type '{self.source_type}' cannot have "
                f"verification_status '{self.verification_status}'")
        return self

    @model_validator(mode="after")
    def _derived_inputs(self) -> "Fact":
        if self.source_type == "derived" and not self.input_fact_ids:
            raise ValueError("derived facts must list input_fact_ids")
        if self.source_type != "derived" and self.input_fact_ids:
            raise ValueError("input_fact_ids are only meaningful for derived facts")
        return self

    def to_dict(self) -> dict:
        return self.model_dump(mode="json")

    @classmethod
    def from_dict(cls, d: dict) -> "Fact":
        d = dict(d)
        d["period"] = Period.from_dict(d["period"]) if isinstance(d.get("period"), dict) else d.get("period")
        return cls(**d)


class EvidenceLedger:
    """Append-only store of facts. Facts are never mutated; corrections are new
    facts that `supersede` an older one. JSON round-trip supported."""

    def __init__(self, merchant_id: str):
        self.merchant_id = merchant_id
        self._facts: dict[str, Fact] = {}
        self._order: list[str] = []
        self._superseded_by: dict[str, str] = {}

    def add(self, fact: Fact) -> Fact:
        if fact.merchant_id != self.merchant_id:
            raise ValueError("fact merchant_id does not match ledger merchant_id")
        if fact.id in self._facts:
            raise ValueError(f"fact id already exists: {fact.id}")
        if fact.supersedes:
            if fact.supersedes not in self._facts:
                raise ValueError(f"supersedes target not found: {fact.supersedes}")
            if fact.supersedes in self._superseded_by:
                raise ValueError(f"fact {fact.supersedes} is already superseded")
            self._superseded_by[fact.supersedes] = fact.id
        self._facts[fact.id] = fact
        self._order.append(fact.id)
        return fact

    def add_fact(self, **kwargs: Any) -> Fact:
        return self.add(Fact(merchant_id=self.merchant_id, **kwargs))

    def supersede(self, old_id: str, **new_fields: Any) -> Fact:
        """Create a corrected fact that replaces `old_id`. The old fact stays in
        the ledger (append-only) but is excluded from active queries."""
        old = self._facts.get(old_id)
        if old is None:
            raise KeyError(f"unknown fact id: {old_id}")
        data = old.to_dict()
        data.pop("id", None)
        data.pop("created_at", None)
        data.pop("merchant_id", None)
        data.update(new_fields)
        data["supersedes"] = old_id
        return self.add(Fact(merchant_id=self.merchant_id, **data))

    def get(self, fact_id: str, include_superseded: bool = False) -> Optional[Fact]:
        fact = self._facts.get(fact_id)
        if fact is None:
            return None
        if not include_superseded and fact_id in self._superseded_by:
            return None
        return fact

    def all(self, include_superseded: bool = False) -> list[Fact]:
        return [self._facts[i] for i in self._order
                if include_superseded or i not in self._superseded_by]

    def query(self, field: Optional[str] = None,
              status: Optional[VerificationStatus] = None,
              source_type: Optional[SourceType] = None,
              period: Optional[Period] = None,
              include_superseded: bool = False) -> list[Fact]:
        out = []
        for f in self.all(include_superseded=include_superseded):
            if field is not None and f.field != field:
                continue
            if status is not None and f.verification_status != status:
                continue
            if source_type is not None and f.source_type != source_type:
                continue
            if period is not None and not f.period.overlaps(period):
                continue
            out.append(f)
        return out

    def latest(self, field: str, **kwargs: Any) -> Optional[Fact]:
        """Most recently added active fact for a field (optionally filtered)."""
        matches = self.query(field=field, **kwargs)
        return matches[-1] if matches else None

    def to_dict(self) -> dict:
        return {"merchant_id": self.merchant_id,
                "facts": [self._facts[i].to_dict() for i in self._order],
                "superseded_by": dict(self._superseded_by)}

    @classmethod
    def from_dict(cls, d: dict) -> "EvidenceLedger":
        ledger = cls(d["merchant_id"])
        for fd in d["facts"]:
            fact = Fact.from_dict(fd)
            ledger._facts[fact.id] = fact
            ledger._order.append(fact.id)
        for old, new in d.get("superseded_by", {}).items():
            ledger._superseded_by[old] = new
        return ledger

    def to_json(self) -> str:
        import json
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "EvidenceLedger":
        import json
        return cls.from_dict(json.loads(text))
