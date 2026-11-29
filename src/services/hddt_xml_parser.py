# -*- coding: utf-8 -*-
"""
Task A2.2: Hóa Đơn Điện Tử XML Parser
=======================================
Parse file XML hóa đơn điện tử (HĐĐT) theo chuẩn:
  - Thông tư 78/2021/TT-BTC (hiệu lực từ 01/07/2022)
  - Thông tư 32/2011/TT-BTC (cũ, vẫn gặp trong thực tế)

Hỗ trợ các nhà cung cấp HĐĐT phổ biến:
  - MISA eInvoice
  - VNPT eInvoice
  - Viettel eHoadon
  - FPT eInvoice
  - Bkav eHoadon

Business value:
  - Hóa đơn điện tử XML chứa dữ liệu cấu trúc hoàn hảo → accuracy 100%
  - Không cần OCR → không có lỗi nhận dạng ký tự
  - Có thể xác thực chữ ký số (PKI) để đảm bảo tính toàn vẹn
  - Bắt buộc kể từ 01/07/2022 theo quy định Bộ Tài chính

Usage:
    parser = HDDTXMLParser()
    invoice = parser.parse_file("invoice.xml")
    invoice = parser.parse_bytes(xml_bytes)
    print(invoice.seller_mst)
    print(invoice.total_amount)
    json_output = invoice.to_invoice_json()  # Compatible với pipeline JSON
"""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree as ET

logger = logging.getLogger("invoice_api.hddt_xml_parser")


# ──────────────────────────────────────────────────────────────────────────────
# Data Classes
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class HDDTLineItem:
    """Một dòng hàng hóa / dịch vụ trên HĐDT."""
    stt: Optional[str] = None
    name: str = ""
    unit: Optional[str] = None
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    discount_rate: Optional[float] = None
    discount_amount: Optional[float] = None
    total_before_tax: Optional[float] = None
    vat_rate: Optional[float] = None
    vat_amount: Optional[float] = None
    total: Optional[float] = None

    def to_dict(self) -> dict:
        return {
            "stt": self.stt,
            "name": self.name,
            "unit": self.unit,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
            "total_before_tax": self.total_before_tax,
            "vat_rate": self.vat_rate,
            "vat_amount": self.vat_amount,
            "total": self.total,
        }


