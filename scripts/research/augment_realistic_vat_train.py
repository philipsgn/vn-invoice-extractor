# -*- coding: utf-8 -*-
"""
Realistic Mobile-Camera Degradation Augmenter for Train-Only Synthetic VAT Invoices (Phase R1B).

Applies physically plausible degradations strictly to the TRAIN split of
`data/training/layoutlmv3_all_in_one_vietnamese_dataset.zip` (NEVER val or test):
1. Mild perspective homography warp (±4% corner jitter), projecting ALL 4 corners of every
   normalized [0, 1000] token bounding box through the exact 3x3 matrix H.
2. Uneven directional lighting / shadow gradient (overhead lamp + phone shadow).
3. Subtle Gaussian blur and JPEG recompression artifacts.

Outputs strictly under `data/research_corpus/synthetic_train_only/` tagged with
`split="synthetic_train_only"` and `is_synthetic=True` so benchmark gates refuse to mix them
into `sealed_test`.
"""
from __future__ import annotations

import argparse
import io
import json
import random
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np
from PIL import Image


def _clamp_box_1000(box: List[float]) -> List[int]:
    x1, y1, x2, y2 = box
    x1 = max(0, min(999, int(round(x1))))
    y1 = max(0, min(999, int(round(y1))))
    x2 = max(x1 + 1, min(1000, int(round(x2))))
    y2 = max(y1 + 1, min(1000, int(round(y2))))
    return [x1, y1, x2, y2]


