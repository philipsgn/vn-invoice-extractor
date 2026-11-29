# -*- coding: utf-8 -*-
"""
Task C4: Internal Monthly VAT Input Report Generator (Bảng kê mua vào nội bộ)
=============================================================================
Tạo bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ phục vụ đối soát,
tổng hợp chỉ tiêu [23], [24], [25] Tờ khai 01/GTGT và giải trình quyết toán.
(Lưu ý: Không gắn mã 01-2/GTGT vốn là phụ lục phân bổ thuế cho thủy điện theo TT 80/2021).
"""

import io
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.rules.rule_pack import (
    evaluate_vat_input_non_cash,
    is_cash_deposit_to_seller_account,
)

logger = logging.getLogger("invoice_api.vat_report")


class VATReportGenerator:
    """
    Tạo báo cáo Bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ.
    Hỗ trợ kiểm tra điều kiện khấu trừ thuế qua RegulationRulePack 2026.
    """

    def __init__(self, mst_lookup_service: Optional[Any] = None, date_format: str = "%d/%m/%Y"):
        """
        Khởi tạo generator.
        
        Args:
            mst_lookup_service: Thể hiện của MSTLookupService để xác thực MST người bán.
            date_format: Định dạng ngày hiển thị.
        """
        self.mst_svc = mst_lookup_service
        self.date_fmt = date_format

    # ── Public API ────────────────────────────────────────────────────────────

    def generate_xlsx(
        self,
        invoices: List[dict],
        company_name: str = "TÊN ĐƠN VỊ CHƯA CẬP NHẬT",
        company_mst: str = "MST CHƯA CẬP NHẬT",
        period_type: str = "month",
        period_value: int = 1,
        period_year: int = 2026,
    ) -> bytes:
        """
        Sinh báo cáo Excel (.xlsx) Bảng kê mua vào nội bộ đầy đủ styling.
        
        Args:
            invoices: Danh sách kết quả trích xuất hóa đơn (JSON)
            company_name: Tên đơn vị khai thuế (người mua)
            company_mst: Mã số thuế người mua
            period_type: Loại kỳ khai thuế ("month" | "quarter")
            period_value: Giá trị của kỳ (Tháng 1-12 hoặc Quý 1-4)
            period_year: Năm khai thuế
            
        Returns:
            Bytes của file XLSX
        """
        try:
            return self._export_xlsx(
                invoices=invoices,
                buyer_name=company_name,
                buyer_mst=company_mst,
                period_type=period_type,
                period_val=period_value,
                period_yr=period_year,
            )
        except ImportError:
            logger.warning("[VAT Report] openpyxl not available, falling back to CSV")
            return self.generate_csv(invoices).encode("utf-8-sig")

    def generate_csv(self, invoices: List[dict]) -> str:
        """
        Sinh báo cáo CSV tối giản (dùng làm fallback khi thiếu openpyxl).
        """
        import csv
        output = io.StringIO()
        writer = csv.writer(output, delimiter=",", quoting=csv.QUOTE_ALL)

        # Headers
        writer.writerow([
            "STT", "Ký hiệu HĐ", "Số hóa đơn", "Ngày hóa đơn",
            "Tên người bán", "Mã số thuế người bán",
            "Doanh số mua chưa thuế", "Thuế suất", "Tiền thuế GTGT",
            "Khấu trừ", "Tiền thuế được khấu trừ", "Ghi chú/Cảnh báo"
        ])

        for idx, inv in enumerate(invoices, start=1):
            data = self._process_invoice(inv)
            warnings = ", ".join(data["warnings"])
            vat_rate_pct = f"{data['vat_rate'] * 100:.0f}%" if data["vat_rate"] is not None else "N/A"
            writer.writerow([
                idx,
                data["invoice_serial"],
                data["invoice_number"],
                data["invoice_date_display"],
                data["seller_name"],
                data["seller_mst"],
                data["amount_before_tax"],
                vat_rate_pct,
                data["vat_amount"],
                "Có" if data["is_deductible"] else "Không",
                data["deductible_vat_amount"],
                warnings
            ])

        return output.getvalue()

    def save(self, content_bytes: bytes, path: str | Path):
        """Lưu báo cáo ra file."""
        Path(path).write_bytes(content_bytes)
        logger.info("[VAT Report] Saved report to %s (%d bytes)", path, len(content_bytes))

    def get_summary_stats(self, invoices: List[dict]) -> dict:
        """
        Tính toán nhanh số liệu thống kê tổng hợp phục vụ dashboard / API metadata.
        """
        total_invoices = len(invoices)
        total_amount_before_tax = 0.0
        total_vat_amount = 0.0
        total_deductible_vat = 0.0
        warning_count = 0
        invalid_mst_count = 0
        cash_limit_violations = 0

        for inv in invoices:
            data = self._process_invoice(inv)
            total_amount_before_tax += data["amount_before_tax"]
            total_vat_amount += data["vat_amount"]
            total_deductible_vat += data["deductible_vat_amount"]
            
            if data["warnings"]:
                warning_count += 1
                for w in data["warnings"]:
                    if "MST" in w or "không tồn tại" in w or "GIẢI THỂ" in w:
                        invalid_mst_count += 1
            if data.get("non_cash_violation"):
                cash_limit_violations += 1

        return {
            "total_invoices": total_invoices,
            "total_amount_before_tax": round(total_amount_before_tax, 2),
            "total_vat_amount": round(total_vat_amount, 2),
            "total_deductible_vat": round(total_deductible_vat, 2),
            "warning_invoices_count": warning_count,
            "invalid_mst_count": invalid_mst_count,
            "cash_limit_violations": cash_limit_violations,
        }

    # ── Internal Core Logic ───────────────────────────────────────────────────

    def _process_invoice(self, inv: dict) -> dict:
        """
        Trích xuất thông tin chi tiết và kiểm tra tất cả các rules kiểm soát.
        """
        def get(key, default=None):
            v = inv.get(key, default)
            if isinstance(v, dict):
                return v.get("value", default)
            return v

        def parse_amount(raw) -> float:
            if raw is None:
                return 0.0
            try:
                c = re.sub(r"[₫VNDvnd,.\s]", "", str(raw))
                c = re.sub(r"[^\d]", "", c)
                return float(c) if c else 0.0
            except (ValueError, TypeError):
                return 0.0

        def parse_date(raw) -> Optional[datetime]:
            if not raw:
                return None
            for fmt in ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"]:
                try:
                    return datetime.strptime(str(raw).strip()[:10], fmt)
                except ValueError:
                    continue
            return None

        # 1. Trích xuất thông tin cơ bản
        invoice_number = str(get("invoice_number") or "").strip()
        invoice_serial = str(get("invoice_serial") or "").strip()
        seller_name = str(get("seller_name") or "").strip()
        seller_mst = re.sub(r"[\s\-\.]", "", str(get("seller_mst") or "").strip())
        
        date_obj = parse_date(get("invoice_date"))
        invoice_date_display = date_obj.strftime(self.date_fmt) if date_obj else str(get("invoice_date") or "")

        amount_before_tax = parse_amount(get("total_amount_before_tax"))
        vat_amount = parse_amount(get("vat_amount"))
        total_amount = parse_amount(get("total_amount"))

        # Nếu thiếu total_amount_before_tax, suy luận từ total - vat
        if amount_before_tax == 0.0 and total_amount > 0.0:
            amount_before_tax = total_amount - vat_amount

        # Xác định vat_rate
        vat_rate_raw = get("vat_rate") or get("vat_rate_pct")
        vat_rate = None
        if vat_rate_raw is not None:
            try:
                vr = float(str(vat_rate_raw).replace("%", "").strip())
                vat_rate = vr / 100 if vr > 1 else vr
            except (ValueError, TypeError):
                pass
        
        # Suy luận thuế suất nếu thiếu nhưng có số tiền
        if vat_rate is None and amount_before_tax > 0.0 and vat_amount > 0.0:
            raw_rate = vat_amount / amount_before_tax
            # Tròn số về các mức thuế suất chuẩn
            for standard_rate in [0.0, 0.05, 0.08, 0.10]:
                if abs(raw_rate - standard_rate) < 0.015:
                    vat_rate = standard_rate
                    break

        # 2. Thực hiện các checks logic kiểm soát (Validation qua RulePack 2026)
        warnings = []
        is_deductible = True
        non_cash_violation = False

        raw_cleared = get("is_tt219_cleared")
        reconcile_verified = raw_cleared == 1 and bool(get("bank_transaction_id"))

        cash_dep_excluded = is_cash_deposit_to_seller_account(
            get("bank_tx_description") or get("notes") or "",
            get("payment_method") or "",
        )
        has_bank_payment = bool(
            get("bank_payment_confirmed")
            or get("has_bank_payment")
            or get("non_cash_verified")
            or reconcile_verified
            or get("payment_method") in ["CK", "Chuyển khoản", "BANK"]
        ) and not cash_dep_excluded
        is_cash_payment = get("payment_method") in ["TM", "Tiền mặt", "CASH"] or cash_dep_excluded

        rp = inv.get("rule_evaluation") or evaluate_vat_input_non_cash(
            total_amount=total_amount,
            invoice_date=get("invoice_date"),
            has_valid_non_cash_proof=has_bank_payment and not is_cash_payment,
            is_cash_deposit_excluded=cash_dep_excluded,
        )
        if rp.get("status") != "PASS":
            is_deductible = False
            non_cash_violation = bool(rp.get("requires_non_cash") and not rp.get("non_cash_verified"))
            warnings.append(rp["message"])

        # Rule 2: MST Lookup trạng thái hoạt động của doanh nghiệp bán
        mst_status_label = "ACTIVE"
        if self.mst_svc and seller_mst:
            try:
                lookup_res = self.mst_svc.lookup(seller_mst)
                if lookup_res:
                    mst_status_label = lookup_res.status.value
                    if not lookup_res.is_valid:
                        is_deductible = False
                        if lookup_res.status.value == "DISSOLVED":
                            warnings.append("❌ Nhà cung cấp ĐÃ GIẢI THỂ / NGỪNG HOẠT ĐỘNG. Hóa đơn không hợp lệ.")
                        elif lookup_res.status.value == "SUSPENDED":
                            warnings.append("⚠️ Nhà cung cấp TẠM NGỪNG hoạt động. Rủi ro cao.")
                        elif lookup_res.status.value == "NOT_FOUND":
                            warnings.append("❌ Mã số thuế người bán không tồn tại trên hệ thống Tổng cục Thuế.")
            except Exception as e:
                logger.error("[VAT Report] Error looking up MST %s: %s", seller_mst, e)
        
        # Rule 3: Khai báo ngày hóa đơn bất thường (ở tương lai)
        if date_obj and date_obj > datetime.now():
            warnings.append("⚠️ Ngày hóa đơn ở tương lai.")

        # Xác định số tiền thuế được khấu trừ
        deductible_vat_amount = vat_amount if is_deductible else 0.0

        return {
            "invoice_number": invoice_number,
            "invoice_serial": invoice_serial,
            "invoice_date_display": invoice_date_display,
            "date_obj": date_obj,
            "seller_name": seller_name or "Không xác định người bán",
            "seller_mst": seller_mst or "Không có MST",
            "amount_before_tax": amount_before_tax,
            "vat_rate": vat_rate,
            "vat_amount": vat_amount,
            "total_amount": total_amount,
            "is_deductible": is_deductible,
            "non_cash_violation": non_cash_violation,
            "deductible_vat_amount": deductible_vat_amount,
            "mst_status": mst_status_label,
            "warnings": warnings,
        }

    # ── XLSX Generation using openpyxl ────────────────────────────────────────

    def _export_xlsx(
        self,
        invoices: List[dict],
        buyer_name: str,
        buyer_mst: str,
        period_type: str,
        period_val: int,
        period_yr: int,
    ) -> bytes:
        """Phương thức dựng sheet Excel chuyên nghiệp sử dụng openpyxl."""
        import openpyxl
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Bang_Ke_Mua_Vao_Noi_Bo"

        # Đảm bảo hiển thị lưới trong Excel
        ws.views.sheetView[0].showGridLines = True

        # Styles định hình thiết kế premium (Theme Navy / Deep Blue)
        font_family = "Times New Roman"
        
        title_font = Font(name=font_family, size=15, bold=True, color="0D233A")
        subtitle_font = Font(name=font_family, size=10, italic=True)
        meta_font = Font(name=font_family, size=11, bold=True)
        text_font = Font(name=font_family, size=10)
        bold_text_font = Font(name=font_family, size=10, bold=True)
        warning_font = Font(name=font_family, size=9, bold=True, color="9C0006")
        
        # Fills
        header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")  # Deep Navy
        group_fill = PatternFill(start_color="E6EEF8", end_color="E6EEF8", fill_type="solid")   # Light Steel Blue
        zebra_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")   # Off-white
        warning_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid") # Soft Red

        # Borders
        thin_side = Side(border_style="thin", color="CCCCCC")
        border_cell = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
        
        double_bottom = Side(border_style="double", color="333333")
        thin_top = Side(border_style="thin", color="333333")
        border_total = Border(top=thin_top, bottom=double_bottom)

        # ── 1. Phần tiêu đề và thông tin doanh nghiệp mua ──
        # Left side: Buyer info
        ws["A1"] = "Tên người nộp thuế:"
        ws["A1"].font = Font(name=font_family, size=10, italic=True)
        ws["C1"] = buyer_name
        ws["C1"].font = Font(name=font_family, size=11, bold=True, color="1F4E78")
        
        ws["A2"] = "Mã số thuế:"
        ws["A2"].font = Font(name=font_family, size=10, italic=True)
        ws["C2"] = buyer_mst
        ws["C2"].font = Font(name=font_family, size=11, bold=True)

        # Right side: Internal ledger note (not 01-2/GTGT allocation annex)
        ws["K1"] = "Hồ sơ lưu nội bộ (01/GTGT)"
        ws["K1"].font = Font(name=font_family, size=10, bold=True)
        ws["K1"].alignment = Alignment(horizontal="right")
        ws.merge_cells("K1:L1")

        ws["K2"] = "(Hỗ trợ tổng hợp chỉ tiêu [23], [24], [25] Tờ khai 01/GTGT)"
        ws["K2"].font = Font(name=font_family, size=8, italic=True)
        ws["K2"].alignment = Alignment(horizontal="right")
        ws.merge_cells("K2:L2")

        # ── 2. Tiêu đề bảng kê ──
        ws["A4"] = "BẢNG KÊ HÓA ĐƠN, CHỨNG TỪ HÀNG HÓA, DỊCH VỤ MUA VÀO NỘI BỘ"
        ws["A4"].font = title_font
        ws["A4"].alignment = Alignment(horizontal="center")
        ws.merge_cells("A4:L4")
        ws.row_dimensions[4].height = 25

        # Kỳ tính thuế
        period_str = f"Tháng {period_val:02d}" if period_type == "month" else f"Quý {period_val}"
        ws["A5"] = f"Kỳ tính thuế: {period_str} năm {period_yr}"
        ws["A5"].font = Font(name=font_family, size=11, bold=True, italic=True)
        ws["A5"].alignment = Alignment(horizontal="center")
        ws.merge_cells("A5:L5")

        # ── 3. Headers của bảng dữ liệu ──
        headers = [
            ("STT", 6),
            ("Ký hiệu HĐ", 12),
            ("Số hóa đơn", 14),
            ("Ngày hóa đơn", 14),
            ("Tên người bán", 38),
            ("Mã số thuế người bán", 20),
            ("Giá trị mua chưa thuế", 22),
            ("Thuế suất", 10),
            ("Tiền thuế GTGT", 18),
            ("Khấu trừ?", 12),
            ("Thuế được khấu trừ", 20),
            ("Cảnh báo / Ghi chú", 45)
        ]

        start_row = 7
        ws.row_dimensions[start_row].height = 32
        for idx, (h_title, col_width) in enumerate(headers, start=1):
            cell = ws.cell(row=start_row, column=idx, value=h_title)
            cell.font = Font(name=font_family, size=10, bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border_cell
            ws.column_dimensions[get_column_letter(idx)].width = col_width

        # ── 4. Xử lý phân loại và ghi dữ liệu hóa đơn ──
        processed_invoices = [self._process_invoice(i) for i in invoices]

        # Phân chia hóa đơn theo nhóm thuế suất
        # Nhóm A: Chịu thuế (10%, 8%, 5%, 0%)
        # Nhóm B: Không chịu thuế GTGT hoặc Không kê khai thuế suất
        groups: Dict[str, List[dict]] = {
            "10%": [],
            "8%": [],
            "5%": [],
            "0%": [],
            "Khác / Không chịu thuế": []
        }

        for p_inv in processed_invoices:
            rate = p_inv["vat_rate"]
            if rate == 0.10:
                groups["10%"].append(p_inv)
            elif rate == 0.08:
                groups["8%"].append(p_inv)
            elif rate == 0.05:
                groups["5%"].append(p_inv)
            elif rate == 0.0:
                groups["0%"].append(p_inv)
            else:
                groups["Khác / Không chịu thuế"].append(p_inv)

        row_idx = start_row + 1
        global_stt = 1
        
        grand_total_before_tax = 0.0
        grand_total_vat = 0.0
        grand_total_deductible = 0.0

        for grp_name, grp_items in groups.items():
            if not grp_items:
                continue

            # In dòng Header cho Nhóm thuế suất
            ws.row_dimensions[row_idx].height = 20
            ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=12)
            group_cell = ws.cell(row=row_idx, column=1, value=f"Thuế suất GTGT: {grp_name}")
            group_cell.font = Font(name=font_family, size=10, bold=True, color="1F4E78")
            group_cell.fill = group_fill
            
            # Apply border và fill cho tất cả cells đã merge
            for c in range(1, 13):
                cell = ws.cell(row=row_idx, column=c)
                cell.border = border_cell
                if c > 1:
                    cell.fill = group_fill
            
            row_idx += 1

            # In các hóa đơn thuộc nhóm này
            for grp_idx, item in enumerate(grp_items, start=1):
                ws.row_dimensions[row_idx].height = 22
                
                # Xác định fill xen kẽ zebra hoặc fill đỏ nếu có warning nặng
                has_error = any("❌" in w for w in item["warnings"])
                current_row_fill = warning_fill if has_error else (zebra_fill if row_idx % 2 == 0 else PatternFill(fill_type=None))
                current_font = warning_font if has_error else text_font

                # Ghi giá trị vào các cột
                ws.cell(row=row_idx, column=1, value=global_stt).alignment = Alignment(horizontal="center")
                ws.cell(row=row_idx, column=2, value=item["invoice_serial"]).alignment = Alignment(horizontal="center")
                ws.cell(row=row_idx, column=3, value=item["invoice_number"]).alignment = Alignment(horizontal="center")
                ws.cell(row=row_idx, column=4, value=item["invoice_date_display"]).alignment = Alignment(horizontal="center")
                ws.cell(row=row_idx, column=5, value=item["seller_name"])
                ws.cell(row=row_idx, column=6, value=item["seller_mst"]).alignment = Alignment(horizontal="center")
                
                # Số tiền
                cell_amt = ws.cell(row=row_idx, column=7, value=item["amount_before_tax"])
                cell_amt.number_format = "#,##0"
                cell_amt.alignment = Alignment(horizontal="right")

                # Thuế suất
                rate_val = f"{item['vat_rate'] * 100:.0f}%" if item["vat_rate"] is not None else "Khác"
                ws.cell(row=row_idx, column=8, value=rate_val).alignment = Alignment(horizontal="center")

                # Tiền thuế
                cell_vat = ws.cell(row=row_idx, column=9, value=item["vat_amount"])
                cell_vat.number_format = "#,##0"
                cell_vat.alignment = Alignment(horizontal="right")

                # Trạng thái khấu trừ
                deduct_str = "Có" if item["is_deductible"] else "Không"
                cell_ded = ws.cell(row=row_idx, column=10, value=deduct_str)
                cell_ded.alignment = Alignment(horizontal="center")
                if not item["is_deductible"]:
                    cell_ded.font = Font(name=font_family, size=10, bold=True, color="9C0006")

                # Thuế được khấu trừ
                cell_ded_vat = ws.cell(row=row_idx, column=11, value=item["deductible_vat_amount"])
                cell_ded_vat.number_format = "#,##0"
                cell_ded_vat.alignment = Alignment(horizontal="right")

                # Ghi chú / Cảnh báo
                note_val = "; ".join(item["warnings"]) if item["warnings"] else f"MST: {item['mst_status']}"
                ws.cell(row=row_idx, column=12, value=note_val)

                # Định dạng viền, phông chữ và nền cho dòng dữ liệu
                for col in range(1, 13):
                    c_cell = ws.cell(row=row_idx, column=col)
                    c_cell.border = border_cell
                    c_cell.font = current_font
                    if current_row_fill.fill_type:
                        c_cell.fill = current_row_fill

                # Cộng lũy kế
                grand_total_before_tax += item["amount_before_tax"]
                grand_total_vat += item["vat_amount"]
                grand_total_deductible += item["deductible_vat_amount"]

                row_idx += 1
                global_stt += 1

        # ── 5. Dòng Tổng cộng ──
        ws.row_dimensions[row_idx].height = 24
        ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=6)
        total_label_cell = ws.cell(row=row_idx, column=1, value="Tổng cộng hệ thống")
        total_label_cell.font = bold_text_font
        total_label_cell.alignment = Alignment(horizontal="right", vertical="center")
        
        # Apply borders cho phần merge
        for col in range(1, 7):
            ws.cell(row=row_idx, column=col).border = border_total

        # Điền các cột tính tổng
        total_amt_cell = ws.cell(row=row_idx, column=7, value=grand_total_before_tax)
        total_amt_cell.font = bold_text_font
        total_amt_cell.number_format = "#,##0"
        total_amt_cell.border = border_total

        # Cột thuế suất tổng không cần giá trị
        ws.cell(row=row_idx, column=8).border = border_total

        total_vat_cell = ws.cell(row=row_idx, column=9, value=grand_total_vat)
        total_vat_cell.font = bold_text_font
        total_vat_cell.number_format = "#,##0"
        total_vat_cell.border = border_total

        ws.cell(row=row_idx, column=10).border = border_total

        total_ded_cell = ws.cell(row=row_idx, column=11, value=grand_total_deductible)
        total_ded_cell.font = bold_text_font
        total_ded_cell.number_format = "#,##0"
        total_ded_cell.border = border_total

        # Ghi chú tổng
        total_note = f"Tổng số hóa đơn: {len(processed_invoices)}"
        total_note_cell = ws.cell(row=row_idx, column=12, value=total_note)
        total_note_cell.font = bold_text_font
        total_note_cell.border = border_total

        # ── 6. Khối chữ ký phê duyệt ──
        row_idx += 3
        ws.row_dimensions[row_idx].height = 18
        
        # Cột lập biểu
        ws.cell(row=row_idx, column=2, value="Người lập biểu").font = bold_text_font
        ws.cell(row=row_idx, column=2).alignment = Alignment(horizontal="center")
        ws.cell(row=row_idx+1, column=2, value="(Ký, ghi rõ họ tên)").font = Font(name=font_family, size=9, italic=True)
        ws.cell(row=row_idx+1, column=2).alignment = Alignment(horizontal="center")
        
        # Kế toán trưởng
        ws.cell(row=row_idx, column=6, value="Kế toán trưởng").font = bold_text_font
        ws.cell(row=row_idx, column=6).alignment = Alignment(horizontal="center")
        ws.cell(row=row_idx+1, column=6, value="(Ký, ghi rõ họ tên)").font = Font(name=font_family, size=9, italic=True)
        ws.cell(row=row_idx+1, column=6).alignment = Alignment(horizontal="center")
        
        # Giám đốc
        ws.cell(row=row_idx, column=10, value="Người đại diện theo pháp luật").font = bold_text_font
        ws.cell(row=row_idx, column=10).alignment = Alignment(horizontal="center")
        ws.cell(row=row_idx+1, column=10, value="(Ký, đóng dấu)").font = Font(name=font_family, size=9, italic=True)
        ws.cell(row=row_idx+1, column=10).alignment = Alignment(horizontal="center")

        # Freeze header dòng 7 để khi cuộn kế toán dễ đối chiếu
        ws.freeze_panes = "A8"

        # Xuất dữ liệu ra memory bytes
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
