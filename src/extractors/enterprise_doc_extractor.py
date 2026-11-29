# -*- coding: utf-8 -*-
"""
EnterpriseDocExtractor - Multi-Document Extraction Engine for VNExtract.
Supports Vietnamese daily enterprise & accounting documents beyond standard invoices:
  1. contract_quote: Hợp đồng kinh tế, Báo giá, Biên bản nghiệm thu
  2. bank_voucher: Ủy nhiệm chi, Giấy báo Nợ/Có, Chứng từ chuyển khoản ngân hàng
  3. warehouse_cash_voucher: Phiếu thu, Phiếu chi, Phiếu nhập/xuất kho (TT 200/133)
  4. tax_payroll: Chứng từ khấu trừ thuế TNCN, Tờ khai thuế, Bảng lương
"""
import re
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple
from ..rules.heuristic_anchor_refiner import HeuristicAnchorRefiner, OCRLine


class BaseExtractor(ABC):
    """Canonical abstract extractor interface required by AGENTS.md."""

    @abstractmethod
    def extract(self, text: str, words: Optional[List[str]] = None, bboxes: Optional[List[List[int]]] = None, filename: str = "") -> Dict[str, Any]:
        pass


DOC_CATEGORY_LABELS = {
    "invoice_gtgt":           "Hóa đơn GTGT",
    "invoice_ban_hang":       "Hóa đơn Bán hàng",
    "invoice_xml_hddt":       "Hóa đơn điện tử XML",
    "contract_quote":         "Hợp đồng / Báo giá",
    "financial_report":       "Báo cáo Tài chính",
    "bank_voucher":           "Ủy nhiệm chi / Ngân hàng",
    "warehouse_cash_voucher": "Phiếu thu chi / Nhập xuất kho",
    "tax_payroll":            "Chứng từ Thuế / Lương",
    "spreadsheet":            "Bảng kê Excel / Sao kê",
    "docx_knowledge":         "Tài liệu nội bộ",
}


