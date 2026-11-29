# -*- coding: utf-8 -*-
"""
Nationwide Vietnamese Invoice Layout Test Matrix (10 Representative Layouts).
Validates Dynamic Structural Zoning, ColumnTableExtractor, HeuristicAnchorRefiner,
Digital PDF Fast-Path, and Multi-page Continuation across all major VN providers.
"""
import pytest
from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner
from src.rules.column_table_extractor import ColumnTableExtractor
from src.pipeline.pdf_fastpath import extract_digital_pdf_pages


def _make_line(y: int, parts):
    """Helper: builds (tokens, bboxes) for a single horizontal line from [(x1, x2, text), ...]."""
    toks, boxes = [], []
    for x1, x2, text in parts:
        toks.append(text)
        boxes.append([x1, y, x2, y + 14])
    return toks, boxes


def _merge_lines(lines_spec):
    all_t, all_b = [], []
    for y, parts in lines_spec:
        t, b = _make_line(y, parts)
        all_t.extend(t)
        all_b.extend(b)
    return all_t, all_b


def test_layout_01_misa_meinvoice_gtgt():
    """Layout 1: Standard MISA meInvoice GTGT (10% VAT)."""
    t, b = _merge_lines([
        (60,  [(350, 650, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG"), (750, 920, "Ký hiệu: 1C24TAA")]),
        (80,  [(380, 600, "Ngày 15 tháng 10 năm 2024"), (750, 900, "Số: 0001284")]),
        (120, [(60, 220, "Đơn vị bán hàng:"), (230, 680, "CÔNG TY CỔ PHẦN MISA")]),
        (140, [(60, 160, "Mã số thuế:"), (230, 380, "0101243150")]),
        (180, [(60, 200, "Tên đơn vị:"), (230, 620, "CÔNG TY TNHH ABC VIỆT NAM")]),
        (200, [(60, 160, "Mã số thuế:"), (230, 380, "0312345678")]),
        (260, [(60, 95, "STT"), (150, 420, "Tên hàng hóa, dịch vụ"), (500, 550, "ĐVT"), (600, 660, "Số lượng"), (700, 790, "Đơn giá"), (850, 950, "Thành tiền")]),
        (285, [(65, 85, "1"), (150, 440, "Phần mềm kế toán MISA SME"), (505, 545, "Gói"), (620, 640, "1"), (710, 785, "2.950.000"), (860, 945, "2.950.000")]),
        (340, [(550, 750, "Cộng tiền hàng:"), (860, 945, "2.950.000")]),
        (360, [(100, 320, "Thuế suất GTGT: 10%"), (550, 750, "Tiền thuế GTGT:"), (860, 945, "295.000")]),
        (380, [(550, 780, "Tổng cộng tiền thanh toán:"), (860, 945, "3.245.000")]),
    ])
    h = HeuristicAnchorRefiner.refine_all(t, b)
    items = ColumnTableExtractor.extract_items(t, b, y_table_top=h["y_table_top"], y_table_bottom=h["y_table_bottom"])
    assert h["seller_name"] == "CÔNG TY CỔ PHẦN MISA"
    assert h["seller_tax_id"] == "0101243150"
    assert h["invoice_number"] == "1284"
    assert h["invoice_symbol"] == "1C24TAA"
    assert h["invoice_date"] == "15/10/2024"
    assert h["subtotal"] == 2950000.0
    assert h["vat_amount"] == 295000.0
    assert h["total_amount"] == 3245000.0
    assert len(items) == 1
    assert items[0]["total"]["value"] == 2950000.0


def test_layout_02_viettel_sinvoice_anchorless_banner():
    """Layout 2: Viettel S-Invoice with anchorless seller banner at top & tall header."""
    t, b = _merge_lines([
        (45,  [(80, 560, "TẬP ĐOÀN CÔNG NGHIỆP - VIỄN THÔNG QUÂN ĐỘI"), (720, 910, "Ký hiệu: 1K25TVT")]),
        (65,  [(80, 260, "MST: 0100109106"), (720, 900, "Số: 0089412")]),
        (110, [(320, 680, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG"), (720, 900, "20/02/2025")]),
        (290, [(60, 180, "Người mua:"), (200, 520, "CÔNG TY TNHH HÒA BÌNH")]),
        (310, [(60, 140, "MST:"), (200, 350, "0105556667")]),
        (370, [(60, 95, "STT"), (150, 420, "Tên hàng hóa"), (520, 570, "ĐVT"), (620, 660, "SL"), (710, 790, "Đơn giá"), (850, 950, "Thành tiền")]),
        (400, [(65, 85, "1"), (150, 410, "Cước dịch vụ chữ ký số CA"), (525, 565, "Tháng"), (630, 650, "12"), (720, 785, "150.000"), (860, 945, "1.800.000")]),
        (450, [(550, 780, "Tổng cộng tiền thanh toán:"), (860, 945, "1.980.000")]),
    ])
    h = HeuristicAnchorRefiner.refine_all(t, b)
    items = ColumnTableExtractor.extract_items(t, b, y_table_top=h["y_table_top"], y_table_bottom=h["y_table_bottom"])
    assert "VIỄN THÔNG QUÂN ĐỘI" in h["seller_name"]
    assert h["seller_tax_id"] == "0100109106"
    assert h["buyer_tax_id"] == "0105556667"
    assert h["invoice_number"] == "89412"
    assert h["invoice_date"] == "20/02/2025"
    assert len(items) == 1
    assert items[0]["quantity"]["value"] == 12.0


def test_layout_03_vnpt_extra_columns_discount_vat():
    """Layout 3: VNPT Invoice with extra Mã hàng, Chiết khấu, Thuế suất 8% columns."""
    t, b = _merge_lines([
        (80,  [(60, 550, "Đơn vị bán: CÔNG TY VNPT HÀ NỘI"), (720, 900, "Số: 45120")]),
        (100, [(60, 240, "MST: 0100684378-001"), (350, 580, "Ngày 08/04/2025")]),
        (200, [(50, 80, "STT"), (100, 170, "Mã hàng"), (200, 420, "Tên hàng hóa"), (460, 500, "ĐVT"), (530, 570, "SL"), (600, 680, "Đơn giá"), (700, 770, "Chiết khấu"), (790, 840, "TS"), (860, 950, "Thành tiền")]),
        (230, [(55, 75, "1"), (105, 165, "SP01"), (200, 410, "Thiết bị Router WiFi 6"), (465, 495, "Cái"), (540, 560, "2"), (605, 675, "1.000.000"), (710, 760, "100.000"), (800, 830, "8%"), (865, 945, "1.900.000")]),
        (290, [(550, 780, "Tổng cộng tiền thanh toán:"), (865, 945, "2.052.000")]),
    ])
    h = HeuristicAnchorRefiner.refine_all(t, b)
    items = ColumnTableExtractor.extract_items(t, b, y_table_top=h["y_table_top"], y_table_bottom=h["y_table_bottom"])
    assert len(items) == 1
    assert items[0]["discount"]["value"] == 100000.0
    assert items[0]["vat_rate"]["value"] == "8%"
    assert items[0]["total"]["value"] == 1900000.0


def test_layout_04_fpt_bilingual_7_items():
    """Layout 4: FPT Telecom bilingual invoice + address 'Số 17' trap + 7 items."""
    t, b = _merge_lines([
        (67,  [(350, 620, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG"), (750, 922, "Số (No.): 3268188")]),
        (92,  [(336, 662, "Ngày (date) 05 tháng (month) 03 năm (year) 2026")]),
        (118, [(35, 240, "Đơn vị bán hàng (Issuer):"), (245, 683, "CÔNG TY CỔ PHẦN VIỄN THÔNG FPT - CHI NHÁNH HÀ NỘI")]),
        (142, [(37, 210, "Mã số thuế (Tax code):"), (220, 340, "0101248141-001")]),
        (165, [(37, 650, "Địa chỉ (Address): Tầng 2, Tòa nhà FPT, Số 17 Duy Tân, Cầu Giấy, Hà Nội")]),
        (187, [(37, 250, "Họ tên người mua hàng (Buyer name):"), (255, 389, "Hồ Thị Trang")]),
        (350, [(55, 85, "STT"), (140, 440, "Tên hàng hóa, dịch vụ"), (540, 580, "ĐVT"), (610, 660, "Số lượng"), (700, 790, "Đơn giá"), (850, 955, "Thành tiền")]),
        (378, [(65, 80, "1"), (140, 420, "Chả lụa Hương Miền Nam 500g"), (545, 575, "Gói"), (625, 645, "4"), (720, 780, "67.145"), (865, 950, "268.580")]),
        (401, [(65, 80, "2"), (140, 420, "Chocolate KitKat 4 thanh"), (545, 575, "Gói"), (625, 645, "1"), (720, 780, "21.787"), (865, 950, "21.787")]),
        (420, [(65, 80, "3"), (140, 420, "Bìa lá A4 Bantex"), (545, 575, "Cái"), (625, 645, "19"), (720, 780, "16.038"), (865, 950, "304.722")]),
        (441, [(65, 80, "4"), (140, 420, "Máy chiếu Epson EB-W52 4000 Ansi"), (545, 575, "Cái"), (625, 645, "9"), (700, 780, "13.833.793"), (845, 950, "124.504.137")]),
        (461, [(65, 80, "5"), (140, 420, "Đục lỗ 2 lỗ Deli"), (545, 575, "Cái"), (625, 645, "6"), (720, 780, "55.678"), (865, 950, "334.068")]),
        (484, [(65, 80, "6"), (140, 420, "Phong bì A4 Kraft 50 cái"), (545, 575, "Gói"), (625, 645, "14"), (720, 780, "42.496"), (865, 950, "594.944")]),
        (506, [(65, 80, "7"), (140, 420, "Dây mạng Cat6 (bấm sẵn) 1m"), (545, 575, "Sợi"), (625, 645, "1"), (720, 780, "29.041"), (865, 950, "29.041")]),
        (535, [(550, 780, "Cộng tiền hàng (Total amount):"), (865, 950, "4.390.757")]),
        (555, [(60, 300, "Thuế suất GTGT (VAT rate): 10%"), (550, 780, "Tiền thuế GTGT (VAT Amount):"), (865, 950, "367.021")]),
        (575, [(470, 780, "Tổng cộng tiền thanh toán (Total payment):"), (865, 950, "4.757.778")]),
    ])
    h = HeuristicAnchorRefiner.refine_all(t, b)
    items = ColumnTableExtractor.extract_items(t, b, y_table_top=h["y_table_top"], y_table_bottom=h["y_table_bottom"])
    assert h["invoice_number"] == "3268188"
    assert h["invoice_date"] == "05/03/2026"
    assert h["buyer_name"] == "Hồ Thị Trang"
    assert len(items) == 7
    assert items[1]["name"]["value"] == "Chocolate KitKat 4 thanh"
    assert items[2]["quantity"]["value"] == 19.0
    assert items[6]["name"]["value"] == "Dây mạng Cat6 (bấm sẵn) 1m"


def test_layout_05_bkav_multiline_description():
    """Layout 5: BKAV eHoadon with multiline wrapped item descriptions."""
    t, b = _merge_lines([
        (80,  [(60, 500, "Đơn vị bán: CÔNG TY CP BKAV"), (720, 900, "Số: 99123")]),
        (100, [(60, 240, "MST: 0101360697"), (350, 580, "Ngày 11/01/2025")]),
        (200, [(60, 95, "STT"), (150, 450, "Tên hàng hóa, dịch vụ"), (520, 570, "ĐVT"), (620, 660, "SL"), (710, 790, "Đơn giá"), (850, 950, "Thành tiền")]),
        (225, [(65, 85, "1"), (150, 440, "Dịch vụ lưu trữ đám mây"), (525, 565, "Gói"), (630, 650, "1"), (720, 785, "5.000.000"), (860, 945, "5.000.000")]),
        (245, [(150, 440, "gói Enterprise mở rộng 12 tháng")]),
        (300, [(550, 780, "Tổng cộng tiền thanh toán:"), (860, 945, "5.500.000")]),
    ])
    h = HeuristicAnchorRefiner.refine_all(t, b)
    items = ColumnTableExtractor.extract_items(t, b, y_table_top=h["y_table_top"], y_table_bottom=h["y_table_bottom"])
    assert len(items) == 1
    assert "Dịch vụ lưu trữ đám mây gói Enterprise mở rộng 12 tháng" == items[0]["name"]["value"]
    assert items[0]["bbox"][3] >= 255


def test_layout_06_sales_invoice_no_vat():
    """Layout 6: Hóa đơn bán hàng (02GTTT - no VAT columns)."""
    t, b = _merge_lines([
        (80,  [(320, 650, "HÓA ĐƠN BÁN HÀNG"), (740, 910, "Số: 316454")]),
        (100, [(350, 620, "Ngày 20 tháng 09 năm 2022")]),
        (140, [(60, 220, "Đơn vị bán:"), (240, 750, "CÔNG TY TNHH LOGISTICS CẢNG VINA")]),
        (160, [(60, 140, "MST:"), (240, 400, "0701000735943")]),
        (280, [(60, 95, "STT"), (150, 450, "Tên hàng hóa, dịch vụ"), (520, 570, "ĐVT"), (620, 660, "SL"), (710, 790, "Đơn giá"), (850, 950, "Thành tiền")]),
        (310, [(65, 85, "1"), (150, 420, "Sơn nội thất Dulux 5L"), (525, 565, "Thùng"), (630, 650, "1"), (720, 785, "512.274"), (860, 945, "512.274")]),
        (360, [(550, 780, "Tổng cộng tiền thanh toán:"), (860, 945, "512.274")]),
    ])
    h = HeuristicAnchorRefiner.refine_all(t, b)
    items = ColumnTableExtractor.extract_items(t, b, y_table_top=h["y_table_top"], y_table_bottom=h["y_table_bottom"])
    assert h["seller_tax_id"] == "0701000735943"
    assert h["vat_amount"] is None
    assert len(items) == 1
    assert items[0]["total"]["value"] == 512274.0


def test_layout_07_multi_vat_rates():
    """Layout 7: Invoice with mixed VAT rates (0%, 5%, 8%, 10%) per row."""
    t, b = _merge_lines([
        (80,  [(60, 520, "Đơn vị bán: CÔNG TY TNHH THƯƠNG MẠI NAM VIỆT"), (720, 900, "Số: 7781")]),
        (100, [(60, 240, "MST: 0309988776"), (350, 580, "Ngày 01/05/2025")]),
        (200, [(50, 80, "STT"), (140, 420, "Tên hàng hóa"), (480, 520, "ĐVT"), (550, 590, "SL"), (620, 700, "Đơn giá"), (730, 780, "Thuế suất"), (850, 950, "Thành tiền")]),
        (230, [(55, 75, "1"), (140, 410, "Sách giáo khoa"), (485, 515, "Bộ"), (560, 580, "10"), (630, 695, "100.000"), (740, 770, "0%"), (860, 945, "1.000.000")]),
        (255, [(55, 75, "2"), (140, 410, "Thiết bị y tế"), (485, 515, "Cái"), (560, 580, "1"), (630, 695, "2.000.000"), (740, 770, "5%"), (860, 945, "2.000.000")]),
        (280, [(55, 75, "3"), (140, 410, "Văn phòng phẩm"), (485, 515, "Lô"), (560, 580, "1"), (630, 695, "500.000"), (740, 770, "8%"), (860, 945, "500.000")]),
        (330, [(550, 780, "Tổng cộng tiền thanh toán:"), (860, 945, "3.640.000")]),
    ])
    h = HeuristicAnchorRefiner.refine_all(t, b)
    items = ColumnTableExtractor.extract_items(t, b, y_table_top=h["y_table_top"], y_table_bottom=h["y_table_bottom"])
    assert len(items) == 3
    assert [it["vat_rate"]["value"] for it in items] == ["0%", "5%", "8%"]


def test_layout_08_pos_thermal_receipt_no_stt():
    """Layout 8: POS / Máy tính tiền receipt without STT column and buyer='Khách lẻ'."""
    t, b = _merge_lines([
        (50,  [(120, 880, "SIÊU THỊ BÁCH HÓA XANH - CHI NHÁNH Q1")]),
        (70,  [(180, 500, "MST: 0310471746")]),
        (90,  [(150, 450, "Ngày: 25/11/2026"), (520, 850, "Số: 551029")]),
        (120, [(100, 320, "Khách hàng:"), (340, 650, "Khách lẻ không lấy hóa đơn")]),
        (200, [(60, 450, "Tên hàng hóa"), (500, 580, "SL"), (620, 740, "Đơn giá"), (800, 950, "Thành tiền")]),
        (230, [(60, 420, "Sữa tươi Vinamilk 1L"), (520, 560, "2"), (640, 720, "35.000"), (830, 940, "70.000")]),
        (280, [(300, 680, "Tổng thanh toán:"), (830, 940, "70.000")]),
    ])
    h = HeuristicAnchorRefiner.refine_all(t, b)
    items = ColumnTableExtractor.extract_items(t, b, y_table_top=h["y_table_top"], y_table_bottom=h["y_table_bottom"])
    assert "BÁCH HÓA XANH" in h["seller_name"]
    assert "Khách lẻ" in h["buyer_name"]
    assert h["invoice_number"] == "551029"
    assert len(items) == 1
    assert items[0]["total"]["value"] == 70000.0


def test_layout_09_multipage_continuation():
    """Layout 9: Multi-page invoice continuation (page 1 items + page 2 items + page 2 footer)."""
    p1_t, p1_b = _merge_lines([
        (80,  [(60, 500, "Đơn vị bán: CÔNG TY CP THÉP HÒA PHÁT"), (720, 900, "Số: 100255")]),
        (100, [(60, 240, "MST: 0900189284"), (350, 580, "Ngày 10/03/2025")]),
        (220, [(60, 95, "STT"), (150, 450, "Tên hàng hóa"), (520, 570, "ĐVT"), (620, 660, "SL"), (710, 790, "Đơn giá"), (850, 950, "Thành tiền")]),
        (250, [(65, 85, "1"), (150, 420, "Thép cuộn phi 6"), (525, 565, "Tấn"), (630, 650, "10"), (720, 785, "15.000.000"), (860, 945, "150.000.000")]),
    ])
    p2_t, p2_b = _merge_lines([
        (100, [(60, 95, "STT"), (150, 450, "Tên hàng hóa"), (520, 570, "ĐVT"), (620, 660, "SL"), (710, 790, "Đơn giá"), (850, 950, "Thành tiền")]),
        (130, [(65, 85, "2"), (150, 420, "Thép cây D12"), (525, 565, "Tấn"), (630, 650, "5"), (720, 785, "16.000.000"), (860, 945, "80.000.000")]),
        (200, [(550, 780, "Tổng cộng tiền thanh toán:"), (860, 945, "253.000.000")]),
    ])
    h1 = HeuristicAnchorRefiner.refine_all(p1_t, p1_b)
    items1 = ColumnTableExtractor.extract_items(p1_t, p1_b, y_table_top=h1["y_table_top"], y_table_bottom=h1["y_table_bottom"])
    h2 = HeuristicAnchorRefiner.refine_all(p2_t, p2_b)
    items2 = ColumnTableExtractor.extract_items(p2_t, p2_b, y_table_top=h2["y_table_top"], y_table_bottom=h2["y_table_bottom"])
    combined_items = items1 + items2
    assert len(combined_items) == 2
    assert h2["total_amount"] == 253000000.0


def test_layout_10_digital_pdf_pymupdf_fastpath():
    """Layout 10: Native Digital PDF extracts exact Unicode words & normalized bboxes without OCR."""
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 80), "HOA DON GIA TRI GIA TANG", fontsize=14)
    page.insert_text((420, 80), "So: 0012345", fontsize=11)
    page.insert_text((50, 130), "Don vi ban: CONG TY TNHH CONG NGHE VIET", fontsize=11)
    page.insert_text((50, 150), "MST: 0108889991", fontsize=11)
    page.insert_text((50, 220), "STT  Ten hang hoa  DVT  SL  Don gia  Thanh tien", fontsize=10)
    page.insert_text((50, 245), "1    Dich vu cloud  Goi  1   1.000.000  1.000.000", fontsize=10)
    page.insert_text((350, 320), "Tong cong tien thanh toan: 1.100.000", fontsize=11)
    pdf_bytes = doc.tobytes()
    doc.close()

    pages = extract_digital_pdf_pages(pdf_bytes)
    assert len(pages) == 1
    words, bboxes = pages[0]
    assert "0108889991" in words
    assert len(words) == len(bboxes)
    for box in bboxes:
        assert 0 <= box[0] < box[2] <= 1000
        assert 0 <= box[1] < box[3] <= 1000


def test_scanned_multipage_pdf_through_run_full_pipeline(monkeypatch):
    """Verifies scanned multi-page PDF path in run_full_pipeline (pages[0] + pages[1:] OCR & merge)."""
    import numpy as np
    import inference.web_app.app as web_app

    # Create 2-page scanned PDF bytes
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.new_page(width=595, height=842)
    pdf_bytes = doc.tobytes()
    doc.close()

    p1_t, p1_b = _merge_lines([
        (80,  [(60, 500, "Đơn vị bán: CÔNG TY CP THÉP HÒA PHÁT"), (720, 900, "Số: 100255")]),
        (100, [(60, 240, "MST: 0900189284"), (350, 580, "Ngày 10/03/2025")]),
        (220, [(60, 95, "STT"), (150, 450, "Tên hàng hóa"), (520, 570, "ĐVT"), (620, 660, "SL"), (710, 790, "Đơn giá"), (850, 950, "Thành tiền")]),
        (250, [(65, 85, "1"), (150, 420, "Thép cuộn phi 6"), (525, 565, "Tấn"), (630, 650, "10"), (720, 785, "15.000.000"), (860, 945, "150.000.000")]),
    ])
    p2_t, p2_b = _merge_lines([
        (100, [(60, 95, "STT"), (150, 450, "Tên hàng hóa"), (520, 570, "ĐVT"), (620, 660, "SL"), (710, 790, "Đơn giá"), (850, 950, "Thành tiền")]),
        (130, [(65, 85, "2"), (150, 420, "Thép cây D12"), (525, 565, "Tấn"), (630, 650, "5"), (720, 785, "16.000.000"), (860, 945, "80.000.000")]),
        (200, [(550, 780, "Tổng cộng tiền thanh toán:"), (860, 945, "230.000.000")]),
    ])

    blank = np.ones((842, 595, 3), dtype=np.uint8) * 255
    monkeypatch.setattr(web_app, "stage1_preprocess", lambda *a, **kw: ([(blank, 595, 842), (blank, 595, 842)], None))
    call_idx = {"n": 0}

    def fake_stage2_ocr(mm, img, w, h, temp_dir, stem, log):
        idx = call_idx["n"]
        call_idx["n"] += 1
        if idx == 0:
            return {"lines": []}, p1_t, p1_b
        return {"lines": []}, p2_t, p2_b

    monkeypatch.setattr(web_app, "stage2_ocr", fake_stage2_ocr)
    monkeypatch.setattr(
        web_app,
        "stage3_inference",
        lambda mm, img, w, b, log: (["O"] * len(w), [0.9] * len(w), ["O"] * len(w), [0.9] * len(w), ["O"] * len(w), [0.9] * len(w), []),
    )

    res = web_app.run_full_pipeline(pdf_bytes, "scanned_2pages.pdf", web_app.logger, None)
    flat = web_app._flatten_result(res, "scanned_2pages.pdf")
    assert len(res.get("items", [])) == 2
    assert len(res.get("entities_bbox", {}).get("items", [])) == 2
    assert flat["total_amount"] == 230000000.0
    assert res["entities_bbox"].get("total_amount") is not None


def test_extraction_api_enforces_workspace_tenant_isolation(monkeypatch):
    """Verifies GET /extraction filters by workspace_id in SQL so cross-workspace doc_id returns 404."""
    import inference.web_app.app as web_app
    from src.database import get_db_cursor
    from src.services.workspace_service import WorkspaceService
    import uuid

    monkeypatch.setitem(web_app.app.config, "TESTING", True)
    user = "usr_admin_default"
    first = WorkspaceService.create_workspace("Test extraction A", user)["id"]
    second = WorkspaceService.create_workspace("Test extraction B", user)["id"]
    doc = f"doc_{uuid.uuid4().hex[:10]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, status)
            VALUES (?, ?, 'synthetic.pdf', 'synthetic.pdf', 1, 'application/pdf', ?, 'extracted')
        """, (doc, second, doc))
        cur.execute("INSERT INTO extractions (id, document_id) VALUES (?, ?)", (f"ext_{doc}", doc))
    client = web_app.app.test_client()
    headers = {"X-User-Id": user}
    assert client.get(f"/api/v1/workspaces/{second}/documents/{doc}/extraction", headers=headers).status_code == 200
    resp = client.get(
        f"/api/v1/workspaces/{first}/documents/{doc}/extraction",
        headers=headers,
    )
    assert resp.status_code in (403, 404)
