"""Build the VNExtract receipt splits offline, optionally adding CORD-v2.

Image paths are relative to the directory containing the output JSONL files.
Only the optional --download-cord path contacts Hugging Face.
"""

import argparse
import hashlib
import io
import json
import os
import random
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

for variable in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[variable] = "2"

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.pipeline.orchestrator import _safe_cast_to_numeric

VN = ("vn_retail_receipt", "vn_vat_b2b", "vn_sales_einvoice")
CORD = "cord_v2_receipt"
REPO = "naver-clova-ix/cord-v2"
SPLITS = ("train", "val", "sealed_test_v2")
# Prefer the annotated family IDs from existing splits when labels tie.
INPUTS = ("train", "val", "sealed_test", "vnextract_bench_v1", "raw_accepted")
INVENTORY = ("dthai_mcocr_test", "mcocr_bbox", "dthai_vat_b2b")
UNKNOWN = {"", "na", "none", "null", "unknown", "unknownseller", "unknownmerchant",
           "khongro", "khongxacdinh", "khongco", "missing", "unk"}


def read_rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def key(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold().replace("đ", "d"))
    return "".join(c for c in text if c.isalnum())


def text(value):
    if isinstance(value, list):
        return next((s for v in value if (s := text(v))), None)
    if value is None or isinstance(value, (dict, bool)):
        return None
    return str(value).strip() or None


def number(value):
    """Extract a labeled amount, preserving zero, sign and local separators."""
    if isinstance(value, list):
        return next((n for v in value if (n := number(v)) is not None), None)
    if isinstance(value, str):
        tokens = re.findall(r"[-+]?\s*\d+(?:[.,]\d+|[ \xa0]\d{3}(?!\d))*", value)
        if not tokens:
            return None
        token = re.sub(r"\s+", "", tokens[-1])
        value = "-" + token.lstrip("+-") if re.search(r"\(\s*\d[\d., ]*\)", value) else token
    if isinstance(value, bool):
        return None
    result = _safe_cast_to_numeric(value, default=None)
    return int(result) if result is not None and result.is_integer() else result


def objects(value):
    """CORD annotations can encode a single object or a list of objects."""
    if isinstance(value, dict):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from objects(item)


def first(data, names):
    return next((data[k] for k in names if data.get(k) not in (None, "", [], {})), None)


ITEM_KEYS = {
    "description": ("description", "nm", "name", "itemname", "tenhang", "tenmon",
                    "tensanpham", "sanpham", "tenmathang", "mathang", "tenhanghoa"),
    "quantity": ("quantity", "cnt", "qty", "soluong", "soluongsanpham", "sl"),
    "unit_price": ("unitprice", "dongia", "gia", "giaban"),
    "discount": ("discount", "discountprice", "ck", "chietkhau", "giamgia"),
    "total": ("total", "price", "linetotal", "thanhtien"),
}


def items(data):
    """Align parallel arrays or numbered columns without repeating scalar labels."""
    suffixes = {""}
    for k in data:
        match = re.fullmatch(r"([a-z]+)(\d+)", k)
        if match and match[1] in ITEM_KEYS["description"]:
            suffixes.add(match[2])
    for suffix in sorted(suffixes, key=lambda s: (int(s or 0), s)):
        columns = {}
        for field, aliases in ITEM_KEYS.items():
            value = first(data, (a + suffix for a in aliases))
            columns[field] = value if isinstance(value, list) else [value]
        for i, name in enumerate(columns["description"]):
            description = text(name)
            if description:
                item = {"description": description}
                for field, values in columns.items():
                    if field != "description":
                        item[field] = number(values[i]) if i < len(values) else None
                yield item


def parse_items(value):
    return [item for obj in objects(value) for item in items({key(k): v for k, v in obj.items()})]


