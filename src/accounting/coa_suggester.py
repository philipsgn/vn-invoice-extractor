# -*- coding: utf-8 -*-
"""
Workspace Chart-of-Accounts (CoA) Suggester (P1.3 — Roadmap 2027).

Replaces blind hardcoded `642`/`331` defaults with explainable, workspace-isolated
debit/credit suggestions backed by approved `vendor_account_rules` and conservative
TT133/TT200 heuristics. Abstains (`status="ABSTAIN"`) when evidence is insufficient.
"""

import json
import uuid
from typing import Any, Dict, List, Optional, Tuple

from src.database import get_db_cursor
from src.rules.rule_pack import normalize_seller_mst

_HEURISTIC_RULES: Tuple[Tuple[Tuple[str, ...], str, str, float, str], ...] = (
    (
        ("giấy in", "mực in", "văn phòng phẩm", "bìa hồ sơ", "cloud", "máy chủ", "phần mềm"),
        "642",
        "331",
        0.78,
        "TT133_ADMIN_EXPENSE_HEURISTIC",
    ),
    (
        ("bảo trì", "gia hạn", "thuê dịch vụ dài hạn"),
        "242",
        "331",
        0.76,
        "TT133_PREPAID_EXPENSE_HEURISTIC",
    ),
    (
        ("hàng hóa", "nguyên vật liệu", "nhập kho", "linh kiện", "thành phẩm"),
        "156",
        "331",
        0.78,
        "TT133_INVENTORY_PURCHASE_HEURISTIC",
    ),
)


class WorkspaceCoASuggester:
    @classmethod
    def suggest_accounts(
        cls,
        *,
        workspace_id: str,
        vendor_tax_id: str,
        item_description: str,
        payment_method: str = "",
        min_confidence: float = 0.75,
    ) -> Dict[str, Any]:
        clean_mst = normalize_seller_mst(vendor_tax_id) or str(vendor_tax_id or "").strip()
        desc_norm = " ".join(str(item_description or "").lower().split())

        if clean_mst:
            with get_db_cursor(commit=False) as cur:
                cur.execute(
                    """
                    SELECT vendor_tax_id, item_keyword, debit_account, credit_account,
                           support_count, last_approved_by, last_approved_role
                    FROM vendor_account_rules
                    WHERE workspace_id = ? AND vendor_tax_id = ?
                    ORDER BY support_count DESC, updated_at DESC
                    """,
                    (workspace_id, clean_mst),
                )
                rules: List[Dict[str, Any]] = [dict(r) for r in cur.fetchall()]

            for r in rules:
                kw = str(r.get("item_keyword") or "").strip().lower()
                if kw and kw in desc_norm:
                    return {
                        "status": "SUGGESTED",
                        "debit_account": r["debit_account"],
                        "credit_account": r["credit_account"],
                        "confidence": 0.92,
                        "reason_code": "WORKSPACE_APPROVED_VENDOR_RULE",
                        "source_evidence": {
                            "workspace_id": workspace_id,
                            "vendor_tax_id": clean_mst,
                            "matched_keyword": kw,
                            "support_count": int(r.get("support_count") or 1),
                            "last_approved_by": r.get("last_approved_by"),
                            "last_approved_role": r.get("last_approved_role"),
                        },
                    }

            if rules:
                top = rules[0]
                return {
                    "status": "SUGGESTED",
                    "debit_account": top["debit_account"],
                    "credit_account": top["credit_account"],
                    "confidence": 0.80,
                    "reason_code": "WORKSPACE_APPROVED_VENDOR_HISTORY",
                    "source_evidence": {
                        "workspace_id": workspace_id,
                        "vendor_tax_id": clean_mst,
                        "support_count": int(top.get("support_count") or 1),
                        "last_approved_by": top.get("last_approved_by"),
                    },
                }

        credit_override = "112" if "ck" in str(payment_method or "").lower() else None
        for keywords, debit, credit, conf, reason in _HEURISTIC_RULES:
            matched_kw = next((kw for kw in keywords if kw in desc_norm), None)
            if matched_kw and conf >= min_confidence:
                return {
                    "status": "SUGGESTED",
                    "debit_account": debit,
                    "credit_account": credit_override or credit,
                    "confidence": conf,
                    "reason_code": reason,
                    "source_evidence": {
                        "workspace_id": workspace_id,
                        "matched_keyword": matched_kw,
                        "rule_source": "TT133_DEFAULT_HEURISTIC",
                    },
                }

        return {
            "status": "ABSTAIN",
            "debit_account": None,
            "credit_account": None,
            "confidence": 0.0,
            "reason_code": "INSUFFICIENT_EVIDENCE",
            "source_evidence": {
                "workspace_id": workspace_id,
                "vendor_tax_id": clean_mst,
                "reason": "Chưa có quy tắc được duyệt hoặc từ khóa đủ độ tin cậy; yêu cầu kế toán chọn tài khoản thủ công.",
            },
        }

    @classmethod
    def suggest_and_record(
        cls,
        *,
        workspace_id: str,
        document_id: str,
        extraction_id: Optional[str],
        vendor_tax_id: str,
        item_description: str,
        payment_method: str = "",
        min_confidence: float = 0.75,
    ) -> Dict[str, Any]:
        """Computes a CoA suggestion and persists it to `accounting_suggestions`."""
        sug = cls.suggest_accounts(
            workspace_id=workspace_id,
            vendor_tax_id=vendor_tax_id,
            item_description=item_description,
            payment_method=payment_method,
            min_confidence=min_confidence,
        )
        sug_id = f"asug_{uuid.uuid4().hex[:12]}"
        with get_db_cursor(commit=True) as cur:
            cur.execute(
                """
                INSERT INTO accounting_suggestions (
                    id, workspace_id, document_id, extraction_id,
                    debit_account, credit_account, confidence, status,
                    reason_code, source_evidence_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sug_id,
                    workspace_id,
                    document_id,
                    extraction_id,
                    sug["debit_account"],
                    sug["credit_account"],
                    float(sug["confidence"]),
                    sug["status"],
                    sug["reason_code"],
                    json.dumps(sug.get("source_evidence", {}), ensure_ascii=False),
                ),
            )
        out = dict(sug)
        out["suggestion_id"] = sug_id
        return out

    @classmethod
    def get_latest_suggestion(
        cls,
        workspace_id: str,
        document_id: str,
    ) -> Optional[Dict[str, Any]]:
        """Returns the latest persisted suggestion strictly scoped by workspace_id & document_id."""
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                """
                SELECT id, workspace_id, document_id, extraction_id,
                       debit_account, credit_account, confidence, status,
                       reason_code, source_evidence_json, created_at
                FROM accounting_suggestions
                WHERE workspace_id = ? AND document_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (workspace_id, document_id),
            )
            row = cur.fetchone()
            if not row:
                return None
            item = dict(row)
            try:
                item["source_evidence"] = json.loads(item.pop("source_evidence_json") or "{}")
            except Exception:
                item["source_evidence"] = {}
            return item
