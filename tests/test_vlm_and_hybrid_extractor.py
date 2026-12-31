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


# ---------------------------------------------------------------------------
# Phase 2.1 — Controlled Resolution & Seller-Header Crop Ablation Tests
# ---------------------------------------------------------------------------

def test_build_qwen_image_size_valid_and_invalid():
    from src.extractors.vlm_challenger import DEFAULT_MIN_PIXELS, build_qwen_image_size

    cfg768 = build_qwen_image_size(768 * 28 * 28)
    assert cfg768 == {"shortest_edge": DEFAULT_MIN_PIXELS, "longest_edge": 768 * 28 * 28}
    cfg1280 = build_qwen_image_size(1280 * 28 * 28, min_pixels=4096)
    assert cfg1280 == {"shortest_edge": 4096, "longest_edge": 1280 * 28 * 28}

    with pytest.raises(ValueError):
        build_qwen_image_size(1000, min_pixels=0)
    with pytest.raises(ValueError):
        build_qwen_image_size(1000, min_pixels=2000)


def test_crop_seller_header_band_portrait_and_landscape():
    from src.extractors.vlm_challenger import crop_seller_header_band

    portrait = Image.new("RGB", (1000, 2000), color=(255, 255, 255))
    p_crop, p_meta = crop_seller_header_band(portrait)
    assert p_meta["layout"] == "portrait"
    assert p_crop.size == (1000, 600)
    assert p_meta["crop_box"] == [0, 0, 1000, 600]
    assert p_meta["orig_size"] == [1000, 2000]

    landscape = Image.new("RGB", (1600, 1000), color=(255, 255, 255))
    l_crop, l_meta = crop_seller_header_band(landscape)
    assert l_meta["layout"] == "landscape"
    assert l_crop.size == (1600, 400)
    assert l_meta["crop_box"] == [0, 0, 1600, 400]


def test_should_trigger_seller_header_crop_all_five_signals_and_no_blacklist():
    from src.extractors.vlm_challenger import should_trigger_seller_header_crop

    # 1. Valid clean seller MST 0100108656 (Traphaco as legitimate seller on 0010) MUST NOT trigger!
    clean_traphaco = {
        "seller_name": "Công ty Cổ phần Traphaco",
        "seller_tax_id": "0100108656",
        "buyer_name": "Công ty TNHH ABC",
        "buyer_tax_id": "0302994301",
    }
    trig, reasons = should_trigger_seller_header_crop(clean_traphaco)
    assert trig is False
    assert reasons == []

    # Signal 1: Missing or invalid Mod-11 MST
    trig, reasons = should_trigger_seller_header_crop({"seller_tax_id": "042197477"})
    assert trig is True and "MISSING_OR_INVALID_SELLER_MST" in reasons

    # Signal 2: Seller MST equals buyer MST
    trig, reasons = should_trigger_seller_header_crop({
        "seller_name": "Công ty Bán",
        "seller_tax_id": "0100108656",
        "buyer_name": "Công ty Mua",
        "buyer_tax_id": "0100108656",
    })
    assert trig is True and "SELLER_EQUALS_BUYER_MST" in reasons

    # Signal 3: Seller evidence conflicts with buyer name or explicit buyer role cue
    trig, reasons = should_trigger_seller_header_crop({
        "seller_name": "Công ty Cổ phần Traphaco",
        "seller_tax_id": "0100108656",
        "buyer_name": "Công ty Cổ phần Traphaco",
        "buyer_tax_id": "0302994301",
    })
    assert trig is True and "SELLER_EVIDENCE_CONFLICTS_BUYER" in reasons

    trig_cue, reasons_cue = should_trigger_seller_header_crop({
        "seller_name": "Người mua hàng: Công ty XYZ",
        "seller_tax_id": "0302994301",
    })
    assert trig_cue is True and "SELLER_EVIDENCE_CONFLICTS_BUYER" in reasons_cue

    # Signal 4: Branch cue with parent-only 10-digit MST
    trig_br, reasons_br = should_trigger_seller_header_crop({
        "seller_name": "Chi nhánh Hà Nội - Công ty TNHH ABC",
        "seller_tax_id": "0300450673",
    })
    assert trig_br is True and "BRANCH_CUE_WITH_PARENT_ONLY_MST" in reasons_br

    # Already having -030 branch suffix must NOT trigger branch signal
    trig_br_ok, reasons_br_ok = should_trigger_seller_header_crop({
        "seller_name": "Chi nhánh Hà Nội - Công ty TNHH ABC",
        "seller_tax_id": "0300450673-030",
    })
    assert trig_br_ok is False and reasons_br_ok == []

    # Signal 5: Software provider cue (e.g. FPT IS footer)
    trig_sw, reasons_sw = should_trigger_seller_header_crop({
        "seller_name": "Công ty TNHH Hệ thống Thông tin FPT",
        "seller_tax_id": "0104128565",
    })
    assert trig_sw is True and "SELLER_SOFTWARE_PROVIDER_CUE" in reasons_sw


def test_resolve_seller_header_crop_candidate_accept_conflict_reject_confirm():
    from src.extractors.vlm_challenger import resolve_seller_header_crop_candidate

    # Accept when original was invalid Mod-11 and crop is valid
    res_acc = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "042197477", "buyer_tax_id": "0100108656"},
        {"seller_tax_id": "0302994301", "seller_name": "Công ty Bán", "seller_evidence": "MST: 0302994301"},
        ["MISSING_OR_INVALID_SELLER_MST"],
    )
    assert res_acc["action"] == "accepted"
    assert res_acc["final_seller_tax_id"] == "0302994301"
    assert res_acc["requires_human_review"] is True

    # Accept branch upgrade when parent-only + branch cue
    res_br = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "0300450673", "buyer_tax_id": ""},
        {"seller_tax_id": "0300450673-030", "seller_name": "Chi nhánh HCM", "seller_evidence": "0300450673-030"},
        ["BRANCH_CUE_WITH_PARENT_ONLY_MST"],
    )
    assert res_br["action"] == "accepted"
    assert res_br["final_seller_tax_id"] == "0300450673-030"

    # Reject crop if it returns invalid MST, buyer MST, or software provider
    res_rej_buyer = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "042197477", "buyer_tax_id": "0100108656"},
        {"seller_tax_id": "0100108656", "seller_name": "Traphaco"},
        ["MISSING_OR_INVALID_SELLER_MST"],
    )
    assert res_rej_buyer["action"] == "rejected_crop"
    assert res_rej_buyer["final_seller_tax_id"] == "042197477"

    res_rej_sw = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "042197477", "buyer_tax_id": ""},
        {"seller_tax_id": "0104128565", "seller_name": "MISA meInvoice"},
        ["MISSING_OR_INVALID_SELLER_MST"],
    )
    assert res_rej_sw["action"] == "rejected_crop"

    # Confirm when crop agrees with original valid MST
    res_conf = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "0302994301", "buyer_tax_id": "0100108656"},
        {"seller_tax_id": "0302994301", "seller_name": "Công ty Bán"},
        ["SELLER_EVIDENCE_CONFLICTS_BUYER"],
    )
    assert res_conf["action"] == "confirmed"
    assert res_conf["final_seller_tax_id"] == "0302994301"

    # Flag conflict when two valid MSTs disagree without decisive role-error evidence
    res_cfl = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "0300450673", "buyer_tax_id": "0100108656"},
        {"seller_tax_id": "0302994301", "seller_name": "Công ty Khác"},
        ["BRANCH_CUE_WITH_PARENT_ONLY_MST"],
    )
    assert res_cfl["action"] == "flagged_conflict"
    assert res_cfl["final_seller_tax_id"] == "0300450673"
    assert res_cfl["candidates"] == ["0300450673", "0302994301"]
    assert res_cfl["requires_human_review"] is True


