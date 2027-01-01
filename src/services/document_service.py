# -*- coding: utf-8 -*-
"""
Document Service - Metadata tracking, content-hash deduplication,
folder moving, soft deleting & restoring, and cursor-based pagination.
"""
import json
import uuid
from datetime import datetime
from typing import List, Dict, Optional, Any, Tuple
from src.database import begin_write_lock, get_db_cursor
from src.services.storage import StorageService
from src.rag.financial_analyst import generate_financial_audit_report, generate_workspace_narrative

class DocumentError(Exception):
    pass

class DocumentService:
    @classmethod
    def create_or_reference_document(
        cls,
        workspace_id: str,
        filename: str,
        file_bytes: bytes,
        folder_id: Optional[str] = None,
        doc_type: str = "invoice_image"
    ) -> Tuple[Dict[str, Any], bool]:
        """
        Saves document using StorageService.
        If identical SHA-256 already exists in workspace, references it without duplicating file.
        Returns: (document_dict, is_duplicate)
        """
        rel_path, sha256, ext, cas_duplicate = StorageService.save_file(workspace_id, filename, file_bytes)

        with get_db_cursor(commit=True) as cur:
            # Check if this SHA-256 already exists in this workspace
            cur.execute("""
                SELECT id, filename, folder_id, status FROM documents
                WHERE workspace_id = ? AND file_hash = ? AND deleted_at IS NULL
            """, (workspace_id, sha256))
            existing = cur.fetchone()
            
            is_workspace_duplicate = existing is not None
            doc_id = f"doc_{uuid.uuid4().hex[:12]}"

            cur.execute("""
                INSERT INTO documents (
                    id, workspace_id, folder_id, filename, file_path, 
                    file_size, mime_type, file_hash, doc_type, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'uploaded')
            """, (
                doc_id, workspace_id, folder_id, filename, rel_path,
                len(file_bytes), f"application/{ext}", sha256, doc_type
            ))

            cur.execute("SELECT * FROM documents WHERE id = ?", (doc_id,))
            doc_row = dict(cur.fetchone())

            return doc_row, is_workspace_duplicate

    @staticmethod
    def find_existing_by_hash(workspace_id: str, sha256: str) -> Optional[Dict[str, Any]]:
        """Return active document matching SHA-256 hash inside workspace, if any."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT id, filename, file_path, folder_id, status
                FROM documents
                WHERE workspace_id = ? AND file_hash = ? AND deleted_at IS NULL
                LIMIT 1
            """, (workspace_id, sha256))
            row = cur.fetchone()
            return dict(row) if row else None

    @staticmethod
    def count_references_to_path(workspace_id: str, file_path: str) -> int:
        """Count non-deleted documents in workspace referencing a storage URI or path."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT COUNT(*) AS cnt
                FROM documents
                WHERE workspace_id = ? AND file_path = ? AND deleted_at IS NULL
            """, (workspace_id, file_path))
            row = cur.fetchone()
            return int(row["cnt"]) if row else 0

    @classmethod
    def register_preuploaded_document(
        cls,
        workspace_id: str,
        filename: str,
        storage_uri: str,
        sha256: str,
        file_size: int,
        ext: str,
        folder_id: Optional[str] = None,
        doc_type: str = "invoice_image",
    ) -> Tuple[Dict[str, Any], bool]:
        """Register a document already verified in Supabase Storage into database."""
        mime_type = StorageService.guess_mime_type(ext)
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                SELECT id, filename, folder_id, status
                FROM documents
                WHERE workspace_id = ? AND file_hash = ? AND deleted_at IS NULL
            """, (workspace_id, sha256))
            existing = cur.fetchone()

            is_workspace_duplicate = existing is not None
            doc_id = f"doc_{uuid.uuid4().hex[:12]}"

            cur.execute("""
                INSERT INTO documents (
                    id, workspace_id, folder_id, filename, file_path,
                    file_size, mime_type, file_hash, doc_type, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'uploaded')
            """, (
                doc_id, workspace_id, folder_id, filename, storage_uri,
                int(file_size), mime_type, sha256, doc_type,
            ))

            cur.execute("SELECT * FROM documents WHERE id = ?", (doc_id,))
            doc_row = dict(cur.fetchone())
            return doc_row, is_workspace_duplicate

    @staticmethod
    def list_documents(
        workspace_id: str,
        folder_id: Optional[str] = None,
        filter_type: Optional[str] = None,
        search_query: Optional[str] = None,
        cursor: Optional[str] = None,
        limit: int = 25,
        include_deleted: bool = False,
        status_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """List documents with cursor pagination and smart folder filtering."""
        params: List[Any] = [workspace_id]
        where_clauses = ["d.workspace_id = ?"]

        if not include_deleted:
            where_clauses.append("d.deleted_at IS NULL")
        else:
            where_clauses.append("d.deleted_at IS NOT NULL")

        if status_filter and str(status_filter).strip():
            where_clauses.append("d.status = ?")
            params.append(str(status_filter).strip())

        if folder_id == "__root__":
            where_clauses.append("d.folder_id IS NULL")
        elif folder_id and folder_id not in ("all", "gtgt", "excel", "review"):
            where_clauses.append("d.folder_id = ?")
            params.append(folder_id)

        # Smart filter branches
        if filter_type == "gtgt":
            where_clauses.append("(d.doc_type IN ('invoice_image', 'invoice_pdf_scan', 'invoice_pdf_digital', 'invoice_xml_hddt') OR e.invoice_type IN ('HOA_DON_GTGT', 'HOA_DON_BAN_HANG', 'HOA_DON_XML'))")
        elif filter_type == "contract":
            where_clauses.append("(e.invoice_type = 'HOP_DONG_BAO_GIA' OR d.filename LIKE '%hop_dong%' OR d.filename LIKE '%contract%' OR d.filename LIKE '%bao_gia%')")
        elif filter_type == "financial_report":
            where_clauses.append("(e.invoice_type = 'BAO_CAO_TAI_CHINH' OR d.filename LIKE '%bctc%' OR d.filename LIKE '%tai_chinh%')")
        elif filter_type == "bank":
            where_clauses.append("(e.invoice_type = 'UY_NHIEM_CHI' OR d.filename LIKE '%unc%' OR d.filename LIKE '%ngan_hang%' OR d.filename LIKE '%bank%')")
        elif filter_type == "cash_warehouse":
            where_clauses.append("(e.invoice_type IN ('PHIEU_KHO', 'PHIEU_THU_CHI'))")
        elif filter_type == "tax_payroll":
            where_clauses.append("(e.invoice_type IN ('THUE_TNCN_LUONG'))")
        elif filter_type == "excel":
            where_clauses.append("(d.doc_type = 'spreadsheet' OR d.filename LIKE '%.xlsx' OR d.filename LIKE '%.xls' OR d.filename LIKE '%.csv')")
        elif filter_type == "knowledge":
            where_clauses.append("(d.doc_type IN ('docx_knowledge', 'pdf_knowledge') OR e.invoice_type = 'TAI_LIEU_NOI_BO')")
        elif filter_type == "review":
            where_clauses.append("(d.status IN ('uploaded', 'needs_review') OR (d.status = 'extracted' AND COALESCE(d.doc_type, '') NOT IN ('docx_knowledge', 'pdf_knowledge', 'internal_doc')))")

        # Save scope clauses/params (without search & cursor) for view-scoped KPIs
        kpi_where_sql = " AND ".join(where_clauses)
        kpi_params = list(params)

        if search_query:
            where_clauses.append("(d.filename LIKE ? OR e.vendor_name LIKE ? OR e.invoice_number LIKE ?)")
            q = f"%{search_query.strip()}%"
            params.extend([q, q, q])

        if cursor:
            where_clauses.append("d.created_at < ?")
            params.append(cursor)

        where_sql = " AND ".join(where_clauses)
        params.append(limit + 1)

        with get_db_cursor(commit=False) as cur:
            cur.execute(f"""
                SELECT d.id, d.workspace_id, d.folder_id, d.filename, d.file_path, 
                       d.file_size, d.mime_type, d.doc_type, d.status, d.created_at,
                       e.id as extraction_id, e.invoice_type, e.invoice_number, e.invoice_date,
                       e.vendor_name, e.vendor_tax_id, e.net_amount, e.vat_rate, e.vat_amount,
                       e.total_amount, e.confidence_score, e.semantic_audit, e.raw_json
                FROM documents d
                LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE {where_sql}
                ORDER BY d.created_at DESC
                LIMIT ?
            """, params)
            rows = [dict(r) for r in cur.fetchall()]

            has_more = len(rows) > limit
            items = []
            for row in rows[:limit]:
                sem = {}
                raw_obj = {}
                if isinstance(row.get("semantic_audit"), str):
                    try:
                        sem = json.loads(row["semantic_audit"]) or {}
                    except Exception:
                        sem = {}
                if isinstance(row.get("raw_json"), str):
                    try:
                        raw_obj = json.loads(row["raw_json"]) or {}
                    except Exception:
                        raw_obj = {}

                buyer_obj = raw_obj.get("buyer") if isinstance(raw_obj.get("buyer"), dict) else {}
                buyer_name_raw = buyer_obj.get("name")
                if isinstance(buyer_name_raw, dict):
                    buyer_name_val = buyer_name_raw.get("value", "")
                elif isinstance(buyer_name_raw, str):
                    buyer_name_val = buyer_name_raw
                else:
                    buyer_name_val = ""

                row["buyer_name"] = sem.get("buyer_name") or buyer_name_val or ""
                row["doc_category"] = sem.get("doc_category") or raw_obj.get("doc_category") or row.get("invoice_type") or row.get("doc_type") or ""
                summary = sem.get("analyst_summary") or raw_obj.get("analyst_summary") or ""
                if not summary and row.get("extraction_id"):
                    try:
                        summary = generate_financial_audit_report({
                            "document_type": "docx_knowledge" if row.get("doc_type") == "docx_knowledge" else "",
                            "doc_category": raw_obj.get("doc_category") or "",
                            "invoice_type": row.get("invoice_type") or "HOA_DON_BAN_HANG",
                            "filename": row.get("filename"),
                            "raw_json": raw_obj,
                            "invoice_number": row.get("invoice_number") or "",
                            "invoice_date": row.get("invoice_date") or "",
                            "vendor_name": row.get("vendor_name") or "",
                            "vendor_tax_id": row.get("vendor_tax_id") or "",
                            "buyer_name": row["buyer_name"],
                            "net_amount": row.get("net_amount") or 0,
                            "vat_amount": row.get("vat_amount") or 0,
                            "total_amount": row.get("total_amount") or 0,
                        }).get("executive_summary", "")
                    except Exception:
                        summary = ""
                row["analyst_summary"] = summary
                if row.get("doc_type") in ("docx_knowledge", "pdf_knowledge") or str(row.get("invoice_type") or "").upper() == "TAI_LIEU_NOI_BO":
                    paragraphs = raw_obj.get("paragraphs") or []
                    tables = raw_obj.get("tables") or []
                    table_excerpt = "\n".join(
                        " | ".join(str(cell) for cell in r if cell)
                        for table in tables
                        for r in (table.get("rows") or [])
                    )
                    row["knowledge_paragraph_count"] = int(raw_obj.get("paragraphs_count") or len(paragraphs))
                    row["knowledge_table_count"] = int(raw_obj.get("tables_count") or len(tables))
                    source_text = str(raw_obj.get("full_text") or "\n\n".join(str(p) for p in paragraphs))
                    row["knowledge_preview"] = "\n\n".join(part for part in (source_text, table_excerpt) if part)[:4000]
                else:
                    row["knowledge_paragraph_count"] = 0
                    row["knowledge_table_count"] = 0
                    row["knowledge_preview"] = ""
                # Do not send heavy raw_json blob on list response
                row.pop("raw_json", None)
                row.pop("semantic_audit", None)
                items.append(row)

            next_cursor = items[-1]["created_at"] if items and has_more else None

            # Tenant-isolated View-Scoped KPIs + Narrative (matches active folder / category)
            cur.execute(f"""
                SELECT d.id, d.status, d.doc_type, e.invoice_type, e.invoice_date, e.vendor_name,
                       e.vendor_tax_id, e.vat_amount, e.total_amount,
                       (SELECT COUNT(*) FROM validations v WHERE v.extraction_id = e.id AND v.status IN ('FAIL', 'WARNING')) as alert_hits
                FROM documents d
                LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE {kpi_where_sql}
            """, kpi_params)
            all_ws_rows = [dict(r) for r in cur.fetchall()]

            kpis = {
                "total_count": len(all_ws_rows),
                "approved_count": 0, "approved_amount": 0.0,
                "pending_count": 0, "pending_amount": 0.0,
                "processing_count": 0, "processing_amount": 0.0,
                "alert_count": 0, "alert_amount": 0.0,
            }
            for wr in all_ws_rows:
                st = wr.get("status") or "uploaded"
                amt = float(wr.get("total_amount") or 0.0)
                is_knowledge = (
                    wr.get("doc_type") in ("docx_knowledge", "pdf_knowledge")
                    or str(wr.get("invoice_type") or "").upper() == "TAI_LIEU_NOI_BO"
                )
                if st in ("approved", "reconciled", "exported"):
                    kpis["approved_count"] += 1
                    kpis["approved_amount"] += amt
                elif st in ("queued", "processing"):
                    kpis["processing_count"] += 1
                    kpis["processing_amount"] += amt
                elif st in ("uploaded", "extracted", "needs_review"):
                    if not (is_knowledge and st == "extracted"):
                        kpis["pending_count"] += 1
                        kpis["pending_amount"] += amt
                if st in ("error", "failed", "rejected") or (wr.get("alert_hits") or 0) > 0:
                    kpis["alert_count"] += 1
                    kpis["alert_amount"] += amt

            workspace_narrative = generate_workspace_narrative(all_ws_rows)

            return {
                "items": items,
                "next_cursor": next_cursor,
                "has_more": has_more,
                "kpis": kpis,
                "workspace_narrative": workspace_narrative,
            }

    @staticmethod
    def get_document(workspace_id: str, document_id: str) -> Optional[Dict[str, Any]]:
        """Fetch document details ensuring workspace isolation."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT d.*, e.id as extraction_id, e.invoice_number, e.vendor_name,
                       e.total_amount, e.confidence_score, e.raw_json
                FROM documents d
                LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.id = ? AND d.workspace_id = ?
            """, (document_id, workspace_id))
            row = cur.fetchone()
            return dict(row) if row else None

    @classmethod
    def move_document(cls, workspace_id: str, document_id: str, target_folder_id: Optional[str]) -> bool:
        """Moves document into a folder."""
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                UPDATE documents SET folder_id = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND workspace_id = ?
            """, (target_folder_id, document_id, workspace_id))
            return cur.rowcount > 0

    @classmethod
    def soft_delete_document(cls, workspace_id: str, document_id: str, user_id=None) -> bool:
        """Soft delete document to trash."""
        now = datetime.utcnow().isoformat()
        with get_db_cursor(commit=True) as cur:
            from src.reconcile.three_way_matcher import ThreeWayMatcher
            from src.rules.rule_pack import load_workspace_non_cash_rows, refresh_non_cash_validations

            begin_write_lock(cur, f"doc:{workspace_id}")
            previous = next((row for row in load_workspace_non_cash_rows(cur, workspace_id)
                             if row["id"] == document_id), None)
            cur.execute("""
                UPDATE documents SET deleted_at = ?
                WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL
            """, (now, document_id, workspace_id))
            if not cur.rowcount:
                return False
            ThreeWayMatcher.void_document_links(cur, workspace_id, document_id, user_id)
            if previous:
                refresh_non_cash_validations(cur, workspace_id, document_id, previous=previous)
            return True

    @classmethod
    def restore_document(cls, workspace_id: str, document_id: str) -> bool:
        """Restores soft-deleted document."""
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                UPDATE documents SET deleted_at = NULL
                WHERE id = ? AND workspace_id = ?
            """, (document_id, workspace_id))
            return cur.rowcount > 0

    CATEGORY_TYPE_MAP = {
        "invoice_gtgt": ("invoice_image", "HOA_DON_GTGT"),
        "invoice_ban_hang": ("invoice_image", "HOA_DON_BAN_HANG"),
        "invoice_xml_hddt": ("invoice_xml_hddt", "HOA_DON_XML"),
        "contract_quote": ("invoice_pdf_digital", "HOP_DONG_BAO_GIA"),
        "financial_report": ("invoice_pdf_digital", "BAO_CAO_TAI_CHINH"),
        "bank_voucher": ("invoice_pdf_digital", "UY_NHIEM_CHI"),
        "warehouse_cash_voucher": ("invoice_pdf_digital", "PHIEU_KHO"),
        "tax_payroll": ("invoice_pdf_digital", "THUE_TNCN_LUONG"),
        "spreadsheet": ("spreadsheet", "BANG_KE_EXCEL"),
        "docx_knowledge": ("docx_knowledge", "TAI_LIEU_NOI_BO"),
    }

    @classmethod
    def update_document_category(cls, workspace_id: str, document_id: str, category: str) -> Optional[Dict[str, Any]]:
        """Updates document category tag (Hybrid Auto-Scan + Manual Override) with strict tenant isolation."""
        cat = (category or "").strip().lower()
        if cat not in cls.CATEGORY_TYPE_MAP:
            raise DocumentError(f"Tag phân loại '{category}' không hợp lệ.")
        mapped_doc_type, mapped_inv_type = cls.CATEGORY_TYPE_MAP[cat]

        with get_db_cursor(commit=True) as cur:
            cur.execute(
                "SELECT id, filename, doc_type, status FROM documents WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL",
                (document_id, workspace_id),
            )
            doc = cur.fetchone()
            if not doc:
                return None

            # Only change documents.doc_type when switching to/from knowledge or spreadsheet
            new_doc_type = mapped_doc_type if cat in ("docx_knowledge", "spreadsheet", "invoice_xml_hddt") else doc["doc_type"]
            new_status = doc["status"]
            if cat == "docx_knowledge" and doc["status"] == "needs_review":
                new_status = "extracted"
            elif cat != "docx_knowledge" and doc["doc_type"] == "docx_knowledge" and doc["status"] == "extracted":
                new_status = "needs_review"

            cur.execute(
                "UPDATE documents SET doc_type = ?, status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND workspace_id = ?",
                (new_doc_type, new_status, document_id, workspace_id),
            )

            cur.execute(
                "SELECT id, invoice_number, invoice_date, vendor_name, vendor_tax_id, net_amount, vat_amount, total_amount, raw_json, semantic_audit FROM extractions WHERE document_id = ? AND is_current = 1",
                (document_id,),
            )
            ext = cur.fetchone()
            if ext:
                raw_obj = {}
                try:
                    raw_obj = json.loads(ext["raw_json"] or "{}")
                    if not isinstance(raw_obj, dict):
                        raw_obj = {}
                except Exception:
                    raw_obj = {}
                sem_obj = {}
                try:
                    sem_obj = json.loads(ext["semantic_audit"] or "{}")
                    if not isinstance(sem_obj, dict):
                        sem_obj = {}
                except Exception:
                    sem_obj = {}

                raw_obj["doc_category"] = cat
                sem_obj["doc_category"] = cat
                report = generate_financial_audit_report({
                    "document_type": "docx_knowledge" if cat == "docx_knowledge" else "",
                    "doc_category": cat,
                    "invoice_type": mapped_inv_type,
                    "filename": doc["filename"],
                    "raw_json": raw_obj,
                    "invoice_number": ext["invoice_number"] or "",
                    "invoice_date": ext["invoice_date"] or "",
                    "vendor_name": ext["vendor_name"] or "",
                    "vendor_tax_id": ext["vendor_tax_id"] or "",
                    "net_amount": ext["net_amount"] or 0,
                    "vat_amount": ext["vat_amount"] or 0,
                    "total_amount": ext["total_amount"] or 0,
                })
                raw_obj["analyst_summary"] = report.get("executive_summary", "")
                raw_obj["analyst_report"] = report
                sem_obj["analyst_summary"] = report.get("executive_summary", "")
                sem_obj["analyst_report"] = report

                cur.execute("""
                    UPDATE extractions
                    SET invoice_type = ?, raw_json = ?, semantic_audit = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (
                    mapped_inv_type,
                    json.dumps(raw_obj, ensure_ascii=False),
                    json.dumps(sem_obj, ensure_ascii=False),
                    ext["id"],
                ))

        try:
            from src.rag.kb_service import KBService
            KBService.index_document(document_id, workspace_id=workspace_id)
        except Exception:
            pass

        return {
            "document_id": document_id,
            "doc_category": cat,
            "invoice_type": mapped_inv_type,
            "doc_type": new_doc_type,
            "status": new_status,
        }
