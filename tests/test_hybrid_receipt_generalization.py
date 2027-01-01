"""Offline receipt extraction, escalation and corpus isolation checks."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image

from src.extractors.hybrid_cascaded_extractor import (
    HybridCascadedExtractor,
    parse_vn_thermal_receipt_lines,
    should_trigger_tier2,
)
from src.extractors.vlm_challenger import (
    VN_INVOICE_COMPACT_HEADER_PROMPT,
    VLMChallengerExtractor,
    parse_vlm_json_response,
)


MINIMART = [
    "HÓA ĐƠN BÁN HÀNG",
    "TEL: 028 1234 5678",
    "ĐC: 123 Đường Lê Lợi",
    "MINIMART ANAN",
    "Mã vạch / Tên hàng",
    "SL ĐVT Đơn giá Thành tiền",
    "291037110000 hạt nêm knor nấm hương gói N0",
    "1   GOI   36,000   36,000",
    "8931234567890 Nước mắm cá cơm",
    "1 CHAI 31.000 31.000",
    "Tổng cộng : 67,000",
    "Tiền khách đưa: 100,000",
    "Số GD: 000AC2212008002217 Ngày: 16/08/2020-08:45",
]


def _tier1(fields):
    extractor = Mock(device="cpu", is_ready=True)
    extractor.extract.return_value = {"fields": fields}
    return extractor


def test_full_receipt_and_compact_modes():
    raw = {
        "receipt_id": "000GD12", "invoice_date": "16/08/2020", "invoice_number": None,
        "total_amount": "67.000 đ", "line_items": [
            {"description": "Hạt nêm", "quantity": "1", "unit_price": "36,000", "total": "36.000"},
            {"unit_price": None, "discount": "2.000", "total": 31000},
        ],
    }
    generate = Mock(return_value="Kết quả\n```json\n" + json.dumps(raw) + "\n```\nHết.")
    image = Image.new("RGB", (16, 32))
    result = VLMChallengerExtractor(prompt_mode="receipt_full", generate_fn=generate).extract(image, [])
    assert '"receipt_id"' in generate.call_args.args[1]
    assert '"discount"' in generate.call_args.args[1]
    assert result["fields"] == {
        "_parse_ok": True, "seller_name": None, "invoice_date": "2020-08-16",
        "invoice_number": None, "receipt_id": "000GD12", "total_amount": 67000,
        "line_items": [
            {"description": "Hạt nêm", "quantity": 1, "unit_price": 36000, "discount": None, "total": 36000},
            {"description": None, "quantity": None, "unit_price": None, "discount": 2000, "total": 31000},
        ],
    }
    assert result["requires_human_review"] is True
    assert result["verification"]["passed_hard_rules"] is False

    compact = VLMChallengerExtractor(compact_mode=True, generate_fn=generate).extract(image, [])
    assert generate.call_args.args[1] == VN_INVOICE_COMPACT_HEADER_PROMPT
    assert compact["fields"] == parse_vlm_json_response(generate.return_value)
    assert compact["fields"]["invoice_date"] == "16/08/2020"
    assert compact["fields"]["seller_name"] == ""
    assert "receipt_id" not in compact["fields"]
    assert compact["inference_stats"]["max_new_tokens"] == 320


@pytest.mark.parametrize("raw", [
    'Here is the result: {"line_items": null} end.',
    '{"invoice_date": "31/02/2024", "total_amount": "1e6"}',
])
def test_full_missing_and_invalid_fields(raw):
    fields = parse_vlm_json_response(raw, prompt_mode="receipt_full")
    assert fields["_parse_ok"] and fields["line_items"] == []
    for key in ("seller_name", "invoice_date", "invoice_number", "receipt_id", "total_amount"):
        assert fields[key] is None


def test_total_only_still_calls_vlm_and_abstains():
    generate = Mock(return_value='{"seller_name":"Shop A","receipt_id":"0012","total_amount":99999}')
    vlm = VLMChallengerExtractor(generate_fn=generate, prompt_mode="receipt_full")
    cascade = HybridCascadedExtractor(_tier1({"total_amount": 67000}), vlm, is_b2b=False)
    result = cascade.extract(Image.new("RGB", (16, 32)), [])
    generate.assert_called_once()
    assert result["tier2_triggered"] is True
    assert set(result["trigger_reasons"]) == {"MISSING_SELLER_NAME", "MISSING_INVOICE_DATE", "MISSING_LINE_ITEMS"}
    assert result["fields"]["seller_name"] == "Shop A"
    assert result["fields"]["receipt_id"] == "0012"
    assert result["fields"]["total_amount"] == 67000
    assert result["final_verification"]["passed_hard_rules"] is False
    assert result["requires_human_review"] is True


@pytest.mark.parametrize(("change", "reason"), [
    ({"vendor_name": " "}, "MISSING_SELLER_NAME"),
    ({"invoice_date": None}, "MISSING_INVOICE_DATE"),
    ({"line_items": []}, "MISSING_LINE_ITEMS"),
    ({"line_items": [{"total": 66999}]}, "LINE_ITEMS_SUM_MISMATCH"),
    ({"line_items": [{"total": None}]}, "LINE_ITEMS_SUM_MISMATCH"),
])
def test_each_critical_field_independently_triggers(change, reason):
    fields = {"vendor_name": "Shop B", "invoice_date": "2025-06-30", "total_amount": 67000,
              "line_items": [{"total": "36,000"}, {"total": "31.000 đ"}]}
    assert should_trigger_tier2(fields, is_b2b=False) == (False, [])
    assert should_trigger_tier2({**fields, **change}, is_b2b=False) == (True, [reason])


def test_live_b2b_cascade_requires_complete_invoice_even_for_accounting_snapshot():
    fields = {"invoice_number": "001", "seller_tax_id": "0312479363",
              "subtotal": 100000, "vat_amount": 8000, "total_amount": 108000}
    vlm = Mock()
    vlm.extract.return_value = {"fields": {"_parse_ok": False}}
    result = HybridCascadedExtractor(_tier1(fields), vlm).extract(None, [])
    vlm.extract.assert_called_once()
    assert "MISSING_LINE_ITEMS" in result["trigger_reasons"]
    assert result["requires_human_review"] is True


def test_minimart_footer_and_two_line_products():
    fields = parse_vn_thermal_receipt_lines(MINIMART)
    assert fields["seller_name"] == "MINIMART ANAN"
    assert fields["invoice_date"] == "2020-08-16"
    assert fields["receipt_id"] == "000AC2212008002217"
    assert fields["total_amount"] == 67000
    assert fields["line_items"] == [
        {"description": "hạt nêm knor nấm hương gói N0", "quantity": 1,
         "unit_price": 36000, "discount": None, "total": 36000},
        {"description": "Nước mắm cá cơm", "quantity": 1,
         "unit_price": 31000, "discount": None, "total": 31000},
    ]


def test_ocr_recovery_does_not_cancel_escalation_or_auto_approve():
    vlm = Mock()
    vlm.extract.return_value = {"fields": {"_parse_ok": False}}
    cascade = HybridCascadedExtractor(_tier1({"total_amount": 67000}), vlm, is_b2b=False)
    result = cascade.extract(None, [{"text": line} for line in MINIMART])
    vlm.extract.assert_called_once()
    assert result["fields"] == parse_vn_thermal_receipt_lines(MINIMART)
    assert result["field_sources"]["seller_name"] == "thermal_ocr"
    assert result["field_sources"]["total_amount"] == "tier1"
    assert result["final_verification"]["arithmetic_status"] == "UNVERIFIED"
    assert result["requires_human_review"] is True


@pytest.mark.parametrize(("printed", "discount"), [("40.000", "CK: -5.000"), ("35.000", "Giảm giá / CK -5.000")])
def test_second_store_inline_products_discount_applied_once(printed, discount):
    fields = parse_vn_thermal_receipt_lines([
        "HÓA ĐƠN GTGT", "SỐ ĐT: 0909001234", "WINMART+",
        "Mã GD: POS-00123 Ngày: 02-01-2026 19:20",
        f"Sữa tươi 2 HỘP 20.000 {printed}", discount,
        "Bánh mì 1 12.000 12.000", "Thanh toán 47.000 đ",
    ])
    assert fields["seller_name"] == "WINMART+"
    assert fields["receipt_id"] == "POS-00123"
    assert fields["invoice_date"] == "2026-01-02"
    assert fields["total_amount"] == 47000
    assert fields["line_items"][0] == {
        "description": "Sữa tươi", "quantity": 2, "unit_price": 20000, "discount": 5000, "total": 35000,
    }
    assert fields["line_items"][1]["total"] == 12000


@pytest.mark.parametrize("fallback", ["disabled", "error", "success"])
def test_thermal_merge_preserves_tier1_evidence_and_review(fallback):
    original = {"vendor_name": "Verified store", "invoice_date": "31/02/2020", "total_amount": 68000}
    tier1 = _tier1(original)
    tier1.extract.return_value["entities_bbox"] = {"invoice_date": [0, 0, 10, 10]}
    vlm = None if fallback == "disabled" else Mock()
    if fallback == "error":
        vlm.extract.side_effect = RuntimeError("offline")
    elif fallback == "success":
        vlm.extract.return_value = {"fields": {"_parse_ok": True, "invoice_date": "16/08/2020"}}
    tokens = [
        {"text": word, "bbox": [x * 40, y * 20, x * 40 + 35, y * 20 + 12]}
        for y, line in enumerate(MINIMART) for x, word in enumerate(line.split())
    ]
    result = HybridCascadedExtractor(tier1, vlm, is_b2b=False).extract(None, tokens)
    assert result["fields"]["seller_name"] == "Verified store"
    assert result["fields"]["total_amount"] == 68000
    assert result["fields"]["invoice_date"] == "2020-08-16"
    assert "invoice_date" not in result["grounding_bboxes"]
    assert "invoice_date" not in result["tier_conflict_fields"]
    assert result["field_sources"]["line_items"] == "thermal_ocr"
    assert result["field_sources"]["total_amount"] == "tier1"
    assert result["requires_human_review"] is True
    assert "line_items" not in original


def test_multidomain_leakage_invariants():
    corpus = Path(__file__).resolve().parents[1] / "data/research_corpus/multidomain_v2"
    if not corpus.is_dir():
        pytest.skip("Local multidomain_v2 corpus is absent")
    audit = json.loads((corpus / "audit_report.json").read_text(encoding="utf-8"))
    assert audit["all_checks_passed"] is True
    for check in ("sha256_overlap", "dhash_near_dup_overlap", "merchant_overlap_train_test",
                  "merchant_overlap_train_val", "merchant_overlap_val_test", "cord_in_sealed_test"):
        assert audit[check] == 0, check
