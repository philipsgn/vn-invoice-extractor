# -*- coding: utf-8 -*-
"""
Authentication & Enterprise RBAC Blueprint.
Routes:
- GET  /login, /register
- POST /api/v1/auth/login, /register, /logout, /change-password
- GET  /api/v1/workspaces/<ws_id>/members
- PATCH/DELETE /api/v1/workspaces/<ws_id>/members/<user_id>
"""
from flask import Blueprint, request, jsonify, render_template, redirect, url_for, g, make_response
from src.services.auth_service import AuthService, AuthError
from src.services.workspace_service import WorkspaceService, WorkspaceError

auth_bp = Blueprint("auth", __name__)

COOKIE_NAME = "vninvoice_session"
COOKIE_MAX_AGE = 7 * 24 * 3600  # 7 days

@auth_bp.route("/login", methods=["GET"])
def login_page():
    """Render Login View. If already logged in, redirect to workspaces."""
    if getattr(g, "user_id", None) and g.user_id != "usr_admin_default":
        return redirect(url_for("workspaces.workspaces_page"))
    next_url = request.args.get("next", "/workspaces")
    return render_template("auth/login.html", next_url=next_url)

@auth_bp.route("/register", methods=["GET"])
def register_page():
    """Render Enterprise Registration View."""
    invite_code = request.args.get("invite", "")
    return render_template("auth/register.html", invite_code=invite_code)

@auth_bp.route("/api/v1/auth/login", methods=["POST"])
def api_login():
    """Authenticate user with email and password, returning session token & setting cookie."""
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    email = data.get("email", "").strip()
    password = data.get("password", "")
    ip = request.remote_addr or ""
    ua = request.headers.get("User-Agent", "")

    if not email or not password:
        return jsonify({"error": "VALIDATION_ERROR", "message": "Vui lòng nhập đầy đủ Email và Mật khẩu."}), 400

    try:
        auth_res = AuthService.authenticate(email, password, ip_address=ip, user_agent=ua)
        resp = make_response(jsonify({
            "status": "success",
            "message": "Đăng nhập thành công.",
            "user": auth_res["user"],
            "token": auth_res["token"],
            "csrf_token": auth_res["csrf_token"],
            "expires_at": auth_res["expires_at"]
        }))
        # Set HttpOnly, SameSite=Lax cookie
        resp.set_cookie(
            COOKIE_NAME,
            auth_res["token"],
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="Lax",
            secure=False  # Localhost offline-first
        )
        return resp
    except AuthError as e:
        return jsonify({"error": "AUTH_FAILED", "message": str(e)}), 401
    except Exception as e:
        return jsonify({"error": "INTERNAL_ERROR", "message": f"Lỗi hệ thống: {str(e)}"}), 500

@auth_bp.route("/api/v1/auth/register", methods=["POST"])
def api_register():
    """Register a new user using a valid Workspace Enterprise Invite Code."""
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    full_name = data.get("full_name", "").strip()
    email = data.get("email", "").strip()
    password = data.get("password", "")
    invite_code = data.get("invite_code", "").strip()
    ip = request.remote_addr or ""

    try:
        reg_res = AuthService.register_user(
            full_name=full_name,
            email=email,
            password=password,
            invite_code=invite_code,
            ip_address=ip
        )
        resp = make_response(jsonify({
            "status": "success",
            "message": f"Đăng ký thành công! Bạn đã tham gia vào '{reg_res['workspace']['name']}'.",
            "user": reg_res["user"],
            "workspace": reg_res["workspace"],
            "token": reg_res["token"],
            "csrf_token": reg_res["csrf_token"]
        }), 201)
        resp.set_cookie(
            COOKIE_NAME,
            reg_res["token"],
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="Lax",
            secure=False
        )
        return resp
    except AuthError as e:
        return jsonify({"error": "REGISTRATION_FAILED", "message": str(e)}), 400
    except Exception as e:
        return jsonify({"error": "INTERNAL_ERROR", "message": f"Lỗi hệ thống: {str(e)}"}), 500

