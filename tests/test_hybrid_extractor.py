# -*- coding: utf-8 -*-
"""
Tests for Hybrid Extractor & Heuristic Anchor Refiner
Verifies:
1. Deterministic statutory tax code (MST 10 & 13 digits) anchoring and bbox extraction.
2. Clean corporate name extraction without invoice title noise (SALESINVOICE, HÓA ĐƠN BÁN HÀNG).
3. Vietnamese invoice date ('Ngày DD tháng MM năm YYYY') and invoice number anchoring.
4. Hybrid conflict resolution in FieldExtractor: Statutory rules take precedence over AI noise.
5. Strict coordinate bounding box normalization in [0, 1000] scale.
"""
import pytest
from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner, OCRLine
from src.rules.field_extractor import FieldExtractor


def test_ocr_line_assembly():
    tokens = [
        "Đơn", "vị", "Bán", ":", "CÔNG", "TY", "TNHH", "LOGISTICS", "VINA",
        "MST", ":", "0701000735943",
    ]
    bboxes = [
        [194, 281, 230, 292], [236, 281, 254, 293], [260, 281, 290, 292], [296, 281, 301, 292],
        [308, 281, 357, 293], [363, 281, 396, 293], [403, 281, 442, 293], [448, 281, 532, 293], [538, 281, 574, 293],
        [194, 299, 230, 310], [236, 299, 241, 310], [247, 299, 360, 310],
    ]
    confs = [0.99] * len(tokens)

    lines = HeuristicAnchorRefiner.assemble_lines(tokens, bboxes, confs)
    assert len(lines) == 2
    assert "LOGISTICS VINA" in lines[0].text
    assert "0701000735943" in lines[1].text


def test_heuristic_refine_all_statutory_fields():
    tokens = [
        "HÓA", "ĐƠN", "BÁN", "HÀNG", "SALESINVOICE",
        "Số", "hóa", "đơn:", "316454",
        "Ngày", "20", "tháng", "09", "năm", "2022",
        "Đơn", "vị", "Bán", "(Seller)", ":", "CÔNG", "TY", "TNHH", "DỊCH", "VỤ", "LOGISTICS", "VÀ", "KHAI", "THÁC", "CẢNG", "VINA",
        "MST", ":", "0701000735943",
        "Người", "mua", ":", "CÔNG", "TY", "TNHH", "NÔNG", "SẢN", "HÙNG", "CƯỜNG",
        "Tổng", "tiền", "thanh", "toán:", "45.999.940",
    ]
    bboxes = [
        [300, 180, 700, 210], [300, 180, 700, 210], [300, 180, 700, 210], [300, 180, 700, 210], [300, 180, 700, 210],
        [650, 215, 680, 225], [685, 215, 720, 225], [725, 215, 760, 225], [765, 215, 820, 225],
        [400, 230, 440, 242], [445, 230, 460, 242], [465, 230, 500, 242], [505, 230, 525, 242], [530, 230, 560, 242], [565, 230, 600, 242],
        [194, 281, 230, 292], [236, 281, 254, 293], [260, 281, 290, 292], [296, 281, 350, 292], [355, 281, 360, 292],
        [365, 281, 410, 293], [415, 281, 450, 293], [455, 281, 500, 293], [505, 281, 540, 293], [545, 281, 580, 293],
        [585, 281, 660, 293], [665, 281, 685, 293], [690, 281, 725, 293], [730, 281, 765, 293], [770, 281, 805, 293], [810, 281, 850, 293],
        [194, 299, 230, 310], [236, 299, 241, 310], [247, 299, 360, 310],
        [194, 340, 240, 355], [245, 340, 280, 355], [285, 340, 290, 355],
        [300, 340, 350, 355], [355, 340, 390, 355], [395, 340, 440, 355], [445, 340, 490, 355], [495, 340, 530, 355], [535, 340, 600, 355], [605, 340, 660, 355],
        [200, 700, 250, 715], [255, 700, 290, 715], [295, 700, 340, 715], [345, 700, 420, 715], [430, 700, 520, 715],
    ]
    confs = [0.98] * len(tokens)

    res = HeuristicAnchorRefiner.refine_all(tokens, bboxes, confs)

    # Assert Seller info
    assert res["seller_name"] == "CÔNG TY TNHH DỊCH VỤ LOGISTICS VÀ KHAI THÁC CẢNG VINA"
    assert res["seller_name_bbox"] is not None
    assert res["seller_name_bbox"][0] <= res["seller_name_bbox"][2]

    # Assert Tax ID
    assert res["seller_tax_id"] == "0701000735943"
    assert res["seller_tax_id_bbox"] == [247, 299, 360, 310]

    # Assert Invoice Number & Date
    assert res["invoice_number"] == "316454"
    assert res["invoice_date"] == "20/09/2022"

    # Assert Buyer
    assert "HÙNG CƯỜNG" in res["buyer_name"]

    # Assert Total
    assert res["total_amount"] == 45999940.0


