# -*- coding: utf-8 -*-
"""
RAG & Copilot Blueprint
=======================
REST & SSE Endpoints cho Knowledge Base và AI Copilot:
- GET/POST/DELETE /api/v1/workspaces/<ws_id>/kbs : Quản lý Knowledge Bases
- POST /api/v1/workspaces/<ws_id>/kbs/reindex : Lập chỉ mục lại toàn bộ kho tri thức
- POST /api/v1/workspaces/<ws_id>/copilot/query : Hỏi đáp đồng bộ
- POST /api/v1/workspaces/<ws_id>/copilot/chat : Hỏi đáp dòng thời gian thực (SSE)
- GET/POST /api/v1/workspaces/<ws_id>/copilot/sessions : Quản lý phiên trò chuyện
"""

import json
import uuid
from flask import Blueprint, Response, g, jsonify, request
from src.rag.copilot_engine import CopilotEngine
from src.rag.kb_service import KBService
from src.services.workspace_service import WorkspaceError, WorkspaceService

rag_bp = Blueprint("rag_bp", __name__)


def _req_id() -> str:
    return str(getattr(g, "request_id", None) or f"req_{uuid.uuid4().hex[:10]}")


def _current_user_id() -> str:
    uid = getattr(g, "user_id", None)
    if not uid:
        raise PermissionError("Chưa xác thực phiên đăng nhập.")
    return uid


# ── 1. KNOWLEDGE BASE MANAGEMENT ─────────────────────────────────────────────

@rag_bp.route("/api/v1/workspaces/<workspace_id>/kbs", methods=["GET"])
def list_kbs(workspace_id):
    """Lấy danh sách các Knowledge Base trong workspace."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        kbs = KBService.list_kbs(workspace_id)
        return jsonify({"success": True, "data": {"items": kbs, "count": len(kbs)}, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/kbs", methods=["POST"])
def create_kb(workspace_id):
    """Tạo mới một Knowledge Base."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": "Payload JSON không hợp lệ."}, "request_id": req_id}), 400
        name = data.get("name", "Kho tri thức chung")
        description = data.get("description", "")
        folder_id = data.get("folder_id")
        doc_types = data.get("doc_types", ["all"])

        kb = KBService.create_kb(
            workspace_id=workspace_id,
            name=name,
            description=description,
            folder_id=folder_id,
            doc_types=doc_types,
        )
        return jsonify({"success": True, "data": kb, "error": None, "request_id": req_id}), 201
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/kbs/<kb_id>", methods=["DELETE"])
def delete_kb(workspace_id, kb_id):
    """Xóa một Knowledge Base."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "chief")
        deleted = KBService.delete_kb(workspace_id, kb_id)
        return jsonify({"success": deleted, "data": {"deleted": deleted}, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/kbs/reindex", methods=["POST"])
def reindex_all(workspace_id):
    """Lập chỉ mục lại toàn bộ tài liệu trong workspace."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        res = KBService.reindex_workspace(workspace_id)
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


# ── 2. COPILOT QUERY & SSE STREAMING ─────────────────────────────────────────

