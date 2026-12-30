# -*- coding: utf-8 -*-
"""
Corpus Layout, Quality, and Zero-Leakage Split Verifier (Hybrid KIE 9x% — Phase R1).

Separates genuine Vietnamese invoice/receipt layouts cleanly into:
- `vn_vat_b2b`: TT78 `1C/1K` B2B VAT e-invoices (GTGT, MST, ký hiệu HĐ, tiền thuế).
- `vn_sales_einvoice`: TT78 `2C/2K` formal sales e-invoices (hóa đơn bán hàng điện tử).
- `vn_retail_receipt`: Retail bills / POS receipts / MC-OCR bills.
- `rejected_non_invoice`: Non-invoice docs, Faker/synthetic garbage, tiny/blank text.

Enforces zero-leakage splitting:
1. Exact SHA-256 deduplication (keeping the richest record).
2. Perceptual dHash (64-bit) near-duplicate clustering (Hamming distance <= 4) via exact
   union-find connected components (`union_find_connected_components`) so any pair within
   threshold is mathematically guaranteed to share ONE `source_family_id`.
3. Stratified split by `source_family_id` using `family_cohort` (without overwriting each
   record's own `layout_cohort`). Mixed-cohort families are routed strictly to `train`.
4. Hard post-split assertions: 0 SHA-256 overlap, 0 `source_family_id` overlap, and
   0 cross-split dHash pairs with Hamming distance <= `dhash_threshold`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

LAYOUT_VAT_B2B = "vn_vat_b2b"
LAYOUT_SALES_EINVOICE = "vn_sales_einvoice"
LAYOUT_RETAIL = "vn_retail_receipt"
LAYOUT_REJECTED = "rejected_non_invoice"
VALID_COHORTS = (LAYOUT_VAT_B2B, LAYOUT_SALES_EINVOICE, LAYOUT_RETAIL)

# Strong Vietnamese B2B VAT / TT78 formal e-invoice signals (normalized lowercase, ASCII-folded).
_VAT_B2B_STRONG_PATTERNS = (
    ("gtgt_title", r"hoa don gia tri gia tang|vat invoice|hoa don gtgt"),
    ("serial_vat_tt78", r"\b1[ck]\d{2}[a-z]{2,4}\b"),
    ("serial_sales_tt78", r"\b2[ck]\d{2}[a-z]{2,4}\b"),
    ("ky_hieu_mau_so", r"kyhieuhoadon|ky hieu hoa don|mau so"),
    ("tong_tien_avat", r"tongtienavat"),
    ("vat_amount", r"tien thue gtgt|thue suat gtgt|thue gtgt|thue suat|vat_amount|vat\s*(?:5|8|10)%"),
    ("tax_code", r"ma so thue|\bmst\b|seller_tax_id|buyer_tax_id"),
    ("invoice_no", r"sohoadon|so hoa don|so hd\b|invoice_number"),
)

# Retail receipt / bill signals (MC-OCR, VinCommerce, Co.op, POS receipts).
_RETAIL_PATTERNS = (
    ("retail_title", r"hoa don ban hang|phieu thanh toan|phieu tinh tien|bien lai|hao don ban hang|hoa don thanh toan"),
    ("store_header", r"ten cua hang|ten don vi|chi nhanh|sieu thi|minimart|vincommerce|co\.?op|circle k|bach hoa"),
    ("line_items_header", r"ten hang|ten san pham|mat hang|ten mon|so luong|don gia|thanh tien|\bdvt\b"),
    ("totals", r"tong tien|tong cong|tien thanh toan|tien mat|tien khach dua|tien tra lai|tien thoi"),
    ("receipt_meta", r"thu ngan|nvbh|so quay|gio vao|gio ra|ngay ban|ma hd|so hoa don|so hoa don|bill"),
)

# Synthetic Faker / non-invoice noise markers (discovered in live HF probe).
_SYNTHETIC_GARBAGE_RE = re.compile(
    r"(?:janephuong|janehuyen|janequan|janexa|janethixa|janethanhpho|"
    r"johnphuong|johnhuyen|johnquan|johnxa|johnthixa|johnthanhpho|"
    r"jane duong|jane so|jane khu|john to|john ngo|john lang|"
    r"bui va doi tac|duong va doi tac|dang va doi tac|"
    r"hungary|azerbaijan|sweden|belgium|belarus)",
    re.IGNORECASE,
)

# Non-invoice document markers (ID cards, textbooks, legal articles).
_NON_INVOICE_RE = re.compile(
    r"(?:can cuoc cong dan|chung minh nhan dan|giay phep lai xe|ho chieu|so ho khau|"
    r"cong hoa xa hoi chu nghia viet nam.{0,40}doc lap tu do hanh phuc.{0,80}can cuoc)",
    re.IGNORECASE,
)

_MST_DIGIT_RE = re.compile(r"\b\d{10}(?:-\d{3})?\b")
_DHASH_HEX_RE = re.compile(r"^[0-9a-f]{16}$")
_DHASH_THRESHOLD = 4


def _fold_text(text: str) -> str:
    """Lowercase and strip Vietnamese diacritics for robust pattern matching."""
    if not text:
        return ""
    norm = unicodedata.normalize("NFD", str(text).lower())
    no_marks = "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")
    no_marks = no_marks.replace("đ", "d")
    return re.sub(r"\s+", " ", no_marks).strip()


def flatten_text_from_record(text_or_obj: Any) -> str:
    """Recursively flatten dict/list/JSON-string ground truth into a single searchable text blob."""
    if text_or_obj is None:
        return ""
    if isinstance(text_or_obj, str):
        s = text_or_obj.strip()
        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                parsed = json.loads(s)
                return flatten_text_from_record(parsed)
            except Exception:
                return s
        return s
    if isinstance(text_or_obj, dict):
        parts: List[str] = []
        for k, v in text_or_obj.items():
            parts.append(str(k))
            parts.append(flatten_text_from_record(v))
        return " | ".join(p for p in parts if p)
    if isinstance(text_or_obj, (list, tuple)):
        return " | ".join(flatten_text_from_record(x) for x in text_or_obj if x is not None)
    return str(text_or_obj)


def classify_invoice_layout(
    text_blob: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Tuple[str, List[str]]:
    """Classify a document into `vn_vat_b2b`, `vn_sales_einvoice`, `vn_retail_receipt`, or `rejected_non_invoice`."""
    meta = metadata or {}
    combined = f"{text_blob or ''} {flatten_text_from_record(meta.get('gt_parse'))}".strip()
    folded = _fold_text(combined)

    if len(folded) < 20:
        return LAYOUT_REJECTED, ["text_too_short"]

    if _SYNTHETIC_GARBAGE_RE.search(folded):
        return LAYOUT_REJECTED, ["synthetic_faker_noise"]

    if "\\item" in str(text_blob or "").lower() or "latex" in str(meta.get("source_repo") or "").lower():
        return LAYOUT_REJECTED, ["rendered_latex_text"]

    if _NON_INVOICE_RE.search(folded):
        return LAYOUT_REJECTED, ["non_invoice_id_document"]

    vat_signals = [name for name, pat in _VAT_B2B_STRONG_PATTERNS if re.search(pat, folded)]
    retail_signals = [name for name, pat in _RETAIL_PATTERNS if re.search(pat, folded)]

    # Strict TT78 formal e-invoice vs POS/retail separation:
    # - `2C/2K` serials are formal TT78 sales invoices (`vn_sales_einvoice`), NOT GTGT VAT invoices.
    # - `1C/1K` serials or explicit GTGT title with tax/invoice structure are `vn_vat_b2b`.
    # - Phone numbers MUST NOT trigger MST heuristics; POS receipts stay strictly `vn_retail_receipt`.
    _pos_markers = (
        "phieu tinh tien",
        "quay",
        "bao gom thue gtgt",
        "khach hang than thiet",
        "nhan vien",
        "co gia tri xuat hoa don gtgt",
        "thu ngan",
        "tien thoi",
        "tien khach dua",
        "wifi",
        "pass:",
        "ban: mang ve",
        "nguon | pos",
        "khach le",
        "co.opmart",
        "co.opfood",
        "co.op food",
        "vincommerce",
        "minimart",
        "cua hang",
        "ten cua hang",
    )
    is_pos_receipt = any(w in folded for w in _pos_markers)
    has_vat_serial = "serial_vat_tt78" in vat_signals
    has_sales_serial = "serial_sales_tt78" in vat_signals
    has_gtgt_title = "gtgt_title" in vat_signals
    has_vat_context = any(s in vat_signals for s in ("tax_code", "vat_amount", "tong_tien_avat", "ky_hieu_mau_so"))

    if not is_pos_receipt:
        if (has_vat_serial or has_gtgt_title) and has_vat_context:
            return LAYOUT_VAT_B2B, vat_signals
        if has_sales_serial and (has_vat_context or "invoice_no" in vat_signals):
            return LAYOUT_SALES_EINVOICE, vat_signals

    # Retail receipt criteria: at least 2 distinct receipt clues, or 1 retail signal + Vietnamese total/item clues.
    if len(retail_signals) >= 2:
        return LAYOUT_RETAIL, retail_signals
    if len(retail_signals) >= 1 and len(vat_signals) >= 1:
        return LAYOUT_RETAIL, retail_signals + vat_signals

    return LAYOUT_REJECTED, ["insufficient_invoice_signals"]


def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    """Compute a 64-bit perceptual difference hash (16 hex chars)."""
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
    arr = np.asarray(gray, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    bits = 0
    for val in diff.flatten():
        bits = (bits << 1) | int(bool(val))
    hex_len = (hash_size * hash_size) // 4
    return f"{bits:0{hex_len}x}"


def hamming_distance(h1: str, h2: str) -> int:
    """Return Hamming distance between two equal-length hex dHash strings."""
    if not h1 or not h2 or len(h1) != len(h2):
        return 64
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_image_quality(
    img_path: Path,
    *,
    min_dim: int = 250,
    min_std: float = 10.0,
    max_aspect: float = 5.5,
) -> Tuple[bool, Dict[str, Any]]:
    """Validate image readability, resolution, non-blank variance, and aspect ratio."""
    try:
        with Image.open(img_path) as im:
            im.load()
            w, h = im.size
            arr = np.asarray(im.convert("L"), dtype=np.float32)
            px_std = float(arr.std())
            dhash = compute_dhash(im)
    except Exception as exc:
        return False, {"reason": f"corrupt_image:{type(exc).__name__}"}

    aspect = max(w, h) / max(1.0, float(min(w, h)))
    info = {
        "width": int(w),
        "height": int(h),
        "pixel_std": round(px_std, 2),
        "aspect_ratio": round(aspect, 2),
        "dhash": dhash,
    }
    if min(w, h) < min_dim:
        info["reason"] = "resolution_too_low"
        return False, info
    if px_std <= min_std:
        info["reason"] = "blank_or_low_contrast"
        return False, info
    if aspect > max_aspect:
        info["reason"] = "extreme_aspect_ratio"
        return False, info
    # Reject ultra-flat pure-white square text renders (e.g., LaTeX bullet images like Shin056)
    border_px = np.concatenate([arr[0, :], arr[-1, :], arr[:, 0], arr[:, -1]])
    border_white_ratio = float(np.mean(border_px >= 250.0))
    interior_ink_ratio = float(np.mean(arr < 200.0))
    if abs(aspect - 1.0) <= 0.05 and border_white_ratio >= 0.99 and interior_ink_ratio <= 0.08:
        info["reason"] = "synthetic_white_text_render"
        return False, info
    return True, info


def _record_richness_score(rec: Dict[str, Any]) -> Tuple[int, int, int, int]:
    """Prefer richer ground truth (BBox > structured JSON > plain text) and higher resolution."""
    has_bbox = 1 if rec.get("has_bbox") else 0
    cohort_rank = {LAYOUT_VAT_B2B: 2, LAYOUT_SALES_EINVOICE: 1}.get(rec.get("layout_cohort"), 0)
    has_gt = 1 if isinstance(rec.get("gt_parse"), dict) and len(rec.get("gt_parse") or {}) > 0 else 0
    area = int(rec.get("width") or 0) * int(rec.get("height") or 0)
    return (cohort_rank, has_bbox, has_gt, area)


def build_zero_leakage_splits(
    records: List[Dict[str, Any]],
    *,
    seed: int = 20261230,
    test_ratio: float = 0.2,
    val_ratio: float = 0.1,
    dhash_threshold: int = _DHASH_THRESHOLD,
) -> Dict[str, Any]:
    """
    Deduplicate exact SHA-256, cluster near-duplicates via exact dHash union-find
    connected components (`dhash_threshold=4` by default) into `source_family_id`,
    preserve each record's own `layout_cohort`, route mixed-cohort families to `train`,
    and verify 0 SHA-256, 0 `source_family_id`, and 0 cross-split dHash<=threshold pairs.
    """
    # Step 1: Reject non-invoices if any slipped in, and dedup exact SHA-256 keeping richest record.
    by_sha: Dict[str, Dict[str, Any]] = {}
    dup_exact = 0
    rejected_count = 0
    for rec in records:
        if rec.get("layout_cohort") not in VALID_COHORTS:
            rejected_count += 1
            continue
        sha = str(rec.get("sha256") or "").strip().lower()
        if not sha:
            rejected_count += 1
            continue
        dh_obj = rec.get("dhash")
        if not isinstance(dh_obj, str):
            raise ValueError(f"Record {rec.get('id')} dhash must be a 16-hex string, got: {type(dh_obj).__name__}")
        dh_raw = dh_obj.strip().lower()
        if not _DHASH_HEX_RE.match(dh_raw):
            raise ValueError(f"Record {rec.get('id')} is missing a valid 16-hex dhash: {dh_obj!r}")
        rec_norm = dict(rec)
        rec_norm["sha256"] = sha
        rec_norm["dhash"] = dh_raw
        prev = by_sha.get(sha)
        if prev is None:
            by_sha[sha] = rec_norm
        else:
            dup_exact += 1
            if _record_richness_score(rec_norm) > _record_richness_score(prev):
                by_sha[sha] = rec_norm

    unique_recs = sorted(by_sha.values(), key=lambda r: str(r.get("sha256")))
    n = len(unique_recs)

    # Step 2: Exact Union-Find connected components by perceptual dHash Hamming distance <= threshold.
    # Zero silent cap: mathematically guarantees NO cross-split pair has dHash distance <= dhash_threshold.
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    dhash_ints = [int(r["dhash"], 16) for r in unique_recs]
    for i in range(n):
        hi = dhash_ints[i]
        for j in range(i + 1, n):
            hj = dhash_ints[j]
            if (hi ^ hj).bit_count() <= dhash_threshold:
                union(i, j)

    clusters: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for i, r in enumerate(unique_recs):
        clusters[find(i)].append(r)

    family_items: List[Tuple[str, str, bool, List[Dict[str, Any]]]] = []
    near_dup_merges = 0
    mixed_cohort_families = 0
    for members in clusters.values():
        members_sorted = sorted(members, key=lambda r: str(r["sha256"]))
        fam_digest = hashlib.sha256(str(members_sorted[0]["sha256"]).encode("utf-8")).hexdigest()[:16]
        fam_id = f"fam_{fam_digest}"
        distinct_cohorts = {str(m["layout_cohort"]) for m in members_sorted}
        is_mixed = len(distinct_cohorts) > 1
        if is_mixed:
            mixed_cohort_families += 1
        # Stratify using separate `family_cohort` WITHOUT mutating per-record `layout_cohort`.
        if LAYOUT_VAT_B2B in distinct_cohorts:
            family_cohort = LAYOUT_VAT_B2B
        elif LAYOUT_SALES_EINVOICE in distinct_cohorts:
            family_cohort = LAYOUT_SALES_EINVOICE
        else:
            family_cohort = LAYOUT_RETAIL
        if len(members_sorted) > 1:
            near_dup_merges += len(members_sorted) - 1
        for m in members_sorted:
            m["source_family_id"] = fam_id
            m["family_cohort"] = family_cohort
            m["mixed_cohort_family"] = is_mixed
        family_items.append((fam_id, family_cohort, is_mixed, members_sorted))

    # Step 3: Stratified split by `source_family_id` inside each pure cohort.
    # Any mixed-cohort family is routed strictly to `train` (never `val` or `sealed_test`).
    rng = random.Random(seed)
    by_cohort: Dict[str, List[Tuple[str, List[Dict[str, Any]]]]] = defaultdict(list)
    splits: Dict[str, List[Dict[str, Any]]] = {"train": [], "val": [], "sealed_test": []}
    for fam_id, family_cohort, is_mixed, members in sorted(family_items, key=lambda x: x[0]):
        if is_mixed:
            splits["train"].extend(members)
        else:
            by_cohort[family_cohort].append((fam_id, members))

    for cohort, fams in sorted(by_cohort.items()):
        shuffled = list(fams)
        rng.shuffle(shuffled)
        nf = len(shuffled)
        if nf == 0:
            continue
        if nf in (1, 2):
            n_test, n_val = 1, 0
        else:
            n_test = max(1, round(nf * test_ratio))
            n_val = max(1, round(nf * val_ratio)) if nf >= 5 else 0
            if n_test + n_val >= nf:
                n_val = max(0, nf - n_test - 1)
        for idx, (_fam_id, members) in enumerate(shuffled):
            if idx < n_test:
                splits["sealed_test"].extend(members)
            elif idx < n_test + n_val:
                splits["val"].extend(members)
            else:
                splits["train"].extend(members)

    # Step 4: Hard zero-leakage assertions (SHA-256, source_family_id, AND cross-split dHash<=threshold).
    split_shas = {k: {r["sha256"] for r in v} for k, v in splits.items()}
    split_fams = {k: {r["source_family_id"] for r in v} for k, v in splits.items()}
    sha_overlap = (
        len(split_shas["train"] & split_shas["val"])
        + len(split_shas["train"] & split_shas["sealed_test"])
        + len(split_shas["val"] & split_shas["sealed_test"])
    )
    fam_overlap = (
        len(split_fams["train"] & split_fams["val"])
        + len(split_fams["train"] & split_fams["sealed_test"])
        + len(split_fams["val"] & split_fams["sealed_test"])
    )
    split_hashes = {
        k: [int(r["dhash"], 16) for r in v if r.get("dhash")]
        for k, v in splits.items()
    }
    cross_split_near_dup_pairs = 0
    for sp_a, sp_b in (("train", "val"), ("train", "sealed_test"), ("val", "sealed_test")):
        ha_list, hb_list = split_hashes[sp_a], split_hashes[sp_b]
        for ha in ha_list:
            for hb in hb_list:
                if (ha ^ hb).bit_count() <= dhash_threshold:
                    cross_split_near_dup_pairs += 1

    if sha_overlap != 0 or fam_overlap != 0 or cross_split_near_dup_pairs != 0:
        raise RuntimeError(
            f"Zero-leakage invariant violated: sha_overlap={sha_overlap}, "
            f"fam_overlap={fam_overlap}, cross_split_near_dup_pairs={cross_split_near_dup_pairs}"
        )

    cohort_counts = {
        sp: dict(Counter(r["layout_cohort"] for r in rows))
        for sp, rows in splits.items()
    }
    source_counts = {
        sp: dict(Counter(r.get("source_repo", "unknown") for r in rows))
        for sp, rows in splits.items()
    }

    max_cluster_size = max((len(members) for _, _, _, members in family_items), default=0)
    return {
        "splits": splits,
        "audit": {
            "total_input_records": len(records),
            "rejected_in_split_gate": rejected_count,
            "exact_duplicates_removed": dup_exact,
            "unique_images": n,
            "unique_source_families": len(family_items),
            "mixed_cohort_families": mixed_cohort_families,
            "max_family_cluster_size": max_cluster_size,
            "near_duplicate_members_grouped": near_dup_merges,
            "clustering_policy": "union_find_connected_components",
            "dhash_threshold": dhash_threshold,
            "seed": seed,
            "sha256_cross_split_overlap": sha_overlap,
            "source_family_cross_split_overlap": fam_overlap,
            "cross_split_near_dup_pairs": cross_split_near_dup_pairs,
            "split_sizes": {k: len(v) for k, v in splits.items()},
            "split_cohort_counts": cohort_counts,
            "split_source_counts": source_counts,
        },
    }


def verify_and_write_corpus(
    corpus_dir: Path,
    raw_records_path: Optional[Path] = None,
    *,
    seed: int = 20261230,
) -> Dict[str, Any]:
    """Read raw_accepted.jsonl, fail closed if empty/missing, build verified splits, and write report."""
    rec_path = raw_records_path or (corpus_dir / "raw_accepted.jsonl")
    if not rec_path.is_file():
        raise FileNotFoundError(f"Missing raw records file: {rec_path}")

    records: List[Dict[str, Any]] = []
    with rec_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))

    if not records:
        raise ValueError(f"Refusing to verify empty corpus: {rec_path}")

    res = build_zero_leakage_splits(records, seed=seed)
    splits = res["splits"]
    audit = res["audit"]

    if audit["unique_images"] == 0 or len(splits["train"]) == 0 or len(splits["sealed_test"]) == 0:
        raise ValueError(
            f"Corpus split gate failed closed: unique={audit['unique_images']}, "
            f"train={len(splits['train'])}, sealed_test={len(splits['sealed_test'])}"
        )

    for split_name, rows in splits.items():
        out_file = corpus_dir / f"{split_name}.jsonl"
        with out_file.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # Also write manifest compatible with metadata auditing
    manifest = {
        "corpus": "vn_public_invoice_research_corpus_r1",
        "zero_leakage_verified": (
            audit["sha256_cross_split_overlap"] == 0
            and audit["source_family_cross_split_overlap"] == 0
            and audit["cross_split_near_dup_pairs"] == 0
            and audit["unique_images"] > 0
        ),
        "audit": audit,
    }
    (corpus_dir / "corpus_audit_report.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (corpus_dir / "manifest.json").write_text(
        json.dumps(
            {
                "split": "sealed_test",
                "count": len(splits["sealed_test"]),
                "cohorts": audit["split_cohort_counts"]["sealed_test"],
                "records": [
                    {
                        "id": r["id"],
                        "source_family_id": r["source_family_id"],
                        "source_repo": r.get("source_repo"),
                        "layout_cohort": r["layout_cohort"],
                        "sha256": r["sha256"],
                        "image_relpath": r["image_relpath"],
                        "has_bbox": bool(r.get("has_bbox")),
                    }
                    for r in splits["sealed_test"]
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify layout & build zero-leakage splits for VN invoice corpus.")
    parser.add_argument("--corpus-dir", type=Path, default=Path("data/research_corpus"))
    parser.add_argument("--seed", type=int, default=20261230)
    args = parser.parse_args()
    manifest = verify_and_write_corpus(args.corpus_dir, seed=args.seed)
    print(json.dumps(manifest["audit"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