def test_field_extractor_hybrid_conflict_resolution():
    """Verify FieldExtractor overrides AI noise (SALESINVOICE TỔNG~CỘNG) with statutory anchors."""
    extractor = FieldExtractor()

    # Simulated AI model prediction that mistakenly labeled title as B-SELLER_NAME
    tokens = [
        "SALESINVOICE", "TỔNG", "CỘNG",
        "Đơn", "vị", "Bán:", "CÔNG", "TY", "TNHH", "LOGISTICS", "VINA",
        "MST:", "0701000735943",
    ]
    bboxes = [
        [300, 180, 500, 195], [505, 180, 550, 195], [555, 180, 600, 195],
        [194, 281, 230, 292], [236, 281, 254, 293], [260, 281, 290, 292],
        [300, 281, 350, 293], [355, 281, 390, 293], [395, 281, 440, 293], [445, 281, 520, 293], [525, 281, 570, 293],
        [194, 299, 240, 310], [245, 299, 360, 310],
    ]
    predicted_labels = [
        "B-SELLER_NAME", "I-SELLER_NAME", "I-SELLER_NAME",
        "O", "O", "O", "O", "O", "O", "O", "O",
        "O", "O", # Model missed MST as 'O'
    ]
    confidence = [0.65] * len(tokens)

    ner_output = {
        "tokens": tokens,
        "bboxes": bboxes,
        "predicted_labels": predicted_labels,
        "confidence": confidence,
    }

    result = extractor.extract_all(ner_output)

    # 1. AI noise should have been rejected & replaced by heuristic seller
    assert "SALESINVOICE" not in result["seller"]["name"]
    assert "LOGISTICS VINA" in result["seller"]["name"]
    assert result["seller"]["name_bbox"] is not None

    # 2. Missed tax code should have been anchored
    assert result["seller"]["tax_code"] == "0701000735943"
    assert result["seller"]["tax_code_bbox"] == [245, 299, 360, 310]

    # 3. entities_bbox structure must be present with normalized coordinates
    assert "entities_bbox" in result
    eb = result["entities_bbox"]
    assert eb["vendor_name"] is not None
    assert eb["vendor_tax_id"] == [245, 299, 360, 310]
    for box in [eb["vendor_name"], eb["vendor_tax_id"]]:
        assert 0 <= box[0] <= 1000
        assert 0 <= box[1] <= 1000
        assert box[2] >= box[0]
        assert box[3] >= box[1]


