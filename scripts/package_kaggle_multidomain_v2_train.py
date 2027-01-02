"""Build the Node 2.2-v2 clean-schema training mix and frozen 7B comparison arm."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

CORPUS = Path(__file__).resolve().parents[1] / "data/research_corpus/multidomain_v2"
SYNTHETIC = CORPUS / "synthetic_vn_thermal/train_synthetic.jsonl"
PHOTOREAL_V3 = CORPUS / "photoreal_v3/photoreal_v3.jsonl"
PREDICTIONS = CORPUS.parent / "kaggle_phase2_2_output/vnextract_phase2_2_predictions.jsonl"
DEFAULT_OUTPUT = CORPUS.parent / "kaggle_pkg_v2_train_sup"
METADATA = {
    "title": "VNExtract Multi-Domain v2 Train QLoRA",
    "id": "phanphat/vnextract-multidomain-v2-train",
    "licenses": [{"name": "CC0-1.0"}],
}
IDENTITY = ("id", "sha256", "merchant_key")
TRAIN_FIELDS = ("seller_name", "invoice_date", "invoice_number", "receipt_id", "total_amount")
PHOTOREAL_COHORTS = ("vn_synthetic_photoreal_retail", "vn_synthetic_photoreal_b2b")


def read_jsonl(path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def read_split(path, split):
    for row in read_jsonl(path):
        if row["split"] != split or not all(row[k].strip() for k in IDENTITY):
            raise ValueError(f"Missing identity or wrong split in {path}")
        if not re.fullmatch(r"[a-fA-F0-9]{64}", row["sha256"]):
            raise ValueError(f"Invalid SHA-256 in {path}")
        row["sha256"] = row["sha256"].lower()
        yield row


def populated(value):
    return value is not None and bool(str(value).strip())


def iso_invoice_date(value):
    """Parse calendar dates on receipts, ignoring only a recognized time suffix."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y", "%d/%m/%Y-%H:%M",
                "%d-%m-%y", "%d.%m.%y", "%d/%m/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def richness(row):
    fields = row["fields"]
    completeness = bool(row["line_items"]) + sum(
        populated(fields.get(key))
        for key in ("seller_name", "invoice_date", "total_amount")
    )
    valid_date = iso_invoice_date(fields.get("invoice_date")) is not None
    return valid_date, completeness, populated(fields.get("invoice_number"))


def field_coverage(rows):
    coverage = {}
    for row in rows:
        counts = coverage.setdefault(row["doc_cohort"], Counter())
        counts["rows"] += 1
        for key in TRAIN_FIELDS:
            counts[key] += populated(row["fields"].get(key))
        counts["line_items"] += bool(row["line_items"])
    return coverage


def balanced_synthetic(rng, limit):
    groups = defaultdict(list)
    for index, row in enumerate(sorted(read_split(SYNTHETIC, "train"), key=lambda r: r["id"])):
        if row["doc_cohort"] != "vn_synthetic_thermal" or not row["merchant_key"].startswith("syn_vn:"):
            raise ValueError(f"Unexpected synthetic identity: {row['id']}")
        # The generator cycles six templates in zero-padded ID order when tags are absent.
        template = row.get("template", (row.get("metadata") or {}).get("template"))
        groups[template if template is not None else index % 6].append(row)
    pools = list(groups.values())
    rng.shuffle(pools)
    for pool in pools:
        rng.shuffle(pool)
    selected = []
    while len(selected) < limit and any(pools):
        for pool in pools:
            if pool and len(selected) < limit:
                selected.append(pool.pop())
    # Sample across the round-robin order so retention isn't tied to a template.
    keep_both = set(rng.sample(range(len(selected)), round(len(selected) / 4)))
    for index, row in enumerate(selected):
        fields = row["fields"]
        if not populated(fields.get("invoice_number")) and populated(fields.get("receipt_id")):
            fields["invoice_number"] = fields["receipt_id"]
        if index not in keep_both:
            fields["receipt_id"] = None
    return selected


