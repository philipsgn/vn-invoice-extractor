# -*- coding: utf-8 -*-
"""
Tests for SP27AI28 Expanded Research Suite:
1. `data/benchmarks/workplace_factbench_vn/` (120 scenarios, 480 claims, disjoint families, exact SHA-256)
2. `scripts/eval_workplace_factbench.py` RQ2 ablation modes, Bootstrap CI 95%, and offline Native RRF
3. `scripts/eval_rq3_user_study.py` Latin-square schedule generation, Cohen's Kappa & paired triage analyzer
4. `kaggle/kaggle-eval-sp27ai28.ipynb` valid Jupyter nbformat v4 structure
"""
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(1, str(PROJECT_ROOT / "scripts"))

import eval_rq3_user_study as rq3_cli  # noqa: E402
import eval_workplace_factbench as ev_cli  # noqa: E402
from src.rag.embedder import LocalCPUEmbedder  # noqa: E402
from src.verification import workslop_service  # noqa: E402
from src.verification.evidence_store import EvidenceStore, parse_vn_numeric_with_unit  # noqa: E402

DATASET_120_DIR = PROJECT_ROOT / "data" / "benchmarks" / "workplace_factbench_vn"


def test_factbench_120_manifest_hash_and_disjoint_families():
    assert (DATASET_120_DIR / "ANNOTATION_GUIDE.md").is_file()
    manifest = json.loads((DATASET_120_DIR / "manifest.json").read_text(encoding="utf-8"))
    sc_path = DATASET_120_DIR / manifest["scenarios_file"]
    raw_bytes = sc_path.read_bytes()
    assert hashlib.sha256(raw_bytes).hexdigest() == manifest["dataset_hash"]
    assert manifest["total_scenarios"] == 120
    assert manifest["dev_scenarios"] == 36
    assert manifest["test_scenarios"] == 84
    assert manifest["total_claims"] == 480

    rows = [json.loads(line) for line in raw_bytes.decode("utf-8").splitlines() if line.strip()]
    assert len(rows) == 120
    dev_families = {r["source_family"] for r in rows if r["split"] == "dev"}
    test_families = {r["source_family"] for r in rows if r["split"] == "test"}
    assert len(dev_families) == len(test_families) == 12
    assert len({r["scenario_id"] for r in rows}) == 120
    assert sum(len(r["gold_claims"]) for r in rows) == 480
    assert dev_families.isdisjoint(test_families)
    assert {r["domain"] for r in rows} == {"financial_report", "tax_compliance", "technical_ops", "marketing_kpi"}


def test_eval_cli_ablation_modes_bootstrap_ci_and_native_rrf(monkeypatch):
    def unexpected_load(*args):
        pytest.fail("Native RRF must run without loading Hugging Face weights.")

    monkeypatch.setattr(LocalCPUEmbedder, "load", unexpected_load)
    res_full = ev_cli.evaluate("dev", str(DATASET_120_DIR), ablation="full", retrieval="bm25", bootstrap=40)
    res_no_unit = ev_cli.evaluate("dev", str(DATASET_120_DIR), ablation="no_unit_norm", retrieval="bm25", bootstrap=20)
    res_no_table = ev_cli.evaluate("dev", str(DATASET_120_DIR), ablation="no_table_align", retrieval="bm25", bootstrap=20)
    res_rrf = ev_cli.evaluate("dev", str(DATASET_120_DIR), ablation="full", retrieval="native_rrf", bootstrap=0)

    assert res_full["total_scenarios"] == 36
    assert res_full["extra_predictions"] == 0
    assert res_full["missing_predictions"] == 0
    assert res_full["rq1"]["macro_f1"] > res_no_unit["rq1"]["macro_f1"]
    assert res_full["rq1"]["macro_f1"] > res_no_table["rq1"]["macro_f1"]

    ci = res_full["rq1"]["bootstrap_ci_95"]["macro_f1_ci95"]
    assert len(ci) == 2
    assert ci[0] <= res_full["rq1"]["macro_f1"] <= ci[1]
    assert res_full["rq1"]["document_level"]["f1"] > 0.9
    assert res_rrf["retrieval_mode"] == "fts5_bm25+native_rrf"
    assert res_rrf["rq1"]["macro_f1"] >= 0.85


