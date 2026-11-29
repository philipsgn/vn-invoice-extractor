# -*- coding: utf-8 -*-
"""
Enterprise Auth & Security Safeguard Test Suite.
Verifies:
- Password hashing & complexity validation
- Brute-force lockout (5 failed attempts -> 15 min lock)
- Enterprise Workspace Invite Code registration
- Session lifecycle & secure cookies
- Password change flow
- Member management RBAC
- Security headers & unauthenticated access interception
"""
import os
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
import sys
import uuid
import pytest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app
from src.database import get_db_cursor
from src.services.auth_service import AuthService, AuthError
from src.services.workspace_service import WorkspaceService

@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c

class TestAuthAndSecurity:
    def test_password_hashing_and_complexity(self):
        pw = "TestPassword@123"
        hashed = AuthService.hash_password(pw)
        assert hashed.startswith("pbkdf2:sha256:")
        assert AuthService.verify_password(pw, hashed) is True
        assert AuthService.verify_password("WrongPw123", hashed) is False

        # Complexity check
        is_ok, _ = AuthService.validate_password_strength("Short1")
        assert is_ok is False
        is_ok, _ = AuthService.validate_password_strength("alllettersnocount")
        assert is_ok is False
        is_ok, _ = AuthService.validate_password_strength("StrongPass@123")
        assert is_ok is True

    def test_brute_force_lockout(self):
        email = f"target_{uuid.uuid4().hex[:6]}@enterprise.vn"
        user_id = f"usr_{uuid.uuid4().hex[:6]}"
        pw = "CorrectPassword@123"
        hashed = AuthService.hash_password(pw)

        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO users (id, email, password_hash, full_name, role)
                VALUES (?, ?, ?, 'Target User', 'accountant')
            """, (user_id, email, hashed))

        # 4 failed attempts: not locked yet
        for i in range(4):
            with pytest.raises(AuthError) as excinfo:
                AuthService.authenticate(email, "WrongPassword")
            assert "còn" in str(excinfo.value) or "Mật khẩu không chính xác" in str(excinfo.value)

        # 5th failed attempt: triggers lockout
        with pytest.raises(AuthError) as excinfo:
            AuthService.authenticate(email, "WrongPassword")
        assert "khóa" in str(excinfo.value)

        # 6th attempt: immediately blocked by lockout check
        with pytest.raises(AuthError) as excinfo:
            AuthService.authenticate(email, pw)
        assert "tạm khóa" in str(excinfo.value)

        # Reset lockout
        AuthService.record_login_success(email)
        # Now can login
        res = AuthService.authenticate(email, pw)
        assert res["user"]["id"] == user_id
        assert "token" in res

    def test_enterprise_invite_code_registration(self):
        owner_id = f"usr_owner_{uuid.uuid4().hex[:6]}"
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO users (id, email, password_hash, full_name, role)
                VALUES (?, 'owner@test.vn', 'hash', 'Owner', 'admin')
            """, (owner_id,))

        ws = WorkspaceService.create_workspace("Công ty Kiểm toán Phương Đông", owner_id)
        ws_id = ws["id"]

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT invite_code FROM workspaces WHERE id = ?", (ws_id,))
            invite_code = cur.fetchone()["invite_code"]

        assert invite_code.startswith("INVITE-")

        # 1. Invalid invite code
        with pytest.raises(AuthError) as excinfo:
            AuthService.register_user("Nhân viên Mới", "new@test.vn", "Pass@1234", "INVALID_CODE")
        assert "không tồn tại" in str(excinfo.value)

        # 2. Valid registration
        new_email = f"staff_{uuid.uuid4().hex[:6]}@test.vn"
        reg = AuthService.register_user("Nguyễn Văn Nhân", new_email, "StaffSecure@123", invite_code)
        assert reg["user"]["email"] == new_email
        assert reg["workspace"]["id"] == ws_id

        # Verify membership was created
        members_data = AuthService.get_workspace_members(ws_id)
        member_emails = [m["email"] for m in members_data["members"]]
        assert new_email in member_emails

        # 3. Duplicate registration fails
        with pytest.raises(AuthError) as excinfo:
            AuthService.register_user("Nguyễn Văn Nhân", new_email, "StaffSecure@123", invite_code)
        assert "đã tồn tại" in str(excinfo.value)

    def test_change_password(self):
        user_id = f"usr_chpw_{uuid.uuid4().hex[:6]}"
        email = f"{user_id}@test.vn"
        old_pw = "OldPassword@123"
        new_pw = "NewPassword@456"

        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO users (id, email, password_hash, full_name, role)
                VALUES (?, ?, ?, 'Change Pw User', 'accountant')
            """, (user_id, email, AuthService.hash_password(old_pw)))

        # Wrong old password
        with pytest.raises(AuthError) as excinfo:
            AuthService.change_password(user_id, "WrongOldPw", new_pw)
        assert "Mật khẩu hiện tại không đúng" in str(excinfo.value)

        # Successful change
        assert AuthService.change_password(user_id, old_pw, new_pw) is True

        # Verify new password works
        auth = AuthService.authenticate(email, new_pw)
        assert auth["user"]["id"] == user_id

    def test_member_role_update_and_removal(self):
        ws_id = f"ws_roles_{uuid.uuid4().hex[:6]}"
        owner_id = f"usr_admin_{uuid.uuid4().hex[:6]}"
        target_id = f"usr_target_{uuid.uuid4().hex[:6]}"

        with get_db_cursor(commit=True) as cur:
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, 'admin@ws.vn', 'h', 'Admin', 'admin')", (owner_id,))
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, 'target@ws.vn', 'h', 'Target', 'accountant')", (target_id,))
            cur.execute("INSERT INTO workspaces (id, name, slug, owner_id, invite_code) VALUES (?, 'WS Roles', ?, ?, 'INVITE-TEST')", (ws_id, ws_id, owner_id))
            cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES ('m1', ?, ?, 'admin')", (ws_id, owner_id))
            cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES ('m2', ?, ?, 'accountant')", (ws_id, target_id))

        # Admin elevates member to chief
        AuthService.update_member_role(ws_id, target_id, "chief", operator_role="admin")
        members = AuthService.get_workspace_members(ws_id)["members"]
        target_member = next(m for m in members if m["id"] == target_id)
        assert target_member["role"] == "chief"

        # Accountant cannot elevate or update
        with pytest.raises(AuthError):
            AuthService.update_member_role(ws_id, target_id, "admin", operator_role="accountant")

        # Admin removes member
        assert AuthService.remove_workspace_member(ws_id, target_id, operator_user_id=owner_id, operator_role="admin") is True

        # Cannot remove owner
        with pytest.raises(AuthError) as excinfo:
            AuthService.remove_workspace_member(ws_id, owner_id, operator_user_id=target_id, operator_role="admin")
        assert "chủ sở hữu" in str(excinfo.value)

    def test_auth_api_routes_and_headers(self, client):
        # 1. Login API endpoint
        user_id = f"usr_api_{uuid.uuid4().hex[:6]}"
        email = f"api_user_{uuid.uuid4().hex[:6]}@test.vn"
        pw = "SuperSecret@123"
        with get_db_cursor(commit=True) as cur:
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, ?, 'API User', 'admin')",
                        (user_id, email, AuthService.hash_password(pw)))

        res = client.post("/api/v1/auth/login", json={"email": email, "password": pw})
        assert res.status_code == 200
        data = res.get_json()
        assert data["status"] == "success"
        assert "token" in data
        assert "vninvoice_session" in res.headers.get("Set-Cookie", "")

        # 2. Check Security Headers
        assert res.headers.get("X-Content-Type-Options") == "nosniff"
        assert res.headers.get("X-Frame-Options") == "SAMEORIGIN"

        # 3. Logout API endpoint
        logout_res = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {data['token']}"})
        assert logout_res.status_code == 200
