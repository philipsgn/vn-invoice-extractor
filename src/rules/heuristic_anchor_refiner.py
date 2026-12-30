# -*- coding: utf-8 -*-
"""
Heuristic Anchor Refiner - Nationwide Dynamic Structural Zoning & Anchor Engine.
Handles ALL Vietnamese invoice layouts (MISA, Viettel, VNPT, BKAV, FPT, POS,
Bilingual, Multi-line, Anchorless Headers) without hardcoded Y-pixel limits:
1. Dynamic Structural Zoning: detects Y_table_top (table header) and Y_table_bottom
   (summary/footer start) per page.
2. Header Zone (y < Y_table_top): extracts Seller, Buyer, Tax IDs, Date, Invoice Number,
   and Serial Symbol with strict address/noise exclusion.
3. Footer Zone (y >= Y_table_bottom): extracts Subtotal, VAT Rate, VAT Amount, Grand Total.
4. Single-Source-of-Truth: every entity returns a coupled (value, bbox) pair.
"""
import re
from typing import Any, Dict, List, Optional, Tuple

TITLE_NOISE_PATTERNS = [
    r"HÓA\s*ĐƠN\s*BÁN\s*HÀNG",
    r"HÓA\s*ĐƠN\s*GIÁ\s*TRỊ\s*GIA\s*TĂNG",
    r"HÓA\s*ĐƠN\s*GTGT",
    r"HÓA\s*ĐƠN\s*ĐIỆN\s*TỬ",
    r"BẢN\s*THỂ\s*HIỆN",
    r"SALES\s*INVOICE",
    r"SALESINVOICE",
    r"VAT\s*INVOICE",
    r"ELECTRONIC\s*INVOICE",
    r"UNIT\s*PRICE",
    r"PHIẾU\s*XUẤT\s*KHO",
    r"PHIẾU\s*THANH\s*TOÁN",
    r"^TỔNG\s*CỘNG",
    r"^MẪU\s*SỐ",
    r"^KÝ\s*HIỆU",
]

ADDRESS_LINE_INDICATORS = re.compile(
    r"(?:Địa\s*chỉ|Address|Tầng\s*(?:\d+|trệt|hầm|lửng|thượng|[A-Z]\b)|Tòa\s*nhà|Phường|Quận|Huyện|Tỉnh|Xã|Thị\s*trấn|Đường|Phố|Ngõ|Tổ\s*\d+)\b",
    re.IGNORECASE,
)

BANK_LINE_INDICATORS = re.compile(
    r"(?:Số\s*tài\s*khoản|Account\s*No|STK|Ngân\s*hàng|Bank)\b",
    re.IGNORECASE,
)

PROVIDER_FOOTER_INDICATORS = re.compile(
    r"(?:đơn\s*vị\s*cung\s*cấp\s*giải\s*pháp|cung\s*cấp\s*giải\s*pháp\s*hóa\s*đơn|"
    r"giải\s*pháp\s*hóa\s*đơn\s*điện\s*tử|tích\s*hợp\s*công\s*nghệ|"
    r"hóa\s*đơn\s*điện\s*tử\s*được\s*tra\s*cứu\s*tại|"
    r"phát\s*hành\s*bởi\s*(?:vnpt|misa|viettel|bkav|softdreams|vnisc)|"
    r"vnpt[\s\-]*invoice|meinvoice|s[\s\-]*invoice|ehoadon|easyinvoice)",
    re.IGNORECASE,
)

COMPANY_INDICATORS = [
    "CÔNG TY", "TNHH", "CỔ PHẦN", "CP", "DOANH NGHIỆP", "DNTN",
    "TẬP ĐOÀN", "CHI NHÁNH", "VĂN PHÒNG", "HTX", "HỢP TÁC XÃ",
    "HỘ KINH DOANH", "SIÊU THỊ", "CỬA HÀNG",
    "ENTERPRISE", "CORPORATION", "LOGISTICS", "TELECOM", "CO., LTD", "JSC"
]

TABLE_HEADER_KEYWORDS = [
    r"\bSTT\b",
    r"Tên\s*hàng(?:\s*hóa)?",
    r"Diễn\s*giải",
    r"\bĐVT\b",
    r"Đơn\s*vị\s*tính",
    r"Số\s*lượng",
    r"\bSL\b",
    r"Đơn\s*giá",
    r"Thành\s*tiền",
    r"\bDescription\b",
    r"\bUnit\s*price\b",
    r"\bQuantity\b",
    r"\bAmount\b",
]

