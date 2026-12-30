# -*- coding: utf-8 -*-
"""
Public Vietnamese TT78 VAT Invoice Template Collector (Phase R1B).

Fetches publicly listed TT78 e-invoice template preview images from official Vietnamese
provider gallery pages using standard polite HTTP GET (never bypasses CAPTCHA, auth, or 403).
Deduplicates against all existing `data/research_corpus/{train,val,sealed_test}.jsonl`
records by SHA-256 and dHash (Hamming distance <= 4) so ZERO overlap with `sealed_test`.

Saved images are strictly unlabeled layout-diversity references stored under
`data/research_corpus/public_vat_templates/` (git-ignored).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.research.verify_corpus_layout import (  # noqa: E402
    compute_dhash,
    hamming_distance,
    validate_image_quality,
)

TEMPLATE_GALLERY_URLS: Tuple[Tuple[str, str], ...] = (
    ("easyinvoice", "https://easyinvoice.vn/mau-hoa-don-dien-tu/"),
    ("meinvoice", "https://www.meinvoice.vn/mau-hoa-don-dien-tu/"),
    ("sinvoice", "https://sinvoice.vn/mau-hoa-don/"),
    ("ehoadon", "https://ehoadon.vn/mau-hoa-don-dien-tu"),
)

_IMG_TAG_RE = re.compile(
    r"""(?:src|data-src|data-lazy-src)=["']([^"']+\.(?:png|jpe?g|webp)(?:\?[^"']*)?)["']""",
    re.IGNORECASE,
)
_SKIP_NAME_RE = re.compile(
    r"(?:logo|icon|avatar|banner|bg-|background|favicon|button|arrow|zalo|facebook|youtube|tiktok|hotline|badge|ssl|dmca|bo-cong-thuong)",
    re.IGNORECASE,
)
_INVOICE_HINT_RE = re.compile(
    r"(?:hoa-don|hoadon|mau-hd|mau-hoa-don|gtgt|invoice|ban-hang|phieu-xuat|template)",
    re.IGNORECASE,
)


def _fetch_bytes(url: str, *, timeout: int = 12, max_bytes: int = 8 * 1024 * 1024) -> Tuple[int, bytes]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; VNExtractResearchBot/1.0; public-template-study)",
            "Accept": "text/html,image/webp,image/png,image/jpeg,*/*;q=0.8",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = int(getattr(resp, "status", 200) or 200)
        chunks: List[bytes] = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("Response exceeds max_bytes limit")
            chunks.append(chunk)
        return status, b"".join(chunks)


def _load_existing_hashes(corpus_dir: Path) -> Tuple[Set[str], List[str]]:
    shas: Set[str] = set()
    dhashes: List[str] = []
    for sp in ("train.jsonl", "val.jsonl", "sealed_test.jsonl"):
        p = corpus_dir / sp
        if not p.is_file():
            continue
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("sha256"):
                    shas.add(str(rec["sha256"]).lower())
                if isinstance(rec.get("dhash"), str) and len(rec["dhash"]) == 16:
                    dhashes.append(rec["dhash"].lower())
    return shas, dhashes