def vn_labels(row):
    data = {}
    for source in (row, row.get("gt_parse"), row.get("fields")):
        if isinstance(source, dict):
            for k, v in source.items():
                if v not in (None, "", []):
                    data[key(k)] = v
                    # Bilingual forms append English translations in parentheses.
                    if "(" in k:
                        data.setdefault(key(k.split("(")[0]), v)
    seller = next((s for k in ("sellername", "vendorname", "seller", "tencuahang", "tenquan",
                               "tencongty", "tendonvi", "tencoso")
                   if (s := text(data.get(k))) and key(s) not in UNKNOWN), None)
    date = text(first(data, ("invoicedate", "ngayhoadon", "ngaylaphoadon", "ngayban",
                             "ngaybanhang", "ngaylap", "ngay", "timestamp", "thoigian", "date", "ngayin")))
    if date:
        match = re.search(r"\b(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})\b", date)
        if match:
            date = match[0]
    amounts = ("totalamount", "tongtienavat", "totalcost", "totaltotalcost", "tongtienthanhtoangrandtotalvnd",
               "tongtienphaithanhtoan",
               "tongtienphaitra", "tongsotienthanhtoan", "tongsothanhtoan", "tongtienthanhtoan",
               "tongthanhtoan", "tienthanhtoan", "tongcongdagomvat", "tongcong", "tongtien",
               "khachphaitra", "tong", "thanhtoan", "tongtienhang")
    fields = {
        "seller_name": seller,
        "invoice_date": date,
        "invoice_number": text(first(data, ("invoicenumber", "sohoadon", "mahoadon", "sohd", "mahd"))),
        "receipt_id": text(first(data, ("receiptid", "sogiaodich", "sogd", "sophieu", "sochungtu"))),
        "total_amount": next((n for k in amounts if k in data and (n := number(data[k])) is not None), None),
    }
    lines = parse_items(first(data, ("lineitems", "items", "menu"))) or list(items(data))
    identifiers = (seller, *(text(data.get(k)) for k in
                             ("vendortaxid", "sellertaxid", "mst", "masothue", "merchantkey")))
    merchant = next((key(v) for v in identifiers if key(v) not in UNKNOWN), None)
    return fields, lines, merchant


def fingerprint(path):
    content = path.read_bytes()
    with Image.open(io.BytesIO(content)) as image:
        gray = image.convert("L").resize((9, 8))
        bits = 0
        for y in range(8):
            for x in range(8):
                bits = (bits << 1) | (gray.getpixel((x, y)) > gray.getpixel((x + 1, y)))
    return hashlib.sha256(content).hexdigest(), f"{bits:016x}"


def resolve_image(row, corpus):
    for name in ("image_relpath", "image_path", "file_path", "path", "image"):
        raw = row.get(name)
        if not isinstance(raw, str) or not raw.strip():
            continue
        path = Path(raw.strip().replace("\\", "/"))
        for base in (corpus, ROOT):
            candidate = base / path
            if candidate.is_file():
                return candidate.resolve()
    return None


def load_vn(corpus, output, report):
    cache = {}
    records = []
    for filename in INPUTS:
        source = corpus / (filename + ".jsonl")
        if not source.exists():
            continue
        for row in read_rows(source):
            cohort = first(row, ("doc_cohort", "layout_cohort", "family_cohort"))
            if cohort not in VN:
                report["skipped_other_cohorts"] += 1
                continue
            path = resolve_image(row, corpus)
            if not path:
                report["missing_images"] += 1
                continue
            fields, lines, merchant = vn_labels(row)
            if not lines and all(v is None for v in fields.values()):
                report["skipped_without_labels"] += 1
                continue
            if path not in cache:
                try:
                    cache[path] = fingerprint(path)
                except (OSError, Image.DecompressionBombError):
                    report["unreadable_images"] += 1
                    continue
            sha, dhash = cache[path]
            family = text(first(row, ("source_family", "source_family_id", "source_repo"))) or path.parent.name
            uid = text(row.get("id")) or sha
            records.append({
                "id": uid, "image_path": Path(os.path.relpath(path, output)).as_posix(),
                "doc_cohort": cohort, "source_family": family,
                "merchant_key": merchant or f"{key(family)}:{key(uid) or sha}",
                "sha256": sha, "dhash64": dhash, "fields": fields, "line_items": lines,
                "label_origin": "existing_corpus",
            })
    for name in INVENTORY:
        folder = corpus / "images" / name
        images = {p.resolve() for p in folder.rglob("*") if p.is_file()
                  and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}}
        report["unlabeled_inventory"][name] = len(images.difference(cache))
        report["image_inventory"][name] = len(images)
    return records


def cord_labels(raw):
    if isinstance(raw, (str, bytes)):
        raw = json.loads(raw)
    lines = []
    amount = None
    for root in objects(raw):
        for gt in objects(root.get("gt_parse", root)):
            lines.extend(parse_items(gt.get("menu")))
            for total in objects(gt.get("total")):
                if amount is None:
                    amount = number(total.get("total_price"))
    return lines, amount


def cord_shards(files):
    for split in ("train", "validation", "test"):
        for name in sorted(files):
            if name.lower().endswith(".parquet") and split in re.split(r"[/_.-]", name.lower()):
                yield split, name


def save_cord_image(image, base, target):
    if isinstance(image, dict):
        image = image.get("bytes") or image.get("path")
    if isinstance(image, (bytes, bytearray, memoryview)):
        source = io.BytesIO(image)
    elif isinstance(image, str):
        source = base / image
    else:
        raise FileNotFoundError("Empty CORD image")
    with Image.open(source) as original:
        rgb = original.convert("RGB")
    rgb.save(target, "JPEG", quality=95)