FOOTER_START_PATTERN = re.compile(
    r"(?:Cộng\s*tiền\s*hàng|Tổng\s*tiền\s*hàng|Cộng\s*tiền(?:\s*thanh\s*toán)?|"
    r"Thuế\s*suất\s*GTGT|Tiền\s*thuế\s*GTGT|Tổng\s*cộng(?:\s*tiền\s*thanh\s*toán)?|"
    r"Tổng\s*thanh\s*toán|Total\s*amount|VAT\s*rate|VAT\s*Amount|Total\s*payment|Grand\s*Total)",
    re.IGNORECASE,
)


class OCRLine:
    """Represents a spatially assembled line of OCR tokens."""
    def __init__(self, y_center: float):
        self.y_center: float = y_center
        self.tokens: List[Dict[str, Any]] = []

    def add_token(self, token: Dict[str, Any]):
        self.tokens.append(token)
        self.y_center = sum((t["bbox"][1] + t["bbox"][3]) / 2.0 for t in self.tokens) / len(self.tokens)

    @property
    def sorted_tokens(self) -> List[Dict[str, Any]]:
        return sorted(self.tokens, key=lambda t: t["bbox"][0])

    @property
    def text(self) -> str:
        return " ".join(t["text"] for t in self.sorted_tokens).strip()

    @property
    def bbox(self) -> List[int]:
        if not self.tokens:
            return [0, 0, 0, 0]
        x1 = min(t["bbox"][0] for t in self.tokens)
        y1 = min(t["bbox"][1] for t in self.tokens)
        x2 = max(t["bbox"][2] for t in self.tokens)
        y2 = max(t["bbox"][3] for t in self.tokens)
        return [x1, y1, x2, y2]


