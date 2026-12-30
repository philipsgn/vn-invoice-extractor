# -*- coding: utf-8 -*-
"""
image_preprocessor.py
======================================================
Normalize real invoice images về chuẩn synthetic data.

PHÂN TÍCH SYNTHETIC DATA (800 samples):
  Width  : LUÔN 1588px  ← cố định
  Height : 123 sizes khác nhau (2246~2748+) ← thay đổi theo items

KẾT LUẬN:
  ✅ Chỉ normalize WIDTH về 1588px
  ✅ Height tự scale theo aspect ratio  ← KHÔNG pad/crop cứng
  ✅ Bbox proportion được bảo toàn hoàn toàn
======================================================
"""

import cv2
import numpy as np
from pathlib import Path
from typing import Tuple

# ── Chỉ fix WIDTH — đây là hằng số duy nhất trong synthetic data ──
TARGET_W = 1588

MIN_DPI_EQUIVALENT = 150   # px/inch minimum để OCR hoạt động tốt
A4_INCH_W          = 8.27
MIN_W              = int(A4_INCH_W * MIN_DPI_EQUIVALENT)   # ~1240 px


def normalize_invoice_image(
    image_path: Path,
    output_path: Path = None,
    target_w:   int   = TARGET_W,
    pad_color:  Tuple[int, int, int] = (255, 255, 255),
) -> Tuple[np.ndarray, int, int]:
    """
    Normalize real invoice image về chuẩn synthetic data.

    Pipeline:
      1. Load ảnh
      2. Nếu landscape → rotate về portrait
      3. Upscale nếu width < MIN_W
      4. Scale WIDTH về target_w, HEIGHT theo aspect ratio  ← KEY CHANGE
      5. Optional: save output

    Args:
        image_path:  Path đến ảnh gốc
        output_path: Nếu có → save ảnh đã normalize
        target_w:    Target width (default 1588 — khớp synthetic)
        pad_color:   Không dùng nữa nhưng giữ lại để backward compat

    Returns:
        (img_bgr, final_w, final_h) — width=1588, height tự scale
    """
    # ── 1. Load ───────────────────────────────────────────────
    img = cv2.imread(str(image_path))
    if img is None:
        raise ValueError(f"Không đọc được ảnh: {image_path}")

    h, w = img.shape[:2]
    print(f"   Original size : {w} × {h} px  (ratio {w/h:.3f})")

    # ── 2. Auto-rotate landscape → portrait ──────────────────
    if w > h:
        img  = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
        h, w = img.shape[:2]
        print(f"   Rotated       : {w} × {h} px (landscape → portrait)")

    # ── 3. Upscale nếu quá nhỏ ───────────────────────────────
    if w < MIN_W:
        scale = MIN_W / w
        new_w = int(w * scale)
        new_h = int(h * scale)
        img   = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
        h, w  = img.shape[:2]
        print(f"   Upscaled      : {w} × {h} px (scale={scale:.2f})")

    # ── 4. Scale WIDTH → target_w, HEIGHT theo aspect ratio ──
    # ✅ KHÔNG pad/crop cứng height — synthetic height cũng variable
    scale  = target_w / w
    new_w  = target_w
    new_h  = int(h * scale)

    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    img    = cv2.resize(img, (new_w, new_h), interpolation=interp)
    h, w   = img.shape[:2]

    print(f"   Normalized    : {w} × {h} px  (width fixed={target_w}, height scaled)")

    # ── 5. Save nếu cần ──────────────────────────────────────
    if output_path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(output_path), img)
        print(f"   Saved         : {output_path}")

    return img, w, h


