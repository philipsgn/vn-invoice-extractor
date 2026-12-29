# -*- coding: utf-8 -*-
"""
Phase 4A Regression Tests (expanded after Codex Round 1 audit):
- HeuristicAnchorRefiner: 'HẠ TẦNG' legal names vs 'Tòa nhà Công ty ABC, Quận 1'
  address; footer 'Thuế GTGT (10%)' vs 'Thuế GTGT: 10.00%' (no false amount=10)
- ColumnTableExtractor: decimals (1,5 / 1.5 / 0.500), negatives, '10 %', no
  concatenation, normalized value comparison for numeric_conflict
- app._select_best_table_items: signed/zero subtotals & financial integrity
- app._merge_fragmented_items: preserves discounted totals, signed adjustments,
  and missing 'total' keys without KeyError
- app._normalize_vat_rate: preserves mixed VAT strings through Stage 5
- InvoiceSchema: preserves KCT/0%/mixed VAT, keeps header VAT when line_tax missing,
  preserves decimal quantities & numeric_conflict metadata
- MISAExporter: public export_misa_sme_2024() produces valid XLSX (PK\\x03\\x04) with
  'KCT' text cell, handles summary-only KCT, 1% rate, explicit 0.0, OCR 'total' alias
- scripts/eval_real_invoice_holdout.py: full provenance, OCR-only gating, path
  traversal guard, disk SHA-256 check, timeout rejection, Vietnamese money parsing,
  and KCT vs numeric 0.0 conflation detection
"""
from __future__ import annotations

import hashlib
import io
import sys
from pathlib import Path

import openpyxl
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

import app as web_app  # noqa: E402
from scripts.eval_real_invoice_holdout import evaluate_holdout_manifest  # noqa: E402
from src.invoice_schema import InvoiceSchema  # noqa: E402
from src.rules.column_table_extractor import ColumnTableExtractor  # noqa: E402
from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner  # noqa: E402
from src.services.misa_exporter import MISAExporter  # noqa: E402


# ── 1. HeuristicAnchorRefiner ────────────────────────────────────────────────

def test_ha_tang_company_name_preserved_and_building_address_rejected():
    words = [
        "CÔNG", "TY", "TNHH", "DỊCH", "VỤ", "HẠ", "TẦNG", "SỐ", "MIỀN", "NAM",
        "Địa", "chỉ:", "Tầng", "5,", "Tòa", "nhà", "Bitexco,", "Quận", "1",
        "MST:", "0316666666",
        "Người", "mua", "hàng:", "CÔNG", "TY", "CP", "KHÁCH", "HÀNG",
        "STT", "Tên", "hàng", "ĐVT", "SL", "Đơn", "giá", "Thành", "tiền",
    ]
    bboxes = []
    x = 50
    for _ in words[:10]:
        bboxes.append([x, 40, x + 45, 65]); x += 50
    x = 50
    for _ in words[10:19]:
        bboxes.append([x, 80, x + 45, 105]); x += 50
    bboxes.extend([[50, 120, 100, 145], [110, 120, 260, 145]])
    x = 50
    for _ in words[21:28]:
        bboxes.append([x, 180, x + 45, 205]); x += 50
    x = 50
    for _ in words[28:]:
        bboxes.append([x, 260, x + 45, 285]); x += 50

    res = HeuristicAnchorRefiner.refine_all(words, bboxes)
    assert "HẠ TẦNG" in (res.get("seller_name") or "").upper()
    assert res.get("seller_tax_id") == "0316666666"

    # P2-01: address line containing company keyword MUST be rejected as seller
    addr_words = ["Tòa", "nhà", "Công", "ty", "ABC,", "Quận", "1", "STT", "Tên", "hàng", "Thành", "tiền"]
    addr_bboxes = []
    x = 50
    for _ in addr_words[:7]:
        addr_bboxes.append([x, 40, x + 60, 65]); x += 65
    x = 50
    for _ in addr_words[7:]:
        addr_bboxes.append([x, 220, x + 60, 245]); x += 65
    res_addr = HeuristicAnchorRefiner.refine_all(addr_words, addr_bboxes)
    assert not res_addr.get("seller_name")


def test_footer_short_vat_label_and_decimal_percentage_guard():
    words = [
        "STT", "Tên", "hàng", "ĐVT", "SL", "Đơn", "giá", "Thành", "tiền",
        "Cộng", "tiền", "hàng:", "16.363.636",
        "Thuế", "GTGT", "(10%):", "1.636.364", "VND",
        "Tổng", "cộng", "tiền", "thanh", "toán:", "18.000.000", "VND",
    ]
    bboxes = []
    x = 50
    for _ in words[:9]:
        bboxes.append([x, 200, x + 45, 225]); x += 50
    x = 50
    for _ in words[9:13]:
        bboxes.append([x, 500, x + 80, 525]); x += 90
    x = 50
    for _ in words[13:18]:
        bboxes.append([x, 540, x + 80, 565]); x += 90
    x = 50
    for _ in words[18:]:
        bboxes.append([x, 580, x + 80, 605]); x += 90

    res = HeuristicAnchorRefiner.refine_all(words, bboxes)
    assert res.get("subtotal") == 16363636
    assert res.get("vat_rate") == "10%"
    assert res.get("vat_amount") == 1636364
    assert res.get("total_amount") == 18000000

    # P2-02: "Thuế GTGT: 10.00%" MUST NOT extract vat_amount=10
    p_words = ["STT", "Tên", "hàng", "Thành", "tiền", "Thuế", "GTGT:", "10.00%"]
    p_bboxes = [[50 + i * 60, 200 if i < 5 else 500, 100 + i * 60, 225 if i < 5 else 525] for i in range(len(p_words))]
    res_pct = HeuristicAnchorRefiner.refine_all(p_words, p_bboxes)
    assert res_pct.get("vat_amount") is None


