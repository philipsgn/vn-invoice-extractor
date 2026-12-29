# -*- coding: utf-8 -*-
"""
Authentication & Enterprise RBAC Blueprint.
Routes:
- GET  /login, /register
- POST /api/v1/auth/login, /register, /logout, /change-password
- GET  /api/v1/workspaces/<ws_id>/members
- PATCH/DELETE /api/v1/workspaces/<ws_id>/members/<user_id>
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from flask import Blueprint, request, jsonify, render_template, redirect, url_for, g, make_response, current_app
from src.services.auth_service import AuthService, AuthError
from src.services.guest_scan_service import (
    GUEST_COOKIE_NAME,
    GuestScanError,
    GuestScanService,
    resolve_guest_signing_secret,
    verify_guest_token,
)
from src.services.invite_service import InviteError, InviteService
from src.services.workspace_service import WorkspaceService, WorkspaceError

auth_bp = Blueprint("auth", __name__)

COOKIE_NAME = "vninvoice_session"
COOKIE_MAX_AGE = 7 * 24 * 3600  # 7 days
OAUTH_STATE_COOKIE = "vninvoice_oauth_state"


def _safe_next_url(raw_next, default: str = "/workspaces") -> str:
    """Allow only application-local relative paths (reject external origins, //, backslashes, control chars)."""
    if not isinstance(raw_next, str):
        return default
    candidate = raw_next.strip()
    if not candidate or not candidate.startswith("/") or candidate.startswith("//"):
        return default
    if "\\" in candidate or any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
        return default
    parsed = urllib.parse.urlsplit(candidate)
    if parsed.scheme or parsed.netloc:
        return default
    return candidate


def _req_id() -> str:
    return getattr(g, "request_id", None) or f"req_{secrets.token_hex(5)}"


def _guest_signing_secret() -> str:
    return resolve_guest_signing_secret(str(getattr(current_app, "secret_key", "") or ""))


def _has_pending_guest_scans() -> bool:
    """Boolean-only check for post-login UI prompt; never transfers data automatically."""
    raw_cookie = request.cookies.get(GUEST_COOKIE_NAME)
    if not raw_cookie:
        return False
    try:
        verified = verify_guest_token(raw_cookie, _guest_signing_secret())
        if not verified:
            return False
        return GuestScanService.has_unclaimed_scans(verified["sid"])
    except Exception:
        return False


def _verify_cookie_csrf_or_same_origin() -> bool:
    """Protect cookie-authenticated state-changing endpoints against CSRF (strict scheme + host)."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return True
    origin = (request.headers.get("Origin") or "").strip()
    referer = (request.headers.get("Referer") or "").strip()
    expected = urllib.parse.urlparse(request.host_url)
    expected_pair = (expected.scheme.lower(), expected.netloc.lower())
    if origin:
        parsed = urllib.parse.urlparse(origin)
        return (parsed.scheme.lower(), parsed.netloc.lower()) == expected_pair
    if referer:
        parsed = urllib.parse.urlparse(referer)
        return (parsed.scheme.lower(), parsed.netloc.lower()) == expected_pair
    csrf_header = (request.headers.get("X-CSRF-Token") or "").strip()
    session_user = getattr(g, "user", None) or {}
    expected_csrf = str(session_user.get("csrf_token") or "").strip()
    if csrf_header and expected_csrf and hmac.compare_digest(csrf_header, expected_csrf):
        return True
    return bool(current_app.testing and request.headers.get("X-User-ID"))


def _oauth_signing_key() -> bytes:
    secret = (
        os.getenv("FLASK_SECRET_KEY", "").strip()
        or str(getattr(current_app, "secret_key", "") or "")
        or "vnextract-oauth-dev-fallback-key"
    )
    return secret.encode("utf-8")


def _sign_oauth_state(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(_oauth_signing_key(), raw.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def _verify_oauth_state(token: str) -> dict | None:
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    expected = hmac.new(_oauth_signing_key(), raw.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        return json.loads(base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8"))
    except Exception:
        return None


def _google_redirect_uri() -> str:
    base = os.getenv("APP_PUBLIC_URL", "").strip().rstrip("/")
    if not base:
        base = request.url_root.rstrip("/")
    return f"{base}/api/v1/auth/google/callback"


@auth_bp.route("/api/v1/auth/google/login", methods=["GET"])
def google_login():
    """Initiate direct Google OAuth 2.0 Authorization Code flow."""
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    mode = "business" if request.args.get("mode") == "business" else "personal"
    next_url = _safe_next_url(request.args.get("next", "/workspaces"))

    if not client_id or not client_secret:
        if "application/json" in request.headers.get("Accept", ""):
            return jsonify({
                "error": "GOOGLE_OAUTH_NOT_CONFIGURED",
                "message": "Chưa cấu hình GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET trên server.",
            }), 503
        return redirect(f"/login?error=google_not_configured&mode={mode}")

    csrf_nonce = secrets.token_urlsafe(24)
    state_payload = {"nonce": csrf_nonce, "mode": mode, "next": next_url}
    signed_state = _sign_oauth_state(state_payload)

    params = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": _google_redirect_uri(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": csrf_nonce,
        "prompt": "select_account",
    })
    resp = redirect(f"https://accounts.google.com/o/oauth2/v2/auth?{params}")
    resp.set_cookie(
        OAUTH_STATE_COOKIE,
        signed_state,
        max_age=600,
        httponly=True,
        samesite="Lax",
        secure=os.getenv("VNEXTRACT_ENV", "").lower() == "production",
    )
    return resp


@auth_bp.route("/api/v1/auth/google/callback", methods=["GET"])
def google_callback():
    """Handle Google OAuth 2.0 callback, issue VNExtract session cookie."""
    if request.args.get("error"):
        return redirect("/login?error=google_access_denied")

    code = request.args.get("code", "").strip()
    state_param = request.args.get("state", "").strip()
    state_cookie = request.cookies.get(OAUTH_STATE_COOKIE, "")
    parsed_state = _verify_oauth_state(state_cookie)

    if not code or not parsed_state or not hmac.compare_digest(state_param, parsed_state.get("nonce", "")):
        return redirect("/login?error=google_invalid_state")

    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return redirect("/login?error=google_not_configured")

    try:
        token_body = urllib.parse.urlencode({
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": _google_redirect_uri(),
            "grant_type": "authorization_code",
        }).encode("utf-8")
        token_req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=token_body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(token_req, timeout=12) as r:
            token_data = json.loads(r.read().decode("utf-8"))

        access_token = token_data.get("access_token", "")
        if not access_token:
            return redirect("/login?error=google_token_failed")

        info_req = urllib.request.Request(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        with urllib.request.urlopen(info_req, timeout=12) as r:
            profile = json.loads(r.read().decode("utf-8"))

        auth_res = AuthService.authenticate_google(
            email=profile.get("email", ""),
            full_name=profile.get("name", ""),
            avatar_url=profile.get("picture"),
            mode=parsed_state.get("mode", "personal"),
            ip_address=request.remote_addr or "",
            user_agent=request.headers.get("User-Agent", ""),
        )
    except Exception as exc:
        current_app.logger.exception("Google OAuth callback failed: %s", exc)
        return redirect("/login?error=google_auth_failed")

    next_url = _safe_next_url(parsed_state.get("next", "/workspaces"))

    resp = redirect(next_url)
    resp.delete_cookie(OAUTH_STATE_COOKIE)
    resp.set_cookie(
        COOKIE_NAME,
        auth_res["token"],
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="Lax",
        secure=os.getenv("VNEXTRACT_ENV", "").lower() == "production",
    )
    return resp

@auth_bp.route("/login", methods=["GET"])
def login_page():
    """Render Login View. If already logged in, redirect to validated next URL or workspaces."""
    next_url = _safe_next_url(request.args.get("next", "/workspaces"))
    if getattr(g, "user_id", None) and g.user_id != "usr_admin_default":
        return redirect(next_url or url_for("workspaces_page"))
    return render_template("auth/login.html", next_url=next_url, has_pending_guest_scans=_has_pending_guest_scans())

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
            "expires_at": auth_res["expires_at"],
            "has_pending_guest_scans": _has_pending_guest_scans(),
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
            "csrf_token": reg_res["csrf_token"],
            "has_pending_guest_scans": _has_pending_guest_scans(),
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


# --- Guest Quick-Scan Claim & Role-Scoped Workspace Invite Links (Phase 2) ---

def _parse_json_object_body(*, allow_empty: bool = False):
    """Strictly parse a JSON object body; reject malformed JSON, whitespace-only, null, arrays, and scalars."""
    raw_bytes = request.get_data(cache=True) or b""
    if len(raw_bytes) == 0:
        if allow_empty:
            return {}
        raise ValueError("INVALID_JSON_OBJECT")
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("INVALID_JSON_OBJECT") from exc
    if not isinstance(parsed, dict):
        raise ValueError("INVALID_JSON_OBJECT")
    return parsed


@auth_bp.route("/api/v1/auth/claim-guest", methods=["POST"])
def claim_guest_scans_endpoint():
    """Explicitly transfer unclaimed quick-scan documents into a user-selected workspace."""
    req_id = _req_id()
    user_id = getattr(g, "user_id", None)
    if not user_id:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": "Vui lòng đăng nhập để lưu kết quả quét nhanh."}, "request_id": req_id}), 401

    if not _verify_cookie_csrf_or_same_origin():
        return jsonify({"success": False, "data": None, "error": {"code": "CSRF_FAILED", "message": "Yêu cầu không vượt qua kiểm tra CSRF / Same-Origin."}, "request_id": req_id}), 403

    try:
        secret = _guest_signing_secret()
    except GuestScanError as exc:
        return jsonify({"success": False, "data": None, "error": {"code": exc.code, "message": exc.message}, "request_id": req_id}), exc.status_code

    raw_cookie = request.cookies.get(GUEST_COOKIE_NAME)
    verified = verify_guest_token(raw_cookie, secret)
    if not verified:
        return jsonify({"success": False, "data": None, "error": {"code": "NO_GUEST_SESSION", "message": "Không tìm thấy phiên khách hợp lệ để chuyển dữ liệu."}, "request_id": req_id}), 400

    try:
        data = _parse_json_object_body(allow_empty=False)
    except ValueError:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Payload phải là JSON object hợp lệ."}, "request_id": req_id}), 400
    target_ws = str(data.get("workspace_id") or "").strip()
    if not target_ws:
        return jsonify({"success": False, "data": None, "error": {"code": "MISSING_WORKSPACE_ID", "message": "Vui lòng chọn rõ workspace đích để chuyển chứng từ."}, "request_id": req_id}), 400

    try:
        res = GuestScanService.claim_guest_scans(verified["sid"], user_id, target_ws)
        resp = make_response(jsonify({"success": True, "data": res, "error": None, "request_id": req_id}), 200)
        if bool(res.get("session_revoked")):
            resp.delete_cookie(GUEST_COOKIE_NAME)
        return resp
    except GuestScanError as exc:
        return jsonify({"success": False, "data": None, "error": {"code": exc.code, "message": exc.message}, "request_id": req_id}), exc.status_code
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception:
        current_app.logger.exception("claim-guest failed for user %s (request_id=%s)", user_id, req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể chuyển chứng từ khách vào workspace."}, "request_id": req_id}), 500


@auth_bp.route("/api/v1/workspaces/<workspace_id>/invite-links", methods=["POST"])
def create_invite_link_endpoint(workspace_id: str):
    """Create a role-scoped, revocable invite link for a workspace (Chief/Admin only)."""
    req_id = _req_id()
    user_id = getattr(g, "user_id", None)
    if not user_id:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": "Chưa xác thực phiên đăng nhập."}, "request_id": req_id}), 401
    try:
        data = _parse_json_object_body(allow_empty=True)
    except ValueError:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Payload phải là JSON object hợp lệ."}, "request_id": req_id}), 400
    try:
        res = InviteService.create_invite_link(
            workspace_id=workspace_id,
            created_by=user_id,
            role=data.get("role", "accountant"),
            max_uses=data.get("max_uses", 10),
            expires_hours=data.get("expires_hours", 72),
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id}), 201
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except InviteError as ie:
        return jsonify({"success": False, "data": None, "error": {"code": ie.code, "message": ie.message}, "request_id": req_id}), ie.status_code
    except Exception:
        current_app.logger.exception("create_invite_link failed (request_id=%s)", req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể tạo liên kết mời."}, "request_id": req_id}), 500


@auth_bp.route("/api/v1/workspaces/<workspace_id>/invite-links", methods=["GET"])
def list_invite_links_endpoint(workspace_id: str):
    """List workspace invite links (Chief/Admin only, never exposes raw tokens)."""
    req_id = _req_id()
    user_id = getattr(g, "user_id", None)
    if not user_id:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": "Chưa xác thực phiên đăng nhập."}, "request_id": req_id}), 401
    try:
        items = InviteService.list_invite_links(workspace_id, user_id)
        return jsonify({"success": True, "data": {"items": items, "count": len(items)}, "error": None, "request_id": req_id}), 200
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except Exception:
        current_app.logger.exception("list_invite_links failed (request_id=%s)", req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể tải danh sách liên kết mời."}, "request_id": req_id}), 500


@auth_bp.route("/api/v1/workspaces/<workspace_id>/invite-links/<invite_id>", methods=["DELETE"])
def revoke_invite_link_endpoint(workspace_id: str, invite_id: str):
    """Revoke a workspace invite link (Chief/Admin only)."""
    req_id = _req_id()
    user_id = getattr(g, "user_id", None)
    if not user_id:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": "Chưa xác thực phiên đăng nhập."}, "request_id": req_id}), 401
    try:
        res = InviteService.revoke_invite_link(workspace_id, invite_id, user_id)
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id}), 200
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except InviteError as ie:
        return jsonify({"success": False, "data": None, "error": {"code": ie.code, "message": ie.message}, "request_id": req_id}), ie.status_code
    except Exception:
        current_app.logger.exception("revoke_invite_link failed (request_id=%s)", req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể thu hồi liên kết mời."}, "request_id": req_id}), 500


@auth_bp.route("/api/v1/invites/<raw_token>/accept", methods=["POST"])
def accept_invite_link_endpoint(raw_token: str):
    """Accept a role-scoped workspace invite link (requires authenticated session)."""
    req_id = _req_id()
    user_id = getattr(g, "user_id", None)
    if not user_id:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": "Vui lòng đăng nhập để tham gia workspace."}, "request_id": req_id}), 401
    try:
        res = InviteService.accept_invite_link(raw_token, user_id)
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id}), 200
    except InviteError as ie:
        return jsonify({"success": False, "data": None, "error": {"code": ie.code, "message": ie.message}, "request_id": req_id}), ie.status_code
    except Exception:
        current_app.logger.exception("accept_invite_link failed (request_id=%s)", req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể chấp nhận liên kết mời."}, "request_id": req_id}), 500