def test_pp_and_entity_identifiers_preserve_metric_and_qualitative_claims():
    assert parse_vn_numeric_with_unit("Dự án 1 Năm 2025 là 2,6 pp.") == (2.6, "pp")
    assert parse_vn_numeric_with_unit("Khu vực 1 Năm 2025 là 2,6%.") == (2.6, "%")
    assert parse_vn_numeric_with_unit("Chất lượng của Dự án 1 và Chi nhánh 5 được cải thiện.") == (None, "")
    assert parse_vn_numeric_with_unit("Chi phí vận hành 300 triệu") == (300_000_000.0, "VND")
    assert parse_vn_numeric_with_unit("Dự án 1 Năm 2025 lỗ −1,2 tỷ VND", normalize_units=False) == (-1.2, "")


def test_eval_restores_exact_descriptor_and_ram_guard_after_failure(monkeypatch):
    descriptor = EvidenceStore.__dict__["search"]
    guard = workslop_service._get_available_ram_mb
    embedder = LocalCPUEmbedder._instance

    def fail_seeding(*args):
        raise RuntimeError("synthetic failure")

    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setattr(ev_cli, "_seed_benchmark_scenario", fail_seeding)
    for retrieval in ("native_rrf", "e5_rrf"):
        with pytest.raises(RuntimeError, match="synthetic failure"):
            ev_cli.evaluate("dev", str(DATASET_120_DIR), retrieval=retrieval, ablation="no_unit_norm", ignore_ram_guard=True)
        assert EvidenceStore.__dict__["search"] is descriptor
        assert workslop_service._get_available_ram_mb is guard
        assert workslop_service.parse_vn_numeric_with_unit is parse_vn_numeric_with_unit
        assert LocalCPUEmbedder._instance is embedder
        assert os.environ["HF_HUB_OFFLINE"] == "0"


def test_rq3_latin_square_cohens_kappa_and_paired_analyzer():
    sched = rq3_cli.generate_schedule(8, 8, DATASET_120_DIR / "scenarios.jsonl")
    assert sched["family_overlap_count"] == 0
    assert len(sched["assignments"]) == 8
    orders = [a["order"] for a in sched["assignments"]]
    assert orders.count("AB") == 4 and orders.count("BA") == 4
    assert sched["scenario_overlap_count"] == 0
    assert sched["set_domains"]["Set_X"] == sched["set_domains"]["Set_Y"]
    exposure = Counter((block["condition"], block["set"]) for a in sched["assignments"]
                       for block in (a["block_1"], a["block_2"]))
    assert len(exposure) == 4 and set(exposure.values()) == {4}
    for a in sched["assignments"]:
        assert set(a["block_1"]["scenario_ids"]).isdisjoint(set(a["block_2"]["scenario_ids"]))

    assert rq3_cli.compute_cohens_kappa(["Supported", "Contradicted", "Unverified"], ["Supported", "Contradicted", "Unverified"]) == 1.0
    kappa = rq3_cli.compute_cohens_kappa(
        ["Supported", "Contradicted", "Unverified", "Supported", "Contradicted"],
        ["Supported", "Contradicted", "Supported", "Supported", "Contradicted"],
    )
    assert 0.5 < kappa < 1.0
    assert rq3_cli.compute_cohens_kappa(["Supported"], ["Supported"]) is None

    logs, _, _ = rq3_cli._sample_dry_run_logs()
    summary = rq3_cli.analyze_paired_logs(logs)
    assert summary["paired_participants"] == 6
    assert summary["mean_paired_time_delta_sec"] < 0
    assert summary["time_reduction_pct"] > 0
    assert summary["paired_false_alarm_participants"] == 6
    assert summary["mean_paired_false_alarm_delta"] == pytest.approx(-0.1)


def test_kaggle_sp27ai28_notebook_valid_nbformat():
    nb_path = PROJECT_ROOT / "kaggle" / "kaggle-eval-sp27ai28.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    joined = "\n".join("".join(c.get("source", [])) for c in nb["cells"])
    assert "intfloat/multilingual-e5-small" in joined
    assert "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli" in joined
    assert "eval_workplace_factbench" in joined
    assert "--selective-nli" in joined
    assert "scenario_retrieval_mode_counts" in joined


