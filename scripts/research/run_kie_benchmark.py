# -*- coding: utf-8 -*-
"""
Real-Invoice Baseline Benchmark & 4-Bucket Error Attribution (Hybrid KIE 9x% — Phase R2).

Runs the current VNExtract extraction stack (`PaddleOCR -> VietOCR -> LayoutLMv3 FP32 49-BIO
+ Phase 4A/4B guards`) strictly on `data/research_corpus/sealed_test.jsonl`, refusing any
record tagged `is_synthetic=True` or not belonging to `sealed_test`.

Measures separately by `layout_cohort`:
- `vn_vat_b2b`: `invoice_number`, `seller_tax_id`, `total_amount`
- `vn_sales_einvoice`: `invoice_number`, `seller_tax_id`, `total_amount`
- `vn_retail_receipt`: `total_amount`, `invoice_date`, `seller_name`, `invoice_number`

Classifies every missed field into 4 mutually exclusive root-cause buckets:
1. `image_degradation`: Quality guard flagged blur/skew/low-contrast/uneven-lighting.
2. `ocr_error`: Ground-truth normalized value/digits absent from raw OCR text.
3. `kie_bio_error`: Ground-truth value IS present in raw OCR text, but model/refiner missed it.
4. `parser_or_table_error`: Conflict/formatting/partial-number mismatch while raw digits exist.
"""
from __future__ import annotations

import os

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "2")

import argparse
import json
import math
import random
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(PROJECT_ROOT), str(PROJECT_ROOT / "inference" / "web_app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from scripts.research.verify_corpus_layout import (  # noqa: E402
    LAYOUT_RETAIL,
    LAYOUT_SALES_EINVOICE,
    LAYOUT_VAT_B2B,
)

_NUM_CLEAN_RE = re.compile(r"[^\d,.\-]")
_DATE_RE = re.compile(r"(\d{1,2})[./\-](\d{1,2})[./\-](\d{4})")


def _fold(s: str) -> str:
    norm = unicodedata.normalize("NFD", str(s or "").lower())
    out = "".join(c for c in norm if unicodedata.category(c) != "Mn").replace("đ", "d")
    return re.sub(r"\s+", " ", out).strip()


def _digits_only(s: Any) -> str:
    return re.sub(r"\D", "", str(s or ""))