def select_train(seed, max_vn_retail, max_synthetic, max_cord, include_partial_b2b=False, v3_photoreal=False):
    if min(max_vn_retail, max_synthetic, max_cord) < 0:
        raise ValueError("Cohort limits must be non-negative")
    rng = random.Random(seed)
    pools = defaultdict(list)
    for row in sorted(read_split(CORPUS / "train.jsonl", "train"), key=lambda r: r["id"]):
        pools[row["doc_cohort"]].append(row)
    selected = []
    if not v3_photoreal:
        for cohort, expected in (("vn_vat_b2b", 12), ("vn_sales_einvoice", 3)):
            if len(pools[cohort]) != expected:
                raise ValueError(f"Expected {expected} rows for {cohort}")
            for row in pools[cohort]:
                if include_partial_b2b or (row["line_items"] and all(
                    populated(row["fields"].get(key)) for key in ("seller_name", "invoice_date")
                )):
                    selected.append(row)
    retail, cord = pools["vn_retail_receipt"], pools["cord_v2_receipt"]
    rng.shuffle(retail)
    rng.shuffle(cord)
    if v3_photoreal:
        retail = [r for r in retail if iso_invoice_date(r["fields"].get("invoice_date")) is not None]
    selected.extend(sorted(retail, key=richness, reverse=True)[:max_vn_retail])
    if v3_photoreal:
        photoreal_rows = sorted(read_split(PHOTOREAL_V3, "train"), key=lambda r: r["id"])
        for row in photoreal_rows:
            if row["doc_cohort"] not in PHOTOREAL_COHORTS or not row["merchant_key"].startswith("syn_v3:"):
                raise ValueError(f"Unexpected photoreal v3 row: {row['id']}")
            if not populated(row["fields"].get("invoice_number")):
                raise ValueError(f"Photoreal v3 row missing invoice_number: {row['id']}")
        selected.extend(photoreal_rows)
    else:
        selected.extend(balanced_synthetic(rng, max_synthetic))
    selected.extend(sorted(cord, key=lambda r: not r["line_items"])[:max_cord])
    for row in selected:
        fields = row["fields"]
        normalized = iso_invoice_date(fields.get("invoice_date"))
        if normalized is not None:
            fields["invoice_date"] = normalized
    return selected


def _dhash_hamming(a, b):
    if not a or not b or len(a) != len(b):
        return 64
    return (int(a, 16) ^ int(b, 16)).bit_count()


def check_leakage(rows):
    train = {key: {r[key] for r in rows} for key in IDENTITY}
    train_dhashes = [r.get("dhash64") for r in rows if r.get("dhash64")]
    if any(len(train[key]) != len(rows) for key in ("id", "sha256")):
        raise ValueError("Duplicate training ID or image digest")
    overlaps = {}
    for prefix, split in (("val", "val"), ("sealed", "sealed_test_v2")):
        # Read identities only. Holdout images and labels never enter selection or packaging.
        held_out = {key: set() for key in IDENTITY}
        held_dhashes = []
        for row in read_split(CORPUS / f"{split}.jsonl", split):
            for key in IDENTITY:
                held_out[key].add(row[key])
            if row.get("dhash64"):
                held_dhashes.append(row["dhash64"])
        if not held_out["id"]:
            raise ValueError(f"Empty holdout: {split}")
        for key in IDENTITY:
            label = "merchant" if key == "merchant_key" else key
            overlaps[f"{prefix}_{label}_overlap"] = len(train[key] & held_out[key])
        dhash_hits = sum(
            any(_dhash_hamming(th, hh) <= 4 for hh in held_dhashes)
            for th in train_dhashes
        )
        overlaps[f"{prefix}_dhash_overlap"] = dhash_hits
    if any(overlaps.values()):
        raise ValueError(f"Refusing to package overlapping splits: {overlaps}")
    return overlaps


