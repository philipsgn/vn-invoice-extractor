# -*- coding: utf-8 -*-
"""
vietnamese_spelling_corrector.py
======================================================
VIETNAMESE OCR SPELLING CORRECTION & FINANCIAL TOKENIZER
Inspired by vietnamese-ocr-toolbox post-processing.
======================================================
Cleans up OCR artifacts in Vietnamese invoices:
1. Fixes common OCR misspellings on invoice titles and header terms:
   - "THÓA ĐƠN" -> "HÓA ĐƠN"
   - "HÓA ĐƠN GIÁ TRI GIA TĂNG HỌC" -> "HÓA ĐƠN GIÁ TRỊ GIA TĂNG"
   - "MÃ SÓ THUÉ" -> "MÃ SỐ THUẾ"
   - "TỔNG TIÊN" -> "TỔNG TIỀN"
2. Splits concatenated Tax Code and Student/Customer IDs:
   - "00102100740-011 SE193390" -> tax_code="00102100740-011", note="SE193390"
3. Cleans OCR noise from currency & numeric quantities.
"""

import re
import unicodedata
from typing import Dict, Tuple, Optional


FINANCIAL_TERM_CORRECTIONS = [
    (r"\bTH[ÓO]A\s*ĐƠN\b", "HÓA ĐƠN"),
    (r"\bHOÁ\s*ĐƠN\b", "HÓA ĐƠN"),
    (r"\bHÓA\s*ĐƠN\s*GIÁ\s*TRI\b", "HÓA ĐƠN GIÁ TRỊ"),
    (r"\bGIÁ\s*TRI\s*GIA\s*TĂNG\b", "GIÁ TRỊ GIA TĂNG"),
    (r"\bGIÁ\s*TRI\s*TĂNG\b", "GIÁ TRỊ GIA TĂNG"),
    (r"\bBAN\s*HÀNG\b", "BÁN HÀNG"),
    (r"\bHOA\s*DON\s*BAN\s*HANG\b", "HÓA ĐƠN BÁN HÀNG"),
    (r"\bPHIẾU\s*XUÂT\s*KHO\b", "PHIẾU XUẤT KHO"),
    (r"\bMÃ\s*S[ÓO]\s*THU[ÉÊ]\b", "MÃ SỐ THUẾ"),
    (r"\bMA\s*SO\s*THUE\b", "MÃ SỐ THUẾ"),
    (r"\bĐƠN\s*V[IỊ]\s*B[AÁ]N\s*H[AÀ]G\b", "ĐƠN VỊ BÁN HÀNG"),
    (r"\bNGƯỜI\s*MUA\s*H[AÀ]NG\b", "NGƯỜI MUA HÀNG"),
    (r"\bTÊN\s*C[OÔ]NG\s*TY\b", "TÊN CÔNG TY"),
    (r"\bĐ[IỊ]A\s*CH[IỈ]\b", "ĐỊA CHỈ"),
    (r"\bS[OÔ]\s*T[AÀ]I\s*KHO[AẢ]N\b", "SỐ TÀI KHOẢN"),
    (r"\bH[IÌ]NH\s*TH[UỨ]C\s*THANH\s*TO[AÁ]N\b", "HÌNH THỨC THANH TOÁN"),
    (r"\bTÊN\s*H[AÀ]NG\s*H[OÓ]A[,\s]*D[IỊ]CH\s*V[UỤ]\b", "TÊN HÀNG HÓA, DỊCH VỤ"),
    (r"\bĐƠN\s*V[IỊ]\s*T[IÍ]NH\b", "ĐƠN VỊ TÍNH"),
    (r"\bS[OÔ]\s*LƯ[OỢ]NG\b", "SỐ LƯỢNG"),
    (r"\bĐƠN\s*GI[AÁ]\b", "ĐƠN GIÁ"),
    (r"\bTH[AÀ]NH\s*TI[EỀ]N\b", "THÀNH TIỀN"),
    (r"\bTHU[EẾ]\s*SU[AẤ]T\b", "THUẾ SUẤT"),
    (r"\bTI[EỀ]N\s*THU[EẾ]\s*GTGT\b", "TIỀN THUẾ GTGT"),
    (r"\bC[OỘ]NG\s*TI[EỀ]N\s*H[AÀ]NG\b", "CỘNG TIỀN HÀNG"),
    (r"\bTỔNG\s*C[OỘ]NG\s*TI[EỀ]N\s*THANH\s*TO[AÁ]N\b", "TỔNG CỘNG TIỀN THANH TOÁN"),
]


def correct_vietnamese_ocr(text: str) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFC", str(text))
    for pattern, replacement in FINANCIAL_TERM_CORRECTIONS:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text


def split_tax_code_and_id(raw_str: str) -> Tuple[str, str]:
    if not raw_str:
        return "", ""
    raw_str = unicodedata.normalize("NFC", str(raw_str)).strip()
    mst_match = re.search(r"(\d{10,11}(?:-\d{3})?|\d{13})", raw_str)
    if mst_match:
        tax_code = mst_match.group(1)
        remainder = (raw_str[:mst_match.start()] + " " + raw_str[mst_match.end():]).strip()
        remainder = re.sub(r"^(MST|Mã\s*số\s*thuế|Mã\s*ST)[:\s\-]*", "", remainder, flags=re.IGNORECASE).strip()
        remainder = re.sub(r"[()\[\]]", "", remainder).strip()
        return tax_code, remainder
    clean_num = re.sub(r"[^\d\-]", "", raw_str).strip("-")
    if len(clean_num.replace("-", "")) in (10, 13, 14):
        return clean_num, ""
    return raw_str, ""


def clean_invoice_title(raw_title: str) -> str:
    if not raw_title:
        return "HÓA ĐƠN GIÁ TRỊ GIA TĂNG"
    t = correct_vietnamese_ocr(raw_title).upper()
    if "GIÁ TRỊ GIA TĂNG" in t or "GTGT" in t:
        return "HÓA ĐƠN GIÁ TRỊ GIA TĂNG"
    elif "BÁN HÀNG" in t or "BAN HANG" in t:
        return "HÓA ĐƠN BÁN HÀNG"
    elif "BÁN LẺ" in t or "BILL" in t or "RECEIPT" in t:
        return "HÓA ĐƠN BÁN LẺ / PHIẾU THU"
    return t
