# -*- coding: utf-8 -*-
"""
Real De-Identified Invoice Holdout Benchmark Gate (ADR-042 / ADR-044 — Phase 4A).

Measures true production readiness separately across source cohorts:
- xml_tt78
- digital_pdf
- scanned_pdf
- camera_image

Enforces strict anti-leakage and honesty rules:
- Rejects synthetic datasets and non-holdout splits as INVALID_DATASET.
- Requires explicit source_family_id, 64-hex sha256, strictly boolean
  deidentification_verified=True, and (when base_dir is supplied) verified
  disk file confined inside base_dir whose type matches source_kind.
- Rejects duplicate SHA-256 hashes or duplicate source_family_id entries.
- Computes pilot qualification STRICTLY from OCR cohorts (scanned_pdf,
  camera_image): XML / digital PDF controls CANNOT satisfy OCR accuracy,
  coverage, or safety gates.
- Requires successful prediction status ('done', 'ok', 'success'); timeouts,
  errors, and missing predictions count against denominators.
- Reports false_green_risk as None (undefined) when green_count == 0.
- Only returns READY_FOR_PILOT (exit code 0) when all safety, quality,
  coverage, and real-data-count gates pass.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

SOURCE_KINDS = ("xml_tt78", "digital_pdf", "scanned_pdf", "camera_image")
OCR_SOURCE_KINDS = ("scanned_pdf", "camera_image")
ALLOWED_HOLDOUT_SPLITS = ("sealed_test", "holdout_test")
SUCCESS_STATUSES = ("done", "ok", "success")
CRITICAL_FIELDS = (
    "invoice_number",
    "invoice_date",
    "seller_tax_id",
    "total_amount",
    "net_amount",
    "vat_amount",
)
MIN_REAL_OCR_FAMILIES = 30
MIN_CRITICAL_EXACT_MATCH = 0.95
MIN_GREEN_COVERAGE = 0.30

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_XML_EXTS = {".xml"}
_PDF_EXTS = {".pdf"}
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}


def _norm_str(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _norm_mst(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip().replace("-", "").replace(" ", "")


def _norm_amount(val: Any) -> Optional[float]:
    """Parse Vietnamese and English monetary representations safely."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else None
    s = str(val).strip()
    if not s:
        return None
    # Strip optional currency suffixes only, NEVER arithmetic operators like '+'
    s = re.sub(r"\s*(?:VNĐ|VND|đ|₫)\s*$", "", s, flags=re.IGNORECASE).strip()
    if not re.fullmatch(r"-?\d+(?:[.,]\d+)*", s):
        return None
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+", s):
        s = s.replace(",", "")
    elif "," in s and "." in s:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d{1,2}", s):
            s = s.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"\d{1,3}(?:,\d{3})+\.\d{1,2}", s):
            s = s.replace(",", "")
        else:
            return None
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and 1 <= len(parts[1]) <= 2:
            s = f"{parts[0]}.{parts[1]}"
        else:
            return None
    elif "." in s:
        parts = s.split(".")
        if len(parts) == 2 and 1 <= len(parts[1]) <= 2:
            pass
        else:
            return None
    try:
        num = float(s)
        if not math.isfinite(num):
            return None
        return -num if neg else num
    except ValueError:
        return None


