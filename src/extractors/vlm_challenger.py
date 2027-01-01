# -*- coding: utf-8 -*-
"""
Compact VLM Challenger Extractor (Hybrid 2-Tier KIE 9x% — Phase R3).

Implements `src.models.base_extractor.BaseExtractor` with ZERO eager heavy ML imports
so Vercel Serverless (`requirements-vercel.txt`) stays completely untouched.
Supports:
- `Qwen/Qwen2.5-VL-3B-Instruct` (lazy-loaded on CUDA/ZeroGPU with bf16/fp16 & pixel budget)
- `PaddlePaddle/PaddleOCR-VL` (explicit allowlist; native API without unpinned remote code)
- Injected `generate_fn(image, prompt) -> str` for deterministic offline testing.

All outputs pass fail-closed arithmetic & MST verification (`verify_vlm_output`),
preserve `KCT` vs `0%` vs `MIXED` VAT treatment explicitly, ground extracted fields back to
unambiguous OCR token bounding boxes for Split-View Inspector Focus Pulse, and ALWAYS enforce
`requires_human_review = True`.
"""
from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

from src.models.base_extractor import BaseExtractor
from src.utils.invoice_dates import normalize_invoice_date

SUPPORTED_VLM_MODELS = (
    "Qwen/Qwen2.5-VL-3B-Instruct",
    "Qwen/Qwen2.5-VL-7B-Instruct",
    "PaddlePaddle/PaddleOCR-VL",
)
MAX_SAFE_VND = float((1 << 53) - 1)

VN_INVOICE_COMPACT_HEADER_PROMPT = (
    "Bạn là chuyên gia trích xuất hóa đơn Việt Nam (GTGT / bán hàng / biên lai). "
    "CHỈ trích xuất thông tin header và tổng tiền (KHÔNG liệt kê line_items). "
    "Trả về DUY NHẤT một JSON object hợp lệ (không giải thích thêm):\n"
    "{\n"
    '  "invoice_type": "HOA_DON_GTGT | HOA_DON_BAN_HANG | RECEIPT",\n'
    '  "invoice_symbol": "chuỗi ký hiệu, vd 1C24TSS hoặc rỗng",\n'
    '  "invoice_number": "số hóa đơn, giữ nguyên chữ số 0 đầu nếu có",\n'
    '  "invoice_date": "DD/MM/YYYY hoặc rỗng",\n'
    '  "seller_name": "tên đơn vị bán hàng",\n'
    '  "seller_tax_id": "MST NGƯỜI BÁN (10 hoặc 13 số, nằm dưới mục Đơn vị bán hàng / Người bán; TUYỆT ĐỐI KHÔNG lấy MST Người mua, Số tài khoản ngân hàng, Điện thoại, hay MST nhà cung cấp phần mềm VNPT/MISA/Viettel/BKAV ở footer)",\n'
    '  "buyer_name": "tên người mua / công ty mua",\n'
    '  "buyer_tax_id": "MST người mua hoặc rỗng",\n'
    '  "subtotal": số nguyên VND trước thuế (hoặc null),\n'
    '  "discount_amount": số nguyên VND tiền giảm trừ/chiết khấu in trên hóa đơn (mặc định 0),\n'
    '  "discount_evidence": "trích nguyên văn ngắn dòng giảm trừ trên ảnh, hoặc chuỗi rỗng",\n'
    '  "vat_rate": "0% | 5% | 8% | 10% | KCT | chuỗi ghép thuế suất hỗn hợp | rỗng",\n'
    '  "vat_amount": số nguyên VND tiền thuế GTGT (hoặc null),\n'
    '  "total_amount": số nguyên VND tổng cộng thanh toán sau thuế và sau giảm trừ\n'
    "}\n"
    "Lưu ý: Phân biệt rõ KCT với 0%. Chỉ ghi discount_amount > 0 khi có dòng chữ giảm trừ thật sự trên ảnh và trích lại vào discount_evidence."
)

VN_INVOICE_VLM_PROMPT = (
    "Bạn là chuyên gia trích xuất hóa đơn Việt Nam (GTGT / bán hàng / biên lai). "
    "Hãy đọc ảnh và trả về DUY NHẤT một JSON object hợp lệ (không giải thích thêm) theo schema:\n"
    "{\n"
    '  "invoice_type": "HOA_DON_GTGT | HOA_DON_BAN_HANG | RECEIPT",\n'
    '  "invoice_symbol": "chuỗi ký hiệu, vd 1C24TSS hoặc rỗng",\n'
    '  "invoice_number": "số hóa đơn, giữ nguyên chữ số 0 đầu nếu có",\n'
    '  "invoice_date": "DD/MM/YYYY hoặc rỗng",\n'
    '  "seller_name": "tên đơn vị bán hàng",\n'
    '  "seller_tax_id": "MST NGƯỜI BÁN (10 hoặc 13 số, nằm dưới mục Đơn vị bán hàng / Người bán; TUYỆT ĐỐI KHÔNG lấy MST Người mua, Số tài khoản ngân hàng, Điện thoại, hay MST nhà cung cấp phần mềm VNPT/MISA/Viettel/BKAV ở footer)",\n'
    '  "buyer_name": "tên người mua / công ty mua",\n'
    '  "buyer_tax_id": "MST người mua (nằm dưới mục Người mua) hoặc rỗng",\n'
    '  "subtotal": số nguyên VND trước thuế (hoặc null),\n'
    '  "discount_amount": số nguyên VND tiền giảm trừ/chiết khấu in trên hóa đơn (mặc định 0 nếu không có),\n'
    '  "discount_evidence": "trích nguyên văn ngắn dòng giảm trừ/chiết khấu trên ảnh, hoặc chuỗi rỗng",\n'
    '  "vat_rate": "0% | 5% | 8% | 10% | KCT | chuỗi ghép thuế suất hỗn hợp | rỗng",\n'
    '  "vat_amount": số nguyên VND tiền thuế GTGT (hoặc null),\n'
    '  "total_amount": số nguyên VND tổng cộng thanh toán sau thuế và sau giảm trừ,\n'
    '  "line_items": [{"description": "...", "unit": "...", "quantity": 1, "unit_price": 0, "vat_rate": "...", "line_tax": 0, "total": 0}]\n'
    "}\n"
    "Lưu ý: Phân biệt rõ KCT (không chịu thuế) với 0%. Chỉ ghi discount_amount > 0 khi có dòng chữ giảm trừ thật sự trên ảnh và trích lại vào discount_evidence. Không tự bịa số không nhìn thấy trên ảnh."
)

VN_RECEIPT_FULL_PROMPT = (
    "Đọc hóa đơn hoặc biên lai Việt Nam. Chỉ trả về một đối tượng JSON theo mẫu:\n"
    '{"seller_name": null, "invoice_date": null, "invoice_number": null, '
    '"receipt_id": null, "total_amount": null, "line_items": ['
    '{"description": null, "quantity": null, "unit_price": null, "discount": null, "total": null}]}\n'
    "Ghi ngày YYYY-MM-DD, giữ số 0 đầu của số hóa đơn và mã giao dịch (Số GD). "
    "Gộp tên và giá ở hai dòng của cùng mặt hàng. Ghi tiền VND, giảm giá từng dòng "
    "và thành tiền như in trên phiếu. Không suy đoán, dùng null cho trường thiếu "
    "và [] nếu không thấy mặt hàng."
)

DEFAULT_MIN_PIXELS = 3136

VN_INVOICE_SELLER_HEADER_PROMPT = (
    "Đọc vùng đầu hóa đơn.\n\n"
    "Xác định đơn vị trực tiếp bán hàng hoặc chi nhánh bán hàng.\n"
    "Giữ đầy đủ mã số thuế 10 chữ số hoặc 10 chữ số kèm\n"
    "hậu tố chi nhánh 3 chữ số nếu được in trên hóa đơn.\n\n"
    "Phân biệt MST trụ sở chính, MST chi nhánh bán hàng,\n"
    "MST người mua và MST nhà cung cấp phần mềm.\n\n"
    "Chỉ trả về JSON:\n"
    "{\n"
    '  "seller_name": "",\n'
    '  "seller_tax_id": "",\n'
    '  "seller_evidence": ""\n'
    "}\n\n"
    "Nếu không xác định được, để trống."
)