def degrade_invoice_with_bboxes(
    img_pil: Image.Image,
    bboxes_0_1000: List[List[int]],
    *,
    seed: int = 20261230,
    max_jitter_ratio: float = 0.04,
) -> Tuple[Image.Image, List[List[int]], Dict[str, Any]]:
    """Apply deterministic perspective warp, shadow gradient, blur, and JPEG noise with exact BBox projection."""
    rng = random.Random(seed)
    np_rng = np.random.default_rng(seed)

    rgb = np.asarray(img_pil.convert("RGB"), dtype=np.uint8)
    h, w = rgb.shape[:2]

    # 1. Perspective homography warp (±max_jitter_ratio corner perturbation)
    dx = w * max_jitter_ratio
    dy = h * max_jitter_ratio
    src = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    dst = np.float32([
        [rng.uniform(0, dx), rng.uniform(0, dy)],
        [w - 1 - rng.uniform(0, dx), rng.uniform(0, dy)],
        [w - 1 - rng.uniform(0, dx), h - 1 - rng.uniform(0, dy)],
        [rng.uniform(0, dx), h - 1 - rng.uniform(0, dy)],
    ])
    homography = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(
        rgb,
        homography,
        (w, h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(rng.randint(228, 245), rng.randint(226, 243), rng.randint(222, 240)),
    )

    # Project all 4 corners of every [0, 1000] token BBox through exact 3x3 H
    new_bboxes: List[List[int]] = []
    if bboxes_0_1000:
        pts_list = []
        for b in bboxes_0_1000:
            x1 = (float(b[0]) / 1000.0) * w
            y1 = (float(b[1]) / 1000.0) * h
            x2 = (float(b[2]) / 1000.0) * w
            y2 = (float(b[3]) / 1000.0) * h
            pts_list.append([[x1, y1], [x2, y1], [x2, y2], [x1, y2]])
        pts = np.asarray(pts_list, dtype=np.float32).reshape(-1, 1, 2)
        proj = cv2.perspectiveTransform(pts, homography).reshape(-1, 4, 2)
        for quad in proj:
            xs = quad[:, 0] / max(1.0, float(w)) * 1000.0
            ys = quad[:, 1] / max(1.0, float(h)) * 1000.0
            new_bboxes.append(_clamp_box_1000([float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())]))

    # 2. Uneven directional lighting / shadow gradient
    angle = rng.uniform(0, 2.0 * np.pi)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    grad = ((xx / max(1.0, float(w))) - 0.5) * np.cos(angle) + ((yy / max(1.0, float(h))) - 0.5) * np.sin(angle)
    shadow_strength = rng.uniform(0.10, 0.24)
    illum = np.clip(1.0 + grad * shadow_strength * 2.0, 0.72, 1.08)[:, :, None]
    out_arr = np.clip(warped.astype(np.float32) * illum, 0, 255).astype(np.uint8)

    # 3. Subtle sensor noise + optional Gaussian blur
    sigma = rng.uniform(0.0, 0.85)
    if sigma >= 0.35:
        out_arr = cv2.GaussianBlur(out_arr, (3, 3), sigmaX=sigma)
    noise_std = rng.uniform(1.5, 4.5)
    noise = np_rng.normal(0.0, noise_std, size=out_arr.shape).astype(np.float32)
    out_arr = np.clip(out_arr.astype(np.float32) + noise, 0, 255).astype(np.uint8)

    # 4. JPEG recompression artifact
    jpeg_q = rng.randint(48, 78)
    buf = io.BytesIO()
    Image.fromarray(out_arr).save(buf, format="JPEG", quality=jpeg_q)
    buf.seek(0)
    final_img = Image.open(buf).convert("RGB")
    final_img.load()

    meta = {
        "seed": seed,
        "blur_sigma": round(sigma, 3),
        "noise_std": round(noise_std, 2),
        "shadow_strength": round(shadow_strength, 3),
        "jpeg_quality": jpeg_q,
        "homography": [[round(float(v), 6) for v in row] for row in homography.tolist()],
    }
    return final_img, new_bboxes, meta


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate train-only camera-degraded synthetic B2B VAT samples.")
    parser.add_argument("--zip-path", type=Path, default=Path("data/training/layoutlmv3_all_in_one_vietnamese_dataset.zip"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/research_corpus/synthetic_train_only"))
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261230)
    args = parser.parse_args()

    if not args.zip_path.is_file():
        raise FileNotFoundError(f"Training ZIP not found: {args.zip_path}")

    img_dir = args.out_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    out_jsonl = args.out_dir / "train_augmented.jsonl"

    rng = random.Random(args.seed)
    generated = 0
    with zipfile.ZipFile(args.zip_path, "r") as zf:
        # STRICTLY read train.jsonl ONLY — never val.jsonl or test.jsonl
        with zf.open("train.jsonl", "r") as f:
            train_rows = [json.loads(line.decode("utf-8")) for line in f if line.strip()]
        rng.shuffle(train_rows)

        # Prefer GTGT B2B VAT layouts first while keeping diversity across all train templates
        gtgt_rows = [r for r in train_rows if "gtgt_" in str(r.get("image_name") or "").lower()]
        other_rows = [r for r in train_rows if "gtgt_" not in str(r.get("image_name") or "").lower()]
        ordered = gtgt_rows + other_rows

        entries = set(zf.namelist())
        with out_jsonl.open("w", encoding="utf-8") as fout:
            for idx, row in enumerate(ordered):
                if generated >= args.count:
                    break
                img_name = str(row.get("image_name") or "").strip()
                member = f"images/{img_name}"
                if member not in entries:
                    continue
                with zf.open(member, "r") as img_f:
                    with Image.open(img_f) as im:
                        im.load()
                        deg_img, deg_bboxes, deg_meta = degrade_invoice_with_bboxes(
                            im,
                            row.get("bboxes") or [],
                            seed=args.seed + idx,
                        )
                out_name = f"aug_{generated:04d}_{Path(img_name).stem}.jpg"
                out_path = img_dir / out_name
                deg_img.save(out_path, format="JPEG", quality=88)

                rec = {
                    "id": f"aug_{generated:04d}",
                    "origin_id": row.get("id"),
                    "origin_image": img_name,
                    "split": "synthetic_train_only",
                    "is_synthetic": True,
                    "image_relpath": f"images/{out_name}",
                    "tokens": row.get("tokens") or [],
                    "bboxes": deg_bboxes,
                    "ner_tags": row.get("ner_tags") or [],
                    "degradation": deg_meta,
                }
                fout.write(json.dumps(rec, ensure_ascii=False) + "\n")
                generated += 1

    print(json.dumps({
        "generated": generated,
        "source_split": "train.jsonl",
        "output_dir": str(args.out_dir),
        "is_synthetic": True,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