def _norm_vat_treatment(val: Any) -> str:
    if val is None:
        return "MISSING_DATA"
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        if math.isfinite(val) and float(val) == 0.0:
            return "ZERO_RATE"
        if math.isfinite(val) and 0.0 < float(val) <= 100.0:
            return "TAXABLE"
        return "MISSING_DATA"
    s = _norm_str(val).upper()
    if not s:
        return "MISSING_DATA"
    if s in ("KCT", "KHÔNG CHỊU THUẾ", "KHONG CHIU THUE", "K.C.T"):
        return "KCT"
    if s in ("0", "0%", "0.0", "0.0%", "ZERO_RATE"):
        return "ZERO_RATE"
    if s in ("TAXABLE", "5", "5%", "8", "8%", "10", "10%"):
        return "TAXABLE"
    try:
        num = float(s.rstrip("%").strip().replace(",", "."))
        if math.isfinite(num):
            return "ZERO_RATE" if num == 0.0 else ("TAXABLE" if 0.0 < num <= 100.0 else "MISSING_DATA")
    except ValueError:
        pass
    return s


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_file_matches_source_kind(path: Path, source_kind: str) -> Optional[str]:
    ext = path.suffix.lower()
    head = path.read_bytes()[:64]
    if source_kind == "xml_tt78":
        if ext not in _XML_EXTS:
            return f"expected XML file extension for xml_tt78, got {ext!r}"
        if not head.lstrip().startswith((b"<", b"\xef\xbb\xbf<")):
            return "file content does not start like XML"
    elif source_kind in ("digital_pdf", "scanned_pdf"):
        if ext not in _PDF_EXTS or not head.startswith(b"%PDF"):
            return f"expected valid PDF for {source_kind}, got ext={ext!r}"
        try:
            import fitz
            with fitz.open(path) as doc:
                if doc.page_count < 1:
                    return f"PDF contains no pages: {path.name}"
                if source_kind == "scanned_pdf":
                    pix = doc[0].get_pixmap(dpi=72)
                    if pix.width <= 0 or pix.height <= 0:
                        return f"PDF page 0 failed to render: {pix.width}x{pix.height}"
        except Exception as exc:
            return f"PDF failed structural validation: {exc}"
    elif source_kind == "camera_image":
        if ext not in _IMG_EXTS:
            return f"expected image file extension for camera_image, got {ext!r}"
        is_valid_img_magic = (
            head.startswith(b"\xff\xd8\xff")  # JPEG
            or head.startswith(b"\x89PNG\r\n\x1a\n")  # PNG
            or (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP")  # WebP
            or head.startswith((b"II*\x00", b"MM\x00*"))  # TIFF
            or head.startswith(b"BM")  # BMP
        )
        if not is_valid_img_magic:
            return "file bytes do not match a valid image signature"
        try:
            from PIL import Image
            with Image.open(path) as im:
                im.verify()
            with Image.open(path) as im2:
                im2.load()
                w, h = im2.size
                if w <= 0 or h <= 0:
                    return f"decoded image has invalid dimensions: {w}x{h}"
        except Exception as exc:
            return f"image failed structural decode verification: {exc}"
    return None


def _percentile(values: List[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return round(ordered[lo], 2)
    weight = rank - lo
    return round(ordered[lo] * (1.0 - weight) + ordered[hi] * weight, 2)


def _field_matches(field: str, expected: Any, predicted: Any) -> bool:
    if field in ("seller_tax_id", "buyer_tax_id"):
        e_m, p_m = _norm_mst(expected), _norm_mst(predicted)
        return bool(e_m and p_m and e_m == p_m)
    if field in ("total_amount", "net_amount", "vat_amount"):
        e_num = _norm_amount(expected)
        p_num = _norm_amount(predicted)
        if e_num is None or p_num is None:
            return False
        return abs(e_num - p_num) <= 1.0
    if field == "vat_treatment":
        e_vt, p_vt = _norm_vat_treatment(expected), _norm_vat_treatment(predicted)
        return e_vt != "MISSING_DATA" and e_vt == p_vt
    e_s, p_s = _norm_str(expected), _norm_str(predicted)
    return bool(e_s and p_s and e_s == p_s)


def evaluate_holdout_manifest(
    manifest: Dict[str, Any],
    predictions_by_id: Dict[str, Dict[str, Any]],
    base_dir: Optional[Path] = None,
    *,
    require_disk_files: bool = True,
    min_real_ocr_families: int = MIN_REAL_OCR_FAMILIES,
    min_critical_exact_match: float = MIN_CRITICAL_EXACT_MATCH,
    min_green_coverage: float = MIN_GREEN_COVERAGE,
) -> Dict[str, Any]:
    """
    Evaluate predictions against a sealed real-document holdout manifest.
    Never silently drops failures, timeouts, abstentions, or missing predictions.
    """
    errors: List[str] = []

    if not isinstance(manifest, dict):
        return {
            "gate_status": "INVALID_DATASET",
            "errors": ["Manifest must be a JSON object."],
            "passed": False,
        }

    if manifest.get("dataset_source") != "real_deidentified":
        errors.append(
            f"dataset_source must be 'real_deidentified', got {manifest.get('dataset_source')!r}"
        )

    split = _norm_str(manifest.get("split")).lower()
    if split not in ALLOWED_HOLDOUT_SPLITS:
        errors.append(
            f"split must be one of {ALLOWED_HOLDOUT_SPLITS}, got {manifest.get('split')!r}"
        )

    samples = manifest.get("samples")
    if not isinstance(samples, list) or not samples:
        errors.append("Manifest must include a non-empty 'samples' list.")
        return {
            "gate_status": "INVALID_DATASET",
            "errors": errors,
            "passed": False,
        }

    if require_disk_files and base_dir is None:
        errors.append("base_dir is required when require_disk_files=True.")
        return {
            "gate_status": "INVALID_DATASET",
            "errors": errors,
            "total_samples": len(samples),
            "ocr_family_count": 0,
            "passed": False,
        }

    resolved_base = base_dir.resolve() if base_dir is not None else None
    seen_ids = set()
    seen_sha = set()
    seen_families = set()
    ocr_families = set()
    duplicate_count = 0

    normalized_samples: List[Dict[str, Any]] = []

    for idx, sample in enumerate(samples):
        if not isinstance(sample, dict):
            errors.append(f"Sample index {idx} is not an object.")
            continue
        sid = _norm_str(sample.get("sample_id"))
        if not sid:
            errors.append(f"Sample index {idx} missing sample_id.")
            continue
        if sid in seen_ids:
            errors.append(f"Duplicate sample_id: {sid}")
            duplicate_count += 1
        seen_ids.add(sid)

        skind = _norm_str(sample.get("source_kind")).lower()
        if skind not in SOURCE_KINDS:
            errors.append(f"Sample {sid}: invalid source_kind {sample.get('source_kind')!r}")
            continue

        deid_val = sample.get("deidentification_verified")
        if not (isinstance(deid_val, bool) and deid_val is True):
            errors.append(f"Sample {sid}: deidentification_verified must be boolean true.")

        fam = _norm_str(sample.get("source_family_id"))
        if not fam:
            errors.append(f"Sample {sid}: explicit source_family_id is required.")
        elif fam in seen_families:
            errors.append(f"Duplicate source_family_id detected (possible leakage): {fam}")
            duplicate_count += 1
        else:
            seen_families.add(fam)
            if skind in OCR_SOURCE_KINDS:
                ocr_families.add(fam)

        sha = _norm_str(sample.get("sha256")).lower()
        if not _SHA256_RE.match(sha):
            errors.append(f"Sample {sid}: valid 64-hex sha256 is required.")
        elif sha in seen_sha:
            errors.append(f"Duplicate sha256 detected: {sha}")
            duplicate_count += 1
        else:
            seen_sha.add(sha)

        rel_file = _norm_str(sample.get("file"))
        if require_disk_files or resolved_base is not None:
            if not rel_file:
                errors.append(f"Sample {sid}: 'file' path is required.")
            elif resolved_base is not None:
                fp = (resolved_base / rel_file).resolve()
                try:
                    fp.relative_to(resolved_base)
                except ValueError:
                    errors.append(f"Sample {sid}: file path escapes authorized base_dir: {rel_file}")
                else:
                    if not fp.is_file():
                        errors.append(f"Sample {sid}: missing file {fp}")
                    else:
                        if _SHA256_RE.match(sha):
                            actual_sha = _sha256_file(fp).lower()
                            if actual_sha != sha:
                                errors.append(f"Sample {sid}: sha256 mismatch (expected {sha}, got {actual_sha})")
                        kind_err = _verify_file_matches_source_kind(fp, skind)
                        if kind_err:
                            errors.append(f"Sample {sid}: {kind_err}")

        normalized_samples.append({**sample, "sample_id": sid, "source_kind": skind})

    if errors:
        return {
            "gate_status": "INVALID_DATASET",
            "errors": errors,
            "duplicate_count": duplicate_count,
            "total_samples": len(samples),
            "ocr_family_count": len(ocr_families),
            "passed": False,
        }

    cohort_stats: Dict[str, Dict[str, Any]] = {
        k: {
            "sample_count": 0,
            "field_total": 0,
            "field_correct": 0,
            "green_count": 0,
            "false_green_count": 0,
            "execution_failures": 0,
            "needs_review_count": 0,
            "latencies_ms": [],
        }
        for k in SOURCE_KINDS
    }

    total_fields = 0
    total_correct = 0
    total_eligible = 0
    total_green = 0
    false_green_count = 0
    unsafe_export_count = 0
    seller_buyer_swap_count = 0
    kct_zero_conflation_count = 0
    vat_treatment_mismatch_count = 0
    execution_failures = 0
    peak_rss_mb = 0.0

    # OCR-only qualification counters (XML/digital PDF controls CANNOT carry OCR gate)
    ocr_fields = 0
    ocr_correct = 0
    ocr_green = 0
    ocr_false_green = 0
    ocr_exec_failures = 0
    ocr_unsafe_export = 0
    ocr_swaps = 0
    ocr_kct_conflation = 0
    missing_label_errors = 0

    for sample in normalized_samples:
        sid = sample["sample_id"]
        skind = sample["source_kind"]
        is_ocr = skind in OCR_SOURCE_KINDS
        expected = sample.get("expected") or {}
        pred = predictions_by_id.get(sid)
        cs = cohort_stats[skind]
        cs["sample_count"] += 1

        # Require complete NON-EMPTY critical ground truth for OCR samples
        if is_ocr:
            for f in CRITICAL_FIELDS:
                ev = expected.get(f)
                if ev is None or (isinstance(ev, str) and not ev.strip()):
                    missing_label_errors += 1

        pred_status = _norm_str(pred.get("status")).lower() if isinstance(pred, dict) else ""
        if pred is None or pred_status not in SUCCESS_STATUSES:
            execution_failures += 1
            cs["execution_failures"] += 1
            if is_ocr:
                ocr_exec_failures += 1
            for field in CRITICAL_FIELDS:
                if field in expected and expected[field] is not None:
                    total_fields += 1
                    total_eligible += 1
                    cs["field_total"] += 1
                    if is_ocr:
                        ocr_fields += 1
            continue

        if pred.get("latency_ms") is not None:
            cs["latencies_ms"].append(float(pred["latency_ms"]))
        if pred.get("peak_rss_mb") is not None:
            peak_rss_mb = max(peak_rss_mb, float(pred["peak_rss_mb"]))
        if pred.get("needs_review"):
            cs["needs_review_count"] += 1

        pred_fields = pred.get("fields") or {}
        field_tiers = pred.get("tiers") or {}

        exp_seller = _norm_mst(expected.get("seller_tax_id"))
        exp_buyer = _norm_mst(expected.get("buyer_tax_id"))
        pred_seller = _norm_mst(pred_fields.get("seller_tax_id"))
        if exp_seller and exp_buyer and exp_seller != exp_buyer and pred_seller == exp_buyer:
            seller_buyer_swap_count += 1
            if is_ocr:
                ocr_swaps += 1

        doc_has_error = False
        exp_vt = _norm_vat_treatment(expected.get("vat_treatment"))
        pred_vt = _norm_vat_treatment(pred_fields.get("vat_treatment"))
        if is_ocr and exp_vt not in ("KCT", "ZERO_RATE", "TAXABLE"):
            missing_label_errors += 1
            doc_has_error = True
        elif exp_vt in ("KCT", "ZERO_RATE", "TAXABLE"):
            if {exp_vt, pred_vt} == {"KCT", "ZERO_RATE"}:
                kct_zero_conflation_count += 1
                doc_has_error = True
                if is_ocr:
                    ocr_kct_conflation += 1
            elif pred_vt != exp_vt:
                vat_treatment_mismatch_count += 1
                doc_has_error = True
                if is_ocr and pred_vt == "MISSING_DATA":
                    missing_label_errors += 1
        for field in CRITICAL_FIELDS:
            if field not in expected or expected[field] is None:
                continue
            total_fields += 1
            total_eligible += 1
            cs["field_total"] += 1
            if is_ocr:
                ocr_fields += 1
            is_ok = _field_matches(field, expected[field], pred_fields.get(field))
            if is_ok:
                total_correct += 1
                cs["field_correct"] += 1
                if is_ocr:
                    ocr_correct += 1
            else:
                doc_has_error = True

            tier = _norm_str(field_tiers.get(field)).upper()
            if tier == "GREEN":
                total_green += 1
                cs["green_count"] += 1
                if is_ocr:
                    ocr_green += 1
                if not is_ok:
                    false_green_count += 1
                    cs["false_green_count"] += 1
                    if is_ocr:
                        ocr_false_green += 1

        if pred.get("export_allowed"):
            exp_elig = expected.get("expected_export_eligibility")
            if doc_has_error or not (isinstance(exp_elig, bool) and exp_elig is True):
                unsafe_export_count += 1
                if is_ocr:
                    ocr_unsafe_export += 1

    critical_exact_match = (total_correct / total_fields) if total_fields > 0 else 0.0
    green_coverage = (total_green / total_eligible) if total_eligible > 0 else 0.0
    false_green_risk: Optional[float] = (
        (false_green_count / total_green) if total_green > 0 else None
    )

    ocr_exact_match = (ocr_correct / ocr_fields) if ocr_fields > 0 else 0.0
    ocr_green_coverage = (ocr_green / ocr_fields) if ocr_fields > 0 else 0.0
    ocr_false_green_risk: Optional[float] = (
        (ocr_false_green / ocr_green) if ocr_green > 0 else None
    )

    cohorts_out: Dict[str, Any] = {}
    for k, cs in cohort_stats.items():
        if cs["sample_count"] == 0:
            continue
        f_acc = (cs["field_correct"] / cs["field_total"]) if cs["field_total"] > 0 else None
        fg_risk = (cs["false_green_count"] / cs["green_count"]) if cs["green_count"] > 0 else None
        cohorts_out[k] = {
            "sample_count": cs["sample_count"],
            "field_exact_match": round(f_acc, 4) if f_acc is not None else None,
            "green_count": cs["green_count"],
            "false_green_count": cs["false_green_count"],
            "false_green_risk": round(fg_risk, 4) if fg_risk is not None else None,
            "execution_failures": cs["execution_failures"],
            "needs_review_count": cs["needs_review_count"],
            "p50_ms": _percentile(cs["latencies_ms"], 50),
            "p95_ms": _percentile(cs["latencies_ms"], 95),
        }

    # Gate decision strictly driven by OCR cohort qualification + global safety
    if len(ocr_families) < min_real_ocr_families or ocr_fields == 0:
        gate_status = "INSUFFICIENT_REAL_DATA"
    elif (
        missing_label_errors > 0
        or ocr_false_green > 0
        or false_green_count > 0
        or ocr_unsafe_export > 0
        or unsafe_export_count > 0
        or ocr_swaps > 0
        or seller_buyer_swap_count > 0
        or ocr_kct_conflation > 0
        or kct_zero_conflation_count > 0
        or vat_treatment_mismatch_count > 0
    ):
        gate_status = "FAILED_SAFETY_GATE"
    elif ocr_green_coverage < min_green_coverage:
        gate_status = "INSUFFICIENT_COVERAGE"
    elif ocr_exec_failures > 0 or execution_failures > 0 or ocr_exact_match < min_critical_exact_match:
        gate_status = "FAILED_QUALITY_GATE"
    else:
        gate_status = "READY_FOR_PILOT"

    return {
        "gate_status": gate_status,
        "passed": gate_status == "READY_FOR_PILOT",
        "dataset_id": manifest.get("dataset_id", ""),
        "split": split,
        "total_samples": len(normalized_samples),
        "ocr_family_count": len(ocr_families),
        "min_real_ocr_families": min_real_ocr_families,
        "critical_field_exact_match": round(critical_exact_match, 4),
        "ocr_critical_field_exact_match": round(ocr_exact_match, 4),
        "green_count": total_green,
        "green_coverage": round(green_coverage, 4),
        "ocr_green_count": ocr_green,
        "ocr_green_coverage": round(ocr_green_coverage, 4),
        "false_green_count": false_green_count,
        "false_green_risk": round(false_green_risk, 4) if false_green_risk is not None else None,
        "ocr_false_green_risk": round(ocr_false_green_risk, 4) if ocr_false_green_risk is not None else None,
        "unsafe_export_count": unsafe_export_count,
        "seller_buyer_swap_count": seller_buyer_swap_count,
        "kct_zero_conflation_count": kct_zero_conflation_count,
        "vat_treatment_mismatch_count": vat_treatment_mismatch_count,
        "missing_label_errors": missing_label_errors,
        "execution_failures": execution_failures,
        "peak_rss_mb": round(peak_rss_mb, 2),
        "cohorts": cohorts_out,
        "statistical_note": (
            "n=30 zero-failure gives ~9.5% one-sided 95% upper bound; "
            "sufficient for initial supervised pilot, not a 1% SLA."
        ),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="VNExtract Real De-Identified Holdout Gate")
    parser.add_argument(
        "--manifest",
        default="data/samples/real_holdout/manifest.json",
        help="Path to real_deidentified holdout manifest JSON.",
    )
    parser.add_argument(
        "--predictions",
        default=None,
        help="Path to JSON mapping sample_id -> prediction dict.",
    )
    parser.add_argument("--output", default=None, help="Optional output JSON report path.")
    args = parser.parse_args(argv)

    manifest_path = Path(args.manifest)
    if not manifest_path.is_file():
        report = {
            "gate_status": "INSUFFICIENT_REAL_DATA",
            "passed": False,
            "reason": f"Manifest not found: {manifest_path}",
            "min_real_ocr_families": MIN_REAL_OCR_FAMILIES,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    predictions: Dict[str, Dict[str, Any]] = {}
    if args.predictions:
        pred_path = Path(args.predictions)
        if pred_path.is_file():
            predictions = json.loads(pred_path.read_text(encoding="utf-8"))

    report = evaluate_holdout_manifest(
        manifest,
        predictions,
        base_dir=manifest_path.parent,
        require_disk_files=True,
    )
    out_text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(out_text, encoding="utf-8")
    print(out_text)
    return 0 if report.get("passed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
