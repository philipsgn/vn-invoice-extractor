# -*- coding: utf-8 -*-
"""
Folders Blueprint - Hierarchical folder management, tree listing, smart folder badges, move & soft-delete.
"""
from flask import Blueprint, request, jsonify, g
from src.services.folder_service import FolderService, FolderError
from src.services.workspace_service import WorkspaceService, WorkspaceError

folders_bp = Blueprint("folders_bp", __name__)

@folders_bp.route("/api/v1/workspaces/<workspace_id>/folders", methods=["GET"])
def get_folders(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        custom_folders = FolderService.list_folders(workspace_id)
        badges = FolderService.get_smart_folders_badges(workspace_id)
        summary = FolderService.get_workspace_folder_summary(workspace_id)
        
        smart_folders = [
            {"id": "all", "name": "Tất cả tài liệu", "icon": "folder", "count": badges["all"], "type": "smart"},
            {"id": "gtgt", "name": "Hóa đơn (GTGT)", "icon": "file-text", "count": badges["gtgt"], "type": "smart"},
            {"id": "excel", "name": "Bảng tính Excel", "icon": "table", "count": badges["excel"], "type": "smart"},
            {"id": "review", "name": "Cần xem xét", "icon": "alert-circle", "count": badges["review"], "type": "smart"}
        ]
        
        return jsonify({
            "success": True,
            "data": {
                "smart_folders": smart_folders,
                "folders": custom_folders,
                "summary": summary
            },
            "error": None
        })
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@folders_bp.route("/api/v1/workspaces/<workspace_id>/folders", methods=["POST"])
def create_folder(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    name = data.get("name", "").strip()
    parent_id = data.get("parent_id") or None
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        f = FolderService.create_folder(workspace_id, name, parent_id)
        return jsonify({"success": True, "data": f, "error": None}), 201
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except FolderError as err:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_INPUT", "message": str(err)}}), 400
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@folders_bp.route("/api/v1/workspaces/<workspace_id>/folders/<folder_id>/move", methods=["POST"])
def move_folder(workspace_id, folder_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    new_parent_id = data.get("new_parent_id") or None
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        res = FolderService.move_folder(workspace_id, folder_id, new_parent_id)
        return jsonify({"success": True, "data": res, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except FolderError as err:
        return jsonify({"success": False, "data": None, "error": {"code": "MOVE_FAILED", "message": str(err)}}), 400
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@folders_bp.route("/api/v1/workspaces/<workspace_id>/folders/<folder_id>", methods=["DELETE"])
def delete_folder(workspace_id, folder_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        FolderService.soft_delete_folder(workspace_id, folder_id)
        return jsonify({"success": True, "data": {"deleted": True}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except FolderError as err:
        return jsonify({"success": False, "data": None, "error": {"code": "DELETE_FAILED", "message": str(err)}}), 400
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500
