# -*- coding: utf-8 -*-
"""
Hybrid 2-Tier Cascaded Invoice Extractor (Hybrid KIE 9x% — Phase R4).

Routes every invoice through:
- **Tier 1 (Fast / BBox-Native):** `LayoutLMv3 FP32 49-BIO + Phase 4A/4B + R3.1/R3.2`
- **Canonicalizer (`_canonicalize_tier1_fields`):** Normalizes flat/nested shapes and aliases
  (`vendor_tax_id -> seller_tax_id`, `net_amount -> subtotal`, `vendor_name -> seller_name`)
  ONCE before routing AND merging.
- **Deterministic Router (`should_trigger_tier2`):** Invokes Tier 2 on quality, numeric,
  arithmetic, MST, VAT, or table-conflict risk signals.
- **Safe Merger (`merge_tier1_and_tier2`):** Re-verifies Tier 2 output strictly (never trusts
  pre-computed verification), upgrades monetary fields atomically as ONE group only when Tier 2
  passes hard rules, removes stale Tier 1 bboxes when values are replaced without a new grounded
  bbox, re-verifies the merged output, and ALWAYS enforces `requires_human_review = True`.
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from src.extractors.vlm_challenger import (
    _discount_evidence_matches,
    _fold,
    _line_items_sum,
    _parse_money,
    _receipt_date,
    _receipt_text,
    _valid_bbox,
    ground_fields_to_ocr_bboxes,
    validate_vn_mst,
    verify_vlm_output,
)
from src.models.base_extractor import BaseExtractor

OPTICAL_TRIGGER_FLAGS = frozenset({
    "BLURRY_IMAGE",
    "SEVERE_SKEW",
    "LOW_CONTRAST",
    "UNEVEN_LIGHTING",
    "LOW_RESOLUTION",
    "TABLE_NUMERIC_CONFLICT",
})
_MST_DIGITS_RE = re.compile(r"^\d{10}(?:\d{3})?$")
_MONETARY_GROUP_KEYS = (
    "subtotal",
    "discount_amount",
    "discount_evidence",
    "vat_amount",
    "vat_rate",
    "vat_treatment",
    "total_amount",
)

_RECEIPT_ID = re.compile(
    r"\b(?:so|ma)\s*(?:gd|giao dich|hd|hoa don|phieu|bill)\b\s*[:#-]?\s*([a-z0-9][a-z0-9./-]*)"
)
_RECEIPT_METADATA = re.compile(
    r"^(?:hoa don|phieu|bien lai|receipt|tel|hotline|dc|dia chi|dt|dien thoai|so dt|"
    r"so dien thoai|mst|ma so thue|ngay|gio|so|ma|thu ngan|nhan vien|may|quay|"
    r"stt|sl|ten hang|san pham|don gia|tong|thanh toan|cam on|www|https?)\b"
)
_PRODUCT = re.compile(r"^\d{6,18}\s+(.+)$")
_VND = r"\d+(?:[.,]\d+)*(?:\s*(?:vnd|vnđ|đ|₫))?"
_ITEM_VALUES = re.compile(
    rf"(?<!\S)(?P<qty>\d+(?:[.,]\d+)?)\s+(?:[^\W\d_]+\s+)?"
    rf"(?P<price>{_VND})\s+(?P<total>{_VND})$", re.IGNORECASE
)
_AMOUNT_SUFFIX = r"([\d.,]+)\s*(?:vnd|d|₫)?$"
_DISCOUNT = re.compile(
    r"^(?:giam gia(?:\s*/\s*ck)?|ck|chiet khau)\b\s*[:=]?\s*[-−]?\s*" + _AMOUNT_SUFFIX
)
_TOTAL = re.compile(
    r"^(?:tong cong|tong tien(?: thanh toan)?|thanh toan|phai tra|total)\s*[:=]?\s*" + _AMOUNT_SUFFIX
)


def _ocr_lines(tokens: List[Dict[str, Any]]) -> List[str]:
    """Reassemble word boxes in reading order, or retain already segmented OCR lines."""
    words = []
    for token in tokens:
        text = token.get("text") if isinstance(token, dict) else token
        if text:
            box = _valid_bbox(token.get("bbox")) if isinstance(token, dict) else None
            words.append((str(text).strip(), box))
    if not all(box for _, box in words) or len({box[1] for _, box in words}) < 2:
        return [text for text, _ in words]
    rows = []
    anchor = None
    for text, box in sorted(words, key=lambda word: word[1][1] + word[1][3]):
        center = (box[1] + box[3]) / 2
        if anchor is None or center - anchor > (box[3] - box[1]) / 2:
            rows.append([])
            anchor = center
        rows[-1].append((box[0], text))
    return [" ".join(text for _, text in sorted(row)) for row in rows]


def parse_vn_thermal_receipt_lines(ocr_lines: List[str]) -> Dict[str, Any]:
    """Read printed receipt evidence only. Discounts belong to the preceding product."""
    lines = [
        " ".join(unicodedata.normalize("NFC", line).split())
        for line in ocr_lines if line and line.strip()
    ]
    items: List[Dict[str, Any]] = []
    seller = date = receipt_id = total = None
    for index, line in enumerate(lines):
        folded = _fold(line)
        transaction = _RECEIPT_ID.search(folded)
        if transaction and any(c.isdigit() for c in transaction[1]):
            receipt_id = line[transaction.start(1):transaction.end(1)]
        if not date:
            date = _receipt_date(line)
        amount = _TOTAL.fullmatch(folded)
        if amount:
            total = _parse_money(amount[1])
            continue
        discount = _DISCOUNT.fullmatch(folded)
        if discount:
            if items and total is None:
                items[-1]["discount"] = _parse_money(discount[1])
            continue

        if transaction or _RECEIPT_METADATA.match(folded.lstrip("*-= ")) or total is not None:
            continue
        product = _PRODUCT.match(line)
        values = None
        if product and index + 1 < len(lines):
            values = _ITEM_VALUES.fullmatch(lines[index + 1])
        if values:
            description = product[1]
        else:
            # Some POS printers keep the name and all three numeric columns on one row.
            row = product[1] if product else line
            values = _ITEM_VALUES.search(row)
            description = row[:values.start()].strip() if values else ""
        if values and description and any(c.isalpha() for c in description):
            qty, price, net = (_parse_money(values[key]) for key in ("qty", "price", "total"))
            if qty and price is not None and net is not None:
                items.append({
                    "description": description, "quantity": qty, "unit_price": price,
                    "discount": None, "total": net,
                })
            continue
        if (
            index < 8 and not seller and not items and not product
            and re.search(r"[a-z]{2}", folded) and not re.match(r"^\d+\s", folded)
        ):
            seller = line

    # Only convert gross rows to net when both the row arithmetic and the bill agree.
    if total is not None and items:
        net_totals = [
            item["total"] - item["discount"]
            if item["discount"] and item["quantity"] * item["unit_price"] == item["total"]
            else item["total"] for item in items
        ]
        if math.fsum(net_totals) == total:
            for item, net in zip(items, net_totals):
                item["total"] = net
    return {
        "seller_name": seller, "invoice_date": date, "receipt_id": receipt_id,
        "total_amount": total, "line_items": items,
    }


def _extract_upstream_blocking_flags(tier1_result: Dict[str, Any]) -> List[str]:
    qa = tier1_result.get("quality_assessment") or {}
    flags: set = set()
    if isinstance(qa, dict):
        for key in ("reason_codes", "flags", "warnings"):
            val = qa.get(key)
            if isinstance(val, (list, tuple, set)):
                for item in val:
                    flags.add(str(item))
    return sorted(flags & OPTICAL_TRIGGER_FLAGS)


def _tier1_arithmetic_is_valid(fields: Dict[str, Any], math_tolerance: float = 1000.0) -> bool:
    tot = _parse_money(fields.get("total_amount"))
    sub = _parse_money(fields.get("subtotal"))
    vat = _parse_money(fields.get("vat_amount"))
    if tot is None or not math.isfinite(tot) or tot <= 0:
        return False
    if sub is None or vat is None:
        return True
    if abs((sub + vat) - tot) <= math_tolerance:
        return True
    t1_disc = _parse_money(fields.get("discount_amount"))
    t1_disc_ev = fields.get("discount_evidence")
    if (
        t1_disc is not None
        and math.isfinite(t1_disc)
        and t1_disc > 0
        and _discount_evidence_matches(t1_disc_ev, t1_disc, math_tolerance)
        and abs((sub - t1_disc + vat) - tot) <= math_tolerance
    ):
        return True
    return False


def _apply_unresolved_warning_ledger(
    verif: Dict[str, Any],
    upstream_flags: List[str],
    resolved_flags: Optional[set] = None,
) -> Dict[str, Any]:
    """Propagate unresolved upstream Tier 1 blocking flags into final_verification."""
    resolved = resolved_flags or set()
    unresolved = [f for f in upstream_flags if f not in resolved]
    if not unresolved:
        return verif
    out = dict(verif)
    merged_warnings = list(out.get("warnings") or [])
    for flag in unresolved:
        if flag not in merged_warnings:
            merged_warnings.append(flag)
    out["warnings"] = merged_warnings
    out["passed_hard_rules"] = False
    out["requires_human_review"] = True
    return out


def _canonicalize_tier1_fields(tier1_result: Dict[str, Any]) -> Dict[str, Any]:
    """Canonicalize nested or flat Tier 1 extraction dict into unified schema keys."""
    src = tier1_result.get("fields") if isinstance(tier1_result.get("fields"), dict) else tier1_result
    out = dict(src or {})
    if not out.get("seller_tax_id") and out.get("vendor_tax_id"):
        out["seller_tax_id"] = out["vendor_tax_id"]
    if out.get("subtotal") is None and out.get("net_amount") is not None:
        out["subtotal"] = out["net_amount"]
    if not _receipt_text(out.get("seller_name")) and _receipt_text(out.get("vendor_name")):
        out["seller_name"] = out["vendor_name"]
    if not out.get("invoice_symbol") and out.get("invoice_series"):
        out["invoice_symbol"] = out["invoice_series"]
    return out


def _is_valid_pos_amount(val: Any) -> bool:
    parsed = _parse_money(val)
    return parsed is not None and math.isfinite(parsed) and parsed > 0


def _fill_thermal_fields(fields: Dict[str, Any], tokens: List[Dict[str, Any]], is_b2b: bool) -> List[str]:
    """Fill only gaps in the canonical copy, never mutate the upstream extraction."""
    if not tokens:
        return []
    parsed = parse_vn_thermal_receipt_lines(_ocr_lines(tokens))
    # Ordinary invoices also have a date and a total. Require a POS signal before
    # treating an arbitrary header as a store name.
    if not (parsed["line_items"] or parsed["receipt_id"] or (not is_b2b and parsed["total_amount"])):
        return []
    present = {
        "seller_name": _receipt_text(fields.get("seller_name")),
        "invoice_date": _receipt_date(fields.get("invoice_date")),
        "receipt_id": _receipt_text(fields.get("receipt_id")),
        "total_amount": _is_valid_pos_amount(fields.get("total_amount")),
        "line_items": fields.get("line_items"),
    }
    filled = []
    for key, value in parsed.items():
        if value and not present[key]:
            fields[key] = value
            filled.append(key)
    return filled


def should_trigger_tier2(
    tier1_result: Dict[str, Any],
    *,
    is_b2b: bool = True,
    math_tolerance: float = 1000.0,
    require_complete: bool = False,
) -> Tuple[bool, List[str]]:
    """Route invoice/receipt fields. Use require_complete for live B2B data
    to distinguish sparse extractions from legacy accounting-only snapshots.
    """
    reasons: List[str] = []
    fields = _canonicalize_tier1_fields(tier1_result)
    for opt in _extract_upstream_blocking_flags(tier1_result):
        reasons.append(opt)

    tot = _parse_money(fields.get("total_amount"))
    sub = _parse_money(fields.get("subtotal"))
    vat = _parse_money(fields.get("vat_amount"))
    vat_treatment = str(fields.get("vat_treatment") or "").upper()
    items = fields.get("line_items")
    # Older B2B benchmark snapshots contain only accounting columns, with no
    # seller/date schema. The live cascade always requests complete documents.
    accounting_snapshot = (
        is_b2b and sub is not None and vat is not None and not items
        and not {"seller_name", "vendor_name", "invoice_date", "receipt_id", "invoice_type"} & fields.keys()
    )
    if require_complete or not accounting_snapshot:
        if not _receipt_text(fields.get("seller_name")):
            reasons.append("MISSING_SELLER_NAME")
        if not _receipt_date(fields.get("invoice_date")):
            reasons.append("MISSING_INVOICE_DATE")
        if not items:
            reasons.append("MISSING_LINE_ITEMS")
    if items and (tot is None or _line_items_sum(items) != tot):
        reasons.append("LINE_ITEMS_SUM_MISMATCH")

    if tot is None or not math.isfinite(tot) or tot <= 0:
        reasons.append("MISSING_OR_INVALID_TOTAL")
    elif sub is not None and vat is not None:
        if not _tier1_arithmetic_is_valid(fields, math_tolerance):
            reasons.append("ARITHMETIC_MISMATCH")
    elif is_b2b and vat is None and vat_treatment not in ("KCT", "ZERO_RATE"):
        reasons.append("MISSING_VAT_AMOUNT")

    if is_b2b:
        mst_ok, mst_err = validate_vn_mst(fields.get("seller_tax_id"))
        if not mst_ok:
            if mst_err == "INVALID_SELLER_MST_CHECKSUM":
                reasons.append("INVALID_SELLER_MST_CHECKSUM")
            else:
                reasons.append("INVALID_OR_MISSING_MST")
        inv_no = str(fields.get("invoice_number") or "").strip()
        if not inv_no:
            reasons.append("MISSING_INVOICE_NUMBER")

    return (len(reasons) > 0, reasons)


def merge_tier1_and_tier2(
    tier1_result: Dict[str, Any],
    tier2_result: Dict[str, Any],
    ocr_tokens: List[Dict[str, Any]],
    *,
    trigger_reasons: Optional[List[str]] = None,
    is_b2b: bool = True,
    math_tolerance: float = 1000.0,
) -> Dict[str, Any]:
    """Merge Tier 1 and Tier 2 deterministically with atomic monetary swap and stale-bbox cleanup."""
    t1_fields = _canonicalize_tier1_fields(tier1_result)
    t1_bboxes = dict(tier1_result.get("grounding_bboxes") or tier1_result.get("entities_bbox") or {})
    t2_fields = dict(tier2_result.get("fields") or {})
    t2_parsed_ok = t2_fields.get("_parse_ok") is True

    # ALWAYS recompute verification independently — never blindly trust pre-attached verification!
    t2_verif = verify_vlm_output(t2_fields, math_tolerance=math_tolerance, is_b2b=is_b2b)
    t2_bboxes = dict(tier2_result.get("grounding_bboxes") or ground_fields_to_ocr_bboxes(t2_fields, ocr_tokens))

    merged_fields = dict(t1_fields)
    merged_bboxes = dict(t1_bboxes)
    field_sources: Dict[str, str] = {k: "tier1" for k in t1_fields.keys()}
    conflict_fields: List[str] = []
    upstream_flags = _extract_upstream_blocking_flags(tier1_result)
    resolved_flags: set = set()

    if t2_parsed_ok:
        t2_warnings = set(t2_verif.get("warnings") or [])
        t2_arith_ok = bool(t2_verif.get("arithmetic_ok", False))
        t2_line_items_ok = "LINE_ITEMS_SUM_MISMATCH" not in t2_warnings
        t2_monetary_ok = (
            t2_arith_ok
            and t2_line_items_ok
            and not ({"VAT_TREATMENT_MISMATCH", "INVALID_VAT_RATE", "UNVERIFIED_DISCOUNT_CLAIM"} & t2_warnings)
        )
        t2_mst_ok = bool(t2_verif.get("seller_mst_ok", False))
        t2_hard_ok = bool(t2_verif.get("passed_hard_rules", False))

        # 1. Atomic monetary group upgrade when Tier 2 passes arithmetic + line-item + discount checks
        if not t2_line_items_ok:
            conflict_fields.append("line_items")

        t1_tot = _parse_money(t1_fields.get("total_amount"))
        t1_disc = _parse_money(t1_fields.get("discount_amount")) or 0.0
        t2_disc = _parse_money(t2_fields.get("discount_amount")) or 0.0
        t2_tot = _parse_money(t2_fields.get("total_amount"))
        is_double_discount = (
            t1_disc > 0
            and t2_disc > 0
            and t1_tot is not None
            and t2_tot is not None
            and abs((t1_tot - t2_disc) - t2_tot) <= math_tolerance
        )
        if is_double_discount:
            conflict_fields.append("total_amount")
        elif t2_monetary_ok and _is_valid_pos_amount(t2_fields.get("total_amount")):
            t1_math_bad = not _tier1_arithmetic_is_valid(t1_fields, math_tolerance)
            t2_disc_ev = t2_fields.get("discount_evidence")
            t2_reconciles_discount = (
                t2_hard_ok
                and t1_disc <= 0
                and t2_disc > 0
                and _discount_evidence_matches(t2_disc_ev, t2_disc, math_tolerance)
                and t1_tot is not None
                and abs((t1_tot - t2_disc) - float(t2_fields["total_amount"])) <= math_tolerance
            )
            if t1_math_bad or t2_reconciles_discount:
                for mk in _MONETARY_GROUP_KEYS:
                    merged_fields[mk] = t2_fields.get(mk)
                    field_sources[mk] = "tier2_vlm"
                    # Remove stale Tier 1 bbox when replacing value; attach new bbox ONLY if verified and non-empty
                    if mk in t2_bboxes and t2_fields.get(mk) not in (None, ""):
                        merged_bboxes[mk] = t2_bboxes[mk]
                    else:
                        merged_bboxes.pop(mk, None)
                if t2_hard_ok and "TABLE_NUMERIC_CONFLICT" in upstream_flags:
                    resolved_flags.add("TABLE_NUMERIC_CONFLICT")
            elif abs(t1_tot - float(t2_fields["total_amount"])) > 1.0:
                conflict_fields.append("total_amount")

        # 2. Seller MST upgrade or explicit conflict detection (uses Mod-11 validation)
        t1_mst_ok, _t1_mst_err = validate_vn_mst(t1_fields.get("seller_tax_id"))
        t1_mst_clean = re.sub(r"[\s\-]", "", str(t1_fields.get("seller_tax_id") or ""))
        t2_mst_clean = re.sub(r"[\s\-]", "", str(t2_fields.get("seller_tax_id") or ""))
        if t2_mst_ok and t2_mst_clean:
            if not t1_mst_ok:
                merged_fields["seller_tax_id"] = t2_fields["seller_tax_id"]
                field_sources["seller_tax_id"] = "tier2_vlm"
                if "seller_tax_id" in t2_bboxes:
                    merged_bboxes["seller_tax_id"] = t2_bboxes["seller_tax_id"]
                else:
                    merged_bboxes.pop("seller_tax_id", None)
            elif t1_mst_clean != t2_mst_clean:
                conflict_fields.append("seller_tax_id")

        # 3. Fill missing non-monetary header fields safely (clearing any stale bbox)
        for hk in (
            "invoice_number", "receipt_id", "invoice_symbol", "invoice_date",
            "seller_name", "buyer_name", "buyer_tax_id",
        ):
            t1_val = str(t1_fields.get(hk) or "").strip()
            t2_val = str(t2_fields.get(hk) or "").strip()
            if hk == "invoice_date":
                t1_val, t2_val = _receipt_date(t1_val), _receipt_date(t2_val)
            elif hk in ("seller_name", "receipt_id"):
                t1_val, t2_val = _receipt_text(t1_val), _receipt_text(t2_val)
            if not t1_val and t2_val:
                merged_fields[hk] = t2_fields[hk]
                field_sources[hk] = "tier2_vlm"
                if hk in t2_bboxes:
                    merged_bboxes[hk] = t2_bboxes[hk]
                else:
                    merged_bboxes.pop(hk, None)
            elif t1_val and t2_val and t1_val != t2_val:
                conflict_fields.append(hk)

        # 4. Upgrade line items only when Tier 1 returned empty items and Tier 2 passed hard rules
        t1_items = t1_fields.get("line_items") or []
        t2_items = t2_fields.get("line_items") or []
        if not t1_items and t2_items and bool(t2_verif.get("passed_hard_rules", False)):
            merged_fields["line_items"] = t2_items
            field_sources["line_items"] = "tier2_vlm"

    merged_for_check = dict(merged_fields)
    merged_for_check["_parse_ok"] = True
    final_verif = verify_vlm_output(merged_for_check, math_tolerance=math_tolerance, is_b2b=is_b2b)
    final_verif = _apply_unresolved_warning_ledger(final_verif, upstream_flags, resolved_flags)

    return {
        "engine": "hybrid_2tier_cascaded",
        "tier2_triggered": True,
        "trigger_reasons": list(trigger_reasons or []),
        "fields": merged_fields,
        "grounding_bboxes": merged_bboxes,
        "field_sources": field_sources,
        "tier_conflict_fields": sorted(set(conflict_fields)),
        "tier2_verification": t2_verif,
        "final_verification": final_verif,
        "requires_human_review": True,  # Zero auto-approve invariant
    }


class HybridCascadedExtractor(BaseExtractor):
    """2-tier cascaded extractor combining LayoutLMv3 (Tier 1) and VLM Challenger (Tier 2)."""

    def __init__(
        self,
        tier1_extractor: BaseExtractor,
        tier2_extractor: Optional[BaseExtractor] = None,
        *,
        is_b2b: bool = True,
        math_tolerance: float = 1000.0,
    ):
        super().__init__(model_name="hybrid_2tier_cascaded", device=tier1_extractor.device)
        self.tier1_extractor = tier1_extractor
        self.tier2_extractor = tier2_extractor
        self.is_b2b = is_b2b
        self.math_tolerance = math_tolerance
        self.is_ready = bool(tier1_extractor.is_ready)

    def load(self, weights_path: Optional[str] = None) -> bool:
        ok = self.tier1_extractor.load(weights_path)
        self.is_ready = bool(ok)
        return self.is_ready

    def extract(self, image: Image.Image, ocr_tokens: List[Dict[str, Any]]) -> Dict[str, Any]:
        t1_out = self.tier1_extractor.extract(image, ocr_tokens)
        # Route on original evidence. A heuristic fill must never suppress an escalation.
        should_call, reasons = should_trigger_tier2(
            t1_out, is_b2b=self.is_b2b, math_tolerance=self.math_tolerance, require_complete=True
        )
        canon_t1 = _canonicalize_tier1_fields(t1_out)
        filled = _fill_thermal_fields(canon_t1, ocr_tokens, self.is_b2b)
        boxes = dict(t1_out.get("grounding_bboxes") or t1_out.get("entities_bbox") or {})
        for key in filled:
            boxes.pop(key, None)
        sources = {key: "thermal_ocr" if key in filled else "tier1" for key in canon_t1}
        tier2_error = None
        if should_call and self.tier2_extractor is not None:
            try:
                t2_out = self.tier2_extractor.extract(image, ocr_tokens)
            except Exception as exc:
                tier2_error = f"{type(exc).__name__}: {str(exc)[:180]}"
            else:
                merged = merge_tier1_and_tier2(
                    {**t1_out, "fields": canon_t1, "grounding_bboxes": boxes, "entities_bbox": {}},
                    t2_out, ocr_tokens, trigger_reasons=reasons,
                    is_b2b=self.is_b2b, math_tolerance=self.math_tolerance,
                )
                for key in filled:
                    if merged["field_sources"][key] == "tier1":
                        merged["field_sources"][key] = "thermal_ocr"
                return merged

        upstream_flags = _extract_upstream_blocking_flags(t1_out)
        t1_check = dict(canon_t1)
        t1_check["_parse_ok"] = True
        t1_verif = _apply_unresolved_warning_ledger(
            verify_vlm_output(t1_check, math_tolerance=self.math_tolerance, is_b2b=self.is_b2b),
            upstream_flags,
        )
        result = {
            "engine": "hybrid_tier1_fallback_t2_error" if tier2_error else "hybrid_tier1_only",
            "tier2_triggered": tier2_error is not None,
            "trigger_reasons": reasons,
            "fields": canon_t1,
            "grounding_bboxes": boxes,
            "field_sources": sources,
            "tier_conflict_fields": [],
            "final_verification": t1_verif,
            "requires_human_review": True,
        }
        if tier2_error:
            result["tier2_error"] = tier2_error
        return result
