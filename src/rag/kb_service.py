# -*- coding: utf-8 -*-
"""
Knowledge Base Service
======================
Quản lý vòng đời Knowledge Base và tự động lập chỉ mục (Auto-indexing):
- Tạo, sửa, xóa Knowledge Base theo workspace hoặc folder.
- Tự động cắt khúc và lập chỉ mục hóa đơn khi trích xuất xong (extracted / approved).
- Lập chỉ mục tài liệu văn bản tri thức (DOCX, PDF scan/digital).
- Tích hợp sẵn cơ sở tri thức pháp lý thuế (Thông tư 219, Thông tư 78).
"""

import json
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.database import get_db_cursor
from src.rag.chunker import DocumentChunker
from src.rag.vector_store import LocalInvoiceVectorStore

logger = logging.getLogger("invoice_api.kb_service")


class KBService:
    """
    Quản lý các kho tri thức và tác vụ lập chỉ mục RAG.
    """

    @classmethod
    def create_kb(
        cls,
        workspace_id: str,
        name: str,
        description: str = "",
        folder_id: Optional[str] = None,
        doc_types: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Tạo mới một Knowledge Base trong workspace."""
        kb_id = f"kb_{uuid.uuid4().hex[:10]}"
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        doc_types_json = json.dumps(doc_types or ["all"])

        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO knowledge_bases (id, workspace_id, folder_id, name, description, doc_types_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (kb_id, workspace_id, folder_id, name, description, doc_types_json, now_str, now_str))

        logger.info("[KBService] Created Knowledge Base %s: %s for ws=%s", kb_id, name, workspace_id)
        return {
            "id": kb_id,
            "workspace_id": workspace_id,
            "folder_id": folder_id,
            "name": name,
            "description": description,
            "doc_types": doc_types or ["all"],
            "created_at": now_str,
        }

    @classmethod
    def list_kbs(cls, workspace_id: str) -> List[Dict[str, Any]]:
        """Lấy danh sách các Knowledge Base trong workspace kèm số lượng chunks."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT k.*, f.name as folder_name,
                       (SELECT COUNT(*) FROM rag_chunks c WHERE c.kb_id = k.id) as chunk_count
                FROM knowledge_bases k
                LEFT JOIN folders f ON k.folder_id = f.id
                WHERE k.workspace_id = ?
                ORDER BY k.created_at DESC
            """, (workspace_id,))
            rows = [dict(r) for r in cur.fetchall()]
            for r in rows:
                try:
                    r["doc_types"] = json.loads(r.get("doc_types_json") or '["all"]')
                except Exception:
                    r["doc_types"] = ["all"]
            return rows

    @classmethod
    def get_kb(cls, workspace_id: str, kb_id: str) -> Optional[Dict[str, Any]]:
        """Lấy thông tin chi tiết của 1 Knowledge Base."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT k.*, (SELECT COUNT(*) FROM rag_chunks c WHERE c.kb_id = k.id) as chunk_count
                FROM knowledge_bases k
                WHERE k.workspace_id = ? AND k.id = ?
            """, (workspace_id, kb_id))
            row = cur.fetchone()
            if not row:
                return None
            res = dict(row)
            try:
                res["doc_types"] = json.loads(res.get("doc_types_json") or '["all"]')
            except Exception:
                res["doc_types"] = ["all"]
            return res

    @classmethod
    def delete_kb(cls, workspace_id: str, kb_id: str) -> bool:
        """Xóa một Knowledge Base và toàn bộ chunks liên kết."""
        store = LocalInvoiceVectorStore()
        store.delete_kb_chunks(workspace_id, kb_id)

        with get_db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM knowledge_bases WHERE workspace_id = ? AND id = ?", (workspace_id, kb_id))
            return cur.rowcount > 0

    @classmethod
    def index_document(
        cls,
        document_id: str,
        workspace_id: Optional[str] = None,
        kb_id: Optional[str] = None,
    ) -> int:
        """
        Lập chỉ mục vector cho 1 tài liệu vào Vector Store.
        Tự động phân khúc theo loại tài liệu (Hóa đơn vs Văn bản thường).
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT d.id as document_id, d.id as doc_id, d.workspace_id, d.filename, d.doc_type, d.status,
                       e.id as extraction_id, e.invoice_type, e.invoice_number, e.invoice_series, e.invoice_date,
                       e.vendor_name, e.vendor_tax_id, e.vendor_address,
                       e.buyer_name, e.buyer_tax_id, e.buyer_address,
                       e.net_amount, e.vat_rate, e.vat_amount, e.total_amount,
                       e.total_in_words, e.payment_method, e.raw_json,
                       r.reconcile_status
                FROM documents d
                LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                LEFT JOIN reconciliations r ON d.id = r.document_id
                WHERE d.id = ?
            """, (document_id,))
            doc_row = cur.fetchone()
            if not doc_row:
                return 0

            doc = dict(doc_row)
            ws_id = workspace_id or doc["workspace_id"]

            # Nạp line items nếu là hóa đơn
            ext_id = doc.get("extraction_id")
            line_items = []
            if ext_id:
                cur.execute("""
                    SELECT line_no, description, unit, quantity, unit_price,
                           total_amount, vat_rate, vat_amount
                    FROM line_items
                    WHERE extraction_id = ?
                    ORDER BY line_no ASC
                """, (ext_id,))
                line_items = [dict(li) for li in cur.fetchall()]

            doc["line_items"] = line_items

        # Xóa các chunk cũ của tài liệu này để tránh trùng lặp
        store = LocalInvoiceVectorStore()
        store.delete_document_chunks(ws_id, document_id)

        chunks = []
        if doc.get("doc_type") in ("docx_knowledge", "pdf_knowledge") or str(doc.get("invoice_type") or "").upper() == "TAI_LIEU_NOI_BO":
            raw = doc.get("raw_json") or "{}"
            try:
                parsed = json.loads(raw) if isinstance(raw, str) else raw
            except (TypeError, ValueError):
                parsed = {}
            parsed = parsed if isinstance(parsed, dict) else {}
            paragraphs = parsed.get("paragraphs") or []
            table_rows = [
                " | ".join(str(cell) for cell in row if cell)
                for table in (parsed.get("tables") or [])
                for row in (table.get("rows") or [])
            ]
            source_text = parsed.get("full_text") or "\n\n".join(str(p) for p in paragraphs)
            source_text = "\n".join(part for part in (source_text, "\n".join(table_rows)) if part).strip()
            chunks = DocumentChunker.chunk_text_document(
                text=source_text,
                document_id=document_id,
                title=doc.get("filename", "Tài liệu tri thức"),
                workspace_id=ws_id,
                kb_id=kb_id,
            )
        elif doc.get("extraction_id") or doc.get("doc_type") in ("invoice_image", "invoice_pdf_scan", "invoice_pdf_digital", "invoice_xml_hddt"):
            chunks = DocumentChunker.chunk_invoice(doc, workspace_id=ws_id, kb_id=kb_id)
        else:
            chunks = DocumentChunker.chunk_text_document(
                text=doc.get("filename", ""),
                document_id=document_id,
                title=doc.get("filename", ""),
                workspace_id=ws_id,
                kb_id=kb_id,
            )

        if not chunks:
            return 0

        indexed_count = store.add_chunks(chunks)
        return indexed_count

    @staticmethod
    def ensure_statutory_chunks(workspace_id: str, store: LocalInvoiceVectorStore) -> None:
        """Backfill and update curated legal references for existing workspaces."""
        chunks = DocumentChunker.get_statutory_legal_chunks(workspace_id)
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT id, title, content, metadata_json FROM rag_chunks
                WHERE workspace_id = ? AND chunk_type = 'legal_clause'
            """, (workspace_id,))
            existing = {row["id"]: (row["title"], row["content"], row["metadata_json"]) for row in cur.fetchall()}
        changed = [
            chunk for chunk in chunks
            if existing.get(chunk["id"]) != (
                chunk["title"], chunk["content"], json.dumps(chunk["metadata"], ensure_ascii=False)
            )
        ]
        if changed:
            store.add_chunks(changed)

    @classmethod
    def reindex_workspace(cls, workspace_id: str, kb_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Lập chỉ mục toàn bộ tài liệu trong workspace và nạp kho pháp lý thuế (TT 219, TT 78).
        """
        store = LocalInvoiceVectorStore()

        # 1. Nạp các điều khoản pháp lý chuẩn
        legal_chunks = DocumentChunker.get_statutory_legal_chunks(workspace_id)
        store.add_chunks(legal_chunks)

        # 2. Quét toàn bộ hóa đơn đã trích xuất trong workspace
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT d.id FROM documents d
                WHERE d.workspace_id = ? AND d.deleted_at IS NULL AND d.doc_type != 'bank_statement'
            """, (workspace_id,))
            doc_ids = [r["id"] for r in cur.fetchall()]

        total_chunks = len(legal_chunks)
        indexed_docs = 0
        for doc_id in doc_ids:
            c_count = cls.index_document(doc_id, workspace_id=workspace_id, kb_id=kb_id)
            total_chunks += c_count
            if c_count > 0:
                indexed_docs += 1

        logger.info("[KBService] Reindexed workspace %s: %d docs, %d chunks.", workspace_id, indexed_docs, total_chunks)
        return {
            "workspace_id": workspace_id,
            "indexed_documents": indexed_docs,
            "total_chunks": total_chunks,
        }
