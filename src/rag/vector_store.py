# -*- coding: utf-8 -*-
"""
Local Invoice Vector Store
==========================
Bộ lưu trữ và tìm kiếm vector tương đồng dựa trên SQLite WAL và NumPy.
- Lưu trữ nhúng vector 384-chiều (float32) dạng BLOB.
- Lọc TRƯỚC theo workspace_id và kb_id trước khi tính cosine,
  triệt tiêu 100% rủi ro rò rỉ dữ liệu giữa các workspace (Tenant Isolation).
- Tính toán cosine similarity tốc độ cao bằng phép nhân ma trận NumPy (Vectorized).
"""
from __future__ import annotations

from array import array as _farray
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

from src.database import get_db_cursor
from src.rag.embedder import EMBEDDING_DIM, LocalCPUEmbedder

logger = logging.getLogger("invoice_api.vector_store")


class LocalInvoiceVectorStore:
    """
    Kho vector cục bộ (SQLite + NumPy) cho RAG theo workspace.
    """

    def __init__(self, embedder: Optional[LocalCPUEmbedder] = None):
        self.embedder = embedder or LocalCPUEmbedder.get_instance()

    def add_chunks(self, chunks: List[Dict[str, Any]], embeddings: Optional[np.ndarray] = None) -> int:
        """
        Lưu danh sách chunks văn bản kèm vector embedding vào SQLite.
        """
        if not chunks:
            return 0

        # Nếu chưa truyền embeddings, tự động tính bằng LocalCPUEmbedder
        if embeddings is None:
            texts = [c["content"] for c in chunks]
            embeddings = self.embedder.embed_texts(texts)

        inserted_count = 0
        with get_db_cursor(commit=True) as cur:
            for idx, c in enumerate(chunks):
                vec = embeddings[idx]
                if np is not None:
                    blob = vec.astype(np.float32).tobytes()
                elif hasattr(vec, "tobytes"):
                    blob = vec.tobytes()
                else:
                    blob = _farray("f", vec).tobytes()
                meta_json = json.dumps(c.get("metadata") or {}, ensure_ascii=False)

                cur.execute("""
                    INSERT INTO rag_chunks (
                        id, workspace_id, kb_id, document_id, chunk_type,
                        title, content, metadata_json, embedding_blob
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        workspace_id = excluded.workspace_id,
                        kb_id = excluded.kb_id,
                        document_id = excluded.document_id,
                        chunk_type = excluded.chunk_type,
                        title = excluded.title,
                        content = excluded.content,
                        metadata_json = excluded.metadata_json,
                        embedding_blob = excluded.embedding_blob
                """, (
                    c["id"],
                    c["workspace_id"],
                    c.get("kb_id"),
                    c["document_id"],
                    c.get("chunk_type", "text_passage"),
                    c.get("title", ""),
                    c["content"],
                    meta_json,
                    blob
                ))
                inserted_count += 1

        logger.info("[VectorStore] Successfully indexed %d chunks into SQLite.", inserted_count)
        return inserted_count

    def search(
        self,
        workspace_id: str,
        query: str,
        top_k: int = 5,
        kb_id: Optional[str] = None,
        document_id: Optional[str] = None,
        chunk_type: Optional[str] = None,
        exclude_chunk_types: Optional[List[str]] = None,
        min_similarity: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """
        Tìm kiếm vector ngữ nghĩa có lọc cách ly tenant nghiêm ngặt:
        1. Lọc bản ghi bằng SQL: WHERE rc.workspace_id = ? và loại bỏ tài liệu đã xóa mềm.
        2. Tải ma trận vector của workspace đó và tính dot product (cosine).
        3. Sắp xếp điểm tương đồng giảm dần và trả về top_k kết quả >= effective_min.
        """
        query_vec = self.embedder.embed_query(query)
        effective_min = (
            float(min_similarity)
            if min_similarity is not None
            else self.embedder.recommended_min_similarity(
                "legal" if chunk_type == "legal_clause" else "content"
            )
        )

        # ── 1. LỌC TRƯỚC KHI TÍNH COSINE (TENANT ISOLATION + SOFT DELETE GUARD) ──
        query_sql = """
            SELECT rc.id, rc.workspace_id, rc.kb_id, rc.document_id, rc.chunk_type,
                   rc.title, rc.content, rc.metadata_json, rc.embedding_blob
            FROM rag_chunks rc
            LEFT JOIN documents d
              ON d.id = rc.document_id AND d.workspace_id = rc.workspace_id
            WHERE rc.workspace_id = ?
              AND (rc.chunk_type = 'legal_clause' OR (d.id IS NOT NULL AND d.deleted_at IS NULL))
        """
        params: List[Any] = [workspace_id]

        if kb_id:
            query_sql += " AND rc.kb_id = ?"
            params.append(kb_id)
        if document_id:
            query_sql += " AND rc.document_id = ?"
            params.append(document_id)
        if chunk_type:
            query_sql += " AND rc.chunk_type = ?"
            params.append(chunk_type)
        if exclude_chunk_types:
            clean_excluded = [str(ct).strip() for ct in exclude_chunk_types if str(ct).strip()]
            if clean_excluded:
                ph = ",".join(["?"] * len(clean_excluded))
                query_sql += f" AND rc.chunk_type NOT IN ({ph})"
                params.extend(clean_excluded)

        with get_db_cursor(commit=False) as cur:
            cur.execute(query_sql, tuple(params))
            rows = cur.fetchall()

        if not rows:
            return []

        # ── 2. TÍNH TOÁN COSINE SIMILARITY (NUMPY HOẶC PURE-PYTHON) ──
        blobs = []
        valid_rows = []
        for r in rows:
            b = r["embedding_blob"]
            if b and len(b) == EMBEDDING_DIM * 4:  # float32 = 4 bytes
                blobs.append(b)
                valid_rows.append(r)

        if not valid_rows:
            return []

        if np is not None:
            matrix = np.frombuffer(b"".join(blobs), dtype=np.float32).reshape(len(valid_rows), EMBEDDING_DIM)
            # Vì vector đã chuẩn hóa L2, dot product chính là cosine similarity
            scores = np.dot(matrix, query_vec)
            indexed_scores = [(idx, float(scores[idx])) for idx in range(len(valid_rows))]
        else:
            indexed_scores = []
            for idx, b in enumerate(blobs):
                row_vec = _farray("f")
                row_vec.frombytes(bytes(b))
                indexed_scores.append((idx, float(sum(a * c for a, c in zip(row_vec, query_vec)))))

        # ── 3. LỌC & SẮP XẾP TOP-K ──
        indexed_scores.sort(key=lambda x: x[1], reverse=True)

        results = []
        for idx, score in indexed_scores:
            if score < effective_min:
                break
            r = valid_rows[idx]
            meta = {}
            try:
                meta = json.loads(r["metadata_json"] or "{}")
            except Exception:
                pass

            results.append({
                "id": r["id"],
                "score": round(score, 4),
                "title": r["title"],
                "content": r["content"],
                "chunk_type": r["chunk_type"],
                "document_id": r["document_id"],
                "workspace_id": r["workspace_id"],
                "kb_id": r["kb_id"],
                "metadata": meta,
            })
            if len(results) >= top_k:
                break

        return results

    def delete_document_chunks(self, workspace_id: str, document_id: str) -> int:
        """Xóa toàn bộ chunks của 1 tài liệu trong workspace."""
        with get_db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM rag_chunks WHERE workspace_id = ? AND document_id = ?", (workspace_id, document_id))
            return cur.rowcount

    def delete_kb_chunks(self, workspace_id: str, kb_id: str) -> int:
        """Xóa toàn bộ chunks của 1 Knowledge Base."""
        with get_db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM rag_chunks WHERE workspace_id = ? AND kb_id = ?", (workspace_id, kb_id))
            return cur.rowcount

    def count_chunks(self, workspace_id: str, kb_id: Optional[str] = None) -> int:
        """Đếm số lượng chunks trong kho vector của workspace."""
        with get_db_cursor(commit=False) as cur:
            if kb_id:
                cur.execute("SELECT COUNT(*) FROM rag_chunks WHERE workspace_id = ? AND kb_id = ?", (workspace_id, kb_id))
            else:
                cur.execute("SELECT COUNT(*) FROM rag_chunks WHERE workspace_id = ?", (workspace_id,))
            row = cur.fetchone()
            return row[0] if row else 0
