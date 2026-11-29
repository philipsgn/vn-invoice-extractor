# -*- coding: utf-8 -*-
"""
Copilot Engine
==============
Động cơ trợ lý tài chính & pháp lý AI theo workspace:
- Định tuyến ý định thông minh (Intent Router: Analytics SQL vs Vector Search vs Legal KB).
- Kẹp tài nguyên nghiêm ngặt: Duy nhất 1 truy vấn LLM đồng thời (threading.Semaphore(1)), 2 luồng CPU.
- Hỗ trợ Qwen 2.5 1.5B GGUF qua llama-cpp-python.
- Chế độ dự phòng hoàn hảo (Fallback Template Mode): Nếu chưa có file GGUF hoặc thư viện llama-cpp,
  hệ thống tự động chuyển sang sinh báo cáo cấu trúc, bảng số liệu và trích dẫn chuẩn xác,
  tuyệt đối không bị lỗi 500 và không bịa đặt số liệu (Zero Hallucination).
- Sinh phản hồi dạng dòng (Server-Sent Events - SSE) và lưu lịch sử chat theo phiên.
"""

import json
import logging
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Tuple

from src.database import get_db_cursor
from src.rag.analytics_tools import AnalyticsTools
from src.rag.router import IntentRouter
from src.rag.vector_store import LocalInvoiceVectorStore

logger = logging.getLogger("invoice_api.copilot_engine")

# Giới hạn 1 truy vấn LLM đồng thời để bảo vệ CPU i3 & RAM
_LLM_SEMAPHORE = threading.Semaphore(1)


