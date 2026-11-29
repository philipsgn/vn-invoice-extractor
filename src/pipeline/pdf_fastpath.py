# -*- coding: utf-8 -*-
"""
Digital PDF Fast-Path & Image Deskew Utilities.
Provides:
1. PyMuPDF exact Unicode text + bounding box extraction [0..1000] for digital PDFs
   (eliminates VietOCR typos and speeds up processing ~20x).
2. Lightweight bounded deskew for skewed scanned/camera invoice images.
"""
from typing import List, Tuple
import re
import numpy as np


def _has_valid_unicode_text(text: str) -> bool:
    """Rejects PDFs with broken/garbled CID font encodings."""
    if not text or len(text.strip()) < 30:
        return False
    # Count printable alphanumeric + Vietnamese chars vs replacement/control chars
    valid_chars = len(re.findall(r"[0-9A-Za-zÀ-ỹ]", text))
    bad_chars = text.count("\ufffd") + len(re.findall(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text))
    return valid_chars >= 40 and bad_chars <= max(2, valid_chars * 0.02)


def extract_digital_pdf_pages(file_bytes: bytes) -> List[Tuple[List[str], List[List[int]]]]:
    """
    Extracts per-page (words, normalized_bboxes[0..1000]) directly from digital PDFs.
    Returns [] if the PDF is a scan or lacks valid Unicode text-layer.
    """
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return []

    try:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
    except Exception:
        return []

    try:
        if len(doc) == 0:
            return []

        full_text_sample = "\n".join((doc[i].get_text("text") or "") for i in range(min(2, len(doc))))
        if not _has_valid_unicode_text(full_text_sample):
            return []

        pages_data: List[Tuple[List[str], List[List[int]]]] = []
        for page in doc:
            pw = float(page.rect.width or 1.0)
            ph = float(page.rect.height or 1.0)
            raw_words = page.get_text("words") or []
            # Sort strictly top-to-bottom (bucketed by 4pt), then left-to-right
            raw_words.sort(key=lambda w: (round(w[1] / 4.0) * 4.0, w[0]))

            words: List[str] = []
            bboxes: List[List[int]] = []
            for item in raw_words:
                x0, y0, x1, y1, w_text = item[:5]
                clean_w = str(w_text or "").strip()
                if not clean_w:
                    continue
                nx1 = max(0, min(1000, int(round(x0 / pw * 1000))))
                ny1 = max(0, min(1000, int(round(y0 / ph * 1000))))
                nx2 = max(nx1 + 1, min(1000, int(round(x1 / pw * 1000))))
                ny2 = max(ny1 + 1, min(1000, int(round(y1 / ph * 1000))))
                words.append(clean_w)
                bboxes.append([nx1, ny1, nx2, ny2])

            if len(words) >= 15:
                pages_data.append((words, bboxes))

        return pages_data
    except Exception:
        return []
    finally:
        doc.close()


def deskew_image_bgr(img_bgr: np.ndarray, min_angle: float = 0.6, max_angle: float = 8.0) -> np.ndarray:
    """
    Applies lightweight deskew using text-line orientation if skew is in [0.6, 8.0] degrees.
    Straight digital images are returned untouched.
    """
    if img_bgr is None or img_bgr.size == 0:
        return img_bgr
    try:
        import cv2
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        # Threshold dark text on light background
        _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        # Dilate horizontally to connect text lines
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 3))
        dilated = cv2.dilate(thresh, kernel, iterations=1)
        coords = np.column_stack(np.where(dilated > 0))
        if len(coords) < 500:
            return img_bgr

        rect = cv2.minAreaRect(coords[:, ::-1].astype(np.float32))
        angle = rect[-1]
        if angle < -45:
            angle = 90 + angle
        elif angle > 45:
            angle = angle - 90

        if abs(angle) < min_angle or abs(angle) > max_angle:
            return img_bgr

        h, w = img_bgr.shape[:2]
        center = (w // 2, h // 2)
        M = cv2.getRotationMatrix2D(center, angle, 1.0)
        return cv2.warpAffine(
            img_bgr, M, (w, h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        )
    except Exception:
        return img_bgr