def copy_image(row, stage):
    if row["doc_cohort"] == "vn_synthetic_thermal":
        base = SYNTHETIC.parent
    elif row["doc_cohort"] in PHOTOREAL_COHORTS:
        base = CORPUS
    else:
        base = CORPUS
    source = (base / row["image_path"].replace("\\", "/")).resolve(strict=True)
    suffix = source.suffix.lower()
    if not source.is_relative_to(CORPUS.parent) or suffix not in {
        ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"
    }:
        raise ValueError(f"Unexpected image path for {row['id']}")
    relative = f"images/{row['sha256']}{suffix}"
    target = stage / relative
    shutil.copyfile(source, target)
    if hashlib.sha256(target.read_bytes()).hexdigest() != row["sha256"]:
        raise ValueError(f"Image digest mismatch for {row['id']}")
    return {**row, "image_path": relative}


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


def build_package(output: Path, seed=2026, max_vn_retail=600, max_synthetic=200, max_cord=0,
                  include_partial_b2b=False, v3_photoreal=False):
    rows = select_train(seed, max_vn_retail, max_synthetic, max_cord, include_partial_b2b, v3_photoreal)
    overlaps = check_leakage(rows)
    baseline = [r for r in read_jsonl(PREDICTIONS) if r["arm"] == "qwen25vl_7b_1280"]
    if len(baseline) != 74 or len({r["id"] for r in baseline}) != 74:
        raise ValueError("Expected exactly 74 distinct 7B/1280 predictions")
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"Use an empty --output-dir: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "dataset"
        (stage / "images").mkdir(parents=True)
        packaged = [copy_image(r, stage) for r in rows]
        write_jsonl(stage / "train_qlora.jsonl", packaged)
        write_jsonl(stage / "baseline_7b_1280_predictions.jsonl", baseline)
        missing = sum(not (stage / r["image_path"]).is_file() for r in packaged)
        coverage = field_coverage(packaged)
        dates = [r["fields"].get("invoice_date") for r in packaged]
        parsed = [iso_invoice_date(value) for value in dates]
        iso_date_count = sum(iso is not None and value == iso for value, iso in zip(dates, parsed))
        non_iso_date_count = len(dates) - iso_date_count
        counts = Counter(r["doc_cohort"] for r in packaged)
        for cohort in ("cord_v2_receipt", "vn_vat_b2b", "vn_sales_einvoice"):
            counts.setdefault(cohort, 0)
        syn_inv_num = (
            coverage.get("vn_synthetic_photoreal_retail", {}).get("invoice_number", 0)
            + coverage.get("vn_synthetic_photoreal_b2b", {}).get("invoice_number", 0)
            if v3_photoreal
            else coverage.get("vn_synthetic_thermal", {}).get("invoice_number", 0)
        )
        manifest = {
            "seed": seed, "total_rows": len(rows),
            "package_mode": "v3_photoreal" if v3_photoreal else "v2_clean",
            "iso_date_count": iso_date_count, "non_iso_date_count": non_iso_date_count,
            "unparseable_dates_count": parsed.count(None),
            "counts_by_cohort": counts,
            "synthetic_invoice_number_populated": syn_inv_num,
            "field_coverage_by_cohort": coverage,
            "baseline_rows": len(baseline), "missing_images": missing, **overlaps,
            "all_checks_passed": (non_iso_date_count == 0 and not missing
                                  and not any(overlaps.values()) and len(baseline) == 74),
        }
        if not manifest["all_checks_passed"]:
            raise ValueError(f"Package checks failed: {manifest}")
        for name, data in (("train_manifest.json", manifest), ("dataset-metadata.json", METADATA)):
            (stage / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        if output.exists():
            output.rmdir()  # Windows rename requires an absent destination.
        stage.rename(output)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--max-vn-retail", type=int, default=600)
    parser.add_argument("--max-synthetic", type=int, default=200)
    parser.add_argument("--max-cord", type=int, default=0)
    parser.add_argument("--include-partial-b2b", action="store_true",
                        help="Include VAT and sales e-invoices missing seller, date or items for ablations")
    parser.add_argument("--v3-photoreal", action="store_true",
                        help="Use 600 20-layout photoreal v3 rows instead of 200 PIL thermal rows")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    print(json.dumps(build_package(args.output_dir, args.seed, args.max_vn_retail,
                                   args.max_synthetic, args.max_cord, args.include_partial_b2b,
                                   args.v3_photoreal), indent=2))
