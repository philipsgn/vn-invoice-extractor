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

    # P1-06: vendor_tax_id alias mismatch (two Mod-11-valid MSTs) with seller_tax_id from Tier 2 MUST raise conflict
    alias_t1 = {
        "vendor_tax_id": "0100108656",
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


def test_phase1_mst_mod11_discount_warning_ledger_fp16_and_roi():
    import types
    from PIL import Image
    from src.extractors.hybrid_cascaded_extractor import (
        HybridCascadedExtractor,
        merge_tier1_and_tier2,
        should_trigger_tier2,
    )
    from src.extractors.vlm_challenger import (
        _select_cuda_dtype,
        crop_seller_mst_roi,
        parse_vlm_json_response,
        validate_vn_mst,
        verify_vlm_output,
    )

    # 1. Vietnamese MST Mod-11 & structural validation
    assert validate_vn_mst("0000000003") == (False, "INVALID_SELLER_MST_CHECKSUM")
    assert validate_vn_mst("0302999430") == (False, "INVALID_SELLER_MST_CHECKSUM")
    assert validate_vn_mst("0302994301") == (True, None)
    assert validate_vn_mst("0103704745-001") == (True, None)
    assert validate_vn_mst("0100108656") == (True, None)
    assert validate_vn_mst("025101076547") == (False, "INVALID_SELLER_MST_FORMAT")
    assert validate_vn_mst("0103704745-000") == (False, "INVALID_SELLER_MST_FORMAT")
    assert validate_vn_mst("") == (False, "MISSING_SELLER_MST")

    # 2. Adjustment-aware verify_vlm_output (0003-style reduction -20,910 VND)
    raw_with_ev = json.dumps({
        "invoice_number": "00000330",
        "seller_tax_id": "0103704745-001",
        "subtotal": 8285000,
        "discount_amount": 20910,
        "discount_evidence": "Giảm trừ 20.910đ",
        "vat_rate": "0%",
        "vat_amount": 0,
        "total_amount": 8264090,
        "line_items": [{"description": "Combo", "total": 8285000}],
    })
    parsed_ok = parse_vlm_json_response(raw_with_ev)
    verif_ok = verify_vlm_output(parsed_ok, is_b2b=True)
    assert verif_ok["passed_hard_rules"] is True
    assert verif_ok["arithmetic_ok"] is True

    raw_no_ev = json.dumps({
        "invoice_number": "00000330",
        "seller_tax_id": "0103704745-001",
        "subtotal": 8285000,
        "discount_amount": 20910,
        "discount_evidence": "",
        "vat_rate": "0%",
        "vat_amount": 0,
        "total_amount": 8264090,
        "line_items": [{"description": "Combo", "total": 8285000}],
    })
    verif_no_ev = verify_vlm_output(parse_vlm_json_response(raw_no_ev), is_b2b=True)
    assert "UNVERIFIED_DISCOUNT_CLAIM" in verif_no_ev["warnings"]
    assert verif_no_ev["passed_hard_rules"] is False

    # Negative / malformed discount fails closed
    parsed_neg = parse_vlm_json_response(json.dumps({"total_amount": 100000, "discount_amount": -500}))
    assert parsed_neg["discount_amount"] is None
    assert "UNVERIFIED_DISCOUNT_CLAIM" in verify_vlm_output(parsed_neg, is_b2b=False)["warnings"]

    # 3. should_trigger_tier2 catches 0000000003 and 0302999430 via Mod-11 checksum
    trig_03, reasons_03 = should_trigger_tier2({
        "fields": {"invoice_number": "00000330", "seller_tax_id": "0000000003", "subtotal": 8285000, "vat_amount": 0, "total_amount": 8285000},
    }, is_b2b=True)
    assert trig_03 is True and "INVALID_SELLER_MST_CHECKSUM" in reasons_03

    trig_11, reasons_11 = should_trigger_tier2({
        "fields": {"invoice_number": "00027568", "seller_tax_id": "0302999430", "subtotal": 1297335, "vat_amount": 103787, "total_amount": 1401122},
    }, is_b2b=True)
    assert trig_11 is True and "INVALID_SELLER_MST_CHECKSUM" in reasons_11

    # 4. Merger reconciles 0003-style discount AND upgrades bad MST cleanly
    t1_0003 = {
        "fields": {
            "invoice_number": "00000330",
            "seller_tax_id": "0000000003",
            "subtotal": 8285000,
            "vat_amount": 0,
            "total_amount": 8285000,
            "line_items": [{"description": "Combo", "total": 8285000}],
        }
    }
    merged_0003 = merge_tier1_and_tier2(t1_0003, {"fields": parsed_ok}, ocr_tokens=[], is_b2b=True)
    assert merged_0003["fields"]["seller_tax_id"] == "0103704745-001"
    assert merged_0003["fields"]["total_amount"] == 8264090.0
    assert merged_0003["fields"]["discount_amount"] == 20910.0
    assert merged_0003["final_verification"]["passed_hard_rules"] is True

    # 5. Merger preserves TABLE_NUMERIC_CONFLICT when T2 fails MST (0011-style) -> passed_hard_rules=False
    t1_0011 = {
        "fields": {
            "invoice_number": "00027568",
            "seller_tax_id": "0302999430",
            "subtotal": 1297335,
            "vat_amount": 103787,
            "total_amount": 1401122,
        },
        "quality_assessment": {"reason_codes": ["TABLE_NUMERIC_CONFLICT"]},
    }
    t2_0011 = {
        "fields": {
            "_parse_ok": True,
            "invoice_number": "00027568",
            "seller_tax_id": "025101076547",  # bank account 12-digit!
            "subtotal": 1297335,
            "vat_amount": 103787,
            "total_amount": 1401122,
        }
    }
    merged_0011 = merge_tier1_and_tier2(t1_0011, t2_0011, ocr_tokens=[], is_b2b=True)
    assert "TABLE_NUMERIC_CONFLICT" in merged_0011["final_verification"]["warnings"]
    assert merged_0011["final_verification"]["passed_hard_rules"] is False
    assert merged_0011["requires_human_review"] is True

    # Non-triggered / unavailable-Tier-2 path also enforces warning ledger
    hyb_no_t2 = HybridCascadedExtractor(_FakeTier1Extractor(t1_0011), tier2_extractor=None, is_b2b=True)
    out_no_t2 = hyb_no_t2.extract(Image.new("RGB", (200, 200), "white"), [])
    assert "TABLE_NUMERIC_CONFLICT" in out_no_t2["final_verification"]["warnings"]
    assert out_no_t2["final_verification"]["passed_hard_rules"] is False

    # 6. _select_cuda_dtype chooses fp16 on Turing T4 (CC 7.5) even if is_bf16_supported()=True
    def _mock_torch(cap):
        return types.SimpleNamespace(
            float16="fp16",
            bfloat16="bf16",
            cuda=types.SimpleNamespace(
                get_device_capability=lambda _idx=0: cap,
                is_bf16_supported=lambda: True,
            ),
        )

    assert _select_cuda_dtype(_mock_torch((7, 5))) == "fp16"
    assert _select_cuda_dtype(_mock_torch((8, 0))) == "bf16"

    # 7. crop_seller_mst_roi crops around seller anchor and strictly clamps away from adjacent bank/buyer tokens
    img = Image.new("RGB", (1000, 1400), "white")
    roi_tokens = [
        {"text": "Đơn vị bán hàng: CÔNG TY A", "bbox": [50, 100, 500, 130]},
        {"text": "Mã số thuế: 0302994301", "bbox": [50, 135, 380, 165]},
        {"text": "Số tài khoản: 025101076547", "bbox": [50, 172, 420, 195]},  # closely adjacent!
        {"text": "Người mua hàng: CÔNG TY B", "bbox": [50, 340, 500, 370]},
        {"text": "Mã số thuế: 0100108656", "bbox": [50, 375, 380, 405]},
    ]
    crop = crop_seller_mst_roi(img, roi_tokens)
    assert crop is not None
    # Verify exact pixel height stays strictly above bank-account y1 (172/1000*1400=240px -> clamped <=238px)
    py1_est = max(0, int(0.100 * 1400) - 45)
    assert crop.size[0] > 0 and crop.size[1] > 0
    assert py1_est + crop.size[1] <= int(0.172 * 1400) - 2

    # 8. Round 2 regressions: boolean/contradictory discount evidence, Unicode full-width MST,
    #    multi-list warning ledger union, and preserving valid Tier 1 discounted total
    parsed_bool_ev = parse_vlm_json_response(json.dumps({
        "seller_tax_id": "0103704745-001", "subtotal": 8285000, "discount_amount": 20910,
        "discount_evidence": True, "vat_rate": "0%", "vat_amount": 0, "total_amount": 8264090,
    }))
    assert parsed_bool_ev["discount_evidence"] == ""
    assert "UNVERIFIED_DISCOUNT_CLAIM" in verify_vlm_output(parsed_bool_ev, is_b2b=True)["warnings"]

    parsed_wrong_ev = parse_vlm_json_response(json.dumps({
        "seller_tax_id": "0103704745-001", "subtotal": 8285000, "discount_amount": 20910,
        "discount_evidence": "Giảm 90.000", "vat_rate": "0%", "vat_amount": 0, "total_amount": 8264090,
    }))
    assert "UNVERIFIED_DISCOUNT_CLAIM" in verify_vlm_output(parsed_wrong_ev, is_b2b=True)["warnings"]

    # Full-width Unicode digits MUST fail ASCII MST validation
    assert validate_vn_mst("０００００００００３") == (False, "INVALID_SELLER_MST_FORMAT")
    assert validate_vn_mst("0103704745-０００") == (False, "INVALID_SELLER_MST_FORMAT")

    # Multi-list quality_assessment MUST union reason_codes + flags + warnings
    multi_qa_t1 = {
        "fields": {"invoice_number": "00027568", "seller_tax_id": "0302994301", "subtotal": 100000, "vat_amount": 10000, "total_amount": 110000},
        "quality_assessment": {"reason_codes": ["OCR_CONFIDENCE_UNAVAILABLE"], "flags": ["TABLE_NUMERIC_CONFLICT"]},
    }
    trig_mq, r_mq = should_trigger_tier2(multi_qa_t1, is_b2b=True)
    assert trig_mq is True and "TABLE_NUMERIC_CONFLICT" in r_mq
    merged_mq = merge_tier1_and_tier2(multi_qa_t1, t2_0011, ocr_tokens=[], is_b2b=True)
    assert "TABLE_NUMERIC_CONFLICT" in merged_mq["final_verification"]["warnings"]
    assert merged_mq["final_verification"]["passed_hard_rules"] is False

    # Valid discounted Tier 1 (8,285,000 - 20,910 = 8,264,090) MUST NOT be overwritten by unadjusted Tier 2
    t1_disc_valid = {
        "fields": {
            "invoice_number": "00000330",
            "seller_tax_id": "0103704745-001",
            "subtotal": 8285000,
            "discount_amount": 20910,
            "discount_evidence": "Giảm trừ 20.910đ",
            "vat_rate": "0%",
            "vat_amount": 0,
            "total_amount": 8264090,
        }
    }
    assert should_trigger_tier2(t1_disc_valid, is_b2b=True) == (False, [])
    t2_unadj_bad_mst = {
        "fields": {
            "_parse_ok": True, "invoice_number": "00000330", "seller_tax_id": "0000000003",
            "subtotal": 8285000, "vat_rate": "0%", "vat_amount": 0, "total_amount": 8285000,
        }
    }
    merged_keep = merge_tier1_and_tier2(t1_disc_valid, t2_unadj_bad_mst, ocr_tokens=[], is_b2b=True)
    assert merged_keep["fields"]["total_amount"] == 8264090
    assert merged_keep["fields"]["discount_amount"] == 20910
    assert "total_amount" in merged_keep["tier_conflict_fields"]

    # 9. Round 3/4 adversarial regressions: shipping-fee decoy, negation, multiline/period decoy, double-discount, sandwiched ROI exclusion
    for bad_ev in (
        "Giảm 90.000, phí vận chuyển 20.910",
        "Không giảm 20.910",
        "Không áp dụng giảm 20.910",
        "Không CK 20.910",
        "Giảm\nPhí vận chuyển 20.910",
        "Giảm. Phí vận chuyển 20.910",
        "Giảm 20.910%",
        "Giảm 20.9100",
        "Giảm 20.910 000đ",
    ):
        parsed_adv = parse_vlm_json_response(json.dumps({
            "seller_tax_id": "0103704745-001", "subtotal": 8285000, "discount_amount": 20910,
            "discount_evidence": bad_ev, "vat_rate": "0%", "vat_amount": 0, "total_amount": 8264090,
        }))
        assert "UNVERIFIED_DISCOUNT_CLAIM" in verify_vlm_output(parsed_adv, is_b2b=True)["warnings"]

    t2_double_disc = {
        "fields": {
            "_parse_ok": True, "invoice_number": "00000330", "seller_tax_id": "0103704745-001",
            "subtotal": 8264090, "discount_amount": 20910, "discount_evidence": "Giảm trừ 20.910đ",
            "vat_rate": "0%", "vat_amount": 0, "total_amount": 8243180,
        }
    }
    merged_no_dd = merge_tier1_and_tier2(t1_disc_valid, t2_double_disc, ocr_tokens=[], is_b2b=True)
    assert merged_no_dd["fields"]["total_amount"] == 8264090
    assert "total_amount" in merged_no_dd["tier_conflict_fields"]

    # Double-discount MUST ALSO be blocked when Tier 1 has discount_amount > 0 with EMPTY discount_evidence!
    t1_disc_no_ev = {
        "fields": dict(t1_disc_valid["fields"], discount_evidence=""),
    }
    merged_no_dd_ev = merge_tier1_and_tier2(t1_disc_no_ev, t2_double_disc, ocr_tokens=[], is_b2b=True)
    assert merged_no_dd_ev["fields"]["total_amount"] == 8264090
    assert "total_amount" in merged_no_dd_ev["tier_conflict_fields"]

    # Double-discount conflict MUST ALSO be recorded when Tier 2 itself has invalid/empty evidence
    t2_double_bad_ev = {
        "fields": dict(t2_double_disc["fields"], discount_evidence=""),
    }
    merged_no_dd_t2bad = merge_tier1_and_tier2(t1_disc_valid, t2_double_bad_ev, ocr_tokens=[], is_b2b=True)
    assert merged_no_dd_t2bad["fields"]["total_amount"] == 8264090
    assert "total_amount" in merged_no_dd_t2bad["tier_conflict_fields"]

    for ex_label in ("Người mua: B", "Số tài khoản: 123456", "VNPT invoice"):
        sandwiched = [
            {"text": "Đơn vị bán hàng: A", "bbox": [50, 100, 500, 120]},
            {"text": ex_label, "bbox": [50, 155, 450, 175]},
            {"text": "Mã số thuế: 0302994301", "bbox": [50, 200, 400, 220]},
        ]
        assert crop_seller_mst_roi(img, sandwiched) is None


def test_phase2_compact_7b_nf4_bench_builder_and_shootout_notebook(tmp_path):
    from scripts.research.build_vnextract_bench_v1 import build_bench_v1
    from src.extractors.vlm_challenger import (
        SUPPORTED_VLM_MODELS,
        VN_INVOICE_COMPACT_HEADER_PROMPT,
        VLMChallengerExtractor,
    )

    # 1. Qwen2.5-VL-7B allowlisted, compact prompt used, zero eager bitsandbytes/torch imports
    assert "Qwen/Qwen2.5-VL-7B-Instruct" in SUPPORTED_VLM_MODELS
    seen_prompts = []

    def _cap(_img, prompt):
        seen_prompts.append(prompt)
        return json.dumps({
            "invoice_number": "00001", "seller_tax_id": "0302994301",
            "subtotal": 100000, "vat_amount": 10000, "total_amount": 110000,
        })

    vlm_c = VLMChallengerExtractor(
        model_name="Qwen/Qwen2.5-VL-7B-Instruct",
        generate_fn=_cap,
        load_in_4bit=True,
        compact_mode=True,
    )
    out_c = vlm_c.extract(Image.new("RGB", (100, 100), "white"), [])
    assert seen_prompts[0] == VN_INVOICE_COMPACT_HEADER_PROMPT
    assert out_c["compact_mode"] is True and out_c["load_in_4bit"] is False  # generate_fn did NOT load CUDA NF4
    assert out_c["requires_human_review"] is True

    forbidden = {"torch", "transformers", "bitsandbytes", "cv2", "qwen_vl_utils"}
    tree = ast.parse((PROJECT_ROOT / "src/extractors/vlm_challenger.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden

    # 2. build_bench_v1 deterministic, rejects synthetic, excludes R2 families, flags Mod-11 & merchant overlap
    cdir = tmp_path / "corpus"
    (cdir / "imgs").mkdir(parents=True)
    for name in ("f1.jpg", "f2.jpg", "r1.jpg", "r2.jpg", "r3.jpg", "tr.jpg"):
        (cdir / "imgs" / name).write_bytes(b"img")

    def _w(path, rows):
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    _w(cdir / "train.jsonl", [
        {"id": "f1", "sha256": "s1", "layout_cohort": "vn_vat_b2b", "image_relpath": "imgs/f1.jpg", "gt_parse": {"MST": "4201626883", "SoHoaDon": "1", "TongTienAVAT": 100}},
        {"id": "tr1", "sha256": "str", "layout_cohort": "vn_retail_receipt", "image_relpath": "imgs/tr.jpg", "gt_parse": {"SELLER": "Shop A", "TOTAL_COST": 50000}},
    ])
    _w(cdir / "val.jsonl", [
        {"id": "f2", "sha256": "s2", "layout_cohort": "vn_sales_einvoice", "image_relpath": "imgs/f2.jpg", "gt_parse": {"MST": "0302994301", "SoHoaDon": "2", "TongTienAVAT": 200}},
    ])
    _w(cdir / "sealed_test.jsonl", [
        {"id": "r1_old", "sha256": "sr1", "source_family_id": "fam_old", "layout_cohort": "vn_retail_receipt", "image_relpath": "imgs/r1.jpg", "gt_parse": {"SELLER": "Old Shop", "TOTAL_COST": 10000}},
        {"id": "r2_seen", "sha256": "sr2", "source_family_id": "fam_a", "layout_cohort": "vn_retail_receipt", "image_relpath": "imgs/r2.jpg", "gt_parse": {"SELLER": "Shop A", "TOTAL_COST": 20000}},
        {"id": "r3_new", "sha256": "sr3", "source_family_id": "fam_b", "layout_cohort": "vn_retail_receipt", "image_relpath": "imgs/r3.jpg", "gt_parse": {"SELLER": "New Cafe", "TOTAL_COST": 30000}},
    ])
    (cdir / "baseline_r2_report.json").write_text(json.dumps({"samples": [{"id": "r1_old"}]}), encoding="utf-8")

    res1 = build_bench_v1(cdir, n_retail=2, seed=123)
    res2 = build_bench_v1(cdir, n_retail=2, seed=123)
    assert [r["id"] for r in res1["records"]] == [r["id"] for r in res2["records"]]
    ids = {r["id"] for r in res1["records"]}
    assert ids == {"f1", "f2", "r2_seen", "r3_new"}
    assert res1["summary"]["formal_mst_mod11_fail_ids"] == ["f1"]
    assert res1["summary"]["r2_excluded_retail_families"] == 1
    assert res1["summary"]["retail_merchant_in_train_count"] == 1
    assert res1["summary"]["retail_merchant_novel_count"] == 1

    # Missing R2 baseline report MUST fail closed by default
    (cdir / "baseline_r2_report.json").unlink()
    try:
        build_bench_v1(cdir, n_retail=2, seed=123)
        raise AssertionError("Expected FileNotFoundError when baseline_r2_report.json is missing")
    except FileNotFoundError:
        pass
    (cdir / "baseline_r2_report.json").write_text(json.dumps({"samples": [{"id": "r1_old"}]}), encoding="utf-8")

    # Synthetic record (True, 1, "true") MUST be rejected
    for bad_flag in (True, 1, "true"):
        _w(cdir / "val.jsonl", [{"id": "bad", "is_synthetic": bad_flag, "layout_cohort": "vn_vat_b2b", "image_relpath": "imgs/f2.jpg"}])
        try:
            build_bench_v1(cdir, n_retail=2, seed=123)
            raise AssertionError(f"Expected ValueError for is_synthetic={bad_flag!r}")
        except ValueError:
            pass

    # 3. Phase 2 shootout notebook validity, cell IDs, slug-constrained resolver, and model matrix
    nb_path = PROJECT_ROOT / "kaggle" / "benchmark_phase2_shootout.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4 and nb["nbformat_minor"] == 5
    assert [c["id"] for c in nb["cells"]] == [f"cell-{i}" for i in range(6)]
    all_src = "\n".join("".join(c.get("source", [])) for c in nb["cells"])
    assert "cand.name == slug" in all_src
    assert "Ambiguous Kaggle dataset" in all_src
    assert "Qwen/Qwen2.5-VL-7B-Instruct" in all_src
    assert "PaddlePaddle/PaddleOCR-VL" in all_src
    assert "vn_vat_b2b_mod11_clean" in all_src
    assert "is_syn is not False" in all_src
    assert "is_relative_to(bench_root)" in all_src
    assert "'all_failed'" in all_src and "'partial_error'" in all_src
    assert "_loaded_in_4bit" in all_src