def parse_vn_amount(val: Any) -> Optional[float]:
    """Parse Vietnamese/English currency strings safely into float VND."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else None
    s = _NUM_CLEAN_RE.sub("", str(val).strip())
    if not s:
        return None
    if "," in s and "." in s:
        # Assume the last separator is the decimal separator
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            s = "".join(parts)
    elif "," in s:
        parts = s.split(",")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            s = "".join(parts)
        else:
            s = s.replace(",", ".")
    try:
        out = float(s)
        return out if math.isfinite(out) else None
    except ValueError:
        return None


def parse_date_canonical(val: Any) -> str:
    s = str(val or "")
    m = _DATE_RE.search(s)
    if not m:
        return ""
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= d <= 31 and 1 <= mo <= 12 and 1990 <= y <= 2035):
        return ""
    return f"{d:02d}/{mo:02d}/{y:04d}"


def normalize_invoice_number(val: Any) -> str:
    raw = str(val or "").strip()
    raw = re.sub(r"^(?:h|so|no)[:.\s\-]*", "", raw, flags=re.IGNORECASE).strip()
    digits = re.sub(r"\D", "", raw)
    if digits:
        return digits.lstrip("0") or "0"
    return _fold(raw)


def normalize_mst(val: Any) -> str:
    return re.sub(r"[\s\-]", "", str(val or "")).strip()


def _pick_first(gt: Dict[str, Any], keys: Tuple[str, ...]) -> Any:
    if not isinstance(gt, dict):
        return None
    folded_map = {_fold(k): v for k, v in gt.items()}
    for k in keys:
        fk = _fold(k)
        if fk in folded_map and folded_map[fk] not in (None, "", []):
            return folded_map[fk]
    return None


def extract_gt_canonical_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    """Map dataset-specific gt_parse keys into canonical evaluation fields."""
    gt = record.get("gt_parse") or {}
    cohort = record.get("layout_cohort")
    if cohort in (LAYOUT_VAT_B2B, LAYOUT_SALES_EINVOICE):
        return {
            "invoice_number": _pick_first(gt, ("sohoadon", "so hoa don", "invoice_number")),
            "seller_tax_id": _pick_first(gt, ("MST", "ma so thue", "seller_tax_id")),
            "total_amount": _pick_first(gt, ("TongTienAVAT", "tong cong tien thanh toan", "total_amount")),
        }
    return {
        "total_amount": _pick_first(gt, ("TOTAL_COST", "Tổng tiền", "Tổng cộng", "Tiền thanh toán", "Tổng tiền phải trả", "Tổng cộng tiền thanh toán", "Tong tien", "Tien thanh toan", "Tong tien phai tra")),
        "invoice_date": _pick_first(gt, ("TIMESTAMP", "Ngày", "Ngày bán", "Thời gian", "Ngay", "Ngay ban")),
        "seller_name": _pick_first(gt, ("SELLER", "Tên cửa hàng", "Tên đơn vị", "Ten cua hang")),
        "invoice_number": _pick_first(gt, ("Số hoá đơn", "Số hóa đơn", "Mã hóa đơn", "Số HĐ", "So hoa don", "Ma hoa don")),
    }


def match_field_value(field: str, gt_val: Any, pred_val: Any) -> bool:
    """Strict, deterministic exact-match comparison per canonical field type."""
    if gt_val is None or str(gt_val).strip() == "":
        return False
    if pred_val is None or str(pred_val).strip() == "":
        return False

    if field == "total_amount":
        ga = parse_vn_amount(gt_val)
        pa = parse_vn_amount(pred_val)
        if ga is None or pa is None:
            return False
        return abs(ga - pa) <= 1.0  # tolerate 1 VND float rounding

    if field == "seller_tax_id":
        gm, pm = normalize_mst(gt_val), normalize_mst(pred_val)
        return bool(gm) and gm == pm

    if field == "invoice_number":
        gn, pn = normalize_invoice_number(gt_val), normalize_invoice_number(pred_val)
        return bool(gn) and gn == pn

    if field == "invoice_date":
        gd, pd = parse_date_canonical(gt_val), parse_date_canonical(pred_val)
        return bool(gd) and gd == pd

    if field == "seller_name":
        gf, pf = _fold(str(gt_val)), _fold(str(pred_val))
        if not gf or not pf:
            return False
        # Exact match or full containment of the shorter merchant name (>= 5 chars)
        return gf == pf or (min(len(gf), len(pf)) >= 5 and (gf in pf or pf in gf))

    return _fold(str(gt_val)) == _fold(str(pred_val))


def classify_error_bucket(
    *,
    field: str,
    gt_val: Any,
    pred_val: Any,
    raw_ocr_text: str,
    quality_flags: List[str],
    has_numeric_conflict: bool = False,
) -> str:
    """Attribute a missed field to one of 4 root-cause buckets (or unknown_missing_ocr)."""
    # 1. Image quality degradation takes precedence when severe optical warnings fired
    optical_flags = {"LOW_CONTRAST", "BLURRY_IMAGE", "SEVERE_SKEW", "UNEVEN_LIGHTING", "LOW_RESOLUTION"}
    if any(f in optical_flags for f in (quality_flags or [])):
        return "image_degradation"

    # 1b. Never falsely blame OCR when the benchmark failed to capture raw OCR text!
    if not str(raw_ocr_text or "").strip():
        return "unknown_missing_ocr"

    # 2. Check whether the ground-truth string/digits appear in raw OCR text
    ocr_digits = _digits_only(raw_ocr_text)
    ocr_folded = _fold(raw_ocr_text)
    in_ocr = False
    if field == "total_amount":
        ga = parse_vn_amount(gt_val)
        if ga is not None:
            g_int = str(int(round(abs(ga))))
            in_ocr = bool(g_int) and g_int in ocr_digits
    elif field == "seller_tax_id":
        gm = _digits_only(gt_val)
        in_ocr = len(gm) >= 10 and gm in ocr_digits
    elif field == "invoice_number":
        gn = normalize_invoice_number(gt_val)
        in_ocr = len(gn) >= 3 and gn in ocr_digits
    elif field == "invoice_date":
        gd = parse_date_canonical(gt_val)
        if gd:
            d, m, y = gd.split("/")
            in_ocr = (gd in raw_ocr_text) or (f"{d}.{m}.{y}" in raw_ocr_text) or (f"{d}-{m}-{y}" in raw_ocr_text)
    else:
        gf = _fold(str(gt_val))
        tokens = [t for t in gf.split() if len(t) >= 3]
        in_ocr = bool(tokens) and sum(1 for t in tokens if t in ocr_folded) >= max(1, len(tokens) // 2)

    if not in_ocr:
        return "ocr_error"

    if has_numeric_conflict or (field == "total_amount" and pred_val not in (None, "", 0, 0.0)):
        return "parser_or_table_error"

    return "kie_bio_error"


def validate_sealed_test_records(records: List[Dict[str, Any]]) -> None:
    """Refuse synthetic or non-holdout records in the R2 real baseline benchmark."""
    for rec in records:
        if rec.get("is_synthetic") is True:
            raise ValueError(f"Refusing synthetic record in sealed_test benchmark: {rec.get('id')}")
        if rec.get("split") == "synthetic_train_only":
            raise ValueError(f"Refusing synthetic_train_only record in sealed_test: {rec.get('id')}")


def select_benchmark_subset(
    records: List[Dict[str, Any]],
    *,
    max_retail: int = 25,
    seed: int = 20261230,
) -> List[Dict[str, Any]]:
    """Select ALL formal e-invoices + deterministic retail sample with evaluable GT fields."""
    validate_sealed_test_records(records)
    vat = [r for r in records if r.get("layout_cohort") == LAYOUT_VAT_B2B]
    sales = [r for r in records if r.get("layout_cohort") == LAYOUT_SALES_EINVOICE]
    retail_all = [r for r in records if r.get("layout_cohort") == LAYOUT_RETAIL]
    # Prefer retail records that have at least 2 evaluable GT fields (incl. total_amount)
    retail_scored = []
    for r in retail_all:
        gt_c = extract_gt_canonical_fields(r)
        n_fields = sum(1 for v in gt_c.values() if v not in (None, ""))
        has_total = 1 if gt_c.get("total_amount") not in (None, "") else 0
        if has_total and n_fields >= 2:
            retail_scored.append(r)
    rng = random.Random(seed)
    rng.shuffle(retail_scored)
    return vat + sales + retail_scored[:max_retail]


def _percentile(values: List[float], pct: float) -> Optional[float]:
    if not values:
        return None
    sv = sorted(values)
    k = (len(sv) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sv[int(k)], 3)
    return round(sv[f] * (c - k) + sv[c] * (k - f), 3)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run R2 LayoutLMv3 FP32 baseline benchmark on sealed_test.")
    parser.add_argument("--corpus-dir", type=Path, default=Path("data/research_corpus"))
    parser.add_argument("--max-retail", type=int, default=25)
    parser.add_argument("--formal-only", action="store_true", help="Benchmark only vn_vat_b2b + vn_sales_einvoice")
    parser.add_argument("--seed", type=int, default=20261230)
    parser.add_argument("--out", type=Path, default=Path("data/research_corpus/baseline_r2_report.json"))
    args = parser.parse_args()

    sealed_path = args.corpus_dir / "sealed_test.jsonl"
    if not sealed_path.is_file():
        raise FileNotFoundError(f"Missing sealed_test.jsonl: {sealed_path}")

    with sealed_path.open("r", encoding="utf-8") as f:
        all_records = [json.loads(line) for line in f if line.strip()]

    subset = select_benchmark_subset(
        all_records,
        max_retail=0 if args.formal_only else args.max_retail,
        seed=args.seed,
    )
    print(f"[R2] Running baseline on {len(subset)} sealed_test images (CPU threads=2)...", flush=True)

    # Ensure LayoutLMv3 FP32 backend is active (offline mode scoped strictly to local CLI run)
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ["VNEXTRACT_EXTRACTION_BACKEND"] = "layoutlmv3"
    from inference.web_app import app as web_app_mod
    from src.pipeline.orchestrator import PipelineOrchestrator

    raw_capture: Dict[str, Any] = {}
    captured_ocr_words: List[str] = []
    _orig_stage2_ocr = web_app_mod.stage2_ocr

    def _capturing_stage2_ocr(*a: Any, **kw: Any):
        out = _orig_stage2_ocr(*a, **kw)
        if isinstance(out, tuple) and len(out) >= 2 and isinstance(out[1], (list, tuple)):
            captured_ocr_words.extend(str(w) for w in out[1])
        return out

    web_app_mod.stage2_ocr = _capturing_stage2_ocr

    def _capturing_pipeline(img_bytes: bytes, filename: str, log: Any, met: Any, enable_cloud_ai: bool = False):
        res = web_app_mod.run_full_pipeline(img_bytes, filename, log, met, enable_cloud_ai=enable_cloud_ai)
        raw_capture.clear()
        if isinstance(res, dict):
            raw_capture.update(res)
        return res

    latencies: List[float] = []
    cohort_metrics: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
        "n_docs": 0,
        "n_errors": 0,
        "field_total": Counter(),
        "field_correct": Counter(),
        "field_strict_correct": Counter(),
        "error_buckets": Counter(),
        "false_green_count": 0,
        "green_count": 0,
    })
    samples_out: List[Dict[str, Any]] = []

    for idx, rec in enumerate(subset, 1):
        img_path = args.corpus_dir / rec["image_relpath"]
        img_bytes = img_path.read_bytes()
        cohort = str(rec["layout_cohort"])
        cm = cohort_metrics[cohort]
        cm["n_docs"] += 1

        gt_fields = extract_gt_canonical_fields(rec)
        t0 = time.perf_counter()
        raw_capture.clear()
        captured_ocr_words.clear()
        status = "ok"
        err_msg = ""
        ext_flat: Dict[str, Any] = {}
        try:
            res = PipelineOrchestrator.extract_stateless_bytes(
                img_path.name,
                img_bytes,
                enable_cloud_ai=False,
                pipeline_fn=_capturing_pipeline,
            )
            ext_flat = res.get("extraction") or {}
        except Exception as exc:
            status = "error"
            err_msg = f"{type(exc).__name__}: {str(exc)[:180]}"
            cm["n_errors"] += 1
        elapsed = time.perf_counter() - t0
        latencies.append(elapsed)

        # Pull REAL raw OCR words captured from stage2_ocr (never fall back to raw_json!)
        raw_ocr_text = " ".join(captured_ocr_words).strip()

        qa = raw_capture.get("quality_assessment") or ext_flat.get("quality_assessment") or {}
        if isinstance(qa, str):
            try:
                qa = json.loads(qa)
            except Exception:
                qa = {}
        quality_flags = list(qa.get("reason_codes") or qa.get("flags") or qa.get("warnings") or []) if isinstance(qa, dict) else []
        has_num_conflict = "TABLE_NUMERIC_CONFLICT" in quality_flags

        pred_map = {
            "invoice_number": ext_flat.get("invoice_number"),
            "seller_tax_id": ext_flat.get("vendor_tax_id") or ext_flat.get("seller_tax_id"),
            "total_amount": ext_flat.get("total_amount"),
            "invoice_date": ext_flat.get("invoice_date"),
            "seller_name": ext_flat.get("vendor_name") or ext_flat.get("seller_name"),
        }

        raw_totals = raw_capture.get("totals") if isinstance(raw_capture.get("totals"), dict) else {}
        tier1_fields = {
            "invoice_number": ext_flat.get("invoice_number"),
            "invoice_date": ext_flat.get("invoice_date"),
            "seller_name": ext_flat.get("vendor_name") or ext_flat.get("seller_name"),
            "seller_tax_id": ext_flat.get("vendor_tax_id") or ext_flat.get("seller_tax_id"),
            "subtotal": ext_flat.get("net_amount") if ext_flat.get("net_amount") is not None else raw_totals.get("subtotal"),
            "vat_amount": ext_flat.get("vat_amount") if ext_flat.get("vat_amount") is not None else raw_totals.get("vat_amount"),
            "vat_rate": ext_flat.get("vat_rate") or raw_totals.get("vat_rate") or "",
            "vat_treatment": ext_flat.get("vat_treatment") or raw_capture.get("vat_treatment") or raw_totals.get("vat_treatment") or "",
            "total_amount": ext_flat.get("total_amount"),
            "line_items": res.get("line_items") or raw_capture.get("items") or [],
        }

        conf_sum = ext_flat.get("confidence_summary") or {}
        if isinstance(conf_sum, str):
            try:
                conf_sum = json.loads(conf_sum)
            except Exception:
                conf_sum = {}
        doc_tier = str((conf_sum or {}).get("overall_tier") or (conf_sum or {}).get("tier") or "").upper()
        is_green = doc_tier == "GREEN"
        if is_green:
            cm["green_count"] += 1

        doc_field_results: Dict[str, Any] = {}
        any_miss = False
        for fname, gval in gt_fields.items():
            if gval in (None, ""):
                continue
            cm["field_total"][fname] += 1
            pval = pred_map.get(fname)
            matched = (status == "ok") and match_field_value(fname, gval, pval)
            strict_ok = (status == "ok") and (str(gval).strip() == str(pval if pval is not None else "").strip())
            if strict_ok:
                cm["field_strict_correct"][fname] += 1
            if matched:
                cm["field_correct"][fname] += 1
                doc_field_results[fname] = {"ok": True, "strict_ok": strict_ok, "gt": gval, "pred": pval}
            else:
                any_miss = True
                bucket = (
                    "pipeline_exception"
                    if status != "ok"
                    else classify_error_bucket(
                        field=fname,
                        gt_val=gval,
                        pred_val=pval,
                        raw_ocr_text=raw_ocr_text,
                        quality_flags=quality_flags,
                        has_numeric_conflict=has_num_conflict,
                    )
                )
                cm["error_buckets"][bucket] += 1
                doc_field_results[fname] = {"ok": False, "strict_ok": False, "gt": gval, "pred": pval, "bucket": bucket}

        if is_green and any_miss:
            cm["false_green_count"] += 1

        samples_out.append({
            "id": rec["id"],
            "layout_cohort": cohort,
            "status": status,
            "error": err_msg,
            "latency_s": round(elapsed, 3),
            "engine": ext_flat.get("extraction_engine") or raw_capture.get("extraction_engine") or "unknown",
            "ocr_words_count": len(captured_ocr_words),
            "quality_flags": quality_flags,
            "doc_tier": doc_tier,
            "tier1_fields": tier1_fields,
            "fields": doc_field_results,
        })
        print(f"  [{idx}/{len(subset)}] {rec['id']} ({cohort}) {elapsed:.1f}s ocr_words={len(captured_ocr_words)} status={status}", flush=True)

    summary_cohorts: Dict[str, Any] = {}
    for cohort, cm in cohort_metrics.items():
        tot_f = sum(cm["field_total"].values())
        ok_f = sum(cm["field_correct"].values())
        strict_f = sum(cm["field_strict_correct"].values())
        summary_cohorts[cohort] = {
            "n_docs": cm["n_docs"],
            "n_errors": cm["n_errors"],
            "overall_normalized_match": round(ok_f / tot_f, 4) if tot_f else None,
            "overall_strict_exact_match": round(strict_f / tot_f, 4) if tot_f else None,
            "field_accuracy": {
                k: {
                    "correct": cm["field_correct"][k],
                    "strict_correct": cm["field_strict_correct"][k],
                    "total": cm["field_total"][k],
                    "normalized_match": round(cm["field_correct"][k] / cm["field_total"][k], 4),
                    "strict_exact_match": round(cm["field_strict_correct"][k] / cm["field_total"][k], 4),
                }
                for k in sorted(cm["field_total"].keys())
            },
            "error_buckets": dict(cm["error_buckets"]),
            "green_count": cm["green_count"],
            "false_green_count": cm["false_green_count"],
        }

    web_app_mod.stage2_ocr = _orig_stage2_ocr

    report = {
        "benchmark": "phase_r2_baseline_layoutlmv3_fp32",
        "backend": os.environ.get("VNEXTRACT_EXTRACTION_BACKEND"),
        "seed": args.seed,
        "n_images": len(subset),
        "latency_s": {
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "mean": round(sum(latencies) / len(latencies), 3) if latencies else None,
        },
        "cohorts": summary_cohorts,
        "samples": samples_out,
    }
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "n_images": report["n_images"],
        "latency_s": report["latency_s"],
        "cohorts": summary_cohorts,
    }, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
