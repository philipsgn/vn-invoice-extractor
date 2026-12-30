# -*- coding: utf-8 -*-
"""
extraction_quality_guard.py — Source-Typed Extraction Quality & Risk Assessment
===============================================================================
Phase 4B (ADR-045):
  - Pure Python, zero heavy dependencies (Vercel-safe).
  - Replaces naive confidence-based handwriting detection (since run_ocr.py
    historically emits hardcoded 1.0 confidence scores).
  - Separates signals cleanly by source_kind:
      * xml / xml_tt78, digital_pdf -> skip photographic/handwriting checks
      * scanned_pdf, image, camera_image -> evaluate blur, contrast, illumination,
        skew, OCR confidence availability, plus unresolved seller MST & table conflicts.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence


ASSESSMENT_VERSION = "phase4-v1"
IMAGE_RISK_WARNING_VI = (
    "Chất lượng ảnh hoặc vùng chữ viết có thể ảnh hưởng đến kết quả nhận dạng. "
    "Vui lòng đối chiếu các trường được đánh dấu với chứng từ gốc trước khi phê duyệt."
)

_DIGITAL_SOURCES = {"xml", "xml_tt78", "digital_pdf"}
_RASTER_SOURCES = {"scanned_pdf", "image", "camera_image"}
_MST_DIGITS_RE = re.compile(r"^\d{10}(?:\d{3})?$")

# Conservative default thresholds (diagnostic risk flags, not calibrated ML probabilities)
BLUR_LAPLACIAN_MIN = 80.0
CONTRAST_STD_MIN = 28.0
ILLUMINATION_UNEVEN_MAX = 65.0
RESIDUAL_SKEW_DEG_MAX = 6.5


def _is_valid_mst(raw: Any) -> bool:
    if raw is None:
        return False
    digits = re.sub(r"[\s-]", "", str(raw).strip())
    return bool(digits.isascii() and digits.isdigit() and _MST_DIGITS_RE.match(digits))


def _check_ocr_confidence_availability(recognition_evidence: Optional[Dict[str, Any]]) -> bool:
    """
    Determine whether real calibrated/non-placeholder OCR confidence scores exist.
    Returns False when missing, empty, non-numeric, or ALL values are hardcoded 1.0.
    """
    if not isinstance(recognition_evidence, dict):
        return False
    if recognition_evidence.get("confidence_semantics") == "heuristic_score_not_calibrated":
        return False
    if recognition_evidence.get("ocr_confidence_hardcoded") is True:
        return False
    confs = recognition_evidence.get("word_confidences")
    if not isinstance(confs, (list, tuple)) or len(confs) == 0:
        return False
    valid_vals: List[float] = []
    for c in confs:
        if isinstance(c, bool):
            continue
        try:
            fv = float(c)
        except (TypeError, ValueError):
            continue
        if math.isfinite(fv) and 0.0 <= fv <= 1.0:
            valid_vals.append(fv)
    if not valid_vals:
        return False
    # If every single word confidence equals 1.0, treat as placeholder hardcoded confidence
    if all(abs(v - 1.0) <= 1e-9 for v in valid_vals):
        return False
    return True


def assess_extraction_quality(
    *,
    source_kind: str,
    page_metrics: Optional[Dict[str, Any]] = None,
    recognition_evidence: Optional[Dict[str, Any]] = None,
    field_evidence: Optional[Dict[str, Any]] = None,
    table_evidence: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Assess extraction quality & review risk without fabricating handwriting confidence.
    """
    kind = str(source_kind or "image").strip().lower()
    reason_codes: List[str] = []
    image_risk_triggered = False

    if kind in _DIGITAL_SOURCES:
        ocr_conf_available = kind == "xml" or kind == "xml_tt78" or _check_ocr_confidence_availability(recognition_evidence)
    else:
        ocr_conf_available = _check_ocr_confidence_availability(recognition_evidence)
        if not ocr_conf_available:
            reason_codes.append("OCR_CONFIDENCE_UNAVAILABLE")

        if isinstance(page_metrics, dict) and page_metrics:
            blur = page_metrics.get("blur_laplacian_var")
            contrast = page_metrics.get("contrast_std")
            illum = page_metrics.get("illumination_unevenness")
            skew = page_metrics.get("residual_skew_deg")
            if skew is None:
                skew = page_metrics.get("estimated_skew_deg")

            try:
                if blur is not None and math.isfinite(float(blur)) and float(blur) < BLUR_LAPLACIAN_MIN:
                    reason_codes.append("LOW_IMAGE_QUALITY")
                    reason_codes.append("LOW_SHARPNESS")
                    image_risk_triggered = True
            except (TypeError, ValueError):
                pass
            try:
                if contrast is not None and math.isfinite(float(contrast)) and float(contrast) < CONTRAST_STD_MIN:
                    if "LOW_IMAGE_QUALITY" not in reason_codes:
                        reason_codes.append("LOW_IMAGE_QUALITY")
                    reason_codes.append("LOW_CONTRAST")
                    image_risk_triggered = True
            except (TypeError, ValueError):
                pass
            try:
                if illum is not None and math.isfinite(float(illum)) and float(illum) > ILLUMINATION_UNEVEN_MAX:
                    reason_codes.append("UNEVEN_ILLUMINATION")
                    image_risk_triggered = True
            except (TypeError, ValueError):
                pass
            try:
                if skew is not None and math.isfinite(float(skew)) and abs(float(skew)) > RESIDUAL_SKEW_DEG_MAX:
                    reason_codes.append("HIGH_SKEW_DETECTED")
                    image_risk_triggered = True
            except (TypeError, ValueError):
                pass

        # Optional suspected handwriting signal only when explicitly reported on a non-stamp/signature field
        if isinstance(recognition_evidence, dict):
            if (
                recognition_evidence.get("suspected_handwriting_in_value_field") is True
                and not recognition_evidence.get("only_signature_or_stamp", False)
            ):
                reason_codes.append("SUSPECTED_HANDWRITING")
                image_risk_triggered = True

    # Source-agnostic structural / accounting evidence checks
    if isinstance(field_evidence, dict):
        seller_mst = field_evidence.get("seller_mst")
        if seller_mst is None or str(seller_mst).strip() == "" or not _is_valid_mst(seller_mst):
            reason_codes.append("UNRESOLVED_SELLER_MST")
        if field_evidence.get("has_invalid_vat_rate") is True:
            reason_codes.append("INVALID_VAT_RATE")

    if isinstance(table_evidence, dict):
        if table_evidence.get("has_numeric_conflict") is True:
            reason_codes.append("TABLE_NUMERIC_CONFLICT")
        elif isinstance(table_evidence.get("items"), Sequence):
            if any(isinstance(it, dict) and it.get("numeric_conflict") for it in table_evidence["items"]):
                reason_codes.append("TABLE_NUMERIC_CONFLICT")

    # Deduplicate preserving order
    dedup_codes: List[str] = []
    for code in reason_codes:
        if code not in dedup_codes:
            dedup_codes.append(code)

    blocking_codes = {
        "LOW_IMAGE_QUALITY",
        "UNEVEN_ILLUMINATION",
        "HIGH_SKEW_DETECTED",
        "SUSPECTED_HANDWRITING",
        "UNRESOLVED_SELLER_MST",
        "INVALID_VAT_RATE",
        "TABLE_NUMERIC_CONFLICT",
    }
    has_blocking_risk = any(c in blocking_codes for c in dedup_codes)

    return {
        "assessment_version": ASSESSMENT_VERSION,
        "source_kind": kind if kind in (_DIGITAL_SOURCES | _RASTER_SOURCES) else "image",
        "status": "REVIEW_REQUIRED" if has_blocking_risk else "OK",
        "reason_codes": dedup_codes,
        "ocr_confidence_available": bool(ocr_conf_available),
        "requires_explicit_resolution": bool(has_blocking_risk),
        "export_blocked": bool(has_blocking_risk),
        "warning_vi": IMAGE_RISK_WARNING_VI if image_risk_triggered else None,
    }