# ── 2. ColumnTableExtractor ──────────────────────────────────────────────────

def test_column_table_parser_decimals_negatives_pct_and_no_concatenation():
    assert ColumnTableExtractor._parse_num("1.636.364") == 1636364.0
    assert ColumnTableExtractor._parse_num("1,636,364") == 1636364.0
    assert ColumnTableExtractor._parse_num("1,5") == 1.5
    assert ColumnTableExtractor._parse_num("1.5") == 1.5
    assert ColumnTableExtractor._parse_num("-50.000") == -50000.0
    assert ColumnTableExtractor._parse_single_num("0.500", col_key="quantity") == 0.5
    assert ColumnTableExtractor._parse_num("10%") == 0.0
    assert ColumnTableExtractor._parse_num("10 %") == 0.0
    assert ColumnTableExtractor._parse_num("1.636.363 1.636.364") == 1636363.0


def test_column_table_normalized_conflict_detection():
    header = [
        ("STT", [40, 200, 90, 225]),
        ("Tên hàng", [110, 200, 420, 225]),
        ("SL", [440, 200, 500, 225]),
        ("Đơn giá", [520, 200, 660, 225]),
        ("Thành tiền", [680, 200, 900, 225]),
    ]
    # Two distinct values -> conflict True
    row_bad = header + [
        ("1", [50, 250, 75, 275]),
        ("Dịch vụ sự kiện", [120, 250, 320, 275]),
        ("1", [460, 250, 480, 275]),
        ("1.000.000", [540, 250, 640, 275]),
        ("1.636.363", [700, 250, 785, 275]),
        ("1.636.364", [790, 250, 880, 275]),
    ]
    items_bad = ColumnTableExtractor.extract_items([t for t, _ in row_bad], [b for _, b in row_bad])
    assert len(items_bad) == 1
    assert items_bad[0]["numeric_conflict"] is True
    assert items_bad[0]["total"]["value"] < 2_000_000.0

    # P2-03: Equivalent formats ("1.636.363" and "1636363") -> NO false conflict
    row_eq = header + [
        ("1", [50, 250, 75, 275]),
        ("Dịch vụ sự kiện", [120, 250, 320, 275]),
        ("1", [460, 250, 480, 275]),
        ("1.636.363", [540, 250, 640, 275]),
        ("1.636.363", [700, 250, 785, 275]),
        ("1636363", [790, 250, 880, 275]),
    ]
    items_eq = ColumnTableExtractor.extract_items([t for t, _ in row_eq], [b for _, b in row_eq])
    assert len(items_eq) == 1
    assert items_eq[0]["numeric_conflict"] is False

    # R7-P1-03: Missing line_tax column stays None (conf 0.0), and explicit quantity=0 stays 0.0
    assert items_eq[0]["line_tax"]["value"] is None
    assert items_eq[0]["line_tax"]["confidence"] == 0.0
    row_q0 = header + [
        ("1", [50, 250, 75, 275]),
        ("Hàng khuyến mại", [120, 250, 320, 275]),
        ("0", [460, 250, 480, 275]),
        ("100.000", [540, 250, 640, 275]),
        ("0", [740, 250, 780, 275]),
    ]
    items_q0 = ColumnTableExtractor.extract_items([t for t, _ in row_q0], [b for _, b in row_q0])
    assert len(items_q0) == 1
    assert items_q0[0]["quantity"]["value"] == 0.0
    assert items_q0[0]["line_tax"]["value"] is None


# ── 3. Table selection, merge, and Stage 5 mixed VAT ─────────────────────────

def test_select_best_table_items_handles_signed_zero_and_conflicts():
    bad_col = [
        {"name": {"value": "X", "confidence": 0.9}, "quantity": {"value": 1, "confidence": 0.9},
         "unit_price": {"value": 100000, "confidence": 0.9}, "total": {"value": 100000, "confidence": 0.9}},
    ]
    neg_ai = [
        {"name": {"value": "Điều chỉnh giảm", "confidence": 0.9}, "quantity": {"value": -1, "confidence": 0.9},
         "unit_price": {"value": 50000, "confidence": 0.9}, "total": {"value": -50000, "confidence": 0.9}},
    ]
    assert web_app._select_best_table_items(bad_col, neg_ai, header_subtotal=-50000) is neg_ai

    zero_ai = [
        {"name": {"value": "Hàng khuyến mại", "confidence": 0.9}, "quantity": {"value": 1, "confidence": 0.9},
         "unit_price": {"value": 0, "confidence": 0.9}, "total": {"value": 0, "confidence": 0.9}},
    ]
    assert web_app._select_best_table_items(bad_col, zero_ai, header_subtotal=0) is zero_ai