@auth_bp.route("/api/v1/auth/logout", methods=["POST"])
def api_logout():
    """Revoke active session and clear authentication cookie."""
    token = request.cookies.get(COOKIE_NAME)
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1]

    if token:
        AuthService.revoke_session(token)

    resp = make_response(jsonify({
        "status": "success",
        "message": "Đã đăng xuất an toàn khỏi hệ thống."
    }))
    resp.delete_cookie(COOKIE_NAME)
    return resp

@auth_bp.route("/api/v1/auth/change-password", methods=["POST"])
def api_change_password():
    """Change user password."""
    user_id = getattr(g, "user_id", None)
    if not user_id:
        return jsonify({"error": "UNAUTHENTICATED", "message": "Vui lòng đăng nhập để thực hiện."}), 401

    data = request.get_json(silent=True) or {}
    old_pw = data.get("old_password", "")
    new_pw = data.get("new_password", "")

    if not old_pw or not new_pw:
        return jsonify({"error": "VALIDATION_ERROR", "message": "Vui lòng nhập đầy đủ mật khẩu cũ và mới."}), 400

    try:
        AuthService.change_password(user_id, old_pw, new_pw)
        return jsonify({"status": "success", "message": "Đổi mật khẩu thành công."})
    except AuthError as e:
        return jsonify({"error": "PASSWORD_CHANGE_FAILED", "message": str(e)}), 400
    except Exception as e:
        return jsonify({"error": "INTERNAL_ERROR", "message": f"Lỗi: {str(e)}"}), 500

# --- Enterprise Member Management Endpoints ---

@auth_bp.route("/api/v1/workspaces/<workspace_id>/members", methods=["GET"])
def get_members(workspace_id: str):
    """Retrieve workspace members list and workspace invite code."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        # Enforce tenant isolation & read permission
        WorkspaceService.enforce_access(workspace_id, user_id)
        data = AuthService.get_workspace_members(workspace_id)
        return jsonify({"status": "success", "data": data})
    except (WorkspaceError, AuthError) as e:
        return jsonify({"error": "ACCESS_DENIED", "message": str(e)}), 403
    except Exception as e:
        return jsonify({"error": "INTERNAL_ERROR", "message": str(e)}), 500

@auth_bp.route("/api/v1/workspaces/<workspace_id>/members/<target_user_id>", methods=["PATCH"])
def update_member(workspace_id: str, target_user_id: str):
    """Update a member's role in workspace (Admin/Chief only)."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        ws = WorkspaceService.enforce_access(workspace_id, user_id)
        data = request.get_json(silent=True) or {}
        new_role = data.get("role", "").strip().lower()

        AuthService.update_member_role(
            workspace_id=workspace_id,
            target_user_id=target_user_id,
            new_role=new_role,
            operator_role=ws["role"]
        )
        return jsonify({"status": "success", "message": "Cập nhật vai trò thành công."})
    except (WorkspaceError, AuthError) as e:
        return jsonify({"error": "FORBIDDEN", "message": str(e)}), 403
    except Exception as e:
        return jsonify({"error": "INTERNAL_ERROR", "message": str(e)}), 500

@auth_bp.route("/api/v1/workspaces/<workspace_id>/members/<target_user_id>", methods=["DELETE"])
def remove_member(workspace_id: str, target_user_id: str):
    """Remove a member from workspace (Admin/Chief only)."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        ws = WorkspaceService.enforce_access(workspace_id, user_id)
        AuthService.remove_workspace_member(
            workspace_id=workspace_id,
            target_user_id=target_user_id,
            operator_user_id=user_id,
            operator_role=ws["role"]
        )
        return jsonify({"status": "success", "message": "Đã xóa thành viên khỏi Không gian làm việc."})
    except (WorkspaceError, AuthError) as e:
        return jsonify({"error": "FORBIDDEN", "message": str(e)}), 403
    except Exception as e:
        return jsonify({"error": "INTERNAL_ERROR", "message": str(e)}), 500