def normalize_batch(
    input_dir:  Path,
    output_dir: Path,
    target_w:   int = TARGET_W,
) -> None:
    """Normalize toàn bộ ảnh trong input_dir → output_dir."""
    input_dir  = Path(input_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    images = sorted(
        list(input_dir.glob("*.png")) +
        list(input_dir.glob("*.jpg")) +
        list(input_dir.glob("*.jpeg"))
    )

    print(f"\n🔄 Normalizing {len(images)} images → {output_dir}")
    print(f"   Target width: {target_w}px (height auto-scaled)\n")

    ok = 0
    for img_path in images:
        print(f"📄 {img_path.name}")
        try:
            normalize_invoice_image(
                image_path  = img_path,
                output_path = output_dir / img_path.name,
                target_w    = target_w,
            )
            ok += 1
        except Exception as e:
            print(f"   ❌ Error: {e}")
        print()

    print(f"✅ Done: {ok}/{len(images)} images normalized")


# ── Phase 4B: Geometry-Tracked Preprocessing & Inverse BBox Mapping ──────────

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Any


@dataclass
class PreprocessOptions:
    """Options controlling preprocess_invoice_image()."""
    target_w: int = TARGET_W
    min_w: int = MIN_W
    auto_rotate_landscape: bool = True
    enable_deskew: bool = True
    deskew_min_angle: float = 0.6
    deskew_max_angle: float = 8.0
    resize_to_target_width: bool = True
    upscale_if_small: bool = False
    enable_clahe: bool = True
    clahe_clip_limit: float = 1.8
    clahe_illumination_threshold: float = 35.0


@dataclass
class PreprocessedPage:
    """Output of preprocess_invoice_image() with exact 3x3 frame transforms."""
    image_bgr: np.ndarray
    source_width: int
    source_height: int
    processed_width: int
    processed_height: int
    source_to_processed: np.ndarray
    processed_to_source: np.ndarray
    page_index: int = 0
    operations: List[Dict[str, Any]] = field(default_factory=list)
    quality_metrics: Dict[str, Any] = field(default_factory=dict)
    fallback_reason: Optional[str] = None


def _estimate_deskew_angle_and_apply(
    img_bgr: np.ndarray,
    min_angle: float = 0.6,
    max_angle: float = 8.0,
) -> Tuple[np.ndarray, np.ndarray, float, float]:
    """
    Estimate text-line skew angle using Otsu + horizontal dilation + minAreaRect.
    Returns (deskewed_bgr, H_deskew_3x3_float64, raw_estimated_deg, applied_angle_deg).
    Preserves out-of-range raw_estimated_deg so residual skew can be escalated accurately.
    """
    ident = np.eye(3, dtype=np.float64)
    if img_bgr is None or img_bgr.size == 0:
        return img_bgr, ident, 0.0, 0.0
    try:
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 3))
        dilated = cv2.dilate(thresh, kernel, iterations=1)
        coords = np.column_stack(np.where(dilated > 0))
        if len(coords) < 500:
            return img_bgr, ident, 0.0, 0.0

        rect = cv2.minAreaRect(coords[:, ::-1].astype(np.float32))
        angle = float(rect[-1])
        if angle < -45.0:
            angle = 90.0 + angle
        elif angle > 45.0:
            angle = angle - 90.0

        if not np.isfinite(angle):
            return img_bgr, ident, 0.0, 0.0

        raw_est = round(angle, 4)
        if abs(angle) < min_angle or abs(angle) > max_angle:
            return img_bgr, ident, raw_est, 0.0

        h, w = img_bgr.shape[:2]
        center = (w / 2.0, h / 2.0)
        M = cv2.getRotationMatrix2D(center, angle, 1.0)
        rotated = cv2.warpAffine(
            img_bgr, M, (w, h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        )
        H = np.eye(3, dtype=np.float64)
        H[:2, :] = M.astype(np.float64)
        return rotated, H, raw_est, raw_est
    except Exception:
        return img_bgr, ident, 0.0, 0.0


def _compute_image_quality_metrics(
    img_bgr: np.ndarray,
    estimated_skew_deg: float = 0.0,
    applied_deskew_deg: float = 0.0,
) -> Dict[str, Any]:
    """Compute lightweight image diagnostics on grayscale / LAB luminance."""
    residual_skew = round(abs(float(estimated_skew_deg) - float(applied_deskew_deg)), 4)
    if img_bgr is None or img_bgr.size == 0:
        return {
            "blur_laplacian_var": 0.0,
            "contrast_std": 0.0,
            "illumination_unevenness": 0.0,
            "estimated_skew_deg": round(float(estimated_skew_deg), 4),
            "applied_deskew_deg": round(float(applied_deskew_deg), 4),
            "residual_skew_deg": residual_skew,
        }
    h, w = img_bgr.shape[:2]
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY) if img_bgr.ndim == 3 else img_bgr
    blur_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    contrast_std = float(np.std(gray))

    # Estimate uneven illumination on a downscaled luminance map (p95 - p5 of heavily blurred bg)
    max_side = max(h, w)
    if max_side > 256:
        scale = 256.0 / float(max_side)
        small_w = max(8, int(round(w * scale)))
        small_h = max(8, int(round(h * scale)))
        small_gray = cv2.resize(gray, (small_w, small_h), interpolation=cv2.INTER_AREA)
    else:
        small_gray = gray
    bg = cv2.GaussianBlur(small_gray.astype(np.float32), (0, 0), sigmaX=15.0)
    p5, p95 = np.percentile(bg, [5, 95])
    illum_uneven = float(max(0.0, p95 - p5))

    return {
        "blur_laplacian_var": round(blur_var, 2),
        "contrast_std": round(contrast_std, 2),
        "illumination_unevenness": round(illum_uneven, 2),
        "estimated_skew_deg": round(float(estimated_skew_deg), 4),
        "applied_deskew_deg": round(float(applied_deskew_deg), 4),
        "residual_skew_deg": residual_skew,
        "source_width": int(w),
        "source_height": int(h),
    }