def test_bilingual_fpt_invoice_and_address_exclusion():
    """
    Verifies bilingual VN-EN anchors ('Ngày (date)...', 'Số (No.)...', 'Issuer'),
    hyphenated 13-digit MST, and strict exclusion of 'Số 17' in address lines.
    """
    tokens = [
        "HÓA", "ĐƠN", "GIÁ", "TRỊ", "GIA", "TĂNG", "(VAT", "INVOICE)",
        "Số", "(No.):", "1268109",
        "Ngày", "(date)", "05", "tháng", "(month)", "03", "năm", "(year)", "2026",
        "Đơn", "vị", "bán", "hàng", "(Issuer)", ":", "CÔNG", "TY", "CỔ", "PHẦN", "VIỄN", "THÔNG", "FPT", "-", "CHI", "NHÁNH", "HÀ", "NỘI",
        "Mã", "số", "thuế", "(Tax", "code)", ":", "0101248141-001",
        "Địa", "chỉ", "(Address)", ":", "Tầng", "2,", "Tòa", "nhà", "FPT,", "Số", "17", "Duy", "Tân,", "Cầu", "Giấy,", "Hà", "Nội",
        "Tổng", "cộng", "tiền", "thanh", "toán", "(Total", "payment):", "4.757.778",
    ]
    bboxes = [
        # Title y=90
        [300, 80, 350, 100], [355, 80, 400, 100], [405, 80, 440, 100], [445, 80, 480, 100], [485, 80, 520, 100], [525, 80, 580, 100], [400, 105, 450, 120], [455, 105, 530, 120],
        # Invoice number y=130
        [700, 125, 730, 140], [735, 125, 790, 140], [800, 125, 880, 140],
        # Date y=160
        [300, 155, 340, 170], [345, 155, 390, 170], [395, 155, 415, 170], [420, 155, 460, 170], [465, 155, 520, 170], [525, 155, 545, 170], [550, 155, 585, 170], [590, 155, 635, 170], [640, 155, 680, 170],
        # Seller y=220
        [80, 215, 110, 230], [115, 215, 130, 230], [135, 215, 160, 230], [165, 215, 200, 230], [205, 215, 260, 230], [265, 215, 270, 230],
        [280, 215, 320, 230], [325, 215, 350, 230], [355, 215, 380, 230], [385, 215, 430, 230], [435, 215, 475, 230], [480, 215, 530, 230], [535, 215, 570, 230], [575, 215, 585, 230], [590, 215, 620, 230], [625, 215, 680, 230], [685, 215, 710, 230], [715, 215, 750, 230],
        # Tax ID y=245
        [80, 240, 105, 255], [110, 240, 130, 255], [135, 240, 170, 255], [175, 240, 205, 255], [210, 240, 250, 255], [255, 240, 260, 255], [270, 240, 410, 255],
        # Address y=270 (contains 'Số 17')
        [80, 265, 110, 280], [115, 265, 140, 280], [145, 265, 210, 280], [215, 265, 220, 280], [230, 265, 270, 280], [275, 265, 290, 280], [295, 265, 325, 280], [330, 265, 360, 280], [365, 265, 400, 280], [405, 265, 430, 280], [435, 265, 455, 280], [460, 265, 490, 280], [495, 265, 530, 280], [535, 265, 565, 280], [570, 265, 610, 280], [615, 265, 640, 280], [645, 265, 680, 280],
        # Total y=650
        [500, 645, 540, 660], [545, 645, 580, 660], [585, 645, 620, 660], [625, 645, 670, 660], [675, 645, 720, 660], [725, 645, 770, 660], [775, 645, 845, 660], [855, 645, 940, 660],
    ]
    confs = [0.99] * len(tokens)

    res = HeuristicAnchorRefiner.refine_all(tokens, bboxes, confs)
    assert res["seller_name"] == "CÔNG TY CỔ PHẦN VIỄN THÔNG FPT - CHI NHÁNH HÀ NỘI"
    assert res["seller_tax_id"] == "0101248141001"
    assert res["invoice_date"] == "05/03/2026"
    assert res["invoice_number"] == "1268109"  # Must NOT be '17' from Address!
    assert res["total_amount"] == 4757778.0
