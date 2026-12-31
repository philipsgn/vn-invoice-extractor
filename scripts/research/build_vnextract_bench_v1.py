# -*- coding: utf-8 -*-
"""
VNExtract-Bench v1 Manifest Builder (Phase 2 — Real Vietnamese Invoice Shootout).

Builds a deterministic, zero-synthetic, provenance-annotated evaluation manifest:
- Includes ALL real formal Vietnamese e-invoices (`vn_vat_b2b` + `vn_sales_einvoice`)
  from `train`, `val`, and `sealed_test`, explicitly annotating:
  - `eval_split_origin`: original split (`train` / `val` / `sealed_test`)
  - `mst_mod11_ok`: result of `validate_vn_mst(gt_seller_tax_id)` so reports can
    compute both raw and Mod-11-clean formal accuracy transparently.
- Samples `n_retail` (default 50) unseen real retail receipts deterministically from
  `sealed_test.jsonl`, strictly excluding any `source_family_id` already evaluated in
  `baseline_r2_report.json` (if present), preferring records with >= 2 evaluable GT
  fields, and annotating `merchant_in_train` (case-folded seller label overlap check).
- Enforces hard integrity assertions: 0 synthetic records, 0 duplicate IDs,
  0 duplicate SHA-256 hashes, 0 duplicate retail source families, and every image
  file exists on disk under `corpus_dir`.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Set

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.research.run_kie_benchmark import extract_gt_canonical_fields  # noqa: E402
from scripts.research.verify_corpus_layout import (  # noqa: E402
    LAYOUT_RETAIL,
    LAYOUT_SALES_EINVOICE,
    LAYOUT_VAT_B2B,
)
from src.extractors.vlm_challenger import validate_vn_mst  # noqa: E402

FORMAL_COHORTS = (LAYOUT_VAT_B2B, LAYOUT_SALES_EINVOICE)


def _norm_label(val: Any) -> str:
    txt = str(val or "").strip().lower()
    if not txt:
        return ""
    norm = unicodedata.normalize("NFD", txt)
    folded = "".join(c for c in norm if unicodedata.category(c) != "Mn").replace("đ", "d")
    return " ".join(folded.split())


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_bench_v1(
    corpus_dir: Path,
    *,
    n_retail: int = 50,
    seed: int = 20261231,
    r2_report_path: Path | None = None,
    allow_missing_r2: bool = False,
) -> Dict[str, Any]:
    """Assemble and strictly validate the VNExtract-Bench v1 manifest records."""
    train_recs = _load_jsonl(corpus_dir / "train.jsonl")
    val_recs = _load_jsonl(corpus_dir / "val.jsonl")
    sealed_recs = _load_jsonl(corpus_dir / "sealed_test.jsonl")

    # Reject any synthetic or ambiguously-flagged record anywhere in source splits
    for split_name, recs in (("train", train_recs), ("val", val_recs), ("sealed_test", sealed_recs)):
        for r in recs:
            is_syn = r.get("is_synthetic")
            if (is_syn is not None and is_syn is not False) or r.get("split") == "synthetic_train_only":
                raise ValueError(f"Refusing synthetic record {r.get('id')} in split '{split_name}'")

    # Identify retail source families already inspected during R2 baseline (fail closed if missing)
    r2_excluded_families: Set[str] = set()
    if r2_report_path is None:
        r2_report_path = corpus_dir / "baseline_r2_report.json"
    if not r2_report_path.is_file():
        if not allow_missing_r2:
            raise FileNotFoundError(f"Missing R2 baseline report for exclusion: {r2_report_path}")
    else:
        r2_rep = json.loads(r2_report_path.read_text(encoding="utf-8"))
        r2_ids = {s.get("id") for s in (r2_rep.get("samples") or []) if s.get("id")}
        for r in sealed_recs:
            if (
                r.get("layout_cohort") == LAYOUT_RETAIL
                and r.get("id") in r2_ids
                and r.get("source_family_id")
            ):
                r2_excluded_families.add(str(r["source_family_id"]))

    # Collect train merchant labels (simple trimmed, folded label check)
    train_merchants: Set[str] = set()
    for r in train_recs:
        if r.get("layout_cohort") == LAYOUT_RETAIL:
            gt = extract_gt_canonical_fields(r)
            nm = _norm_label(gt.get("seller_name"))
            if nm:
                train_merchants.add(nm)

    # 1. All real formal e-invoices across train / val / sealed_test
    formal_selected: List[Dict[str, Any]] = []
    formal_mst_fail_ids: List[str] = []
    for split_name, recs in (("train", train_recs), ("val", val_recs), ("sealed_test", sealed_recs)):
        for r in recs:
            if r.get("layout_cohort") not in FORMAL_COHORTS:
                continue
            gt = extract_gt_canonical_fields(r)
            mst_ok, mst_err = validate_vn_mst(gt.get("seller_tax_id"))
            entry = dict(r)
            entry["eval_split_origin"] = split_name
            entry["mst_mod11_ok"] = bool(mst_ok)
            entry["mst_mod11_error"] = mst_err
            formal_selected.append(entry)
            if not mst_ok:
                formal_mst_fail_ids.append(str(r.get("id")))

    # Deterministic sort for formal records
    formal_selected.sort(key=lambda x: (str(x.get("layout_cohort")), str(x.get("eval_split_origin")), str(x.get("id"))))

    # 2. Deterministic unseen real retail receipts from sealed_test (1 per source_family_id)
    retail_pool: List[Dict[str, Any]] = []
    for r in sealed_recs:
        if r.get("layout_cohort") != LAYOUT_RETAIL:
            continue
        fam = str(r.get("source_family_id") or "")
        if fam and fam in r2_excluded_families:
            continue
        gt = extract_gt_canonical_fields(r)
        n_gt = sum(1 for v in gt.values() if v not in (None, ""))
        if n_gt >= 2 and gt.get("total_amount") not in (None, ""):
            retail_pool.append(r)

    # Sort deterministically before shuffling, then pick max 1 per source_family_id
    retail_pool.sort(key=lambda x: str(x.get("id")))
    rng = random.Random(seed)
    rng.shuffle(retail_pool)

    seen_retail_fams: Set[str] = set()
    retail_selected: List[Dict[str, Any]] = []
    for r in retail_pool:
        fam = str(r.get("source_family_id") or r.get("id"))
        if fam in seen_retail_fams:
            continue
        seen_retail_fams.add(fam)
        gt = extract_gt_canonical_fields(r)
        seller_norm = _norm_label(gt.get("seller_name"))
        entry = dict(r)
        entry["eval_split_origin"] = "sealed_test"
        entry["merchant_in_train"] = bool(seller_norm and seller_norm in train_merchants)
        retail_selected.append(entry)
        if len(retail_selected) >= n_retail:
            break

    if len(retail_selected) < n_retail:
        raise RuntimeError(
            f"Only found {len(retail_selected)} eligible unseen non-R2 retail families (requested {n_retail})."
        )

    combined = formal_selected + retail_selected

    # Hard integrity checks
    seen_ids: Set[str] = set()
    seen_shas: Set[str] = set()
    corpus_root = corpus_dir.resolve()
    for rec in combined:
        rid = str(rec.get("id") or "")
        if not rid or rid in seen_ids:
            raise RuntimeError(f"Duplicate or empty record ID in benchmark manifest: {rid!r}")
        seen_ids.add(rid)

        sha = str(rec.get("sha256") or "")
        if sha:
            if sha in seen_shas:
                raise RuntimeError(f"Duplicate SHA-256 in benchmark manifest: {sha}")
            seen_shas.add(sha)

        rel = str(rec.get("image_relpath") or "")
        img_path = (corpus_dir / rel).resolve()
        if not rel or not img_path.is_relative_to(corpus_root) or not img_path.is_file():
            raise FileNotFoundError(f"Missing or invalid image for '{rid}': {rel}")

    cohort_counts = dict(Counter(str(r.get("layout_cohort")) for r in combined))
    retail_overlap_cnt = sum(1 for r in retail_selected if r.get("merchant_in_train"))

    return {
        "records": combined,
        "summary": {
            "benchmark": "vnextract_bench_v1",
            "seed": seed,
            "n_total": len(combined),
            "n_formal": len(formal_selected),
            "n_retail": len(retail_selected),
            "cohorts": cohort_counts,
            "r2_excluded_retail_families": len(r2_excluded_families),
            "formal_mst_mod11_fail_ids": formal_mst_fail_ids,
            "retail_merchant_in_train_count": retail_overlap_cnt,
            "retail_merchant_novel_count": len(retail_selected) - retail_overlap_cnt,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build VNExtract-Bench v1 real-invoice evaluation manifest.")
    parser.add_argument("--corpus-dir", type=Path, default=Path("data/research_corpus"))
    parser.add_argument("--n-retail", type=int, default=50)
    parser.add_argument("--seed", type=int, default=20261231)
    parser.add_argument("--out", type=Path, default=Path("data/research_corpus/vnextract_bench_v1.jsonl"))
    args = parser.parse_args()

    result = build_bench_v1(args.corpus_dir, n_retail=args.n_retail, seed=args.seed)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as f:
        for rec in result["records"]:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