def preprocess_invoice_image(
    image_bgr: np.ndarray,
    *,
    page_index: int = 0,
    options: Optional[PreprocessOptions] = None,
) -> PreprocessedPage:
    """
    Preprocess an invoice BGR image while tracking exact float64 3x3 homogeneous
    geometry H_{S->P} = H_resize @ H_deskew @ H_orientation and its inverse.
    Consolidates deskew so callers must NOT run deskew_image_bgr() separately.
    """
    opts = options or PreprocessOptions()
    if image_bgr is None or not isinstance(image_bgr, np.ndarray) or image_bgr.size == 0 or image_bgr.ndim not in (2, 3):
        raise ValueError("Invalid image_bgr supplied to preprocess_invoice_image")

    if image_bgr.ndim == 2:
        working = cv2.cvtColor(image_bgr, cv2.COLOR_GRAY2BGR)
    else:
        working = image_bgr.copy()

    baseline = working.copy()
    src_h, src_w = baseline.shape[:2]
    operations: List[Dict[str, Any]] = []
    fallback_reason: Optional[str] = None

    # 1. Orientation (landscape -> portrait 90° CW)
    H_orient = np.eye(3, dtype=np.float64)
    if opts.auto_rotate_landscape and src_w > src_h:
        working = cv2.rotate(working, cv2.ROTATE_90_CLOCKWISE)
        # Pixel-edge mapping: (x, y) in (src_w, src_h) -> (src_h - y, x) in (src_h, src_w)
        H_orient = np.array([
            [0.0, -1.0, float(src_h)],
            [1.0,  0.0, 0.0],
            [0.0,  0.0, 1.0],
        ], dtype=np.float64)
        operations.append({"op": "rotate_90_cw", "src_w": src_w, "src_h": src_h})

    # 2. Deskew (single consolidated pass; preserves raw out-of-range skew estimate)
    H_deskew = np.eye(3, dtype=np.float64)
    raw_skew_est = 0.0
    applied_angle = 0.0
    if opts.enable_deskew:
        working, H_deskew, raw_skew_est, applied_angle = _estimate_deskew_angle_and_apply(
            working,
            min_angle=opts.deskew_min_angle,
            max_angle=opts.deskew_max_angle,
        )
        if applied_angle != 0.0:
            operations.append({"op": "deskew", "angle_deg": applied_angle})

    # 3. Resize (exact realized output dimensions)
    H_resize = np.eye(3, dtype=np.float64)
    cur_h, cur_w = working.shape[:2]
    if opts.resize_to_target_width and cur_w > 0 and cur_h > 0:
        desired_w = int(opts.target_w)
        if cur_w != desired_w:
            scale = float(desired_w) / float(cur_w)
            new_w = max(1, desired_w)
            new_h = max(1, int(round(cur_h * scale)))
            interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
            working = cv2.resize(working, (new_w, new_h), interpolation=interp)
            out_h, out_w = working.shape[:2]
            H_resize = np.array([
                [float(out_w) / float(cur_w), 0.0, 0.0],
                [0.0, float(out_h) / float(cur_h), 0.0],
                [0.0, 0.0, 1.0],
            ], dtype=np.float64)
            operations.append({"op": "resize", "from": [cur_w, cur_h], "to": [out_w, out_h]})
    elif opts.upscale_if_small and cur_w < int(opts.min_w) and cur_w > 0 and cur_h > 0:
        scale = float(opts.min_w) / float(cur_w)
        new_w = max(1, int(round(cur_w * scale)))
        new_h = max(1, int(round(cur_h * scale)))
        working = cv2.resize(working, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
        out_h, out_w = working.shape[:2]
        H_resize = np.array([
            [float(out_w) / float(cur_w), 0.0, 0.0],
            [0.0, float(out_h) / float(cur_h), 0.0],
            [0.0, 0.0, 1.0],
        ], dtype=np.float64)
        operations.append({"op": "upscale", "from": [cur_w, cur_h], "to": [out_w, out_h]})

    # 4. Compose & validate exact invertible transform
    H_s2p = H_resize @ H_deskew @ H_orient
    if (
        not np.all(np.isfinite(H_s2p))
        or abs(float(np.linalg.det(H_s2p))) <= 1e-9
    ):
        working = baseline
        H_s2p = np.eye(3, dtype=np.float64)
        H_p2s = np.eye(3, dtype=np.float64)
        operations = []
        fallback_reason = "singular_transform_matrix"
    else:
        try:
            H_p2s = np.linalg.inv(H_s2p)
            if not np.all(np.isfinite(H_p2s)):
                raise np.linalg.LinAlgError("non-finite inverse")
        except np.linalg.LinAlgError:
            working = baseline
            H_s2p = np.eye(3, dtype=np.float64)
            H_p2s = np.eye(3, dtype=np.float64)
            operations = []
            fallback_reason = "singular_transform_matrix"

    # 5. Quality metrics on original image (before optional photometric adjustment)
    quality_metrics = _compute_image_quality_metrics(
        baseline,
        estimated_skew_deg=raw_skew_est,
        applied_deskew_deg=applied_angle,
    )
    proc_h, proc_w = working.shape[:2]
    quality_metrics["processed_width"] = int(proc_w)
    quality_metrics["processed_height"] = int(proc_h)
    quality_metrics["clahe_applied"] = False

    # 6. Conservative luminance-only CLAHE for uneven illumination / shadows
    # Guard against measurable contrast degradation (require >= 92% global L-std OR
    # >= 88% global std accompanied by >= 105% local edge sharpness improvement).
    if opts.enable_clahe and quality_metrics["illumination_unevenness"] >= float(opts.clahe_illumination_threshold):
        try:
            lab = cv2.cvtColor(working, cv2.COLOR_BGR2LAB)
            l_ch, a_ch, b_ch = cv2.split(lab)
            base_l_std = float(np.std(l_ch))
            base_lap = float(cv2.Laplacian(l_ch, cv2.CV_64F).var())
            clahe = cv2.createCLAHE(clipLimit=float(opts.clahe_clip_limit), tileGridSize=(8, 8))
            l_enh = clahe.apply(l_ch)
            enh_l_std = float(np.std(l_enh))
            enh_lap = float(cv2.Laplacian(l_enh, cv2.CV_64F).var())
            global_ok = (base_l_std <= 0.0) or (enh_l_std >= 0.92 * base_l_std)
            local_boost_ok = (base_l_std > 0.0 and enh_l_std >= 0.88 * base_l_std and base_lap > 0.0 and enh_lap >= 1.05 * base_lap)
            if not (global_ok or local_boost_ok):
                fallback_reason = fallback_reason or "clahe_degraded_contrast"
            else:
                merged = cv2.merge((l_enh, a_ch, b_ch))
                cand = cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)
                if np.all(np.isfinite(cand)):
                    working = cand
                    quality_metrics["clahe_applied"] = True
                    quality_metrics["clahe_l_std_before"] = round(base_l_std, 3)
                    quality_metrics["clahe_l_std_after"] = round(enh_l_std, 3)
                    operations.append({
                        "op": "clahe_luminance",
                        "clip_limit": float(opts.clahe_clip_limit),
                        "tile_grid": [8, 8],
                    })
                else:
                    fallback_reason = fallback_reason or "clahe_non_finite_output"
        except Exception:
            fallback_reason = fallback_reason or "clahe_error"

    return PreprocessedPage(
        image_bgr=working,
        source_width=int(src_w),
        source_height=int(src_h),
        processed_width=int(proc_w),
        processed_height=int(proc_h),
        source_to_processed=H_s2p,
        processed_to_source=H_p2s,
        page_index=int(page_index),
        operations=operations,
        quality_metrics=quality_metrics,
        fallback_reason=fallback_reason,
    )