SOFTWARE_PROVIDER_CUES = (
    "fpt",
    "misa",
    "meinvoice",
    "bkav",
    "viettel",
    "vnpt",
    "minvoice",
    "mat bao",
    "easyinvoice",
    "ehoadon",
    "softdreams",
    "cyberbill",
    "thai son",
    "thaison",
    "nacencomm",
    "cung cap giai phap",
    "don vi cung cap",
    "phan mem hoa don",
)

BRANCH_CUES = (
    "chi nhanh",
    "cn ",
    "van phong dai dien",
    "cua hang",
    "tram ",
    "dia diem kinh doanh",
)

_BUYER_ROLE_CUES = (
    "nguoi mua",
    "ben mua",
    "don vi mua",
    "khach hang",
)

_SOFTWARE_PROVIDER_CUE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(c.strip()) for c in SOFTWARE_PROVIDER_CUES) + r")\b"
)
_BRANCH_CUE_RE = re.compile(
    r"\b(?:chi nhanh|van phong dai dien|cua hang|dia diem kinh doanh|cn(?=\s|[:.\-]))\b|\btram\s+"
)
_BUYER_ROLE_CUE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(c) for c in _BUYER_ROLE_CUES) + r")\b"
)


def build_qwen_image_size(max_pixels: int, min_pixels: int = DEFAULT_MIN_PIXELS) -> Dict[str, int]:
    """Build Qwen2.5-VL processor `size` dict (pixel-area bounds) replacing deprecated `max_pixels`."""
    min_px = int(min_pixels)
    max_px = int(max_pixels)
    if min_px <= 0:
        raise ValueError(f"min_pixels must be > 0, got {min_pixels!r}")
    if max_px < min_px:
        raise ValueError(f"max_pixels ({max_px}) must be >= min_pixels ({min_px})")
    return {"shortest_edge": min_px, "longest_edge": max_px}


def crop_seller_header_band(image: Image.Image) -> Tuple[Image.Image, Dict[str, Any]]:
    """Crop upper seller-header band from original RGB image prior to full-page resizing."""
    if image is None:
        raise ValueError("image must not be None")
    width, height = image.size
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid image dimensions: {(width, height)}")
    if height >= width:
        layout = "portrait"
        crop_h = max(1, int(round(height * 0.30)))
    else:
        layout = "landscape"
        crop_h = max(1, int(round(height * 0.40)))
    crop_h = min(height, crop_h)
    cropped = image.crop((0, 0, width, crop_h))
    meta = {
        "layout": layout,
        "crop_box": [0, 0, width, crop_h],
        "orig_size": [width, height],
        "crop_size": [width, crop_h],
    }
    return cropped, meta


def _normalize_mst_for_compare(raw: Any) -> str:
    """Normalize Vietnamese MST spacing/hyphenation without mutating digits."""
    s = re.sub(r"\s+", "", str(raw or ""))
    if not s:
        return ""
    if s.isascii() and re.match(r"^\d{13}$", s):
        return f"{s[:10]}-{s[10:]}"
    return s


def _canonical_mst_digits(raw: Any) -> str:
    """Canonical ASCII digit-only representation for MST equality checks (e.g. '030-2994301' -> '0302994301')."""
    s = re.sub(r"[\s\-]", "", str(raw or ""))
    return s if (s.isascii() and s.isdigit()) else ""


_PLACEHOLDER_SELLER_VALUES = frozenset({
    "unknown", "unk", "none", "null", "nil", "na", "n/a", "empty", "blank",
    "khong ro", "chua ro", "khong xac dinh", "chua xac dinh", "trong", "khong co",
    "test", "sample", "placeholder", "todo", "tbd",
})
_MST_CANDIDATE_IN_TEXT_RE = re.compile(r"\b\d(?:[\s\-\.]*\d){9}(?:[\s\-\.]*\d{3})?\b", re.ASCII)
_SELLER_ROLE_TEXT_RE = re.compile(
    r"\b(?:ho va ten nguoi ban hang|ten don vi ban hang|ten nguoi ban hang|don vi ban hang|nguoi ban hang|ben ban hang|don vi ban|nguoi ban|ben ban|ten don vi|ma so thue|mst|cong ty|cty|chi nhanh|cua hang|tnhh|co phan|doanh nghiep|ho kinh doanh)\b"
)
_SELLER_LABEL_STOPWORDS = frozenset({
    "ten", "ho", "va", "don", "vi", "nguoi", "ben", "ban", "hang",
    "mst", "ma", "so", "thue", "cong", "ty", "cty", "tnhh", "cp", "dn",
})


def _extract_mst_digit_tokens(text: Any) -> List[str]:
    norm_text = re.sub(r"[\u00a0\u1680\u2000-\u200b\u202f\u205f\u3000\s]+", " ", str(text or ""))
    out: List[str] = []
    for tok in _MST_CANDIDATE_IN_TEXT_RE.findall(norm_text):
        d = _canonical_mst_digits(re.sub(r"\.", "", tok))
        if len(d) in (10, 13):
            out.append(d)
    return out


def _strip_placeholders_and_roles(clean_text: str) -> List[str]:
    """Strip role labels, header stopwords, and single/multi-word placeholders, returning remaining tokens."""
    if not clean_text or clean_text in _PLACEHOLDER_SELLER_VALUES:
        return []
    scrubbed = _SELLER_ROLE_TEXT_RE.sub(" ", clean_text)
    scrubbed = re.sub(r"\s+", " ", scrubbed).strip()
    if not scrubbed or scrubbed in _PLACEHOLDER_SELLER_VALUES:
        return []
    for ph in sorted(_PLACEHOLDER_SELLER_VALUES, key=len, reverse=True):
        if " " in ph:
            scrubbed = re.sub(r"\b" + re.escape(ph) + r"\b", " ", scrubbed)
    return [
        w for w in scrubbed.split()
        if len(w) >= 2 and w not in _PLACEHOLDER_SELLER_VALUES and w not in _SELLER_LABEL_STOPWORDS
    ]


def _has_meaningful_seller_evidence(
    seller_name: Any,
    seller_evidence: Any,
    crop_mst_digits: str,
    buyer_mst_digits: str = "",
) -> bool:
    """Require non-placeholder, non-contradictory seller attribution before replacing a valid MST."""
    nf = _fold(seller_name)
    ef = _fold(seller_evidence)
    name_clean = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", nf)).strip()
    ev_clean = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", ef)).strip()

    # Reject explicit contradictory MST digits inside evidence/name text (including formatted & NBSP variants)
    text_msts = _extract_mst_digit_tokens(f"{seller_name or ''} {seller_evidence or ''}")
    if buyer_mst_digits and buyer_mst_digits in text_msts:
        return False
    if crop_mst_digits and any(m != crop_mst_digits for m in text_msts):
        return False

    # Apply equivalent placeholder stripping to seller_name AND seller_evidence
    name_meaningful = _strip_placeholders_and_roles(name_clean)
    if name_meaningful and (_SELLER_ROLE_TEXT_RE.search(name_clean) or len(name_meaningful) >= 2):
        return True

    if ev_clean and ev_clean not in _PLACEHOLDER_SELLER_VALUES:
        if crop_mst_digits and crop_mst_digits in text_msts:
            return True
        if _SELLER_ROLE_TEXT_RE.search(ev_clean) and _strip_placeholders_and_roles(ev_clean):
            return True
    return False


