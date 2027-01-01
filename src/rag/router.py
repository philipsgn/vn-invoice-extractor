# -*- coding: utf-8 -*-
"""
Intent Router
=============
Bộ định tuyến ý định câu hỏi người dùng:
1. (a) Hỏi số liệu / tổng hợp ("tháng này chi bao nhiêu", "top nhà cung cấp")
   → Chuyển hướng sang AnalyticsTools (SQL tham số hóa, tính toán tuyệt đối).
2. (b) Hỏi nội dung chứng từ / mặt hàng cụ thể ("mua những gì", "giá bút bi bao nhiêu")
   → Chuyển hướng sang LocalInvoiceVectorStore (Semantic Vector Search).
3. (c) Hỏi pháp lý, quy định thuế (TT 219, TT 78, điều kiện khấu trừ 20tr, học phí 0%)
   → Chuyển hướng sang Kho tri thức pháp luật thuế (Legal KB).
4. (d) Kết hợp (Hybrid): Kết hợp cả kết quả thống kê SQL và ngữ cảnh văn bản vector.
"""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("invoice_api.rag_router")


class IntentRouter:
    """
    Bộ phân loại ý định người dùng dựa trên phân tích ngôn ngữ tự nhiên tiếng Việt.
    """

    @classmethod
    def route_query(cls, query: str) -> Dict[str, Any]:
        """
        Phân tích câu hỏi và trả về intent cùng các tham số trích xuất được.
        """
        q = (query or "").lower().strip()

        # ── 0. PHÂN TÍCH INTENT AGENTIC AUDIT GRAPH (MULTI-STEP / READ-ONLY) ──
        explicit_audit_phrases = (
            "soát rủi ro",
            "rà soát tổng thể",
            "rà soát toàn diện",
            "kiểm toán kỳ",
            "báo cáo rà soát",
            "đủ điều kiện khóa kỳ",
            "khả năng khóa kỳ",
            "kiểm tra hạn mức",
            "vi phạm hạn mức",
            "trợ lý kiểm toán",
        )
        audit_domains = 0
        if any(k in q for k in ("thuế", "tiền mặt", "khấu trừ", "không dùng tiền mặt", "rule pack")):
            audit_domains += 1
        if any(k in q for k in ("hạn mức", "chính sách chi", "policy")):
            audit_domains += 1
        if any(k in q for k in ("sao kê", "ngân hàng", "đối soát", "chưa khớp")):
            audit_domains += 1
        if any(k in q for k in ("khóa kỳ", "đóng kỳ", "chốt kỳ", "checklist", "khóa sổ")):
            audit_domains += 1
        if any(p in q for p in explicit_audit_phrases) or audit_domains >= 2:
            return {
                "primary_intent": "AGENTIC_AUDIT",
                "sub_type": "MULTI_STEP_AUDIT_GRAPH",
                "params": {"query": query},
            }

        # ── 1. PHÂN TÍCH INTENT PHÁP LUẬT THUẾ (LEGAL COMPLIANCE) ──
        legal_keywords = [
            "thông tư 219", "tt 219", "thông tư 78", "tt 78", "nghị định 123", "nđ 123",
            "nghị định 70", "nđ 70", "luật 48", "nghị định 181", "nđ 181", "thông tư 69", "tt 69",
            "nghị định 320", "nđ 320", "thông tư 20", "tt 20", "luật 67",
            "nghị định 144", "nđ 144", "luật 108", "nghị định 254", "nđ 254", "thông tư 91", "tt 91",
            "điều 15", "điều 26", "điều 9", "khoản 13 điều 4", "khoản 13 điều 5",
            "không chịu thuế", "kct", "thuế suất 0%", "quy định ngưỡng", "cộng dồn", "trả chậm",
            "học phí", "đào tạo", "khấu trừ thuế", "điều kiện khấu trừ", "điều kiện để được khấu trừ",
            "sai sót hóa đơn", "hóa đơn điều chỉnh", "hóa đơn thay thế", "không dùng tiền mặt"
        ]
        list_markers = ["danh sách hóa đơn", "danh sách các hóa đơn", "các hóa đơn", "những hóa đơn", "hóa đơn nào"]
        if any(kw in q for kw in legal_keywords):
            # Nếu người dùng hỏi điều khoản/nguyên tắc (không phải xin danh sách hóa đơn cụ thể)
            if not any(a in q for a in list_markers):
                return {
                    "primary_intent": "LEGAL_COMPLIANCE",
                    "sub_type": "STATUTORY_LAW",
                    "params": {"query": query},
                }

        # ── 2. PHÂN TÍCH INTENT ANALYTICS (SQL) ──
        # Check top nhà cung cấp
        if re.search(r"top\s*(\d+)?\s*(nhà cung cấp|ncc|đối tác)", q) or any(p in q for p in ["nhà cung cấp nhiều nhất", "mua của ai nhiều nhất", "nhà cung cấp lớn nhất", "nhà cung cấp nào nhiều nhất", "top ncc"]):
            m = re.search(r"top\s*(\d+)", q)
            limit = int(m.group(1)) if m else 5
            return {
                "primary_intent": "ANALYTICS_SQL",
                "sub_type": "TOP_VENDORS",
                "params": {"limit": limit},
            }

        # Check truy vấn lọc giá trị tường minh (từ/trên 20 triệu hoặc từ/trên 5 triệu) — tách bạch với điều kiện tuân thủ pháp lý
        amount_filter = re.search(r"\b(từ|trên)\s+(\d{1,9})\s*(?:triệu|tr)\b", q)
        if "hóa đơn" in q and amount_filter:
            return {
                "primary_intent": "ANALYTICS_SQL",
                "sub_type": "LARGE_INVOICES_BY_AMOUNT",
                "params": {
                    "threshold": int(amount_filter.group(2)) * 1_000_000,
                    "inclusive": amount_filter.group(1) == "từ",
                },
            }

        # Check truy vấn hóa đơn cần chứng từ thanh toán không dùng tiền mặt (theo Rule Pack theo ngày & cộng dồn)
        if any(p in q for p in [
            "không dùng tiền mặt", "chứng từ thanh toán", "cần chuyển khoản",
            "cần ủy nhiệm chi", "bắt buộc chuyển khoản", "đủ điều kiện khấu trừ",
            "hóa đơn lớn", "cần unc"
        ]):
            return {
                "primary_intent": "ANALYTICS_SQL",
                "sub_type": "NON_CASH_REQUIRED_INVOICES",
                "params": {},
            }

        # Check hóa đơn chưa khớp ngân hàng
        if any(p in q for p in ["chưa khớp", "chưa thanh toán", "chưa đối soát", "chưa có unc", "chưa có sao kê", "unmatched"]):
            return {
                "primary_intent": "ANALYTICS_SQL",
                "sub_type": "UNMATCHED_INVOICES",
                "params": {},
            }

        # Check tổng chi tiêu / tổng giá trị / số lượng hóa đơn / tiền trước thuế / vat
        if any(p in q for p in [
            "chi bao nhiêu", "tổng chi", "tổng tiền", "tổng giá trị",
            "tổng số hóa đơn", "bao nhiêu hóa đơn", "số lượng hóa đơn",
            "tổng hóa đơn", "tổng thanh toán", "tổng cộng",
            "tổng số chứng từ", "bao nhiêu chứng từ",
            "hết bao nhiêu", "chi tiêu", "chi phí", "bao nhiêu tiền",
            "tiền trước thuế", "tiền thuế",
        ]):
            m_month = re.search(r"tháng\s*(\d{1,2})", q)
            m_year = re.search(r"năm\s*(\d{4})", q)
            month = int(m_month.group(1)) if m_month else None
            year = int(m_year.group(1)) if m_year else None
            return {
                "primary_intent": "ANALYTICS_SQL",
                "sub_type": "TOTAL_EXPENSE",
                "params": {"month": month, "year": year},
            }

        # Fallback legal keyword check
        if any(kw in q for kw in legal_keywords):
            return {
                "primary_intent": "LEGAL_COMPLIANCE",
                "sub_type": "STATUTORY_LAW",
                "params": {"query": query},
            }

        # ── 3. NỘI DUNG TÀI LIỆU CỤ THỂ (CONTENT VECTOR) ──
        return {
            "primary_intent": "CONTENT_VECTOR",
            "sub_type": "DOCUMENT_SEARCH",
            "params": {"query": query},
        }