def map_quad_to_original(
    bbox_norm_1000: Optional[Sequence[Any]],
    page: Optional[PreprocessedPage],
) -> Optional[List[Tuple[float, float]]]:
    """
    Map all 4 corners of a normalized [0..1000] bbox from processed frame P
    back to normalized floating-point [0..1000] coordinates in original frame S.
    Returns None for invalid, non-finite, or degenerate inputs.
    """
    if bbox_norm_1000 is None or page is None:
        return None
    if not isinstance(bbox_norm_1000, (list, tuple)) or len(bbox_norm_1000) != 4:
        return None
    vals: List[float] = []
    for v in bbox_norm_1000:
        if isinstance(v, bool):
            return None
        try:
            fv = float(v)
        except (TypeError, ValueError):
            return None
        if not np.isfinite(fv):
            return None
        vals.append(fv)
    x1, y1, x2, y2 = vals
    if x2 <= x1 or y2 <= y1:
        return None
    if (
        page.source_width <= 0
        or page.source_height <= 0
        or page.processed_width <= 0
        or page.processed_height <= 0
    ):
        return None
    H_inv = page.processed_to_source
    if H_inv is None or H_inv.shape != (3, 3) or not np.all(np.isfinite(H_inv)):
        return None
    if abs(float(np.linalg.det(H_inv))) <= 1e-9:
        return None
    if int(np.linalg.matrix_rank(H_inv)) < 3:
        return None
    cond = float(np.linalg.cond(H_inv))
    if not np.isfinite(cond) or cond >= 1e8:
        return None

    pw = float(page.processed_width)
    ph = float(page.processed_height)
    sw = float(page.source_width)
    sh = float(page.source_height)

    corners_p = np.array([
        [x1 * pw / 1000.0, y1 * ph / 1000.0, 1.0],
        [x2 * pw / 1000.0, y1 * ph / 1000.0, 1.0],
        [x2 * pw / 1000.0, y2 * ph / 1000.0, 1.0],
        [x1 * pw / 1000.0, y2 * ph / 1000.0, 1.0],
    ], dtype=np.float64).T  # (3, 4)

    mapped = H_inv @ corners_p  # (3, 4)
    if not np.all(np.isfinite(mapped)):
        return None

    quad_s: List[Tuple[float, float]] = []
    for i in range(4):
        w_h = float(mapped[2, i])
        if abs(w_h) <= 1e-9:
            return None
        sx = (float(mapped[0, i]) / w_h) * (1000.0 / sw)
        sy = (float(mapped[1, i]) / w_h) * (1000.0 / sh)
        if not (np.isfinite(sx) and np.isfinite(sy)):
            return None
        quad_s.append((sx, sy))
    return quad_s


def map_bbox_to_original(
    bbox_norm_1000: Optional[Sequence[Any]],
    page: Optional[PreprocessedPage],
) -> Optional[List[int]]:
    """
    Map a normalized [0..1000] bbox from processed frame P back to an enclosing
    axis-aligned [x1, y1, x2, y2] integer bbox clipped to [0, 1000] in frame S.
    Clipping happens strictly AFTER transforming all four corners.
    """
    quad = map_quad_to_original(bbox_norm_1000, page)
    if not quad:
        return None
    xs = [pt[0] for pt in quad]
    ys = [pt[1] for pt in quad]
    rx1 = max(0, min(1000, int(round(min(xs)))))
    ry1 = max(0, min(1000, int(round(min(ys)))))
    rx2 = max(0, min(1000, int(round(max(xs)))))
    ry2 = max(0, min(1000, int(round(max(ys)))))
    if rx2 <= rx1 or ry2 <= ry1:
        return None
    return [rx1, ry1, rx2, ry2]