def should_trigger_seller_header_crop(parsed: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Determine if runtime-only signals warrant a bounded seller-header crop pass.

    Note: The default compact full-page prompt does not explicitly request `seller_evidence`,
    so full-page runs trigger primarily on `seller_name` / MST fields plus optional `seller_evidence`
    when emitted and preserved by `parse_vlm_json_response`.

    NEVER consults benchmark GT, known failing IDs, or manifest `mst_mod11_ok`.
    NEVER blacklists valid MSTs (e.g., `0100108656`).
    """
    reasons: List[str] = []
    data = parsed if isinstance(parsed, dict) else {}
    seller_mst = _normalize_mst_for_compare(data.get("seller_tax_id"))
    buyer_mst = _normalize_mst_for_compare(data.get("buyer_tax_id"))
    seller_digits = _canonical_mst_digits(seller_mst)
    buyer_digits = _canonical_mst_digits(buyer_mst)
    seller_name_folded = _fold(data.get("seller_name"))
    seller_ev_folded = _fold(data.get("seller_evidence"))
    seller_text_folded = f"{seller_name_folded} {seller_ev_folded}".strip()
    buyer_name_folded = _fold(data.get("buyer_name"))

    mst_ok, _mst_err = validate_vn_mst(seller_mst)
    if not mst_ok:
        reasons.append("MISSING_OR_INVALID_SELLER_MST")

    if seller_digits and buyer_digits and seller_digits == buyer_digits:
        reasons.append("SELLER_EQUALS_BUYER_MST")

    buyer_conflict = False
    if buyer_name_folded and len(buyer_name_folded) >= 6 and seller_text_folded:
        if buyer_name_folded in seller_text_folded or (
            seller_name_folded and len(seller_name_folded) >= 6 and seller_name_folded in buyer_name_folded
        ):
            buyer_conflict = True
    if not buyer_conflict and seller_text_folded and _BUYER_ROLE_CUE_RE.search(seller_text_folded):
        buyer_conflict = True
    if buyer_conflict:
        reasons.append("SELLER_EVIDENCE_CONFLICTS_BUYER")

    if (
        seller_digits.isascii()
        and len(seller_digits) == 10
        and seller_text_folded
        and _BRANCH_CUE_RE.search(seller_text_folded)
    ):
        reasons.append("BRANCH_CUE_WITH_PARENT_ONLY_MST")

    if seller_text_folded and _SOFTWARE_PROVIDER_CUE_RE.search(seller_text_folded):
        reasons.append("SELLER_SOFTWARE_PROVIDER_CUE")

    return bool(reasons), reasons


def resolve_seller_header_crop_candidate(
    original_parsed: Dict[str, Any],
    crop_parsed: Dict[str, Any],
    trigger_reasons: List[str],
) -> Dict[str, Any]:
    """Resolve disagreements between full-page and seller-header crop MST candidates fail-closed."""
    orig = original_parsed if isinstance(original_parsed, dict) else {}
    crop = crop_parsed if isinstance(crop_parsed, dict) else {}
    reasons = list(trigger_reasons or [])

    orig_mst = _normalize_mst_for_compare(orig.get("seller_tax_id"))
    crop_mst = _normalize_mst_for_compare(crop.get("seller_tax_id"))
    buyer_mst = _normalize_mst_for_compare(orig.get("buyer_tax_id"))
    orig_digits = _canonical_mst_digits(orig_mst)
    crop_digits = _canonical_mst_digits(crop_mst)
    buyer_digits = _canonical_mst_digits(buyer_mst)
    orig_buyer_name_folded = _fold(orig.get("buyer_name"))
    crop_name_folded = _fold(crop.get("seller_name"))
    crop_ev_folded = _fold(crop.get("seller_evidence"))
    crop_text_folded = f"{crop_name_folded} {crop_ev_folded}".strip()

    crop_parse_failed = crop.get("_parse_ok") is False
    crop_mst_ok, _ = validate_vn_mst(crop_mst)
    crop_is_buyer_mst = bool(crop_digits and buyer_digits and crop_digits == buyer_digits)
    crop_has_buyer_cue = bool(crop_text_folded and _BUYER_ROLE_CUE_RE.search(crop_text_folded))
    crop_conflicts_buyer_name = bool(
        orig_buyer_name_folded
        and len(orig_buyer_name_folded) >= 6
        and crop_text_folded
        and (
            orig_buyer_name_folded in crop_text_folded
            or (crop_name_folded and len(crop_name_folded) >= 6 and crop_name_folded in orig_buyer_name_folded)
        )
    )
    crop_is_provider = bool(crop_text_folded and _SOFTWARE_PROVIDER_CUE_RE.search(crop_text_folded))
    crop_text_msts = _extract_mst_digit_tokens(f"{crop.get('seller_name') or ''} {crop.get('seller_evidence') or ''}")
    crop_ev_has_contradictory_mst = bool(
        (buyer_digits and buyer_digits != crop_digits and buyer_digits in crop_text_msts)
        or (crop_digits and any(m != crop_digits for m in crop_text_msts))
    )

    base: Dict[str, Any] = {
        "trigger_reasons": reasons,
        "original_seller_tax_id": orig_mst,
        "crop_seller_tax_id": crop_mst,
        "requires_human_review": True,
    }

    if (
        crop_parse_failed
        or not crop_mst_ok
        or crop_is_buyer_mst
        or crop_has_buyer_cue
        or crop_conflicts_buyer_name
        or crop_is_provider
        or crop_ev_has_contradictory_mst
    ):
        return {
            **base,
            "action": "rejected_crop",
            "final_seller_tax_id": orig_mst,
        }

    if crop_digits == orig_digits:
        return {
            **base,
            "action": "confirmed",
            "final_seller_tax_id": orig_mst,
        }

    orig_mst_ok, _ = validate_vn_mst(orig_mst)
    has_credible_seller_evidence = _has_meaningful_seller_evidence(
        crop.get("seller_name"), crop.get("seller_evidence"), crop_digits, buyer_digits
    )
    decisive_reasons = {
        "MISSING_OR_INVALID_SELLER_MST",
        "SELLER_EQUALS_BUYER_MST",
        "SELLER_SOFTWARE_PROVIDER_CUE",
        "SELLER_EVIDENCE_CONFLICTS_BUYER",
    }
    branch_upgrade = (
        "BRANCH_CUE_WITH_PARENT_ONLY_MST" in reasons
        and len(orig_digits) == 10
        and len(crop_digits) == 13
        and crop_digits.startswith(orig_digits)
    )
    if (not orig_mst_ok) or (
        has_credible_seller_evidence
        and (any(r in decisive_reasons for r in reasons) or branch_upgrade)
    ):
        return {
            **base,
            "action": "accepted",
            "final_seller_tax_id": crop_mst,
        }

    return {
        **base,
        "action": "flagged_conflict",
        "final_seller_tax_id": orig_mst,
        "candidates": [orig_mst, crop_mst],
    }


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_STRICT_MONEY_RE = re.compile(
    r"^\s*(-?)(?:\d+|\d{1,3}(?:[.,]\d{3})+)(?:[.,]\d{1,4})?\s*(?:VNĐ|VND|đ|₫)?\s*$",
    re.IGNORECASE,
)
_DATE_RE = re.compile(r"\b(\d{1,2})[./\-](\d{1,2})[./\-](\d{4})\b")
_MST_DIGITS_RE = re.compile(r"^\d{10}(?:\d{3})?$", re.ASCII)
_MST_MOD11_WEIGHTS = (31, 29, 23, 19, 17, 13, 7, 5, 3)
_DISCOUNT_NEG_RE = re.compile(r"\b(?:khong|chua|no|not|none|without)\b")
_DISCOUNT_CLAUSE_SPLIT_RE = re.compile(r"[\n\r;]+|[.,](?!\d)")
_DISCOUNT_CUE_RE = re.compile(
    r"\b(?:giam(?:\s*tru)?|chiet\s*khau|khuyen\s*mai|ho\s*tro|tru(?:\s*tien)?|ck|discount)\b"
    r"(?:\s+(?:tien|gia|truc\s+tiep|hoa\s+don|thue))?"
    r"[\s:\-–]{0,6}(\d+(?:[.,]\d{3})*(?:[.,]\d{1,2})?)(?!\d|\s*%|[\s.,]\d)"
)


def _discount_evidence_matches(
    evidence: Any,
    discount_amount: float,
    math_tolerance: float = 1000.0,
) -> bool:
    """Verify discount_evidence is a non-negated string whose directly-cued discount amounts match discount_amount."""
    if not isinstance(evidence, str):
        return False
    ev_folded = _fold(evidence)
    if not ev_folded or not math.isfinite(discount_amount) or discount_amount <= 0:
        return False
    if _DISCOUNT_NEG_RE.search(ev_folded):
        return False
    tol = min(float(math_tolerance), max(1.0, float(discount_amount) * 0.01))
    matched_vals: List[float] = []
    for clause in _DISCOUNT_CLAUSE_SPLIT_RE.split(evidence):
        cf = _fold(clause)
        if not cf:
            continue
        for tok in _DISCOUNT_CUE_RE.findall(cf):
            val = _parse_money(tok)
            if val is None or not math.isfinite(val):
                return False
            matched_vals.append(val)
    return bool(matched_vals) and all(abs(v - discount_amount) <= tol for v in matched_vals)


def validate_vn_mst(mst_raw: Any) -> Tuple[bool, Optional[str]]:
    """Validate Vietnamese 10/13-digit ASCII MST structure and Mod-11 check digit.

    Does NOT hard-reject prefixes outside 01-64 (per Circular 90/2026/TT-BTC)
    and NEVER mutates digits to force a checksum pass.
    """
    mst_clean = re.sub(r"[\s\-]", "", str(mst_raw or ""))
    if not mst_clean:
        return False, "MISSING_SELLER_MST"
    if not mst_clean.isascii() or not _MST_DIGITS_RE.match(mst_clean):
        return False, "INVALID_SELLER_MST_FORMAT"
    if len(mst_clean) == 13 and mst_clean[10:] == "000":
        return False, "INVALID_SELLER_MST_FORMAT"
    if mst_clean[:2] == "00" or mst_clean[2:9] == "0000000":
        return False, "INVALID_SELLER_MST_CHECKSUM"
    total = sum(int(d) * w for d, w in zip(mst_clean[:9], _MST_MOD11_WEIGHTS))
    check_digit = 10 - (total % 11)
    if check_digit == 10 or int(mst_clean[9]) != check_digit:
        return False, "INVALID_SELLER_MST_CHECKSUM"
    return True, None


def _select_cuda_dtype(torch_mod: Any) -> Any:
    """Select fp16 on Turing/older GPUs (CC < 8.0, e.g. Tesla T4); use bf16 on Ampere+ (CC >= 8.0) when PyTorch reports bf16 support, else safely fall back to fp16."""
    cap = (0, 0)
    if hasattr(torch_mod.cuda, "get_device_capability"):
        try:
            cap = torch_mod.cuda.get_device_capability(0)
        except Exception:
            cap = (0, 0)
    bf16_ok = (
        cap[0] >= 8
        and hasattr(torch_mod.cuda, "is_bf16_supported")
        and bool(torch_mod.cuda.is_bf16_supported())
    )
    return torch_mod.bfloat16 if bf16_ok else torch_mod.float16


def crop_seller_mst_roi(
    image: Image.Image,
    ocr_tokens: List[Dict[str, Any]],
    *,
    pad_x: int = 120,
    pad_y: int = 45,
) -> Optional[Image.Image]:
    """Crop high-res seller MST region from upper page while clamping away from buyer/bank/provider tokens."""
    if not ocr_tokens or image is None:
        return None
    w, h = image.size
    if w <= 0 or h <= 0:
        return None

    seller_anchor_terms = ("don vi ban", "nguoi ban", "ma so thue", "mst")
    exclude_terms = ("nguoi mua", "don vi mua", "khach hang", "so tai khoan", "stk", "dien thoai", "vnpt", "misa", "viettel", "bkav")

    valid_tokens: List[Tuple[str, List[int]]] = []
    for t in ocr_tokens:
        if not isinstance(t, dict):
            continue
        bb = _valid_bbox(t.get("bbox"))
        txt = _fold(t.get("text"))
        if bb is not None and txt:
            valid_tokens.append((txt, bb))
    if not valid_tokens:
        return None

    excluded_boxes: List[List[int]] = [
        bb
        for txt, bb in valid_tokens
        if any(ex in txt for ex in exclude_terms)
    ]
    excluded_ys: List[int] = [(bb[1] + bb[3]) // 2 for bb in excluded_boxes]

    def _is_near_excluded(bb: List[int]) -> bool:
        cy = (bb[1] + bb[3]) // 2
        return any(abs(cy - ey) <= 35 for ey in excluded_ys)

    seller_boxes = [
        bb
        for txt, bb in valid_tokens
        if bb[1] < 550
        and any(term in txt for term in seller_anchor_terms)
        and not any(ex in txt for ex in exclude_terms)
        and not _is_near_excluded(bb)
    ]
    if not seller_boxes:
        return None

    # Pick the earliest (topmost) seller band and union nearby tokens on the same horizontal band
    top_y = min(b[1] for b in seller_boxes)
    band_boxes = [b for b in seller_boxes if b[1] <= top_y + 120]
    ux1, uy1, ux2, uy2 = _union_bboxes(band_boxes)

    # Convert [0, 1000] normalized bbox to pixel coordinates with padding
    px1 = max(0, int((ux1 / 1000.0) * w) - pad_x)
    py1 = max(0, int((uy1 / 1000.0) * h) - pad_y)
    px2 = min(w, int((ux2 / 1000.0) * w) + pad_x * 2)
    py2 = min(h, int((uy2 / 1000.0) * h) + pad_y)

    # Strictly clamp vertical crop bounds away from excluded buyer/bank/provider token bboxes
    band_y1_px = int((uy1 / 1000.0) * h)
    band_y2_px = int((uy2 / 1000.0) * h)
    for eb in excluded_boxes:
        ey1_px = int((eb[1] / 1000.0) * h)
        ey2_px = int((eb[3] / 1000.0) * h)
        if eb[1] >= uy2 or ey1_px >= band_y2_px:
            py2 = min(py2, ey1_px - 2)
        elif eb[3] <= uy1 or ey2_px <= band_y1_px:
            py1 = max(py1, ey2_px + 2)

    if px2 <= px1 or py2 <= py1:
        return None
    # Fail closed if any excluded buyer/bank/provider token still overlaps the final vertical crop
    for eb in excluded_boxes:
        ey1_px = int((eb[1] / 1000.0) * h)
        ey2_px = int((eb[3] / 1000.0) * h)
        if not (ey2_px < py1 or ey1_px > py2):
            return None
    return image.crop((px1, py1, px2, py2))


def _fold(text: Any) -> str:
    norm = unicodedata.normalize("NFD", str(text or "").lower())
    out = "".join(c for c in norm if unicodedata.category(c) != "Mn").replace("đ", "d")
    return re.sub(r"\s+", " ", out).strip()


def _digits_only(text: Any) -> str:
    return re.sub(r"\D", "", str(text or ""))


def _parse_money(val: Any) -> Optional[float]:
    """Strictly parse finite VND amounts within safe bounds (rejects '1e6', '2x500', '(100)', NaN/Inf)."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        try:
            fval = float(val)
        except (OverflowError, ValueError):
            return None
        if not math.isfinite(fval) or abs(fval) > MAX_SAFE_VND:
            return None
        return fval
    raw = str(val).strip()
    if not raw:
        return None
    m = _STRICT_MONEY_RE.match(raw)
    if not m:
        return None
    s = re.sub(r"\s*(?:VNĐ|VND|đ|₫)\s*$", "", raw, flags=re.IGNORECASE).strip()
    if "," in s and "." in s:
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
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(out) or abs(out) > MAX_SAFE_VND:
        return None
    return out


def _normalize_single_vat_token(tok: str) -> str:
    raw = str(tok or "").strip()
    if not raw:
        return ""
    folded = _fold(raw).replace(" ", "")
    if folded == "kct" or "khongchiuthue" in folded:
        return "KCT"
    cleaned = raw.upper().replace(" ", "")
    m = re.match(r"^(\d{1,2}(?:[.,]\d+)?)%?$", cleaned)
    if not m:
        return "UNKNOWN"
    num_str = m.group(1).replace(",", ".")
    try:
        num = float(num_str)
    except ValueError:
        return "UNKNOWN"
    if not (0.0 <= num <= 100.0):
        return "UNKNOWN"
    if num == 0.0:
        return "0%"
    if num.is_integer():
        return f"{int(num)}%"
    return f"{num_str}%"


def _normalize_vat_rate(val: Any) -> Tuple[str, str]:
    """Return `(normalized_vat_rate, vat_treatment)` handling KCT, 0%, single, and mixed rates."""
    if val is None:
        return "", "UNKNOWN"
    raw = str(val).strip()
    if not raw:
        return "", "UNKNOWN"
    # Handle mixed comma-separated rates BEFORE KCT checks (e.g. "KCT,0%" or "8%,10%")
    if "," in raw and not re.match(r"^\d{1,2},\d+%?$", raw):
        parts = [_normalize_single_vat_token(p) for p in raw.split(",") if p.strip()]
        if not parts or any(p == "UNKNOWN" for p in parts):
            return "UNKNOWN", "UNKNOWN"
        joined = ",".join(parts)
        return joined, "MIXED"
    norm = _normalize_single_vat_token(raw)
    if norm == "KCT":
        return "KCT", "KCT"
    if norm == "0%":
        return "0%", "ZERO_RATE"
    if norm == "UNKNOWN":
        return "UNKNOWN", "UNKNOWN"
    return norm, "TAXABLE"


def _normalize_date(val: Any) -> str:
    """Validate and format real calendar dates as DD/MM/YYYY (rejects 31/02/2025)."""
    m = _DATE_RE.search(str(val or ""))
    if not m:
        return ""
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1990 <= y <= 2035):
        return ""
    try:
        dt = datetime(y, mo, d)
    except ValueError:
        return ""
    return dt.strftime("%d/%m/%Y")


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    text = str(raw_text or "").strip()
    if not text:
        return {}
    fence_match = _FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}
    return {}


