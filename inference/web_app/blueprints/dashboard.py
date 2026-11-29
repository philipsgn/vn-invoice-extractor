# -*- coding: utf-8 -*-
"""
Dashboard Blueprint - Workspace-level executive analytics, charts, and operational KPIs.
Enforces multi-tenant isolation and RBAC (accessible to director, chief, admin, accountant, etc.).
"""
from flask import Blueprint, request, render_template, jsonify, g, redirect
from src.services.workspace_service import WorkspaceService, WorkspaceError
from src.services.dashboard_service import DashboardService
from src.services.folder_service import FolderService

dashboard_bp = Blueprint("dashboard_bp", __name__)

@dashboard_bp.route("/dashboard", methods=["GET"])
def redirect_dashboard():
    user_id = getattr(g, "user_id", "usr_admin_default")
    workspaces = WorkspaceService.list_workspaces(user_id)
    if not workspaces:
        return redirect("/workspaces")
    return redirect(f"/workspaces/{workspaces[0]['id']}/dashboard")

@dashboard_bp.route("/workspaces/<workspace_id>/dashboard", methods=["GET"])
def render_workspace_dashboard(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    folder_id = request.args.get("folder_id")
    from_date = request.args.get("from_date")
    to_date = request.args.get("to_date")

    try:
        # Enforce that director, chief, admin, auditor, accountant, or viewer can access
        ws = WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        workspaces = WorkspaceService.list_workspaces(user_id)
        folders = FolderService.list_folders(workspace_id)
        
        metrics = DashboardService.get_workspace_metrics(
            workspace_id=workspace_id,
            folder_id=folder_id,
            from_date=from_date,
            to_date=to_date
        )

        return render_template(
            "dashboard_workspace.html",
            workspace=ws,
            workspace_id=workspace_id,
            workspaces=workspaces,
            folders=folders,
            selected_folder=folder_id,
            from_date=from_date,
            to_date=to_date,
            metrics=metrics,
            active_page="dashboard"
        )
    except WorkspaceError as we:
        return jsonify({"success": False, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@dashboard_bp.route("/api/v1/workspaces/<workspace_id>/dashboard/metrics", methods=["GET"])
def get_dashboard_metrics(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    folder_id = request.args.get("folder_id")
    from_date = request.args.get("from_date")
    to_date = request.args.get("to_date")

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        metrics = DashboardService.get_workspace_metrics(
            workspace_id=workspace_id,
            folder_id=folder_id,
            from_date=from_date,
            to_date=to_date
        )
        return jsonify({
            "success": True,
            "data": metrics,
            "error": None
        })
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500
