# -*- coding: utf-8 -*-
"""
Task D1: MISA SME Accounting Export
======================================
Xuất hóa đơn đầu vào sang định dạng Excel chuẩn MISA SME.NET để import.

Hỗ trợ:
  - MISA SME.NET 2024 — template mua hàng (Nghiệp vụ mua hàng)
  - Fast Accounting — template tương tự
  - Generic Excel với đầy đủ cột kế toán

Column mapping theo MISA SME import template:
  Ngày chứng từ | Số chứng từ | Diễn giải | Mã đối tượng | Tên đối tượng |
  MST | Mã hàng | Tên hàng | ĐVT | Số lượng | Đơn giá | Thành tiền |
  Thuế suất | Tiền thuế | Tài khoản Nợ | Tài khoản Có | Số HĐ | Ngày HĐ

Business value:
  - Kế toán không cần nhập tay — chỉ cần import file Excel vào MISA
  - Giảm 80-90% thời gian nhập liệu
  - MISA là phần mềm kế toán phổ biến nhất Việt Nam (~60% thị phần SME)
  - Đây là lý do khách hàng trả tiền cho subscription

Usage:
    exporter = MISAExporter()
    # Single invoice
    excel_bytes = exporter.export_single(invoice_json)
    # Batch
    excel_bytes = exporter.export_batch([invoice_json1, invoice_json2, ...])
    # Save to file
    exporter.save(excel_bytes, "misa_import_2024_05.xlsx")
"""

import io
import logging
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("invoice_api.misa_exporter")


# ──────────────────────────────────────────────────────────────────────────────
# MISA Column Definitions
# ──────────────────────────────────────────────────────────────────────────────

# 13 Cột chuẩn MISA SME.NET 2024 (Nghiệp vụ Mua hàng hóa, dịch vụ)
MISA_COLUMNS_13 = [
    ("Ngày chứng từ",       "invoice_date",     "date"),
    ("Số chứng từ",         "doc_number",       "text"),
    ("Mã đối tượng",        "vendor_code",      "text"),
    ("Tên đối tượng",       "seller_name",      "text"),
    ("Mã hàng",             "item_code",        "text"),
    ("Tên hàng",            "item_name",        "text"),
    ("ĐVT",                 "unit",             "text"),
    ("Số lượng",            "quantity",         "number"),
    ("Đơn giá",             "unit_price",       "currency"),
    ("Thành tiền",          "total_before_tax", "currency"),
    ("Thuế suất (%)",       "vat_rate",         "percent"),
    ("Tiền thuế",           "vat_amount",       "currency"),
    ("Tài khoản hạch toán", "accounting_code",  "text"),
]

# Columns cho MISA SME.NET import file cũ (21 cột)
MISA_COLUMNS = [
    # Chứng từ
    ("Ngày hạch toán",      "date",             "date"),
    ("Ngày chứng từ",       "date",             "date"),
    ("Số chứng từ",         "doc_number",       "text"),
    # Nhà cung cấp
    ("Mã đối tượng",        "vendor_code",      "text"),
    ("Tên đối tượng",       "seller_name",      "text"),
    ("Mã số thuế NCC",      "seller_mst",       "text"),
    # Hóa đơn đầu vào
    ("Số hóa đơn",          "invoice_number",   "text"),
    ("Ngày hóa đơn",        "invoice_date",     "date"),
    ("Ký hiệu HĐ",          "invoice_serial",   "text"),
    # Hàng hóa / dịch vụ
    ("Mã hàng hóa",         "item_code",        "text"),
    ("Tên hàng hóa",        "item_name",        "text"),
    ("Đơn vị tính",         "unit",             "text"),
    ("Số lượng",            "quantity",         "number"),
    ("Đơn giá",             "unit_price",       "currency"),
    ("Thành tiền",          "total_before_tax", "currency"),
    # Thuế
    ("Thuế suất GTGT (%)",  "vat_rate",         "percent"),
    ("Tiền thuế GTGT",      "vat_amount",       "currency"),
    # Kế toán
    ("TK Nợ",               "debit_account",    "text"),
    ("TK Có",               "credit_account",   "text"),
    ("TK Thuế",             "tax_account",      "text"),
    # Ghi chú
    ("Diễn giải",           "description",      "text"),
]

# Default accounting codes cho từng loại mặt hàng phổ biến
DEFAULT_ACCOUNTS = {
    "debit":  "133",   # VAT đầu vào được khấu trừ
    "credit": "331",   # Phải trả người bán
    "tax":    "1331",  # Thuế GTGT đầu vào được khấu trừ
}

# ──────────────────────────────────────────────────────────────────────────────
# MISA Exporter
# ──────────────────────────────────────────────────────────────────────────────

