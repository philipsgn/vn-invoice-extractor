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
from flask import Blueprint, Response, g, jsonify, request
from src.rag.copilot_engine import CopilotEngine
from src.rag.kb_service import KBService
from src.services.workspace_service import WorkspaceError, WorkspaceService

rag_bp = Blueprint("rag_bp", __name__)


# ── 1. KNOWLEDGE BASE MANAGEMENT ─────────────────────────────────────────────

@rag_bp.route("/api/v1/workspaces/<workspace_id>/kbs", methods=["GET"])
def list_kbs(workspace_id):
    """Lấy danh sách các Knowledge Base trong workspace."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        kbs = KBService.list_kbs(workspace_id)
        return jsonify({"success": True, "data": {"items": kbs, "count": len(kbs)}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/kbs", methods=["POST"])
def create_kb(workspace_id):
    """Tạo mới một Knowledge Base."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    name = data.get("name", "Kho tri thức chung")
    description = data.get("description", "")
    folder_id = data.get("folder_id")
    doc_types = data.get("doc_types", ["all"])

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        kb = KBService.create_kb(
            workspace_id=workspace_id,
            name=name,
            description=description,
            folder_id=folder_id,
            doc_types=doc_types,
        )
        return jsonify({"success": True, "data": kb, "error": None}), 201
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/kbs/<kb_id>", methods=["DELETE"])
def delete_kb(workspace_id, kb_id):
    """Xóa một Knowledge Base."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "chief")
        deleted = KBService.delete_kb(workspace_id, kb_id)
        return jsonify({"success": deleted, "data": {"deleted": deleted}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/kbs/reindex", methods=["POST"])
def reindex_all(workspace_id):
    """Lập chỉ mục lại toàn bộ tài liệu trong workspace."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        res = KBService.reindex_workspace(workspace_id)
        return jsonify({"success": True, "data": res, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


# ── 2. COPILOT QUERY & SSE STREAMING ─────────────────────────────────────────

@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/query", methods=["POST"])
def copilot_query(workspace_id):
    """Truy vấn câu hỏi tới Copilot (Đồng bộ)."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    prompt = data.get("prompt", "").strip()
    session_id = data.get("session_id")
    scope_type = data.get("scope_type", "workspace")
    scope_id = data.get("scope_id")

    if not prompt:
        return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": "Câu hỏi không được rỗng."}}), 400

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        if session_id and not CopilotEngine.session_belongs_to(workspace_id, user_id, session_id):
            return jsonify({"success": False, "error": {"code": "SESSION_NOT_FOUND"}}), 404
        engine = CopilotEngine()
        res = engine.query(
            workspace_id=workspace_id,
            user_prompt=prompt,
            session_id=session_id,
            scope_type=scope_type,
            scope_id=scope_id,
        )
        return jsonify({"success": True, "data": res, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/rag/chat", methods=["POST"])
@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/chat", methods=["POST"])
def copilot_stream_chat(workspace_id):
    """Truy vấn câu hỏi tới Copilot dạng Server-Sent Events (SSE Streaming)."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    prompt = data.get("prompt", "").strip()
    session_id = data.get("session_id")
    scope_type = data.get("scope_type", "workspace")
    scope_id = data.get("scope_id")

    if not prompt:
        return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": "Câu hỏi không được rỗng."}}), 400

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        if session_id and not CopilotEngine.session_belongs_to(workspace_id, user_id, session_id):
            return jsonify({"success": False, "error": {"code": "SESSION_NOT_FOUND"}}), 404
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
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


# ── 3. CHAT SESSIONS & HISTORY ───────────────────────────────────────────────

@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/sessions", methods=["GET"])
def list_sessions(workspace_id):
    """Lấy danh sách các phiên trò chuyện."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        sessions = CopilotEngine.list_sessions(workspace_id, user_id)
        return jsonify({"success": True, "data": {"items": sessions, "count": len(sessions)}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/sessions", methods=["POST"])
def create_session(workspace_id):
    """Khởi tạo phiên trò chuyện mới."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    title = data.get("title", "Phiên trò chuyện mới")
    scope_type = data.get("scope_type", "workspace")
    scope_id = data.get("scope_id")

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        sess = CopilotEngine.create_session(
            workspace_id=workspace_id,
            user_id=user_id,
            title=title,
            scope_type=scope_type,
            scope_id=scope_id,
        )
        return jsonify({"success": True, "data": sess, "error": None}), 201
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@rag_bp.route("/api/v1/workspaces/<workspace_id>/copilot/sessions/<session_id>/messages", methods=["GET"])
def get_session_messages(workspace_id, session_id):
    """Lấy lịch sử tin nhắn của một phiên."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        if not CopilotEngine.session_belongs_to(workspace_id, user_id, session_id):
            return jsonify({"success": False, "error": {"code": "SESSION_NOT_FOUND"}}), 404
        msgs = CopilotEngine.get_session_messages(session_id)
        return jsonify({"success": True, "data": {"items": msgs, "count": len(msgs)}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500
