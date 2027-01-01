# -*- coding: utf-8 -*-
"""
Export Service
==============
Quản lý vòng đời xuất dữ liệu (MISA SME 2024, Bảng kê mua vào nội bộ, CSV thô).
- Pre-check kiểm tra tính toàn vẹn (HĐ chưa duyệt, lỗi toán học/MST, cảnh báo xuất trùng).
- RBAC nghiêm ngặt: Quyền tối thiểu 'chief' trở lên (Kế toán trưởng / Admin).
- Ghi nhận lịch sử xuất vào bảng `export_batches` với SHA256 checksum và kích thước file.
- Cập nhật trạng thái tài liệu sang 'exported'.
- Ghi nhật ký tuân thủ vào `audit_log`.
"""

import hashlib
import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.database import get_db_cursor
from src.services.audit_service import AuditService
from src.services.csv_exporter import CSVExporter
from src.services.misa_exporter import MISAExporter
from src.services.storage import StorageError, StorageService
from src.services.vat_report_exporter import VATReportExporter
from src.services.workspace_service import WorkspaceError, WorkspaceService

logger = logging.getLogger("invoice_api.export_service")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EXPORT_DIR = PROJECT_ROOT / "data" / "exports"


class ExportError(Exception):
    def __init__(self, message: str, code: str = "EXPORT_ERROR", details: Any = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


class ExportService:
    """
    Dịch vụ điều phối nghiệp vụ Export lịch sử và kiểm soát tuân thủ.
    """

    @classmethod
    def validate_and_precheck(
        cls,
        workspace_id: str,
        document_ids: Optional[List[str]] = None,
        folder_id: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Kiểm tra danh sách tài liệu trước khi xuất (Pre-check Policy):
        - Phát hiện tài liệu chưa approved (needs_review, failed, v.v.)
        - Phát hiện tài liệu có lỗi quy tắc (validations FAIL)
        - Phát hiện tài liệu đã từng được export trước đó
        """
        with get_db_cursor(commit=False) as cur:
            query = """
                SELECT d.id, d.filename, d.status, d.folder_id,
                       e.id as extraction_id, e.invoice_number, e.total_amount, e.vendor_name
                FROM documents d
                LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.deleted_at IS NULL AND d.doc_type != 'bank_statement'
            """
            params: List[Any] = [workspace_id]

            if document_ids:
                placeholders = ",".join(["?"] * len(document_ids))
                query += f" AND d.id IN ({placeholders})"
                params.extend(document_ids)
            elif folder_id:
                query += " AND d.folder_id = ?"
                params.append(folder_id)

            if status_filter:
                query += " AND d.status = ?"
                params.append(status_filter)

            query += " ORDER BY d.created_at DESC"
            cur.execute(query, tuple(params))
            candidates = [dict(r) for r in cur.fetchall()]

            if not candidates:
                return {
                    "total_candidates": 0,
                    "approved_count": 0,
                    "unapproved_count": 0,
                    "failed_validation_count": 0,
                    "already_exported_count": 0,
                    "warnings": [],
                    "blocking_errors": ["Không tìm thấy hóa đơn nào phù hợp với bộ lọc đã chọn."],
                    "can_export": False,
                    "candidate_ids": [],
                }

            cand_ids = [c["id"] for c in candidates]
            cand_ext_ids = [c["extraction_id"] for c in candidates if c.get("extraction_id")]

            # Kiểm tra validations FAIL và giữ nguyên nhân thực tế (không gán cứng Toán học/MST)
            fail_docs = set()
            fail_reasons = {}
            if cand_ext_ids:
                p_ext = ",".join(["?"] * len(cand_ext_ids))
                cur.execute(f"""
                    SELECT extraction_id, rule_name, message 
                    FROM validations 
                    WHERE extraction_id IN ({p_ext}) AND status = 'FAIL'
                """, tuple(cand_ext_ids))
                for row in cur.fetchall():
                    ext_id = row["extraction_id"]
                    fail_docs.add(ext_id)
                    reason = str(row["message"] or row["rule_name"] or "").strip()
                    if reason:
                        bucket = fail_reasons.setdefault(ext_id, [])
                        if reason not in bucket:
                            bucket.append(reason)

            warnings = []
            blocking_errors = []
            approved_count = 0
            unapproved_count = 0
            already_exported_count = 0
            failed_val_count = 0

            for doc in candidates:
                d_id = doc["id"]
                d_stat = doc["status"]
                inv_no = doc.get("invoice_number") or doc["filename"]

                if d_stat == "approved":
                    approved_count += 1
                elif d_stat == "exported":
                    already_exported_count += 1
                    warnings.append({
                        "document_id": d_id,
                        "type": "ALREADY_EXPORTED",
                        "message": f"Hóa đơn {inv_no} đã từng được xuất trước đây.",
                    })
                else:
                    unapproved_count += 1
                    warnings.append({
                        "document_id": d_id,
                        "type": "UNAPPROVED",
                        "message": f"Hóa đơn {inv_no} đang ở trạng thái '{d_stat}', chưa được duyệt chính thức.",
                    })

                if doc.get("extraction_id") in fail_docs:
                    failed_val_count += 1
                    reasons = fail_reasons.get(doc.get("extraction_id"), [])
                    detail_msg = (
                        f"Hóa đơn {inv_no} vi phạm quy tắc kiểm toán: {'; '.join(reasons[:2])}."
                        if reasons
                        else f"Hóa đơn {inv_no} vi phạm quy tắc kiểm toán."
                    )
                    warnings.append({
                        "document_id": d_id,
                        "type": "VALIDATION_FAIL",
                        "message": detail_msg,
                    })

            # Quyết định can_export: nếu có HĐ không hợp lệ, cần xác nhận force
            can_export = (unapproved_count == 0 and failed_val_count == 0)

            return {
                "total_candidates": len(candidates),
                "approved_count": approved_count,
                "unapproved_count": unapproved_count,
                "failed_validation_count": failed_val_count,
                "already_exported_count": already_exported_count,
                "warnings": warnings,
                "blocking_errors": blocking_errors,
                "can_export": can_export,
                "candidate_ids": cand_ids,
            }

    @classmethod
    def create_export_batch(
        cls,
        workspace_id: str,
        user_id: str,
        batch_type: str,
        document_ids: Optional[List[str]] = None,
        folder_id: Optional[str] = None,
        force: bool = False,
        filters: Optional[dict] = None,
    ) -> Dict[str, Any]:
        """
        Thực hiện xuất lô dữ liệu (MISA SME 2024, Bảng kê mua vào nội bộ, CSV thô).
        Quyền yêu cầu: chief (Kế toán trưởng) hoặc admin.
        """
        # 1. RBAC check
        WorkspaceService.enforce_access(workspace_id, user_id, required_role="chief")

        if batch_type not in ("misa_sme_2024", "vat_report", "raw_csv"):
            raise ExportError(f"Loại xuất '{batch_type}' không được hỗ trợ.", code="INVALID_BATCH_TYPE")

        # 2. Chạy pre-check bắt buộc (Zero Trust: KHÔNG có cơ chế bypass force)
        precheck = cls.validate_and_precheck(
            workspace_id=workspace_id,
            document_ids=document_ids,
            folder_id=folder_id,
        )

        candidate_ids = precheck["candidate_ids"]
        if not candidate_ids:
            raise ExportError("Không có tài liệu nào để xuất.", code="NO_DOCUMENTS")

        if not precheck["can_export"]:
            unapproved = precheck.get("unapproved_count", 0)
            failed_val = precheck.get("failed_validation_count", 0)
            raise ExportError(
                f"Không thể xuất dữ liệu: Lô có {unapproved} hóa đơn chưa được phê duyệt "
                f"hoặc {failed_val} hóa đơn vi phạm quy tắc kiểm toán. "
                "Theo quy chuẩn kiểm toán Zero Trust, mọi hóa đơn bắt buộc phải có trạng thái 'approved' "
                "do Kế toán trưởng, Quản trị viên hoặc Giám đốc duyệt trước khi xuất MISA, VAT hoặc CSV.",
                code="PRECHECK_FAILED",
                details=precheck,
            )

        # 3. Lấy dữ liệu chi tiết hóa đơn
        invoices = cls._load_invoices_for_export(workspace_id, candidate_ids)
        if not invoices:
            raise ExportError("Không thể nạp dữ liệu chi tiết của các hóa đơn đã chọn.", code="DATA_LOAD_FAILED")

        # 4. Sinh file bytes theo loại batch
        if batch_type == "misa_sme_2024":
            exporter = MISAExporter()
            file_bytes = exporter.export_misa_sme_2024(invoices)
            ext = "xlsx"
            prefix = "MISA_SME_2024"
        elif batch_type == "vat_report":
            vat_exporter = VATReportExporter()
            file_bytes = vat_exporter.export_vat_report(invoices)
            ext = "xlsx"
            prefix = "BANG_KE_MUA_VAO_NOI_BO"
        elif batch_type == "raw_csv":
            csv_exporter = CSVExporter()
            file_bytes = csv_exporter.export_csv(invoices)
            ext = "csv"
            prefix = "HOA_DON_RAW"
        else:
            raise ExportError(f"Loại xuất không hợp lệ: {batch_type}")

        # 5. Lưu file vào kho lưu trữ (Supabase Storage hoặc đĩa cục bộ)
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        ws_slug = cls._get_workspace_slug(workspace_id)
        filename = f"{prefix}_{ws_slug}_{timestamp_str}.{ext}"

        stored_file_path = StorageService.save_export_file(
            workspace_id,
            filename,
            file_bytes,
            local_export_dir=EXPORT_DIR,
        )

        file_size = len(file_bytes)
        file_hash = hashlib.sha256(file_bytes).hexdigest()

        # 6. Ghi bản ghi export_batches vào DB và cập nhật documents status -> 'exported'
        batch_id = f"exp_{uuid.uuid4().hex[:12]}"
        now_dt = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with get_db_cursor(commit=True) as cur:
            # Atomic verification inside transaction to prevent race conditions
            placeholders = ",".join(["?"] * len(candidate_ids))
            cur.execute(f"""
                SELECT id, status FROM documents
                WHERE id IN ({placeholders}) AND workspace_id = ?
            """, (*candidate_ids, workspace_id))
            db_docs = cur.fetchall()
            unapproved_in_tx = [r["id"] for r in db_docs if r["status"] not in ("approved", "exported")]
            if unapproved_in_tx:
                raise ExportError(
                    f"Xung đột trạng thái: Có {len(unapproved_in_tx)} hóa đơn chưa được phê duyệt tại thời điểm ghi xuất.",
                    code="UNAPPROVED_DOCUMENTS_IN_TX"
                )

            cur.execute("""
                INSERT INTO export_batches (
                    id, workspace_id, user_id, batch_type, filename, file_path,
                    file_size, file_hash, document_count, document_ids_json,
                    filters_json, status, created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?)
            """, (
                batch_id, workspace_id, user_id, batch_type, filename, stored_file_path,
                file_size, file_hash, len(candidate_ids), json.dumps(candidate_ids),
                json.dumps(filters or {}), now_dt, now_dt
            ))

            # Update document status -> 'exported'
            placeholders = ",".join(["?"] * len(candidate_ids))
            cur.execute(f"""
                UPDATE documents 
                SET status = 'exported', updated_at = CURRENT_TIMESTAMP
                WHERE id IN ({placeholders}) AND workspace_id = ?
            """, (*candidate_ids, workspace_id))

        # 7. Ghi audit log
        AuditService.log_change(
            workspace_id=workspace_id,
            user_id=user_id,
            action="EXPORT_BATCH_CREATED",
            entity_type="export_batch",
            entity_id=batch_id,
            diff={
                "batch_type": batch_type,
                "filename": filename,
                "document_count": len(candidate_ids),
                "file_hash": file_hash,
                "file_size": file_size,
            }
        )

        logger.info(
            "[ExportService] Created batch %s (%s, %d docs, %d bytes) for ws=%s",
            batch_id, batch_type, len(candidate_ids), file_size, workspace_id
        )

        return {
            "batch_id": batch_id,
            "workspace_id": workspace_id,
            "batch_type": batch_type,
            "filename": filename,
            "file_size": file_size,
            "file_hash": file_hash,
            "document_count": len(candidate_ids),
            "created_at": now_dt,
            "status": "completed",
            "download_url": f"/api/v1/workspaces/{workspace_id}/exports/{batch_id}/download",
        }

    @classmethod
    def list_export_batches(cls, workspace_id: str, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        """Lấy danh sách các đợt xuất file trong workspace."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT b.id, b.workspace_id, b.user_id, b.batch_type, b.filename,
                       b.file_size, b.file_hash, b.document_count, b.status,
                       b.created_at, b.completed_at, u.full_name as user_full_name, u.email
                FROM export_batches b
                LEFT JOIN users u ON b.user_id = u.id
                WHERE b.workspace_id = ?
                ORDER BY b.created_at DESC
                LIMIT ? OFFSET ?
            """, (workspace_id, limit, offset))
            rows = [dict(r) for r in cur.fetchall()]
            for r in rows:
                r["download_url"] = f"/api/v1/workspaces/{workspace_id}/exports/{r['id']}/download"
            return rows

    @classmethod
    def get_export_batch(cls, workspace_id: str, batch_id: str) -> Optional[Dict[str, Any]]:
        """Lấy thông tin chi tiết của 1 đợt xuất file."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT b.*, u.full_name as user_full_name, u.email
                FROM export_batches b
                LEFT JOIN users u ON b.user_id = u.id
                WHERE b.workspace_id = ? AND b.id = ?
            """, (workspace_id, batch_id))
            row = cur.fetchone()
            if not row:
                return None
            res = dict(row)
            try:
                res["document_ids"] = json.loads(res.get("document_ids_json") or "[]")
            except Exception:
                res["document_ids"] = []
            res["download_url"] = f"/api/v1/workspaces/{workspace_id}/exports/{batch_id}/download"
            return res

    @classmethod
    def get_batch_file_path(cls, workspace_id: str, batch_id: str) -> Tuple[Path, str, str]:
        """
        Lấy đường dẫn tệp trên đĩa phục vụ việc tải lại.
        Trả về (file_path, filename, mimetype).
        """
        batch = cls.get_export_batch(workspace_id, batch_id)
        if not batch:
            raise ExportError("Không tìm thấy đợt xuất dữ liệu.", code="NOT_FOUND")

        path = Path(batch["file_path"]).resolve()
        if not path.is_file():
            alt_path = (PROJECT_ROOT / batch["file_path"]).resolve()
            if alt_path.is_file():
                path = alt_path
            else:
                raise ExportError("Tệp tin xuất khẩu không còn tồn tại trên máy chủ.", code="FILE_NOT_FOUND")

        filename = batch["filename"]
        mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if filename.endswith(".xlsx") else "text/csv"
        return path, filename, mimetype

    @classmethod
    def resolve_batch_download(
        cls,
        workspace_id: str,
        batch_id: str,
        expires_in: int = 120,
    ) -> Dict[str, Any]:
        """Resolve export batch target as either signed URL redirect (Supabase) or local file path."""
        batch = cls.get_export_batch(workspace_id, batch_id)
        if not batch:
            raise ExportError("Không tìm thấy đợt xuất dữ liệu.", code="NOT_FOUND")

        filename = batch["filename"]
        mimetype = (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if filename.endswith(".xlsx")
            else "text/csv"
        )
        raw_path = str(batch.get("file_path") or "")

        if StorageService.is_remote_uri(raw_path):
            try:
                _, obj_path = StorageService.parse_supabase_uri(raw_path)
            except StorageError as se:
                raise ExportError(str(se), code="FILE_NOT_FOUND") from se
            if not obj_path.startswith(f"{workspace_id}/"):
                raise ExportError("Tệp xuất khẩu không thuộc workspace hiện tại.", code="FORBIDDEN")
            try:
                signed_url = StorageService.create_signed_download_url(
                    raw_path,
                    expires_in=expires_in,
                    download_filename=filename,
                )
            except StorageError as se:
                raise ExportError(str(se), code="FILE_NOT_FOUND") from se
            return {
                "mode": "redirect",
                "signed_url": signed_url,
                "filename": filename,
                "mimetype": mimetype,
            }

        path, filename, mimetype = cls.get_batch_file_path(workspace_id, batch_id)
        return {
            "mode": "local",
            "path": path,
            "filename": filename,
            "mimetype": mimetype,
        }

    @classmethod
    def _load_invoices_for_export(cls, workspace_id: str, document_ids: List[str]) -> List[Dict[str, Any]]:
        """Nạp toàn bộ dữ liệu cấu trúc của các hóa đơn phục vụ export."""
        from src.rules.rule_pack import evaluate_workspace_same_day_non_cash, load_workspace_non_cash_rows

        if not document_ids:
            return []
        with get_db_cursor(commit=False) as cur:
            placeholders = ",".join(["?"] * len(document_ids))
            cur.execute(f"""
                SELECT d.id as document_id, d.filename, d.status as doc_status,
                       e.id as extraction_id, e.invoice_number, e.invoice_series,
                       e.invoice_date, e.vendor_name, e.vendor_tax_id, e.vendor_address,
                       e.buyer_name, e.buyer_tax_id, e.net_amount, e.vat_rate,
                       e.vat_amount, e.total_amount, e.currency,
                       r.reconcile_status, r.accounting_debit, r.accounting_credit,
                       r.is_tt219_cleared
                FROM documents d
                LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                LEFT JOIN reconciliations r ON d.id = r.document_id AND r.workspace_id = d.workspace_id
                WHERE d.workspace_id = ? AND d.deleted_at IS NULL AND d.id IN ({placeholders})
                ORDER BY d.created_at ASC
            """, tuple([workspace_id] + document_ids))
            doc_rows = [dict(r) for r in cur.fetchall()]

            # Nạp line items cho các extraction
            ext_ids = [d["extraction_id"] for d in doc_rows if d.get("extraction_id")]
            line_items_by_ext = {}
            if ext_ids:
                p_ext = ",".join(["?"] * len(ext_ids))
                cur.execute(f"""
                    SELECT extraction_id, line_no, description, unit, quantity,
                           unit_price, total_amount, vat_rate, vat_amount
                    FROM line_items
                    WHERE extraction_id IN ({p_ext})
                    ORDER BY extraction_id, line_no ASC
                """, tuple(ext_ids))
                for li in cur.fetchall():
                    eid = li["extraction_id"]
                    if eid not in line_items_by_ext:
                        line_items_by_ext[eid] = []
                    line_items_by_ext[eid].append(dict(li))

            rule_rows = load_workspace_non_cash_rows(cur, workspace_id)
            invoices = []
            for row in doc_rows:
                inv = dict(row)
                eid = row.get("extraction_id")
                inv["line_items"] = line_items_by_ext.get(eid, [])
                inv["seller_name"] = row.get("vendor_name")
                inv["seller_mst"] = row.get("vendor_tax_id")
                inv["invoice_serial"] = row.get("invoice_series")
                inv["total_amount_before_tax"] = row.get("net_amount")
                inv["rule_evaluation"] = evaluate_workspace_same_day_non_cash(
                    workspace_id, row["document_id"], _rows=rule_rows
                )
                invoices.append(inv)

            return invoices

    @classmethod
    def _get_workspace_slug(cls, workspace_id: str) -> str:
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT slug FROM workspaces WHERE id = ?", (workspace_id,))
            row = cur.fetchone()
            return row["slug"] if row else "workspace"