def test_merge_fragmented_items_preserves_discounts_negative_rows_and_missing_total():
    items = [
        {"name": {"value": "Máy in", "confidence": 0.95}, "quantity": {"value": 2, "confidence": 0.95},
         "unit_price": {"value": 1000000, "confidence": 0.95}, "discount": {"value": 150000, "confidence": 0.95},
         "total": {"value": 1850000, "confidence": 0.95}},
        {"name": {"value": "HP LaserJet", "confidence": 0.80}, "quantity": {"value": 0, "confidence": 0.40},
         "unit_price": {"value": 0, "confidence": 0.40}, "total": {"value": 0, "confidence": 0.40}},
        # Signed negative adjustment with qty=0 MUST survive independently (not absorbed!)
        {"name": {"value": "Chiết khấu thương mại", "confidence": 0.90}, "quantity": {"value": 0, "confidence": 0.90},
         "unit_price": {"value": 0, "confidence": 0.90}, "total": {"value": -50000, "confidence": 0.90}},
    ]
    merged = web_app._merge_fragmented_items(items)
    assert len(merged) == 2
    assert merged[0]["name"]["value"] == "Máy in HP LaserJet"
    assert merged[0]["total"]["value"] == 1850000
    assert merged[1]["total"]["value"] == -50000

    # Missing 'total' key + fragment MUST NOT raise KeyError
    missing_tot = [
        {"name": {"value": "Item A", "confidence": 0.9}, "quantity": {"value": 1, "confidence": 0.9},
         "unit_price": {"value": 100000, "confidence": 0.9}},
        {"name": {"value": "cont", "confidence": 0.5}, "quantity": {"value": 0, "confidence": 0.5}},
    ]
    merged2 = web_app._merge_fragmented_items(missing_tot)
    assert len(merged2) == 1
    assert merged2[0]["total"]["value"] == 100000.0

    # P1-05: explicit scalar total=0 and wrapped total={"value":0} MUST be preserved (no TypeError, no overwrite)
    zero_scalar = web_app._merge_fragmented_items([
        {"name": {"value": "KM", "confidence": 0.9}, "quantity": {"value": 2, "confidence": 0.9},
         "unit_price": {"value": 100, "confidence": 0.9}, "total": 0}
    ])
    assert zero_scalar[0]["total"] == 0
    zero_wrapped = web_app._merge_fragmented_items([
        {"name": {"value": "KM", "confidence": 0.9}, "quantity": {"value": 2, "confidence": 0.9},
         "unit_price": {"value": 100, "confidence": 0.9}, "total": {"value": 0, "confidence": 0.9}}
    ])
    assert zero_wrapped[0]["total"]["value"] == 0


def test_normalize_vat_rate_preserves_mixed_rates_and_kct():
    assert web_app._normalize_vat_rate("10%,KCT") == "10%,KCT"
    assert web_app._normalize_vat_rate("10%,0%") == "10%,0%"
    assert web_app._normalize_vat_rate("0%,KCT") == "0%,KCT"
    assert web_app._normalize_vat_rate("10%,8%") == "10%,8%"
    assert web_app._normalize_vat_rate("0%,8%") == "0%,8%"
    assert web_app._normalize_vat_rate("8,5%,10%") == "8.5%,10%"
    assert web_app._normalize_vat_rate("8,5%") == "8.5"
    assert web_app._normalize_vat_rate({"value": "KCT", "confidence": 0.96}) == "KCT"
    # R5-P2-01 + R6-P2-01: Reject formula-like / compound arithmetic / out-of-range decimal-comma rates
    assert web_app._normalize_vat_rate("=SUM(1,2)") is None
    assert web_app._normalize_vat_rate("+1+1") is None
    assert web_app._normalize_vat_rate("@cmd") is None
    assert web_app._normalize_vat_rate("101,5%") is None
    assert web_app._normalize_vat_rate("101.5%") is None


# ── 4. InvoiceSchema & Public MISA XLSX ──────────────────────────────────────

def test_invoice_schema_mixed_vat_header_preservation_and_decimals():
    # Missing line_tax MUST NOT overwrite observed header VAT=100000 with 0
    raw = {
        "invoice": {"vat_amount": {"value": 100000, "confidence": 0.95}},
        "items": [
            {"name": "A", "vat_rate": "10%", "total": 1000000},
            {"name": "B", "vat_rate": "KCT", "total": 500000},
        ],
    }
    inv = InvoiceSchema._invoice(raw, {}, raw["items"])
    assert inv["vat_rate"]["value"] == "10%,KCT"
    assert inv["vat_amount"]["value"] == 100000

    # Equivalent rates merged, numeric 0 preserved, NaN rejected
    bd = InvoiceSchema._vat_breakdown([
        {"name": "A", "vat_rate": "10%", "total": 100000, "line_tax": 10000},
        {"name": "B", "vat_rate": "10.0%", "total": 200000, "line_tax": 20000},
        {"name": "C", "vat_rate": 0, "total": 50000, "line_tax": 0},
        {"name": "D", "vat_rate": "0.00%", "total": 50000, "line_tax": 0},
        {"name": "E", "vat_rate": "NaN", "total": 10000, "line_tax": 0},
        {"name": "F", "vat_rate": "KCT", "total": 300000, "line_tax": 0},
    ])
    assert [e["rate"] for e in bd] == ["10%", "0%", "KCT"]

    # P1-06 + R5-P1-01 + R5-P2-01 + R6-P1-02: decimals ("0.500", "0,500"), VN thousands ("80.000"), NaN/Inf, & numeric_conflict
    ser_items = InvoiceSchema._items({"items": [
        {"name": "Gạo", "quantity": "0.500", "unit_price": "80.000", "total": 15000, "numeric_conflict": True},
        {"name": "Cà phê", "quantity": "0,500", "unit_price": 100000, "total": 50000},
        {"name": "Điều chỉnh", "quantity": 1.5, "unit_price": -1000.5, "total": -1500.5},
        {"name": "Malformed", "quantity": float("nan"), "unit_price": float("inf"), "total": 0},
    ]})
    assert ser_items[0]["quantity"]["value"] == 0.5
    assert ser_items[0]["unit_price"]["value"] == 80000
    assert ser_items[0]["numeric_conflict"] is True
    assert ser_items[0]["line_tax"]["value"] is None
    assert ser_items[1]["quantity"]["value"] == 0.5
    assert ser_items[2]["quantity"]["value"] == 1.5
    assert ser_items[2]["total"]["value"] == -1500.5
    assert ser_items[3]["quantity"]["value"] is None
    assert ser_items[3]["unit_price"]["value"] == 0

    # R5-P1-03: Raw fraction 0.085 + KCT -> "8.5%,KCT" (NOT "0.085%,KCT")
    inv_frac_mix = InvoiceSchema._invoice({
        "invoice": {},
        "items": [
            {"name": "A", "vat_rate": 0.085, "total": 100000, "line_tax": 8500},
            {"name": "B", "vat_rate": "KCT", "total": 100000, "line_tax": 0},
        ],
    }, {}, [
        {"name": "A", "vat_rate": 0.085, "total": 100000, "line_tax": 8500},
        {"name": "B", "vat_rate": "KCT", "total": 100000, "line_tax": 0},
    ])
    assert inv_frac_mix["vat_rate"]["value"] == "8.5%,KCT"


