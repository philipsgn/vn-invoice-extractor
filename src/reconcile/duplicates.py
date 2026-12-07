# -*- coding: utf-8 -*-
"""
Layer 2: Duplicate & Near-Duplicate Invoice Detection
- Exact duplicate: SHA256(seller_mst + invoice_number + invoice_date + total_amount_vnd)
- Near-duplicate: Same seller_mst, total amount within ±5%, and invoice dates within 14 days
"""
import hashlib
from datetime import datetime
from decimal import Decimal
from typing import Dict, Any, List, Optional, Tuple
from src.database import get_db_cursor
from src.reconcile.internal_checks import to_decimal_vnd

class DuplicateDetector:
    @staticmethod
    def compute_exact_hash(seller_mst: str, invoice_number: str, invoice_date: str, total_amount: Any) -> str:
        """
        Computes deterministic SHA256 hash representing unique business invoice identity.
        Uses exact integer Dong representation.
        """
        clean_mst = str(seller_mst or "").replace("-", "").replace(" ", "").strip().upper()
        clean_no = str(invoice_number or "").replace(" ", "").strip().lstrip("0")
        clean_date = str(invoice_date or "").strip()[:10]
        total_vnd = int(to_decimal_vnd(total_amount))
        
        raw_key = f"{clean_mst}|{clean_no}|{clean_date}|{total_vnd}"
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    @classmethod
    def check_duplicates(
        cls,
        workspace_id: str,
        document_id: str,
        seller_mst: str,
        invoice_number: str,
        invoice_date: str,
        total_amount: Any
    ) -> Dict[str, Any]:
        """
        Checks for exact duplicates and near-duplicate candidates within the workspace.
        Returns check result dictionary.
        """
        exact_hash = cls.compute_exact_hash(seller_mst, invoice_number, invoice_date, total_amount)
        current_amount_vnd = int(to_decimal_vnd(total_amount))
        clean_mst = str(seller_mst or "").replace("-", "").replace(" ", "").strip().upper()
        
        with get_db_cursor(commit=False) as cur:
            # 1. Check Exact Duplicate via reconciliations exact_duplicate_hash or documents/extractions
            cur.execute("""
                SELECT d.id as doc_id, d.filename, e.invoice_number, e.invoice_date, e.total_amount, e.vendor_tax_id
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.id != ? AND d.deleted_at IS NULL
            """, (workspace_id, document_id))
            all_other_docs = [dict(r) for r in cur.fetchall()]

        exact_matches = []
        near_matches = []

        for other in all_other_docs:
            other_mst = str(other.get("vendor_tax_id") or "").replace("-", "").replace(" ", "").strip().upper()
            other_hash = cls.compute_exact_hash(
                other_mst,
                other.get("invoice_number", ""),
                other.get("invoice_date", ""),
                other.get("total_amount", 0)
            )

            if other_hash == exact_hash:
                exact_matches.append(other)
                continue

            # Check Near-Duplicate: Same MST, amount within ±5%, date close
            if clean_mst and other_mst and clean_mst == other_mst:
                other_amount_vnd = int(to_decimal_vnd(other.get("total_amount")))
                if current_amount_vnd > 0 and other_amount_vnd > 0:
                    diff_ratio = abs(current_amount_vnd - other_amount_vnd) / max(current_amount_vnd, other_amount_vnd)
                    if diff_ratio <= 0.05: # Within ±5%
                        days_diff = cls._calculate_days_diff(invoice_date, other.get("invoice_date"))
                        if days_diff is None or days_diff <= 14: # Within 14 days
                            near_matches.append({
                                "doc_id": other["doc_id"],
                                "filename": other["filename"],
                                "invoice_number": other["invoice_number"],
                                "total_amount": other_amount_vnd,
                                "diff_ratio_pct": round(diff_ratio * 100, 1),
                                "days_diff": days_diff
                            })

        # Assemble Output Rule Results
        if exact_matches:
            match_doc = exact_matches[0]
            return {
                "rule_id": "RULE_DUP_EXACT",
                "rule_name": "Phat_Hien_Trung_Lap_Tuyet_Doi",
                "category": "Deterministic",
                "status": "FAIL",
                "severity": "error",
                "message": f"Phát hiện trùng lặp 100% với tài liệu '{match_doc['filename']}' (Cùng MST {clean_mst}, Số HĐ #{match_doc['invoice_number']} và Tổng tiền {current_amount_vnd:,.0f}đ).",
                "details": {
                    "is_exact_duplicate": True,
                    "exact_hash": exact_hash,
                    "matched_doc_id": match_doc["doc_id"],
                    "matched_filename": match_doc["filename"]
                }
            }
        elif near_matches:
            top_near = near_matches[0]
            return {
                "rule_id": "RULE_DUP_NEAR",
                "rule_name": "Nghi_Van_Trung_Lap_Hoa_Don",
                "category": "Semantic",
                "status": "WARNING",
                "severity": "warning",
                "message": f"Nghi vấn trùng lặp: Cùng đơn vị bán (MST {clean_mst}), số tiền chênh lệch chỉ ±{top_near['diff_ratio_pct']}% ({top_near['total_amount']:,.0f}đ vs {current_amount_vnd:,.0f}đ) với chứng từ '{top_near['filename']}'.",
                "details": {
                    "is_near_duplicate": True,
                    "near_candidates": near_matches
                }
            }
        else:
            return {
                "rule_id": "RULE_DUP_CLEAN",
                "rule_name": "Kiem_Tra_Duy_Nhat",
                "category": "Deterministic",
                "status": "PASS",
                "severity": "info",
                "message": "Không phát hiện trùng lặp. Hóa đơn là duy nhất trong workspace.",
                "details": {"exact_hash": exact_hash}
            }

    @staticmethod
    def _calculate_days_diff(date_str1: Optional[str], date_str2: Optional[str]) -> Optional[int]:
        """Calculates absolute day difference between two dates."""
        if not date_str1 or not date_str2:
            return None
        formats = ["%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"]
        d1, d2 = None, None
        for fmt in formats:
            try:
                if not d1:
                    d1 = datetime.strptime(str(date_str1)[:10], fmt)
            except ValueError:
                pass
            try:
                if not d2:
                    d2 = datetime.strptime(str(date_str2)[:10], fmt)
            except ValueError:
                pass
        if d1 and d2:
            return abs((d1 - d2).days)
        return None

    @classmethod
    def check_duplicate_payments(
        cls,
        workspace_id: str,
        *,
        bank_transaction_id: Optional[str] = None,
        reference_no: str = "",
        amount: Any = 0,
        transaction_date: str = "",
        counterpart_account: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        """
        Detects duplicate or suspicious near-duplicate bank/UNC payments strictly within `workspace_id`:
        - FAIL (`EXACT_REFERENCE_AMOUNT`): matching non-empty `reference_no` and exact integer VND `amount`.
        - WARNING (`NEAR_DUPLICATE_PAYMENT`): same `amount`, within <= 3 days, matching `counterpart_account` or `description`.
        """
        amt_vnd = int(to_decimal_vnd(amount))
        clean_ref = str(reference_no or "").strip().upper()
        clean_acct = str(counterpart_account or "").replace(" ", "").strip().upper()
        clean_desc = " ".join(str(description or "").lower().split())

        if amt_vnd <= 0:
            return {
                "rule_id": "RULE_DUP_PAY_CLEAN",
                "rule_name": "Kiem_Tra_Chi_Trung_Thanh_Toan",
                "category": "Deterministic",
                "status": "PASS",
                "match_type": None,
                "matched_transactions": [],
                "message": "Không phát hiện thanh toán trùng trong workspace.",
                "details": {},
            }

        with get_db_cursor(commit=False) as cur:
            cur.execute(
                """
                SELECT id, document_id, transaction_date, amount, description, reference_no, counterpart_account
                FROM bank_transactions
                WHERE workspace_id = ?
                """,
                (workspace_id,),
            )
            rows = [dict(r) for r in cur.fetchall()]

        exact_hits: List[Dict[str, Any]] = []
        near_hits: List[Dict[str, Any]] = []

        for row in rows:
            if bank_transaction_id and row["id"] == bank_transaction_id:
                continue
            row_amt = int(to_decimal_vnd(row.get("amount")))
            if row_amt != amt_vnd:
                continue

            row_ref = str(row.get("reference_no") or "").strip().upper()
            if clean_ref and row_ref and clean_ref == row_ref:
                exact_hits.append(row)
                continue

            days_diff = cls._calculate_days_diff(transaction_date, row.get("transaction_date"))
            if days_diff is not None and days_diff <= 3:
                row_acct = str(row.get("counterpart_account") or "").replace(" ", "").strip().upper()
                row_desc = " ".join(str(row.get("description") or "").lower().split())
                same_acct = bool(clean_acct and row_acct and clean_acct == row_acct)
                same_desc = bool(clean_desc and row_desc and clean_desc == row_desc)
                if same_acct or same_desc:
                    near_hits.append(row)

        if exact_hits:
            return {
                "rule_id": "RULE_DUP_PAY_EXACT",
                "rule_name": "Kiem_Tra_Chi_Trung_Thanh_Toan",
                "category": "Deterministic",
                "status": "FAIL",
                "match_type": "EXACT_REFERENCE_AMOUNT",
                "matched_transactions": exact_hits,
                "message": f"Phát hiện chi trùng giao dịch cùng mã tham chiếu {clean_ref} và số tiền {amt_vnd:,}đ.",
                "details": {"matched_tx_ids": [h["id"] for h in exact_hits], "match_type": "EXACT_REFERENCE_AMOUNT"},
            }
        if near_hits:
            return {
                "rule_id": "RULE_DUP_PAY_NEAR",
                "rule_name": "Kiem_Tra_Chi_Trung_Thanh_Toan",
                "category": "Deterministic",
                "status": "WARNING",
                "match_type": "NEAR_DUPLICATE_PAYMENT",
                "matched_transactions": near_hits,
                "message": f"Cảnh báo nghi vấn thanh toán trùng: cùng số tiền {amt_vnd:,}đ và đối tác/nội dung trong vòng 3 ngày.",
                "details": {"matched_tx_ids": [h["id"] for h in near_hits], "match_type": "NEAR_DUPLICATE_PAYMENT"},
            }
        return {
            "rule_id": "RULE_DUP_PAY_CLEAN",
            "rule_name": "Kiem_Tra_Chi_Trung_Thanh_Toan",
            "category": "Deterministic",
            "status": "PASS",
            "match_type": None,
            "matched_transactions": [],
            "message": "Không phát hiện thanh toán trùng trong workspace.",
            "details": {},
        }