def _receipt_date(value: Any) -> Optional[str]:
    """Extract a calendar date independently of the time printed beside it."""
    match = re.search(r"\b(?:\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[-./]\d{1,2}[-./]\d{4})\b", str(value or ""))
    if not match:
        return None
    normalized = normalize_invoice_date(match.group().replace(".", "/"))
    try:
        return datetime.fromisoformat(normalized).date().isoformat()
    except ValueError:
        return None


def _receipt_text(value: Any) -> Optional[str]:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return None if text.lower() in ("", "null", "none", "n/a", "unknown") else text


def _parse_receipt_fields(obj: Dict[str, Any]) -> Dict[str, Any]:
    items = obj.get("line_items")
    return {
        "_parse_ok": bool(obj),
        "seller_name": _receipt_text(obj.get("seller_name")) or _receipt_text(obj.get("vendor_name")),
        "invoice_date": _receipt_date(obj.get("invoice_date")),
        "invoice_number": _receipt_text(obj.get("invoice_number")),
        "receipt_id": _receipt_text(obj.get("receipt_id")),
        "total_amount": _parse_money(obj.get("total_amount")),
        "line_items": [
            {
                "description": _receipt_text(item.get("description") or item.get("name")),
                "quantity": _parse_money(item.get("quantity")),
                "unit_price": _parse_money(item.get("unit_price")),
                "discount": _parse_money(item.get("discount")),
                "total": _parse_money(item.get("total", item.get("total_amount"))),
            }
            for item in items if isinstance(item, dict)
        ] if isinstance(items, list) else [],
    }