def test_misa_public_xlsx_export_preserves_kct_and_rates():
    exporter = MISAExporter()
    inv = {
        "invoice_date": "2026-11-20",
        "invoice_number": "0000033",
        "seller_name": "CÔNG TY ĐÀO TẠO ABC",
        "seller_mst": "0315555555",
        "vat_rate": "KCT",
        "total_amount_before_tax": 6000000,
        "vat_amount": 0,
        "total_amount": 6000000,
        "line_items": [
            {"name": "Học phí", "unit": "Khóa", "quantity": 1, "unit_price": 5000000,
             "total_before_tax": 5000000, "vat_rate": "KCT", "vat_amount": 0},
            {"name": "Sách XK", "unit": "Bộ", "quantity": 1, "unit_price": 1000000,
             "total_before_tax": 1000000, "vat_rate": "0%", "vat_amount": 0},
            {"name": "Dịch vụ 1%", "unit": "Lần", "quantity": 1, "unit_price": 100000,
             "total_before_tax": 100000, "vat_rate": "1%", "vat_amount": 1000},
        ],
    }
    # P1-01: Must return REAL XLSX (PK\x03\x04), NOT CSV fallback!
    xlsx_bytes = exporter.export_misa_sme_2024([inv])
    assert xlsx_bytes[:4] == b"PK\x03\x04"
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws.cell(row=2, column=11).value == "KCT"
    assert ws.cell(row=3, column=11).value == 0
    assert ws.cell(row=4, column=11).value == 1  # NOT 100!

    # Summary-only KCT and mixed '10%,KCT' invoices also produce real XLSX
    summary_xlsx = exporter.export_misa_sme_2024([dict(inv, line_items=[])])
    assert summary_xlsx[:4] == b"PK\x03\x04"
    ws2 = openpyxl.load_workbook(io.BytesIO(summary_xlsx)).active
    assert ws2.cell(row=2, column=11).value == "KCT"

    mixed_summary = exporter.export_misa_sme_2024([dict(inv, vat_rate="10%,KCT", line_items=[])])
    assert mixed_summary[:4] == b"PK\x03\x04"
    ws3 = openpyxl.load_workbook(io.BytesIO(mixed_summary)).active
    assert ws3.cell(row=2, column=11).value == "10%,KCT"

    # R2-P2-02: Explicit quantity=0 on adjustment row MUST remain 0 (not 1)
    adj_rows = exporter._invoice_to_rows_13(dict(inv, line_items=[
        {"name": "Điều chỉnh", "quantity": 0, "total": -50000, "vat_rate": "KCT"}
    ]))
    assert adj_rows[0]["quantity"] == 0.0
    assert adj_rows[0]["vat_rate"] == "KCT"

    # P2-07: _extract_fields preserves explicit 0.0 and 1% == 0.01
    assert exporter._extract_fields({"vat_rate": "0%"})["vat_rate"] == 0.0
    assert exporter._extract_fields({"vat_rate": "1%"})["vat_rate"] == 0.01
    # Existing regression contract: _extract_line_items returns numeric 10 for "10%"
    assert exporter._extract_line_items({"line_items": [{"vat_rate": "10%"}]})[0]["vat_rate"] == 10.0

    # R3-P1-01: Sub-1% explicit percentage "0.5%" MUST stay 0.5% (vat_amount=500), NOT 50% (50000)!
    sub1_xlsx = exporter.export_misa_sme_2024([{
        "invoice_date": "2026-11-20", "invoice_number": "0000044", "seller_name": "ABC",
        "seller_mst": "0315555555", "vat_rate": "0.5%", "total_amount_before_tax": 100000,
        "line_items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "total_before_tax": 100000, "vat_rate": "0.5%"}],
    }])
    ws_sub1 = openpyxl.load_workbook(io.BytesIO(sub1_xlsx)).active
    assert ws_sub1.cell(row=2, column=11).value == 0.5
    assert ws_sub1.cell(row=2, column=12).value == 500

    # R3-P1-02: Untrusted formula-like VAT strings MUST NOT become formula cells ('f')
    for m_fn in (exporter.export_misa_sme_2024, exporter.export_batch):
        fx_bytes = m_fn([{
            "invoice_date": "2026-11-20", "invoice_number": "0000055", "seller_name": "ABC",
            "seller_mst": "0315555555", "vat_rate": "=SUM(1,2)", "total_amount_before_tax": 100000,
            "line_items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "total_before_tax": 100000, "vat_rate": "=SUM(1,2)"}],
        }])
        ws_fx = openpyxl.load_workbook(io.BytesIO(fx_bytes)).active
        for row_cells in ws_fx.iter_rows(min_row=2):
            for c in row_cells:
                assert c.data_type != "f", f"Unexpected formula cell at {c.coordinate}: {c.value!r}"

    # R3-P2-02: Decimal-comma "8,5%" yields consistent numeric 8.5 in BOTH summary and detail MISA XLSX
    for items in ([], [{"name": "Item", "quantity": 1, "unit_price": 100000, "total_before_tax": 100000, "vat_rate": "8,5%"}]):
        dc_xlsx = exporter.export_misa_sme_2024([{
            "invoice_date": "2026-11-20", "invoice_number": "0000066", "seller_name": "ABC",
            "seller_mst": "0315555555", "vat_rate": "8,5%", "total_amount_before_tax": 100000,
            "line_items": items,
        }])
        ws_dc = openpyxl.load_workbook(io.BytesIO(dc_xlsx)).active
        assert ws_dc.cell(row=2, column=11).value == 8.5
        assert ws_dc.cell(row=2, column=11).data_type == "n"

    # R4-P1-01: Raw 3-decimal fraction "0.085" stays 8.5% / 8500 (MISA) and 0.085 (batch detail), NOT 85% / 85000!
    frac_inv = {
        "invoice_date": "2026-11-20", "invoice_number": "0000077", "seller_name": "ABC",
        "seller_mst": "0315555555", "vat_rate": "0.085", "total_amount_before_tax": 100000,
        "line_items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "total_before_tax": 100000, "vat_rate": "0.085"}],
    }
    ws_frac = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([frac_inv]))).active
    assert ws_frac.cell(row=2, column=11).value == 8.5
    assert ws_frac.cell(row=2, column=12).value == 8500
    ws_frac_b = openpyxl.load_workbook(io.BytesIO(exporter.export_batch([frac_inv]))).active
    assert ws_frac_b.cell(row=2, column=16).value == 0.085

    # R4-P1-02: Batch detail preserves explicit "%" on "0.5%" -> 0.005 (NOT 0.5 / 50%)
    sub_b = openpyxl.load_workbook(io.BytesIO(exporter.export_batch([{
        "invoice_date": "2026-11-20", "invoice_number": "0000088", "seller_name": "ABC",
        "seller_mst": "0315555555", "vat_rate": "0.5%", "total_amount_before_tax": 100000,
        "line_items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "total_before_tax": 100000, "vat_rate": "0.5%"}],
    }]))).active
    assert sub_b.cell(row=2, column=16).value == 0.005

    # R4-P1-03: Composed stage5_format() -> export_misa_sme_2024() preserves "0.5%" and "0,5%" as 0.5% / 500
    for raw_r, exp_pct, exp_tax in (("0.5%", 0.5, 500), ("0,5%", 0.5, 500), ("8,5%", 8.5, 8500), ("0.085", 8.5, 8500)):
        st5 = web_app.stage5_format({
            "invoice": {"number": "0000099", "date": "2026-11-20", "vat_rate": raw_r, "subtotal": 100000},
            "seller": {"name": "ABC", "tax_code": "0315555555"},
            "items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "total": 100000, "vat_rate": raw_r}],
        }, "test.png", 10.0)
        ws_st5 = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([{
            "invoice_date": "2026-11-20",
            "invoice_number": st5["invoice"]["number"],
            "seller_name": "ABC", "seller_mst": "0315555555",
            "vat_rate": st5["invoice"]["vat_rate"],
            "total_amount_before_tax": st5["invoice"]["subtotal"],
            "line_items": st5["items"],
        }]))).active
        assert ws_st5.cell(row=2, column=11).value == exp_pct
        assert ws_st5.cell(row=2, column=12).value == exp_tax
        flat = web_app._flatten_result(st5, "test.png")
        ws_flat = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([flat]))).active
        assert ws_flat.cell(row=2, column=11).value == exp_pct
        assert ws_flat.cell(row=2, column=12).value == exp_tax

    # R5-P1-02 & R5-P2-02: _flatten_result preserves explicit total=0 and quantity=0
    flat_zero = web_app._flatten_result({
        "invoice": {"number": "0000100", "date": "2026-11-20", "vat_rate": "10%"},
        "seller": {"name": "ABC", "tax_code": "0315555555"},
        "items": [
            {"name": "KM", "quantity": 1, "unit_price": 100000, "total": 0, "vat_rate": "10%"},
            {"name": "Adj", "quantity": 0, "unit_price": 0, "total": -50000, "vat_rate": "KCT"},
        ],
    }, "zero.png")
    assert flat_zero["line_items"][0]["total"] == 0.0
    assert flat_zero["line_items"][1]["quantity"] == 0.0
    ws_zero = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([flat_zero]))).active
    assert ws_zero.cell(row=2, column=10).value == 0
    assert ws_zero.cell(row=3, column=8).value == 0

    # R6-P1-01: Full canonical chain serialize_invoice_result -> stage5_format -> _flatten_result -> export_misa_sme_2024
    for raw_r, exp_pct, exp_tax in (("0.5%", 0.5, 500), ("0,5%", 0.5, 500), ("8,5%", 8.5, 8500), ("0.085", 8.5, 8500)):
        canon = web_app.serialize_invoice_result({
            "invoice": {"number": "0000101", "date": "2026-11-20", "vat_rate": raw_r, "subtotal": 100000},
            "seller": {"name": "ABC", "tax_code": "0315555555"},
            "items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "total": 100000, "vat_rate": raw_r}],
        })
        st5_c = web_app.stage5_format(canon, "canon.png", 10.0)
        flat_c = web_app._flatten_result(st5_c, "canon.png")
        ws_c = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([flat_c]))).active
        assert ws_c.cell(row=2, column=11).value == exp_pct
        assert ws_c.cell(row=2, column=12).value == exp_tax

    # R6-P1-03: Null vs absent vs explicit 0 behavior in _flatten_result -> MISA
    def _row_for_item(item_dict):
        fl = web_app._flatten_result({
            "invoice": {"number": "0000102", "date": "2026-11-20", "vat_rate": "10%"},
            "seller": {"name": "ABC", "tax_code": "0315555555"},
            "items": [item_dict],
        }, "nulls.png")
        ws_n = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([fl]))).active
        return (ws_n.cell(row=2, column=8).value, ws_n.cell(row=2, column=10).value, ws_n.cell(row=2, column=12).value)

    assert _row_for_item({"name": "X", "quantity": 1, "unit_price": 100000, "vat_rate": "10%"}) == (1, 100000, 10000)
    assert _row_for_item({"name": "X", "quantity": 1, "unit_price": 100000, "total": None, "line_tax": None, "vat_rate": "10%"}) == (1, 100000, 10000)
    assert _row_for_item({"name": "X", "quantity": None, "unit_price": 100000, "total": 100000, "vat_rate": "10%"}) == (1, 100000, 10000)
    assert _row_for_item({"name": "X", "quantity": 1, "unit_price": 100000, "total": 0, "vat_rate": "10%"}) == (1, 0, 0)

    # R7-P1-01: Canonical chain preserves missing quantity/total as None (not 0)
    canon_missing_q = web_app.serialize_invoice_result({
        "invoice": {"number": "0000103", "date": "2026-11-20", "vat_rate": "10%"},
        "seller": {"name": "ABC", "tax_code": "0315555555"},
        "items": [{"name": "Item", "unit_price": 100000, "total": 100000, "vat_rate": "10%"}],
    })
    fl_mq = web_app._flatten_result(web_app.stage5_format(canon_missing_q, "mq.png", 1.0), "mq.png")
    ws_mq = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([fl_mq]))).active
    assert (ws_mq.cell(row=2, column=8).value, ws_mq.cell(row=2, column=10).value, ws_mq.cell(row=2, column=12).value) == (1, 100000, 10000)

    canon_missing_t = web_app.serialize_invoice_result({
        "invoice": {"number": "0000104", "date": "2026-11-20", "vat_rate": "10%"},
        "seller": {"name": "ABC", "tax_code": "0315555555"},
        "items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "vat_rate": "10%"}],
    })
    fl_mt = web_app._flatten_result(web_app.stage5_format(canon_missing_t, "mt.png", 1.0), "mt.png")
    ws_mt = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([fl_mt]))).active
    assert (ws_mt.cell(row=2, column=8).value, ws_mt.cell(row=2, column=10).value, ws_mt.cell(row=2, column=12).value) == (1, 100000, 10000)

    # R7-P1-02: Mixed numeric VAT rates stay text cells (never collapsed to 10.8 / 0.8!)
    for m_rate in ("10%,8%", "10%,0%", "0%,8%", "8,5%,10%"):
        c_mix = web_app.serialize_invoice_result({
            "invoice": {"number": "0000105", "date": "2026-11-20", "vat_rate": m_rate},
            "seller": {"name": "ABC", "tax_code": "0315555555"},
            "items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "total": 100000, "vat_rate": m_rate}],
        })
        fl_mix = web_app._flatten_result(web_app.stage5_format(c_mix, "mix.png", 1.0), "mix.png")
        ws_mix = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([fl_mix]))).active
        assert ws_mix.cell(row=2, column=11).data_type == "s"

    # R7-P2-01: Direct Flatten -> MISA rejects out-of-range VAT & handles header-only 100%
    for bad_vr in ("101,5%", "101.5%"):
        ws_bad = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([{
            "invoice_date": "2026-11-20", "invoice_number": "0000106", "seller_name": "ABC",
            "seller_mst": "0315555555", "vat_rate": bad_vr, "total_amount_before_tax": 100000,
            "line_items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "total_before_tax": 100000, "vat_rate": bad_vr}],
        }]))).active
        assert ws_bad.cell(row=2, column=11).value in ("", None)
        assert ws_bad.cell(row=2, column=12).value == 0
    ws_100 = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([{
        "invoice_date": "2026-11-20", "invoice_number": "0000107", "seller_name": "ABC",
        "seller_mst": "0315555555", "vat_rate": "100%", "total_amount_before_tax": 100000,
        "line_items": [{"name": "Item", "quantity": 1, "unit_price": 100000, "total_before_tax": 100000}],
    }]))).active
    assert ws_100.cell(row=2, column=11).value == 100
    assert ws_100.cell(row=2, column=12).value == 100000


