# -*- coding: utf-8 -*-
"""
Evidence-Grounded Fact Extraction Contract (P0 — Roadmap 2027).

Enforces strict provenance and abstain-by-default semantics (`NEEDS_REVIEW`)
when extracting legal/payment facts (`is_cash_deposit_excluded`,
`is_deferred_payment`, `payment_due_date`) from real or synthetic document text.
"""

from dataclasses import asdict, dataclass
import re
from typing import Any, Dict, List, Optional

from src.rules.rule_pack import (
    is_cash_deposit_to_seller_account,
    parse_business_date,
)

DEFERRED_PAYMENT_PATTERNS = (
    "trả chậm",
    "tra cham",
    "trả góp",
    "tra gop",
    "công nợ",
    "cong no",
    "hạn thanh toán",
    "han thanh toan",
    "thanh toán sau",
    "thanh toan sau",
    "deferred",
    "credit term",
)

_DUE_DATE_PATTERNS = (
    r"(?:hạn\s+thanh\s+toán|han\s+thanh\s+toan|due\s+date|thanh\s+toán\s+trước|thanh\s+toan\s+truoc|kỳ\s+hạn)\s*[:\-]?\s*(\d{1,2}[/\-]\d{1,2}[/\-]\d{4}|\d{4}[/\-]\d{1,2}[/\-]\d{1,2})",
)


@dataclass(frozen=True)
class FactEvidenceContract:
    """Provenance-backed legal/payment fact with explicit abstain status."""

    fact_name: str
    value: Any
    source_doc_id: str
    locator: Dict[str, Any]
    extractor_version: str
    confidence: float
    abstain_reason: Optional[str] = None
    status: str = "VERIFIED"  # "VERIFIED" | "NEEDS_REVIEW"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _has_valid_locator(locator: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(locator, dict) or not locator:
        return False
    return any(
        locator.get(k) is not None
        for k in ("page", "row", "line", "bbox", "span", "excerpt", "table_id", "paragraph_id")
    )


def _extract_candidate_due_dates(text: str) -> List[str]:
    found: List[str] = []
    lower = text or ""
    for pat in _DUE_DATE_PATTERNS:
        for m in re.finditer(pat, lower, flags=re.IGNORECASE):
            parsed = parse_business_date(m.group(1))
            if parsed is not None:
                iso = parsed.isoformat()
                if iso not in found:
                    found.append(iso)
    return found


def extract_payment_facts_from_evidence(
    text: str,
    *,
    source_doc_id: str,
    locator: Optional[Dict[str, Any]],
    payment_method: str = "",
    extractor_version: str = "fact_contract_v1",
) -> Dict[str, FactEvidenceContract]:
    """
    Extracts payment/legal facts strictly grounded in provenance (`source_doc_id` + `locator`).
    Abstains (`status="NEEDS_REVIEW"`) whenever provenance is missing or facts are ambiguous.
    """
    doc_id = str(source_doc_id or "").strip()
    loc = dict(locator or {}) if isinstance(locator, dict) else {}

    if not doc_id or not _has_valid_locator(loc):
        return {
            "is_cash_deposit_excluded": FactEvidenceContract(
                fact_name="is_cash_deposit_excluded",
                value=None,
                source_doc_id=doc_id,
                locator=loc,
                extractor_version=extractor_version,
                confidence=0.0,
                abstain_reason="MISSING_PROVENANCE",
                status="NEEDS_REVIEW",
            ),
            "is_deferred_payment": FactEvidenceContract(
                fact_name="is_deferred_payment",
                value=None,
                source_doc_id=doc_id,
                locator=loc,
                extractor_version=extractor_version,
                confidence=0.0,
                abstain_reason="MISSING_PROVENANCE",
                status="NEEDS_REVIEW",
            ),
            "payment_due_date": FactEvidenceContract(
                fact_name="payment_due_date",
                value=None,
                source_doc_id=doc_id,
                locator=loc,
                extractor_version=extractor_version,
                confidence=0.0,
                abstain_reason="MISSING_PROVENANCE",
                status="NEEDS_REVIEW",
            ),
        }

    raw_text = str(text or "")
    combined_lower = f"{raw_text} {payment_method or ''}".lower()

    cash_dep = is_cash_deposit_to_seller_account(raw_text, payment_method)
    cash_contract = FactEvidenceContract(
        fact_name="is_cash_deposit_excluded",
        value=cash_dep,
        source_doc_id=doc_id,
        locator=loc,
        extractor_version=extractor_version,
        confidence=0.95 if cash_dep else 0.85,
        abstain_reason=None,
        status="VERIFIED",
    )

    is_deferred = any(pat in combined_lower for pat in DEFERRED_PAYMENT_PATTERNS)
    deferred_contract = FactEvidenceContract(
        fact_name="is_deferred_payment",
        value=is_deferred,
        source_doc_id=doc_id,
        locator=loc,
        extractor_version=extractor_version,
        confidence=0.9 if is_deferred else 0.85,
        abstain_reason=None,
        status="VERIFIED",
    )

    if not is_deferred:
        due_contract = FactEvidenceContract(
            fact_name="payment_due_date",
            value=None,
            source_doc_id=doc_id,
            locator=loc,
            extractor_version=extractor_version,
            confidence=0.85,
            abstain_reason=None,
            status="VERIFIED",
        )
    else:
        candidates = _extract_candidate_due_dates(raw_text)
        if len(candidates) == 1:
            due_contract = FactEvidenceContract(
                fact_name="payment_due_date",
                value=candidates[0],
                source_doc_id=doc_id,
                locator=loc,
                extractor_version=extractor_version,
                confidence=0.92,
                abstain_reason=None,
                status="VERIFIED",
            )
        else:
            due_contract = FactEvidenceContract(
                fact_name="payment_due_date",
                value=None,
                source_doc_id=doc_id,
                locator=loc,
                extractor_version=extractor_version,
                confidence=0.0,
                abstain_reason="MISSING_OR_AMBIGUOUS_DUE_DATE",
                status="NEEDS_REVIEW",
            )

    return {
        "is_cash_deposit_excluded": cash_contract,
        "is_deferred_payment": deferred_contract,
        "payment_due_date": due_contract,
    }


def contracts_to_rule_pack_kwargs(contracts: Dict[str, FactEvidenceContract]) -> Dict[str, Any]:
    """Converts extracted FactEvidenceContract dict into Rule Pack 2026 kwargs."""
    cash_c = contracts.get("is_cash_deposit_excluded")
    def_c = contracts.get("is_deferred_payment")
    due_c = contracts.get("payment_due_date")

    requires_manual_review = any(
        c is not None and c.status == "NEEDS_REVIEW"
        for c in (cash_c, def_c, due_c)
    )
    return {
        "is_cash_deposit_excluded": bool(cash_c and cash_c.status == "VERIFIED" and cash_c.value is True),
        "is_deferred_payment": bool(def_c and def_c.status == "VERIFIED" and def_c.value is True),
        "payment_due_date": due_c.value if (due_c and due_c.status == "VERIFIED") else None,
        "requires_manual_review": requires_manual_review,
    }
