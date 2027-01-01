"""Build the Phase 2.2 dev-only Kaggle dataset. No network access required."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "data" / "research_corpus" / "multidomain_v2"
DEFAULT_OUTPUT = CORPUS.parent / "kaggle_pkg_multidomain_v2_dev"
COUNTS = {
    "vn_vat_b2b": 3,
    "vn_sales_einvoice": 1,
    "vn_retail_receipt": 50,
    "cord_v2_receipt": 20,
}
METADATA = {
    "title": "VNExtract Multi-Domain v2 Dev Benchmark",
    "id": "phanphat/vnextract-multidomain-v2-dev",
    "licenses": [{"name": "CC0-1.0"}],
}
BUNDLE = (
    "extractors/vlm_challenger.py",
    "extractors/hybrid_cascaded_extractor.py",
    "utils/invoice_dates.py",
    "models/base_extractor.py",  # Both extractors inherit from this class.
)


def read_split(split: str):
    with (CORPUS / f"{split}.jsonl").open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            if row["split"] != split or not all(row[k].strip() for k in ("id", "merchant_key")):
                raise ValueError(f"Invalid split or missing identity in {split}")
            if not re.fullmatch(r"[a-fA-F0-9]{64}", row["sha256"]):
                raise ValueError(f"Invalid SHA-256 in {split}")
            row["sha256"] = row["sha256"].lower()
            yield row


def select_dev(seed: int) -> list[dict]:
    rng = random.Random(seed)
    rows = sorted(read_split("val"), key=lambda r: r["id"])
    selected = []
    for cohort, limit in COUNTS.items():
        pool = [r for r in rows if r["doc_cohort"] == cohort]
        if cohort == "vn_retail_receipt":
            rng.shuffle(pool)
            first, repeats = {}, []
            for row in pool:
                key = row["merchant_key"]
                if key in first:
                    repeats.append(row)
                else:
                    first[key] = row
            pool = [*first.values(), *repeats][:limit]
        elif cohort == "cord_v2_receipt":
            rng.shuffle(pool)
            pool.sort(key=lambda r: not r["line_items"])  # Stable within each group.
            pool = pool[:limit]
        if len(pool) != limit:
            raise ValueError(f"Expected {limit} {cohort} rows, got {len(pool)}")
        selected.extend(pool)
    return selected


def verify_split(rows: list[dict]) -> dict:
    # Only identities enter the overlap check. Never use sealed labels or images.
    sealed = {k: set() for k in ("id", "sha256", "merchant_key")}
    for row in read_split("sealed_test_v2"):
        for key in sealed:
            sealed[key].add(row[key])
    audit = json.loads((CORPUS / "audit_report.json").read_text(encoding="utf-8"))
    if not sealed["id"] or len(sealed["id"]) != audit["counts_by_split"]["sealed_test_v2"]:
        raise ValueError("Incomplete or duplicate sealed identities")
    if any(len({r[k] for r in rows}) != len(rows) for k in ("id", "sha256")):
        raise ValueError("Duplicate dev ID or SHA-256")
    overlaps = {k: len(values.intersection(r[k] for r in rows)) for k, values in sealed.items()}
    if any(overlaps.values()):
        raise ValueError(f"Sealed overlap detected, refusing to package: {overlaps}")
    return {
        "sealed_overlap": overlaps["id"] + overlaps["sha256"],
        "sealed_id_overlap": overlaps["id"],
        "sealed_sha256_overlap": overlaps["sha256"],
        "sealed_merchant_overlap": overlaps["merchant_key"],
    }


def build_package(output: Path, seed: int) -> dict:
    rows = select_dev(seed)
    manifest = {
        "seed": seed,
        "total_rows": len(rows),
        "counts_by_cohort": Counter(r["doc_cohort"] for r in rows),
        "unique_retail_merchants": len({
            r["merchant_key"] for r in rows if r["doc_cohort"] == "vn_retail_receipt"
        }),
        **verify_split(rows),
    }
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    # Stage outside the upload directory so partial builds are never published.
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "dataset"
        (stage / "images").mkdir(parents=True)
        with (stage / "val_bench.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
            for row in rows:
                source = (CORPUS / row["image_path"].replace("\\", "/")).resolve(strict=True)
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
                row["image_path"] = relative
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")

        bundle = stage / "src_bundle" / "src"
        for name in BUNDLE:
            dest = bundle / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            (dest.parent / "__init__.py").touch()
            shutil.copyfile(ROOT / "src" / name, dest)
        (bundle / "__init__.py").touch()
        (bundle.parent / "__init__.py").touch()
        manifest["missing_images"] = sum(not (stage / r["image_path"]).is_file() for r in rows)
        manifest["all_checks_passed"] = (
            manifest["counts_by_cohort"] == COUNTS and manifest["missing_images"] == 0
            and manifest["sealed_overlap"] == manifest["sealed_merchant_overlap"] == 0
        )
        if not manifest["all_checks_passed"]:
            raise ValueError(f"Package checks failed: {manifest}")
        for name, data in (("package_manifest.json", manifest), ("dataset-metadata.json", METADATA)):
            (stage / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

        if output.exists() and any(output.iterdir()):
            # A repeat build is safe only if the existing upload tree is identical.
            def inventory(folder):
                return {p.relative_to(folder) for p in folder.rglob("*") if p.is_file()}

            files = inventory(stage)
            if files != inventory(output) or any(
                (stage / p).read_bytes() != (output / p).read_bytes() for p in files
            ):
                raise FileExistsError(f"Use an empty --output-dir, contents differ: {output}")
        else:
            if output.exists():
                output.rmdir()
            stage.rename(output)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    print(json.dumps(build_package(args.output_dir, args.seed), indent=2))
