# -*- coding: utf-8 -*-
"""
Analytics SQL Tools
===================
Động cơ tính toán tổng hợp số liệu tài chính xác thực 100% bằng SQL tham số hóa.
Tuân thủ nghiêm ngặt nguyên tắc Zero Trust Data:
- LLM KHÔNG BAO GIỜ tự cộng trừ nhân chia hoặc suy đoán số liệu.
- Mọi phép tính tổng, trung bình, phân nhóm theo tháng hay top nhà cung cấp
  được thực thi trực tiếp trên SQLite WAL qua các truy vấn tham số hóa (Parameterized SQL).
- Kết quả trả về gồm số liệu chuẩn, bảng markdown và danh sách trích dẫn (citations).
"""

import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from src.database import get_db_cursor

logger = logging.getLogger("invoice_api.analytics_tools")


def _format_vnd(val: Any) -> str:
    try:
        f = float(val or 0)
        return f"{f:,.0f} VNĐ"
    except Exception:
        return f"{val} VNĐ"


class AnalyticsTools:
    """
    Công cụ chạy các truy vấn thống kê tài chính chính xác tuyệt đối.
    """

    @classmethod
    def get_total_expense(
        cls,
        workspace_id: str,
        month: Optional[int] = None,
        year: Optional[int] = None,
        folder_id: Optional[str] = None,
        document_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Tính tổng chi tiêu (tiền trước thuế, tiền thuế VAT, tổng thanh toán).
        """
        with get_db_cursor(commit=False) as cur:
            source_sql = """
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.deleted_at IS NULL AND d.doc_type != 'bank_statement'
            """
            params: List[Any] = [workspace_id]

            if folder_id:
                source_sql += " AND d.folder_id = ?"
                params.append(folder_id)

            if document_id is not None:
                source_sql += " AND d.id = ?"
                params.append(document_id)

            if month and year:
                m_str = f"{year:04d}-{month:02d}%"
                source_sql += " AND e.invoice_date LIKE ?"
                params.append(m_str)
            elif year:
                y_str = f"{year:04d}%"
                source_sql += " AND e.invoice_date LIKE ?"
                params.append(y_str)

            cur.execute("""
                SELECT COUNT(DISTINCT d.id) as doc_count,
                       COALESCE(SUM(e.net_amount), 0) as total_net,
                       COALESCE(SUM(e.vat_amount), 0) as total_vat,
                       COALESCE(SUM(e.total_amount), 0) as total_amount
            """ + source_sql, tuple(params))
            row = cur.fetchone()
            doc_count = row["doc_count"]
            total_net = float(row["total_net"])
            total_vat = float(row["total_vat"])
            total_amt = float(row["total_amount"])

            # Lấy danh sách tài liệu tham chiếu (citations)
            cur.execute("""
                SELECT d.id as doc_id, e.invoice_number, e.invoice_date, e.vendor_name, e.total_amount
            """ + source_sql + " ORDER BY e.total_amount DESC LIMIT 5", tuple(params))
            top_docs = [dict(r) for r in cur.fetchall()]

        time_desc = f"tháng {month:02d}/{year}" if (month and year) else (f"năm {year}" if year else "toàn bộ kỳ kế toán")
        narrative = (
            f"Tổng chi phí mua sắm {time_desc} ghi nhận từ **{doc_count} hóa đơn** là **{_format_vnd(total_amt)}** "
            f"(Trong đó: Tiền hàng chưa thuế: {_format_vnd(total_net)}, Tiền thuế GTGT: {_format_vnd(total_vat)})."
        )

        citations = [
            {
                "document_id": d["doc_id"],
                "invoice_number": d["invoice_number"],
                "vendor_name": d["vendor_name"],
                "total_amount": float(d["total_amount"]),
                "page": 1,
                "field": "total_amount",
                "label": f"HĐ #{d['invoice_number']} · {d['vendor_name']} ({_format_vnd(d['total_amount'])})"
            }
            for d in top_docs
        ]

        return {
            "query_type": "TOTAL_EXPENSE",
            "time_scope": time_desc,
            "document_count": doc_count,
            "total_net": total_net,
            "total_vat": total_vat,
            "total_amount": total_amt,
            "narrative": narrative,
            "citations": citations,
        }

    @classmethod
    def get_top_vendors(cls, workspace_id: str, limit: int = 5) -> Dict[str, Any]:
        """
        Tìm top các nhà cung cấp có doanh số chi tiêu cao nhất.
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT e.vendor_name, e.vendor_tax_id,
                       COUNT(DISTINCT d.id) as invoice_count,
                       COALESCE(SUM(e.total_amount), 0) as total_spending,
                       MIN(d.id) as sample_doc_id,
                       MIN(e.invoice_number) as sample_inv_no
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.deleted_at IS NULL AND d.doc_type != 'bank_statement'
                GROUP BY e.vendor_tax_id, e.vendor_name
                ORDER BY total_spending DESC
                LIMIT ?
            """, (workspace_id, limit))
            rows = [dict(r) for r in cur.fetchall()]

        if not rows:
            return {
                "query_type": "TOP_VENDORS",
                "items": [],
                "narrative": "Không tìm thấy dữ liệu nhà cung cấp trong workspace.",
                "citations": []
            }

        table_rows = []
        citations = []
        for idx, r in enumerate(rows, start=1):
            name = r["vendor_name"] or "Chưa xác định"
            mst = r["vendor_tax_id"] or "N/A"
            spend = float(r["total_spending"])
            count = r["invoice_count"]
            table_rows.append(f"| {idx} | **{name}** | `{mst}` | {count} | **{_format_vnd(spend)}** |")
            citations.append({
                "document_id": r["sample_doc_id"],
                "invoice_number": r["sample_inv_no"],
                "vendor_name": name,
                "total_amount": spend,
                "page": 1,
                "field": "vendor_tax_id",
                "label": f"Top {idx}: {name} (MST: {mst})"
            })

        md_table = (
            "| STT | Nhà Cung Cấp | Mã Số Thuế | Số HĐ | Tổng Chi Phí |\n"
            "|---|---|---|:---:|---:|\n" + "\n".join(table_rows)
        )
        narrative = f"Danh sách **Top {len(rows)} nhà cung cấp** có giá trị giao dịch lớn nhất trong workspace:\n\n{md_table}"

        return {
            "query_type": "TOP_VENDORS",
            "items": rows,
            "narrative": narrative,
            "citations": citations,
        }

    @classmethod
    def get_large_invoices_tt219(cls, workspace_id: str, threshold: float, inclusive: bool = True) -> Dict[str, Any]:
        """
        Lọc danh sách hóa đơn theo giá trị tối thiểu tường minh (ví dụ >= 20 triệu hoặc >= 5 triệu),
        đồng thời gắn trạng thái đánh giá Rule Pack 2026 theo ngày phát sinh.
        """
        from src.rules.rule_pack import evaluate_workspace_same_day_non_cash

        comparator = ">=" if inclusive else ">"
        amount_label = f"từ {_format_vnd(threshold)} trở lên" if inclusive else f"trên {_format_vnd(threshold)}"
        with get_db_cursor(commit=False) as cur:
            cur.execute(f"""
                SELECT d.id as doc_id, e.invoice_number, e.invoice_date,
                       e.vendor_name, e.vendor_tax_id, e.total_amount,
                       r.reconcile_status, r.bank_amount, r.is_tt219_cleared
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                LEFT JOIN reconciliations r ON d.id = r.document_id
                WHERE d.workspace_id = ? AND d.deleted_at IS NULL
                  AND COALESCE(d.doc_type, '') NOT IN ('docx_knowledge', 'pdf_knowledge', 'bank_statement')
                  AND UPPER(e.invoice_type) IN ('HOA_DON_GTGT', 'HOA_DON_BAN_HANG', 'HOA_DON_XML', 'GTGT', 'BAN_HANG')
                  AND e.total_amount {comparator} ?
                ORDER BY e.total_amount DESC
            """, (workspace_id, threshold))
            rows = [dict(r) for r in cur.fetchall()]

        if not rows:
            return {
                "query_type": "LARGE_INVOICES_BY_AMOUNT",
                "threshold_vnd": threshold,
                "count": 0,
                "items": [],
                "narrative": f"Không có hóa đơn nào có giá trị {amount_label}.",
                "citations": []
            }

        table_rows = []
        citations = []
        for idx, r in enumerate(rows, start=1):
            inv_no = r["invoice_number"] or "N/A"
            v_name = r["vendor_name"] or "NCC"
            amt = float(r["total_amount"])
            rule_res = evaluate_workspace_same_day_non_cash(workspace_id, r["doc_id"])
            r["rule_status"] = rule_res.get("status")
            r["rule_threshold_vnd"] = rule_res.get("threshold_vnd")
            r["rule_legal_basis"] = rule_res.get("legal_basis")
            r["requires_non_cash"] = rule_res.get("requires_non_cash")
            r["non_cash_verified"] = rule_res.get("non_cash_verified")

            if rule_res.get("status") == "PASS":
                rec_badge = "✅ Đã xác minh chứng từ" if rule_res.get("non_cash_verified") else "Không phát sinh yêu cầu chứng từ"
            elif rule_res.get("status") == "NEEDS_REVIEW":
                rec_badge = "🟡 Cần rà soát ngày"
            else:
                rec_badge = "⚠️ Cần chứng từ không dùng tiền mặt"

            table_rows.append(f"| {idx} | #{inv_no} | {r.get('invoice_date','')} | {v_name} | **{_format_vnd(amt)}** | {rec_badge} |")
            citations.append({
                "document_id": r["doc_id"],
                "invoice_number": inv_no,
                "vendor_name": v_name,
                "total_amount": amt,
                "page": 1,
                "field": "total_amount",
                "label": f"HĐ #{inv_no} · {_format_vnd(amt)} ({rec_badge})"
            })

        md_table = (
            "| STT | Số HĐ | Ngày HĐ | Người Bán | Tổng Tiền | Trạng Thái Tuân Thủ |\n"
            "|---|---|---|---|---:|:---:|\n" + "\n".join(table_rows)
        )
        narrative = (
            f"Tìm thấy **{len(rows)} hóa đơn** có giá trị {amount_label} "
            f"(lọc theo ngưỡng số tiền; mỗi hóa đơn được đối chiếu theo phiên bản luật tương ứng với ngày lập):\n\n{md_table}"
        )

        return {
            "query_type": "LARGE_INVOICES_BY_AMOUNT",
            "threshold_vnd": threshold,
            "count": len(rows),
            "items": rows,
            "narrative": narrative,
            "citations": citations,
        }

    get_invoices_above_amount = get_large_invoices_tt219

    @classmethod
    def get_non_cash_required_invoices(cls, workspace_id: str) -> Dict[str, Any]:
        """
        Lấy danh sách hóa đơn cần chứng từ thanh toán không dùng tiền mặt hoặc cần rà soát ngày
        theo Regulation-Aware Rule Pack 2026 (20tr trước 01/07/2025; 5tr & cộng dồn từ 01/07/2025).
        """
        from src.rules.rule_pack import evaluate_workspace_same_day_non_cash

        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT d.id as doc_id, e.invoice_number, e.invoice_date,
                       e.vendor_name, e.vendor_tax_id, e.total_amount,
                       r.reconcile_status, r.bank_amount, r.is_tt219_cleared
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                LEFT JOIN reconciliations r ON d.id = r.document_id
                WHERE d.workspace_id = ? AND d.deleted_at IS NULL
                  AND COALESCE(d.doc_type, '') NOT IN ('docx_knowledge', 'pdf_knowledge', 'bank_statement')
                  AND UPPER(e.invoice_type) IN ('HOA_DON_GTGT', 'HOA_DON_BAN_HANG', 'HOA_DON_XML', 'GTGT', 'BAN_HANG')
                ORDER BY COALESCE(e.total_amount, 0) DESC
            """, (workspace_id,))
            candidates = [dict(r) for r in cur.fetchall()]

        flagged = []
        table_rows = []
        citations = []
        for r in candidates:
            rule_res = evaluate_workspace_same_day_non_cash(workspace_id, r["doc_id"])
            if not rule_res.get("requires_non_cash") and rule_res.get("status") != "NEEDS_REVIEW":
                continue

            r["rule_status"] = rule_res.get("status")
            r["rule_trigger"] = rule_res.get("trigger")
            r["rule_threshold_vnd"] = rule_res.get("threshold_vnd")
            r["rule_legal_basis"] = rule_res.get("legal_basis")
            r["requires_non_cash"] = rule_res.get("requires_non_cash")
            r["non_cash_verified"] = rule_res.get("non_cash_verified")
            flagged.append(r)

            idx = len(flagged)
            inv_no = r["invoice_number"] or "N/A"
            v_name = r["vendor_name"] or "NCC"
            amt = float(r["total_amount"] or 0)
            thresh_lbl = _format_vnd(rule_res["threshold_vnd"]) if rule_res.get("threshold_vnd") else "Cần xác định ngày"
            if rule_res.get("trigger") == "SAME_DAY_AGGREGATE":
                thresh_lbl += " (Cộng dồn cùng ngày)"

            if rule_res.get("status") == "PASS":
                rec_badge = "✅ Đã có chứng từ CK"
            elif rule_res.get("status") == "NEEDS_REVIEW":
                rec_badge = "🟡 Thiếu ngày / rà soát"
            else:
                rec_badge = "⚠️ Cần chứng từ không dùng tiền mặt"

            table_rows.append(
                f"| {idx} | #{inv_no} | {r.get('invoice_date') or 'N/A'} | {v_name} | **{_format_vnd(amt)}** | {thresh_lbl} | {rec_badge} |"
            )
            citations.append({
                "document_id": r["doc_id"],
                "invoice_number": inv_no,
                "vendor_name": v_name,
                "total_amount": amt,
                "page": 1,
                "field": "total_amount",
                "label": f"HĐ #{inv_no} · {_format_vnd(amt)} ({thresh_lbl})"
            })

        if not flagged:
            return {
                "query_type": "NON_CASH_REQUIRED_INVOICES",
                "count": 0,
                "items": [],
                "narrative": "Hiện không có hóa đơn nào trong workspace chạm ngưỡng bắt buộc thanh toán không dùng tiền mặt hoặc thiếu ngày cần rà soát.",
                "citations": []
            }

        md_table = (
            "| STT | Số HĐ | Ngày HĐ | Người Bán | Tổng Tiền | Ngưỡng áp dụng | Trạng Thái |\n"
            "|---|---|---|---|---:|---|:---:|\n" + "\n".join(table_rows)
        )
        narrative = (
            f"Tìm thấy **{len(flagged)} hóa đơn** thuộc diện bắt buộc có chứng từ thanh toán không dùng tiền mặt "
            f"(hoặc thiếu ngày lập cần rà soát) theo Rule Pack 2026 (20tr trước 01/07/2025; 5tr & cộng dồn cùng ngày từ 01/07/2025):\n\n{md_table}"
        )

        return {
            "query_type": "NON_CASH_REQUIRED_INVOICES",
            "count": len(flagged),
            "items": flagged,
            "narrative": narrative,
            "citations": citations,
        }

    @classmethod
    def get_unmatched_invoices(cls, workspace_id: str) -> Dict[str, Any]:
        """
        Lấy danh sách các hóa đơn chưa khớp sao kê ngân hàng.
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT d.id as doc_id, e.invoice_number, e.invoice_date,
                       e.vendor_name, e.vendor_tax_id, e.total_amount
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                LEFT JOIN reconciliations r ON d.id = r.document_id
                WHERE d.workspace_id = ? AND d.deleted_at IS NULL AND (r.reconcile_status = 'unmatched' OR r.reconcile_status IS NULL)
                ORDER BY e.total_amount DESC
            """, (workspace_id,))
            rows = [dict(r) for r in cur.fetchall()]

        count = len(rows)
        total_unmatched = sum(float(r["total_amount"]) for r in rows)
        
        table_rows = []
        for idx, r in enumerate(rows, start=1):
            inv_no = r["invoice_number"] or "N/A"
            v_name = r["vendor_name"] or "NCC"
            amt = float(r["total_amount"])
            table_rows.append(f"| {idx} | #{inv_no} | {r.get('invoice_date','')} | {v_name} | **{_format_vnd(amt)}** | ⚠️ Chưa khớp |")

        md_table = (
            "| STT | Số HĐ | Ngày HĐ | Người Bán | Tổng Tiền | Trạng Thái |\n"
            "|---|---|---|---|---:|:---:|\n" + "\n".join(table_rows)
        )

        narrative = (
            f"Hiện tại có **{count} hóa đơn** chưa được khớp nối với chứng từ ngân hàng "
            f"với tổng giá trị chưa giải tỏa đối soát là **{_format_vnd(total_unmatched)}**:\n\n{md_table}"
        )

        citations = [
            {
                "document_id": r["doc_id"],
                "invoice_number": r["invoice_number"],
                "vendor_name": r["vendor_name"],
                "total_amount": float(r["total_amount"]),
                "page": 1,
                "field": "total_amount",
                "label": f"Chưa khớp: HĐ #{r['invoice_number']} · {_format_vnd(r['total_amount'])}"
            }
            for r in rows[:5]
        ]

        return {
            "query_type": "UNMATCHED_INVOICES",
            "count": count,
            "total_unmatched_amount": total_unmatched,
            "narrative": narrative,
            "citations": citations,
        }