@dataclass
class HDDTInvoice:
    """Đầy đủ thông tin hóa đơn điện tử đã parse."""
    # Loại hóa đơn
    invoice_type: str = "GTGT"              # GTGT / BAN_HANG / XUAT_KHAI_KHAU
    invoice_form: Optional[str] = None      # Ký hiệu mẫu số (1C22TAA, ...)
    invoice_serial: Optional[str] = None    # Ký hiệu (AA/22E, ...)
    invoice_number: Optional[str] = None    # Số hóa đơn
    invoice_date: Optional[str] = None      # Ngày lập (YYYY-MM-DD)
    currency: str = "VND"
    exchange_rate: float = 1.0

    # Người bán
    seller_name: Optional[str] = None
    seller_mst: Optional[str] = None
    seller_address: Optional[str] = None
    seller_phone: Optional[str] = None
    seller_bank_account: Optional[str] = None
    seller_bank_name: Optional[str] = None

    # Người mua
    buyer_name: Optional[str] = None
    buyer_mst: Optional[str] = None
    buyer_address: Optional[str] = None
    buyer_representative: Optional[str] = None
    buyer_bank_account: Optional[str] = None

    # Tài chính
    total_amount_before_tax: Optional[float] = None
    vat_rate: Optional[float] = None
    vat_amount: Optional[float] = None
    total_amount: Optional[float] = None
    amount_in_words: Optional[str] = None

    # Chi tiết hàng hóa
    line_items: List[HDDTLineItem] = field(default_factory=list)

    # Metadata HĐDT
    provider_name: Optional[str] = None       # Nhà cung cấp HĐDT (MISA, VNPT, ...)
    ma_co_quan_thue: Optional[str] = None     # Mã CQT (cơ quan thuế cấp)
    ma_hoa_don: Optional[str] = None          # Mã hóa đơn (Tổng cục Thuế)
    digital_signature_valid: Optional[bool] = None
    xml_version: Optional[str] = None         # "TT78" | "TT32"

    # Source info
    source_file: Optional[str] = None
    parse_warnings: List[str] = field(default_factory=list)

    def to_invoice_json(self) -> dict:
        """
        Chuyển đổi sang định dạng JSON chuẩn của pipeline.
        Compatible với output của Gemini extractor và LayoutLMv3 pipeline.
        """
        return {
            # Metadata
            "invoice_type":   self.invoice_type,
            "invoice_form":   self.invoice_form,
            "invoice_serial": self.invoice_serial,
            "invoice_number": self.invoice_number,
            "invoice_date":   self.invoice_date,
            "currency":       self.currency,

            # Seller
            "seller_name":    self.seller_name,
            "seller_mst":     self.seller_mst,
            "seller_address": self.seller_address,

            # Buyer
            "buyer_name":     self.buyer_name,
            "buyer_mst":      self.buyer_mst,
            "buyer_address":  self.buyer_address,

            # Financials
            "total_amount_before_tax": self.total_amount_before_tax,
            "vat_rate":                self.vat_rate,
            "vat_amount":              self.vat_amount,
            "total_amount":            self.total_amount,
            "amount_in_words":         self.amount_in_words,

            # Line items
            "line_items": [item.to_dict() for item in self.line_items],

            # HDDT-specific
            "hddt_metadata": {
                "provider": self.provider_name,
                "ma_co_quan_thue": self.ma_co_quan_thue,
                "ma_hoa_don": self.ma_hoa_don,
                "xml_version": self.xml_version,
                "digital_signature_valid": self.digital_signature_valid,
            },

            # Pipeline metadata
            "extraction_source": "hddt_xml",
            "confidence_score": 0.99,       # XML = near-perfect accuracy
            "parse_warnings": self.parse_warnings,
        }


# ──────────────────────────────────────────────────────────────────────────────
# XML Parser
# ──────────────────────────────────────────────────────────────────────────────

