# -*- coding: utf-8 -*-
"""
Raw CSV Exporter
================
Xuất dữ liệu hóa đơn chi tiết dạng CSV phẳng (UTF-8 with BOM / utf-8-sig).
Tương thích hoàn hảo với Microsoft Excel tiếng Việt trên Windows.
"""

import csv
import io
import logging
import math
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger("invoice_api.csv_exporter")


class CSVExporter:
    """
    Xuất dữ liệu hóa đơn và chi tiết dòng hàng ra định dạng CSV UTF-8-SIG.
    """

    COLUMNS = [
        ("Mã tài liệu", "document_id"),
        ("Ký hiệu hóa đơn", "series"),
        ("Số hóa đơn", "number"),
        ("Ngày lập HĐ", "date"),
        ("MST Người bán", "vendor_tax_id"),
        ("Tên người bán", "vendor_name"),
        ("Địa chỉ người bán", "vendor_address"),
        ("MST Người mua", "buyer_tax_id"),
        ("Tên người mua", "buyer_name"),
        ("STT dòng", "line_no"),
        ("Tên hàng hóa / dịch vụ", "item_name"),
        ("Đơn vị tính", "unit"),
        ("Số lượng", "quantity"),
        ("Đơn giá", "unit_price"),
        ("Thành tiền chưa thuế", "item_amount"),
        ("Thuế suất (%)", "vat_rate"),
        ("Tiền thuế GTGT dòng", "item_vat_amount"),
        ("Tổng tiền chưa thuế HĐ", "subtotal"),
        ("Tổng tiền thuế GTGT HĐ", "vat_amount"),
        ("Tổng tiền thanh toán HĐ", "total_amount"),
        ("Tài khoản Nợ", "debit_account"),
        ("Tài khoản Có", "credit_account"),
        ("Trạng thái duyệt", "approval_status"),
        ("Đối soát ngân hàng", "reconcile_status"),
    ]

    def export_csv(self, invoices: List[dict]) -> bytes:
        """
        Xuất danh sách hóa đơn → CSV bytes (utf-8-sig).
        """
        output = io.StringIO()
        writer = csv.writer(output, delimiter=",", quoting=csv.QUOTE_MINIMAL)

        # Header row
        writer.writerow([col[0] for col in self.COLUMNS])

        for inv in invoices:
            rows = self._invoice_to_flat_rows(inv)
            for r in rows:
                writer.writerow([r.get(col[1], "") for col in self.COLUMNS])

        # Return utf-8-sig encoded bytes
        return output.getvalue().encode("utf-8-sig")

    def _invoice_to_flat_rows(self, inv: dict) -> List[Dict[str, Any]]:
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

        subtotal = parse_amt(get("total_amount_before_tax") or get("net_amount"))
        vat_amount = parse_amt(get("vat_amount"))
        total_amount = parse_amt(get("total_amount") or (subtotal + vat_amount))

        base = {
            "document_id": str(get("document_id") or get("id") or ""),
            "series": str(get("invoice_serial") or get("invoice_series") or ""),
            "number": str(get("invoice_number") or ""),
            "date": str(get("invoice_date_display") or get("invoice_date") or ""),
            "vendor_tax_id": str(get("seller_mst") or get("vendor_tax_id") or ""),
            "vendor_name": str(get("seller_name") or get("vendor_name") or ""),
            "vendor_address": str(get("vendor_address") or ""),
            "buyer_tax_id": str(get("buyer_tax_id") or ""),
            "buyer_name": str(get("buyer_name") or ""),
            "subtotal": subtotal,
            "vat_amount": vat_amount,
            "total_amount": total_amount,
            "debit_account": str(get("accounting_debit") or "642"),
            "credit_account": str(get("accounting_credit") or "331"),
            "approval_status": str(get("status") or get("doc_status") or "approved"),
            "reconcile_status": str(get("reconcile_status") or "unmatched"),
        }

        line_items = inv.get("line_items", [])
        if not line_items:
            # Summary single row
            r = dict(base)
            r.update({
                "line_no": 1,
                "item_name": f"{base['vendor_name']} — Mua hàng hóa, dịch vụ" if base["vendor_name"] else "Chi phí hàng hóa, dịch vụ",
                "unit": "",
                "quantity": 1,
                "unit_price": subtotal,
                "item_amount": subtotal,
                "vat_rate": str(get("vat_rate") or ""),
                "item_vat_amount": vat_amount,
            })
            return [r]

        rows = []
        for idx, item in enumerate(line_items, start=1):
            qty = parse_amt(item.get("quantity", 1))
            u_price = parse_amt(item.get("unit_price", 0))
            amt = parse_amt(item.get("total_amount") or item.get("total_before_tax") or (qty * u_price))
            item_vat = parse_amt(item.get("vat_amount", 0))

            r = dict(base)
            r.update({
                "line_no": idx,
                "item_name": str(item.get("name") or item.get("description") or ""),
                "unit": str(item.get("unit") or ""),
                "quantity": qty,
                "unit_price": u_price,
                "item_amount": amt,
                "vat_rate": str(item.get("vat_rate") or get("vat_rate") or ""),
                "item_vat_amount": item_vat,
            })
            rows.append(r)

        return rows