class MISAExporter:
    """
    Xuất hóa đơn sang Excel chuẩn MISA SME.NET import template.

    Không cần openpyxl installed nếu dùng _export_csv().
    Nếu openpyxl available → xuất .xlsx với formatting đầy đủ.
    """

    def __init__(
        self,
        default_debit_account: str = "133",
        default_credit_account: str = "331",
        default_tax_account: str = "1331",
        date_format: str = "%d/%m/%Y",
        vendor_code_prefix: str = "NCC",
    ):
        self._debit  = default_debit_account
        self._credit = default_credit_account
        self._tax    = default_tax_account
        self._date_fmt = date_format
        self._vendor_prefix = vendor_code_prefix

    # ── Public API ────────────────────────────────────────────────────────────

    def export_misa_sme_2024(self, invoices: List[dict]) -> bytes:
        """
        Xuất hóa đơn sang Excel chuẩn MISA SME.NET 2024 (Đúng 13 cột nghiệp vụ).
        Đảm bảo các giá trị số là numeric data types trong openpyxl (không phải chuỗi).
        Hỗ trợ batch lên tới hàng trăm hóa đơn mượt mà.
        """
        try:
            return self._export_misa_sme_2024_xlsx(invoices)
        except Exception as exc:
            logger.warning("[MISA] openpyxl/xlsx export failed (%s), falling back to CSV", exc)
            return self._export_misa_sme_2024_csv(invoices).encode("utf-8-sig")

    def export_single(self, invoice_json: dict) -> bytes:
        """Xuất 1 hóa đơn → Excel bytes."""
        return self.export_batch([invoice_json])

    def export_batch(self, invoices: List[dict]) -> bytes:
        """
        Xuất nhiều hóa đơn → Excel bytes.

        Mỗi line item = 1 row trong Excel.
        Nếu HĐ không có line items, tạo 1 row tổng hợp.
        """
        try:
            return self._export_xlsx(invoices)
        except Exception as exc:
            logger.warning("[MISA] openpyxl/xlsx export failed (%s), falling back to CSV", exc)
            return self._export_csv(invoices).encode("utf-8-sig")  # UTF-8 BOM for Excel

    def export_vat_summary(self, invoices: List[dict]) -> bytes:
        """
        Xuất bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ.
        Mỗi HĐ = 1 row (không breakdown theo line item).
        """
        try:
            return self._export_vat_xlsx(invoices)
        except Exception as exc:
            logger.warning("[VAT] openpyxl/xlsx export failed (%s), falling back to CSV", exc)
            return self._export_vat_csv(invoices).encode("utf-8-sig")

    def save(self, excel_bytes: bytes, path: str | Path):
        """Lưu bytes ra file."""
        Path(path).write_bytes(excel_bytes)
        logger.info("[MISA] Saved export to %s (%d bytes)", path, len(excel_bytes))

    # ── XLSX Export (openpyxl) ────────────────────────────────────────────────

    def _export_xlsx(self, invoices: List[dict]) -> bytes:
        """Xuất Excel với formatting đầy đủ dùng openpyxl."""
        import openpyxl
        from openpyxl.styles import (
            Alignment, Border, Font, PatternFill, Side
        )
        from openpyxl.utils import get_column_letter

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "MISA_Import"

        # ── Header styling ──
        header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, name="Arial", size=10)
        header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
        thin = Side(border_style="thin", color="BBBBBB")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        # Write headers
        col_names = [c[0] for c in MISA_COLUMNS]
        ws.row_dimensions[1].height = 40
        for ci, name in enumerate(col_names, start=1):
            cell = ws.cell(row=1, column=ci, value=name)
            cell.fill   = header_fill
            cell.font   = header_font
            cell.alignment = header_align
            cell.border = border

        # Write data rows
        row_idx = 2
        for inv in invoices:
            rows = self._invoice_to_rows(inv)
            for row_data in rows:
                row_fill = PatternFill(
                    start_color="F0F4FA", end_color="F0F4FA", fill_type="solid"
                ) if row_idx % 2 == 0 else PatternFill(fill_type=None)

                for ci, (col_name, field_key, col_type) in enumerate(MISA_COLUMNS, start=1):
                    value = row_data.get(field_key, "")
                    cell  = ws.cell(row=row_idx, column=ci, value=value)
                    cell.border = border
                    cell.fill   = row_fill
                    cell.font   = Font(name="Arial", size=9)

                    if col_type == "date":
                        cell.number_format = "DD/MM/YYYY"
                        cell.alignment = Alignment(horizontal="center")
                    elif col_type == "currency":
                        cell.number_format = '#,##0'
                        cell.alignment = Alignment(horizontal="right")
                    elif col_type == "number":
                        cell.number_format = '#,##0.##'
                        cell.alignment = Alignment(horizontal="right")
                    elif col_type == "percent":
                        if self._is_kct_rate(value):
                            cell.value = "KCT"
                            cell.data_type = "s"
                            cell.number_format = "@"
                        elif self._is_mixed_vat_rate(value) and self._is_safe_vat_text(value):
                            cell.value = str(value).strip()
                            cell.data_type = "s"
                            cell.number_format = "@"
                        elif value is not None and value != "":
                            try:
                                s_v = str(value).strip()
                                has_pct = ("%" in s_v) or bool(row_data.get("_vat_rate_is_percent"))
                                num_v = float(s_v.replace("%", "").replace(",", ".").strip())
                                frac = num_v / 100.0 if (has_pct or num_v >= 1.0) else num_v
                                cell.value = frac
                                cell.number_format = "0%" if round(frac * 100, 4) == int(round(frac * 100, 4)) else "0.##%"
                            except (ValueError, TypeError):
                                cell.value = ""
                                cell.data_type = "s"
                                cell.number_format = "@"
                        else:
                            cell.number_format = "0%"
                        cell.alignment = Alignment(horizontal="center")
                    else:
                        cell.alignment = Alignment(horizontal="left", vertical="center")

                row_idx += 1

        # Column widths
        col_widths = [16, 16, 18, 15, 35, 16, 18, 16, 12,
                      15, 40, 12, 12, 18, 18, 12, 18, 12, 12, 12, 45]
        for ci, width in enumerate(col_widths, start=1):
            ws.column_dimensions[get_column_letter(ci)].width = width

        # Freeze header row
        ws.freeze_panes = "A2"

        # Auto-filter
        ws.auto_filter.ref = f"A1:{get_column_letter(len(MISA_COLUMNS))}1"

        # Save to bytes
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _export_misa_sme_2024_xlsx(self, invoices: List[dict]) -> bytes:
        """Xuất Excel chuẩn MISA SME.NET 2024 (Đúng 13 cột nghiệp vụ, định dạng số thuần)."""
        import openpyxl
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "MISA_SME_2024"

        # ── Header styling ──
        header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, name="Arial", size=10)
        header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
        thin = Side(border_style="thin", color="D9D9D9")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        ws.row_dimensions[1].height = 36
        for ci, (col_name, _, _) in enumerate(MISA_COLUMNS_13, start=1):
            cell = ws.cell(row=1, column=ci, value=col_name)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = header_align
            cell.border = border

        row_idx = 2
        total_qty = 0.0
        total_subtotal = 0.0
        total_vat = 0.0

        for inv in invoices:
            rows = self._invoice_to_rows_13(inv)
            for rdata in rows:
                row_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid") if row_idx % 2 == 0 else PatternFill(fill_type=None)
                
                for ci, (_, field_key, col_type) in enumerate(MISA_COLUMNS_13, start=1):
                    val = rdata.get(field_key)
                    cell = ws.cell(row=row_idx, column=ci)
                    cell.border = border
                    cell.fill = row_fill
                    cell.font = Font(name="Arial", size=9)

                    if col_type == "date":
                        if isinstance(val, datetime):
                            cell.value = val
                            cell.number_format = "DD/MM/YYYY"
                        else:
                            cell.value = str(val or "")
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                    elif col_type == "number":
                        num_val = float(val) if val is not None else 0.0
                        cell.value = num_val
                        cell.number_format = "#,##0.##"
                        cell.alignment = Alignment(horizontal="right", vertical="center")
                        if field_key == "quantity":
                            total_qty += num_val
                    elif col_type == "currency":
                        num_val = float(val) if val is not None else 0.0
                        cell.value = num_val
                        cell.number_format = "#,##0"
                        cell.alignment = Alignment(horizontal="right", vertical="center")
                        if field_key == "total_before_tax":
                            total_subtotal += num_val
                        elif field_key == "vat_amount":
                            total_vat += num_val
                    elif col_type == "percent":
                        if self._is_kct_rate(val):
                            cell.value = "KCT"
                            cell.data_type = "s"
                            cell.number_format = "@"
                        elif self._is_mixed_vat_rate(val):
                            safe_txt = val.strip() if self._is_safe_vat_text(val) else ""
                            cell.value = safe_txt
                            cell.data_type = "s"
                            cell.number_format = "@"
                        elif isinstance(val, str) and not self._try_parse_float(val.replace("%", "").replace(",", ".")):
                            safe_txt = val.strip() if self._is_safe_vat_text(val) else ""
                            cell.value = safe_txt
                            cell.data_type = "s"
                            cell.number_format = "@"
                        else:
                            num_val = float(str(val).replace("%", "").replace(",", ".")) if val is not None else 0.0
                            cell.value = num_val
                            cell.number_format = '0"%"' if num_val == int(num_val) else '0.##"%"'
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                    else:
                        cell.value = str(val or "")
                        cell.alignment = Alignment(horizontal="left", vertical="center")
                row_idx += 1

        # Summary total row if rows exist
        if row_idx > 2:
            summary_row = row_idx
            ws.cell(row=summary_row, column=1, value="Tổng cộng").font = Font(bold=True, name="Arial", size=10)
            ws.cell(row=summary_row, column=1).alignment = Alignment(horizontal="center", vertical="center")
            
            c_qty = ws.cell(row=summary_row, column=8, value=total_qty)
            c_qty.number_format = "#,##0.##"
            c_qty.font = Font(bold=True, name="Arial", size=10)
            c_qty.alignment = Alignment(horizontal="right", vertical="center")

            c_sub = ws.cell(row=summary_row, column=10, value=total_subtotal)
            c_sub.number_format = "#,##0"
            c_sub.font = Font(bold=True, name="Arial", size=10)
            c_sub.alignment = Alignment(horizontal="right", vertical="center")

            c_vat = ws.cell(row=summary_row, column=12, value=total_vat)
            c_vat.number_format = "#,##0"
            c_vat.font = Font(bold=True, name="Arial", size=10)
            c_vat.alignment = Alignment(horizontal="right", vertical="center")

            for ci in range(1, len(MISA_COLUMNS_13) + 1):
                ws.cell(row=summary_row, column=ci).border = border

        # Set column widths
        col_widths = [14, 18, 16, 35, 14, 35, 10, 12, 16, 18, 14, 16, 18]
        for ci, w in enumerate(col_widths, start=1):
            ws.column_dimensions[get_column_letter(ci)].width = w

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(MISA_COLUMNS_13))}1"

        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _export_vat_xlsx(self, invoices: List[dict]) -> bytes:
        """Xuất bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ dạng XLSX."""
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill, Border, Side

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Bang_Ke_Mua_Vao_Noi_Bo"

        # Title
        ws.merge_cells("A1:M1")
        title_cell = ws.cell(row=1, column=1, value="BẢNG KÊ HÓA ĐƠN, CHỨNG TỪ HÀNG HÓA, DỊCH VỤ MUA VÀO NỘI BỘ")
        title_cell.font = Font(bold=True, size=13, name="Times New Roman")
        title_cell.alignment = Alignment(horizontal="center")

        # Form note (tranh nham lan voi Mau 01-2/GTGT phu luc phan bo thuy dien theo TT 80/2021)
        ws.merge_cells("A2:M2")
        ws.cell(row=2, column=1, value="Hồ sơ lưu nội bộ — Đối chiếu chỉ tiêu [23], [24], [25] Tờ khai 01/GTGT (TT 80/2021/TT-BTC)")
        ws.cell(row=2, column=1).alignment = Alignment(horizontal="center")

        # Month/Year placeholder
        now = datetime.now()
        ws.merge_cells("A3:M3")
        ws.cell(row=3, column=1, value=f"Kỳ kê khai: Tháng {now.month:02d} năm {now.year}")
        ws.cell(row=3, column=1).alignment = Alignment(horizontal="center")

        vat_headers = [
            "STT", "Tên người bán", "Mã số thuế người bán",
            "Số hóa đơn", "Ký hiệu HĐ", "Ngày tháng năm",
            "Doanh số mua vào (chưa có thuế)",
            "Thuế suất (%)", "Tiền thuế GTGT",
            "Điều kiện khấu trừ thuế GTGT",
            "Tiền thuế được khấu trừ",
            "Ghi chú", "Nguồn"
        ]

        header_fill = PatternFill(start_color="003366", end_color="003366", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, name="Times New Roman", size=10)
        thin = Side(border_style="thin", color="888888")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        ws.row_dimensions[5].height = 50
        for ci, h in enumerate(vat_headers, start=1):
            cell = ws.cell(row=5, column=ci, value=h)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border

        from src.rules.rule_pack import evaluate_vat_input_non_cash

        row_idx = 6
        total_revenue = 0.0
        total_vat = 0.0
        total_deductible = 0.0

        for i, inv in enumerate(invoices, start=1):
            data = self._extract_fields(inv)
            raw_vr = data.get("vat_rate")
            if self._is_kct_rate(raw_vr):
                vat_display = "KCT"
            elif isinstance(raw_vr, str) and "," in raw_vr:
                vat_display = raw_vr
            elif raw_vr is not None:
                vat_rate_pct = float(raw_vr) * 100.0
                vat_display = f"{vat_rate_pct:.0f}%" if vat_rate_pct == int(vat_rate_pct) else f"{vat_rate_pct:g}%"
            else:
                vat_display = ""
            revenue = data.get("total_amount_before_tax") or 0
            vat_amt = data.get("vat_amount") or 0
            total_amt = data.get("total_amount") or (revenue + vat_amt)
            inv_date_arg = data.get("invoice_date_raw")
            rule_res = data.get("rule_evaluation") or evaluate_vat_input_non_cash(
                total_amount=total_amt,
                invoice_date=inv_date_arg,
                has_valid_non_cash_proof=bool(data.get("has_bank_payment")),
                is_cash_deposit_excluded=data["cash_deposit_excluded"],
            )
            has_bank_proof = bool(rule_res.get("non_cash_verified"))

            if has_bank_proof:
                bank_status_text = "Có"
            elif not rule_res.get("requires_non_cash") and rule_res.get("status") == "PASS":
                bank_status_text = "Không bắt buộc"
            else:
                bank_status_text = "Chưa xác nhận"

            deductible_vat = vat_amt if rule_res.get("status") == "PASS" else 0.0
            note_text = rule_res.get("message", "") if rule_res.get("status") != "PASS" else ""

            total_revenue += revenue
            total_vat += vat_amt
            total_deductible += deductible_vat

            row_vals = [
                i,
                data.get("seller_name", ""),
                data.get("seller_mst", ""),
                data.get("invoice_number", ""),
                data.get("invoice_serial", ""),
                data.get("invoice_date_display", ""),
                revenue,
                vat_display,
                vat_amt,
                bank_status_text,
                deductible_vat,
                note_text,
                data.get("source", ""),
            ]

            for ci, val in enumerate(row_vals, start=1):
                cell = ws.cell(row=row_idx, column=ci, value=val)
                cell.border = border
                cell.font = Font(name="Times New Roman", size=10)
                if ci in (7, 9, 11):  # Currency columns
                    cell.number_format = '#,##0'
                    cell.alignment = Alignment(horizontal="right")
                elif ci == 1:
                    cell.alignment = Alignment(horizontal="center")
                else:
                    cell.alignment = Alignment(horizontal="left")

            row_idx += 1

        # Totals row
        total_row = row_idx
        ws.cell(row=total_row, column=1, value="Tổng cộng").font = Font(bold=True, name="Times New Roman")
        ws.cell(row=total_row, column=7, value=total_revenue).number_format = '#,##0'
        ws.cell(row=total_row, column=9, value=total_vat).number_format = '#,##0'
        ws.cell(row=total_row, column=11, value=total_deductible).number_format = '#,##0'
        for cell in ws[total_row]:
            cell.font = Font(bold=True, name="Times New Roman")

        # Column widths
        widths = [6, 35, 18, 16, 12, 16, 22, 12, 18, 22, 22, 15, 15]
        for ci, w in enumerate(widths, start=1):
            from openpyxl.utils import get_column_letter
            ws.column_dimensions[get_column_letter(ci)].width = w

        ws.freeze_panes = "A6"

        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    # ── CSV Fallback ──────────────────────────────────────────────────────────

    def _export_csv(self, invoices: List[dict]) -> str:
        """CSV fallback khi không có openpyxl."""
        import csv
        output = io.StringIO()
        writer = csv.writer(output, delimiter=",", quoting=csv.QUOTE_ALL)

        # Header
        writer.writerow([c[0] for c in MISA_COLUMNS])

        for inv in invoices:
            for row_data in self._invoice_to_rows(inv):
                writer.writerow([row_data.get(c[1], "") for c in MISA_COLUMNS])

        return output.getvalue()

    def _export_misa_sme_2024_csv(self, invoices: List[dict]) -> str:
        """CSV fallback cho MISA SME 2024 13 cột."""
        import csv
        output = io.StringIO()
        writer = csv.writer(output, delimiter=",", quoting=csv.QUOTE_MINIMAL)
        writer.writerow([c[0] for c in MISA_COLUMNS_13])
        for inv in invoices:
            for rdata in self._invoice_to_rows_13(inv):
                writer.writerow([rdata.get(c[1], "") for c in MISA_COLUMNS_13])
        return output.getvalue()

    def _export_vat_csv(self, invoices: List[dict]) -> str:
        """CSV fallback cho bảng kê VAT."""
        import csv
        from src.rules.rule_pack import evaluate_vat_input_non_cash

        output = io.StringIO()
        writer = csv.writer(output)
        headers = [
            "STT", "Tên người bán", "Mã số thuế", "Số HĐ",
            "Ngày HĐ", "Doanh số chưa thuế", "Thuế suất", "Tiền thuế",
            "Thuế GTGT được khấu trừ", "Ghi chú"
        ]
        writer.writerow(headers)
        for i, inv in enumerate(invoices, 1):
            d = self._extract_fields(inv)
            rule = d["rule_evaluation"] or evaluate_vat_input_non_cash(
                total_amount=d["total_amount"],
                invoice_date=d["invoice_date_raw"],
                has_valid_non_cash_proof=d["has_bank_payment"],
                is_cash_deposit_excluded=d["cash_deposit_excluded"],
            )
            writer.writerow([
                i, d.get("seller_name"), d.get("seller_mst"),
                d.get("invoice_number"), d.get("invoice_date_display"),
                d.get("total_amount_before_tax"), d.get("vat_rate"),
                d.get("vat_amount"),
                d.get("vat_amount") if rule["status"] == "PASS" else 0,
                rule["message"] if rule["status"] != "PASS" else "",
            ])
        return output.getvalue()

    # ── Data Mapping ──────────────────────────────────────────────────────────

    def _invoice_to_rows(self, invoice: dict) -> List[dict]:
        """Convert invoice JSON → list of MISA row dicts."""
        data = self._extract_fields(invoice)
        line_items = self._extract_line_items(invoice)

        base_row = {
            "date":           data.get("date_obj"),
            "doc_number":     self._generate_doc_number(data),
            "vendor_code":    self._generate_vendor_code(data.get("seller_mst", "")),
            "seller_name":    data.get("seller_name", ""),
            "seller_mst":     data.get("seller_mst", ""),
            "invoice_number": data.get("invoice_number", ""),
            "invoice_date":   data.get("date_obj"),
            "invoice_serial": data.get("invoice_serial", ""),
            "debit_account":  self._debit,
            "credit_account": self._credit,
            "tax_account":    self._tax,
        }

        if not line_items:
            # No line items → single summary row
            row = dict(base_row)
            row.update({
                "item_code":        "",
                "item_name":        data.get("seller_name", "") + " — mua hàng hóa/dịch vụ",
                "unit":             "",
                "quantity":         1,
                "unit_price":       data.get("total_amount_before_tax"),
                "total_before_tax": data.get("total_amount_before_tax"),
                "vat_rate":         data.get("vat_rate"),
                "vat_amount":       data.get("vat_amount"),
                "description":      f"Mua hàng HĐ {data.get('invoice_number','')} ngày {data.get('invoice_date_display','')}",
            })
            return [row]

        rows = []
        for item in line_items:
            row = dict(base_row)
            row.update({
                "item_code":        item.get("code", ""),
                "item_name":        item.get("name", ""),
                "unit":             item.get("unit", ""),
                "quantity":         item.get("quantity"),
                "unit_price":       item.get("unit_price"),
                "total_before_tax": item.get("total_before_tax") if item.get("total_before_tax") is not None else item.get("total"),
                "vat_rate":         item.get("vat_rate") if item.get("vat_rate") is not None else data.get("vat_rate"),
                "_vat_rate_is_percent": bool(item.get("_vat_rate_is_percent")) if item.get("vat_rate") is not None else False,
                "vat_amount":       item.get("vat_amount"),
                "description":      (
                    f"Mua {item.get('name','')} — HĐ {data.get('invoice_number','')} "
                    f"ngày {data.get('invoice_date_display','')}"
                ),
            })
            rows.append(row)

        return rows

    def _invoice_to_rows_13(self, invoice: dict) -> List[dict]:
        """Convert invoice JSON → list of 13-column MISA 2024 row dicts."""
        data = self._extract_fields(invoice)
        line_items = self._extract_line_items(invoice)

        doc_date = data.get("date_obj")
        doc_date_val = doc_date if doc_date else (data.get("invoice_date_display") or "")
        doc_num = self._generate_doc_number(data)
        vendor_code = self._generate_vendor_code(data.get("seller_mst", ""))
        seller_name = data.get("seller_name", "") or "Nhà cung cấp"
        
        debit = data.get("accounting_debit") or self._debit
        credit = data.get("accounting_credit") or self._credit
        acc_code = f"{debit}; {credit}"

        if not line_items:
            # No line items → single summary row
            subtotal = float(data.get("total_amount_before_tax") or 0.0)
            vat_amt = float(data.get("vat_amount") or 0.0)
            vat_r = data.get("vat_rate")
            if self._is_kct_rate(vat_r):
                vat_pct: Any = "KCT"
            elif self._is_mixed_vat_rate(vat_r):
                vat_pct = str(vat_r).strip() if self._is_safe_vat_text(vat_r) else ""
            else:
                vat_r_num = float(vat_r or 0.0)
                vat_pct = float(vat_r_num * 100) if (0 < vat_r_num <= 1.0) else vat_r_num
            
            row = {
                "invoice_date":     doc_date_val,
                "doc_number":       doc_num,
                "vendor_code":      vendor_code,
                "seller_name":      seller_name,
                "item_code":        "",
                "item_name":        f"{seller_name} — Mua hàng hóa, dịch vụ",
                "unit":             "",
                "quantity":         1.0,
                "unit_price":       subtotal,
                "total_before_tax": subtotal,
                "vat_rate":         vat_pct,
                "vat_amount":       vat_amt,
                "accounting_code":  acc_code,
            }
            return [row]

        rows = []
        for idx, item in enumerate(line_items, start=1):
            qty_raw = item.get("quantity")
            qty = float(qty_raw) if qty_raw is not None else 1.0
            unit_price = float(item.get("unit_price") or 0.0)
            subtotal_raw = item.get("total_before_tax")
            subtotal = float(subtotal_raw) if subtotal_raw is not None else float(qty * unit_price if qty and unit_price else 0.0)

            invalid_line_rate = bool(item.get("_vat_rate_invalid"))
            using_header_rate = (not invalid_line_rate) and (item.get("vat_rate") is None)
            if invalid_line_rate:
                raw_vr = None
                is_kct = False
                vat_pct: Any = ""
            else:
                raw_vr = data.get("vat_rate") if using_header_rate else item.get("vat_rate")
                has_explicit_pct = (not using_header_rate) and (bool(item.get("_vat_rate_is_percent")) or (isinstance(raw_vr, str) and "%" in raw_vr))
                is_kct = self._is_kct_rate(raw_vr)
                if is_kct:
                    vat_pct = "KCT"
                elif self._is_mixed_vat_rate(raw_vr):
                    vat_pct = str(raw_vr).strip() if self._is_safe_vat_text(raw_vr) else ""
                else:
                    try:
                        if raw_vr is not None and str(raw_vr).strip() != "":
                            s_vr = str(raw_vr).strip()
                            c_vr = float(s_vr.replace("%", "").replace(",", ".").strip())
                            if not (0.0 <= c_vr <= 100.0):
                                vat_pct = 0.0
                            elif using_header_rate:
                                # Header vat_rate from _extract_fields is already normalized to fraction [0..1]
                                vat_pct = c_vr * 100.0 if c_vr <= 1.0 else c_vr
                            elif has_explicit_pct:
                                vat_pct = c_vr
                            elif 0 < c_vr < 1.0:
                                vat_pct = c_vr * 100.0
                            else:
                                vat_pct = c_vr
                        else:
                            vat_pct = 0.0
                    except (ValueError, TypeError):
                        vat_pct = 0.0

            raw_va = item.get("vat_amount")
            if raw_va is not None:
                vat_amt = float(raw_va)
            elif invalid_line_rate or is_kct or isinstance(vat_pct, str):
                vat_amt = 0.0
            else:
                vat_amt = round(subtotal * (float(vat_pct) / 100.0), 2) if vat_pct else 0.0

            row = {
                "invoice_date":     doc_date_val,
                "doc_number":       doc_num,
                "vendor_code":      vendor_code,
                "seller_name":      seller_name,
                "item_code":        str(item.get("code") or item.get("item_code") or f"HH{idx:02d}"),
                "item_name":        str(item.get("name") or item.get("description") or f"Hàng hóa / Dịch vụ {idx}"),
                "unit":             str(item.get("unit") or ""),
                "quantity":         qty,
                "unit_price":       unit_price,
                "total_before_tax": subtotal,
                "vat_rate":         vat_pct,
                "vat_amount":       vat_amt,
                "accounting_code":  acc_code,
            }
            rows.append(row)

        return rows

    def _extract_fields(self, inv: dict) -> dict:
        """Trích xuất fields từ invoice JSON (hỗ trợ cả format A và B)."""
        from src.pipeline.orchestrator import _safe_cast_to_numeric
        from src.rules.rule_pack import is_cash_deposit_to_seller_account
        def get(key, default=None):
            v = inv.get(key, default)
            if isinstance(v, dict):
                return v.get("value", default)
            return v

        def parse_amount(raw) -> Optional[float]:
            return _safe_cast_to_numeric(raw, None)

        def parse_date(raw) -> Optional[datetime]:
            if not raw:
                return None
            for fmt in ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"]:
                try:
                    return datetime.strptime(str(raw).strip()[:10], fmt)
                except ValueError:
                    continue
            return None

        date_obj = parse_date(get("invoice_date"))
        vat_rate_raw = get("vat_rate")
        if vat_rate_raw is None:
            vat_rate_raw = get("vat_rate_pct")
        vat_rate: Any = None
        if vat_rate_raw is not None and str(vat_rate_raw).strip() != "":
            if self._is_kct_rate(vat_rate_raw):
                vat_rate = "KCT"
            elif self._is_mixed_vat_rate(vat_rate_raw):
                vat_rate = str(vat_rate_raw).strip() if self._is_safe_vat_text(vat_rate_raw) else None
            else:
                try:
                    s_vr = str(vat_rate_raw).strip()
                    has_pct_sign = "%" in s_vr
                    vr = float(s_vr.replace("%", "").replace(",", ".").strip())
                    if not (0.0 <= vr <= 100.0):
                        vat_rate = None
                    elif has_pct_sign:
                        vat_rate = vr / 100.0
                    else:
                        vat_rate = vr / 100.0 if vr >= 1.0 else vr
                except (ValueError, TypeError):
                    vat_rate = None

        subtotal = parse_amount(get("total_amount_before_tax"))
        if subtotal is None:
            subtotal = parse_amount(get("net_amount"))

        return {
            "seller_name":          get("seller_name") or get("vendor_name") or "",
            "seller_mst":           get("seller_mst") or get("vendor_tax_id") or "",
            "invoice_number":       get("invoice_number", ""),
            "invoice_serial":       get("invoice_serial") or get("invoice_series") or "",
            "invoice_date_display": date_obj.strftime(self._date_fmt) if date_obj else (str(get("invoice_date") or "")),
            "date_obj":             date_obj,
            "total_amount_before_tax": subtotal,
            "vat_rate":             vat_rate,
            "vat_amount":           parse_amount(get("vat_amount")),
            "total_amount":         parse_amount(get("total_amount")),
            "has_bank_payment":     bool(get("bank_payment_confirmed")),
            "invoice_date_raw":     get("invoice_date"),
            "rule_evaluation":      inv.get("rule_evaluation"),
            "cash_deposit_excluded": is_cash_deposit_to_seller_account(
                get("bank_tx_description") or get("notes"), get("payment_method")
            ),
            "accounting_debit":     get("accounting_debit") or self._debit,
            "accounting_credit":    get("accounting_credit") or self._credit,
            "source":               get("extraction_source", "ocr"),
        }

    @staticmethod
    def _extract_line_items(inv: dict) -> List[dict]:
        """Trích xuất line items từ invoice JSON."""
        from src.pipeline.orchestrator import _safe_cast_to_numeric
        items = inv.get("line_items", [])
        if not items:
            return []

        result = []
        for item in items:
            if isinstance(item, dict):
                def gv(k):
                    v = item.get(k)
                    return v.get("value") if isinstance(v, dict) else v

                def ga(k) -> Optional[float]:
                    raw = gv(k)
                    if k == "vat_rate":
                        if raw is None or isinstance(raw, bool):
                            return None
                        if isinstance(raw, (int, float)):
                            return float(raw) if raw == raw else None
                        s_r = str(raw).replace("%", "").strip()
                        if not s_r:
                            return None
                        if MISAExporter._is_decimal_comma_rate(s_r):
                            s_r = s_r.replace(",", ".")
                        # NEVER route VAT rates through monetary thousands parser (breaks "0.085" -> 85.0!)
                        if re.fullmatch(r"\d+(?:\.\d+)?", s_r):
                            try:
                                return float(s_r)
                            except ValueError:
                                return None
                        return None
                    return _safe_cast_to_numeric(raw, None)

                raw_line_vr = gv("vat_rate")
                raw_line_vr_nonempty = raw_line_vr is not None and str(raw_line_vr).strip() != ""
                invalid_line_vr = bool(item.get("_vat_rate_invalid"))
                is_pct_marker = isinstance(raw_line_vr, str) and "%" in raw_line_vr
                if MISAExporter._is_kct_rate(raw_line_vr):
                    parsed_line_vr: Any = "KCT"
                elif MISAExporter._is_mixed_vat_rate(raw_line_vr):
                    if MISAExporter._is_safe_vat_text(raw_line_vr):
                        parsed_line_vr = str(raw_line_vr).strip()
                    else:
                        parsed_line_vr = None
                        invalid_line_vr = True
                elif isinstance(raw_line_vr, str) and raw_line_vr_nonempty and not MISAExporter._is_safe_vat_text(raw_line_vr):
                    parsed_line_vr = None
                    invalid_line_vr = True
                elif raw_line_vr_nonempty:
                    parsed_line_vr = ga("vat_rate")
                    if (
                        parsed_line_vr is None
                        or not math.isfinite(float(parsed_line_vr))
                        or not (0.0 <= float(parsed_line_vr) <= 100.0)
                    ):
                        parsed_line_vr = None
                        invalid_line_vr = True
                else:
                    parsed_line_vr = None

                sub_val: Optional[float] = None
                for sk in ("total_before_tax", "amount_before_tax", "total_amount", "amount", "total"):
                    cand = ga(sk)
                    if cand is not None:
                        sub_val = cand
                        break

                result.append({
                    "code":           str(gv("code") or gv("item_code") or "").strip(),
                    "name":           str(gv("name") or gv("description") or "").strip(),
                    "unit":           str(gv("unit") or "").strip(),
                    "quantity":       ga("quantity"),
                    "unit_price":     ga("unit_price"),
                    "total_before_tax": sub_val,
                    "vat_rate":       parsed_line_vr,
                    "_vat_rate_is_percent": is_pct_marker,
                    "_vat_rate_invalid": invalid_line_vr,
                    "vat_amount":     ga("vat_amount"),
                    "total":          ga("total"),
                })
        return result

    _SAFE_VAT_TEXT_RE = re.compile(
        r"^(?:KCT|\d+(?:[.,]\d+)?%?)(?:\s*,\s*(?:KCT|\d+(?:[.,]\d+)?%?))*$",
        re.IGNORECASE,
    )
    _DECIMAL_COMMA_RE = re.compile(r"^\s*\d+,\d+\s*%?\s*$")

    @staticmethod
    def _is_kct_rate(raw: Any) -> bool:
        if raw is None:
            return False
        s = str(raw).strip().upper()
        return s in ("KCT", "KHÔNG CHỊU THUẾ", "KHONG CHIU THUE", "K.C.T")

    @classmethod
    def _is_decimal_comma_rate(cls, raw: Any) -> bool:
        return isinstance(raw, str) and bool(cls._DECIMAL_COMMA_RE.match(raw))

    @classmethod
    def _is_mixed_vat_rate(cls, raw: Any) -> bool:
        return isinstance(raw, str) and "," in raw and not cls._is_decimal_comma_rate(raw)

    @classmethod
    def _is_safe_vat_text(cls, raw: Any) -> bool:
        if raw is None:
            return False
        s = str(raw).strip()
        if not s or s[0] in ("=", "+", "-", "@", "\t", "\r"):
            return False
        if not cls._SAFE_VAT_TEXT_RE.match(s):
            return False
        if cls._is_decimal_comma_rate(s):
            parts = [s]
        else:
            parts = [
                p.strip()
                for p in re.split(
                    r"(?<=%)\s*,\s*|\s*,\s*(?=[A-Za-zÀ-ỹ])|(?<=[A-Za-zÀ-ỹ])\s*,\s*",
                    s,
                )
                if p.strip()
            ]
        for part in parts:
            if cls._is_kct_rate(part):
                continue
            try:
                num = float(part.rstrip("%").strip().replace(",", "."))
            except (ValueError, TypeError):
                return False
            if not math.isfinite(num) or not (0.0 <= num <= 100.0):
                return False
        return True

    @staticmethod
    def _try_parse_float(raw: Any) -> bool:
        try:
            float(str(raw).strip())
            return True
        except (ValueError, TypeError):
            return False

    @staticmethod
    def _generate_vendor_code(mst: str) -> str:
        """Tạo mã đối tượng từ MST (MISA convention: NCC + 6 chữ số cuối MST)."""
        if not mst:
            return "NCC_UNKNOWN"
        digits = re.sub(r"\D", "", mst)
        return f"NCC{digits[-6:]}" if len(digits) >= 6 else f"NCC{digits}"

    @staticmethod
    def _generate_doc_number(data: dict) -> str:
        """Tạo số chứng từ theo format: MH + YYYYMM + 4 chữ số."""
        date_obj = data.get("date_obj")
        if date_obj:
            return f"MH{date_obj.strftime('%Y%m')}{data.get('invoice_number','')[:6]}"
        return f"MH{data.get('invoice_number', 'UNKNOWN')[:12]}"