class HDDTXMLParser:
    """
    Parser cho file XML hóa đơn điện tử Việt Nam.

    Tự động detect:
    - TT78 (Thông tư 78/2021) — namespace xmlns:inv="..."
    - TT32 (Thông tư 32/2011) — cấu trúc cũ hơn
    - MISA / VNPT / Viettel / FPT format variants
    """

    # Namespace mappings cho TT78
    _TT78_NS = {
        "inv": "http://laphoadon.gdt.gov.vn/2014/09/xmlinvoice/v1",
        "xsi": "http://www.w3.org/2001/XMLSchema-instance",
    }

    # Namespace mappings cho MISA eInvoice
    _MISA_NS = {
        "inv": "http://www.misa.com.vn/2020/xi",
    }

    def parse_file(self, file_path: str | Path) -> HDDTInvoice:
        """Parse từ file XML trên disk."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"XML file not found: {path}")
        xml_bytes = path.read_bytes()
        invoice = self.parse_bytes(xml_bytes)
        invoice.source_file = str(path.name)
        return invoice

    def parse_bytes(self, xml_bytes: bytes) -> HDDTInvoice:
        """Parse từ bytes (từ upload, email attachment, etc.)."""
        try:
            # Remove BOM if present
            if xml_bytes.startswith(b"\xef\xbb\xbf"):
                xml_bytes = xml_bytes[3:]

            xml_str = xml_bytes.decode("utf-8", errors="replace")
            root = ET.fromstring(xml_str)
        except ET.ParseError as e:
            logger.error("[HDDT] XML parse error: %s", e)
            raise ValueError(f"File XML không hợp lệ: {e}")

        # Detect format version
        version, ns = self._detect_version(root)
        logger.info("[HDDT] Detected format: %s", version)

        invoice = HDDTInvoice(xml_version=version)

        if version == "TT78":
            self._parse_tt78(root, ns, invoice)
        elif version == "MISA":
            self._parse_misa(root, ns, invoice)
        elif version == "VNPT":
            self._parse_vnpt(root, ns, invoice)
        else:
            # Fallback: generic element search
            self._parse_generic(root, invoice)

        # Post-process
        self._normalize_fields(invoice)
        self._validate_math(invoice)

        return invoice

    # ── Format Detection ──────────────────────────────────────────────────────

    def _detect_version(self, root: ET.Element) -> tuple[str, dict]:
        """Detect XML format version từ namespace và root tag."""
        root_tag = root.tag
        attribs  = root.attrib

        # Check TT78 namespace
        if "laphoadon.gdt.gov.vn" in root_tag or "laphoadon.gdt.gov.vn" in str(attribs):
            return "TT78", self._TT78_NS

        # Check MISA
        if "misa.com.vn" in root_tag or "misa.com.vn" in str(attribs):
            return "MISA", self._MISA_NS

        # Check VNPT
        if "vnpt" in root_tag.lower() or "vnpt" in str(attribs).lower():
            return "VNPT", {}

        # Check xmlns in root
        for attr_val in attribs.values():
            if "laphoadon.gdt.gov.vn" in attr_val:
                return "TT78", self._TT78_NS
            if "misa.com.vn" in attr_val:
                return "MISA", self._MISA_NS

        # Detect TT78 structural tags even when xmlns attribute is omitted
        if self._find_any(root, ["inv:DLHDon", "DLHDon", "inv:TTChung", "TTChung"]) is not None:
            return "TT78", self._TT78_NS

        return "GENERIC", {}

    # ── TT78 Parser ───────────────────────────────────────────────────────────

    def _parse_tt78(self, root: ET.Element, ns: dict, inv: HDDTInvoice):
        """Parse theo cấu trúc Thông tư 78/2021/TT-BTC."""
        inv.invoice_type = "TT78"

        # Find main invoice element
        hd = self._find_any(root, ["inv:HDon", "HDon", "hoadon"])
        if hd is None:
            hd = root

        # Invoice header
        ttchung = self._find_any(hd, ["inv:TTChung", "TTChung"])
        if ttchung is not None:
            inv.invoice_type   = self._get_text(ttchung, ["inv:KHMSHDon", "KHMSHDon"]) or "01GTKT"
            inv.invoice_form   = self._get_text(ttchung, ["inv:KHMSHDon", "KHMSHDon"])
            inv.invoice_serial = self._get_text(ttchung, ["inv:KHHDon", "KHHDon"])
            inv.invoice_number = self._get_text(ttchung, ["inv:SHDon", "SHDon"])
            inv.invoice_date   = self._normalize_date(
                self._get_text(ttchung, ["inv:NLap", "NLap"])
            )
            inv.currency       = self._get_text(ttchung, ["inv:DVTTe", "DVTTe"]) or "VND"
            inv.ma_co_quan_thue = self._get_text(ttchung, ["inv:MCQTCap", "MCQTCap"])
            inv.ma_hoa_don     = self._get_text(ttchung, ["inv:MHSo", "MHSo"])

        # Determine invoice type
        mau = (inv.invoice_form or "").upper()
        if "GTKT" in mau or "01" in mau:
            inv.invoice_type = "GTGT"
        elif "BHHD" in mau or "02" in mau:
            inv.invoice_type = "BAN_HANG"

        # Seller
        nban = self._find_any(hd, ["inv:NBan", "NBan"])
        if nban is not None:
            inv.seller_name    = self._get_text(nban, ["inv:Ten", "Ten"])
            inv.seller_mst     = self._get_text(nban, ["inv:MST", "MST"])
            inv.seller_address = self._get_text(nban, ["inv:DChi", "DChi"])
            inv.seller_phone   = self._get_text(nban, ["inv:SDThoai", "SDThoai"])
            inv.seller_bank_account = self._get_text(nban, ["inv:STKNHang", "STKNHang"])
            inv.seller_bank_name    = self._get_text(nban, ["inv:TNHang", "TNHang"])

        # Buyer
        nmua = self._find_any(hd, ["inv:NMua", "NMua"])
        if nmua is not None:
            inv.buyer_name           = self._get_text(nmua, ["inv:Ten", "Ten"])
            inv.buyer_mst            = self._get_text(nmua, ["inv:MST", "MST"])
            inv.buyer_address        = self._get_text(nmua, ["inv:DChi", "DChi"])
            inv.buyer_representative = self._get_text(nmua, ["inv:HVTNMHang", "HVTNMHang"])

        # Line items
        hhhds = self._find_any(hd, ["inv:DSHHDVu", "DSHHDVu"])
        if hhhds is not None:
            for item_el in hhhds.findall("*"):
                item = self._parse_line_item_tt78(item_el)
                if item:
                    inv.line_items.append(item)

        # Totals
        ttoan = self._find_any(hd, ["inv:TToan", "TToan"])
        if ttoan is not None:
            inv.total_amount_before_tax = self._get_float(ttoan, ["inv:TgTCThue", "TgTCThue"])
            inv.vat_amount              = self._get_float(ttoan, ["inv:TgTThue", "TgTThue"])
            inv.total_amount            = self._get_float(ttoan, ["inv:TgTTTBSo", "TgTTTBSo"])
            inv.amount_in_words         = self._get_text(ttoan, ["inv:TTBChu", "TTBChu"])

    def _parse_line_item_tt78(self, el: ET.Element) -> Optional[HDDTLineItem]:
        """Parse một dòng hàng hóa TT78."""
        item = HDDTLineItem()
        item.stt          = self._get_text(el, ["inv:STT", "STT"])
        item.name         = self._get_text(el, ["inv:THHDVu", "THHDVu"]) or ""
        item.unit         = self._get_text(el, ["inv:DVTinh", "DVTinh"])
        item.quantity     = self._get_float_direct(el, ["inv:SLuong", "SLuong"])
        item.unit_price   = self._get_float_direct(el, ["inv:DGia", "DGia"])
        item.total_before_tax = self._get_float_direct(el, ["inv:ThTien", "ThTien", "inv:TgTien", "TgTien"])
        item.vat_rate     = self._get_float_direct(el, ["inv:TSuat", "TSuat"])
        item.vat_amount   = self._get_float_direct(el, ["inv:TThue", "TThue", "inv:TgTThue", "TgTThue"])
        item.total        = self._get_float_direct(el, ["inv:TgTTTBSo", "TgTTTBSo", "inv:ThTien", "ThTien"])

        if not item.name and item.total is None:
            return None
        return item

    # ── MISA Parser ───────────────────────────────────────────────────────────

    def _parse_misa(self, root: ET.Element, ns: dict, inv: HDDTInvoice):
        """Parse MISA eInvoice XML format."""
        inv.provider_name = "MISA"

        # MISA uses slightly different tag names
        self._parse_generic(root, inv)

        # Override with MISA-specific tags
        inv.ma_hoa_don = self._get_text_direct(root, [
            "InvoiceCode", "MaHoaDon", "invoiceCode"
        ])

    # ── VNPT Parser ───────────────────────────────────────────────────────────

    def _parse_vnpt(self, root: ET.Element, ns: dict, inv: HDDTInvoice):
        """Parse VNPT eInvoice XML format."""
        inv.provider_name = "VNPT"
        self._parse_generic(root, inv)

    # ── Generic Fallback ──────────────────────────────────────────────────────

    def _parse_generic(self, root: ET.Element, inv: HDDTInvoice):
        """
        Generic parser — tìm kiếm các trường phổ biến theo nhiều tên khác nhau.
        Hoạt động với hầu hết format HĐDT Việt Nam.
        """
        # Flatten all text-bearing elements
        def search(tag_variants, parse_fn=self._get_text_direct):
            return parse_fn(root, tag_variants)

        # Header
        inv.invoice_number = inv.invoice_number or search([
            "SHDon", "InvoiceNo", "invoiceNo", "SoHD", "MaSoHD",
            "InvoiceNumber", "HDNumber"
        ])
        inv.invoice_date = inv.invoice_date or self._normalize_date(search([
            "NLap", "InvoiceDate", "invoiceDate", "NgayLap", "NgayHoaDon"
        ]))
        inv.invoice_serial = inv.invoice_serial or search([
            "KHHDon", "InvoiceSerial", "KyHieu"
        ])
        inv.currency = inv.currency or search([
            "DVTTe", "Currency", "currency", "DonViTienTe"
        ]) or "VND"

        # Seller
        inv.seller_name = inv.seller_name or search([
            "TenNguoiBan", "SellerName", "CompanyName",
            "Ten_NguoiBan", "NguoiBan_Ten"
        ])
        inv.seller_mst = inv.seller_mst or search([
            "MaSoThue", "MSTNguoiBan", "SellerTaxCode",
            "TaxCode", "MST", "MaNguoiBan"
        ])
        inv.seller_address = inv.seller_address or search([
            "DiaChiNguoiBan", "SellerAddress", "DiaChi_NguoiBan"
        ])

        # Buyer
        inv.buyer_name = inv.buyer_name or search([
            "TenNguoiMua", "BuyerName", "CustomerName",
            "Ten_NguoiMua", "KhachHang"
        ])
        inv.buyer_mst = inv.buyer_mst or search([
            "MSTNguoiMua", "BuyerTaxCode", "CustomerTaxCode"
        ])
        inv.buyer_address = inv.buyer_address or search([
            "DiaChiNguoiMua", "BuyerAddress"
        ])

        # Totals
        inv.total_amount_before_tax = inv.total_amount_before_tax or search([
            "TongTienHang", "TotalAmountBeforeTax", "TgTCThue",
            "TienHang", "SubTotal"
        ], self._get_float_direct)
        inv.vat_amount = inv.vat_amount or search([
            "TongTienThue", "VATAmount", "TgTThue",
            "TienThue", "TaxAmount"
        ], self._get_float_direct)
        inv.total_amount = inv.total_amount or search([
            "TongTienThanhToan", "TotalAmount", "TgTTTBSo",
            "TienThanhToan", "GrandTotal"
        ], self._get_float_direct)
        inv.amount_in_words = inv.amount_in_words or search([
            "SoTienBangChu", "AmountInWords", "TTBChu"
        ])

        # Line items — try common container tags
        items_container = None
        for tag in ["DSHHDVu", "Items", "LineItems", "HangHoa", "DanhSachHang"]:
            items_container = root.find(f".//{tag}")
            if items_container is not None:
                break

        if items_container is not None:
            for child in items_container:
                item = self._parse_line_item_generic(child)
                if item:
                    inv.line_items.append(item)

    def _parse_line_item_generic(self, el: ET.Element) -> Optional[HDDTLineItem]:
        """Generic line item parser."""
        item = HDDTLineItem()
        item.stt      = self._get_text_direct(el, ["STT", "No", "LineNo"])
        item.name     = self._get_text_direct(el, [
            "TenHang", "THHDVu", "ItemName", "ProductName", "Description"
        ]) or ""
        item.unit     = self._get_text_direct(el, ["DVTinh", "Unit", "UnitName"])
        item.quantity = self._get_float_direct(el, ["SoLuong", "SLuong", "Quantity", "Qty"])
        item.unit_price = self._get_float_direct(el, ["DonGia", "DGia", "UnitPrice", "Price"])
        item.total    = self._get_float_direct(el, [
            "ThanhTien", "TgTien", "TotalAmount", "Amount", "LineTotal"
        ])
        if not item.name and item.total is None:
            return None
        return item

    # ── Post-processing ───────────────────────────────────────────────────────

    def _normalize_fields(self, inv: HDDTInvoice):
        """Chuẩn hóa các trường sau khi parse."""
        # Normalize MST (remove dashes, spaces)
        if inv.seller_mst:
            inv.seller_mst = re.sub(r"[\s\-]", "", inv.seller_mst.strip())
        if inv.buyer_mst:
            inv.buyer_mst = re.sub(r"[\s\-]", "", inv.buyer_mst.strip())

        # Normalize invoice type from form code
        if inv.invoice_form:
            form = inv.invoice_form.upper()
            if "GTKT" in form or "01" in form:
                inv.invoice_type = "GTGT"
            elif "BHHD" in form or "02" in form:
                inv.invoice_type = "BAN_HANG"
            elif "XKNT" in form or "03" in form:
                inv.invoice_type = "XUAT_KHAI_KHAU"

        # Strip whitespace
        for attr in ["seller_name", "buyer_name", "seller_address", "buyer_address"]:
            val = getattr(inv, attr)
            if val:
                setattr(inv, attr, " ".join(val.split()))

    def _validate_math(self, inv: HDDTInvoice):
        """Kiểm tra tính chính xác của số liệu tài chính."""
        if all(v is not None for v in [
            inv.total_amount_before_tax, inv.vat_amount, inv.total_amount
        ]):
            expected = (inv.total_amount_before_tax or 0) + (inv.vat_amount or 0)
            diff = abs(expected - (inv.total_amount or 0))
            if diff > 1000:  # tolerance 1000đ
                inv.parse_warnings.append(
                    f"Cảnh báo: Kiểm tra số học không khớp "
                    f"(trước thuế + thuế = {expected:,.0f} ≠ tổng cộng = {inv.total_amount:,.0f}, "
                    f"chênh lệch = {diff:,.0f}₫)"
                )

    # ── Element Helpers ───────────────────────────────────────────────────────

    def _find_any(self, root: ET.Element, tags: list) -> Optional[ET.Element]:
        for tag in tags:
            if ":" not in tag:
                try:
                    el = root.find(f".//{tag}")
                    if el is not None:
                        return el
                except SyntaxError:
                    pass
            # Namespace-agnostic fallback
            tag_local = tag.split(":")[-1]
            for child in root.iter():
                if child.tag.endswith(f"}}{tag_local}") or child.tag == tag_local:
                    return child
        return None

    def _get_text(self, parent: ET.Element, tags: list) -> Optional[str]:
        for tag in tags:
            if ":" not in tag:
                try:
                    el = parent.find(tag)
                    if el is not None and el.text:
                        return el.text.strip()
                except SyntaxError:
                    pass
            # Namespace-agnostic search
            tag_local = tag.split(":")[-1]
            for child in parent:
                local = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                if local == tag_local and child.text:
                    return child.text.strip()
        return None

    def _get_text_direct(self, root: ET.Element, tags: list) -> Optional[str]:
        for tag in tags:
            for el in root.iter():
                local = el.tag.split("}")[-1] if "}" in el.tag else el.tag
                if local == tag and el.text and el.text.strip():
                    return el.text.strip()
        return None

    def _get_float(self, parent: ET.Element, tags: list) -> Optional[float]:
        text = self._get_text(parent, tags)
        return self._parse_vnd(text) if text else None

    def _get_float_direct(self, root: ET.Element, tags: list) -> Optional[float]:
        text = self._get_text_direct(root, tags)
        return self._parse_vnd(text) if text else None

    @staticmethod
    def _parse_vnd(text: str) -> Optional[float]:
        """Parse số tiền từ nhiều format: '1.350.000', '1,350,000', '1350000'."""
        if not text:
            return None
        try:
            # Remove currency symbols
            cleaned = re.sub(r"[₫VNDvnd\s]", "", text.strip())
            # Handle Vietnamese dot-separator format (1.350.000)
            if cleaned.count(".") > 1:
                cleaned = cleaned.replace(".", "")
            elif "," in cleaned and "." in cleaned:
                cleaned = cleaned.replace(",", "")
            elif "," in cleaned:
                cleaned = cleaned.replace(",", ".")
            return float(cleaned) if cleaned else None
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _normalize_date(raw: Optional[str]) -> Optional[str]:
        """Chuẩn hóa ngày sang YYYY-MM-DD."""
        if not raw:
            return None
        from datetime import datetime
        raw = raw.strip()
        formats = [
            "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d/%m/%Y",
            "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%y",
        ]
        for fmt in formats:
            try:
                return datetime.strptime(raw[:19], fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        # Return as-is if can't parse
        return raw