def extract_candidate_image_urls(html: str, page_url: str) -> List[str]:
    """Extract likely invoice template preview image URLs from gallery HTML."""
    urls: List[str] = []
    seen: Set[str] = set()
    for match in _IMG_TAG_RE.finditer(html or ""):
        raw = match.group(1).strip()
        if raw.startswith("data:") or _SKIP_NAME_RE.search(raw):
            continue
        abs_url = urllib.parse.urljoin(page_url, raw)
        parsed = urllib.parse.urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        if abs_url in seen:
            continue
        # Prioritize URLs carrying invoice/template keywords
        if not _INVOICE_HINT_RE.search(abs_url):
            continue
        seen.add(abs_url)
        urls.append(abs_url)
    return urls


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect public TT78 VAT invoice template preview images.")
    parser.add_argument("--corpus-dir", type=Path, default=Path("data/research_corpus"))
    parser.add_argument("--max-images", type=int, default=40)
    parser.add_argument("--dhash-threshold", type=int, default=4)
    args = parser.parse_args()

    out_dir = args.corpus_dir / "public_vat_templates"
    out_dir.mkdir(parents=True, exist_ok=True)
    existing_shas, existing_dhashes = _load_existing_hashes(args.corpus_dir)

    saved_records: List[Dict[str, Any]] = []
    provider_status: Dict[str, Any] = {}
    seen_shas = set(existing_shas)
    seen_dhashes = list(existing_dhashes)

    for provider, page_url in TEMPLATE_GALLERY_URLS:
        if len(saved_records) >= args.max_images:
            break
        p_info: Dict[str, Any] = {"url": page_url, "candidates": 0, "saved": 0, "skipped": 0}
        try:
            status, body = _fetch_bytes(page_url, timeout=12)
            p_info["http_status"] = status
            if status != 200:
                p_info["error"] = f"http_{status}"
                provider_status[provider] = p_info
                continue
            html = body.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            p_info["http_status"] = exc.code
            p_info["error"] = f"http_{exc.code}"
            provider_status[provider] = p_info
            continue
        except Exception as exc:
            p_info["error"] = f"{type(exc).__name__}:{str(exc)[:80]}"
            provider_status[provider] = p_info
            continue

        candidates = extract_candidate_image_urls(html, page_url)
        p_info["candidates"] = len(candidates)

        for idx, img_url in enumerate(candidates):
            if len(saved_records) >= args.max_images:
                break
            try:
                istatus, img_bytes = _fetch_bytes(img_url, timeout=12)
                if istatus != 200 or not img_bytes:
                    p_info["skipped"] += 1
                    continue
                with Image.open(io.BytesIO(img_bytes)) as im:
                    im.load()
                    if im.mode not in ("RGB", "L"):
                        im = im.convert("RGB")
                    w, h = im.size
                    ratio = w / max(1.0, float(h))
                    if min(w, h) < 400 or not (0.50 <= ratio <= 1.50):
                        p_info["skipped"] += 1
                        continue
                    fname = f"{provider}_tpl_{idx:03d}.jpg"
                    dest = out_dir / fname
                    im.save(dest, format="JPEG", quality=92)
            except Exception:
                p_info["skipped"] += 1
                continue

            ok, qinfo = validate_image_quality(dest, min_dim=400, min_std=8.0, max_aspect=2.2)
            if not ok:
                dest.unlink(missing_ok=True)
                p_info["skipped"] += 1
                continue

            sha = hashlib.sha256(dest.read_bytes()).hexdigest()
            dh = str(qinfo["dhash"]).lower()
            if sha in seen_shas or any(hamming_distance(dh, prev) <= args.dhash_threshold for prev in seen_dhashes):
                dest.unlink(missing_ok=True)
                p_info["skipped"] += 1
                continue

            seen_shas.add(sha)
            seen_dhashes.append(dh)
            p_info["saved"] += 1
            saved_records.append({
                "id": f"{provider}_tpl_{idx:03d}",
                "provider": provider,
                "source_page": page_url,
                "image_url": img_url,
                "image_relpath": dest.resolve().relative_to(args.corpus_dir.resolve()).as_posix(),
                "sha256": sha,
                "dhash": dh,
                "width": qinfo["width"],
                "height": qinfo["height"],
                "split": "unlabeled_template_pool",
                "is_labeled": False,
            })

        provider_status[provider] = p_info

    manifest = {
        "purpose": "unlabeled_public_tt78_vat_template_diversity_pool",
        "excluded_from_sealed_test": True,
        "total_saved": len(saved_records),
        "providers": provider_status,
        "records": saved_records,
    }
    (out_dir / "public_vat_templates_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({
        "total_saved": len(saved_records),
        "providers": provider_status,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
