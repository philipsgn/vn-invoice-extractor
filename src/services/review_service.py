# -*- coding: utf-8 -*-
"""
Audit and Review Services.
Features:
- Append-only audit logging: {field, old, new, user, ts}
- Optimistic locking for field updates: version check (mismatch -> 409 Conflict)
- RBAC review: Only roles with chief rank or higher can approve
- Corrections table storage for Phase 3 Active Learning
"""
import json
import uuid
from typing import Dict, Any, Optional
from src.database import begin_write_lock, get_db_cursor
from src.services.audit_service import AuditService
from src.utils.invoice_dates import normalize_invoice_date

class ReviewError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code

class ReviewService:
    @classmethod
    def update_field_optimistic(
        cls,
        workspace_id: str,
        document_id: str,
        expected_version: int,
        field_name: str,
        new_value: Any,
        user_id: str,
        correction_type: str = "header"
    ) -> Dict[str, Any]:
        """
        Updates field in current extraction with Optimistic Locking.
        Raises ReviewError(409) if version mismatch occurs.
        """
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                SELECT e.id, e.version, e.total_amount, e.net_amount, e.vat_amount, 
                       e.vendor_name, e.vendor_tax_id, e.invoice_date, e.invoice_number
                FROM extractions e
                INNER JOIN documents d ON e.document_id = d.id
                WHERE e.document_id = ? AND d.workspace_id = ? AND e.is_current = 1
                  AND d.deleted_at IS NULL
            """, (document_id, workspace_id))
            current = cur.fetchone()
            if not current:
                raise ReviewError("Không tìm thấy dữ liệu bóc tách của tài liệu.", 404)

            current_ver = current["version"]
            if current_ver != expected_version:
                raise ReviewError(
                    f"Xung đột phiên bản (409 Conflict): Tài liệu đã được người dùng khác chỉnh sửa (Phiên bản hiện tại: v{current_ver}, phiên bản gửi lên: v{expected_version}). Vui lòng tải lại trang.",
                    409
                )

            old_value = str(current[field_name]) if field_name in current.keys() else ""
            ext_id = current["id"]

            # Allowed updatable columns
            allowed_cols = {
                "vendor_name", "vendor_tax_id", "invoice_date", "invoice_number", 
                "total_amount", "net_amount", "vat_amount", "vat_rate"
            }
            if field_name not in allowed_cols:
                raise ReviewError(f"Trường '{field_name}' không được phép chỉnh sửa trực tiếp.", 400)
            submitted_value = new_value
            if field_name == "invoice_date":
                new_value = normalize_invoice_date(new_value)
            if field_name in {"total_amount", "net_amount", "vat_amount"}:
                from src.pipeline.orchestrator import _safe_cast_to_numeric
                new_value = _safe_cast_to_numeric(new_value, None)
                if new_value is None:
                    raise ReviewError("Số tiền không hợp lệ.", 400)

            # Bump version and update, invalidating stale BBox in raw_json for manually edited field
            new_ver = current_ver + 1
            cur.execute("SELECT raw_json FROM extractions WHERE id = ?", (ext_id,))
            raw_row = cur.fetchone()
            updated_raw_json = None
            if raw_row and raw_row["raw_json"]:
                try:
                    import json as _json
                    parsed_raw = _json.loads(raw_row["raw_json"])
                    eb = parsed_raw.get("entities_bbox")
                    if isinstance(eb, dict) and field_name in eb:
                        eb[field_name] = None
                        updated_raw_json = _json.dumps(parsed_raw, ensure_ascii=False)
                except Exception:
                    updated_raw_json = None

            if updated_raw_json is not None:
                cur.execute(f"""
                    UPDATE extractions 
                    SET {field_name} = ?, version = ?, raw_json = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (new_value, new_ver, updated_raw_json, ext_id))
            else:
                cur.execute(f"""
                    UPDATE extractions 
                    SET {field_name} = ?, version = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (new_value, new_ver, ext_id))

            if field_name in {"invoice_date", "total_amount", "vendor_tax_id", "invoice_number"}:
                from src.rules.rule_pack import refresh_non_cash_validations
                if str(new_value) != old_value:
                    cur.execute("""
                        UPDATE bank_transactions SET is_reconciled = 0
                        WHERE workspace_id = ? AND id IN (
                            SELECT bank_transaction_id FROM reconciliations
                            WHERE document_id = ? AND workspace_id = ?
                        )
                    """, (workspace_id, document_id, workspace_id))
                    cur.execute("""
                        UPDATE reconciliations
                        SET reconcile_status = 'unmatched', match_score = 0,
                            bank_transaction_id = NULL, bank_statement_doc_id = NULL,
                            bank_ref = NULL, bank_date = NULL, bank_amount = NULL, is_tt219_cleared = 0
                        WHERE document_id = ? AND workspace_id = ?
                          AND reconcile_status IN ('matched', 'manual_matched', 'suggested')
                    """, (document_id, workspace_id))
                refresh_non_cash_validations(cur, workspace_id, document_id, previous=dict(current))

            # Store in corrections table for Active Learning dataset
            cur.execute("""
                INSERT INTO corrections (id, extraction_id, document_id, user_id, field_name, old_value, new_value, correction_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                f"cor_{uuid.uuid4().hex[:12]}", ext_id, document_id, user_id,
                field_name, str(old_value), str(new_value), correction_type
            ))

            # Append to Audit Log
            diff = {"field": field_name, "old": old_value, "new": new_value, "version": new_ver, "extraction_id": ext_id}
            if field_name == "invoice_date" and submitted_value != new_value:
                diff["submitted_value"] = submitted_value
            AuditService.log_change(workspace_id, user_id, "UPDATE_FIELD", "document", document_id, diff)

            return {"success": True, "new_version": new_ver, "field": field_name, "value": new_value}

    ALLOWED_APPROVE_ROLES = {"chief", "admin", "director"}

    @classmethod
    def review_document(
        cls,
        workspace_id: str,
        document_id: str,
        action: str,
        comment: str,
        user_id: str,
        user_role: str,
        expected_version: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Approves or Rejects document.
        Strict RBAC rule: Explicit allowlist check against ALLOWED_APPROVE_ROLES ('chief', 'admin', 'director').
        """
        if action in {"approve", "reject"} and user_role not in cls.ALLOWED_APPROVE_ROLES:
            raise ReviewError(
                f"Vai trò '{user_role}' không có quyền phê duyệt hoặc từ chối chứng từ.",
                403
            )

        new_status = "approved" if action == "approve" else "rejected"

        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, lock_key=f"doc_lock:{document_id}")
            cur.execute("""
                SELECT id, status FROM documents
                WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL
            """, (document_id, workspace_id))
            doc_row = cur.fetchone()
            if not doc_row:
                raise ReviewError("Tài liệu không tồn tại.", 404)

            # Lấy thông tin phiên bản bóc tách hiện tại để khóa dấu vết kiểm toán
            cur.execute("""
                SELECT id, version FROM extractions
                WHERE document_id = ? AND is_current = 1
            """, (document_id,))
            ext_row = cur.fetchone()
            extraction_id = ext_row["id"] if ext_row else None
            extraction_version = ext_row["version"] if ext_row else 1

            if action == "approve":
                doc_status = str(doc_row["status"] or "").lower()
                if doc_status in ("failed", "uploaded", "queued", "processing"):
                    raise ReviewError(
                        "Không thể phê duyệt chứng từ đang lỗi trích xuất hoặc chưa hoàn tất xử lý.",
                        409,
                    )
                if not extraction_id:
                    raise ReviewError(
                        "Không thể phê duyệt chứng từ chưa có dữ liệu trích xuất.",
                        409,
                    )
                if expected_version is not None and int(expected_version) != int(extraction_version):
                    raise ReviewError(
                        f"Phiên bản chứng từ đã thay đổi (đang xem v{expected_version}, hiện tại v{extraction_version}). Vui lòng tải lại trước khi phê duyệt.",
                        409,
                    )

            cur.execute("""
                UPDATE documents SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND workspace_id = ?
            """, (new_status, document_id, workspace_id))
            if cur.rowcount == 0:
                raise ReviewError("Tài liệu không tồn tại.", 404)

            # Audit log ghi cùng giao dịch với phiên bản extraction
            diff = {
                "action": action,
                "comment": comment,
                "new_status": new_status,
                "role": user_role,
                "extraction_id": extraction_id,
                "extraction_version": extraction_version
            }
            AuditService.log_change(workspace_id, user_id, f"REVIEW_{action.upper()}", "document", document_id, diff)

        # Auto-index into Knowledge Base upon approval
        if action == "approve":
            try:
                from src.rag.kb_service import KBService
                KBService.index_document(document_id, workspace_id=workspace_id)
            except Exception:
                pass

        return {"success": True, "document_id": document_id, "status": new_status, "action": action}
