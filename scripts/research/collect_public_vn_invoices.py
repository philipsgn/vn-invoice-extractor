# -*- coding: utf-8 -*-
"""
Public Vietnamese Invoice & Receipt Corpus Collector (Hybrid KIE 9x% — Phase R1).

Downloads ONLY verified, open, non-gated public Hugging Face datasets discovered via live probe:
1. `DThai/mcocr` (17.2 MB, 23 real VN formal e-invoices: 18 TT78 `1C/1K` VAT + 5 `2C` sales e-invoices)
2. `DThai/mcocr-test` (155.2 MB, 1,784 real VN receipts/bills with structured gt_parse JSON)
3. `tqhuyen/MC_OCR2021` (1.4 MB CSV, polygon BBox + KIE labels SELLER/ADDRESS/TIMESTAMP/TOTAL_COST)
   joined onto `wuiynosuy/Bill_dataset_vietnamese` JPGs (MC-OCR 2021 mobile photos)
4. `Shin056/vietnam_receipt_newcombined` (381.0 MB, 2,458 structured VN retail receipts incl. MST/VAT cases)

Explicitly EXCLUDES:
- `5CD-AI/Viet-OCR-VQA-flash2` (gated / 401 Unauthorized)
- `DThai/mcocr-test-1` (4.3 GB Faker-generated synthetic noise like "Jane Số, Hungary")
- `Shin056/vietnam_receipt_newcombined` (rendered white-square LaTeX `\\item` text, NOT invoice photos)

Filters every image live with `validate_image_quality()` + `classify_invoice_layout()`,
stores raw files strictly under git-ignored `data/research_corpus/`, and builds verified
zero-leakage `train.jsonl` / `val.jsonl` / `sealed_test.jsonl` + `corpus_audit_report.json`.
"""
from __future__ import annotations

import argparse
import ast
import csv
import io
import json
import sys
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pyarrow.parquet as pq
from huggingface_hub import hf_hub_download
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.research.verify_corpus_layout import (  # noqa: E402
    LAYOUT_REJECTED,
    LAYOUT_RETAIL,
    LAYOUT_VAT_B2B,
    classify_invoice_layout,
    compute_sha256,
    flatten_text_from_record,
    validate_image_quality,
    verify_and_write_corpus,
)