def parse_vlm_json_response(raw_text: str, *, prompt_mode: str = "invoice") -> Dict[str, Any]:
    """Parse and normalize a raw VLM JSON string into canonical VNExtract fields."""
    obj = _extract_json_object(raw_text)
    if prompt_mode == "receipt_full":
        return _parse_receipt_fields(obj)
    if prompt_mode != "invoice":
        raise ValueError(f"Unsupported prompt_mode: {prompt_mode!r}")
    if not obj:
        return {"_parse_ok": False, "line_items": []}

    raw_items = obj.get("line_items") if isinstance(obj.get("line_items"), list) else []
    norm_items: List[Dict[str, Any]] = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        it_vr, _it_tr = _normalize_vat_rate(it.get("vat_rate"))
        norm_items.append({
            "description": str(it.get("description") or it.get("name") or "").strip(),
            "unit": str(it.get("unit") or "").strip(),
            "quantity": _parse_money(it.get("quantity")),
            "unit_price": _parse_money(it.get("unit_price")),
            "vat_rate": it_vr,
            "line_tax": _parse_money(it.get("line_tax") if "line_tax" in it else it.get("vat_amount")),
            "total": _parse_money(it.get("total") if "total" in it else it.get("total_amount")),
        })

    seller_mst_raw = str(obj.get("seller_tax_id") or obj.get("vendor_tax_id") or "").strip()
    buyer_mst_raw = str(obj.get("buyer_tax_id") or "").strip()
    vat_rate, vat_treatment = _normalize_vat_rate(obj.get("vat_rate"))
    raw_disc = obj.get("discount_amount")
    if raw_disc is None or str(raw_disc).strip() == "":
        discount_amount: Optional[float] = 0.0
    else:
        parsed_disc = _parse_money(raw_disc)
        discount_amount = parsed_disc if (parsed_disc is not None and math.isfinite(parsed_disc) and parsed_disc >= 0) else None
    raw_disc_ev = obj.get("discount_evidence")
    discount_evidence = raw_disc_ev.strip() if isinstance(raw_disc_ev, str) else ""

    return {
        "_parse_ok": True,
        "invoice_type": str(obj.get("invoice_type") or "").strip().upper(),
        "invoice_symbol": str(obj.get("invoice_symbol") or obj.get("invoice_series") or "").strip(),
        "invoice_number": str(obj.get("invoice_number") or "").strip(),
        "invoice_date": _normalize_date(obj.get("invoice_date")),
        "seller_name": str(obj.get("seller_name") or obj.get("vendor_name") or "").strip(),
        "seller_tax_id": re.sub(r"\s+", "", seller_mst_raw),
        "seller_evidence": str(obj.get("seller_evidence") or "").strip(),
        "buyer_name": str(obj.get("buyer_name") or "").strip(),
        "buyer_tax_id": re.sub(r"\s+", "", buyer_mst_raw),
        "subtotal": _parse_money(obj.get("subtotal") if "subtotal" in obj else obj.get("net_amount")),
        "discount_amount": discount_amount,
        "discount_evidence": discount_evidence,
        "vat_rate": vat_rate,
        "vat_treatment": vat_treatment,
        "vat_amount": _parse_money(obj.get("vat_amount")),
        "total_amount": _parse_money(obj.get("total_amount")),
        "line_items": norm_items,
    }


def _line_items_sum(items: Any) -> Optional[float]:
    """Abstain if even one printed amount is missing or malformed."""
    if not isinstance(items, (list, tuple)) or not items:
        return None
    amounts = []
    for item in items:
        if not isinstance(item, dict):
            return None
        amount = _parse_money(item.get("total", item.get("total_amount")))
        if amount is None:
            return None
        amounts.append(amount)
    return math.fsum(amounts)