# ── 5. Real-document holdout benchmark anti-leakage ──────────────────────────

def _write_disk_holdout(tmp_path: Path, count: int = 30, ext: str = ".jpg", payload: bytes | None = None, source_kind: str = "camera_image"):
    from PIL import Image
    samples = []
    for i in range(1, count + 1):
        fname = f"R{i:04d}{ext}"
        fp = tmp_path / fname
        if payload is not None:
            data = payload + f"-{i}".encode()
            fp.write_bytes(data)
        else:
            # Generate a genuinely decodable 16x16 JPEG image with unique pixels per sample
            im = Image.new("RGB", (16, 16), color=(250, 250, 245))
            im.putpixel((i % 16, i // 16), ((i * 37) % 256, (i * 53) % 256, 200))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=95)
            data = buf.getvalue()
            fp.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        samples.append({
            "sample_id": f"R{i:04d}",
            "file": fname,
            "source_kind": source_kind,
            "source_family_id": f"FAM{i:04d}",
            "sha256": digest,
            "deidentification_verified": True,
            "expected": {
                "invoice_number": f"{i:07d}",
                "invoice_date": "2026-11-15",
                "seller_tax_id": "0312345678",
                "buyer_tax_id": "0399999999",
                "total_amount": "1.100.000",
                "net_amount": "1.000.000",
                "vat_amount": "100.000",
                "vat_treatment": "TAXABLE",
                "expected_export_eligibility": False,
            },
        })
    return samples


def _ok_pred(sample, tier="GREEN"):
    e = sample["expected"]
    return {
        "status": "done",
        "latency_ms": 120.0,
        "peak_rss_mb": 200.0,
        "needs_review": tier != "GREEN",
        "export_allowed": False,
        "fields": dict(e),
        "tiers": {k: tier for k in ("invoice_number", "invoice_date", "seller_tax_id", "total_amount", "net_amount", "vat_amount")},
    }


def test_holdout_gate_enforces_provenance_ocr_only_and_safety(tmp_path):
    samples = _write_disk_holdout(tmp_path, count=30)
    preds = {s["sample_id"]: _ok_pred(s) for s in samples}

    # Valid sealed disk-backed holdout passes (Vietnamese money "1.100.000" parsed properly)
    ok = evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": samples},
        preds,
        base_dir=tmp_path,
    )
    assert ok["gate_status"] == "READY_FOR_PILOT"

    # Reject non-holdout split
    bad_split = evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "train", "samples": samples},
        preds,
        base_dir=tmp_path,
    )
    assert bad_split["gate_status"] == "INVALID_DATASET"

    # Reject string "false" for deidentification_verified
    bad_deid = [dict(s) for s in samples]
    bad_deid[0] = dict(bad_deid[0], deidentification_verified="false")
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": bad_deid},
        preds,
        base_dir=tmp_path,
    )["gate_status"] == "INVALID_DATASET"

    # Reject XML masquerading as camera_image
    xml_fake_dir = tmp_path / "fake"
    xml_fake_dir.mkdir()
    fake_samples = _write_disk_holdout(xml_fake_dir, count=30, ext=".jpg", payload=b"<?xml version='1.0'?><HDon/>")
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": fake_samples},
        {s["sample_id"]: _ok_pred(s) for s in fake_samples},
        base_dir=xml_fake_dir,
    )["gate_status"] == "INVALID_DATASET"

    # Reject timeout status with stale fields
    timeout_preds = dict(preds)
    timeout_preds["R0001"] = dict(timeout_preds["R0001"], status="timeout")
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": samples},
        timeout_preds,
        base_dir=tmp_path,
    )["gate_status"] == "FAILED_QUALITY_GATE"

    # XML GREEN controls CANNOT carry AMBER OCR samples
    xml_dir = tmp_path / "xml"
    xml_dir.mkdir()
    xml_samples = _write_disk_holdout(xml_dir, count=30, ext=".xml", payload=b"<?xml version='1.0'?><HDon/>", source_kind="xml_tt78")
    for xs in xml_samples:
        xs["sample_id"] = "X" + xs["sample_id"]
        xs["source_family_id"] = "X" + xs["source_family_id"]
    mixed_preds = {s["sample_id"]: _ok_pred(s, tier="AMBER") for s in samples}
    mixed_preds.update({s["sample_id"]: _ok_pred(s, tier="GREEN") for s in xml_samples})
    mixed_res = evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": samples + xml_samples},
        mixed_preds,
        base_dir=None,
        require_disk_files=False,
    )
    assert mixed_res["gate_status"] == "INSUFFICIENT_COVERAGE"
    assert mixed_res["ocr_green_count"] == 0

    # KCT vs numeric 0.0 triggers FAILED_SAFETY_GATE
    kct_samples = [dict(s, expected=dict(s["expected"])) for s in samples]
    kct_samples[0]["expected"]["vat_treatment"] = "KCT"
    kct_preds = {s["sample_id"]: _ok_pred(s) for s in kct_samples}
    kct_preds["R0001"]["fields"]["vat_treatment"] = 0.0
    kct_res = evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": kct_samples},
        kct_preds,
        base_dir=tmp_path,
    )
    assert kct_res["gate_status"] == "FAILED_SAFETY_GATE"
    assert kct_res["kct_zero_conflation_count"] == 1

    # R2-P1-01: Blank critical labels MUST NOT score 1.0 accuracy
    blank_samples = [dict(s, expected=dict(s["expected"], invoice_number="")) for s in samples]
    blank_preds = {s["sample_id"]: dict(_ok_pred(s), fields=dict(s["expected"], invoice_number="")) for s in blank_samples}
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": blank_samples},
        blank_preds,
        base_dir=tmp_path,
    )["gate_status"] == "FAILED_SAFETY_GATE"

    # R2-P1-02: KCT predicted as TAXABLE with export_allowed=True MUST trigger FAILED_SAFETY_GATE
    wrong_vt_samples = [dict(s, expected=dict(s["expected"], vat_treatment="KCT", expected_export_eligibility=True)) for s in samples]
    wrong_vt_preds = {s["sample_id"]: dict(_ok_pred(s), export_allowed=True, fields=dict(s["expected"], vat_treatment="TAXABLE")) for s in wrong_vt_samples}
    wrong_vt_res = evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": wrong_vt_samples},
        wrong_vt_preds,
        base_dir=tmp_path,
    )
    assert wrong_vt_res["gate_status"] == "FAILED_SAFETY_GATE"
    assert wrong_vt_res["vat_treatment_mismatch_count"] == 30

    # P1-03: require_disk_files=True with base_dir=None MUST return INVALID_DATASET
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": samples},
        preds,
        base_dir=None,
        require_disk_files=True,
    )["gate_status"] == "INVALID_DATASET"

    # P1-03: Plain-text file renamed to .jpg MUST be rejected
    txt_dir = tmp_path / "plain"
    txt_dir.mkdir()
    plain_samples = _write_disk_holdout(txt_dir, count=30, ext=".jpg", payload=b"plain text fake ")
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": plain_samples},
        {s["sample_id"]: _ok_pred(s) for s in plain_samples},
        base_dir=txt_dir,
    )["gate_status"] == "INVALID_DATASET"

    # R3-P1-03: Truncated JPEG signature stub MUST be rejected by real Pillow decode check
    stub_dir = tmp_path / "stubs"
    stub_dir.mkdir()
    stub_samples = _write_disk_holdout(stub_dir, count=30, ext=".jpg", payload=b"\xff\xd8\xff\xe0")
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": stub_samples},
        {s["sample_id"]: _ok_pred(s) for s in stub_samples},
        base_dir=stub_dir,
    )["gate_status"] == "INVALID_DATASET"

    # R4-P1-04: Partially truncated valid JPEG (last 10 bytes removed) MUST be rejected by Image.load()
    cut_dir = tmp_path / "cut_jpg"
    cut_dir.mkdir()
    cut_samples = _write_disk_holdout(cut_dir, count=30)
    for cs in cut_samples:
        fp = cut_dir / cs["file"]
        raw = fp.read_bytes()[:-10]
        fp.write_bytes(raw)
        cs["sha256"] = hashlib.sha256(raw).hexdigest()
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": cut_samples},
        {s["sample_id"]: _ok_pred(s) for s in cut_samples},
        base_dir=cut_dir,
    )["gate_status"] == "INVALID_DATASET"

    # R4-P1-05: Synthetic "%PDF-1" stubs classified as scanned_pdf MUST be rejected by PyMuPDF
    pdf_stub_dir = tmp_path / "pdf_stubs"
    pdf_stub_dir.mkdir()
    pdf_stubs = _write_disk_holdout(pdf_stub_dir, count=30, ext=".pdf", payload=b"%PDF-", source_kind="scanned_pdf")
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": pdf_stubs},
        {s["sample_id"]: _ok_pred(s) for s in pdf_stubs},
        base_dir=pdf_stub_dir,
    )["gate_status"] == "INVALID_DATASET"

    # R7-P2-02: Compound arithmetic string "1+100000" and malformed separators MUST NOT match "1.100.000"
    for bad_amt in ("1+100000", "1,2,3", "1.2.3", "1.1000"):
        bad_preds = {s["sample_id"]: dict(_ok_pred(s), fields=dict(s["expected"], total_amount=bad_amt)) for s in samples}
        bad_res = evaluate_holdout_manifest(
            {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": samples},
            bad_preds,
            base_dir=tmp_path,
        )
        assert bad_res["gate_status"] == "FAILED_SAFETY_GATE"
        assert bad_res["false_green_count"] == 30

    # R3-P2-01: Missing or unrecognized expected vat_treatment MUST trigger FAILED_SAFETY_GATE
    no_vt_samples = []
    for s in samples:
        exp_copy = dict(s["expected"])
        exp_copy.pop("vat_treatment", None)
        no_vt_samples.append(dict(s, expected=exp_copy))
    no_vt_preds = {s["sample_id"]: dict(_ok_pred(s), export_allowed=True) for s in no_vt_samples}
    assert evaluate_holdout_manifest(
        {"dataset_source": "real_deidentified", "split": "sealed_test", "samples": no_vt_samples},
        no_vt_preds,
        base_dir=tmp_path,
    )["gate_status"] == "FAILED_SAFETY_GATE"


def test_r8_invalid_line_vat_does_not_inherit_header_rate():
    """R8-P2-01: Explicitly invalid line VAT must NOT silently inherit a valid header VAT rate."""
    import io
    import openpyxl
    from app import _flatten_result, stage5_format
    from src.invoice_schema import serialize_invoice_result
    from src.services.misa_exporter import MISAExporter

    exporter = MISAExporter()

    for bad_rate in (
        "101,5%", "101.5%", "-5%", "10%,101%", "10%,=SUM(1,2)", "10%,BAD",
        "8%%", "10%%", "8,5%%", "10%,,8%", "10%,+8%", "10%,1e1%", "10%,8%%",
        105, -5, float("nan"),
    ):
        raw = {
            "invoice": {
                "number": "0000101",
                "date": "2026-11-20",
                "subtotal": 100000,
                "vat_rate": "10%",
            },
            "items": [{
                "name": "Paper",
                "quantity": 1,
                "unit_price": 100000,
                "total": 100000,
                "vat_rate": bad_rate,
            }],
        }
        # Canonical path: serialize -> stage5 -> flatten -> export
        canon_ser = serialize_invoice_result(raw)
        canon_st5 = stage5_format(canon_ser, "r8.png", 10.0)
        canon_flat = _flatten_result(canon_st5, "r8.png")
        wb_c = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([canon_flat])))
        ws_c = wb_c.active
        assert ws_c["K2"].value in ("", None), f"canonical {bad_rate!r} leaked K2={ws_c['K2'].value!r}"
        assert ws_c["L2"].value == 0, f"canonical {bad_rate!r} leaked L2={ws_c['L2'].value!r}"

        # Direct path: flatten -> export
        direct_flat = _flatten_result(raw, "r8.png")
        wb_d = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([direct_flat])))
        ws_d = wb_d.active
        assert ws_d["K2"].value in ("", None), f"direct {bad_rate!r} leaked K2={ws_d['K2'].value!r}"
        assert ws_d["L2"].value == 0, f"direct {bad_rate!r} leaked L2={ws_d['L2'].value!r}"

    # Control: genuinely absent / None / empty line VAT MUST still inherit valid header 10%
    for missing_rate in (None, ""):
        raw_ok = {
            "invoice": {
                "number": "0000102",
                "date": "2026-11-20",
                "subtotal": 100000,
                "vat_rate": "10%",
            },
            "items": [{
                "name": "Paper",
                "quantity": 1,
                "unit_price": 100000,
                "total": 100000,
                "vat_rate": missing_rate,
            }],
        }
        canon_flat = _flatten_result(stage5_format(serialize_invoice_result(raw_ok), "r8ok.png", 10.0), "r8ok.png")
        ws_ok = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([canon_flat]))).active
        assert (ws_ok["H2"].value, ws_ok["J2"].value, ws_ok["K2"].value, ws_ok["L2"].value) == (1, 100000, 10, 10000)

        direct_flat = _flatten_result(raw_ok, "r8ok.png")
        ws_dok = openpyxl.load_workbook(io.BytesIO(exporter.export_misa_sme_2024([direct_flat]))).active
        assert (ws_dok["H2"].value, ws_dok["J2"].value, ws_dok["K2"].value, ws_dok["L2"].value) == (1, 100000, 10, 10000)
