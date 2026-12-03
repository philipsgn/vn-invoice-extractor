# -*- coding: utf-8 -*-
"""
Exports Blueprint
=================
REST API endpoints cho việc xuất dữ liệu và tải lại các đợt xuất:
- POST /api/v1/workspaces/<ws_id>/exports : Tạo đợt xuất (MISA SME 2024, Bảng kê hóa đơn mua vào nội bộ, CSV thô)
- GET  /api/v1/workspaces/<ws_id>/exports/precheck : Kiểm tra tài liệu trước khi xuất
- GET  /api/v1/workspaces/<ws_id>/exports : Lịch sử các đợt xuất
- GET  /api/v1/workspaces/<ws_id>/exports/<batch_id> : Chi tiết đợt xuất
- GET  /api/v1/workspaces/<ws_id>/exports/<batch_id>/download : Tải tệp tin xuất
"""

import json
from flask import Blueprint, request, jsonify, send_file, redirect, g
from src.services.export_service import ExportService, ExportError
from src.services.workspace_service import WorkspaceService, WorkspaceError

exports_bp = Blueprint("exports_bp", __name__)


@exports_bp.route("/api/v1/workspaces/<workspace_id>/exports/precheck", methods=["GET"])
def precheck_export(workspace_id):
    """Kiểm tra điều kiện xuất dữ liệu cho các tài liệu được chọn."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    doc_ids_raw = request.args.get("document_ids")
    folder_id = request.args.get("folder_id")
    status_filter = request.args.get("status")

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        doc_ids = [d.strip() for d in doc_ids_raw.split(",") if d.strip()] if doc_ids_raw else None
        
        result = ExportService.validate_and_precheck(
            workspace_id=workspace_id,
            document_ids=doc_ids,
            folder_id=folder_id,
            status_filter=status_filter,
        )
        return jsonify({"success": True, "data": result, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@exports_bp.route("/api/v1/workspaces/<workspace_id>/exports", methods=["POST"])
def create_export(workspace_id):
    """
    Thực hiện xuất khẩu hóa đơn sang định dạng mong muốn.
    Yêu cầu quyền: 'chief' hoặc 'admin'.
    """
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}

    batch_type = data.get("batch_type", "misa_sme_2024")
    document_ids = data.get("document_ids")
    folder_id = data.get("folder_id")
    force = bool(data.get("force", False))
    filters = data.get("filters", {})

    try:
        batch_info = ExportService.create_export_batch(
            workspace_id=workspace_id,
            user_id=user_id,
            batch_type=batch_type,
            document_ids=document_ids,
            folder_id=folder_id,
            force=force,
            filters=filters,
        )
        return jsonify({"success": True, "data": batch_info, "error": None}), 201
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except ExportError as ee:
        return jsonify({"success": False, "data": None, "error": {"code": ee.code, "message": str(ee), "details": ee.details}}), 400
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@exports_bp.route("/api/v1/workspaces/<workspace_id>/exports", methods=["GET"])
def list_exports(workspace_id):
    """Lấy danh sách lịch sử các đợt xuất file."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    limit = int(request.args.get("limit", 50))
    offset = int(request.args.get("offset", 0))

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        batches = ExportService.list_export_batches(workspace_id, limit=limit, offset=offset)
        return jsonify({"success": True, "data": {"items": batches, "count": len(batches)}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@exports_bp.route("/api/v1/workspaces/<workspace_id>/exports/<batch_id>", methods=["GET"])
def get_export_batch_detail(workspace_id, batch_id):
    """Lấy thông tin chi tiết của 1 đợt xuất."""
    user_id = getattr(g, "user_id", "usr_admin_default")

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        batch = ExportService.get_export_batch(workspace_id, batch_id)
        if not batch:
            return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": "Không tìm thấy đợt xuất."}}), 404
        return jsonify({"success": True, "data": batch, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@exports_bp.route("/api/v1/workspaces/<workspace_id>/exports/<batch_id>/download", methods=["GET"])
def download_export_batch(workspace_id, batch_id):
    """Tải lại tệp tin xuất khẩu của một đợt xuất trước đó."""
    user_id = getattr(g, "user_id", "usr_admin_default")

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        info = ExportService.resolve_batch_download(workspace_id, batch_id)
        if info["mode"] == "redirect":
            resp = redirect(info["signed_url"], code=302)
            resp.headers["Cache-Control"] = "no-store"
            return resp
        return send_file(
            info["path"],
            as_attachment=True,
            download_name=info["filename"],
            mimetype=info["mimetype"],
        )
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except ExportError as ee:
        status_code = 403 if ee.code == "FORBIDDEN" else 404
        return jsonify({"success": False, "data": None, "error": {"code": ee.code, "message": str(ee)}}), status_code
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500