def verify_vlm_output(
    parsed: Dict[str, Any],
    *,
    math_tolerance: float = 1000.0,
    is_b2b: bool = True,
) -> Dict[str, Any]:
    """Fail-closed deterministic verification of VLM JSON against MST, VAT treatment, and arithmetic."""
    warnings: List[str] = []
    if not parsed or parsed.get("_parse_ok") is not True:
        return {
            "passed_hard_rules": False,
            "arithmetic_ok": False,
            "arithmetic_status": "PARSE_FAILED",
            "seller_mst_ok": False,
            "warnings": ["VLM_JSON_PARSE_FAILED"],
            "requires_human_review": True,
        }

    # 1. MST structural & Mod-11 validation
    seller_mst_ok, mst_err = validate_vn_mst(parsed.get("seller_tax_id"))
    if not seller_mst_ok and mst_err:
        warnings.append(mst_err)

    # 2. VAT treatment & discount evidence consistency
    vat_treatment = str(parsed.get("vat_treatment") or "UNKNOWN").upper()
    if parsed.get("vat_rate") == "UNKNOWN":
        warnings.append("INVALID_VAT_RATE")
    sub = parsed.get("subtotal")
    vat = parsed.get("vat_amount")
    tot = parsed.get("total_amount")
    if vat_treatment in ("KCT", "ZERO_RATE") and isinstance(vat, (int, float)) and vat > 0:
        warnings.append("VAT_TREATMENT_MISMATCH")

    raw_disc = parsed.get("discount_amount", 0.0)
    raw_disc_ev = parsed.get("discount_evidence")
    disc_ev = raw_disc_ev.strip() if isinstance(raw_disc_ev, str) else ""
    disc = 0.0
    if raw_disc is None or not isinstance(raw_disc, (int, float)) or not math.isfinite(raw_disc) or raw_disc < 0:
        warnings.append("UNVERIFIED_DISCOUNT_CLAIM")
    elif raw_disc > 0:
        if _discount_evidence_matches(disc_ev, float(raw_disc), math_tolerance):
            disc = float(raw_disc)
        else:
            warnings.append("UNVERIFIED_DISCOUNT_CLAIM")

    # 3. Fail-closed, adjustment-aware arithmetic verification
    arithmetic_status = "UNVERIFIED"
    arithmetic_ok = False
    if tot is None or not isinstance(tot, (int, float)) or not math.isfinite(tot) or tot <= 0:
        arithmetic_status = "FAIL"
        warnings.append("MISSING_OR_INVALID_TOTAL")
    elif sub is not None and vat is not None:
        math_ok = (
            isinstance(sub, (int, float))
            and isinstance(vat, (int, float))
            and math.isfinite(sub)
            and math.isfinite(vat)
            and sub >= 0
            and vat >= 0
            and (
                abs((sub + vat) - tot) <= math_tolerance
                or (disc > 0 and disc_ev and abs((sub - disc + vat) - tot) <= math_tolerance)
            )
            and "VAT_TREATMENT_MISMATCH" not in warnings
        )
        if math_ok:
            arithmetic_status = "PASS"
            arithmetic_ok = True
        else:
            arithmetic_status = "FAIL"
            if "VAT_TREATMENT_MISMATCH" not in warnings:
                warnings.append("ARITHMETIC_MISMATCH")
    elif sub is not None and vat is None and vat_treatment in ("KCT", "ZERO_RATE"):
        if isinstance(sub, (int, float)) and math.isfinite(sub) and (
            abs(sub - tot) <= math_tolerance
            or (disc > 0 and disc_ev and abs((sub - disc) - tot) <= math_tolerance)
        ):
            arithmetic_status = "PASS"
            arithmetic_ok = True
        else:
            arithmetic_status = "FAIL"
            warnings.append("ARITHMETIC_MISMATCH")
    else:
        # Missing subtotal or VAT -> CANNOT claim arithmetic pass!
        arithmetic_status = "UNVERIFIED"
        warnings.append("ARITHMETIC_UNVERIFIED")

    # 4. Adjustment-aware line-item sum consistency check
    items = parsed.get("line_items") or []
    if items:
        items_sum = _line_items_sum(items)
        targets = (_parse_money(sub), _parse_money(tot))
        if items_sum is None or not any(
            abs(items_sum - adjustment - target) <= math_tolerance
            for target in targets if target is not None for adjustment in (0, disc)
        ):
            warnings.append("LINE_ITEMS_SUM_MISMATCH")

    blocking_warnings = {
        "INVALID_SELLER_MST_FORMAT",
        "INVALID_SELLER_MST_CHECKSUM",
        "INVALID_VAT_RATE",
        "VAT_TREATMENT_MISMATCH",
        "UNVERIFIED_DISCOUNT_CLAIM",
        "MISSING_OR_INVALID_TOTAL",
        "ARITHMETIC_MISMATCH",
        "ARITHMETIC_UNVERIFIED",
        "LINE_ITEMS_SUM_MISMATCH",
    }
    if is_b2b:
        blocking_warnings.add("MISSING_SELLER_MST")

    passed_hard = arithmetic_ok and not any(w in blocking_warnings for w in warnings)
    return {
        "passed_hard_rules": passed_hard,
        "arithmetic_ok": arithmetic_ok,
        "arithmetic_status": arithmetic_status,
        "seller_mst_ok": seller_mst_ok,
        "warnings": warnings,
        "requires_human_review": True,  # Zero auto-approve invariant
    }


def _valid_bbox(raw_bbox: Any) -> Optional[List[int]]:
    if not isinstance(raw_bbox, (list, tuple)) or len(raw_bbox) != 4:
        return None
    try:
        vals = [int(round(float(x))) for x in raw_bbox]
    except (TypeError, ValueError, OverflowError):
        return None
    x1, y1, x2, y2 = vals
    if not all(math.isfinite(v) for v in vals) or x1 >= x2 or y1 >= y2:
        return None
    return [max(0, min(999, x1)), max(0, min(999, y1)), max(1, min(1000, x2)), max(1, min(1000, y2))]


def _union_bboxes(bboxes: List[List[int]]) -> List[int]:
    xs1 = [b[0] for b in bboxes]
    ys1 = [b[1] for b in bboxes]
    xs2 = [b[2] for b in bboxes]
    ys2 = [b[3] for b in bboxes]
    return [min(xs1), min(ys1), max(xs2), max(ys2)]


def ground_fields_to_ocr_bboxes(
    parsed: Dict[str, Any],
    ocr_tokens: List[Dict[str, Any]],
) -> Dict[str, List[int]]:
    """Ground VLM-extracted fields back to unambiguous OCR token bounding boxes."""
    if not parsed or not ocr_tokens:
        return {}
    valid_tokens: List[Tuple[str, List[int]]] = []
    for t in ocr_tokens:
        if not isinstance(t, dict):
            continue
        txt = str(t.get("text") or "").strip()
        bb = _valid_bbox(t.get("bbox"))
        if txt and bb is not None:
            valid_tokens.append((txt, bb))
    if not valid_tokens:
        return {}

    grounded: Dict[str, List[int]] = {}

    def _find_exact_digits(target: str, min_len: int = 3, abstain_if_ambiguous: bool = True) -> Optional[List[int]]:
        td = _digits_only(target)
        if len(td) < min_len:
            return None
        td_nz = td.lstrip("0") or "0"
        exact_hits = [
            bb for txt, bb in valid_tokens
            if _digits_only(txt) == td or (len(td_nz) >= 4 and _digits_only(txt).lstrip("0") == td_nz)
        ]
        if len(exact_hits) == 1:
            return exact_hits[0]
        if len(exact_hits) > 1:
            return None if abstain_if_ambiguous else exact_hits[0]
        return None

    for key in ("seller_tax_id", "buyer_tax_id"):
        if parsed.get(key):
            box = _find_exact_digits(str(parsed[key]), min_len=10, abstain_if_ambiguous=True)
            if box:
                grounded[key] = box

    if parsed.get("invoice_number"):
        box = _find_exact_digits(str(parsed["invoice_number"]), min_len=2, abstain_if_ambiguous=True)
        if box:
            grounded["invoice_number"] = box

    if isinstance(parsed.get("total_amount"), (int, float)) and parsed["total_amount"] > 0:
        tot_str = str(int(round(parsed["total_amount"])))
        box = _find_exact_digits(tot_str, min_len=3, abstain_if_ambiguous=False)
        if box:
            grounded["total_amount"] = box

    if parsed.get("invoice_date"):
        target_date = str(parsed["invoice_date"]).strip()
        for txt, bb in valid_tokens:
            if _normalize_date(txt) == target_date or ("-" in target_date and _receipt_date(txt) == target_date):
                grounded["invoice_date"] = bb
                break

    if parsed.get("seller_name"):
        seller_words = [w for w in _fold(parsed["seller_name"]).split() if len(w) >= 3]
        if seller_words:
            hits = [bb for txt, bb in valid_tokens if _fold(txt) in seller_words]
            if hits:
                grounded["seller_name"] = _union_bboxes(hits)

    return grounded