class EnterpriseDocExtractor(BaseExtractor):
    """
    Universal extractor for non-invoice Vietnamese enterprise & accounting documents.
    Extracts structured fields + coupled bounding boxes (when word bboxes are supplied).
    """

    CATEGORY_PATTERNS: List[Tuple[str, str]] = [
        ("financial_report", r"(?:BẢNG\s*CÂN\s*ĐỐI\s*KẾ\s*TOÁN|BÁO\s*CÁO\s*KẾT\s*QUẢ\s*HOẠT\s*ĐỘNG\s*KINH\s*DOANH|BÁO\s*CÁO\s*LƯU\s*CHUYỂN\s*TIỀN\s*TỆ|BẢNG\s*CÂN\s*ĐỐI\s*(?:PHÁT\s*SINH\s*)?TÀI\s*KHOẢN|BÁO\s*CÁO\s*TÀI\s*CHÍNH|MẪU\s*SỐ\s*B0[123]-DN)"),
        ("bank_voucher", r"(?:ỦY\s*NHIỆM\s*CHI|LỆNH\s*CHI|GIẤY\s*BÁO\s*(?:NỢ|CÓ)|CHỨNG\s*TỪ\s*GIAO\s*DỊCH\s*NGÂN\s*HÀNG|PAYMENT\s*ORDER)"),
        ("warehouse_cash_voucher", r"(?:PHIẾU\s*THU|PHIẾU\s*CHI|PHIẾU\s*NHẬP\s*KHO|PHIẾU\s*XUẤT\s*KHO)"),
        ("tax_payroll", r"(?:CHỨNG\s*TỪ\s*KHẤU\s*TRỪ\s*THUẾ|TỜ\s*KHAI\s*THUẾ|BẢNG\s*(?:THANH\s*TOÁN\s*)?(?:TIỀN\s*)?LƯƠNG)"),
        ("contract_quote", r"(?:HỢP\s*ĐỒNG\s*(?:KINH\s*TẾ|DỊCH\s*VỤ|MUA\s*BÁN|NGUYÊN\s*TẮC|LAO\s*ĐỘNG)?|BẢNG\s*BÁO\s*GIÁ|BÁO\s*GIÁ|BIÊN\s*BẢN\s*NGHIỆM\s*THU|THANH\s*LÝ\s*HỢP\s*ĐỒNG)"),
    ]

    @classmethod
    def detect_category(cls, text: str, filename: str = "") -> Optional[str]:
        """Identifies non-invoice enterprise document category from text/filename."""
        sample = f"{filename}\n{(text or '')[:2500]}"
        # If clearly a statutory VAT/Sales invoice, keep on invoice branch
        if re.search(r"(?:HÓA\s*ĐƠN\s*GIÁ\s*TRỊ\s*GIA\s*TĂNG|HÓA\s*ĐƠN\s*BÁN\s*HÀNG|KÝ\s*HIỆU\s*[:.]\s*[12][CK]\d{2})", sample, re.IGNORECASE):
            return None
        for cat, pat in cls.CATEGORY_PATTERNS:
            if re.search(pat, sample, re.IGNORECASE):
                return cat
        return None

    @staticmethod
    def _parse_money(raw: str) -> float:
        return HeuristicAnchorRefiner._parse_vn_money(raw) or 0.0

    @classmethod
    def _find_line_value(
        cls,
        lines: List[OCRLine],
        pattern: str,
        default: str = ""
    ) -> Tuple[str, Optional[List[int]]]:
        rx = re.compile(pattern, re.IGNORECASE)
        for line in lines:
            m = rx.search(line.text)
            if m:
                val = (m.group(1) if m.lastindex else m.group(0)).strip(" :-.")
                return val, line.bbox
        return default, None

    @classmethod
    def _find_date(cls, lines: List[OCRLine]) -> Tuple[str, Optional[List[int]]]:
        pat_vn = re.compile(r"Ngày\s*(\d{1,2})\s*tháng\s*(\d{1,2})\s*năm\s*(\d{4})", re.IGNORECASE)
        pat_slash = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")
        for line in lines:
            m = pat_vn.search(line.text)
            if m:
                d, mo, y = m.groups()
                return f"{int(d):02d}/{int(mo):02d}/{y}", line.bbox
            m2 = pat_slash.search(line.text)
            if m2:
                d, mo, y = m2.groups()
                if 1 <= int(d) <= 31 and 1 <= int(mo) <= 12:
                    return f"{int(d):02d}/{int(mo):02d}/{y}", line.bbox
        return "", None

    def extract(
        self,
        text: str,
        words: Optional[List[str]] = None,
        bboxes: Optional[List[List[int]]] = None,
        filename: str = "",
        category: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Extracts structured fields & metadata for any supported enterprise document."""
        clean_text = str(text or "").replace("~", " ").strip()
        if not category:
            category = self.detect_category(clean_text, filename) or "contract_quote"

        if words and bboxes and len(words) == len(bboxes):
            lines = HeuristicAnchorRefiner.assemble_lines(words, bboxes)
        else:
            # Synthesize lines from plain text
            lines = []
            for idx, raw_line in enumerate(clean_text.splitlines()):
                s = raw_line.strip()
                if not s:
                    continue
                ol = OCRLine(float(idx * 20))
                ol.add_token({"text": s, "bbox": [50, idx * 20, 950, idx * 20 + 14], "conf": 0.95, "y_mid": float(idx * 20 + 7)})
                lines.append(ol)

        if category == "financial_report":
            return self._extract_financial_report(lines, clean_text, filename)
        if category == "contract_quote":
            return self._extract_contract(lines, clean_text, filename)
        if category == "bank_voucher":
            return self._extract_bank_voucher(lines, clean_text, filename)
        if category == "warehouse_cash_voucher":
            return self._extract_warehouse_cash(lines, clean_text, filename)
        if category == "tax_payroll":
            return self._extract_tax_payroll(lines, clean_text, filename)
        return self._extract_contract(lines, clean_text, filename)

    def _extract_contract(self, lines: List[OCRLine], full_text: str, filename: str) -> Dict[str, Any]:
        doc_no, doc_no_bbox = self._find_line_value(
            lines, r"(?:Số\s*(?:HĐ|Hợp\s*đồng|Báo\s*giá|Biên\s*bản)|Số)\s*[:.]?\s*([A-Z0-9\-/_.]{2,30})"
        )
        doc_date, doc_date_bbox = self._find_date(lines)

        party_a, party_a_bbox = self._find_line_value(
            lines, r"(?:BÊN\s*A|Bên\s*mua|Bên\s*thuê|Khách\s*hàng)\s*[:.]\s*(.+)$"
        )
        party_b, party_b_bbox = self._find_line_value(
            lines, r"(?:BÊN\s*B|Bên\s*bán|Nhà\s*cung\s*cấp|Đơn\s*vị\s*thực\s*hiện)\s*[:.]\s*(.+)$"
        )
        mst_vals = re.findall(r"(?:MST|Mã\s*số\s*thuế)\s*[:.]?\s*(\d{10}(?:-\d{3})?|\d{13})", full_text, re.IGNORECASE)
        party_a_mst = mst_vals[0].replace("-", "") if len(mst_vals) >= 1 else ""
        party_b_mst = mst_vals[1].replace("-", "") if len(mst_vals) >= 2 else ""

        amt_str, amt_bbox = self._find_line_value(
            lines, r"(?:Tổng\s*giá\s*trị(?:\s*hợp\s*đồng)?|Giá\s*trị\s*thanh\s*toán|Tổng\s*cộng)\s*[:.]?\s*([\d.,]{4,})"
        )
        total_amt = self._parse_money(amt_str)

        payment_terms, _ = self._find_line_value(
            lines, r"(?:Phương\s*thức\s*thanh\s*toán|Điều\s*khoản\s*thanh\s*toán|Thanh\s*toán)\s*[:.]\s*(.+)$"
        )

        vendor = party_b or party_a or "Đối tác Hợp đồng / Báo giá"
        vendor_mst = party_b_mst or party_a_mst
        buyer = party_a if party_b else ""

        raw_meta = {
            "doc_category": "contract_quote",
            "doc_category_label": DOC_CATEGORY_LABELS["contract_quote"],
            "party_a": party_a,
            "party_b": party_b,
            "payment_terms": payment_terms,
            "entities_bbox": {
                "vendor_name": party_b_bbox or party_a_bbox,
                "invoice_number": doc_no_bbox,
                "invoice_date": doc_date_bbox,
                "total_amount": amt_bbox,
                "items": [],
            },
        }
        return {
            "invoice_type": "HOP_DONG_BAO_GIA",
            "invoice_number": doc_no or f"HD-{filename[:10]}",
            "invoice_date": doc_date,
            "vendor_name": vendor,
            "vendor_tax_id": vendor_mst,
            "buyer_name": buyer,
            "buyer_tax_id": party_a_mst if party_b else "",
            "net_amount": total_amt,
            "vat_amount": 0.0,
            "total_amount": total_amt,
            "entities_bbox": raw_meta["entities_bbox"],
            "raw_json": raw_meta,
            "line_items": [],
        }

    def _extract_bank_voucher(self, lines: List[OCRLine], full_text: str, filename: str) -> Dict[str, Any]:
        doc_no, doc_no_bbox = self._find_line_value(
            lines, r"(?:Số\s*(?:UNC|Chứng\s*từ|Bút\s*toán|Tham\s*chiếu)|Trace|Ref)\s*[:.]?\s*([A-Z0-9\-/_.]{3,30})"
        )
        doc_date, doc_date_bbox = self._find_date(lines)
        bank_name, bank_bbox = self._find_line_value(
            lines, r"(?:Ngân\s*hàng|Tại\s*NH|Bank)\s*[:.]?\s*(.+)$"
        )
        payee, payee_bbox = self._find_line_value(
            lines, r"(?:Đơn\s*vị\s*(?:thụ\s*hưởng|nhận\s*tiền)|Người\s*nhận|Beneficiary)\s*[:.]\s*(.+)$"
        )
        payer, payer_bbox = self._find_line_value(
            lines, r"(?:Đơn\s*vị\s*trả\s*tiền|Người\s*chuyển|Tài\s*khoản\s*trích\s*nợ)\s*[:.]\s*(.+)$"
        )
        acc_vals = re.findall(r"(?:Số\s*tài\s*khoản|STK|Account)\s*[:.]?\s*(\d{6,20})", full_text, re.IGNORECASE)
        amt_str, amt_bbox = self._find_line_value(
            lines, r"(?:Số\s*tiền(?:\s*bằng\s*số)?|Số\s*tiền\s*giao\s*dịch|Amount)\s*[:.]?\s*([\d.,]{4,})"
        )
        total_amt = self._parse_money(amt_str)
        memo, _ = self._find_line_value(lines, r"(?:Nội\s*dung(?:\s*thanh\s*toán)?|Diễn\s*giải)\s*[:.]\s*(.+)$")

        raw_meta = {
            "doc_category": "bank_voucher",
            "doc_category_label": DOC_CATEGORY_LABELS["bank_voucher"],
            "bank_name": bank_name,
            "payer": payer,
            "payee": payee,
            "accounts": acc_vals,
            "memo": memo,
            "entities_bbox": {
                "vendor_name": payee_bbox or bank_bbox,
                "invoice_number": doc_no_bbox,
                "invoice_date": doc_date_bbox,
                "total_amount": amt_bbox,
                "items": [],
            },
        }
        return {
            "invoice_type": "UY_NHIEM_CHI",
            "invoice_number": doc_no or f"UNC-{filename[:8]}",
            "invoice_date": doc_date,
            "vendor_name": payee or bank_name or "Giao dịch Ngân hàng",
            "vendor_tax_id": "",
            "buyer_name": payer,
            "buyer_tax_id": "",
            "net_amount": total_amt,
            "vat_amount": 0.0,
            "total_amount": total_amt,
            "entities_bbox": raw_meta["entities_bbox"],
            "raw_json": raw_meta,
            "line_items": [{
                "line_no": 1,
                "name": memo or f"Chuyển khoản qua {bank_name or 'Ngân hàng'}",
                "description": memo or f"Chuyển khoản qua {bank_name or 'Ngân hàng'}",
                "unit": "GD",
                "quantity": 1.0,
                "unit_price": total_amt,
                "total_amount": total_amt,
            }] if total_amt > 0 else [],
        }

    def _extract_warehouse_cash(self, lines: List[OCRLine], full_text: str, filename: str) -> Dict[str, Any]:
        is_warehouse = bool(re.search(r"(?:PHIẾU\s*NHẬP\s*KHO|PHIẾU\s*XUẤT\s*KHO)", full_text, re.IGNORECASE))
        doc_no, doc_no_bbox = self._find_line_value(lines, r"(?:Số\s*phiếu|Số)\s*[:.]?\s*([A-Z0-9\-/_.]{1,20})")
        doc_date, doc_date_bbox = self._find_date(lines)
        partner, partner_bbox = self._find_line_value(
            lines, r"(?:Họ\s*(?:và\s*)?tên\s*người\s*(?:nộp|nhận|giao)|Đơn\s*vị)\s*[:.]\s*(.+)$"
        )
        reason, _ = self._find_line_value(lines, r"(?:Lý\s*do(?:\s*(?:thu|chi|nhập|xuất))?|Diễn\s*giải)\s*[:.]\s*(.+)$")
        amt_str, amt_bbox = self._find_line_value(
            lines, r"(?:Số\s*tiền|Tổng\s*cộng|Cộng)\s*[:.]?\s*([\d.,]{4,})"
        )
        total_amt = self._parse_money(amt_str)
        tk_no, _ = self._find_line_value(lines, r"Nợ\s*(?:TK)?\s*[:.]?\s*(\d{3,6})")
        tk_co, _ = self._find_line_value(lines, r"Có\s*(?:TK)?\s*[:.]?\s*(\d{3,6})")

        raw_meta = {
            "doc_category": "warehouse_cash_voucher",
            "doc_category_label": DOC_CATEGORY_LABELS["warehouse_cash_voucher"],
            "sub_type": "KHO" if is_warehouse else "THU_CHI",
            "reason": reason,
            "tk_no": tk_no,
            "tk_co": tk_co,
            "entities_bbox": {
                "vendor_name": partner_bbox,
                "invoice_number": doc_no_bbox,
                "invoice_date": doc_date_bbox,
                "total_amount": amt_bbox,
                "items": [],
            },
        }
        return {
            "invoice_type": "PHIEU_KHO" if is_warehouse else "PHIEU_THU_CHI",
            "invoice_number": doc_no or f"PKT-{filename[:8]}",
            "invoice_date": doc_date,
            "vendor_name": partner or "Chứng từ Nội bộ TT200/133",
            "vendor_tax_id": "",
            "buyer_name": "",
            "buyer_tax_id": "",
            "net_amount": total_amt,
            "vat_amount": 0.0,
            "total_amount": total_amt,
            "entities_bbox": raw_meta["entities_bbox"],
            "raw_json": raw_meta,
            "line_items": [{
                "line_no": 1,
                "name": reason or ("Phiếu nhập/xuất kho" if is_warehouse else "Phiếu thu/chi tiền"),
                "description": reason or ("Phiếu nhập/xuất kho" if is_warehouse else "Phiếu thu/chi tiền"),
                "unit": "Phiếu",
                "quantity": 1.0,
                "unit_price": total_amt,
                "total_amount": total_amt,
            }] if total_amt > 0 else [],
        }

    def _extract_tax_payroll(self, lines: List[OCRLine], full_text: str, filename: str) -> Dict[str, Any]:
        org_name, org_bbox = self._find_line_value(
            lines, r"(?:Tên\s*tổ\s*chức\s*trả\s*thu\s*nhập|Đơn\s*vị|Công\s*ty)\s*[:.]\s*(.+)$"
        )
        mst_vals = re.findall(r"(?:MST|Mã\s*số\s*thuế)\s*[:.]?\s*(\d{10}(?:-\d{3})?|\d{13})", full_text, re.IGNORECASE)
        taxpayer, _ = self._find_line_value(lines, r"(?:Họ\s*và\s*tên|Cá\s*nhân|Người\s*nộp\s*thuế)\s*[:.]\s*(.+)$")
        period, date_bbox = self._find_line_value(lines, r"(?:Kỳ\s*(?:tính\s*thuế|kê\s*khai|lương)|Tháng)\s*[:.]?\s*([0-9/\-]{4,15})")
        income_str, _ = self._find_line_value(
            lines, r"(?:Tổng\s*thu\s*nhập\s*chịu\s*thuế|Tổng\s*lương|Tổng\s*thu\s*nhập)\s*[:.]?\s*([\d.,]{4,})"
        )
        tax_str, tax_bbox = self._find_line_value(
            lines, r"(?:Số\s*thuế\s*(?:TNCN\s*)?(?:đã\s*khấu\s*trừ|phải\s*nộp)|Thuế\s*TNCN)\s*[:.]?\s*([\d.,]{3,})"
        )
        income_amt = self._parse_money(income_str)
        tax_amt = self._parse_money(tax_str)

        raw_meta = {
            "doc_category": "tax_payroll",
            "doc_category_label": DOC_CATEGORY_LABELS["tax_payroll"],
            "tax_period": period,
            "taxpayer": taxpayer,
            "taxable_income": income_amt,
            "tax_withheld": tax_amt,
            "entities_bbox": {
                "vendor_name": org_bbox,
                "invoice_date": date_bbox,
                "total_amount": tax_bbox,
                "items": [],
            },
        }
        return {
            "invoice_type": "THUE_TNCN_LUONG",
            "invoice_number": f"TNCN-{period or filename[:8]}",
            "invoice_date": period,
            "vendor_name": org_name or "Tổ chức Chi trả Thu nhập",
            "vendor_tax_id": mst_vals[0].replace("-", "") if mst_vals else "",
            "buyer_name": taxpayer,
            "buyer_tax_id": mst_vals[1].replace("-", "") if len(mst_vals) > 1 else "",
            "net_amount": income_amt,
            "vat_amount": tax_amt,
            "total_amount": income_amt or tax_amt,
            "entities_bbox": raw_meta["entities_bbox"],
            "raw_json": raw_meta,
            "line_items": [],
        }

    def _extract_financial_report(self, lines: List[OCRLine], full_text: str, filename: str) -> Dict[str, Any]:
        """Extracts key metadata & headline figures from Vietnamese Financial Statements (B01/B02/B03-DN)."""
        company, comp_bbox = self._find_line_value(
            lines, r"(?:Đơn\s*vị\s*báo\s*cáo|Tên\s*doanh\s*nghiệp|Đơn\s*vị|Công\s*ty)\s*[:.]\s*(.+)$"
        )
        mst_vals = re.findall(r"(?:MST|Mã\s*số\s*thuế)\s*[:.]?\s*(\d{10}(?:-\d{3})?|\d{13})", full_text, re.IGNORECASE)
        period, period_bbox = self._find_line_value(
            lines, r"(?:Kỳ\s*báo\s*cáo|Năm\s*tài\s*chính|Cho\s*năm\s*tài\s*chính\s*kết\s*thúc\s*ngày|Tại\s*ngày)\s*[:.]?\s*([0-9/\-a-zA-ZÀ-ỹ\s]{4,35})$"
        )
        if not period:
            period, period_bbox = self._find_date(lines)

        report_kind = "Báo cáo Tài chính"
        upper_text = full_text.upper()
        if "CÂN ĐỐI KẾ TOÁN" in upper_text or "B01-DN" in upper_text:
            report_kind = "Bảng cân đối kế toán (B01-DN)"
        elif "KẾT QUẢ HOẠT ĐỘNG KINH DOANH" in upper_text or "B02-DN" in upper_text:
            report_kind = "Báo cáo Kết quả HĐKD (B02-DN)"
        elif "LƯU CHUYỂN TIỀN TỆ" in upper_text or "B03-DN" in upper_text:
            report_kind = "Báo cáo Lưu chuyển tiền tệ (B03-DN)"
        elif "CÂN ĐỐI" in upper_text and "TÀI KHOẢN" in upper_text:
            report_kind = "Bảng cân đối phát sinh tài khoản"

        total_assets_str, assets_bbox = self._find_line_value(
            lines, r"(?:TỔNG\s*CỘNG\s*TÀI\s*SẢN|TỔNG\s*TÀI\s*SẢN)\s*[:.\-\s]*([\d.,]{4,})"
        )
        revenue_str, rev_bbox = self._find_line_value(
            lines, r"(?:Doanh\s*thu\s*thuần(?:\s*về\s*bán\s*hàng)?|Tổng\s*doanh\s*thu)\s*[:.\-\s]*([\d.,]{4,})"
        )
        net_profit_str, prof_bbox = self._find_line_value(
            lines, r"(?:Lợi\s*nhuận\s*sau\s*thuế(?:\s*TNDN)?|Lợi\s*nhuận\s*kế\s*toán\s*trước\s*thuế)\s*[:.\-\s]*([\d.,]{4,})"
        )

        total_assets = self._parse_money(total_assets_str)
        revenue = self._parse_money(revenue_str)
        net_profit = self._parse_money(net_profit_str)
        headline_amt = total_assets or revenue or net_profit

        key_items = []
        for idx, (label, val) in enumerate([
            ("Tổng cộng tài sản", total_assets),
            ("Doanh thu thuần", revenue),
            ("Lợi nhuận sau thuế", net_profit),
        ], start=1):
            if val > 0:
                key_items.append({
                    "line_no": len(key_items) + 1,
                    "name": label,
                    "description": label,
                    "unit": "VNĐ",
                    "quantity": 1.0,
                    "unit_price": val,
                    "total_amount": val,
                })

        raw_meta = {
            "doc_category": "financial_report",
            "doc_category_label": DOC_CATEGORY_LABELS["financial_report"],
            "report_kind": report_kind,
            "reporting_period": period,
            "total_assets": total_assets,
            "revenue": revenue,
            "net_profit": net_profit,
            "entities_bbox": {
                "vendor_name": comp_bbox,
                "invoice_date": period_bbox,
                "total_amount": assets_bbox or rev_bbox or prof_bbox,
                "items": [],
            },
        }
        return {
            "invoice_type": "BAO_CAO_TAI_CHINH",
            "invoice_number": f"BCTC-{period[:10] if period else filename[:8]}",
            "invoice_date": period,
            "vendor_name": company or report_kind,
            "vendor_tax_id": mst_vals[0].replace("-", "") if mst_vals else "",
            "buyer_name": "",
            "buyer_tax_id": "",
            "net_amount": revenue or total_assets,
            "vat_amount": 0.0,
            "total_amount": headline_amt,
            "entities_bbox": raw_meta["entities_bbox"],
            "raw_json": raw_meta,
            "line_items": key_items,
        }
