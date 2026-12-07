# -*- coding: utf-8 -*-
"""
Governed Feedback Aggregator (P1.3 — Roadmap 2027).

Learns workspace-specific vendor/item accounting mappings ONLY from corrections
explicitly confirmed by an authorized reviewer (`chief`, `admin`, `director`)
verified server-side from `memberships` (`WorkspaceService.enforce_access`).
Never trusts caller-supplied role strings and never leaks rules across tenants.
"""

import uuid
from typing import Any, Dict, Optional

from src.database import get_db_cursor
from src.rules.rule_pack import normalize_seller_mst
from src.services.audit_service import AuditService
from src.services.workspace_service import WorkspaceError, WorkspaceService


class FeedbackPermissionError(PermissionError):
    """Raised when an unauthorized role tries to update governed CoA rules."""


class FeedbackAggregator:
    ALLOWED_GOVERNED_ROLES = frozenset({"chief", "admin", "director"})

    @classmethod
    def record_approved_correction(
        cls,
        *,
        workspace_id: str,
        vendor_tax_id: str,
        item_keyword: str,
        debit_account: str,
        credit_account: str,
        approver_id: str,
        approver_role: Optional[str] = None,  # Deprecated/ignored; verified from DB
    ) -> Dict[str, Any]:
        del approver_role  # Never trust caller-supplied role strings
        if not str(approver_id or "").strip():
            raise FeedbackPermissionError("Thiếu định danh người duyệt.")

        try:
            ws = WorkspaceService.enforce_access(workspace_id, approver_id, "chief")
        except WorkspaceError as we:
            raise FeedbackPermissionError(str(we)) from we

        role_norm = str(ws.get("role") or "").strip().lower()
        if role_norm not in cls.ALLOWED_GOVERNED_ROLES:
            raise FeedbackPermissionError(
                f"Vai trò '{role_norm}' không được phép cập nhật quy tắc định khoản chính thức."
            )

        clean_mst = normalize_seller_mst(vendor_tax_id) or str(vendor_tax_id or "").strip()
        clean_kw = " ".join(str(item_keyword or "").lower().split())[:120]
        debit = str(debit_account or "").strip()
        credit = str(credit_account or "").strip()
        if not clean_mst or not debit or not credit:
            raise ValueError("Thiếu MST nhà cung cấp hoặc tài khoản Nợ/Có hợp lệ.")

        rule_id = f"var_{uuid.uuid4().hex[:12]}"
        with get_db_cursor(commit=True) as cur:
            cur.execute(
                """
                INSERT INTO vendor_account_rules (
                    id, workspace_id, vendor_tax_id, item_keyword,
                    debit_account, credit_account, support_count,
                    last_approved_by, last_approved_role, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT (workspace_id, vendor_tax_id, item_keyword) DO UPDATE SET
                    debit_account = excluded.debit_account,
                    credit_account = excluded.credit_account,
                    support_count = vendor_account_rules.support_count + 1,
                    last_approved_by = excluded.last_approved_by,
                    last_approved_role = excluded.last_approved_role,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (rule_id, workspace_id, clean_mst, clean_kw, debit, credit, approver_id, role_norm),
            )

        AuditService.log_change(
            workspace_id=workspace_id,
            user_id=approver_id,
            action="COA_RULE_APPROVED",
            entity_type="vendor_account_rule",
            entity_id=clean_mst,
            diff={
                "vendor_tax_id": clean_mst,
                "item_keyword": clean_kw,
                "debit_account": debit,
                "credit_account": credit,
                "approved_role": role_norm,
            },
        )

        return {
            "accepted": True,
            "workspace_id": workspace_id,
            "vendor_tax_id": clean_mst,
            "item_keyword": clean_kw,
            "debit_account": debit,
            "credit_account": credit,
            "approved_by": approver_id,
            "approved_role": role_norm,
        }
