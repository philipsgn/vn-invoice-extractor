# -*- coding: utf-8 -*-
"""
Task C4: Internal Monthly VAT Purchase Ledger Exporter
====================================================
Bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ
Hỗ trợ tổng hợp chỉ tiêu [23], [24], [25] Tờ khai 01/GTGT và lưu trữ giải trình quyết toán.
Áp dụng Regulation-Aware Rule Pack 2026 (ngưỡng 5 triệu từ 01/07/2025 / 20 triệu trước 01/07/2025).
"""

import io
import logging
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.rules.rule_pack import (
    evaluate_vat_input_non_cash,
    is_cash_deposit_to_seller_account,
)

logger = logging.getLogger("invoice_api.vat_report_exporter")


class VATReportExporter:
    """
    Xuất Báo cáo Thuế VAT: Bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ.
    """

    def __init__(self, date_format: str = "%d/%m/%Y"):
        self.date_format = date_format

    def export_vat_report(self, invoices: List[dict], period_title: Optional[str] = None) -> bytes:
        """
        Xuất bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ dạng bytes file Excel.
        """
        try:
            return self._export_xlsx(invoices, period_title)
        except Exception as exc:
            logger.warning("[VATReport] openpyxl/xlsx export failed (%s), falling back to CSV", exc)
            return self._export_csv(invoices, period_title).encode("utf-8-sig")

    def _export_xlsx(self, invoices: List[dict], period_title: Optional[str] = None) -> bytes:
        import openpyxl
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Bang_Ke_Mua_Vao_Noi_Bo"

        # ── Titles and Metadata ──
        ws.merge_cells("A1:L1")
        title_cell = ws.cell(row=1, column=1, value="BẢNG KÊ HÓA ĐƠN, CHỨNG TỪ HÀNG HÓA, DỊCH VỤ MUA VÀO NỘI BỘ")
        title_cell.font = Font(name="Times New Roman", size=14, bold=True, color="1F4E79")
        title_cell.alignment = Alignment(horizontal="center", vertical="center")

        ws.merge_cells("A2:L2")
        sub_cell = ws.cell(
            row=2,
            column=1,
            value="(Bảng kê nội bộ hỗ trợ tổng hợp chỉ tiêu [23], [24], [25] Tờ khai 01/GTGT và giải trình quyết toán)"
        )
        sub_cell.font = Font(name="Times New Roman", size=10, italic=True)
        sub_cell.alignment = Alignment(horizontal="center", vertical="center")

        now = datetime.now()
        period_str = period_title or f"Kỳ tính thuế: Tháng {now.month:02d} năm {now.year}"
        ws.merge_cells("A3:L3")
        period_cell = ws.cell(row=3, column=1, value=period_str)
        period_cell.font = Font(name="Times New Roman", size=11, bold=True)
        period_cell.alignment = Alignment(horizontal="center", vertical="center")

        # ── Table Headers ──
        headers = [
            ("STT", 6, "center"),
            ("Ký hiệu HĐ", 14, "center"),
            ("Số hóa đơn", 16, "center"),
            ("Ngày lập HĐ", 14, "center"),
            ("Tên người bán", 36, "left"),
            ("Mã số thuế người bán", 18, "center"),
            ("Doanh số mua chưa có thuế", 22, "right"),
            ("Thuế suất (%)", 14, "center"),
            ("Tiền thuế GTGT", 18, "right"),
            ("Điều kiện khấu trừ", 18, "center"),
            ("Tiền thuế được khấu trừ", 22, "right"),
            ("Ghi chú", 20, "left"),
        ]

        header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        header_font = Font(name="Times New Roman", size=10, bold=True, color="FFFFFF")
        thin = Side(border_style="thin", color="CCCCCC")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        ws.row_dimensions[5].height = 36
        for ci, (col_name, width, _) in enumerate(headers, start=1):
            cell = ws.cell(row=5, column=ci, value=col_name)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
            ws.column_dimensions[get_column_letter(ci)].width = width

        # ── Data Rows ──
        row_idx = 6
        total_subtotal = 0.0
        total_vat = 0.0
        total_deductible = 0.0

        for idx, inv in enumerate(invoices, start=1):
            extracted = self._extract_invoice_fields(inv)
            subtotal = extracted["subtotal"]
            vat_pct = extracted["vat_pct"]
            vat_amt = extracted["vat_amt"]
            is_deductible = extracted["is_deductible"]
            deductible_amt = vat_amt if is_deductible else 0.0

            total_subtotal += subtotal
            total_vat += vat_amt
            total_deductible += deductible_amt

            row_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid") if row_idx % 2 == 0 else PatternFill(fill_type=None)

            row_values = [
                (idx, "center", None),
                (extracted["series"], "center", None),
                (extracted["number"], "center", None),
                (extracted["date"], "center", "DD/MM/YYYY" if isinstance(extracted["date"], datetime) else None),
                (extracted["vendor_name"], "left", None),
                (extracted["vendor_tax_id"], "center", None),
                (subtotal, "right", "#,##0"),
                (vat_pct, "center", '0"%"'),
                (vat_amt, "right", "#,##0"),
                ("Đủ điều kiện" if is_deductible else "Chưa xác nhận", "center", None),
                (deductible_amt, "right", "#,##0"),
                (extracted["notes"], "left", None),
            ]

            ws.row_dimensions[row_idx].height = 22
            for ci, (val, align_h, num_fmt) in enumerate(row_values, start=1):
                cell = ws.cell(row=row_idx, column=ci, value=val)
                cell.font = Font(name="Times New Roman", size=10)
                cell.alignment = Alignment(horizontal=align_h, vertical="center")
                cell.border = border
                cell.fill = row_fill
                if num_fmt:
                    cell.number_format = num_fmt

            row_idx += 1

        # ── Summary Total Row ──
        summary_row = row_idx
        ws.row_dimensions[summary_row].height = 26
        ws.merge_cells(start_row=summary_row, start_column=1, end_row=summary_row, end_column=6)
        c_lbl = ws.cell(row=summary_row, column=1, value="Tổng cộng")
        c_lbl.font = Font(name="Times New Roman", size=10, bold=True)
        c_lbl.alignment = Alignment(horizontal="center", vertical="center")

        for ci in range(1, 7):
            ws.cell(row=summary_row, column=ci).border = border
            ws.cell(row=summary_row, column=ci).fill = PatternFill(start_color="EAEEF3", end_color="EAEEF3", fill_type="solid")

        # Column 7: Total Subtotal
        c7 = ws.cell(row=summary_row, column=7, value=total_subtotal)
        c7.font = Font(name="Times New Roman", size=10, bold=True)
        c7.alignment = Alignment(horizontal="right", vertical="center")
        c7.number_format = "#,##0"
        c7.border = border
        c7.fill = PatternFill(start_color="EAEEF3", end_color="EAEEF3", fill_type="solid")

        # Column 8: Blank
        c8 = ws.cell(row=summary_row, column=8, value="")
        c8.border = border
        c8.fill = PatternFill(start_color="EAEEF3", end_color="EAEEF3", fill_type="solid")

        # Column 9: Total VAT
        c9 = ws.cell(row=summary_row, column=9, value=total_vat)
        c9.font = Font(name="Times New Roman", size=10, bold=True)
        c9.alignment = Alignment(horizontal="right", vertical="center")
        c9.number_format = "#,##0"
        c9.border = border
        c9.fill = PatternFill(start_color="EAEEF3", end_color="EAEEF3", fill_type="solid")

        # Column 10: Blank
        c10 = ws.cell(row=summary_row, column=10, value="")
        c10.border = border
        c10.fill = PatternFill(start_color="EAEEF3", end_color="EAEEF3", fill_type="solid")

        # Column 11: Total Deductible VAT
        c11 = ws.cell(row=summary_row, column=11, value=total_deductible)
        c11.font = Font(name="Times New Roman", size=10, bold=True)
        c11.alignment = Alignment(horizontal="right", vertical="center")
        c11.number_format = "#,##0"
        c11.border = border
        c11.fill = PatternFill(start_color="EAEEF3", end_color="EAEEF3", fill_type="solid")

        # Column 12: Blank
        c12 = ws.cell(row=summary_row, column=12, value="")
        c12.border = border
        c12.fill = PatternFill(start_color="EAEEF3", end_color="EAEEF3", fill_type="solid")

        ws.freeze_panes = "A6"
        ws.auto_filter.ref = f"A5:L{max(5, row_idx - 1)}"

        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _export_csv(self, invoices: List[dict], period_title: Optional[str] = None) -> str:
        import csv
        output = io.StringIO()
        writer = csv.writer(output, quoting=csv.QUOTE_MINIMAL)

        writer.writerow(["BẢNG KÊ HÓA ĐƠN, CHỨNG TỪ HÀNG HÓA, DỊCH VỤ MUA VÀO NỘI BỘ"])
        writer.writerow([period_title or f"Kỳ tính thuế: {datetime.now().strftime('%m/%Y')}"])
        writer.writerow([])
        writer.writerow([
            "STT", "Ký hiệu HĐ", "Số hóa đơn", "Ngày lập HĐ", "Tên người bán",
            "Mã số thuế người bán", "Doanh số mua chưa thuế", "Thuế suất (%)",
            "Tiền thuế GTGT", "Điều kiện khấu trừ", "Tiền thuế được khấu trừ", "Ghi chú"
        ])

        for idx, inv in enumerate(invoices, start=1):
            ext = self._extract_invoice_fields(inv)
            date_str = ext["date"].strftime("%d/%m/%Y") if isinstance(ext["date"], datetime) else str(ext["date"])
            deductible_amt = ext["vat_amt"] if ext["is_deductible"] else 0.0
            writer.writerow([
                idx, ext["series"], ext["number"], date_str, ext["vendor_name"],
                ext["vendor_tax_id"], ext["subtotal"], ext["vat_pct"],
                ext["vat_amt"], "Đủ điều kiện" if ext["is_deductible"] else "Chưa xác nhận",
                deductible_amt, ext["notes"]
            ])

        return output.getvalue()

    def _extract_invoice_fields(self, inv: dict) -> Dict[str, Any]:
        def get(k, default=""):
            v = inv.get(k, default)
            if isinstance(v, dict):
                return v.get("value", default)
            return v if v is not None else default

        def parse_amt(raw) -> float:
            if raw is None:
                return 0.0
            if isinstance(raw, (int, float)):
                return 0.0 if math.isnan(raw) or math.isinf(raw) else float(raw)
            try:
                c = re.sub(r"[₫VNDvnd,.\s]", "", str(raw))
                c = re.sub(r"[^\d]", "", c)
                return float(c) if c else 0.0
            except Exception:
                return 0.0

        raw_date = get("invoice_date")
        date_obj = None
        if raw_date:
            for fmt in ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"]:
                try:
                    date_obj = datetime.strptime(str(raw_date).strip()[:10], fmt)
                    break
                except ValueError:
                    pass

        raw_vr = get("vat_rate") or get("vat_rate_pct")
        vat_pct = 0.0
        if raw_vr is not None:
            try:
                vr = float(str(raw_vr).replace("%", "").strip())
                vat_pct = vr * 100 if (0 < vr <= 1.0) else vr
            except Exception:
                vat_pct = 0.0

        subtotal = parse_amt(get("total_amount_before_tax") or get("net_amount"))
        vat_amt = parse_amt(get("vat_amount"))
        total_amt = parse_amt(get("total_amount") or (subtotal + vat_amt))
        
        # Regulation-Aware Rule Pack 2026 non-cash compliance check (20M pre-2025-07-01 / 5M post-2025-07-01)
        is_deductible = True
        notes = []
        raw_cleared = get("is_tt219_cleared")
        reconcile_ok = raw_cleared == 1 and bool(get("bank_transaction_id"))

        cash_dep_excluded = is_cash_deposit_to_seller_account(
            get("bank_tx_description") or get("notes") or "",
            get("payment_method") or "",
        )
        has_bank = bool(get("bank_payment_confirmed") or get("non_cash_verified") or reconcile_ok) and not cash_dep_excluded

        rp = inv.get("rule_evaluation") or evaluate_vat_input_non_cash(
            total_amount=total_amt,
            invoice_date=raw_date,
            has_valid_non_cash_proof=has_bank,
            is_cash_deposit_excluded=cash_dep_excluded,
        )
        if rp.get("status") != "PASS":
            if rp.get("requires_non_cash") and not rp.get("non_cash_verified"):
                is_deductible = False
            notes.append(rp["message"])
        elif rp.get("requires_non_cash") and rp.get("non_cash_verified"):
            notes.append(f"Đã xác minh chứng từ không dùng tiền mặt ({rp.get('version')})")

        return {
            "series": str(get("invoice_serial") or get("invoice_series") or ""),
            "number": str(get("invoice_number") or ""),
            "date": date_obj if date_obj else (str(raw_date) if raw_date else ""),
            "vendor_name": str(get("seller_name") or get("vendor_name") or "Nhà cung cấp"),
            "vendor_tax_id": str(get("seller_mst") or get("vendor_tax_id") or ""),
            "subtotal": subtotal,
            "vat_pct": vat_pct,
            "vat_amt": vat_amt,
            "total_amt": total_amt,
            "is_deductible": is_deductible,
            "notes": "; ".join(notes),
        }