def _save_pil_or_bytes(img_cell: Any, dest_path: Path) -> bool:
    """Save a Hugging Face parquet image struct (`{'bytes': ..., 'path': ...}`) or PIL image as JPEG/PNG."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(img_cell, dict):
        raw_bytes = img_cell.get("bytes")
        if raw_bytes:
            with Image.open(io.BytesIO(raw_bytes)) as im:
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                im.save(dest_path, format="JPEG", quality=92)
            return True
        src_path = img_cell.get("path")
        if src_path and Path(src_path).is_file():
            with Image.open(src_path) as im:
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                im.save(dest_path, format="JPEG", quality=92)
            return True
        return False
    if isinstance(img_cell, (bytes, bytearray)):
        with Image.open(io.BytesIO(bytes(img_cell))) as im:
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            im.save(dest_path, format="JPEG", quality=92)
        return True
    return False


def _parse_gt_dict(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}
    s = raw.strip()
    if not s:
        return {}
    try:
        parsed = json.loads(s)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        try:
            parsed = ast.literal_eval(s)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}


def _safe_corpus_image_path(out_dir: Path, filename: str) -> Optional[Path]:
    """Validate single-segment basename and confirm resolved path stays inside `out_dir`."""
    raw = str(filename or "").strip()
    if not raw or "/" in raw or "\\" in raw or raw in (".", "..") or ".." in raw:
        return None
    root = out_dir.resolve()
    candidate = (root / raw).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if candidate.parent != root:
        return None
    return candidate


def _safe_unlink_corpus_image(corpus_dir: Path, img_path: Path) -> None:
    """Only unlink files strictly contained inside `<corpus_dir>/images`."""
    images_root = (corpus_dir / "images").resolve()
    try:
        resolved = img_path.resolve()
        resolved.relative_to(images_root)
    except ValueError:
        return
    resolved.unlink(missing_ok=True)


def _process_candidate(
    *,
    corpus_dir: Path,
    img_path: Path,
    rec_id: str,
    source_repo: str,
    split_origin: str,
    text_blob: str,
    gt_parse: Dict[str, Any],
    source_hint: Optional[str] = None,
    annotations: Optional[Dict[str, Any]] = None,
    has_bbox: bool = False,
    stats: Counter,
    accepted: List[Dict[str, Any]],
) -> bool:
    ok, qinfo = validate_image_quality(img_path)
    if not ok:
        stats[f"{source_repo}:rejected_img:{qinfo.get('reason', 'unknown')}"] += 1
        _safe_unlink_corpus_image(corpus_dir, img_path)
        return False

    cohort, signals = classify_invoice_layout(
        text_blob,
        metadata={"gt_parse": gt_parse, "source_hint": source_hint},
    )
    if cohort == LAYOUT_REJECTED:
        reason = signals[0] if signals else "rejected"
        stats[f"{source_repo}:rejected_layout:{reason}"] += 1
        _safe_unlink_corpus_image(corpus_dir, img_path)
        return False

    sha = compute_sha256(img_path)
    rel_path = img_path.resolve().relative_to(corpus_dir.resolve()).as_posix()
    record: Dict[str, Any] = {
        "id": rec_id,
        "source_repo": source_repo,
        "split_origin": split_origin,
        "layout_cohort": cohort,
        "layout_signals": signals,
        "sha256": sha,
        "dhash": qinfo["dhash"],
        "width": qinfo["width"],
        "height": qinfo["height"],
        "pixel_std": qinfo["pixel_std"],
        "aspect_ratio": qinfo["aspect_ratio"],
        "image_relpath": rel_path,
        "text_blob": text_blob[:4000],
        "gt_parse": gt_parse,
        "has_bbox": bool(has_bbox),
    }
    if annotations:
        record["annotations"] = annotations
    accepted.append(record)
    stats[f"{source_repo}:accepted:{cohort}"] += 1
    return True


def collect_dthai_b2b_vat(corpus_dir: Path, stats: Counter, accepted: List[Dict[str, Any]], max_items: int) -> None:
    """Collect ALL 23 real Vietnamese B2B VAT e-invoices from `DThai/mcocr`."""
    repo = "DThai/mcocr"
    out_dir = corpus_dir / "images" / "dthai_vat_b2b"
    parquet_files = [
        ("train", "data/train-00000-of-00001.parquet"),
        ("validation", "data/validation-00000-of-00001.parquet"),
        ("test", "data/test-00000-of-00001.parquet"),
    ]
    count = 0
    for sp, rel in parquet_files:
        try:
            local_pq = Path(hf_hub_download(repo_id=repo, repo_type="dataset", filename=rel))
            tbl = pq.read_table(local_pq)
            rows = tbl.to_pylist()
        except Exception as exc:
            print(f"[WARN] Failed {repo}/{rel}: {exc}", flush=True)
            continue
        for idx, row in enumerate(rows):
            if count >= max_items:
                return
            dest = out_dir / f"dthai_b2b_{sp}_{idx:04d}.jpg"
            if not _save_pil_or_bytes(row.get("image"), dest):
                stats[f"{repo}:skipped_no_image"] += 1
                continue
            gt_raw = _parse_gt_dict(row.get("ground_truth"))
            gt_parse = gt_raw.get("gt_parse") if isinstance(gt_raw.get("gt_parse"), dict) else gt_raw
            text_blob = flatten_text_from_record(gt_parse)
            if _process_candidate(
                corpus_dir=corpus_dir,
                img_path=dest,
                rec_id=f"dthai_b2b_{sp}_{idx:04d}",
                source_repo=repo,
                split_origin=sp,
                text_blob=text_blob,
                gt_parse=gt_parse,
                source_hint=LAYOUT_VAT_B2B,
                stats=stats,
                accepted=accepted,
            ):
                count += 1


def collect_dthai_mcocr_test(corpus_dir: Path, stats: Counter, accepted: List[Dict[str, Any]], max_items: int) -> None:
    """Collect real Vietnamese invoices/receipts from `DThai/mcocr-test`."""
    repo = "DThai/mcocr-test"
    out_dir = corpus_dir / "images" / "dthai_mcocr_test"
    parquet_files = [
        ("train", "data/train-00000-of-00001.parquet"),
        ("validation", "data/validation-00000-of-00001.parquet"),
        ("test", "data/test-00000-of-00001.parquet"),
    ]
    count = 0
    for sp, rel in parquet_files:
        if count >= max_items:
            break
        try:
            local_pq = Path(hf_hub_download(repo_id=repo, repo_type="dataset", filename=rel))
            tbl = pq.read_table(local_pq)
            rows = tbl.to_pylist()
        except Exception as exc:
            print(f"[WARN] Failed {repo}/{rel}: {exc}", flush=True)
            continue
        for idx, row in enumerate(rows):
            if count >= max_items:
                break
            dest = out_dir / f"dthai_m_{sp}_{idx:04d}.jpg"
            if not _save_pil_or_bytes(row.get("image"), dest):
                stats[f"{repo}:skipped_no_image"] += 1
                continue
            gt_raw = _parse_gt_dict(row.get("ground_truth"))
            gt_parse = gt_raw.get("gt_parse") if isinstance(gt_raw.get("gt_parse"), dict) else gt_raw
            text_blob = flatten_text_from_record(gt_parse)
            if _process_candidate(
                corpus_dir=corpus_dir,
                img_path=dest,
                rec_id=f"dthai_m_{sp}_{idx:04d}",
                source_repo=repo,
                split_origin=sp,
                text_blob=text_blob,
                gt_parse=gt_parse,
                source_hint=LAYOUT_RETAIL,
                stats=stats,
                accepted=accepted,
            ):
                count += 1


def collect_mcocr_with_bboxes(corpus_dir: Path, stats: Counter, accepted: List[Dict[str, Any]], max_items: int) -> None:
    """Join `tqhuyen/MC_OCR2021` polygon BBox CSV with `wuiynosuy/Bill_dataset_vietnamese` JPGs."""
    meta_repo = "tqhuyen/MC_OCR2021"
    img_repo = "wuiynosuy/Bill_dataset_vietnamese"
    out_dir = corpus_dir / "images" / "mcocr_bbox"
    out_dir.mkdir(parents=True, exist_ok=True)

    bbox_map: Dict[str, Dict[str, Any]] = {}
    for csv_name in ("mcocr_train_df.csv", "mcocr_val_sample_df.csv"):
        try:
            csv_path = Path(hf_hub_download(repo_id=meta_repo, repo_type="dataset", filename=csv_name))
            with csv_path.open("r", encoding="utf-8", errors="replace") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    img_id = str(row.get("img_id") or "").strip()
                    if img_id:
                        bbox_map[img_id] = dict(row)
        except Exception as exc:
            print(f"[WARN] Failed {meta_repo}/{csv_name}: {exc}", flush=True)

    print(f"[INFO] Loaded {len(bbox_map)} BBox annotations from {meta_repo}", flush=True)
    count = 0
    for img_id, ann in sorted(bbox_map.items()):
        if count >= max_items:
            break
        dest = _safe_corpus_image_path(out_dir, img_id)
        if dest is None:
            stats[f"{meta_repo}:rejected_unsafe_img_id"] += 1
            continue
        if not dest.is_file():
            try:
                dl = Path(hf_hub_download(repo_id=img_repo, repo_type="dataset", filename=img_id))
                with Image.open(dl) as im:
                    if im.mode not in ("RGB", "L"):
                        im = im.convert("RGB")
                    im.save(dest, format="JPEG", quality=92)
            except Exception:
                stats[f"{img_repo}:missing_image"] += 1
                continue

        texts = str(ann.get("anno_texts") or "").split("|||")
        labels = str(ann.get("anno_labels") or "").split("|||")
        gt_grouped: Dict[str, List[str]] = {}
        for t, lbl in zip(texts, labels):
            lbl_c = lbl.strip()
            t_c = t.strip()
            if lbl_c and t_c:
                gt_grouped.setdefault(lbl_c, []).append(t_c)
        gt_parse = {k: " ".join(v) for k, v in gt_grouped.items()}
        text_blob = " | ".join(texts)

        try:
            polys = ast.literal_eval(str(ann.get("anno_polygons") or "[]"))
            if not isinstance(polys, list):
                polys = []
        except Exception:
            polys = []

        if _process_candidate(
            corpus_dir=corpus_dir,
            img_path=dest,
            rec_id=f"mcocr_{Path(img_id).stem}",
            source_repo=f"{img_repo}+{meta_repo}",
            split_origin="mcocr_train_val",
            text_blob=text_blob,
            gt_parse=gt_parse,
            source_hint=LAYOUT_RETAIL,
            annotations={
                "anno_polygons": polys,
                "anno_texts": texts,
                "anno_labels": labels,
                "anno_image_quality": ann.get("anno_image_quality"),
            },
            has_bbox=len(polys) > 0,
            stats=stats,
            accepted=accepted,
        ):
            count += 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect and verify public Vietnamese invoice/receipt corpus.")
    parser.add_argument("--corpus-dir", type=Path, default=Path("data/research_corpus"))
    parser.add_argument("--max-per-source", type=int, default=400)
    parser.add_argument("--seed", type=int, default=20261230)
    parser.add_argument("--include-dthai-all", action="store_true", help="Collect all cached DThai/mcocr-test rows")
    args = parser.parse_args()

    corpus_dir: Path = args.corpus_dir
    corpus_dir.mkdir(parents=True, exist_ok=True)
    stats: Counter = Counter()
    accepted: List[Dict[str, Any]] = []

    print("[1/3] Collecting DThai/mcocr (real VN B2B VAT e-invoices)...", flush=True)
    collect_dthai_b2b_vat(corpus_dir, stats, accepted, max_items=max(args.max_per_source, 100))

    dthai_cap = 2000 if args.include_dthai_all else args.max_per_source
    print(f"[2/3] Collecting DThai/mcocr-test (structured VN receipts/bills, cap={dthai_cap})...", flush=True)
    collect_dthai_mcocr_test(corpus_dir, stats, accepted, max_items=dthai_cap)

    print("[3/3] Collecting MC-OCR 2021 with polygon BBoxes...", flush=True)
    collect_mcocr_with_bboxes(corpus_dir, stats, accepted, max_items=args.max_per_source)

    if not accepted:
        print("[ERROR] Zero accepted records collected — refusing to overwrite existing corpus artifacts.", flush=True)
        return 1

    raw_out = corpus_dir / "raw_accepted.jsonl"
    with raw_out.open("w", encoding="utf-8") as f:
        for rec in accepted:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print("[VERIFY] Running zero-leakage deduplication, dHash clustering & stratified splitting...", flush=True)
    manifest = verify_and_write_corpus(corpus_dir, raw_out, seed=args.seed)

    # Save collection stats alongside audit report
    summary = {
        "collection_stats": dict(sorted(stats.items())),
        "audit": manifest["audit"],
    }
    (corpus_dir / "collection_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