class VLMChallengerExtractor(BaseExtractor):
    """Compact Vision-Language Model challenger conforming to `BaseExtractor`."""

    def __init__(
        self,
        model_name: str = "Qwen/Qwen2.5-VL-3B-Instruct",
        device: str = "cuda",
        *,
        generate_fn: Optional[Callable[[Image.Image, str], str]] = None,
        max_new_tokens: int = 1024,
        max_pixels: int = 1024 * 28 * 28,
        min_pixels: int = DEFAULT_MIN_PIXELS,
        revision: Optional[str] = None,
        load_in_4bit: bool = False,
        compact_mode: bool = False,
        device_map: Optional[Any] = None,
        prompt_mode: str = "invoice",
    ):
        super().__init__(model_name=model_name, device=device)
        build_qwen_image_size(max_pixels, min_pixels)
        self._generate_fn = generate_fn
        self.max_new_tokens = max_new_tokens
        self.max_pixels = int(max_pixels)
        self.min_pixels = int(min_pixels)
        self.revision = revision
        self.load_in_4bit = bool(load_in_4bit)
        self.compact_mode = bool(compact_mode)
        if prompt_mode not in ("invoice", "receipt_full") or (compact_mode and prompt_mode != "invoice"):
            raise ValueError("Use either compact_mode=True or prompt_mode='receipt_full' for receipts")
        self.prompt_mode = prompt_mode
        self.device_map = device_map
        self._loaded_in_4bit: bool = False
        self._quant_type: Optional[str] = None
        self._model: Any = None
        self._processor: Any = None
        self._last_run_stats: Dict[str, Any] = {}
        if generate_fn is not None:
            self.is_ready = True

    def set_image_resolution(self, max_pixels: int, min_pixels: Optional[int] = None) -> Dict[str, int]:
        """Transactionally update processor image resolution bounds (`size` dict) without reloading weights."""
        eff_min = self.min_pixels if min_pixels is None else int(min_pixels)
        size_cfg = build_qwen_image_size(max_pixels, eff_min)
        prev_max = self.max_pixels
        prev_min = self.min_pixels
        img_proc = getattr(self._processor, "image_processor", None) if self._processor is not None else None

        if img_proc is not None:
            # Capture ALL pre-mutation values BEFORE mutating any attribute (so partial-write exceptions roll back cleanly).
            pre_size_present = hasattr(img_proc, "size")
            pre_size = getattr(img_proc, "size") if pre_size_present else None
            pre_size_snap = dict(pre_size) if isinstance(pre_size, dict) else pre_size
            pre_attrs: Dict[str, Any] = {}
            for attr in ("max_pixels", "min_pixels"):
                if hasattr(img_proc, attr):
                    pre_attrs[attr] = getattr(img_proc, attr)

            try:
                if pre_size_present:
                    img_proc.size = dict(size_cfg)
                for attr, val in (("max_pixels", size_cfg["longest_edge"]), ("min_pixels", size_cfg["shortest_edge"])):
                    if attr in pre_attrs:
                        try:
                            setattr(img_proc, attr, val)
                        except AttributeError:
                            cur_val = getattr(img_proc, attr)
                            if cur_val != val:
                                raise RuntimeError(
                                    f"Processor attribute '{attr}' is read-only ({cur_val!r} != {val!r}); "
                                    f"resolution switch aborted."
                                )
            except Exception as exc:
                restore_errors: List[str] = []
                if pre_size_present:
                    try:
                        img_proc.size = dict(pre_size_snap) if isinstance(pre_size_snap, dict) else pre_size_snap
                    except Exception as re_exc:
                        restore_errors.append(f"size:{re_exc}")
                for attr, prev_val in pre_attrs.items():
                    try:
                        setattr(img_proc, attr, prev_val)
                    except AttributeError:
                        if getattr(img_proc, attr) != prev_val:
                            restore_errors.append(f"{attr}:readonly_mismatch")
                    except Exception as re_exc:
                        restore_errors.append(f"{attr}:{re_exc}")
                # Verify restored state matches snapshot
                if pre_size_present and getattr(img_proc, "size") != pre_size_snap:
                    restore_errors.append("size:verify_mismatch")
                for attr, prev_val in pre_attrs.items():
                    if getattr(img_proc, attr) != prev_val:
                        restore_errors.append(f"{attr}:verify_mismatch")
                self.max_pixels = prev_max
                self.min_pixels = prev_min
                detail = f" (rollback issues: {restore_errors})" if restore_errors else ""
                raise RuntimeError(f"Failed to update processor resolution to {size_cfg}: {exc}{detail}") from exc

        self.max_pixels = size_cfg["longest_edge"]
        self.min_pixels = size_cfg["shortest_edge"]
        return size_cfg

    def _build_processor_inputs(self, image: Image.Image, prompt: str) -> Any:
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": image},
                    {"type": "text", "text": prompt},
                ],
            }
        ]
        is_qwen_vl = "Qwen2.5-VL" in self.model_name
        extra_kwargs: Dict[str, Any] = {}
        fallback_kwargs: Dict[str, Any] = {}
        if is_qwen_vl:
            size_cfg = build_qwen_image_size(self.max_pixels, self.min_pixels)
            extra_kwargs = {"images_kwargs": {"size": size_cfg, "do_resize": True}}
            fallback_kwargs = {"size": size_cfg}

        def _invoke(kwargs: Dict[str, Any]) -> Any:
            if hasattr(self._processor, "apply_chat_template"):
                text_prompt = self._processor.apply_chat_template(
                    messages, tokenize=False, add_generation_prompt=True
                )
                return self._processor(text=[text_prompt], images=[image], return_tensors="pt", **kwargs)
            return self._processor(images=image, text=prompt, return_tensors="pt", **kwargs)

        if not is_qwen_vl:
            return _invoke({})
        try:
            return _invoke(extra_kwargs)
        except TypeError:
            try:
                return _invoke(fallback_kwargs)
            except TypeError:
                return _invoke({})

    def compute_image_grid_and_tokens(self, image: Image.Image, prompt: str = VN_INVOICE_COMPACT_HEADER_PROMPT) -> Dict[str, Any]:
        """Run inexpensive processor-only preprocessing (zero token generation) to inspect `image_grid_thw`."""
        if self._processor is None:
            raise RuntimeError(f"Processor for '{self.model_name}' is not loaded.")
        inputs = self._build_processor_inputs(image, prompt)
        grid_thw: Optional[List[int]] = None
        visual_tokens: Optional[int] = None
        raw_grid = inputs.get("image_grid_thw") if hasattr(inputs, "get") else None
        if raw_grid is not None and len(raw_grid) > 0:
            grid_vals = [int(x) for x in raw_grid[0].tolist()]
            if len(grid_vals) == 3 and all(v > 0 for v in grid_vals):
                grid_thw = grid_vals
                visual_tokens = int(grid_vals[0] * grid_vals[1] * grid_vals[2] // 4)
        return {
            "max_pixels": self.max_pixels,
            "min_pixels": self.min_pixels,
            "image_grid_thw": grid_thw,
            "visual_tokens": visual_tokens,
        }

    def load(self, weights_path: Optional[str] = None) -> bool:
        """Lazy-load an allowlisted VLM strictly when called on GPU worker."""
        if self._generate_fn is not None:
            self._loaded_in_4bit = False
            self.is_ready = True
            return True

        model_id = weights_path or self.model_name
        if weights_path is None:
            if model_id not in SUPPORTED_VLM_MODELS:
                raise ValueError(f"Unsupported VLM model '{model_id}'. Allowlist: {SUPPORTED_VLM_MODELS}")
        else:
            if weights_path not in SUPPORTED_VLM_MODELS and not (
                os.path.isdir(weights_path) and self.model_name in SUPPORTED_VLM_MODELS
            ):
                raise ValueError(
                    f"Unsupported VLM model or non-existent local weights_path '{weights_path}'. "
                    f"Allowlist: {SUPPORTED_VLM_MODELS}"
                )

        adapter_id = model_id if model_id in SUPPORTED_VLM_MODELS else self.model_name

        import torch
        from transformers import AutoProcessor

        use_cuda = self.device == "cuda" and torch.cuda.is_available()
        torch_dtype = _select_cuda_dtype(torch) if use_cuda else torch.float32

        self._loaded_in_4bit = False
        load_kwargs: Dict[str, Any] = {"torch_dtype": torch_dtype}
        if self.revision:
            load_kwargs["revision"] = self.revision
        if use_cuda:
            load_kwargs["device_map"] = self.device_map if self.device_map is not None else "auto"
            if self.load_in_4bit:
                from transformers import BitsAndBytesConfig

                load_kwargs["quantization_config"] = BitsAndBytesConfig(
                    load_in_4bit=True,
                    bnb_4bit_quant_type="nf4",
                    bnb_4bit_use_double_quant=True,
                    bnb_4bit_compute_dtype=torch_dtype,
                )

        proc_kwargs: Dict[str, Any] = {}
        if self.revision:
            proc_kwargs["revision"] = self.revision
        if "Qwen2.5-VL" in adapter_id:
            from transformers import Qwen2_5_VLForConditionalGeneration

            # Load processor without init-time pixel overrides; resolution is passed explicitly per call.
            self._processor = AutoProcessor.from_pretrained(model_id, **proc_kwargs)
            self.set_image_resolution(self.max_pixels, self.min_pixels)
            self._model = Qwen2_5_VLForConditionalGeneration.from_pretrained(model_id, **load_kwargs)
        elif "PaddleOCR-VL" in adapter_id:
            from transformers import AutoModelForImageTextToText

            self._processor = AutoProcessor.from_pretrained(model_id, **proc_kwargs)
            self._model = AutoModelForImageTextToText.from_pretrained(model_id, **load_kwargs)
        else:
            raise ValueError(f"No verified native adapter for model '{adapter_id}'.")

        actual_4bit = getattr(self._model, "is_loaded_in_4bit", None)
        qcfg = getattr(getattr(self._model, "config", None), "quantization_config", None)
        if isinstance(qcfg, dict):
            quant_type = qcfg.get("bnb_4bit_quant_type")
        else:
            quant_type = getattr(qcfg, "bnb_4bit_quant_type", None)
        self._quant_type = str(quant_type).strip().lower() if quant_type is not None else None
        # Fail-closed: only report NF4 4-bit when runtime affirmatively confirms BOTH 4-bit AND NF4.
        self._loaded_in_4bit = bool(actual_4bit is True and self._quant_type == "nf4")

        self._model.eval()
        self.is_ready = True
        return True

    def _run_model(
        self,
        image: Image.Image,
        prompt: str,
        *,
        max_new_tokens_override: Optional[int] = None,
        max_pixels_override: Optional[int] = None,
    ) -> str:
        prev_max_pixels = self.max_pixels
        prev_min_pixels = self.min_pixels
        switched_res = False
        try:
            if max_pixels_override is not None and int(max_pixels_override) != self.max_pixels:
                self.set_image_resolution(int(max_pixels_override), prev_min_pixels)
                switched_res = True
            max_tok = (
                int(max_new_tokens_override)
                if max_new_tokens_override is not None
                else (min(self.max_new_tokens, 320) if self.compact_mode else self.max_new_tokens)
            )
            if self._generate_fn is not None:
                raw = self._generate_fn(image, prompt)
                self._last_run_stats = {
                    "max_pixels": self.max_pixels,
                    "min_pixels": self.min_pixels,
                    "max_new_tokens": max_tok,
                    "image_grid_thw": None,
                    "visual_tokens": None,
                    "input_tokens": None,
                    "generated_tokens": None,
                }
                return raw
            if not self.is_ready or self._model is None or self._processor is None:
                raise RuntimeError(f"VLMChallengerExtractor '{self.model_name}' is not loaded.")

            import torch

            inputs = self._build_processor_inputs(image, prompt)

            grid_thw: Optional[List[int]] = None
            visual_tokens: Optional[int] = None
            raw_grid = inputs.get("image_grid_thw") if hasattr(inputs, "get") else None
            if raw_grid is not None and len(raw_grid) > 0:
                grid_vals = [int(x) for x in raw_grid[0].tolist()]
                if len(grid_vals) == 3 and all(v > 0 for v in grid_vals):
                    grid_thw = grid_vals
                    visual_tokens = int(grid_vals[0] * grid_vals[1] * grid_vals[2] // 4)

            if self.device == "cuda" and torch.cuda.is_available():
                target_device = getattr(self._model, "device", None)
                if target_device is not None:
                    inputs = {k: v.to(target_device) if hasattr(v, "to") else v for k, v in inputs.items()}

            with torch.inference_mode():
                out_ids = self._model.generate(**inputs, max_new_tokens=max_tok, do_sample=False)
            in_len = int(inputs["input_ids"].shape[1]) if "input_ids" in inputs else 0
            gen_ids = out_ids[:, in_len:] if in_len else out_ids
            gen_len = int(gen_ids.shape[1]) if hasattr(gen_ids, "shape") and len(gen_ids.shape) > 1 else None
            self._last_run_stats = {
                "max_pixels": self.max_pixels,
                "min_pixels": self.min_pixels,
                "max_new_tokens": max_tok,
                "image_grid_thw": grid_thw,
                "visual_tokens": visual_tokens,
                "input_tokens": in_len if in_len else None,
                "generated_tokens": gen_len,
            }
            return self._processor.batch_decode(gen_ids, skip_special_tokens=True)[0]
        finally:
            if switched_res:
                self.set_image_resolution(prev_max_pixels, prev_min_pixels)

    def extract(self, image: Image.Image, ocr_tokens: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Run VLM extraction, fail-closed deterministic verification, and OCR BBox grounding."""
        prompt = VN_INVOICE_COMPACT_HEADER_PROMPT if self.compact_mode else VN_INVOICE_VLM_PROMPT
        if self.prompt_mode == "receipt_full":
            prompt = VN_RECEIPT_FULL_PROMPT
        raw_text = self._run_model(image, prompt)
        parsed = parse_vlm_json_response(raw_text, prompt_mode=self.prompt_mode)
        verification = verify_vlm_output(parsed)
        grounding_bboxes = ground_fields_to_ocr_bboxes(parsed, ocr_tokens)
        return {
            "engine": f"vlm_challenger:{self.model_name}",
            "compact_mode": self.compact_mode,
            "load_in_4bit": self._loaded_in_4bit,
            "fields": parsed,
            "verification": verification,
            "grounding_bboxes": grounding_bboxes,
            "raw_response": raw_text,
            "inference_stats": dict(self._last_run_stats),
            "requires_human_review": True,
        }

    def extract_seller_header_crop(
        self,
        image: Image.Image,
        *,
        max_pixels: int = 768 * 28 * 28,
        max_new_tokens: int = 96,
    ) -> Dict[str, Any]:
        """Run a bounded role-aware seller-header crop pass on the original image."""
        crop_img, crop_meta = crop_seller_header_band(image)
        raw_text = self._run_model(
            crop_img,
            VN_INVOICE_SELLER_HEADER_PROMPT,
            max_new_tokens_override=max_new_tokens,
            max_pixels_override=max_pixels,
        )
        obj = _extract_json_object(raw_text)
        if obj:
            fields: Dict[str, Any] = {
                "_parse_ok": True,
                "seller_name": str(obj.get("seller_name") or "").strip(),
                "seller_tax_id": re.sub(r"\s+", "", str(obj.get("seller_tax_id") or "").strip()),
                "seller_evidence": str(obj.get("seller_evidence") or "").strip(),
            }
        else:
            fields = {
                "_parse_ok": False,
                "seller_name": "",
                "seller_tax_id": "",
                "seller_evidence": "",
            }
        return {
            "crop_meta": crop_meta,
            "fields": fields,
            "raw_response": raw_text,
            "inference_stats": dict(self._last_run_stats),
            "requires_human_review": True,
        }
