# -*- coding: utf-8 -*-
"""Unit tests for Phase R3 VLM Challenger & Phase R4 Hybrid 2-Tier Cascaded Extractor."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
from typing import Any, Dict, List

import pytest
from PIL import Image

from src.extractors.hybrid_cascaded_extractor import (
    HybridCascadedExtractor,
    merge_tier1_and_tier2,
    should_trigger_tier2,
)
from src.extractors.vlm_challenger import (
    VLMChallengerExtractor,
    _normalize_date,
    _normalize_vat_rate,
    _parse_money,
    ground_fields_to_ocr_bboxes,
    parse_vlm_json_response,
    verify_vlm_output,
)
from src.models.base_extractor import BaseExtractor

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class _FakeTier1Extractor(BaseExtractor):
    def __init__(self, payload: Dict[str, Any]):
        super().__init__(model_name="fake_tier1", device="cpu")
        self.payload = payload
        self.is_ready = True

    def load(self, weights_path=None) -> bool:
        return True

    def extract(self, image: Image.Image, ocr_tokens: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.payload


def test_parse_vlm_json_markdown_kct_vs_zero_and_strict_money():
    raw = """Dưới đây là kết quả:
```json
{
  "invoice_type": "HOA_DON_GTGT",
  "invoice_symbol": "1C24TAA",
  "invoice_number": "00006739",
  "invoice_date": "12.10.2024",
  "seller_name": "Công ty ABC",
  "seller_tax_id": "0109465451",
  "subtotal": "11.152.000",
  "vat_rate": "KCT",
  "vat_amount": 0,
  "total_amount": "11.152.000",
  "line_items": [{"description": "Dịch vụ đào tạo", "quantity": 1, "unit_price": "11.152.000", "vat_rate": "KCT", "total": "11.152.000"}]
}
```"""
    parsed = parse_vlm_json_response(raw)
    assert parsed["_parse_ok"] is True
    assert parsed["invoice_date"] == "12/10/2024"
    assert parsed["vat_rate"] == "KCT"
    assert parsed["vat_treatment"] == "KCT"
    assert parsed["total_amount"] == 11152000.0
    verif = verify_vlm_output(parsed)
    assert verif["passed_hard_rules"] is True
    assert verif["arithmetic_status"] == "PASS"
    assert verif["requires_human_review"] is True

    # P1-04: "không chịu thuế", "0,0%", and mixed "KCT,0%" handled cleanly
    assert _normalize_vat_rate("không chịu thuế") == ("KCT", "KCT")
    assert _normalize_vat_rate("0,0%") == ("0%", "ZERO_RATE")
    assert _normalize_vat_rate("KCT,0%") == ("KCT,0%", "MIXED")
    assert _normalize_vat_rate("8%,10%") == ("8%,10%", "MIXED")
    assert _normalize_vat_rate("abc%") == ("UNKNOWN", "UNKNOWN")

    # P1-03: strict money parser rejects non-monetary expressions, scientific notation, overflow
    for bad_m in ("1+100000", "1e6", "2x500", "(100)", "NaN", "Inf", 10**25):
        assert _parse_money(bad_m) is None

    # P3-01: impossible calendar date rejected
    assert _normalize_date("31/02/2025") == ""
    assert _normalize_date("29/02/2024") == "29/02/2024"


def test_verify_vlm_output_fail_closed_and_ambiguous_grounding():
    # P1-01: total_amount alone with missing subtotal/VAT/MST MUST fail closed as UNVERIFIED
    only_tot = parse_vlm_json_response('{"total_amount": 99999999}')
    v_unv = verify_vlm_output(only_tot, is_b2b=True)
    assert v_unv["passed_hard_rules"] is False
    assert v_unv["arithmetic_ok"] is False
    assert v_unv["arithmetic_status"] == "UNVERIFIED"
    assert v_unv["requires_human_review"] is True

    # P1-02: KCT with positive VAT > 0 MUST fail even if subtotal + vat == total
    kct_bad = parse_vlm_json_response(
        '{"seller_tax_id":"0312479363","vat_rate":"KCT","subtotal":10000,"vat_amount":2000,"total_amount":12000}'
    )
    vk = verify_vlm_output(kct_bad)
    assert vk["passed_hard_rules"] is False
    assert "VAT_TREATMENT_MISMATCH" in vk["warnings"]

    # P1-02: line-item sum mismatch blocks hard pass
    li_bad = parse_vlm_json_response(
        '{"seller_tax_id":"0312479363","subtotal":100000,"vat_amount":10000,"total_amount":110000,'
        '"line_items":[{"description":"X","total":50000}]}'
    )
    vl = verify_vlm_output(li_bad)
    assert vl["passed_hard_rules"] is False
    assert "LINE_ITEMS_SUM_MISMATCH" in vl["warnings"]

    # P2-02: ambiguous/duplicate invoice number must abstain (NOT union unrelated boxes)
    good = parse_vlm_json_response(
        '{"seller_tax_id":"0302994301","invoice_number":"000012","invoice_date":"12/10/2024","subtotal":1297335,"vat_amount":103787,"total_amount":1401122}'
    )
    tokens_ambig = [
        {"text": "000012", "bbox": [1, 1, 50, 20]},
        {"text": "000012", "bbox": [500, 500, 600, 600]},
        {"text": "0302994301", "bbox": [10, 40, 120, 60]},
        {"text": "1.401.122", "bbox": [810, 780, 950, 805]},
        {"text": "bad", "bbox": [100, 100, 50, 20]},  # invalid inverted bbox ignored safely
    ]
    boxes = ground_fields_to_ocr_bboxes(good, tokens_ambig)
    assert "invoice_number" not in boxes  # abstained because ambiguous!
    assert boxes["seller_tax_id"] == [10, 40, 120, 60]
    assert boxes["total_amount"] == [810, 780, 950, 805]


def test_hybrid_router_merger_alias_conflict_stale_bbox_and_t2_exception():
    img = Image.new("RGB", (400, 600), (255, 255, 255))
    tokens = [{"text": "0302994301", "bbox": [20, 40, 140, 60]}]

    # Clean Tier 1 invoice -> MUST NOT call Tier 2 VLM
    clean_t1 = {
        "fields": {
            "invoice_number": "00161142",
            "vendor_tax_id": "0312479363",
            "net_amount": 42590000,
            "vat_amount": 0,
            "total_amount": 42590000,
        },
        "quality_assessment": {"reason_codes": []},
    }
    assert should_trigger_tier2(clean_t1, is_b2b=True) == (False, [])

    # P2-01: missing vat_amount on B2B taxable invoice MUST trigger Tier 2
    miss_vat_t1 = {
        "fields": {"invoice_number": "1", "seller_tax_id": "0312479363", "subtotal": 100000, "vat_amount": None, "total_amount": 100000}
    }
    trig, rcodes = should_trigger_tier2(miss_vat_t1, is_b2b=True)
    assert trig is True and "MISSING_VAT_AMOUNT" in rcodes

    # P1-06: vendor_tax_id alias mismatch with seller_tax_id from Tier 2 MUST raise conflict
    alias_t1 = {
        "vendor_tax_id": "0302999430",
        "invoice_number": "00027568",
        "subtotal": 1297335,
        "vat_amount": 103787,
        "total_amount": 1401122,
    }
    t2 = VLMChallengerExtractor(generate_fn=lambda _i, _p: json.dumps({
        "invoice_number": "00027568",
        "seller_tax_id": "0302994301",
        "subtotal": 1297335,
        "vat_amount": 103787,
        "total_amount": 1401122,
    }))
    merged_alias = merge_tier1_and_tier2(alias_t1, t2.extract(img, tokens), tokens)
    assert "seller_tax_id" in merged_alias["tier_conflict_fields"]
    assert merged_alias["requires_human_review"] is True

    # P2-03: stale Tier 1 bbox MUST be deleted when Tier 2 replaces a field without a new grounded bbox
    stale_t1 = {
        "fields": {"invoice_number": "00027568", "seller_tax_id": "", "subtotal": 1297335, "vat_amount": 103787, "total_amount": 1297335},
        "grounding_bboxes": {"total_amount": [1, 1, 99, 99]},  # old wrong subtotal bbox!
    }
    merged_stale = merge_tier1_and_tier2(stale_t1, t2.extract(img, tokens), tokens)
    assert merged_stale["fields"]["total_amount"] == 1401122.0
    assert "total_amount" not in merged_stale["grounding_bboxes"]  # stale bbox removed!
    assert merged_stale["grounding_bboxes"]["seller_tax_id"] == [20, 40, 140, 60]

    # P1-05: forged pre-attached verification dict is IGNORED — recomputed independently!
    forged_t2 = {
        "fields": {"_parse_ok": True, "seller_tax_id": "0302994301", "subtotal": 100, "vat_amount": 10, "total_amount": 99999999},
        "verification": {"passed_hard_rules": True, "arithmetic_ok": True, "seller_mst_ok": True},
    }
    merged_forged = merge_tier1_and_tier2(stale_t1, forged_t2, tokens)
    assert merged_forged["fields"]["total_amount"] == 1297335  # refused hallucinated 99999999!
    assert merged_forged["tier2_verification"]["arithmetic_ok"] is False

    # Runtime exception inside Tier 2 falls back cleanly with requires_human_review=True
    def _boom(_i, _p):
        raise RuntimeError("CUDA OOM")

    hyb_err = HybridCascadedExtractor(_FakeTier1Extractor(stale_t1), VLMChallengerExtractor(generate_fn=_boom), is_b2b=True)
    out_err = hyb_err.extract(img, tokens)
    assert out_err["engine"] == "hybrid_tier1_fallback_t2_error"
    assert out_err["requires_human_review"] is True


def test_vlm_notebook_valid_and_ast_zero_eager_heavy_imports():
    # P3-02: AST-level check across BOTH extractor modules
    forbidden = {"torch", "transformers", "cv2", "qwen_vl_utils"}
    for rel in ("src/extractors/vlm_challenger.py", "src/extractors/hybrid_cascaded_extractor.py"):
        tree = ast.parse((PROJECT_ROOT / rel).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, f"Eager import {alias.name} in {rel}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, f"Eager import {node.module} in {rel}"

    # P1-08: importing run_kie_benchmark must NOT force HF_HUB_OFFLINE=1
    prev_off = os.environ.pop("HF_HUB_OFFLINE", None)
    try:
        import importlib
        import scripts.research.run_kie_benchmark as rkb
        importlib.reload(rkb)
        assert os.environ.get("HF_HUB_OFFLINE") is None
    finally:
        if prev_off is not None:
            os.environ["HF_HUB_OFFLINE"] = prev_off

    # Notebook nbformat 4 validity + strict coverage check present
    nb_path = PROJECT_ROOT / "kaggle" / "benchmark_vlm_vs_layoutlmv3.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    joined = "\n".join("".join(c.get("source", [])) for c in nb["cells"])
    assert "Incomplete Tier 1 coverage" in joined
    assert "FORMAL_ONLY = True" in joined
    assert "PaddlePaddle/PaddleOCR-VL" in joined
    assert "tier1_fields" in joined
    assert "missing monetary keys" in joined


def test_round2_audit_regressions():
    from src.extractors.hybrid_cascaded_extractor import merge_tier1_and_tier2
    from src.extractors.vlm_challenger import VLMChallengerExtractor

    # 1. P1: merge_tier1_and_tier2 rejects Tier 2 monetary swap when LINE_ITEMS_SUM_MISMATCH fires
    t1_bad_math = {
        "fields": {
            "invoice_number": "000123",
            "seller_tax_id": "0302994301",
            "subtotal": 100000,
            "vat_amount": 10000,
            "total_amount": 100000,  # wrong (missing VAT)
        },
        "grounding_bboxes": {"total_amount": [10, 10, 50, 20]},
    }
    t2_bad_items = {
        "fields": {
            "_parse_ok": True,
            "invoice_number": "000123",
            "seller_tax_id": "0302994301",
            "subtotal": 100000,
            "vat_rate": "10%",
            "vat_amount": 10000,
            "total_amount": 110000,
            "line_items": [{"description": "Item A", "total": 999999}],  # mismatches subtotal/total
        }
    }
    merged_bad_items = merge_tier1_and_tier2(t1_bad_math, t2_bad_items, ocr_tokens=[], is_b2b=True)
    assert "LINE_ITEMS_SUM_MISMATCH" in merged_bad_items["tier2_verification"]["warnings"]
    assert "line_items" in merged_bad_items["tier_conflict_fields"]
    assert merged_bad_items["fields"]["total_amount"] == 100000
    assert merged_bad_items["final_verification"]["passed_hard_rules"] is False

    # 2. P2: atomic KCT swap clears stale Tier 1 vat_amount and its bbox
    t1_taxed = {
        "fields": {
            "invoice_number": "000456",
            "seller_tax_id": "0302994301",
            "subtotal": 200000,
            "vat_rate": "10%",
            "vat_amount": 100000,  # inconsistent: 200k + 100k != 200k
            "total_amount": 200000,
        },
        "grounding_bboxes": {"vat_amount": [5, 5, 40, 20], "total_amount": [10, 10, 50, 20]},
    }
    t2_kct = {
        "fields": {
            "_parse_ok": True,
            "invoice_number": "000456",
            "seller_tax_id": "0302994301",
            "subtotal": 200000,
            "vat_rate": "KCT",
            "vat_treatment": "KCT",
            "vat_amount": None,
            "total_amount": 200000,
        }
    }
    merged_kct = merge_tier1_and_tier2(t1_taxed, t2_kct, ocr_tokens=[], is_b2b=True)
    assert merged_kct["fields"]["vat_treatment"] == "KCT"
    assert merged_kct["fields"]["vat_amount"] is None
    assert "vat_amount" not in merged_kct["grounding_bboxes"]
    assert "total_amount" not in merged_kct["grounding_bboxes"]

    # 3. P2: weights_path allowlist enforced for non-existent / remote repo IDs
    vlm = VLMChallengerExtractor(model_name="Qwen/Qwen2.5-VL-3B-Instruct", device="cpu")
    try:
        vlm.load(weights_path="evil/untrusted-vlm")
        raise AssertionError("Expected ValueError for untrusted weights_path")
    except ValueError as exc:
        assert "Allowlist" in str(exc)

    # 4. P3: compound arithmetic + line_items mismatch STILL records 'line_items' in tier_conflict_fields
    t2_compound = {
        "fields": {
            "_parse_ok": True,
            "invoice_number": "000123",
            "seller_tax_id": "0302994301",
            "subtotal": 100000,
            "vat_rate": "10%",
            "vat_amount": 10000,
            "total_amount": 999999,  # arithmetic mismatch
            "line_items": [{"description": "Item A", "total": 500000}],  # line items mismatch too
        }
    }
    merged_compound = merge_tier1_and_tier2(t1_bad_math, t2_compound, ocr_tokens=[], is_b2b=True)
    assert "ARITHMETIC_MISMATCH" in merged_compound["tier2_verification"]["warnings"]
    assert "LINE_ITEMS_SUM_MISMATCH" in merged_compound["tier2_verification"]["warnings"]
    assert "line_items" in merged_compound["tier_conflict_fields"]
    assert merged_compound["fields"]["total_amount"] == 100000


def test_notebook_cell3_snapshot_contract_executable(tmp_path):
    from scripts.research.run_kie_benchmark import select_benchmark_subset, validate_sealed_test_records
    from src.extractors.hybrid_cascaded_extractor import should_trigger_tier2

    nb_path = PROJECT_ROOT / "kaggle" / "benchmark_vlm_vs_layoutlmv3.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    cell3_src = "".join(nb["cells"][3]["source"])

    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    records = [
        {"id": "vat_ok", "layout_cohort": "vn_vat_b2b", "split": "sealed_test", "is_synthetic": False},
        {"id": "vat_bad", "layout_cohort": "vn_vat_b2b", "split": "sealed_test", "is_synthetic": False},
    ]
    (corpus_dir / "sealed_test.jsonl").write_text(
        "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
    )

    def _base_report():
        return {
            "samples": [
                {
                    "id": "vat_ok",
                    "layout_cohort": "vn_vat_b2b",
                    "status": "ok",
                    "quality_flags": [],
                    "doc_tier": "",
                    "tier1_fields": {
                        "invoice_number": "00001",
                        "seller_tax_id": "0109465451",
                        "subtotal": 1000000.0,
                        "vat_amount": 80000.0,
                        "vat_rate": "8%",
                        "vat_treatment": "STANDARD",
                        "total_amount": 1080000.0,
                        "line_items": [],
                    },
                },
                {
                    "id": "vat_bad",
                    "layout_cohort": "vn_vat_b2b",
                    "status": "ok",
                    "quality_flags": ["TABLE_NUMERIC_CONFLICT"],
                    "doc_tier": "",
                    "tier1_fields": {
                        "invoice_number": "00002",
                        "seller_tax_id": "0302994301",
                        "subtotal": 500000.0,
                        "vat_amount": 50000.0,
                        "vat_rate": "10%",
                        "vat_treatment": "STANDARD",
                        "total_amount": 550000.0,
                        "line_items": [],
                    },
                },
            ]
        }

    def _run_cell3(rep_obj):
        rep_path = tmp_path / "tier1_report.json"
        rep_path.write_text(json.dumps(rep_obj), encoding="utf-8")
        ns = {
            "CORPUS_DIR": corpus_dir,
            "TIER1_REPORT_PATH": rep_path,
            "FORMAL_ONLY": True,
            "MAX_RETAIL": 0,
            "SEED": 42,
            "json": json,
            "validate_sealed_test_records": validate_sealed_test_records,
            "select_benchmark_subset": select_benchmark_subset,
        }
        exec(cell3_src, ns)
        return ns

    # Valid report passes and triggers Tier 2 selectively (1/2, not 2/2)
    ns = _run_cell3(_base_report())
    triggers = [should_trigger_tier2(ns["tier1_by_id"][r["id"]], is_b2b=True)[0] for r in records]
    assert triggers == [False, True]

    # Missing tier1_fields or ANY of the 6 formal keys MUST raise RuntimeError
    for key in ("tier1_fields", "subtotal", "vat_amount", "vat_rate", "vat_treatment", "total_amount", "line_items"):
        rep = _base_report()
        if key == "tier1_fields":
            del rep["samples"][0]["tier1_fields"]
        else:
            del rep["samples"][0]["tier1_fields"][key]
        try:
            _run_cell3(rep)
            raise AssertionError(f"Expected RuntimeError when '{key}' is missing")
        except RuntimeError:
            pass

    # Missing layout_cohort (alone or with vat_amount) and forged/mismatched layout_cohort MUST raise RuntimeError
    for case in ("missing_cohort_only", "missing_cohort_and_vat", "forged_retail_cohort"):
        rep = _base_report()
        if case == "missing_cohort_only":
            del rep["samples"][0]["layout_cohort"]
        elif case == "missing_cohort_and_vat":
            del rep["samples"][0]["layout_cohort"]
            del rep["samples"][0]["tier1_fields"]["vat_amount"]
        elif case == "forged_retail_cohort":
            rep["samples"][0]["layout_cohort"] = "vn_retail_receipt"
        try:
            _run_cell3(rep)
            raise AssertionError(f"Expected RuntimeError for case '{case}'")
        except RuntimeError:
            pass