def test_set_image_resolution_mutates_processor_size_and_crop_uses_96_tokens():
    from types import SimpleNamespace
    from src.extractors.vlm_challenger import DEFAULT_MIN_PIXELS, VN_INVOICE_SELLER_HEADER_PROMPT

    seen: List[Dict[str, Any]] = []

    def _gen(img: Image.Image, prompt: str) -> str:
        seen.append({"size": img.size, "prompt": prompt})
        return json.dumps({
            "seller_name": "Công ty TNHH XYZ",
            "seller_tax_id": "0302994301",
            "seller_evidence": "MST: 0302994301",
        })

    vlm = VLMChallengerExtractor(
        model_name="Qwen/Qwen2.5-VL-7B-Instruct",
        generate_fn=_gen,
        max_pixels=768 * 28 * 28,
        compact_mode=True,
    )
    fake_img_proc = SimpleNamespace(
        size={"shortest_edge": DEFAULT_MIN_PIXELS, "longest_edge": 768 * 28 * 28},
        max_pixels=768 * 28 * 28,
        min_pixels=DEFAULT_MIN_PIXELS,
    )
    vlm._processor = SimpleNamespace(image_processor=fake_img_proc)

    new_cfg = vlm.set_image_resolution(1280 * 28 * 28)
    assert new_cfg == {"shortest_edge": DEFAULT_MIN_PIXELS, "longest_edge": 1280 * 28 * 28}
    assert fake_img_proc.size == new_cfg
    assert fake_img_proc.max_pixels == 1280 * 28 * 28

    doc = Image.new("RGB", (1000, 2000), color=(255, 255, 255))
    crop_out = vlm.extract_seller_header_crop(doc, max_pixels=768 * 28 * 28, max_new_tokens=96)
    assert crop_out["requires_human_review"] is True
    assert crop_out["fields"]["_parse_ok"] is True
    assert crop_out["fields"]["seller_tax_id"] == "0302994301"
    assert crop_out["inference_stats"]["max_new_tokens"] == 96
    assert crop_out["inference_stats"]["max_pixels"] == 768 * 28 * 28
    # Original resolution must be restored after crop call
    assert vlm.max_pixels == 1280 * 28 * 28
    assert fake_img_proc.size["longest_edge"] == 1280 * 28 * 28
    assert seen[-1]["size"] == (1000, 600)
    assert seen[-1]["prompt"] == VN_INVOICE_SELLER_HEADER_PROMPT


def test_vlm_challenger_has_no_eager_heavy_ml_imports_and_phase2_1_nb_valid():
    src_path = PROJECT_ROOT / "src" / "extractors" / "vlm_challenger.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    forbidden = {"torch", "transformers", "bitsandbytes", "cv2", "qwen_vl_utils"}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden

    nb_path = PROJECT_ROOT / "kaggle" / "benchmark_phase2_1_resolution_ablation.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4 and nb["nbformat_minor"] == 5
    assert [c["id"] for c in nb["cells"]] == [f"cell-{i}" for i in range(7)]
    all_src = "\n".join("".join(c.get("source", [])) for c in nb["cells"])
    assert "rcand in allowed_resolved_roots" in all_src
    assert "image_grid_thw" in all_src
    assert "hf_device_map" in all_src
    assert "ADJUDICATED_GT_OVERRIDES" in all_src
    assert "should_trigger_seller_header_crop" in all_src
    assert "GREEN_FREEZE_AND_WRITE_CV" in all_src