def test_factbench_heldout_manifest_disjoint_and_smoke():
    import re

    heldout_dir = PROJECT_ROOT / "data" / "benchmarks" / "workplace_factbench_vn_heldout"
    mini_dir = PROJECT_ROOT / "data" / "benchmarks" / "workplace_factbench_vn_mini"
    assert (heldout_dir / "ANNOTATION_GUIDE.md").is_file()
    manifest = json.loads((heldout_dir / "manifest.json").read_text(encoding="utf-8"))
    sc_path = heldout_dir / manifest["scenarios_file"]
    raw_bytes = sc_path.read_bytes()
    assert hashlib.sha256(raw_bytes).hexdigest() == manifest["dataset_hash"]
    assert manifest["dataset_version"] == "workplace_factbench_vn_heldout_v2.0"
    assert manifest["total_scenarios"] == 40
    assert manifest["dev_scenarios"] == 10
    assert manifest["test_scenarios"] == 30
    assert manifest["total_claims"] == 120
    assert manifest["unique_templates"] == 40

    ho_rows = [json.loads(line) for line in raw_bytes.decode("utf-8").splitlines() if line.strip()]
    base_rows = [
        json.loads(line)
        for line in (DATASET_120_DIR / "scenarios.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    mini_rows = [
        json.loads(line)
        for line in (mini_dir / "scenarios.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(ho_rows) == 40
    assert len({r["scenario_id"] for r in ho_rows}) == 40
    assert len({r["template_id"] for r in ho_rows}) == 40
    assert len({r["source_family"] for r in ho_rows}) == 40
    assert sum(len(r["gold_claims"]) for r in ho_rows) == 120
    assert {r["domain"] for r in ho_rows} == {
        "audit_governance",
        "financial_report",
        "marketing_kpi",
        "procurement_ops",
        "tax_compliance",
        "technical_ops",
        "vat_invoice",
    }

    def _stem(val: str) -> str:
        s = re.sub(r"_(?:dev|test)$|_(?:dev|test)_g\d+$|_g\d+$", "", str(val).lower())
        s = re.sub(r"^(?:fam|tpl)_ho2_(?:dev|test)_", "", s)
        s = re.sub(r"\d+", "", s).strip("_")
        return s

    def _mask(text: str) -> str:
        s = re.sub(r"\d+(?:[.,]\d+)?", "<NUM>", str(text).lower())
        return re.sub(r"\s+", " ", s).strip()

    dev_rows = [r for r in ho_rows if r["split"] == "dev"]
    test_rows = [r for r in ho_rows if r["split"] == "test"]
    assert len(dev_rows) == 10 and len(test_rows) == 30

    dev_families = {r["source_family"] for r in dev_rows}
    test_families = {r["source_family"] for r in test_rows}
    base_families = {r["source_family"] for r in base_rows}
    mini_families = {r["source_family"] for r in mini_rows}
    assert dev_families.isdisjoint(test_families)
    assert (dev_families | test_families).isdisjoint(base_families)
    assert (dev_families | test_families).isdisjoint(mini_families)

    dev_stems = {_stem(r["template_id"]) for r in dev_rows} | {_stem(r["source_family"]) for r in dev_rows}
    test_stems = {_stem(r["template_id"]) for r in test_rows} | {_stem(r["source_family"]) for r in test_rows}
    other_stems = {_stem(r["source_family"]) for r in base_rows + mini_rows}
    assert dev_stems.isdisjoint(test_stems)
    assert (dev_stems | test_stems).isdisjoint(other_stems)

    def _draft_text(sc: dict) -> str:
        dd = sc.get("draft_document")
        if isinstance(dd, dict):
            return str(dd.get("text") or (dd.get("content") or {}).get("full_text") or "")
        return str(sc.get("draft_text") or "")

    def _ref_text(sc: dict) -> str:
        chunks = []
        for ref in sc.get("reference_documents") or []:
            c = ref.get("content") or {}
            chunks.extend(str(p) for p in (c.get("paragraphs") or []))
            for tbl in c.get("tables") or []:
                for row in tbl.get("rows") or []:
                    chunks.append(" ".join(str(cell) for cell in row))
        return " ".join(chunks)

    dev_masked_drafts = {_mask(_draft_text(r)) for r in dev_rows}
    test_masked_drafts = {_mask(_draft_text(r)) for r in test_rows}
    other_masked_drafts = {_mask(_draft_text(r)) for r in base_rows + mini_rows}
    assert dev_masked_drafts.isdisjoint(test_masked_drafts)
    assert (dev_masked_drafts | test_masked_drafts).isdisjoint(other_masked_drafts)
    dev_masked_refs = {_mask(_ref_text(r)) for r in dev_rows if _ref_text(r).strip()}
    test_masked_refs = {_mask(_ref_text(r)) for r in test_rows if _ref_text(r).strip()}
    assert dev_masked_refs.isdisjoint(test_masked_refs)

    # F2: >= 15 unique qualitative test templates (>=5 paraphrase, >=5 semantic contradiction, >=5 qualitative insufficient)
    qual_test = []
    for r in test_rows:
        for g in r["gold_claims"]:
            if g["gold_reason_code"] in ("PARAPHRASE_ENTAILMENT", "SEMANTIC_CONTRADICTION") or (
                g["gold_reason_code"] == "INSUFFICIENT_EVIDENCE" and parse_vn_numeric_with_unit(g["claim_text"])[0] is None
            ):
                assert parse_vn_numeric_with_unit(g["claim_text"])[0] is None
                qual_test.append((r["template_id"], g["gold_reason_code"], g["claim_text"]))
    assert len({tpl for tpl, _, _ in qual_test}) >= 15
    assert sum(1 for _, rc, _ in qual_test if rc == "PARAPHRASE_ENTAILMENT") >= 5
    assert sum(1 for _, rc, _ in qual_test if rc == "SEMANTIC_CONTRADICTION") >= 5
    qual_insuff_only = [
        (tpl, txt) for r in test_rows
        for tpl, rc, txt in [(r["template_id"], g["gold_reason_code"], g["claim_text"]) for g in r["gold_claims"]]
        if rc == "INSUFFICIENT_EVIDENCE" and any(kw in txt.lower() for kw in ("điều động", "tài trợ", "thuê đất", "thâm nhập", "lộ dữ liệu"))
    ]
    assert len(qual_insuff_only) >= 5
    masked_qual = [_mask(txt) for _, _, txt in qual_test]
    assert len(set(masked_qual)) == len(masked_qual)

    # F3: Versions 1, 2, 3 and strict PDF locator contract
    all_versions = set()
    pdf_count = 0
    for r in ho_rows:
        for ref in r["reference_documents"]:
            all_versions.add(ref["source_version"])
            if ref["doc_type"] == "pdf_invoice":
                pdf_count += 1
                bboxes = (ref.get("content") or {}).get("bboxes") or {}
                assert bboxes and all(isinstance(v.get("bbox"), list) and len(v["bbox"]) == 4 and v.get("page", 0) >= 1 for v in bboxes.values())
                assert ref.get("line_items")
                prose = " ".join((ref.get("content") or {}).get("paragraphs") or [])
                assert parse_vn_numeric_with_unit(prose)[0] is None
        for g in r["gold_claims"]:
            assert g["gold_locator_kind"] != "pdf_bbox"
    assert {1, 2, 3}.issubset(all_versions)
    assert pdf_count == 4

    res = ev_cli.evaluate("dev", str(heldout_dir), ablation="full", retrieval="bm25", bootstrap=0)
    assert res["total_scenarios"] == 10
    assert res["extra_predictions"] == 0
    assert res["missing_predictions"] == 0
    assert res["rq1"]["per_verdict"]["Supported"]["precision"] == 1.0
    assert res["rq1"]["per_verdict"]["Contradicted"]["precision"] == 1.0
    assert res["rq1"]["macro_f1"] >= 0.50
    dev_ref_versions = {m["source_version"] for sc in res["scenarios"] for m in sc["reference_manifest"]}
    assert {1, 2, 3}.issubset(dev_ref_versions)
