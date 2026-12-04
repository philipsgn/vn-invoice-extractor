# -*- coding: utf-8 -*-
"""
Workspaces Blueprint - List workspaces, create workspace, workspace feature settings,
and current user profile endpoints.
"""
import json
from flask import Blueprint, request, jsonify, g
from src.database import get_db_cursor
from src.services.workspace_service import WorkspaceService, WorkspaceError

workspaces_bp = Blueprint("workspaces_bp", __name__)

ROLE_LABELS = {
    "admin": "Quản trị viên",
    "chief": "Kế toán trưởng",
    "director": "Quản trị viên",
    "auditor": "Kế toán trưởng",
    "accountant": "Kế toán viên",
    "viewer": "Người xem",
}

DEFAULT_WORKSPACE_SETTINGS = {
    "auto_extract": True,
    "tax_warnings": True,
    "duplicate_check": True,
    "enable_cloud_ai": False,
}


def _compute_initials(full_name: str) -> str:
    parts = [p for p in (full_name or "").strip().split() if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[-1][0]).upper()
    if parts:
        return parts[0][:2].upper()
    return "KT"


@workspaces_bp.route("/api/v1/workspaces", methods=["GET"])
def list_workspaces():
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        workspaces = WorkspaceService.list_workspaces(user_id)
        return jsonify({
            "success": True,
            "data": {
                "active_workspace_id": workspaces[0]["id"] if workspaces else None,
                "workspaces": workspaces
            },
            "error": None
        })
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@workspaces_bp.route("/api/v1/workspaces", methods=["POST"])
def create_workspace():
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    name = data.get("name", "").strip()
    description = data.get("description", "").strip()
    account_mode = data.get("account_mode", "business")
    if not name:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_NAME", "message": "Tên không gian làm việc không được để trống."}}), 400
    try:
        ws = WorkspaceService.create_workspace(name, user_id, description, account_mode=account_mode)
        return jsonify({"success": True, "data": ws, "error": None}), 201
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "CREATE_FAILED", "message": str(e)}}), 500


@workspaces_bp.route("/api/v1/profile", methods=["GET", "PATCH"])
def manage_profile():
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        if request.method == "PATCH":
            data = request.get_json() or {}
            full_name = (data.get("full_name") or "").strip()
            email = (data.get("email") or "").strip()
            if not full_name:
                return jsonify({"success": False, "data": None, "error": {"code": "INVALID_NAME", "message": "Họ tên không được để trống."}}), 400
            with get_db_cursor(commit=True) as cur:
                if email:
                    cur.execute(
                        "UPDATE users SET full_name = ?, email = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (full_name, email, user_id)
                    )
                else:
                    cur.execute(
                        "UPDATE users SET full_name = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (full_name, user_id)
                    )

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT id, full_name, email, role FROM users WHERE id = ?", (user_id,))
            row = cur.fetchone()
            if not row:
                return jsonify({
                    "success": True,
                    "data": {
                        "id": user_id,
                        "full_name": "Kế toán viên",
                        "email": "",
                        "role": "accountant",
                        "role_label": "Kế toán viên",
                        "initials": "KT",
                    },
                    "error": None
                })
            u = dict(row)
            u["role_label"] = ROLE_LABELS.get(u.get("role", ""), "Kế toán viên")
            u["initials"] = _compute_initials(u.get("full_name", ""))
            return jsonify({"success": True, "data": u, "error": None})
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@workspaces_bp.route("/api/v1/workspaces/<workspace_id>/settings", methods=["GET", "PATCH"])
def manage_workspace_settings(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT settings_json FROM workspaces WHERE id = ?", (workspace_id,))
            row = cur.fetchone()
            current_settings = dict(DEFAULT_WORKSPACE_SETTINGS)
            if row and row["settings_json"]:
                try:
                    parsed = json.loads(row["settings_json"])
                    if isinstance(parsed, dict):
                        current_settings.update(parsed)
                except Exception:
                    pass

        if request.method == "PATCH":
            WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
            data = request.get_json() or {}
            for key in ("auto_extract", "tax_warnings", "duplicate_check", "enable_cloud_ai"):
                if key in data:
                    current_settings[key] = bool(data[key])
            with get_db_cursor(commit=True) as cur:
                cur.execute(
                    "UPDATE workspaces SET settings_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (json.dumps(current_settings, ensure_ascii=False), workspace_id)
                )

        return jsonify({"success": True, "data": current_settings, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500
