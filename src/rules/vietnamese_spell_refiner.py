# -*- coding: utf-8 -*-
"""
vietnamese_spell_refiner.py — Non-destructive Vietnamese Anchor Matching & Suggestions
======================================================================================
Phase 4B (ADR-045):
  - Pure Python, zero heavy dependencies (Vercel-safe).
  - NEVER mutates raw_text, bbox, page, identifiers, MST, SKU, amounts, or VAT tokens.
  - Produces an AnchorMatchView for accent-folded / NFC invoice-label matching.
  - Provides read-only human-review suggestions for Inspector without auto-rewriting.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple


# Canonical invoice-label lexicon (accent-folded lowercase -> canonical Vietnamese label)
_INVOICE_LABEL_LEXICON: Tuple[Tuple[str, str, str], ...] = (
    ("tong cong tien thanh toan", "Tổng cộng tiền thanh toán", "LABEL_GRAND_TOTAL"),
    ("cong tien hang", "Cộng tiền hàng", "LABEL_SUBTOTAL"),
    ("don vi ban hang", "Đơn vị bán hàng", "LABEL_SELLER_NAME"),
    ("nguoi ban", "Người bán", "LABEL_SELLER_NAME"),
    ("don vi mua hang", "Đơn vị mua hàng", "LABEL_BUYER_NAME"),
    ("ten don vi", "Tên đơn vị", "LABEL_ORG_NAME"),
    ("ma so thue", "Mã số thuế", "LABEL_TAX_CODE"),
    ("thue suat gtgt", "Thuế suất GTGT", "LABEL_VAT_RATE"),
    ("thue gtgt", "Thuế GTGT", "LABEL_VAT_AMOUNT"),
    ("tien thue gtgt", "Tiền thuế GTGT", "LABEL_VAT_AMOUNT"),
    ("thanh tien", "Thành tiền", "LABEL_LINE_TOTAL"),
    ("don gia", "Đơn giá", "LABEL_UNIT_PRICE"),
    ("so luong", "Số lượng", "LABEL_QUANTITY"),
    ("so hoa don", "Số hóa đơn", "LABEL_INVOICE_NUMBER"),
    ("ky hieu", "Ký hiệu", "LABEL_INVOICE_SERIAL"),
    ("ngay lap", "Ngày lập", "LABEL_INVOICE_DATE"),
    ("chiet khau", "Chiết khấu", "LABEL_DISCOUNT"),
)

# Protected patterns that MUST NEVER be altered by spell normalization or suggestions
_PROTECTED_TOKEN_RE = re.compile(
    r"(?i)(?:"
    r"\bKCT\b|\bK\.C\.T\b|"
    r"\b\d+(?:[.,]\d+)?\s*%|"
    r"\b\d{10}(?:-\d{3})?\b|"
    r"\b[A-Z]{1,3}\d+[A-Z0-9-]*\b|"
    r"\b\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?\b|"
    r"\b\d+(?:[.,]\d+)?\s*(?:gsm|mm|cm|ml|kg|g|gb|tb|w|v)\b"
    r")"
)

_PROTECTED_LEGAL_OR_PRODUCT_PHRASES: Tuple[str, ...] = (
    "hạ tầng số",
    "ha tang so",
    "hạ tầng",
    "ha tang",
    "an phát",
    "an phat",
    "hp pro",
    "double a",
)

# Conservative read-only OCR typo suggestions strictly for Inspector display
_READONLY_SUGGESTIONS: Tuple[Tuple[re.Pattern[str], str, str, str], ...] = (
    (re.compile(r"\bMa\s+so\s+thue\b", re.IGNORECASE), "Mã số thuế", "SUGG_VI_DIACRITICS_LABEL", "Thiếu dấu tiếng Việt trên nhãn MST"),
    (re.compile(r"\bThue\s+GTGT\b", re.IGNORECASE), "Thuế GTGT", "SUGG_VI_DIACRITICS_LABEL", "Thiếu dấu tiếng Việt trên nhãn thuế GTGT"),
    (re.compile(r"\bDon\s+vi\s+ban\s+hang\b", re.IGNORECASE), "Đơn vị bán hàng", "SUGG_VI_DIACRITICS_LABEL", "Thiếu dấu tiếng Việt trên nhãn người bán"),
    (re.compile(r"\bSo\s+luong\b", re.IGNORECASE), "Số lượng", "SUGG_VI_DIACRITICS_LABEL", "Thiếu dấu tiếng Việt trên nhãn số lượng"),
    (re.compile(r"\bThanh\s+tien\b", re.IGNORECASE), "Thành tiền", "SUGG_VI_DIACRITICS_LABEL", "Thiếu dấu tiếng Việt trên nhãn thành tiền"),
    (re.compile(r"\bCong\s+tien\s+hang\b", re.IGNORECASE), "Cộng tiền hàng", "SUGG_VI_DIACRITICS_LABEL", "Thiếu dấu tiếng Việt trên nhãn cộng tiền hàng"),
    (re.compile(r"\bTong\s+cong\s+tien\s+thanh\s+toan\b", re.IGNORECASE), "Tổng cộng tiền thanh toán", "SUGG_VI_DIACRITICS_LABEL", "Thiếu dấu tiếng Việt trên nhãn tổng cộng"),
    (re.compile(r"\bKhoa\b"), "Khóa", "SUGG_VI_DIACRITICS_UNIT", "Gợi ý bổ sung dấu cho đơn vị tính 'Khóa' (cần người dùng xác nhận)"),
)


def _strip_accents(text: str) -> str:
    """Fold Vietnamese diacritics strictly for matching (NEVER for display)."""
    nfc = unicodedata.normalize("NFC", text)
    mapped = nfc.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", mapped)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def _find_protected_spans(raw_text: str) -> List[Tuple[int, int, str]]:
    """Identify protected spans (MST, amounts, VAT, SKUs, legal/product tokens)."""
    spans: List[Tuple[int, int, str]] = []
    for m in _PROTECTED_TOKEN_RE.finditer(raw_text):
        spans.append((m.start(), m.end(), "PATTERN_PROTECTED"))
    low = unicodedata.normalize("NFC", raw_text).lower()
    for phrase in _PROTECTED_LEGAL_OR_PRODUCT_PHRASES:
        start = 0
        while True:
            idx = low.find(phrase, start)
            if idx == -1:
                break
            spans.append((idx, idx + len(phrase), "ENTITY_OR_PRODUCT_PROTECTED"))
            start = idx + len(phrase)
    # Any token containing embedded digits is also protected against dictionary rewriting
    for m in re.finditer(r"\S*\d\S*", raw_text):
        spans.append((m.start(), m.end(), "ALPHANUMERIC_PROTECTED"))
    return sorted(set(spans), key=lambda s: (s[0], s[1]))


@dataclass(frozen=True)
class AnchorMatchToken:
    token_id: int
    raw_text: str
    matching_text: str
    bbox: Optional[List[int]]
    page: int
    protected_spans: Tuple[Tuple[int, int, str], ...] = ()
    applied_rule_ids: Tuple[str, ...] = ()


@dataclass
class AnchorMatchView:
    tokens: List[AnchorMatchToken]
    region: str = "full"
    language_context: str = "vi"
    matching_joined: str = ""
    label_hits: List[Dict[str, Any]] = field(default_factory=list)


def normalize_for_matching(
    tokens: Sequence[Any],
    *,
    region: str = "full",
    language_context: str = "vi",
) -> AnchorMatchView:
    """
    Build a non-destructive AnchorMatchView for Vietnamese invoice label matching.

    Accepts either plain strings or dicts with keys:
      {"text" / "raw_text", "bbox" (optional), "page" (optional)}.
    Original raw_text, bbox, and page are preserved verbatim.
    """
    out_tokens: List[AnchorMatchToken] = []
    match_parts: List[str] = []

    for idx, tok in enumerate(tokens or ()):
        if isinstance(tok, dict):
            raw_text = str(tok.get("raw_text") if "raw_text" in tok else tok.get("text", ""))
            raw_bbox = tok.get("bbox")
            bbox_copy = list(raw_bbox) if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4 else None
            page_num = int(tok.get("page", 1) or 1)
        else:
            raw_text = str(tok)
            bbox_copy = None
            page_num = 1

        rules: List[str] = []
        nfc_text = unicodedata.normalize("NFC", raw_text)
        if nfc_text != raw_text:
            rules.append("NFC_NORMALIZE")

        # Normalize OCR tilde joiner and whitespace strictly inside matching_text
        ws_text = re.sub(r"[~\s]+", " ", nfc_text).strip()
        if ws_text != nfc_text:
            rules.append("WS_TILDE_NORMALIZE")

        folded = _strip_accents(ws_text).lower()
        if folded != ws_text.lower():
            rules.append("ACCENT_FOLD_FOR_MATCH")

        protected = tuple(_find_protected_spans(raw_text))
        out_tokens.append(
            AnchorMatchToken(
                token_id=idx,
                raw_text=raw_text,
                matching_text=folded,
                bbox=bbox_copy,
                page=page_num,
                protected_spans=protected,
                applied_rule_ids=tuple(rules),
            )
        )
        if folded:
            match_parts.append(folded)

    matching_joined = " ".join(match_parts)
    label_hits: List[Dict[str, Any]] = []
    for folded_label, canonical_label, rule_id in _INVOICE_LABEL_LEXICON:
        pattern = re.compile(rf"(?<!\w){re.escape(folded_label)}(?!\w)")
        for m in pattern.finditer(matching_joined):
            label_hits.append({
                "rule_id": rule_id,
                "canonical_label": canonical_label,
                "matched_folded": m.group(0),
                "span": [m.start(), m.end()],
                "region": region,
            })

    return AnchorMatchView(
        tokens=out_tokens,
        region=region,
        language_context=language_context,
        matching_joined=matching_joined,
        label_hits=label_hits,
    )


def suggest_corrections(field_name: str, raw_text: str) -> List[Dict[str, Any]]:
    """
    Generate read-only spelling suggestions for human review in Inspector.
    NEVER mutates raw_text, NEVER alters protected fields (MST, numbers, VAT, serials).
    """
    if not raw_text or not isinstance(raw_text, str):
        return []
    fname = str(field_name or "").strip().lower()
    if fname in (
        "seller_mst", "buyer_mst", "tax_code", "vendor_tax_id",
        "invoice_number", "invoice_serial", "invoice_date",
        "subtotal", "vat_amount", "total_amount", "vat_rate",
        "unit_price", "quantity", "discount", "line_tax", "sku", "item_code",
    ):
        return []

    protected = _find_protected_spans(raw_text)
    suggestions: List[Dict[str, Any]] = []
    for pattern, canonical, rule_id, reason in _READONLY_SUGGESTIONS:
        for m in pattern.finditer(raw_text):
            if m.group(0) == canonical:
                continue
            # Never suggest changes overlapping any protected span
            overlaps = any(not (m.end() <= ps or m.start() >= pe) for ps, pe, _ in protected)
            if overlaps:
                continue
            suggestions.append({
                "field_name": fname,
                "original": m.group(0),
                "suggested": canonical,
                "span": [m.start(), m.end()],
                "rule_id": rule_id,
                "reason": reason,
                "auto_apply": False,
                "requires_human_review": True,
            })
    return suggestions
