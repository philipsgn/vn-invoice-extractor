# -*- coding: utf-8 -*-
"""Unit tests for Phase R1B (camera-degraded augmenter) & Phase R2 (baseline benchmark metrics)."""
from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from scripts.research.augment_realistic_vat_train import degrade_invoice_with_bboxes
from scripts.research.run_kie_benchmark import (
    classify_error_bucket,
    extract_gt_canonical_fields,
    match_field_value,
    parse_date_canonical,
    parse_vn_amount,
    validate_sealed_test_records,
)
from scripts.research.verify_corpus_layout import LAYOUT_RETAIL, LAYOUT_VAT_B2B


def test_degrade_invoice_with_bboxes_determinism_and_bounds():
    im = Image.new("RGB", (500, 700), (250, 250, 250))
    draw = ImageDraw.Draw(im)
    draw.rectangle([50, 80, 450, 140], fill=(20, 20, 20))
    boxes = [[100, 114, 900, 200], [50, 500, 400, 560]]

    out1, b1, m1 = degrade_invoice_with_bboxes(im, boxes, seed=123)
    out2, b2, m2 = degrade_invoice_with_bboxes(im, boxes, seed=123)

    assert out1.size == (500, 700)
    assert b1 == b2
    assert m1["homography"] == m2["homography"]
    assert len(b1) == 2
    for x1, y1, x2, y2 in b1:
        assert 0 <= x1 < x2 <= 1000
        assert 0 <= y1 < y2 <= 1000


def test_amount_date_and_field_matching():
    assert parse_vn_amount("42.590.000") == 42590000.0
    assert parse_vn_amount("14.000,00") == 14000.0
    assert parse_vn_amount("74,000") == 74000.0
    assert parse_vn_amount(19078834) == 19078834.0
    assert parse_date_canonical("17.07.2018 19:14") == "17/07/2018"
    assert parse_date_canonical("Ngày : 11/08/2020 08:06") == "11/08/2020"

    assert match_field_value("total_amount", 42590000, "42.590.000")
    assert match_field_value("seller_tax_id", "0312479363-001", "0312479363001")
    assert match_field_value("invoice_number", "00161142", "161142")
    assert match_field_value("invoice_date", "17.07.2018", "17/07/2018")
    assert match_field_value("seller_name", "MINIMART ANAN", "Minimart Anan Hà Nội")
    assert not match_field_value("total_amount", 42590000, 42500000)


def test_error_bucket_attribution():
    assert classify_error_bucket(
        field="total_amount",
        gt_val=42590000,
        pred_val=0,
        raw_ocr_text="Tong cong 42.590.000",
        quality_flags=["BLURRY_IMAGE"],
    ) == "image_degradation"

    assert classify_error_bucket(
        field="seller_tax_id",
        gt_val="0312479363",
        pred_val="0312479368",
        raw_ocr_text="MST 0312479368",
        quality_flags=[],
    ) == "ocr_error"

    assert classify_error_bucket(
        field="seller_tax_id",
        gt_val="0312479363",
        pred_val="",
        raw_ocr_text="Don vi ban hang MST: 0312479363",
        quality_flags=[],
    ) == "kie_bio_error"

    assert classify_error_bucket(
        field="total_amount",
        gt_val=42590000,
        pred_val=38718182,
        raw_ocr_text="Tien hang 38.718.182 Tong cong 42.590.000",
        quality_flags=[],
        has_numeric_conflict=True,
    ) == "parser_or_table_error"


def test_extract_gt_and_reject_synthetic_in_sealed_test():
    vat_rec = {
        "id": "v1",
        "layout_cohort": LAYOUT_VAT_B2B,
        "gt_parse": {"sohoadon": "00161142", "MST": "0312479363", "TongTienAVAT": 42590000},
    }
    gt_v = extract_gt_canonical_fields(vat_rec)
    assert gt_v["invoice_number"] == "00161142"
    assert gt_v["seller_tax_id"] == "0312479363"
    assert gt_v["total_amount"] == 42590000

    ret_rec = {
        "id": "r1",
        "layout_cohort": LAYOUT_RETAIL,
        "gt_parse": {"SELLER": "MINIMART ANAN", "TIMESTAMP": "11/08/2020", "TOTAL_COST": "74,000"},
    }
    gt_r = extract_gt_canonical_fields(ret_rec)
    assert gt_r["seller_name"] == "MINIMART ANAN"
    assert gt_r["total_amount"] == "74,000"

    with pytest.raises(ValueError, match="synthetic"):
        validate_sealed_test_records([{"id": "bad", "is_synthetic": True}])


def test_r3_1_footer_multicolumn_and_r3_2_mst_provider_branch():
    from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner, OCRLine

    def _mk_line(text: str, y: float) -> OCRLine:
        ln = OCRLine(y_center=y)
        for i, w in enumerate(text.split()):
            ln.add_token({"text": w, "bbox": [50 + i * 60, int(y), 100 + i * 60, int(y + 16)], "conf": 0.99})
        return ln

    # R3.1: 3-column summary row must extract grand_total = 12,044,160 (NOT subtotal 11,152,000)
    footer3 = [_mk_line("Tổng cộng (Total): 11.152.000 892.160 12.044.160", 780)]
    res3 = HeuristicAnchorRefiner._extract_footer_summary(footer3)
    assert res3["subtotal"] == 11152000.0
    assert res3["vat_amount"] == 892160.0
    assert res3["total_amount"] == 12044160.0

    # R3.1: 2-column summary row must pick rightmost larger total (990,840)
    footer2 = [_mk_line("Tổng cộng: 916.000 990.840", 780)]
    res2 = HeuristicAnchorRefiner._extract_footer_summary(footer2)
    assert res2["total_amount"] == 990840.0

    # R3.1: post-loop arithmetic guard fixes subtotal==total_amount when VAT > 0
    footer_sep = [
        _mk_line("Cộng tiền hàng: 1.297.335", 700),
        _mk_line("Tiền thuế GTGT (8%): 103.787", 730),
        _mk_line("Tổng cộng tiền thanh toán: 1.297.335", 760),
    ]
    res_sep = HeuristicAnchorRefiner._extract_footer_summary(footer_sep)
    assert res_sep["total_amount"] == 1401122.0

    # R3.2: skip e-invoice provider footer MST and upgrade parent 10-digit MST to 13-digit branch MST
    header_lines = [
        _mk_line("Đơn vị cung cấp giải pháp hóa đơn điện tử VNPT MST: 0106809738", 100),
        _mk_line("Mã số thuế: 0311236382", 140),
        _mk_line("MST chi nhánh: 0311236382-001", 160),
        _mk_line("Mã số thuế người mua: 0401074707", 360),
    ]
    seller_mst, buyer_mst = HeuristicAnchorRefiner._extract_tax_codes_spatially(header_lines, buyer_y=300)
    assert seller_mst is not None and seller_mst["code"] == "0311236382001"
    assert buyer_mst is not None and buyer_mst["code"] == "0401074707"

    # R2.1: missing OCR text must return unknown_missing_ocr (never falsely blame ocr_error)
    assert classify_error_bucket(
        field="total_amount",
        gt_val=12044160,
        pred_val=11152000,
        raw_ocr_text="",
        quality_flags=[],
    ) == "unknown_missing_ocr"