class HeuristicAnchorRefiner:
    """
    Deterministic rule engine operating on normalized [0..1000] OCR tokens & bboxes.
    Uses Dynamic Structural Zoning (Y_table_top, Y_table_bottom) for nationwide generalization.
    """

    @classmethod
    def assemble_lines(
        cls,
        tokens: List[str],
        bboxes: List[List[int]],
        confs: Optional[List[float]] = None,
        y_tolerance: Optional[float] = None
    ) -> List[OCRLine]:
        """Groups word tokens into horizontal text lines with adaptive Y tolerance."""
        if not tokens or not bboxes:
            return []

        if confs is None or len(confs) != len(tokens):
            confs = [1.0] * len(tokens)

        token_objs = []
        heights = []
        for t, b, c in zip(tokens, bboxes, confs):
            if not t or not b or len(b) < 4:
                continue
            clean_t = str(t).replace("~", " ").strip()
            if not clean_t:
                continue
            y_mid = (b[1] + b[3]) / 2.0
            h = max(4.0, float(b[3] - b[1]))
            heights.append(h)
            token_objs.append({
                "text": clean_t,
                "bbox": [int(b[0]), int(b[1]), int(b[2]), int(b[3])],
                "conf": float(c),
                "y_mid": y_mid,
            })

        if not token_objs:
            return []

        if y_tolerance is None:
            heights_sorted = sorted(heights)
            median_h = heights_sorted[len(heights_sorted) // 2]
            y_tolerance = max(8.0, min(18.0, median_h * 0.75))

        token_objs.sort(key=lambda x: (x["bbox"][1], x["bbox"][0]))

        lines: List[OCRLine] = []
        for t in token_objs:
            best_line = None
            min_dist = float("inf")
            for line in lines:
                dist = abs(line.y_center - t["y_mid"])
                if dist <= y_tolerance and dist < min_dist:
                    min_dist = dist
                    best_line = line

            if best_line is not None:
                best_line.add_token(t)
            else:
                new_line = OCRLine(t["y_mid"])
                new_line.add_token(t)
                lines.append(new_line)

        lines.sort(key=lambda l: l.y_center)
        return lines

    @classmethod
    def detect_structural_zones(cls, lines: List[OCRLine]) -> Tuple[float, float]:
        """
        Dynamically locates Y_table_top (table column header) and Y_table_bottom (summary start).
        Returns (y_table_top, y_table_bottom) in [0..1000] scale.
        """
        y_table_top = 1000.0
        y_table_bottom = 1000.0

        for line in lines:
            text = line.text
            hits = sum(1 for pat in TABLE_HEADER_KEYWORDS if re.search(pat, text, re.IGNORECASE))
            if hits >= 2 and line.y_center >= 40:
                y_table_top = float(line.bbox[1])
                break

        search_start = y_table_top if y_table_top < 950.0 else 400.0
        for line in lines:
            if line.y_center <= search_start:
                continue
            # Tax/gross column labels are not the financial footer. Multi-line
            # headers can contain "Tiền thuế" and "Tổng cộng" on their first row.
            header_hits = sum(1 for pat in TABLE_HEADER_KEYWORDS if re.search(pat, line.text, re.IGNORECASE))
            if header_hits >= 2:
                continue
            if FOOTER_START_PATTERN.search(line.text):
                y_table_bottom = float(line.bbox[1])
                break

        # If no explicit table header found (e.g. POS receipt), place header boundary before footer
        if y_table_top >= 950.0:
            y_table_top = min(450.0, y_table_bottom)

        return y_table_top, y_table_bottom

    @classmethod
    def refine_all(
        cls,
        tokens: List[str],
        bboxes: List[List[int]],
        confs: Optional[List[float]] = None
    ) -> Dict[str, Any]:
        """Runs comprehensive dynamic-zone anchoring over all OCR tokens."""
        lines = cls.assemble_lines(tokens, bboxes, confs)
        y_table_top, y_table_bottom = cls.detect_structural_zones(lines)

        res: Dict[str, Any] = {
            "y_table_top": y_table_top,
            "y_table_bottom": y_table_bottom,
            "seller_name": None, "seller_name_bbox": None,
            "seller_tax_id": None, "seller_tax_id_bbox": None,
            "buyer_name": None, "buyer_name_bbox": None,
            "buyer_tax_id": None, "buyer_tax_id_bbox": None,
            "invoice_number": None, "invoice_number_bbox": None,
            "invoice_symbol": None, "invoice_symbol_bbox": None,
            "invoice_date": None, "invoice_date_bbox": None,
            "subtotal": None, "subtotal_bbox": None,
            "vat_rate": None, "vat_rate_bbox": None,
            "invoice_type": None, "invoice_type_bbox": None,
            "payment_method": None, "payment_method_bbox": None,
            "vat_amount": None, "vat_amount_bbox": None,
            "total_amount": None, "total_amount_bbox": None,
        }

        header_lines = [l for l in lines if l.y_center < y_table_top]
        for line in header_lines:
            if re.search(r"HÓA\s*ĐƠN\s*(?:GIÁ\s*TR[ỊI]\s*GIA\s*TĂNG|GTGT)|VAT\s*INVOICE", line.text, re.IGNORECASE):
                res["invoice_type"] = "HOA_DON_GTGT"
                res["invoice_type_bbox"] = line.bbox
            payment = re.search(r"(?:Hình\s*thức\s*thanh\s*toán|Phương\s*thức\s*thanh\s*toán|Payment\s*method)\s*[:.]\s*(.+)$", line.text, re.IGNORECASE)
            if payment:
                res["payment_method"] = payment.group(1).strip()
                res["payment_method_bbox"] = line.bbox
        footer_lines = [l for l in lines if l.y_center >= y_table_bottom - 4.0]
        # Fallback if y_table_bottom wasn't found (e.g. POS receipt)
        if not footer_lines:
            footer_lines = [l for l in lines if l.y_center >= max(450.0, y_table_top)]

        # 1. Seller & Buyer Companies in Header Zone
        seller_entry, buyer_entry = cls._extract_companies(header_lines, y_table_top)
        if seller_entry:
            res["seller_name"] = seller_entry["name"]
            res["seller_name_bbox"] = seller_entry["bbox"]
        if buyer_entry:
            res["buyer_name"] = buyer_entry["name"]
            res["buyer_name_bbox"] = buyer_entry["bbox"]

        # Only an observed buyer block establishes a seller/buyer boundary.
        buyer_y = float(buyer_entry["bbox"][1]) if buyer_entry else y_table_top

        # 2. Tax Codes in Header Zone
        seller_tax, buyer_tax = cls._extract_tax_codes_spatially(header_lines, buyer_y)
        if seller_tax:
            res["seller_tax_id"] = seller_tax["code"]
            res["seller_tax_id_bbox"] = seller_tax["bbox"]
        if buyer_tax:
            res["buyer_tax_id"] = buyer_tax["code"]
            res["buyer_tax_id_bbox"] = buyer_tax["bbox"]

        # 3. Invoice Date, Number & Symbol in Header Zone
        date_entry = cls._extract_invoice_date(header_lines)
        if date_entry:
            res["invoice_date"] = date_entry["date"]
            res["invoice_date_bbox"] = date_entry["bbox"]

        num_entry = cls._extract_invoice_number(header_lines)
        if num_entry:
            res["invoice_number"] = num_entry["number"]
            res["invoice_number_raw"] = num_entry.get("raw_number", num_entry["number"])
            res["invoice_number_bbox"] = num_entry["bbox"]

        sym_entry = cls._extract_invoice_symbol(header_lines)
        if sym_entry:
            res["invoice_symbol"] = sym_entry["symbol"]
            res["invoice_symbol_bbox"] = sym_entry["bbox"]

        # 4. Footer Financial Summary in Footer Zone
        footer_data = cls._extract_footer_summary(footer_lines)
        res.update(footer_data)

        return res

    @classmethod
    def _extract_tax_codes_spatially(
        cls,
        header_lines: List[OCRLine],
        buyer_y: float
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Finds seller and buyer tax codes inside the Header Zone separated by buyer_y."""
        seller_mst = None
        buyer_mst = None
        mst_clean_pat = re.compile(r"(\d{13}|\d{10}(?:-\d{3})?)")

        def _assign_mst(is_seller: bool, entry: Dict[str, Any]) -> None:
            nonlocal seller_mst, buyer_mst
            cur = seller_mst if is_seller else buyer_mst
            code = entry["code"]
            if cur is None:
                if is_seller:
                    seller_mst = entry
                else:
                    buyer_mst = entry
            elif len(cur["code"]) == 10 and len(code) == 13 and code.startswith(cur["code"]):
                # Upgrade parent 10-digit MST to 13-digit branch MST matching the same prefix
                if is_seller:
                    seller_mst = entry
                else:
                    buyer_mst = entry

        for line in header_lines:
            text = line.text.replace("~", " ")
            if BANK_LINE_INDICATORS.search(text) or PROVIDER_FOOTER_INDICATORS.search(text):
                continue
            is_mst_line = bool(re.search(r"\bMST\b|Mã\s*số\s*thuế|Tax\s*code|Mã\s*số", text, re.IGNORECASE))

            m = mst_clean_pat.search(text.replace("-", ""))
            if not m and is_mst_line:
                digits = re.sub(r"\D", "", text)
                if len(digits) >= 10:
                    code = digits[-13:] if len(digits) >= 13 else digits[:10]
                    m_inner13 = re.search(r"(0\d{12})", digits)
                    if m_inner13:
                        code = m_inner13.group(1)
                    bbox = line.bbox
                    for t in line.sorted_tokens:
                        t_d = re.sub(r"\D", "", t["text"])
                        if any(c in t_d for c in code[:5]) or len(t_d) >= 8:
                            bbox = t["bbox"]
                            break
                    entry = {"code": code, "bbox": bbox}
                    _assign_mst(line.y_center < buyer_y, entry)
                continue

            if m:
                code = m.group(1).replace("-", "")
                bbox = line.bbox
                for t in line.sorted_tokens:
                    t_digits = re.sub(r"\D", "", t["text"])
                    if code in t_digits or (len(code) == 13 and code[:8] in t_digits):
                        bbox = t["bbox"]
                        break
                entry = {"code": code, "bbox": bbox}
                _assign_mst(line.y_center < buyer_y, entry)

        return seller_mst, buyer_mst

    @classmethod
    def _extract_companies(
        cls,
        header_lines: List[OCRLine],
        y_table_top: float
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Detects Seller Name and Buyer Name in Header Zone (including anchorless headers)."""
        seller_entry = None
        buyer_entry = None

        seller_anchors = re.compile(
            r"^(?:Đơn\s*v[ịi]\s*bán(?:\s*hàng)?|Người\s*bán|Seller|Issuer|Tên\s*đơn\s*v[ịi]\s*bán|Bên\s*bán)(?:\s*\([^\)]*\))?\s*[:.]?\s*",
            re.IGNORECASE
        )
        buyer_anchors = re.compile(
            r"^(?:Họ\s*tên\s*người\s*mua(?:\s*hàng)?|Người\s*mua(?:\s*hàng)?|Tên\s*người\s*mua|Tên\s*đơn\s*v[ịi](?:\s*mua(?:\s*hàng)?)?|Company\s*name|Buyer|Đơn\s*v[ịi]\s*mua(?:\s*hàng)?|Khách\s*hàng|Bên\s*mua)(?:\s*\([^\)]*\))?\s*[:.]?\s*",
            re.IGNORECASE
        )

        for i, line in enumerate(header_lines):
            text = line.text.replace("~", " ").strip()
            if not text:
                continue

            # 1. Explicit Seller Anchor
            if not seller_entry and seller_anchors.search(text):
                cleaned = cls._clean_company_name(seller_anchors.sub("", text).strip())
                if len(cleaned) >= 4:
                    comp_tokens = [t for t in line.sorted_tokens if t["text"].upper() in cleaned.upper() or t["bbox"][0] > line.bbox[0] + 100]
                    bbox = [
                        min(t["bbox"][0] for t in comp_tokens) if comp_tokens else line.bbox[0],
                        line.bbox[1],
                        max(t["bbox"][2] for t in comp_tokens) if comp_tokens else line.bbox[2],
                        line.bbox[3]
                    ]
                    seller_entry = {"name": cleaned, "bbox": bbox}
                elif i + 1 < len(header_lines):
                    next_text = cls._clean_company_name(header_lines[i + 1].text)
                    if len(next_text) >= 4 and not buyer_anchors.search(next_text) and not re.search(r"^MST|^Mã\s*số", next_text, re.IGNORECASE):
                        seller_entry = {"name": next_text, "bbox": header_lines[i + 1].bbox}

            # 2. Explicit Buyer Anchor
            if not buyer_entry and buyer_anchors.search(text):
                cleaned = cls._clean_company_name(buyer_anchors.sub("", text).strip())
                if i + 1 < len(header_lines):
                    next_text = header_lines[i + 1].text.strip()
                    if (
                        len(next_text) <= 25
                        and not re.search(r"^MST|^Mã\s*số|^Địa|^Thanh|^Hình\s*thức|^Số\s*tài|^Ghi\s*chú", next_text, re.IGNORECASE)
                        and not buyer_anchors.search(next_text)
                    ):
                        cleaned = f"{cleaned} {next_text}".strip()
                        comp_tokens = [t for t in line.sorted_tokens if t["text"].upper() in cleaned.upper() or t["bbox"][0] > line.bbox[0] + 80]
                        all_comp = comp_tokens + header_lines[i + 1].sorted_tokens
                        bbox = [
                            min(t["bbox"][0] for t in all_comp) if all_comp else line.bbox[0],
                            line.bbox[1],
                            max(t["bbox"][2] for t in all_comp) if all_comp else line.bbox[2],
                            header_lines[i + 1].bbox[3]
                        ]
                        buyer_entry = {"name": cleaned, "bbox": bbox}
                if not buyer_entry and len(cleaned) >= 3:
                    comp_tokens = [t for t in line.sorted_tokens if t["text"].upper() in cleaned.upper() or t["bbox"][0] > line.bbox[0] + 80]
                    bbox = [
                        min(t["bbox"][0] for t in comp_tokens) if comp_tokens else line.bbox[0],
                        line.bbox[1],
                        max(t["bbox"][2] for t in comp_tokens) if comp_tokens else line.bbox[2],
                        line.bbox[3]
                    ]
                    buyer_entry = {"name": cleaned, "bbox": bbox}

        # 3. Anchorless Top-Banner Fallback (Viettel S-Invoice, POS, Modern Templates)
        if not seller_entry:
            buyer_cutoff = float(buyer_entry["bbox"][1]) if buyer_entry else y_table_top
            for line in header_lines:
                if line.y_center >= buyer_cutoff:
                    break
                text = line.text.strip()
                if re.match(r"^(?:Địa\s*chỉ|Address|Tòa\s*nhà|Lầu|Tầng\s*\d+)\b", text, re.IGNORECASE) or BANK_LINE_INDICATORS.search(text):
                    continue
                starts_with_legal = bool(re.match(
                    r"^(?:CÔNG\s*TY|TỔNG\s*CÔNG\s*TY|CHI\s*NHÁNH|HỘ\s*KINH\s*DOANH|DNTN|DOANH\s*NGHIỆP|TẬP\s*ĐOÀN|HTX|HỢP\s*TÁC\s*XÃ)\b",
                    text, re.IGNORECASE,
                ))
                is_company = any(ind in text.upper() for ind in COMPANY_INDICATORS)
                if ADDRESS_LINE_INDICATORS.search(text) and not starts_with_legal:
                    continue
                if is_company and not cls._is_title_noise(text):
                    cleaned = cls._clean_company_name(seller_anchors.sub("", text).strip())
                    if len(cleaned) >= 4:
                        seller_entry = {"name": cleaned, "bbox": line.bbox}
                        break

        return seller_entry, buyer_entry

    @classmethod
    def _clean_company_name(cls, name: str) -> str:
        s = name.strip()
        prefixes = [
            r"^(?:Đơn\s*v[ịi]\s*bán(?:\s*hàng)?|Người\s*bán|Seller|Issuer|Tên\s*đơn\s*v[ịi]\s*bán|Bên\s*bán)(?:\s*\([^\)]*\))?\s*[:.]?\s*",
            r"^(?:Họ\s*tên\s*người\s*mua(?:\s*hàng)?|Người\s*mua(?:\s*hàng)?|Nguoi\s*mua|Tên\s*người\s*mua|Tên\s*đơn\s*v[ịi](?:\s*mua(?:\s*hàng)?)?|Company\s*name|Buyer|Đơn\s*v[ịi]\s*mua(?:\s*hàng)?|Khách\s*hàng|Bên\s*mua)(?:\s*\([^\)]*\))?\s*[:.]?\s*",
            r"^\(?Seller\)?\s*[:.]?\s*",
            r"^\(?Issuer\)?\s*[:.]?\s*",
            r"^\(?Buyer\)?\s*[:.]?\s*",
        ]
        for pref in prefixes:
            s = re.sub(pref, "", s, flags=re.IGNORECASE)
        for pat in TITLE_NOISE_PATTERNS:
            s = re.sub(pat, "", s, flags=re.IGNORECASE)
        s = re.sub(r"^[\s\-:.,~]+|[\s\-:.,~]+$", "", s)
        return re.sub(r"\s+", " ", s).strip()

    @staticmethod
    def _is_title_noise(text: str) -> bool:
        norm = str(text or "").replace("~", " ").strip()
        if not norm:
            return True
        for pat in TITLE_NOISE_PATTERNS:
            if re.search(pat, norm, re.IGNORECASE):
                return True
        return False

    @staticmethod
    def _extract_invoice_date(header_lines: List[OCRLine]) -> Optional[Dict[str, Any]]:
        """Detects invoice date in monolingual, bilingual, slash, or ISO format."""
        pattern_vn = re.compile(
            r"Ngày(?:\s*\([^\)]*\))?\s*(\d{1,2})\s*tháng(?:\s*\([^\)]*\))?\s*(\d{1,2})\s*năm(?:\s*\([^\)]*\))?\s*(\d{4})",
            re.IGNORECASE
        )
        pattern_slash = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")
        pattern_iso = re.compile(r"\b(\d{4})[/-](\d{1,2})[/-](\d{1,2})\b")

        for line in header_lines:
            text = line.text
            m_vn = pattern_vn.search(text)
            if m_vn:
                day, month, year = m_vn.groups()
                return {"date": f"{int(day):02d}/{int(month):02d}/{year}", "bbox": line.bbox}

            m_slash = pattern_slash.search(text)
            if m_slash:
                day, month, year = m_slash.groups()
                if 1 <= int(day) <= 31 and 1 <= int(month) <= 12:
                    return {"date": f"{int(day):02d}/{int(month):02d}/{year}", "bbox": line.bbox}

            m_iso = pattern_iso.search(text)
            if m_iso:
                year, month, day = m_iso.groups()
                if 1 <= int(day) <= 31 and 1 <= int(month) <= 12:
                    return {"date": f"{int(day):02d}/{int(month):02d}/{year}", "bbox": line.bbox}
        return None

    @staticmethod
    def _extract_invoice_number(header_lines: List[OCRLine]) -> Optional[Dict[str, Any]]:
        """Detects invoice number inside Header Zone, strictly excluding address & bank lines."""
        num_anchor = re.compile(
            r"(?:Số\s*hóa\s*[đd]ơn|Số\s*HĐ|Số\s*\(\s*No\.?\s*\)|Invoice\s*No\.?|Số\s*\/|Số\s*:)\s*[:.]?\s*(\d{1,10})\b",
            re.IGNORECASE
        )
        bare_num_anchor = re.compile(r"\bSố\s*[:.]?\s*(\d{4,10})\b", re.IGNORECASE)

        for line in header_lines:
            text = line.text
            if ADDRESS_LINE_INDICATORS.search(text) or BANK_LINE_INDICATORS.search(text):
                continue

            # A shared line can contain "Mẫu số: 1 ... Số: 0000101".
            # Ignore the form label, rather than treating it as the invoice ID.
            searchable = re.sub(r"\bMẫu\s+số\s*[:.]?\s*\d+", "", text, flags=re.IGNORECASE)
            m = num_anchor.search(searchable) or bare_num_anchor.search(searchable)
            if m:
                # Keep the historical canonical matching value, alongside the
                # printed identifier used for source-preserving output.
                inv_num = m.group(1).lstrip("0") or m.group(1)
                bbox = line.bbox
                for t in line.sorted_tokens:
                    if m.group(1) in t["text"]:
                        bbox = t["bbox"]
                        break
                return {"number": inv_num, "raw_number": m.group(1), "bbox": bbox}

        # Fallback: standalone 6-8 digit number in top-right header quadrant
        for line in header_lines:
            if line.bbox[0] > 600 and not ADDRESS_LINE_INDICATORS.search(line.text) and not BANK_LINE_INDICATORS.search(line.text):
                m = re.search(r"\b(\d{6,8})\b", line.text)
                if m:
                    return {"number": m.group(1), "bbox": line.bbox}
        return None

    @staticmethod
    def _extract_invoice_symbol(header_lines: List[OCRLine]) -> Optional[Dict[str, Any]]:
        """Extracts Serial / Ký hiệu (e.g., 1C24TAA, 1B26YUA, 1K17KC)."""
        sym_anchor = re.compile(
            r"(?:Ký\s*hiệu|Serial)(?:\s*\([^\)]*\))?\s*[:.]?\s*([A-Z0-9]{4,10})\b",
            re.IGNORECASE
        )
        for line in header_lines:
            m = sym_anchor.search(line.text)
            if m:
                return {"symbol": m.group(1).upper(), "bbox": line.bbox}
        return None

    @staticmethod
    def _parse_vn_money(raw: str) -> Optional[float]:
        """Parses Vietnamese formatted currency strings ('4.757.778', '1,250,000') safely."""
        if not raw:
            return None
        s = re.sub(r"[^\d.,]", "", raw.strip())
        if not s:
            return None
        # Vietnamese format uses dots as thousands separator (e.g., 4.757.778)
        if re.match(r"^\d{1,3}(?:\.\d{3})+$", s):
            s = s.replace(".", "")
        elif re.match(r"^\d{1,3}(?:,\d{3})+$", s):
            s = s.replace(",", "")
        else:
            s = s.replace(".", "").replace(",", "")
        try:
            val = float(s)
            return val if val >= 0 else None
        except ValueError:
            return None

    @classmethod
    def _extract_line_money_values(cls, text: str) -> List[float]:
        """Extract all monetary values on a summary line, stripping percentage tokens first."""
        cleaned = re.sub(r"\(\s*\d+(?:[.,]\d+)?\s*%\s*\)", " ", text or "")
        cleaned = re.sub(r"\b\d+(?:[.,]\d+)?\s*%", " ", cleaned)
        vals: List[float] = []
        for raw in re.findall(r"(?<![\d%])(\d[\d.,]{2,})(?!\s*%)", cleaned):
            v = cls._parse_vn_money(raw)
            if v is not None and v >= 0:
                vals.append(v)
        return vals

    @classmethod
    def _extract_footer_summary(cls, footer_lines: List[OCRLine]) -> Dict[str, Any]:
        """Extracts Subtotal, VAT Rate, VAT Amount, and Grand Total from the Footer Zone."""
        out: Dict[str, Any] = {
            "subtotal": None, "subtotal_bbox": None,
            "vat_rate": None, "vat_rate_bbox": None,
            "vat_amount": None, "vat_amount_bbox": None,
            "total_amount": None, "total_amount_bbox": None,
        }

        sub_pat = re.compile(
            r"(?:Cộng\s*tiền\s*hàng|Tổng\s*tiền\s*hàng|Sub\s*total|Total\s*amount)(?:\s*\([^\)]*\))?\s*[:.]?\s*([\d.,]{3,})\b",
            re.IGNORECASE
        )
        vat_rate_pat = re.compile(
            r"(?:Thuế\s*suất\s*GTGT|Thuế\s*GTGT|VAT\s*rate|VAT)(?:\s*\([^\)]*\))?(?:\s*[:.])?\s*(?:\(\s*)?(\d{1,2}\s*%|KCT)(?!\w)",
            re.IGNORECASE
        )
        vat_amt_pat = re.compile(
            r"(?:(?:Tiền\s*)?thuế\s*GTGT|VAT\s*Amount|VAT\s*\(\s*\d{1,2}\s*%\s*\))(?:\s*\([^\)]*\))?\s*[:.]?\s*([\d.,]{3,})\b(?!\s*%)",
            re.IGNORECASE
        )
        total_pat = re.compile(
            r"(?:Tổng\s*cộng(?:\s*tiền\s*thanh\s*toán)?|Tổng\s*tiền\s*thanh\s*toán|Tổng\s*thanh\s*toán|Grand\s*Total|Total\s*payment)(?:\s*\([^\)]*\))?\s*[:.]?\s*([\d.,]{3,})\b",
            re.IGNORECASE
        )

        for line in footer_lines:
            text = line.text

            if out["subtotal"] is None:
                m_sub = sub_pat.search(text)
                if m_sub:
                    val = cls._parse_vn_money(m_sub.group(1))
                    if val is not None:
                        out["subtotal"] = val
                        out["subtotal_bbox"] = line.bbox

            if out["vat_rate"] is None:
                m_vr = vat_rate_pat.search(text)
                if m_vr:
                    out["vat_rate"] = m_vr.group(1).replace(" ", "").upper()
                    out["vat_rate_bbox"] = line.bbox

            if out["vat_amount"] is None:
                # Strip percentage expressions before matching monetary VAT amount so "Thuế GTGT: 10.00%" never captures 10
                text_no_pct = re.sub(r"\(\s*\d+(?:[.,]\d+)?\s*%\s*\)", " ", text)
                text_no_pct = re.sub(r"\b\d+(?:[.,]\d+)?\s*%", " ", text_no_pct)
                m_va = vat_amt_pat.search(text_no_pct)
                if m_va:
                    val = cls._parse_vn_money(m_va.group(1))
                    if val is not None:
                        out["vat_amount"] = val
                        out["vat_amount_bbox"] = line.bbox

            m_tot = total_pat.search(text)
            if m_tot:
                line_vals = cls._extract_line_money_values(text[m_tot.start():])
                if len(line_vals) >= 3:
                    a_val, b_val, c_val = line_vals[-3], line_vals[-2], line_vals[-1]
                    if a_val > 0 and b_val >= 0 and c_val >= a_val and abs((a_val + b_val) - c_val) <= max(1000.0, 0.01 * c_val):
                        if out["subtotal"] is None or (out["total_amount"] is not None and abs(out["total_amount"] - a_val) <= 1.0):
                            out["subtotal"] = a_val
                            out["subtotal_bbox"] = line.bbox
                        if out["vat_amount"] is None:
                            out["vat_amount"] = b_val
                            out["vat_amount_bbox"] = line.bbox
                        out["total_amount"] = c_val
                        out["total_amount_bbox"] = line.bbox
                        continue
                if len(line_vals) == 2 and line_vals[1] >= line_vals[0] > 0:
                    out["total_amount"] = line_vals[1]
                    out["total_amount_bbox"] = line.bbox
                    continue
                val = cls._parse_vn_money(m_tot.group(1))
                if val is not None and val > 0:
                    out["total_amount"] = val
                    out["total_amount_bbox"] = line.bbox

        # Post-loop arithmetic guard: if VAT > 0 and total_amount equals subtotal (pre-tax) or is missing,
        # prefer the arithmetically consistent grand total (subtotal + vat_amount).
        sub_v = out["subtotal"]
        vat_v = out["vat_amount"]
        tot_v = out["total_amount"]
        if sub_v is not None and vat_v is not None and vat_v > 0:
            if tot_v is None or abs(tot_v - sub_v) <= 1.0:
                out["total_amount"] = round(sub_v + vat_v, 2)

        return out
