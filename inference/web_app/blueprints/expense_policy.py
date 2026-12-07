# -*- coding: utf-8 -*-
"""
Expense Policy Blueprint (P2.2a — Roadmap 2027)
===============================================
Authenticated endpoints for internal workspace expense policies and document policy checks.
"""

import uuid
from flask import Blueprint, g, jsonify, request

from src.services.expense_policy_service import ExpensePolicyError, ExpensePolicyService
from src.services.workspace_service import WorkspaceError, WorkspaceService

expense_policy_bp = Blueprint("expense_policy_bp", __name__)


def _req_id() -> str:
    return str(getattr(g, "request_id", None) or f"req_{uuid.uuid4().hex[:10]}")


def _current_user_id() -> str:
    uid = getattr(g, "user_id", None)
    if not uid:
        raise PermissionError("Chưa xác thực phiên đăng nhập.")
    return uid


def _parse_json_object() -> dict:
    raw = request.get_data(as_text=True) or ""
    if not raw.strip():
        raise ValueError("Payload JSON không được để trống.")
    parsed = request.get_json(silent=True)
    if not isinstance(parsed, dict):
        raise ValueError("Payload gửi lên phải là JSON object hợp lệ.")
    return parsed


@expense_policy_bp.route("/api/v1/workspaces/<workspace_id>/expense-policies", methods=["GET"])
def list_workspace_expense_policies(workspace_id):
    """Lists active internal expense policies for a workspace (viewer+)."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        active_param = str(request.args.get("active_only", "true")).strip().lower()
        active_only = active_param not in ("0", "false", "no")
        items = ExpensePolicyService.list_policies(workspace_id, active_only=active_only)
        return jsonify({
            "success": True,
            "data": {
                "items": items,
                "count": len(items),
                "policy_layer": "internal_expense_policy",
                "statutory_override_allowed": False,
            },
            "error": None,
            "request_id": req_id,
        })
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except ExpensePolicyError as epe:
        return jsonify({"success": False, "data": None, "error": {"code": epe.code, "message": str(epe)}, "request_id": req_id}), epe.status_code


@expense_policy_bp.route("/api/v1/workspaces/<workspace_id>/expense-policies", methods=["POST"])
def upsert_workspace_expense_policy(workspace_id):
    """Creates or updates a workspace expense policy (requires chief+ server-side)."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        body = _parse_json_object()
        res = ExpensePolicyService.upsert_policy(
            workspace_id,
            user_id,
            policy_code=body.get("policy_code", ""),
            policy_name=body.get("policy_name", ""),
            category_keyword=body.get("category_keyword", ""),
            max_amount_vnd=body.get("max_amount_vnd"),
            action_on_exceed=body.get("action_on_exceed", "require_chief_approval"),
            is_active=body.get("is_active", True),
            request_id=req_id,
        )
        status = 201 if res.get("created") else 200
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id}), status
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except ValueError as ve:
        return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": str(ve)}, "request_id": req_id}), 400
    except ExpensePolicyError as epe:
        return jsonify({"success": False, "data": None, "error": {"code": epe.code, "message": str(epe)}, "request_id": req_id}), epe.status_code


@expense_policy_bp.route(
    "/api/v1/workspaces/<workspace_id>/documents/<document_id>/expense-policy-check",
    methods=["GET"],
)
def check_document_expense_policy(workspace_id, document_id):
    """Evaluates a workspace document against internal expense policies (viewer+)."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        res = ExpensePolicyService.evaluate_document(workspace_id, document_id)
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except ExpensePolicyError as epe:
        return jsonify({"success": False, "data": None, "error": {"code": epe.code, "message": str(epe)}, "request_id": req_id}), epe.status_code