def load_cord(output, limit, report):
    if limit == 0:
        return
    import pyarrow.parquet as pq
    from huggingface_hub import hf_hub_download, list_repo_files

    folder = output / "cord_v2_images"
    folder.mkdir(exist_ok=True)
    shards = list(cord_shards(list_repo_files(REPO, repo_type="dataset")))
    if not shards:
        raise ValueError("No train, validation or test parquet shards found for CORD-v2")
    indices = Counter()
    accepted = 0
    for split, name in shards:
        path = Path(hf_hub_download(repo_id=REPO, filename=name, repo_type="dataset"))
        table = pq.read_table(path, columns=["image", "ground_truth"], use_threads=False)
        for batch in table.to_batches(max_chunksize=16):
            for row in batch.to_pylist():
                stem = f"{split}_{indices[split]:05d}"
                indices[split] += 1
                try:
                    lines, amount = cord_labels(row["ground_truth"])
                except (ValueError, UnicodeError):
                    lines, amount = [], None
                if not lines and amount is None:
                    report["skipped_without_labels"] += 1
                    continue
                target = folder / (stem + ".jpg")
                try:
                    save_cord_image(row["image"], path.parent, target)
                except FileNotFoundError:
                    report["missing_images"] += 1
                    continue
                except (Image.UnidentifiedImageError, Image.DecompressionBombError):
                    report["unreadable_images"] += 1
                    continue
                sha, dhash = fingerprint(target)
                uid = "cord_v2_" + stem
                signature = key(lines[0]["description"]) if lines else ""
                merchant = hashlib.sha256(signature.encode("utf-8")).hexdigest()[:10] if signature else uid
                yield {
                    "id": uid, "image_path": target.relative_to(output).as_posix(),
                    "doc_cohort": CORD, "source_family": "cord_v2",
                    "merchant_key": "cord_v2:" + merchant, "sha256": sha, "dhash64": dhash,
                    "fields": {"seller_name": None, "invoice_date": None, "invoice_number": None,
                               "receipt_id": None, "total_amount": amount},
                    "line_items": lines, "label_origin": "cord_v2",
                }
                accepted += 1
                if accepted >= limit:
                    return
        del table


class UnionFind:
    def __init__(self, size):
        self.parent = list(range(size))

    def find(self, i):
        while i != self.parent[i]:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i, j):
        self.parent[self.find(i)] = self.find(j)


def richness(row):
    fields = sum(v is not None for v in row["fields"].values())
    cells = sum(v is not None for item in row["line_items"] for v in item.values())
    return fields + cells, len(row["line_items"]), fields


def deduplicate(rows, threshold, report):
    """Collapse image components only. Preserve all merchant edges for splitting."""
    images = UnionFind(len(rows))
    groups = UnionFind(len(rows))
    merchants = {}
    exact = {}
    for i, row in enumerate(rows):
        groups.join(i, merchants.setdefault(row["merchant_key"], i))
        other = exact.setdefault(row["sha256"], i)
        images.join(i, other)
        groups.join(i, other)
    report["dropped_exact_sha256"] = len(rows) - len(exact)

    hashes = [(i, int(rows[i]["dhash64"], 16)) for i in exact.values()]
    for (i, left), (j, right) in combinations(hashes, 2):
        if (left ^ right).bit_count() <= threshold:
            images.join(i, j)
            groups.join(i, j)

    clusters = defaultdict(list)
    for i in range(len(rows)):
        clusters[images.find(i)].append(i)
    report["dropped_near_dhash"] = len(exact) - len(clusters)
    components = defaultdict(list)
    for members in clusters.values():
        best = max(members, key=lambda i: richness(rows[i]))
        components[groups.find(best)].append(rows[best])
    return list(components.values())