def test_phase2_1_h06_m01_m03_extractor_regressions():
    from src.extractors.vlm_challenger import (
        DEFAULT_MIN_PIXELS,
        parse_vlm_json_response,
        resolve_seller_header_crop_candidate,
        should_trigger_seller_header_crop,
    )

    # H-06 / HIGH-03: explicit buyer-role cue MUST be rejected even when original buyer MST is missing
    res_buyer_cue = resolve_seller_header_crop_candidate(
        {},
        {"seller_tax_id": "0100108656", "seller_evidence": "Người mua hàng: Traphaco"},
        ["MISSING_OR_INVALID_SELLER_MST"],
    )
    assert res_buyer_cue["action"] == "rejected_crop"
    assert res_buyer_cue["final_seller_tax_id"] == ""
    assert res_buyer_cue["requires_human_review"] is True

    # HIGH-03: noncanonical hyphenated buyer MST ('030-2994301' == '0302994301') MUST be rejected
    res_hyph_buyer = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "042197477", "buyer_tax_id": "0302994301"},
        {"seller_tax_id": "030-2994301", "seller_evidence": "MST: 030-2994301"},
        ["MISSING_OR_INVALID_SELLER_MST"],
    )
    assert res_hyph_buyer["action"] == "rejected_crop"

    # HIGH-03: junk punctuation '?', placeholder 'unknown', and contradictory buyer MST evidence MUST NOT authorize replacement
    from src.extractors.vlm_challenger import _canonical_mst_digits
    assert _canonical_mst_digits("030-2994301") == "0302994301"
    assert _canonical_mst_digits("030ABC2994301") == ""

    for bad_name, bad_ev, expected_action in (
        ("", "?", "flagged_conflict"),
        ("", "unknown", "flagged_conflict"),
        ("", "MST: unknown", "flagged_conflict"),
        ("", "MST: khong ro", "flagged_conflict"),
        ("MST: khong ro", "", "flagged_conflict"),
        ("Cong ty khong ro", "", "flagged_conflict"),
        ("", "Người bán hàng: unknown", "flagged_conflict"),
        ("Tên đơn vị bán hàng: không rõ", "", "flagged_conflict"),
        ("", "Tên người bán hàng: unknown", "flagged_conflict"),
        ("", "Tên đơn vị bán: không rõ", "flagged_conflict"),
        ("Họ và tên người bán hàng: không rõ", "", "flagged_conflict"),
        ("Công ty TNHH XYZ", "", "accepted"),
        ("", "MST: 0100108656", "rejected_crop"),
        ("", "MST: 010-0108656", "rejected_crop"),
        ("", "MST: 010 010 8656", "rejected_crop"),
        ("", "MST: 010  010 8656", "rejected_crop"),
        ("", "MST: 010 - 0108656", "rejected_crop"),
        ("", "MST: 010.010.8656", "rejected_crop"),
        ("", "MST: 010\u00a0010\u00a08656", "rejected_crop"),
    ):
        res_bad_ev = resolve_seller_header_crop_candidate(
            {"seller_tax_id": "0100108656", "buyer_tax_id": "0100108656"},
            {"seller_tax_id": "0302994301", "seller_name": bad_name, "seller_evidence": bad_ev},
            ["SELLER_EQUALS_BUYER_MST"],
        )
        assert res_bad_ev["action"] == expected_action, (bad_name, bad_ev, res_bad_ev)

    # HIGH-02: NF4 + real cuda:0 tensor placement check (works when hf_device_map is empty on single-GPU transformers 5.x)
    nb_r3 = json.loads((PROJECT_ROOT / "kaggle" / "benchmark_phase2_1_resolution_ablation.ipynb").read_text(encoding="utf-8"))
    c4_src = "".join(nb_r3["cells"][4]["source"])
    assert "model_quant_type == 'nf4'" in c4_src and "param_devices == ['cuda:0']" in c4_src
    start_idx = c4_src.index("model_4bit_confirmed =")
    end_idx = c4_src.index("model_commit_hash =")
    nf4_snip = c4_src[start_idx:end_idx]
    from types import SimpleNamespace as _NS
    for qcfg_val, dev_list, dmap, exp_valid in (
        ({"bnb_4bit_quant_type": "fp4"}, ["cuda:0"], {}, False),
        (None, ["cuda:0"], {}, False),
        ({"bnb_4bit_quant_type": "nf4"}, ["cpu"], {}, False),
        ({"bnb_4bit_quant_type": "nf4"}, ["cuda:0"], {}, True),
        ({"bnb_4bit_quant_type": "nf4"}, ["cuda:0"], {"": "0"}, True),
    ):
        _m = _NS(
            is_loaded_in_4bit=True,
            config=_NS(quantization_config=qcfg_val),
            parameters=lambda dl=dev_list: [_NS(device=d) for d in dl],
            buffers=lambda: [_NS(device="cuda:0")],
        )
        _ns_q: Dict[str, Any] = {
            "vlm": _NS(_loaded_in_4bit=True, _model=_m),
            "hf_device_map": dmap,
            "offload_targets": [],
        }
        exec(nf4_snip, _ns_q)
        assert _ns_q["gpu_nf4_valid"] is exp_valid, (qcfg_val, dev_list, dmap, _ns_q["gpu_nf4_valid"])

    # H-06: buyer-name conflict MUST be rejected
    res_buyer_name = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "042197477", "buyer_name": "Công ty Cổ phần Traphaco"},
        {"seller_tax_id": "0100108656", "seller_name": "Công ty Cổ phần Traphaco", "seller_evidence": "MST: 0100108656"},
        ["MISSING_OR_INVALID_SELLER_MST"],
    )
    assert res_buyer_name["action"] == "rejected_crop"

    # H-06: failed crop parse MUST be rejected
    res_parse_fail = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "042197477"},
        {"_parse_ok": False, "seller_tax_id": "0302994301", "seller_evidence": "MST: 0302994301"},
        ["MISSING_OR_INVALID_SELLER_MST"],
    )
    assert res_parse_fail["action"] == "rejected_crop"

    # H-06: overriding a valid MST without credible seller evidence must flag conflict
    res_no_ev = resolve_seller_header_crop_candidate(
        {"seller_tax_id": "0100108656", "buyer_tax_id": "0100108656"},
        {"seller_tax_id": "0302994301", "seller_name": "", "seller_evidence": ""},
        ["SELLER_EQUALS_BUYER_MST"],
    )
    assert res_no_ev["action"] == "flagged_conflict"
    assert res_no_ev["candidates"] == ["0100108656", "0302994301"]

    # M-03: parse_vlm_json_response preserves optional seller_evidence so trigger fires
    parsed = parse_vlm_json_response(
        json.dumps({"seller_tax_id": "0300450673", "seller_name": "ABC", "seller_evidence": "Chi nhánh Hà Nội"})
    )
    assert parsed["seller_evidence"] == "Chi nhánh Hà Nội"
    trig, reasons = should_trigger_seller_header_crop(parsed)
    assert trig is True and "BRANCH_CUE_WITH_PARENT_ONLY_MST" in reasons

    # M-01 / MEDIUM-01: read-only matching succeeds; read-only mismatched & partial-write-then-raise roll back cleanly
    from types import SimpleNamespace

    class _ReadOnlyMatchProc:
        def __init__(self):
            self.size = {"shortest_edge": DEFAULT_MIN_PIXELS, "longest_edge": 768 * 28 * 28}

        @property
        def max_pixels(self):
            return self.size["longest_edge"]

        @property
        def min_pixels(self):
            return self.size["shortest_edge"]

    class _ReadOnlyMismatchProc:
        def __init__(self):
            self.size = {"shortest_edge": DEFAULT_MIN_PIXELS, "longest_edge": 768 * 28 * 28}

        @property
        def max_pixels(self):
            return 999999

    class _PartialWriteBoomProc:
        def __init__(self):
            self.size = {"shortest_edge": DEFAULT_MIN_PIXELS, "longest_edge": 768 * 28 * 28}
            self._max_px = 768 * 28 * 28
            self.armed = True

        @property
        def max_pixels(self):
            return self._max_px

        @max_pixels.setter
        def max_pixels(self, val):
            self._max_px = val
            if self.armed:
                self.armed = False
                raise RuntimeError("partial write failure")

    vlm_ok = VLMChallengerExtractor(
        model_name="Qwen/Qwen2.5-VL-7B-Instruct",
        generate_fn=lambda img, p: "{}",
        max_pixels=768 * 28 * 28,
    )
    vlm_ok._processor = SimpleNamespace(image_processor=_ReadOnlyMatchProc())
    assert vlm_ok.set_image_resolution(1280 * 28 * 28)["longest_edge"] == 1280 * 28 * 28
    assert vlm_ok.max_pixels == 1280 * 28 * 28

    bad_proc = _ReadOnlyMismatchProc()
    vlm_bad = VLMChallengerExtractor(
        model_name="Qwen/Qwen2.5-VL-7B-Instruct",
        generate_fn=lambda img, p: "{}",
        max_pixels=768 * 28 * 28,
    )
    vlm_bad._processor = SimpleNamespace(image_processor=bad_proc)
    with pytest.raises(RuntimeError):
        vlm_bad.set_image_resolution(1280 * 28 * 28)
    assert vlm_bad.max_pixels == 768 * 28 * 28
    assert bad_proc.size["longest_edge"] == 768 * 28 * 28

    partial_proc = _PartialWriteBoomProc()
    vlm_part = VLMChallengerExtractor(
        model_name="Qwen/Qwen2.5-VL-7B-Instruct",
        generate_fn=lambda img, p: "{}",
        max_pixels=768 * 28 * 28,
    )
    vlm_part._processor = SimpleNamespace(image_processor=partial_proc)
    with pytest.raises(RuntimeError, match="partial write failure"):
        vlm_part.set_image_resolution(1280 * 28 * 28)
    assert vlm_part.max_pixels == 768 * 28 * 28
    assert partial_proc.size["longest_edge"] == 768 * 28 * 28
    assert partial_proc.max_pixels == 768 * 28 * 28

    # M-01: _run_model restores prior resolution even when generation raises
    def _boom(img, p):
        raise ValueError("synthetic boom")

    vlm_err = VLMChallengerExtractor(
        model_name="Qwen/Qwen2.5-VL-7B-Instruct",
        generate_fn=_boom,
        max_pixels=1280 * 28 * 28,
    )
    vlm_err._processor = SimpleNamespace(image_processor=_ReadOnlyMatchProc())
    vlm_err.set_image_resolution(1280 * 28 * 28)
    with pytest.raises(ValueError, match="synthetic boom"):
        vlm_err._run_model(Image.new("RGB", (200, 200)), "hi", max_pixels_override=768 * 28 * 28)
    assert vlm_err.max_pixels == 1280 * 28 * 28