class CopilotEngine:
    """
    Trợ lý RAG thông minh cho hóa đơn và pháp luật thuế.
    """

    def __init__(self, gguf_model_path: Optional[str] = None):
        self.gguf_path = gguf_model_path or "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
        self._llm = None
        self._llm_tried = False

    def _get_llm(self):
        """Khởi tạo llama-cpp-python nếu có sẵn tệp GGUF."""
        if self._llm is not None:
            return self._llm
        if self._llm_tried:
            return None

        self._llm_tried = True
        try:
            p = Path(self.gguf_path)
            if p.is_file():
                from llama_cpp import Llama
                self._llm = Llama(
                    model_path=str(p),
                    n_threads=2,
                    n_ctx=2048,
                    verbose=False,
                )
                logger.info("[CopilotEngine] Loaded local GGUF model from %s", self.gguf_path)
            else:
                logger.info("[CopilotEngine] GGUF model file not found at %s. Using Fallback Template Mode.", self.gguf_path)
        except Exception as e:
            logger.warning("[CopilotEngine] llama-cpp initialization failed (%s). Using Fallback Template Mode.", e)
            self._llm = None
        return self._llm

    def query(
        self,
        workspace_id: str,
        user_prompt: str,
        session_id: Optional[str] = None,
        scope_type: str = "workspace",
        scope_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Xử lý câu hỏi của người dùng và trả về kết quả JSON đồng bộ.
        """
        routed = IntentRouter.route_query(user_prompt)
        primary_intent = routed["primary_intent"]
        sub_type = routed.get("sub_type", "")
        params = routed.get("params", {})

        answer_text = ""
        citations = []

        # ── NHÁNH 1: SỐ LIỆU TÀI CHÍNH / TỔNG HỢP SQL ──
        if primary_intent == "ANALYTICS_SQL":
            if sub_type == "TOTAL_EXPENSE":
                res = AnalyticsTools.get_total_expense(
                    workspace_id,
                    month=params.get("month"),
                    year=params.get("year"),
                    folder_id=scope_id if scope_type == "folder" else None,
                )
                answer_text = res["narrative"]
                citations = res["citations"]
            elif sub_type == "TOP_VENDORS":
                res = AnalyticsTools.get_top_vendors(workspace_id, limit=params.get("limit", 5))
                answer_text = res["narrative"]
                citations = res["citations"]
            elif sub_type == "NON_CASH_REQUIRED_INVOICES":
                res = AnalyticsTools.get_non_cash_required_invoices(workspace_id)
                answer_text = res["narrative"]
                citations = res["citations"]
            elif sub_type == "LARGE_INVOICES_BY_AMOUNT":
                res = AnalyticsTools.get_invoices_above_amount(
                    workspace_id, threshold=params["threshold"], inclusive=params["inclusive"]
                )
                answer_text = res["narrative"]
                citations = res["citations"]
            elif sub_type == "UNMATCHED_INVOICES":
                res = AnalyticsTools.get_unmatched_invoices(workspace_id)
                answer_text = res["narrative"]
                citations = res["citations"]

        # ── NHÁNH 2: TRA CỨU PHÁP LUẬT THUẾ (LEGAL KB) ──
        elif primary_intent == "LEGAL_COMPLIANCE":
            from src.rag.kb_service import KBService

            store = LocalInvoiceVectorStore()
            KBService.ensure_statutory_chunks(workspace_id, store)
            legal_hits = store.search(
                workspace_id=workspace_id,
                query=user_prompt,
                top_k=3,
                chunk_type="legal_clause",
                min_similarity=0.15,
            )
            if legal_hits:
                sections = []
                for h in legal_hits:
                    meta = h["metadata"]
                    window = ""
                    if meta.get("effective_from"):
                        window = f"\nPhạm vi: từ {meta['effective_from']}"
                        if meta.get("effective_to"):
                            window += f" đến trước {meta['effective_to']}"
                    sections.append(f"### {h['title']}{window}\n{h['content']}")
                    citations.append({
                        "document_id": h["document_id"],
                        "invoice_number": h["metadata"].get("law_code", "Luật thuế"),
                        "page": 1,
                        "field": h["metadata"].get("field_ref", ""),
                        "label": f"Pháp điển: {h['title']}"
                    })
                answer_text = (
                    "Các điều khoản tham chiếu theo thời kỳ:\n\n"
                    + "\n\n---\n\n".join(sections)
                )
            else:
                answer_text = "Không tìm thấy điều khoản pháp luật tương ứng trong kho tri thức của workspace."

        # ── NHÁNH 3: TÌM KIẾM NỘI DUNG VĂN BẢN / CHỨNG TỪ (CONTENT VECTOR) ──
        else:
            store = LocalInvoiceVectorStore()
            hits = store.search(
                workspace_id=workspace_id,
                query=user_prompt,
                top_k=4,
                document_id=scope_id if scope_type == "document" else None,
                min_similarity=0.20,
            )

            if not hits:
                answer_text = "Không tìm thấy thông tin trong kho tài liệu của workspace."
            else:
                llm = self._get_llm()
                if llm is not None and _LLM_SEMAPHORE.acquire(blocking=False):
                    try:
                        # Ghép context và gọi Qwen 2.5
                        context_passages = "\n\n".join([f"[{h['title']}]: {h['content']}" for h in hits])
                        prompt_system = "Bạn là trợ lý kế toán chuyên nghiệp. Chỉ trả lời dựa trên ngữ cảnh được cung cấp. Nếu không có thông tin, hãy trả lời 'không tìm thấy trong kho'."
                        prompt_full = f"<|im_start|>system\n{prompt_system}<|im_end|>\n<|im_start|>user\nNgữ cảnh:\n{context_passages}\n\nCâu hỏi: {user_prompt}<|im_end|>\n<|im_start|>assistant\n"
                        resp = llm(prompt_full, max_tokens=512, stop=["<|im_end|>"], temperature=0.2)
                        answer_text = resp["choices"][0]["text"].strip()
                    finally:
                        _LLM_SEMAPHORE.release()
                else:
                    # Fallback Template Mode
                    formatted_hits = []
                    for h in hits:
                        inv_no = h["metadata"].get("invoice_number", "Chứng từ")
                        page = h["metadata"].get("page", 1)
                        formatted_hits.append(f"- **[p.{page} · Hóa đơn #{inv_no}] {h['title']}**:\n  {h['content']}")
                    answer_text = (
                        f"Dựa trên các tài liệu tìm thấy trong kho:\n\n"
                        + "\n\n".join(formatted_hits)
                    )

                for h in hits:
                    inv_no = h["metadata"].get("invoice_number", "HĐ")
                    page = h["metadata"].get("page", 1)
                    citations.append({
                        "document_id": h["document_id"],
                        "invoice_number": inv_no,
                        "page": page,
                        "field": h["metadata"].get("field_ref", ""),
                        "label": f"p.{page} · Hóa đơn #{inv_no}"
                    })

        # Lưu tin nhắn vào lịch sử nếu có session_id
        if session_id:
            cls = self.__class__
            cls.add_message(session_id, "user", user_prompt)
            cls.add_message(session_id, "assistant", answer_text, intent=primary_intent, citations=citations)

        return {
            "answer": answer_text,
            "citations": citations,
            "intent": primary_intent,
            "sub_type": sub_type,
            "session_id": session_id,
        }

    def stream_chat(
        self,
        workspace_id: str,
        user_prompt: str,
        session_id: Optional[str] = None,
        scope_type: str = "workspace",
        scope_id: Optional[str] = None,
    ) -> Generator[str, None, None]:
        """
        Sinh luồng phản hồi SSE cho giao diện người dùng.
        """
        # Gọi xử lý logic
        result = self.query(
            workspace_id=workspace_id,
            user_prompt=user_prompt,
            session_id=session_id,
            scope_type=scope_type,
            scope_id=scope_id,
        )

        full_text = result["answer"]
        citations = result["citations"]
        intent = result["intent"]

        # Stream theo từng cụm từ (token chunk simulation cho mượt mà)
        words = full_text.split(" ")
        for i in range(0, len(words), 3):
            chunk = " ".join(words[i : i + 3]) + " "
            payload = json.dumps({"token": chunk, "done": False}, ensure_ascii=False)
            yield f"data: {payload}\n\n"
            time.sleep(0.02)  # Delay nhẹ giả lập streaming mượt

        # Gửi sự kiện kết thúc kèm danh sách trích dẫn đầy đủ
        final_payload = json.dumps({
            "token": "",
            "done": True,
            "citations": citations,
            "intent": intent,
            "full_text": full_text
        }, ensure_ascii=False)
        yield f"data: {final_payload}\n\n"

    # ── SESSION MANAGEMENT ──────────────────────────────────────────────────

    @classmethod
    def create_session(
        cls,
        workspace_id: str,
        user_id: str,
        title: str = "Phiên trò chuyện mới",
        scope_type: str = "workspace",
        scope_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Khởi tạo phiên trò chuyện Copilot mới."""
        sess_id = f"sess_{uuid.uuid4().hex[:12]}"
        now_dt = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO copilot_sessions (id, workspace_id, user_id, title, scope_type, scope_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (sess_id, workspace_id, user_id, title, scope_type, scope_id, now_dt, now_dt))

        return {
            "session_id": sess_id,
            "workspace_id": workspace_id,
            "title": title,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "created_at": now_dt,
        }

    @classmethod
    def list_sessions(cls, workspace_id: str, user_id: str) -> List[Dict[str, Any]]:
        """Lấy danh sách các phiên trò chuyện của người dùng."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT s.*, (SELECT COUNT(*) FROM copilot_messages m WHERE m.session_id = s.id) as message_count
                FROM copilot_sessions s
                WHERE s.workspace_id = ? AND s.user_id = ?
                ORDER BY s.updated_at DESC
            """, (workspace_id, user_id))
            return [dict(r) for r in cur.fetchall()]

    @staticmethod
    def session_belongs_to(workspace_id: str, user_id: str, session_id: str) -> bool:
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT 1 FROM copilot_sessions WHERE workspace_id = ? AND user_id = ? AND id = ?
            """, (workspace_id, user_id, session_id))
            return cur.fetchone() is not None

    @classmethod
    def get_session_messages(cls, session_id: str) -> List[Dict[str, Any]]:
        """Lấy toàn bộ tin nhắn trong một phiên trò chuyện."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT * FROM copilot_messages
                WHERE session_id = ?
                ORDER BY created_at ASC
            """, (session_id,))
            rows = [dict(r) for r in cur.fetchall()]
            for r in rows:
                try:
                    r["citations"] = json.loads(r.get("citations_json") or "[]")
                except Exception:
                    r["citations"] = []
            return rows

    @classmethod
    def add_message(
        cls,
        session_id: str,
        role: str,
        content: str,
        intent: Optional[str] = None,
        citations: Optional[List[dict]] = None,
    ) -> str:
        """Ghi tin nhắn mới vào phiên chat."""
        msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        now_dt = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cit_json = json.dumps(citations or [], ensure_ascii=False)

        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO copilot_messages (id, session_id, role, content, intent, citations_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (msg_id, session_id, role, content, intent, cit_json, now_dt))

            cur.execute("""
                UPDATE copilot_sessions SET updated_at = ? WHERE id = ?
            """, (now_dt, session_id))

        return msg_id