def split_groups(groups, seed):
    """Allocate whole components, rare VN cohorts first, with seeded tie breaks."""
    random.Random(seed).shuffle(groups)
    sizes = [Counter(r["doc_cohort"] for r in group) for group in groups]
    totals = Counter(r["doc_cohort"] for group in groups for r in group)
    assignments = ["train"] * len(groups)
    for split in ("sealed_test_v2", "val"):
        used = Counter()
        cohorts = sorted(VN, key=lambda c: totals[c])
        if split == "val":
            cohorts.append(CORD)
        for cohort in cohorts:
            # CORD has only the train and validation shares of the 70:15:15 ratio.
            target = totals[cohort] * (15 / 85 if cohort == CORD else 0.15)
            candidates = [i for i, size in enumerate(sizes) if size[cohort]
                          and assignments[i] == "train" and (split == "val" or not size[CORD])]
            merchants = {r["merchant_key"] for i in candidates for r in groups[i] if r["doc_cohort"] == cohort}
            required = split == "sealed_test_v2" and len(merchants) >= 3
            # Fill in shuffled order. Avoid overshooting with a large component
            # when a collection of smaller merchants can meet the target.
            for i in candidates:
                if used[cohort] + sizes[i][cohort] <= target:
                    assignments[i] = split
                    used.update(sizes[i])
            remaining = [i for i in candidates if assignments[i] == "train"]
            if remaining:
                i = min(remaining, key=lambda j: sizes[j][cohort])
                if sizes[i][cohort] < 2 * (target - used[cohort]) or (required and not used[cohort]):
                    assignments[i] = split
                    used.update(sizes[i])
    result = {split: [] for split in SPLITS}
    for split, group in zip(assignments, groups):
        for row in group:
            result[split].append({**row, "split": split})
    return result


def verify(output, threshold):
    """Reopen the exports and check every pair of splits independently."""
    rows = {s: list(read_rows(output / f"{s}.jsonl")) for s in SPLITS}
    sha = {s: {r["sha256"] for r in data} for s, data in rows.items()}
    merchants = {s: {r["merchant_key"] for r in data if r["merchant_key"]} for s, data in rows.items()}
    hashes = {s: [int(r["dhash64"], 16) for r in data] for s, data in rows.items()}
    test = rows["sealed_test_v2"]
    checks = {
        "sha256_overlap": sum(len(sha[a] & sha[b]) for a, b in combinations(SPLITS, 2)),
        "dhash_near_dup_overlap": sum(
            (x ^ y).bit_count() <= threshold for a, b in combinations(SPLITS, 2)
            for x in hashes[a] for y in hashes[b]
        ),
        "merchant_overlap_train_test": len(merchants["train"] & merchants["sealed_test_v2"]),
        "merchant_overlap_train_val": len(merchants["train"] & merchants["val"]),
        "merchant_overlap_val_test": len(merchants["val"] & merchants["sealed_test_v2"]),
        "cord_in_sealed_test": sum(r["doc_cohort"] == CORD or r["label_origin"] == "cord_v2" for r in test),
    }
    counts = {s: Counter(r["doc_cohort"] for r in data) for s, data in rows.items()}
    uncovered = [c for c in VN if not counts["sealed_test_v2"][c] and
                 len({r["merchant_key"] for data in rows.values() for r in data if r["doc_cohort"] == c}) >= 3]
    return {
        "counts_by_split": {s: len(data) for s, data in rows.items()},
        "counts_by_cohort_and_split": {c: {s: counts[s][c] for s in SPLITS} for c in (*VN, CORD)},
        **checks,
        "uncovered_vn_cohorts": uncovered,
        "all_checks_passed": not any(checks.values()) and not uncovered
        and all(r["doc_cohort"] in VN and r["label_origin"] == "existing_corpus" for r in test)
        and all(r["split"] == s for s, data in rows.items() for r in data),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-dir", type=Path, default=Path("data/research_corpus"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/research_corpus/multidomain_v2"))
    parser.add_argument("--download-cord", action="store_true")
    parser.add_argument("--cord-max-samples", type=int, default=1000)
    parser.add_argument("--dhash-threshold", type=int, default=4)
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()
    corpus, output = args.corpus_dir.resolve(), args.output_dir.resolve()
    if output == corpus:
        parser.error("--output-dir must differ from --corpus-dir to protect the original splits")
    if not corpus.is_dir():
        parser.error(f"Missing corpus directory: {corpus}")
    if args.cord_max_samples < 0 or not 0 <= args.dhash_threshold <= 64:
        parser.error("Expected a nonnegative sample limit and a dHash threshold between 0 and 64")
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "seed": args.seed, "dhash_threshold": args.dhash_threshold,
        "missing_images": 0, "unreadable_images": 0, "skipped_without_labels": 0,
        "skipped_other_cohorts": 0, "unlabeled_inventory": {}, "image_inventory": {},
    }
    rows = load_vn(corpus, output, report)
    report["vn_candidates"] = len(rows)
    if args.download_cord:
        rows.extend(load_cord(output, args.cord_max_samples, report))
    report["cord_candidates"] = len(rows) - report["vn_candidates"]
    groups = deduplicate(rows, args.dhash_threshold, report)
    for split, records in split_groups(groups, args.seed).items():
        with (output / f"{split}.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
    report.update(verify(output, args.dhash_threshold))
    summary = json.dumps(report, ensure_ascii=False, indent=2)
    (output / "audit_report.json").write_text(summary + "\n", encoding="utf-8")
    print(summary)
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