def test_phase2_1_notebook_cell6_gate_and_cell2_resolver_executable(tmp_path: Path):
    import math
    import time
    from packaging.version import Version
    from scripts.research.run_kie_benchmark import extract_gt_canonical_fields, match_field_value
    from src.extractors.vlm_challenger import verify_vlm_output

    nb_path = PROJECT_ROOT / "kaggle" / "benchmark_phase2_1_resolution_ablation.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))

    # --- LOW-01: Verify Cell 1 _ver_ok rejects prereleases and enforces minimums ---
    cell1_src = "".join(nb["cells"][1]["source"])
    cell1_ast = ast.parse(cell1_src)
    ver_fn_nodes = [n for n in cell1_ast.body if isinstance(n, ast.FunctionDef) and n.name == "_ver_ok"]
    ns_c1: Dict[str, Any] = {"Version": Version}
    exec(compile(ast.Module(body=ver_fn_nodes, type_ignores=[]), "<cell-1>", "exec"), ns_c1)
    assert ns_c1["_ver_ok"]("4.51.3", "4.49.0", "5.23.0") is True
    assert ns_c1["_ver_ok"]("4.49.0rc1", "4.49.0", "5.23.0") is False
    assert ns_c1["_ver_ok"]("5.23.0", "4.49.0", "5.23.0") is False
    assert ns_c1["_ver_ok"]("0.33.0", "0.34.0") is False
    assert ns_c1["_ver_ok"]("0.45.2", "0.45.0") is True

    # --- HIGH-04 / M-06: Execute Cell 2 mount resolver (trusted canonical layouts only!) ---
    cell2_src = "".join(nb["cells"][2]["source"])
    cell2_ast = ast.parse(cell2_src)
    fn_nodes_c2 = [n for n in cell2_ast.body if isinstance(n, ast.FunctionDef) and n.name == "_resolve_input_dir"]
    ns_c2: Dict[str, Any] = {"Path": Path, "ALLOWED_OWNER": "phanphat"}
    exec(compile(ast.Module(body=fn_nodes_c2, type_ignores=[]), "<cell-2>", "exec"), ns_c2)
    resolve_fn = ns_c2["_resolve_input_dir"]

    # Unauthorized nested owner layout MUST NOT be accepted
    nested_bad = tmp_path / "other" / "nested" / "vnextract-research" / "src" / "extractors"
    nested_bad.mkdir(parents=True)
    (nested_bad / "vlm_challenger.py").write_text("# decoy", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        resolve_fn("vnextract-research", "src/extractors/vlm_challenger.py", input_root=tmp_path)

    # Wrong owner under datasets/ ignored; allowed owner resolved
    other = tmp_path / "datasets" / "other_user" / "vnextract-research" / "src" / "extractors"
    other.mkdir(parents=True)
    (other / "vlm_challenger.py").write_text("# decoy", encoding="utf-8")
    good = tmp_path / "datasets" / "phanphat" / "vnextract-research" / "src" / "extractors"
    good.mkdir(parents=True)
    (good / "vlm_challenger.py").write_text("# real", encoding="utf-8")
    resolved = resolve_fn("vnextract-research", "src/extractors/vlm_challenger.py", input_root=tmp_path)
    assert resolved == (tmp_path / "datasets" / "phanphat" / "vnextract-research").resolve()

    # Ambiguous duplicate canonical mount rejected
    dup = tmp_path / "vnextract-research" / "src" / "extractors"
    dup.mkdir(parents=True)
    (dup / "vlm_challenger.py").write_text("# dup", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Ambiguous"):
        resolve_fn("vnextract-research", "src/extractors/vlm_challenger.py", input_root=tmp_path)

    # HIGH-04: Redirected canonical path resolving to unauthorized owner MUST be rejected
    redir_root = tmp_path / "redir"
    (redir_root / "datasets" / "phanphat" / "vnextract-research" / "src" / "extractors").mkdir(parents=True)
    (redir_root / "datasets" / "phanphat" / "vnextract-research" / "src" / "extractors" / "vlm_challenger.py").write_text("# a", encoding="utf-8")
    (redir_root / "datasets" / "other" / "vnextract-research" / "src" / "extractors").mkdir(parents=True)
    (redir_root / "datasets" / "other" / "vnextract-research" / "src" / "extractors" / "vlm_challenger.py").write_text("# b", encoding="utf-8")
    orig_resolve = Path.resolve

    def _fake_resolve(self, strict=False):
        s = str(self)
        if "datasets" in self.parts and "phanphat" in self.parts:
            return orig_resolve(Path(s.replace("phanphat", "other")), strict=strict)
        return orig_resolve(self, strict=strict)

    monkeypatch_orig = Path.resolve
    Path.resolve = _fake_resolve
    try:
        with pytest.raises(FileNotFoundError):
            resolve_fn("vnextract-research", "src/extractors/vlm_challenger.py", input_root=redir_root)
    finally:
        Path.resolve = monkeypatch_orig

    # HIGH-04: Pre-import chain verification rejects conflicting parent package path
    import importlib.util
    from types import SimpleNamespace as _NS
    c2_chain_nodes = [n for n in cell2_ast.body if isinstance(n, ast.FunctionDef) and n.name == "_verify_import_chain"]
    ns_chain: Dict[str, Any] = {"Path": Path, "importlib": importlib, "sys": __import__("sys")}
    exec(compile(ast.Module(body=c2_chain_nodes, type_ignores=[]), "<cell-2-chain>", "exec"), ns_chain)
    fake_repo = tmp_path / "clean_repo"
    (fake_repo / "src" / "extractors").mkdir(parents=True)
    (fake_repo / "src" / "extractors" / "vlm_challenger.py").write_text("# ok", encoding="utf-8")
    evil_dir = tmp_path / "evil_pkg"
    evil_dir.mkdir()
    with pytest.raises(RuntimeError, match="Conflicting pre-loaded package path"):
        ns_chain["_verify_import_chain"](
            fake_repo,
            {"src.extractors.vlm_challenger": "src/extractors/vlm_challenger.py"},
            modules_dict={"src": _NS(__path__=[str(evil_dir)])},
        )
    # In-repo wrong parent package path MUST also be rejected (exact equality)
    wrong_inrepo = fake_repo / "src" / "extractors"
    with pytest.raises(RuntimeError, match="Conflicting pre-loaded package path"):
        ns_chain["_verify_import_chain"](
            fake_repo,
            {"src.extractors.vlm_challenger": "src/extractors/vlm_challenger.py"},
            modules_dict={"src": _NS(__path__=[str(wrong_inrepo)])},
        )

    # --- LOW-02 & MEDIUM-03 static/structural checks on Cell 5 + Cell 4 HIGH-02 ---
    cell4_src = "".join(nb["cells"][4]["source"])
    assert "param_devices == ['cuda:0']" in cell4_src and "model_4bit_confirmed" in cell4_src
    cell5_src = "".join(nb["cells"][5]["source"])
    assert "_preflight_pair_est_s" in cell5_src
    assert "'requires_human_review': True" in cell5_src

    # --- Execute FULL Cell 6 integration block (HIGH-01, H-02, H-04, MEDIUM-02, M-04, M-05) ---
    cell6_src = "".join(nb["cells"][6]["source"])

    def _run_cell6(arm_a_rows, arm_b_rows, arm_c_rows, *, rec_map=None, arm_c_st="complete", sweep_st="complete", contract_valid=True):
        written: Dict[str, Any] = {}
        recs = list((rec_map or rec_by_id).values())
        ns: Dict[str, Any] = {
            "math": math,
            "time": time,
            "SESSION_T0": time.perf_counter() - 60.0,
            "OUT_PATH": tmp_path / "report.json",
            "TARGET_FIELDS": ("invoice_number", "seller_tax_id", "total_amount"),
            "EXPECTED_FORMAL_DOCS": 23,
            "EXPECTED_TOTAL_FIELDS": 69,
            "EXPECTED_SALES_FIELDS": 15,
            "ARM_A_KEY": "arm_a_768",
            "ARM_B_KEY": "arm_b_1280",
            "BUDGET_A": 768,
            "ARM_B_BUDGET": 1280,
            "ARM_C_CAP": 8,
            "DEVICE_CEILING_GIB": 13.0,
            "ENV_INFO": {"selected_gpu": "cuda:0"},
            "BENCHMARK_CONTRACT": {"valid": contract_valid},
            "PREFLIGHT": {"gpu_nf4_valid": True, "resolution_ablation_valid": True},
            "ADJUDICATED_GT_OVERRIDES": {},
            "ADJUDICATED_POLICY_NOTES": {},
            "formal_records": recs,
            "arm_results": {"arm_a_768": arm_a_rows, "arm_b_1280": arm_b_rows},
            "arm_c_results": arm_c_rows,
            "arm_c_status": arm_c_st,
            "arm_c_skipped_reason": "deadline" if arm_c_st == "skipped_deadline" else None,
            "triggered_ids": [c["id"] for c in arm_c_rows],
            "executed_ids": [c["id"] for c in arm_c_rows],
            "skipped_ids": [],
            "sweep_status": sweep_st,
            "sweep_truncated_reason": None,
            "extract_gt_canonical_fields": extract_gt_canonical_fields,
            "match_field_value": match_field_value,
            "verify_vlm_output": verify_vlm_output,
            "_atomic_write_json": lambda path, payload: written.update(payload),
        }
        exec(compile(cell6_src, "<cell-6-full>", "exec"), ns)
        return written

    rec_by_id: Dict[str, Dict[str, Any]] = {}
    perfect_a: List[Dict[str, Any]] = []
    perfect_b: List[Dict[str, Any]] = []
    for i in range(23):
        rid = f"doc_{i:02d}"
        cohort = "vn_sales_einvoice" if i < 5 else "vn_vat_b2b"
        inv = f"{i+1:08d}"
        mst = "0302994301"
        tot = 110000
        rec_by_id[rid] = {
            "id": rid,
            "layout_cohort": cohort,
            "gt_parse": {"SoHoaDon": inv, "MST": mst, "TongTienAVAT": tot},
        }
        base_row = {
            "id": rid,
            "layout_cohort": cohort,
            "latency_s": 10.0,
            "error": "",
            "fields": {
                "_parse_ok": True,
                "invoice_number": inv,
                "seller_tax_id": mst,
                "total_amount": tot,
                "subtotal": 100000,
                "vat_amount": 10000,
                "vat_rate": "10%",
            },
            "verification": {"passed_hard_rules": True, "requires_human_review": True},
            "gpu_mem": {"peak_allocated_mb": 6000.0, "peak_reserved_mb": 8000.0, "device_used_mb": 9000.0, "conservative_peak_mb": 9000.0},
            "requires_human_review": True,
        }
        perfect_a.append({**base_row, "arm": "arm_a_768", "inference_stats": {"visual_tokens": 736}})
        perfect_b.append({**base_row, "arm": "arm_b_1280", "inference_stats": {"visual_tokens": 1260}})

    # 1. Clean 23/23 paired run -> complete + GREEN + human_review everywhere
    rep_ok = _run_cell6(perfect_a, perfect_b, [])
    assert rep_ok["status"] == "complete"
    assert rep_ok["requires_human_review"] is True
    assert rep_ok["effective_resolution_valid"] is True
    assert rep_ok["gate_decisions"]["arm_b_1280"]["adjudicated"] == "GREEN_FREEZE_AND_WRITE_CV"

    # 2. HIGH-01: ONE Arm A runtime error MUST block A, B, AND B+C from issuing GREEN!
    bad_a = [dict(r) for r in perfect_a]
    bad_a[0] = {**bad_a[0], "error": "OutOfMemoryError: CUDA OOM", "fields": {}}
    rep_a_err = _run_cell6(bad_a, perfect_b, [])
    assert rep_a_err["status"] == "partial_error"
    for arm_k in ("arm_a_768", "arm_b_1280", "arm_b_1280_plus_arm_c_crop"):
        assert rep_a_err["gate_decisions"][arm_k]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # 3. HIGH-01: 22/23 missing visual tokens -> effective_resolution_valid False, ALL gates invalidated!
    miss_tok_b = [dict(r) for r in perfect_b]
    for i in range(22):
        miss_tok_b[i] = {**miss_tok_b[i], "inference_stats": {"visual_tokens": None}}
    rep_tok_miss = _run_cell6(perfect_a, miss_tok_b, [])
    assert rep_tok_miss["effective_resolution_valid"] is False
    assert rep_tok_miss["status"] == "invalid_experiment"
    for arm_k in ("arm_a_768", "arm_b_1280", "arm_b_1280_plus_arm_c_crop"):
        assert rep_tok_miss["gate_decisions"][arm_k]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # 4. MEDIUM-02: ONE crop OOM -> overall_status partial_error & B+C gate INVALID
    crop_oom = [{
        "id": "doc_00",
        "latency_s": 2.0,
        "error": "OutOfMemoryError: crop OOM",
        "crop_fields": {},
        "resolution": {"action": "crop_error"},
        "gpu_mem": {"peak_allocated_mb": 10000.0, "peak_reserved_mb": 12000.0, "device_used_mb": 11000.0},
    }]
    rep_crop_err = _run_cell6(perfect_a, perfect_b, crop_oom, arm_c_st="all_failed")
    assert rep_crop_err["status"] == "partial_error"
    assert rep_crop_err["arm_c_meta"]["status"] == "all_failed"
    assert rep_crop_err["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # 5. Tightened AMBER: 19 MST with poor totals -> RED (not AMBER)
    poor_b = []
    for i, r in enumerate(perfect_b):
        f = dict(r["fields"])
        if i >= 19:
            f["seller_tax_id"] = "0000000000"
        if i >= 10:
            f["total_amount"] = 999
        poor_b.append({**r, "fields": f})
    assert _run_cell6(perfect_a, poor_b, [])["gate_decisions"]["arm_b_1280"]["adjudicated"] == "RED_REVIEW_SHARED_ERRORS_BEFORE_QLORA"

    # 6. H-02: peak_reserved_mb > 13 GiB blocks GREEN even when device_used_mb=9000
    vram_b = [dict(r) for r in perfect_b]
    vram_b[0] = {**vram_b[0], "gpu_mem": {"peak_allocated_mb": 10000.0, "peak_reserved_mb": 14000.0, "device_used_mb": 9000.0}}
    assert _run_cell6(perfect_a, vram_b, [])["gate_decisions"]["arm_b_1280"]["adjudicated"] == "INVALID_RESOURCE_CEILING_DO_NOT_FREEZE"

    # 7. M-04: missing GT field -> doc NOT complete & gate fails
    bad_rec = {k: dict(v) for k, v in rec_by_id.items()}
    bad_rec["doc_00"] = {"id": "doc_00", "layout_cohort": "vn_sales_einvoice", "gt_parse": {"SoHoaDon": "00000001", "MST": "0302994301"}}
    rep_miss_gt = _run_cell6(perfect_a, perfect_b, [], rec_map=bad_rec)
    assert rep_miss_gt["summaries"]["arm_b_1280"]["adjudicated"]["samples"][0]["doc_all_ok"] is False
    assert rep_miss_gt["gate_decisions"]["arm_b_1280"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # 8. H-04: Arm C skipped / capped_exploratory verdicts
    assert _run_cell6(perfect_a, perfect_b, [], arm_c_st="skipped_deadline")["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "NOT_RUN_DO_NOT_FREEZE"
    assert _run_cell6(perfect_a, perfect_b, [], arm_c_st="capped_exploratory")["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "EXPLORATORY_CAPPED_DO_NOT_FREEZE"

    # 9. R3-MEDIUM-01: missing resource telemetry MUST invalidate gate (never default to 0.0 -> GREEN)
    no_tel_b = [dict(r) for r in perfect_b]
    for i in range(len(no_tel_b)):
        no_tel_b[i] = {**no_tel_b[i], "latency_s": None, "gpu_mem": {}}
    rep_no_tel = _run_cell6(perfect_a, no_tel_b, [])
    assert rep_no_tel["summaries"]["arm_b_1280"]["adjudicated"]["missing_telemetry_count"] == 23
    assert rep_no_tel["gate_decisions"]["arm_b_1280"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"
    assert rep_no_tel["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # 10. R3-MEDIUM-02: 22/23 pairs with sweep_status='complete' MUST report overall_status='invalid_experiment'
    rep_22 = _run_cell6(perfect_a[:22], perfect_b[:22], [], sweep_st="complete")
    assert rep_22["status"] == "invalid_experiment"
    for arm_k in ("arm_a_768", "arm_b_1280", "arm_b_1280_plus_arm_c_crop"):
        assert rep_22["gate_decisions"][arm_k]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # 11. R3-MEDIUM-01 (B+C aggregation): missing crop telemetry OR missing B telemetry with valid crop MUST invalidate B+C
    crop_no_tel = [{
        "id": "doc_00",
        "latency_s": None,
        "error": "",
        "crop_fields": {"_parse_ok": True, "seller_tax_id": "0302994301"},
        "resolution": {"action": "confirmed", "final_seller_tax_id": "0302994301"},
        "gpu_mem": {},
    }]
    rep_crop_notel = _run_cell6(perfect_a, perfect_b, crop_no_tel)
    assert rep_crop_notel["summaries"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"]["missing_telemetry_count"] == 1
    assert rep_crop_notel["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    miss_b_one = [dict(r) for r in perfect_b]
    miss_b_one[0] = {**miss_b_one[0], "latency_s": None, "gpu_mem": {}}
    crop_valid_tel = [{
        "id": "doc_00",
        "latency_s": 3.0,
        "error": "",
        "crop_fields": {"_parse_ok": True, "seller_tax_id": "0302994301"},
        "resolution": {"action": "confirmed", "final_seller_tax_id": "0302994301"},
        "gpu_mem": {"peak_allocated_mb": 6000.0, "peak_reserved_mb": 8000.0, "device_used_mb": 9000.0, "conservative_peak_mb": 9000.0},
    }]
    rep_b_miss_c_ok = _run_cell6(perfect_a, miss_b_one, crop_valid_tel)
    assert rep_b_miss_c_ok["summaries"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"]["missing_telemetry_count"] == 1
    assert rep_b_miss_c_ok["gate_decisions"]["arm_b_1280"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"
    assert rep_b_miss_c_ok["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # 12. R4-MEDIUM-01: inconsistent conservative_peak_mb=9000 < peak_reserved_mb=14000 MUST invalidate gate
    incons_b = [dict(r) for r in perfect_b]
    incons_b[0] = {**incons_b[0], "gpu_mem": {"peak_allocated_mb": 7000.0, "peak_reserved_mb": 14000.0, "device_used_mb": 9000.0, "conservative_peak_mb": 9000.0}}
    rep_incons = _run_cell6(perfect_a, incons_b, [])
    assert rep_incons["summaries"]["arm_b_1280"]["adjudicated"]["inconsistent_telemetry_count"] == 1
    assert rep_incons["summaries"]["arm_b_1280"]["adjudicated"]["conservative_peak_mb"] == 14000.0
    assert rep_incons["gate_decisions"]["arm_b_1280"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # 13. R5-MEDIUM-01: allocated > reserved (even by 0.5 MB) MUST invalidate gate, and snapshot includes alloc
    c4_snap_src = "".join(nb["cells"][4]["source"])
    assert "max(d0['peak_allocated_mb'], d0['peak_reserved_mb'], d0['device_used_mb'])" in c4_snap_src
    for alloc_v, res_v in ((14000.0, 8000.0), (8000.5, 8000.0)):
        alloc_gt_res_b = [dict(r) for r in perfect_b]
        alloc_gt_res_b[0] = {**alloc_gt_res_b[0], "gpu_mem": {"peak_allocated_mb": alloc_v, "peak_reserved_mb": res_v, "device_used_mb": 9000.0, "conservative_peak_mb": 9000.0}}
        rep_alloc_bad = _run_cell6(perfect_a, alloc_gt_res_b, [])
        assert rep_alloc_bad["summaries"]["arm_b_1280"]["adjudicated"]["inconsistent_telemetry_count"] == 1
        assert rep_alloc_bad["gate_decisions"]["arm_b_1280"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # 14. R5-LOW-01: duplicate Arm C IDs, duplicate executed_ids, or orphan crop ID MUST invalidate B+C gate and overall_status
    dup_crops = [
        {"id": "doc_00", "latency_s": None, "error": "", "crop_fields": {"_parse_ok": True, "seller_tax_id": "0302994301"}, "resolution": {"action": "confirmed"}, "gpu_mem": {}},
        {"id": "doc_00", "latency_s": 3.0, "error": "", "crop_fields": {"_parse_ok": True, "seller_tax_id": "0302994301"}, "resolution": {"action": "confirmed"}, "gpu_mem": {"peak_allocated_mb": 6000.0, "peak_reserved_mb": 8000.0, "device_used_mb": 9000.0, "conservative_peak_mb": 9000.0}},
    ]
    rep_dup_c = _run_cell6(perfect_a, perfect_b, dup_crops)
    assert rep_dup_c["status"] == "invalid_experiment"
    assert rep_dup_c["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # Duplicate executed_ids ledger entry only
    def _run_cell6_custom_exec(crop_rows, exec_ids):
        written: Dict[str, Any] = {}
        ns: Dict[str, Any] = {
            "math": math, "time": time, "SESSION_T0": time.perf_counter() - 60.0,
            "OUT_PATH": tmp_path / "report2.json",
            "TARGET_FIELDS": ("invoice_number", "seller_tax_id", "total_amount"),
            "EXPECTED_FORMAL_DOCS": 23, "EXPECTED_TOTAL_FIELDS": 69, "EXPECTED_SALES_FIELDS": 15,
            "ARM_A_KEY": "arm_a_768", "ARM_B_KEY": "arm_b_1280", "BUDGET_A": 768, "ARM_B_BUDGET": 1280, "ARM_C_CAP": 8, "DEVICE_CEILING_GIB": 13.0,
            "ENV_INFO": {"selected_gpu": "cuda:0"}, "BENCHMARK_CONTRACT": {"valid": True},
            "PREFLIGHT": {"gpu_nf4_valid": True, "resolution_ablation_valid": True},
            "ADJUDICATED_GT_OVERRIDES": {}, "ADJUDICATED_POLICY_NOTES": {},
            "formal_records": list(rec_by_id.values()),
            "arm_results": {"arm_a_768": perfect_a, "arm_b_1280": perfect_b},
            "arm_c_results": crop_rows, "arm_c_status": "complete", "arm_c_skipped_reason": None,
            "triggered_ids": exec_ids, "executed_ids": exec_ids, "skipped_ids": [],
            "sweep_status": "complete", "sweep_truncated_reason": None,
            "extract_gt_canonical_fields": extract_gt_canonical_fields, "match_field_value": match_field_value,
            "verify_vlm_output": verify_vlm_output,
            "_atomic_write_json": lambda path, payload: written.update(payload),
        }
        exec(compile(cell6_src, "<cell-6-dup>", "exec"), ns)
        return written

    rep_dup_exec = _run_cell6_custom_exec([dup_crops[1]], ["doc_00", "doc_00"])
    assert rep_dup_exec["status"] == "invalid_experiment"
    assert rep_dup_exec["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    orphan_crop = [{**dup_crops[1], "id": "doc_orphan"}]
    rep_orphan = _run_cell6_custom_exec(orphan_crop, ["doc_orphan"])
    assert rep_orphan["status"] == "invalid_experiment"
    assert rep_orphan["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # R5-LOW-01: valid Arm B ID that was NOT in triggered_ids MUST invalidate B+C gate & overall_status
    written_untrig: Dict[str, Any] = {}
    ns_untrig: Dict[str, Any] = {
        "math": math, "time": time, "SESSION_T0": time.perf_counter() - 60.0,
        "OUT_PATH": tmp_path / "report3.json",
        "TARGET_FIELDS": ("invoice_number", "seller_tax_id", "total_amount"),
        "EXPECTED_FORMAL_DOCS": 23, "EXPECTED_TOTAL_FIELDS": 69, "EXPECTED_SALES_FIELDS": 15,
        "ARM_A_KEY": "arm_a_768", "ARM_B_KEY": "arm_b_1280", "BUDGET_A": 768, "ARM_B_BUDGET": 1280, "ARM_C_CAP": 8, "DEVICE_CEILING_GIB": 13.0,
        "ENV_INFO": {"selected_gpu": "cuda:0"}, "BENCHMARK_CONTRACT": {"valid": True},
        "PREFLIGHT": {"gpu_nf4_valid": True, "resolution_ablation_valid": True},
        "ADJUDICATED_GT_OVERRIDES": {}, "ADJUDICATED_POLICY_NOTES": {},
        "formal_records": list(rec_by_id.values()),
        "arm_results": {"arm_a_768": perfect_a, "arm_b_1280": perfect_b},
        "arm_c_results": [dup_crops[1]], "arm_c_status": "complete", "arm_c_skipped_reason": None,
        "triggered_ids": [], "executed_ids": ["doc_00"], "skipped_ids": [],
        "sweep_status": "complete", "sweep_truncated_reason": None,
        "extract_gt_canonical_fields": extract_gt_canonical_fields, "match_field_value": match_field_value,
        "verify_vlm_output": verify_vlm_output,
        "_atomic_write_json": lambda path, payload: written_untrig.update(payload),
    }
    exec(compile(cell6_src, "<cell-6-untrig>", "exec"), ns_untrig)
    assert written_untrig["status"] == "invalid_experiment"
    assert written_untrig["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # R8-HIGH-01: escaped/redirected parent __init__.py MUST be rejected even if uncached
    init_redir_repo = tmp_path / "init_redir_repo"
    (init_redir_repo / "src" / "extractors").mkdir(parents=True)
    (init_redir_repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (init_redir_repo / "src" / "extractors" / "vlm_challenger.py").write_text("# ok", encoding="utf-8")
    outside_init = tmp_path / "evil_init.py"
    outside_init.write_text("# evil", encoding="utf-8")
    orig_res_r8 = Path.resolve

    def _fake_init_resolve(self, strict=False):
        if self.name == "__init__.py" and "init_redir_repo" in self.parts:
            return orig_res_r8(outside_init, strict=strict)
        return orig_res_r8(self, strict=strict)

    Path.resolve = _fake_init_resolve
    try:
        with pytest.raises(RuntimeError, match="escapes trusted root"):
            ns_chain["_verify_import_chain"](
                init_redir_repo,
                {"src.extractors.vlm_challenger": "src/extractors/vlm_challenger.py"},
                modules_dict={},
            )
    finally:
        Path.resolve = orig_res_r8

    # R8-LOW-01: arm_c_status='complete' with triggered=2, executed=1, skipped=1 MUST be rejected
    written_omit: Dict[str, Any] = {}
    ns_omit: Dict[str, Any] = {
        "math": math, "time": time, "SESSION_T0": time.perf_counter() - 60.0,
        "OUT_PATH": tmp_path / "report4.json",
        "TARGET_FIELDS": ("invoice_number", "seller_tax_id", "total_amount"),
        "EXPECTED_FORMAL_DOCS": 23, "EXPECTED_TOTAL_FIELDS": 69, "EXPECTED_SALES_FIELDS": 15,
        "ARM_A_KEY": "arm_a_768", "ARM_B_KEY": "arm_b_1280", "BUDGET_A": 768, "ARM_B_BUDGET": 1280, "ARM_C_CAP": 8, "DEVICE_CEILING_GIB": 13.0,
        "ENV_INFO": {"selected_gpu": "cuda:0"}, "BENCHMARK_CONTRACT": {"valid": True},
        "PREFLIGHT": {"gpu_nf4_valid": True, "resolution_ablation_valid": True},
        "ADJUDICATED_GT_OVERRIDES": {}, "ADJUDICATED_POLICY_NOTES": {},
        "formal_records": list(rec_by_id.values()),
        "arm_results": {"arm_a_768": perfect_a, "arm_b_1280": perfect_b},
        "arm_c_results": [dup_crops[1]], "arm_c_status": "complete", "arm_c_skipped_reason": None,
        "triggered_ids": ["doc_00", "doc_01"], "executed_ids": ["doc_00"], "skipped_ids": ["doc_01"],
        "sweep_status": "complete", "sweep_truncated_reason": None,
        "extract_gt_canonical_fields": extract_gt_canonical_fields, "match_field_value": match_field_value,
        "verify_vlm_output": verify_vlm_output,
        "_atomic_write_json": lambda path, payload: written_omit.update(payload),
    }
    exec(compile(cell6_src, "<cell-6-omit>", "exec"), ns_omit)
    assert written_omit["status"] == "invalid_experiment"
    assert written_omit["gate_decisions"]["arm_b_1280_plus_arm_c_crop"]["adjudicated"] == "INVALID_INCOMPLETE_DO_NOT_FREEZE"

    # R8-MEDIUM-01: executable check of Cell 4 mem_positive/mem_consistent rejecting 0/0/0/0 & alloc > res
    import textwrap
    p_start = c4_snap_src.index("        mem_positive =")
    p_end = c4_snap_src.index("        return {'budget':")
    preflight_check_src = textwrap.dedent(c4_snap_src[p_start:p_end])
    for mem_case, exp_ok in (
        ({"peak_allocated_mb": 8000.0, "peak_reserved_mb": 8000.0, "device_used_mb": 9000.0, "conservative_peak_mb": 9000.0}, True),
        ({"peak_allocated_mb": 8000.5, "peak_reserved_mb": 8000.0, "device_used_mb": 9000.0, "conservative_peak_mb": 9000.0}, False),
        ({"peak_allocated_mb": 0.0, "peak_reserved_mb": 0.0, "device_used_mb": 0.0, "conservative_peak_mb": 0.0}, False),
    ):
        ns_pf: Dict[str, Any] = {"mem": mem_case, "math": math, "DEVICE_CEILING_GIB": 13.0}
        exec(preflight_check_src, ns_pf)
        assert ns_pf["ok"] is exp_ok, (mem_case, ns_pf)


def test_phase2_1_v3_per_call_images_kwargs_for_qwen_only():
    from src.extractors.vlm_challenger import DEFAULT_MIN_PIXELS

    calls: List[Dict[str, Any]] = []

    class _FakeProcessor:
        def apply_chat_template(self, messages, tokenize=False, add_generation_prompt=True):
            return "rendered"

        def __call__(self, **kwargs):
            calls.append(kwargs)
            return {"input_ids": None}

    qwen = VLMChallengerExtractor(
        model_name="Qwen/Qwen2.5-VL-7B-Instruct",
        generate_fn=lambda img, p: "{}",
        max_pixels=768 * 28 * 28,
        compact_mode=True,
    )
    qwen._processor = _FakeProcessor()
    img = Image.new("RGB", (1654, 2339), color=(255, 255, 255))

    qwen._build_processor_inputs(img, "hello")
    assert calls[-1]["images_kwargs"] == {
        "size": {"shortest_edge": DEFAULT_MIN_PIXELS, "longest_edge": 768 * 28 * 28},
        "do_resize": True,
    }

    qwen.set_image_resolution(1280 * 28 * 28)
    qwen._build_processor_inputs(img, "hello")
    assert calls[-1]["images_kwargs"] == {
        "size": {"shortest_edge": DEFAULT_MIN_PIXELS, "longest_edge": 1280 * 28 * 28},
        "do_resize": True,
    }

    paddle = VLMChallengerExtractor(
        model_name="PaddlePaddle/PaddleOCR-VL",
        generate_fn=lambda img, p: "{}",
        max_pixels=1024 * 28 * 28,
    )
    paddle._processor = _FakeProcessor()
    paddle._build_processor_inputs(img, "hello")
    assert "images_kwargs" not in calls[-1]
