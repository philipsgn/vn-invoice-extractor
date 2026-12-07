# -*- coding: utf-8 -*-
"""
Period Close Blueprint (P2.1 — Roadmap 2027)
=============================================
Authenticated endpoints for period-close checklist, idempotent close, and audited reopen.
"""

import uuid
from flask import Blueprint, g, jsonify, request

from src.services.period_close_service import PeriodCloseError, PeriodCloseService
from src.services.workspace_service import WorkspaceError, WorkspaceService

period_close_bp = Blueprint("period_close_bp", __name__)


def _req_id() -> str:
    return getattr(g, "request_id", None) or f"req_{uuid.uuid4().hex[:10]}"


def _current_user_id() -> str:
    uid = getattr(g, "user_id", None)
    if not uid:
        raise PermissionError("Chưa xác thực phiên đăng nhập.")
    return uid


@period_close_bp.route("/api/v1/workspaces/<workspace_id>/periods/<period_key>/checklist", methods=["GET"])
def get_period_checklist(workspace_id, period_key):
    """Returns period-close checklist (requires viewer+ in workspace)."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        checklist = PeriodCloseService.build_checklist(workspace_id, period_key)
        return jsonify({
            "success": True,
            "data": checklist,
            "error": None,
            "request_id": _req_id(),
        })
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": _req_id()}), 403
    except PeriodCloseError as pce:
        return jsonify({"success": False, "data": None, "error": {"code": pce.code, "message": str(pce)}, "request_id": _req_id()}), pce.status_code


@period_close_bp.route("/api/v1/workspaces/<workspace_id>/periods/<period_key>/close", methods=["POST"])
def close_accounting_period(workspace_id, period_key):
    """Closes an accounting period atomically and idempotently (requires chief+ server-side)."""
    try:
        user_id = _current_user_id()
        data = request.get_json() or {}
        idem_key = str(
            data.get("idempotency_key")
            or request.headers.get("Idempotency-Key")
            or ""
        ).strip()
        res = PeriodCloseService.close_period(
            workspace_id=workspace_id,
            period_key=period_key,
            user_id=user_id,
            idempotency_key=idem_key,
            request_id=_req_id(),
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": _req_id()})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except PeriodCloseError as pce:
        return jsonify({"success": False, "data": None, "error": {"code": pce.code, "message": str(pce)}, "request_id": _req_id()}), pce.status_code


@period_close_bp.route("/api/v1/workspaces/<workspace_id>/periods/<period_key>/reopen", methods=["POST"])
def reopen_accounting_period(workspace_id, period_key):
    """Reopens a closed accounting period with mandatory reason and audit log (chief+)."""
    try:
        user_id = _current_user_id()
        data = request.get_json() or {}
        reason = str(data.get("reason") or "").strip()
        res = PeriodCloseService.reopen_period(
            workspace_id=workspace_id,
            period_key=period_key,
            user_id=user_id,
            reason=reason,
            request_id=_req_id(),
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": _req_id()})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except PeriodCloseError as pce:
        return jsonify({"success": False, "data": None, "error": {"code": pce.code, "message": str(pce)}, "request_id": _req_id()}), pce.status_code