@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/query", methods=["POST"])
def copilot_query(workspace_id):
    """Truy vấn câu hỏi tới Copilot (Đồng bộ)."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": "Payload JSON không hợp lệ."}, "request_id": req_id}), 400
        prompt = str(data.get("prompt") or "").strip()
        session_id = data.get("session_id")
        scope_type = data.get("scope_type", "workspace")
        scope_id = data.get("scope_id")

        if not prompt:
            return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": "Câu hỏi không được rỗng."}, "request_id": req_id}), 400

        if session_id and not CopilotEngine.session_belongs_to(workspace_id, user_id, session_id):
            return jsonify({"success": False, "error": {"code": "SESSION_NOT_FOUND"}, "request_id": req_id}), 404
        engine = CopilotEngine()
        res = engine.query(
            workspace_id=workspace_id,
            user_prompt=prompt,
            session_id=session_id,
            scope_type=scope_type,
            scope_id=scope_id,
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/audit-investigate", methods=["POST"])
def copilot_audit_investigate(workspace_id):
    """Chạy Agentic Audit Investigation (Read-Only StateGraph + Human-in-the-Loop)."""
    req_id = _req_id()
    try:
        from src.rag.audit_agent import AuditInvestigationAgent

        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": "Payload JSON không hợp lệ."}, "request_id": req_id}), 400

        period_key = data.get("period_key")
        default_prompt = (
            f"Rà soát rủi ro thuế, hạn mức và điều kiện khóa kỳ {period_key}".strip()
            if period_key
            else "Rà soát rủi ro thuế, đối soát ngân hàng, hạn mức nội bộ và điều kiện khóa kỳ"
        )
        prompt = str(data.get("prompt") or default_prompt).strip()
        scope_type = str(data.get("scope_type") or "workspace").strip()
        scope_id = data.get("scope_id")
        session_id = data.get("session_id")

        if session_id and not CopilotEngine.session_belongs_to(workspace_id, user_id, session_id):
            return jsonify({"success": False, "error": {"code": "SESSION_NOT_FOUND"}, "request_id": req_id}), 404

        res = AuditInvestigationAgent.run(
            workspace_id=workspace_id,
            user_prompt=prompt,
            scope_type=scope_type,
            scope_id=scope_id,
            period_key=period_key,
        )
        if session_id:
            CopilotEngine.add_message(session_id, "user", prompt)
            CopilotEngine.add_message(session_id, "assistant", res.get("answer") or "", intent="AGENTIC_AUDIT", citations=res.get("citations") or [])
            res["session_id"] = session_id

        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/rag/chat", methods=["POST"])
@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/chat", methods=["POST"])
def copilot_stream_chat(workspace_id):
    """Truy vấn câu hỏi tới Copilot dạng Server-Sent Events (SSE Streaming)."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": "Payload JSON không hợp lệ."}, "request_id": req_id}), 400
        prompt = str(data.get("prompt") or "").strip()
        session_id = data.get("session_id")
        scope_type = data.get("scope_type", "workspace")
        scope_id = data.get("scope_id")

        if not prompt:
            return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": "Câu hỏi không được rỗng."}, "request_id": req_id}), 400

        if session_id and not CopilotEngine.session_belongs_to(workspace_id, user_id, session_id):
            return jsonify({"success": False, "error": {"code": "SESSION_NOT_FOUND"}, "request_id": req_id}), 404
        engine = CopilotEngine()
        return Response(
            engine.stream_chat(
                workspace_id=workspace_id,
                user_prompt=prompt,
                session_id=session_id,
                scope_type=scope_type,
                scope_id=scope_id,
            ),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive"
            }
        )
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


# ── 3. CHAT SESSIONS & HISTORY ───────────────────────────────────────────────

@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/sessions", methods=["GET"])
def list_sessions(workspace_id):
    """Lấy danh sách các phiên trò chuyện."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        sessions = CopilotEngine.list_sessions(workspace_id, user_id)
        return jsonify({"success": True, "data": {"items": sessions, "count": len(sessions)}, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/sessions", methods=["POST"])
def create_session(workspace_id):
    """Khởi tạo phiên trò chuyện mới."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": "Payload JSON không hợp lệ."}, "request_id": req_id}), 400
        title = data.get("title", "Phiên trò chuyện mới")
        scope_type = data.get("scope_type", "workspace")
        scope_id = data.get("scope_id")

        sess = CopilotEngine.create_session(
            workspace_id=workspace_id,
            user_id=user_id,
            title=title,
            scope_type=scope_type,
            scope_id=scope_id,
        )
        return jsonify({"success": True, "data": sess, "error": None, "request_id": req_id}), 201
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/sessions/<session_id>/messages", methods=["GET"])
def get_session_messages(workspace_id, session_id):
    """Lấy lịch sử tin nhắn của một phiên."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        if not CopilotEngine.session_belongs_to(workspace_id, user_id, session_id):
            return jsonify({"success": False, "error": {"code": "SESSION_NOT_FOUND"}, "request_id": req_id}), 404
        msgs = CopilotEngine.get_session_messages(session_id)
        return jsonify({"success": True, "data": {"items": msgs, "count": len(msgs)}, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500
