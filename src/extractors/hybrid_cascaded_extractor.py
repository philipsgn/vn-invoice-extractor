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
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from src.extractors.vlm_challenger import (
    _parse_money,
    ground_fields_to_ocr_bboxes,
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


def _canonicalize_tier1_fields(tier1_result: Dict[str, Any]) -> Dict[str, Any]:
    """Canonicalize nested or flat Tier 1 extraction dict into unified schema keys."""
    src = tier1_result.get("fields") if isinstance(tier1_result.get("fields"), dict) else tier1_result
    out = dict(src or {})
    if not out.get("seller_tax_id") and out.get("vendor_tax_id"):
        out["seller_tax_id"] = out["vendor_tax_id"]
    if out.get("subtotal") is None and out.get("net_amount") is not None:
        out["subtotal"] = out["net_amount"]
    if not out.get("seller_name") and out.get("vendor_name"):
        out["seller_name"] = out["vendor_name"]
    if not out.get("invoice_symbol") and out.get("invoice_series"):
        out["invoice_symbol"] = out["invoice_series"]
    return out


def _is_valid_pos_amount(val: Any) -> bool:
    parsed = _parse_money(val)
    return parsed is not None and math.isfinite(parsed) and parsed > 0


def should_trigger_tier2(
    tier1_result: Dict[str, Any],
    *,
    is_b2b: bool = True,
    math_tolerance: float = 1000.0,
) -> Tuple[bool, List[str]]:
    """Return `(should_trigger, reason_codes)` deciding whether to escalate to Tier 2 VLM."""
    reasons: List[str] = []
    fields = _canonicalize_tier1_fields(tier1_result)
    qa = tier1_result.get("quality_assessment") or {}
    flags = set(qa.get("reason_codes") or qa.get("flags") or qa.get("warnings") or [])

    for opt in sorted(flags & OPTICAL_TRIGGER_FLAGS):
        reasons.append(opt)

    tot = _parse_money(fields.get("total_amount"))
    sub = _parse_money(fields.get("subtotal"))
    vat = _parse_money(fields.get("vat_amount"))
    vat_treatment = str(fields.get("vat_treatment") or "").upper()

    if tot is None or not math.isfinite(tot) or tot <= 0:
        reasons.append("MISSING_OR_INVALID_TOTAL")
    elif sub is not None and vat is not None:
        if abs((sub + vat) - tot) > math_tolerance:
            reasons.append("ARITHMETIC_MISMATCH")
    elif is_b2b and vat is None and vat_treatment not in ("KCT", "ZERO_RATE"):
        reasons.append("MISSING_VAT_AMOUNT")

    if is_b2b:
        mst = str(fields.get("seller_tax_id") or "").replace("-", "").replace(" ", "")
        if not mst or not _MST_DIGITS_RE.match(mst):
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

    if t2_parsed_ok:
        t2_warnings = set(t2_verif.get("warnings") or [])
        t2_arith_ok = bool(t2_verif.get("arithmetic_ok", False))
        t2_line_items_ok = "LINE_ITEMS_SUM_MISMATCH" not in t2_warnings
        t2_monetary_ok = (
            t2_arith_ok
            and t2_line_items_ok
            and not ({"VAT_TREATMENT_MISMATCH", "INVALID_VAT_RATE"} & t2_warnings)
        )
        t2_mst_ok = bool(t2_verif.get("seller_mst_ok", False))

        # 1. Atomic monetary group upgrade ONLY when Tier 2 passes arithmetic AND line-item checks
        if not t2_line_items_ok:
            conflict_fields.append("line_items")
        if t2_monetary_ok and _is_valid_pos_amount(t2_fields.get("total_amount")):
            t1_sub = _parse_money(t1_fields.get("subtotal"))
            t1_vat = _parse_money(t1_fields.get("vat_amount"))
            t1_tot = _parse_money(t1_fields.get("total_amount"))
            t1_math_bad = (
                t1_tot is None
                or t1_tot <= 0
                or (
                    t1_sub is not None
                    and t1_vat is not None
                    and abs((t1_sub + t1_vat) - t1_tot) > math_tolerance
                )
            )
            if t1_math_bad:
                for mk in ("subtotal", "vat_amount", "vat_rate", "vat_treatment", "total_amount"):
                    merged_fields[mk] = t2_fields.get(mk)
                    field_sources[mk] = "tier2_vlm"
                    # Remove stale Tier 1 bbox when replacing value; attach new bbox ONLY if verified and non-empty
                    if mk in t2_bboxes and t2_fields.get(mk) not in (None, ""):
                        merged_bboxes[mk] = t2_bboxes[mk]
                    else:
                        merged_bboxes.pop(mk, None)
            elif abs(t1_tot - float(t2_fields["total_amount"])) > 1.0:
                conflict_fields.append("total_amount")

        # 2. Seller MST upgrade or explicit conflict detection (canonicalized aliases already applied)
        t1_mst_clean = str(t1_fields.get("seller_tax_id") or "").replace("-", "").replace(" ", "")
        t2_mst_clean = str(t2_fields.get("seller_tax_id") or "").replace("-", "").replace(" ", "")
        if t2_mst_ok and t2_mst_clean:
            if not _MST_DIGITS_RE.match(t1_mst_clean):
                merged_fields["seller_tax_id"] = t2_fields["seller_tax_id"]
                field_sources["seller_tax_id"] = "tier2_vlm"
                if "seller_tax_id" in t2_bboxes:
                    merged_bboxes["seller_tax_id"] = t2_bboxes["seller_tax_id"]
                else:
                    merged_bboxes.pop("seller_tax_id", None)
            elif t1_mst_clean != t2_mst_clean:
                conflict_fields.append("seller_tax_id")

        # 3. Fill missing non-monetary header fields safely (clearing any stale bbox)
        for hk in ("invoice_number", "invoice_symbol", "invoice_date", "seller_name", "buyer_name", "buyer_tax_id"):
            t1_val = str(t1_fields.get(hk) or "").strip()
            t2_val = str(t2_fields.get(hk) or "").strip()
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
        canon_t1 = _canonicalize_tier1_fields(t1_out)
        should_call, reasons = should_trigger_tier2(
            t1_out, is_b2b=self.is_b2b, math_tolerance=self.math_tolerance
        )
        if not should_call or self.tier2_extractor is None:
            return {
                "engine": "hybrid_tier1_only",
                "tier2_triggered": False,
                "trigger_reasons": reasons,
                "fields": canon_t1,
                "grounding_bboxes": dict(t1_out.get("grounding_bboxes") or t1_out.get("entities_bbox") or {}),
                "field_sources": {k: "tier1" for k in canon_t1.keys()},
                "tier_conflict_fields": [],
                "requires_human_review": True,
            }

        try:
            t2_out = self.tier2_extractor.extract(image, ocr_tokens)
        except Exception as exc:
            return {
                "engine": "hybrid_tier1_fallback_t2_error",
                "tier2_triggered": True,
                "trigger_reasons": reasons,
                "tier2_error": f"{type(exc).__name__}: {str(exc)[:180]}",
                "fields": canon_t1,
                "grounding_bboxes": dict(t1_out.get("grounding_bboxes") or t1_out.get("entities_bbox") or {}),
                "field_sources": {k: "tier1" for k in canon_t1.keys()},
                "tier_conflict_fields": [],
                "requires_human_review": True,
            }

        return merge_tier1_and_tier2(
            t1_out,
            t2_out,
            ocr_tokens,
            trigger_reasons=reasons,
            is_b2b=self.is_b2b,
            math_tolerance=self.math_tolerance,
        )
