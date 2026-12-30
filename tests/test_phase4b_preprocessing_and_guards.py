# -*- coding: utf-8 -*-
"""Phase 4B tests: geometry-tracked preprocessing, non-destructive Vietnamese matcher,
source-typed extraction quality guard, and pipeline flatten propagation (ADR-045)."""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_ROOT), str(_ROOT / "inference" / "web_app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np
import pytest

from inference.image_preprocessor import (
    PreprocessOptions,
    PreprocessedPage,
    map_bbox_to_original,
    map_quad_to_original,
    preprocess_invoice_image,
)
from src.rules.extraction_quality_guard import (
    IMAGE_RISK_WARNING_VI,
    assess_extraction_quality,
)
from src.rules.vietnamese_spell_refiner import (
    normalize_for_matching,
    suggest_corrections,
)


# ── 1. Geometry-tracked preprocessing & inverse bbox mapping ─────────────────


def test_landscape_90cw_rotation_inverse_bbox_exact():
    """Landscape 1000x600 rotated 90° CW maps [100,200,400,300] in P -> [200,600,300,900] in S."""
    img = np.full((600, 1000, 3), 255, dtype=np.uint8)
    page = preprocess_invoice_image(
        img,
        page_index=0,
        options=PreprocessOptions(
            auto_rotate_landscape=True,
            enable_deskew=False,
            resize_to_target_width=False,
            enable_clahe=False,
        ),
    )
    assert page.source_width == 1000
    assert page.source_height == 600
    assert page.processed_width == 600
    assert page.processed_height == 1000
    assert page.fallback_reason is None
    assert map_bbox_to_original([100, 200, 400, 300], page) == [200, 600, 300, 900]

    quad = map_quad_to_original([100, 200, 400, 300], page)
    assert quad is not None
    assert len(quad) == 4


def test_resize_and_upscale_round_trip_bbox_exact():
    """Proportional resize to target width preserves normalized [0..1000] bbox coordinates."""
    img = np.full((1100, 800, 3), 245, dtype=np.uint8)
    page = preprocess_invoice_image(
        img,
        options=PreprocessOptions(
            auto_rotate_landscape=False,
            enable_deskew=False,
            resize_to_target_width=True,
            target_w=1588,
            enable_clahe=False,
        ),
    )
    assert page.processed_width == 1588
    assert np.allclose(page.source_to_processed @ page.processed_to_source, np.eye(3), atol=1e-9)
    mapped = map_bbox_to_original([120, 250, 880, 420], page)
    assert mapped == [120, 250, 880, 420]


def test_deskew_matrix_inverts_and_round_trips_rotated_lines():
    """Slightly skewed synthetic document triggers deskew once with invertible H_{S->P}."""
    import cv2

    base = np.full((1000, 800, 3), 255, dtype=np.uint8)
    for y in range(120, 880, 40):
        cv2.line(base, (80, y), (720, y), (0, 0, 0), 3)
    M = cv2.getRotationMatrix2D((400, 500), 3.0, 1.0)
    skewed = cv2.warpAffine(base, M, (800, 1000), borderValue=(255, 255, 255))

    page = preprocess_invoice_image(
        skewed,
        options=PreprocessOptions(
            auto_rotate_landscape=False,
            enable_deskew=True,
            resize_to_target_width=False,
            enable_clahe=False,
        ),
    )
    assert page.quality_metrics["estimated_skew_deg"] != 0.0
    assert any(op["op"] == "deskew" for op in page.operations)
    assert np.allclose(page.source_to_processed @ page.processed_to_source, np.eye(3), atol=1e-8)

    # Box inside content region maps strictly inside [0, 1000] with valid positive area
    box_s = map_bbox_to_original([150, 200, 850, 260], page)
    assert box_s is not None
    assert 0 <= box_s[0] < box_s[2] <= 1000
    assert 0 <= box_s[1] < box_s[3] <= 1000


def test_clahe_only_triggers_on_uneven_illumination():
    """Uniform image skips CLAHE; heavy shadow gradient triggers conservative luminance CLAHE."""
    uniform = np.full((600, 500, 3), 220, dtype=np.uint8)
    p_flat = preprocess_invoice_image(
        uniform,
        options=PreprocessOptions(
            auto_rotate_landscape=False,
            enable_deskew=False,
            resize_to_target_width=False,
            enable_clahe=True,
        ),
    )
    assert p_flat.quality_metrics["clahe_applied"] is False

    # Build realistic uneven shadow across document containing crisp dark text-like strokes
    import cv2
    grad = np.tile(np.linspace(120, 235, 500, dtype=np.uint8), (600, 1))
    shadow = np.stack([grad, grad, grad], axis=-1)
    for y in range(60, 560, 28):
        cv2.putText(shadow, "MST: 0314444444  TONG: 1.100.000", (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (30, 30, 30), 2)
    p_shadow = preprocess_invoice_image(
        shadow,
        options=PreprocessOptions(
            auto_rotate_landscape=False,
            enable_deskew=False,
            resize_to_target_width=False,
            enable_clahe=True,
            clahe_illumination_threshold=35.0,
        ),
    )
    assert p_shadow.quality_metrics["illumination_unevenness"] >= 35.0
    assert p_shadow.quality_metrics["clahe_applied"] is True
    assert p_shadow.image_bgr.shape == shadow.shape


def test_map_bbox_rejects_invalid_degenerate_and_singular():
    """Invalid, non-finite, zero-area bboxes and finite/NaN singular matrices return None cleanly."""
    img = np.full((400, 300, 3), 255, dtype=np.uint8)
    page = preprocess_invoice_image(
        img,
        options=PreprocessOptions(enable_deskew=False, resize_to_target_width=False, enable_clahe=False),
    )
    for bad in (None, [], [1, 2, 3], [100, 100, 100, 200], [100, 200, 50, 300], [float("nan"), 0, 100, 100], [True, 0, 100, 100]):
        assert map_bbox_to_original(bad, page) is None

    # Non-finite inverse
    nan_page = PreprocessedPage(
        image_bgr=img,
        source_width=300,
        source_height=400,
        processed_width=300,
        processed_height=400,
        source_to_processed=np.zeros((3, 3), dtype=np.float64),
        processed_to_source=np.full((3, 3), float("nan"), dtype=np.float64),
    )
    assert map_bbox_to_original([10, 10, 100, 100], nan_page) is None

    # Finite rank-deficient singular inverse (P4B-R1-003)
    finite_singular_page = PreprocessedPage(
        image_bgr=img,
        source_width=300,
        source_height=400,
        processed_width=300,
        processed_height=400,
        source_to_processed=np.eye(3, dtype=np.float64),
        processed_to_source=np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64),
    )
    assert map_bbox_to_original([10, 10, 100, 100], finite_singular_page) is None


def test_clahe_rejects_smooth_gradient_contrast_loss():
    """P4B-R1-004: Smooth uneven gradient causing ~15% contrast drop MUST fall back to baseline."""
    grad = np.tile(np.linspace(0, 245, 500, dtype=np.uint8), (600, 1))
    img = np.stack([grad, grad, grad], axis=-1)
    page = preprocess_invoice_image(
        img,
        options=PreprocessOptions(
            auto_rotate_landscape=False,
            enable_deskew=False,
            resize_to_target_width=False,
            enable_clahe=True,
            clahe_illumination_threshold=35.0,
        ),
    )
    assert page.quality_metrics["illumination_unevenness"] >= 35.0
    assert page.quality_metrics["clahe_applied"] is False
    assert page.fallback_reason == "clahe_degraded_contrast"


def test_skew_guard_uses_residual_skew_not_applied_correction():
    """P4B-R1-005: Corrected 7° doc has residual 0° (OK); uncorrected 12° doc escalates HIGH_SKEW_DETECTED."""
    import cv2

    base = np.full((1000, 800, 3), 255, dtype=np.uint8)
    for y in range(120, 880, 40):
        cv2.line(base, (80, y), (720, y), (0, 0, 0), 3)

    M7 = cv2.getRotationMatrix2D((400, 500), 7.0, 1.0)
    img7 = cv2.warpAffine(base, M7, (800, 1000), borderValue=(255, 255, 255))
    p7 = preprocess_invoice_image(
        img7,
        options=PreprocessOptions(auto_rotate_landscape=False, enable_deskew=True, resize_to_target_width=False, enable_clahe=False),
    )
    assert abs(p7.quality_metrics["applied_deskew_deg"]) >= 6.0
    assert p7.quality_metrics["residual_skew_deg"] == 0.0
    qa7 = assess_extraction_quality(
        source_kind="image",
        page_metrics=p7.quality_metrics,
        field_evidence={"seller_mst": "0314444444"},
    )
    assert "HIGH_SKEW_DETECTED" not in qa7["reason_codes"]

    M12 = cv2.getRotationMatrix2D((400, 500), 12.0, 1.0)
    img12 = cv2.warpAffine(base, M12, (800, 1000), borderValue=(255, 255, 255))
    p12 = preprocess_invoice_image(
        img12,
        options=PreprocessOptions(auto_rotate_landscape=False, enable_deskew=True, resize_to_target_width=False, enable_clahe=False),
    )
    assert p12.quality_metrics["applied_deskew_deg"] == 0.0
    assert p12.quality_metrics["residual_skew_deg"] >= 10.0
    qa12 = assess_extraction_quality(
        source_kind="image",
        page_metrics=p12.quality_metrics,
        field_evidence={"seller_mst": "0314444444"},
    )
    assert "HIGH_SKEW_DETECTED" in qa12["reason_codes"]


# ── 2. Non-destructive Vietnamese anchor matching & suggestions ────────────────


def test_vietnamese_spell_refiner_preserves_raw_tokens_and_protects_spans():
    """Matching view folds accents & tilde joiners without ever mutating raw_text/bbox/page."""
    tokens = [
        {"raw_text": "Ma~so~thue", "bbox": [10, 20, 120, 40], "page": 1},
        {"raw_text": "0314444444", "bbox": [130, 20, 260, 40], "page": 1},
        {"raw_text": "CÔNG TY TNHH HẠ TẦNG SỐ AN PHÁT", "bbox": [10, 50, 400, 80], "page": 1},
        {"raw_text": "Double A A4 80gsm HP Pro KCT 10%", "bbox": [10, 120, 450, 145], "page": 2},
        {"raw_text": "Thue GTGT", "bbox": [10, 200, 100, 220], "page": 2},
    ]
    view = normalize_for_matching(tokens, region="header", language_context="vi")

    assert view.tokens[0].raw_text == "Ma~so~thue"
    assert view.tokens[0].matching_text == "ma so thue"
    assert view.tokens[0].bbox == [10, 20, 120, 40]
    assert view.tokens[0].page == 1
    assert "WS_TILDE_NORMALIZE" in view.tokens[0].applied_rule_ids

    # Protected spans keep MST, COMPLETE legal names ("HẠ TẦNG SỐ", "AN PHÁT"), product models, and VAT tokens safe
    assert len(view.tokens[1].protected_spans) > 0
    legal_raw = view.tokens[2].raw_text
    legal_substrings = [legal_raw[s:e] for s, e, _ in view.tokens[2].protected_spans]
    assert "HẠ TẦNG SỐ" in legal_substrings
    assert "AN PHÁT" in legal_substrings
    assert len(view.tokens[3].protected_spans) > 0
    assert view.tokens[3].raw_text == "Double A A4 80gsm HP Pro KCT 10%"
    assert view.tokens[3].page == 2

    rule_ids = {h["rule_id"] for h in view.label_hits}
    assert "LABEL_TAX_CODE" in rule_ids
    assert "LABEL_VAT_AMOUNT" in rule_ids


def test_suggest_corrections_is_readonly_and_skips_protected_fields():
    """Suggestions never auto-apply and ignore MST, numbers, VAT, and protected entities."""
    assert suggest_corrections("seller_mst", "Ma so thue 0314444444") == []
    assert suggest_corrections("vat_rate", "KCT") == []
    assert suggest_corrections("item_name", "Double A A4 80gsm HP Pro") == []

    suggs = suggest_corrections("note", "Ma so thue va Thue GTGT, don vi: Khoa")
    assert len(suggs) >= 2
    assert all(s["auto_apply"] is False and s["requires_human_review"] is True for s in suggs)


# ── 3. Source-typed extraction quality guard ─────────────────────────────────


def test_quality_guard_skips_photo_checks_for_xml_and_digital_pdf():
    """XML and trusted digital PDFs ignore photographic blur/contrast/shadow signals."""
    bad_photo_metrics = {
        "blur_laplacian_var": 5.0,
        "contrast_std": 5.0,
        "illumination_unevenness": 120.0,
        "estimated_skew_deg": 12.0,
    }
    for src in ("xml", "xml_tt78", "digital_pdf"):
        res = assess_extraction_quality(
            source_kind=src,
            page_metrics=bad_photo_metrics,
            field_evidence={"seller_mst": "0314444444"},
            table_evidence={"items": []},
        )
        assert res["status"] == "OK"
        assert res["export_blocked"] is False
        assert res["warning_vi"] is None
        assert "LOW_IMAGE_QUALITY" not in res["reason_codes"]


def test_quality_guard_detects_hardcoded_1_confidence_and_risk_flags():
    """Hardcoded 1.0 word confidences report ocr_confidence_available=False and trigger honest risk flags."""
    res = assess_extraction_quality(
        source_kind="camera_image",
        page_metrics={
            "blur_laplacian_var": 40.0,
            "contrast_std": 35.0,
            "illumination_unevenness": 80.0,
            "estimated_skew_deg": 2.0,
        },
        recognition_evidence={"word_confidences": [1.0, 1.0, 1.0]},
        field_evidence={"seller_mst": "~031444444", "has_invalid_vat_rate": True},
        table_evidence={"items": [{"name": "A", "numeric_conflict": True}]},
    )
    assert res["assessment_version"] == "phase4-v1"
    assert res["ocr_confidence_available"] is False
    assert res["status"] == "REVIEW_REQUIRED"
    assert res["requires_explicit_resolution"] is True
    assert res["export_blocked"] is True
    assert res["warning_vi"] == IMAGE_RISK_WARNING_VI
    for expected in (
        "OCR_CONFIDENCE_UNAVAILABLE",
        "LOW_IMAGE_QUALITY",
        "UNEVEN_ILLUMINATION",
        "UNRESOLVED_SELLER_MST",
        "INVALID_VAT_RATE",
        "TABLE_NUMERIC_CONFLICT",
    ):
        assert expected in res["reason_codes"]


def test_quality_guard_ignores_handwritten_signature_only():
    """Signature/stamp handwriting alone does NOT escalate to SUSPECTED_HANDWRITING."""
    res = assess_extraction_quality(
        source_kind="scanned_pdf",
        page_metrics={"blur_laplacian_var": 150.0, "contrast_std": 50.0, "illumination_unevenness": 20.0, "estimated_skew_deg": 0.5},
        recognition_evidence={"word_confidences": [0.92, 0.88], "suspected_handwriting_in_value_field": True, "only_signature_or_stamp": True},
        field_evidence={"seller_mst": "0314444444"},
    )
    assert res["ocr_confidence_available"] is True
    assert "SUSPECTED_HANDWRITING" not in res["reason_codes"]
    assert res["status"] == "OK"


# ── 4. Pipeline _flatten_result propagation ──────────────────────────────────


def test_flatten_result_preserves_quality_assessment():
    """_flatten_result() keeps structured quality_assessment intact for persistence & API."""
    import sys
    sys.path.extend(["inference/web_app", "."])
    from app import _flatten_result

    qa = assess_extraction_quality(
        source_kind="image",
        page_metrics={"blur_laplacian_var": 30.0},
        field_evidence={"seller_mst": "0314444444"},
    )
    pipe_res = {
        "invoice": {"number": "0000101", "date": "2026-11-20", "subtotal": 100000, "vat_amount": 10000, "total_amount": 110000},
        "seller": {"name": "ABC", "tax_code": "0314444444"},
        "items": [{"name": "Paper", "quantity": 1, "unit_price": 100000, "total": 100000}],
        "quality_assessment": qa,
    }
    flat = _flatten_result(pipe_res, "scan.jpg")
    assert flat["quality_assessment"] == qa
    assert flat["quality_assessment"]["status"] == "REVIEW_REQUIRED"


def test_p4b_r1_001_002_serialization_and_vat_guard_ordering():
    """P4B-R1-001 & P4B-R1-002: Multipage dict locators survive serialization intact,
    and stage5_format + _normalize_vat_rate flag malformed VAT for quality_assessment."""
    from app import _normalize_vat_rate, stage5_format
    from src.invoice_schema import serialize_invoice_result

    raw = {
        "invoice": {"number": "0000101", "date": "2026-11-20", "subtotal": 100000, "vat_rate": "10%"},
        "seller": {"name": "ABC", "tax_code": "0314444444"},
        "items": [
            {
                "name": "Paper p2",
                "quantity": 1,
                "unit_price": 100000,
                "total": 100000,
                "vat_rate": "garbage",
                "bbox": {"kind": "bbox", "page": 2, "bbox_0_1000": [150, 250, 350, 450]},
                "_bbox_mapped": True,
            }
        ],
    }
    ser = serialize_invoice_result(raw)
    assert ser["items"][0]["bbox"] == {"kind": "bbox", "page": 2, "bbox_0_1000": [150, 250, 350, 450]}
    st5 = stage5_format(ser, "p2.png", 10.0)
    assert st5["items"][0].get("_vat_rate_invalid") is True
    assert _normalize_vat_rate("garbage") is None

    qa = assess_extraction_quality(
        source_kind="digital_pdf",
        field_evidence={
            "seller_mst": "0314444444",
            "has_invalid_vat_rate": any(it.get("_vat_rate_invalid") for it in st5["items"]),
        },
        table_evidence={"items": st5["items"]},
    )
    assert qa["status"] == "REVIEW_REQUIRED"
    assert qa["export_blocked"] is True
    assert "INVALID_VAT_RATE" in qa["reason_codes"]


def test_p4b_r2_001_scalar_seller_mst_after_stage5_stays_ok():
    """P4B-R2-001: Valid scalar seller.tax_code flattened by stage5_format must NOT trigger UNRESOLVED_SELLER_MST."""
    from app import extract_field_value, stage5_format
    from src.invoice_schema import serialize_invoice_result

    raw_ok = {
        "invoice": {"number": "0000201", "date": "2026-11-20", "subtotal": 100000, "vat_rate": "10%"},
        "seller": {"name": "CONG TY ABC", "tax_code": "0101243150"},
        "items": [{"name": "Paper", "quantity": 1, "unit_price": 100000, "total": 100000, "vat_rate": "10%"}],
    }
    st5_ok = stage5_format(serialize_invoice_result(raw_ok), "ok.pdf", 5.0)
    mst_val = extract_field_value(st5_ok.get("seller", {}).get("tax_code"))
    assert mst_val == "0101243150"
    qa_ok = assess_extraction_quality(
        source_kind="digital_pdf",
        field_evidence={
            "seller_mst": mst_val,
            "has_invalid_vat_rate": any(it.get("_vat_rate_invalid") for it in st5_ok["items"]),
        },
        table_evidence={"items": st5_ok["items"]},
    )
    assert qa_ok["status"] == "OK"
    assert qa_ok["export_blocked"] is False
    assert "UNRESOLVED_SELLER_MST" not in qa_ok["reason_codes"]

    # Missing / malformed seller MST MUST still block
    for bad_mst in (None, "", "~031444444"):
        raw_bad = dict(raw_ok, seller={"name": "CONG TY ABC", "tax_code": bad_mst})
        st5_bad = stage5_format(serialize_invoice_result(raw_bad), "bad.pdf", 5.0)
        mst_bad = extract_field_value(st5_bad.get("seller", {}).get("tax_code"))
        qa_bad = assess_extraction_quality(
            source_kind="digital_pdf",
            field_evidence={"seller_mst": mst_bad},
            table_evidence={"items": st5_bad["items"]},
        )
        assert qa_bad["status"] == "REVIEW_REQUIRED"
        assert qa_bad["export_blocked"] is True
        assert "UNRESOLVED_SELLER_MST" in qa_bad["reason_codes"]


def test_p4b_r2_002_digital_pdf_continuation_locator_contract():
    """P4B-R2-002: Multipage digital PDF continuation keeps page:2 locator without inversion."""
    from src.invoice_schema import serialize_invoice_result

    raw = {
        "invoice": {"number": "0000202", "date": "2026-11-20", "subtotal": 100000, "vat_rate": "10%"},
        "seller": {"name": "ABC", "tax_code": "0101243150"},
        "items": [
            {
                "name": "Digital p2 item",
                "quantity": 1,
                "unit_price": 100000,
                "total": 100000,
                "vat_rate": "10%",
                "bbox": {"kind": "bbox", "page": 2, "bbox_0_1000": [150, 250, 350, 450]},
                "_bbox_mapped": True,
            }
        ],
    }
    ser = serialize_invoice_result(raw)
    assert ser["items"][0]["bbox"] == {"kind": "bbox", "page": 2, "bbox_0_1000": [150, 250, 350, 450]}


def test_p4b_r3_001_digital_pdf_continuation_updates_all_four_footer_locators():
    """P4B-R3-001: Execute the real digital PDF continuation footer block from app.py
    and assert all 4 footer fields replace stale page-1 boxes with page-2 locators."""
    from pathlib import Path
    from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner

    app_src = Path("inference/web_app/app.py").read_text(encoding="utf-8")
    marker = "if digital_pages and len(digital_pages) > 1 and isinstance(raw_result, dict):"
    assert marker in app_src
    # Confirm all 4 footer bbox keys are wrapped in the digital continuation block
    seg_start = app_src.index(marker)
    seg_end = app_src.index("elif not digital_pages and len(pages) > 1", seg_start)
    digital_block = app_src[seg_start:seg_end]
    for hk_b, eb_k in [
        ("subtotal_bbox", "subtotal"),
        ("vat_rate_bbox", "vat_rate"),
        ("vat_amount_bbox", "vat_amount"),
        ("total_amount_bbox", "total_amount"),
    ]:
        assert f'("{hk_b}", "{eb_k}")' in digital_block

    # Execute the actual continuation block against page-2 footer tokens
    p_words = [
        "Cộng", "tiền", "hàng:", "100000",
        "VAT", "rate:", "10%",
        "VAT", "Amount:", "10000",
        "Grand", "Total:", "110000",
    ]
    p_bboxes = [
        [100, 760, 200, 780], [210, 760, 300, 780], [310, 760, 400, 780], [600, 760, 800, 780],
        [100, 810, 200, 830], [210, 810, 300, 830], [600, 810, 800, 830],
        [100, 860, 200, 880], [210, 860, 320, 880], [600, 860, 800, 880],
        [100, 910, 200, 930], [210, 910, 320, 930], [600, 910, 800, 930],
    ]
    raw_result = {
        "invoice": {},
        "items": [],
        "entities_bbox": {
            "subtotal": [1, 2, 30, 40],
            "vat_rate": [1, 2, 30, 40],
            "vat_amount": [1, 2, 30, 40],
            "total_amount": [1, 2, 30, 40],
            "items": [],
        },
    }
    ns = {
        "digital_pages": [(["page1"], [[1, 1, 10, 10]]), (p_words, p_bboxes)],
        "raw_result": raw_result,
        "make_field": lambda v, c: {"value": v, "confidence": c},
    }
    import textwrap
    exec(textwrap.dedent(digital_block), ns)

    p_heur = HeuristicAnchorRefiner.refine_all(p_words, p_bboxes)
    eb = raw_result["entities_bbox"]
    for hk_b, eb_k in [
        ("subtotal_bbox", "subtotal"),
        ("vat_rate_bbox", "vat_rate"),
        ("vat_amount_bbox", "vat_amount"),
        ("total_amount_bbox", "total_amount"),
    ]:
        assert isinstance(eb[eb_k], dict), f"{eb_k} stayed legacy: {eb[eb_k]!r}"
        assert eb[eb_k] == {"kind": "bbox", "page": 2, "bbox_0_1000": list(p_heur[hk_b])}
