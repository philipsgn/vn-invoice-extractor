"""Regressions for representation bugs observed after the FP32 rollout.

These checks do not claim OCR/model accuracy on the synthetic invoice images.
"""
import copy
import json
from pathlib import Path

import pytest

from app import _flatten_result, _normalize_vat_rate, stage5_format
from src.rules.column_table_extractor import ColumnTableExtractor
from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner


@pytest.mark.parametrize(
    "field, expected",
    [
        ({"value": "KCT", "confidence": 0.96}, "KCT"),
        ({"value": "0%", "confidence": 0.91}, "0"),
        ({"value": None, "confidence": 0.96}, None),
    ],
)
def test_vat_normalization_never_uses_confidence_as_rate(field, expected):
    assert _normalize_vat_rate(field) == expected


def test_item_bbox_survives_formatting_and_flattening():
    box = [105, 616, 959, 651]
    result = {
        "invoice": {"number": "0000205", "vat_rate": {"value": "KCT", "confidence": 0.96}},
        "items": [{
            "name": {"value": "Documented item", "confidence": 0.94},
            "quantity": {"value": 1, "confidence": 0.95},
            "unit_price": {"value": 8500000, "confidence": 0.95},
            "total": {"value": 8500000, "confidence": 0.95},
            "vat_rate": {"value": "KCT", "confidence": 0.90},
            "bbox": box,
        }],
    }
    formatted = stage5_format(copy.deepcopy(result), "fixture.jpg", 1)
    assert formatted["items"][0]["bbox"] == box
    assert formatted["invoice"]["vat_rate"] == "KCT"
    assert formatted["items"][0]["vat_rate"] == "KCT"
    flattened = _flatten_result(formatted, "fixture.jpg")
    assert flattened["line_items"][0]["bbox"] == box
    assert flattened["line_items"][0]["description"] == "Documented item"


def test_flatten_preserves_bbox_from_already_formatted_worker_result():
    result = {
        "items": [{"name": "Documented item", "quantity": 1,
                   "unit_price": 10, "total": 10, "bbox": [10, 20, 30, 40]}],
    }
    assert _flatten_result(result, "fixture.jpg")["line_items"][0]["bbox"] == [10, 20, 30, 40]


@pytest.mark.parametrize("index, unit, quantity, price, net, tax, gross", [
    (0, "Thùng", 3, 1000000, 3000000, 300000, 3300000),
    (1, "Cái", 1, 9454545, 9454545, 945455, 10400000),
])
def test_captured_ocr_multiline_headers_and_item_cells(index, unit, quantity, price, net, tax, gross):
    """Captured OCR, not a fixture-backed production extraction shortcut."""
    samples = json.loads((Path(__file__).parent / "fixtures" / "fp32_ocr_tokens.json").read_text(encoding="utf-8"))
    sample = samples[index]
    heur = HeuristicAnchorRefiner.refine_all(sample["words"], sample["boxes"])
    assert heur["y_table_bottom"] > heur["y_table_top"] + 100
    items = ColumnTableExtractor.extract_items(sample["words"], sample["boxes"])
    assert len(items) == 1
    item = items[0]
    assert item["unit"]["value"] == unit
    assert item["quantity"]["value"] == quantity
    assert item["unit_price"]["value"] == price
    assert item["total"]["value"] == net
    assert item["line_tax"]["value"] == tax
    assert item["row_total"]["value"] == gross
    if index == 0:
        assert item["name"]["value"] == "Giấy in Double A A4 80gsm & Bút bi Thiên Long"
        assert heur["buyer_name"] == "CÔNG TY CỔ PHẦN THƯƠNG MẠI AN PHÁT"
        assert heur["seller_tax_id"] == "0312345678"
        assert heur["payment_method"] == "Tiền mặt / TM"
        assert heur["invoice_type"] == "HOA_DON_GTGT"
    else:
        # OCR dropped a seller digit; do not promote buyer identity to seller.
        assert heur["seller_tax_id"] is None
        assert heur["buyer_tax_id"] == "0109876543"
