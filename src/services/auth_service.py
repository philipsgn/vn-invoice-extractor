# -*- coding: utf-8 -*-
"""
Authentication & Enterprise Security Service.
Features:
- PBKDF2:SHA256 password hashing & policy enforcement
- Brute-force protection & automatic 15-minute lockouts (5 failed attempts)
- Cryptographic session token & CSRF token lifecycle management
- Enterprise onboarding via Workspace Invite Codes
- Multi-tenant Role-Based Access Control (RBAC) member management
"""
import json
import re
import uuid
import secrets
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, Optional, Tuple, List
from werkzeug.security import generate_password_hash, check_password_hash

from src.database import get_db_cursor

LOCKOUT_THRESHOLD = 5
LOCKOUT_DURATION_MINUTES = 15
SESSION_LIFETIME_DAYS = 7

class AuthError(Exception):
    """Custom exception for authentication and authorization errors."""
    pass

class AuthService:
    # --- Password Utilities ---
    @staticmethod
    def hash_password(password: str) -> str:
        """Hash a plaintext password using PBKDF2:SHA256."""
        return generate_password_hash(password, method="pbkdf2:sha256")

    @staticmethod
    def verify_password(password: str, password_hash: str) -> bool:
        """Verify password against stored PBKDF2 hash."""
        if not password or not password_hash:
            return False
        return check_password_hash(password_hash, password)

    @staticmethod
    def validate_password_strength(password: str) -> Tuple[bool, str]:
        """
        Validate password complexity:
        - At least 8 characters
        - Contains at least one uppercase or lowercase letter
        - Contains at least one digit or symbol
        """
        if len(password) < 8:
            return False, "Mật khẩu phải có độ dài tối thiểu 8 ký tự."
        if not re.search(r"[A-Za-z]", password):
            return False, "Mật khẩu phải chứa ít nhất một chữ cái."
        if not re.search(r"[\d\W]", password):
            return False, "Mật khẩu phải chứa ít nhất một chữ số hoặc ký tự đặc biệt."
        return True, ""

    # --- Brute-Force & Lockout Control ---
    @staticmethod
    def check_lockout(email: str) -> Tuple[bool, int]:
        """
        Check if an email is currently locked out.
        Returns: (is_locked, remaining_seconds)
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT failed_attempts, locked_until 
                FROM auth_lockouts 
                WHERE email = ?
            """, (email.lower().strip(),))
            row = cur.fetchone()
            if not row or not row["locked_until"]:
                return False, 0

            try:
                # Handle SQLite ISO string timestamps and PostgreSQL TIMESTAMPTZ datetimes
                locked_until_raw = row["locked_until"]
                if isinstance(locked_until_raw, str):
                    locked_until = datetime.fromisoformat(locked_until_raw.replace("Z", "+00:00"))
                else:
                    locked_until = locked_until_raw

                if isinstance(locked_until, datetime) and locked_until.tzinfo is not None:
                    locked_until = locked_until.astimezone(timezone.utc).replace(tzinfo=None)

                now = datetime.utcnow()
                if locked_until > now:
                    remaining_secs = int((locked_until - now).total_seconds())
                    return True, max(1, remaining_secs)
            except Exception:
                pass

            return False, 0

    @staticmethod
    def record_login_failure(email: str, ip_address: str = "") -> Dict[str, Any]:
        """
        Record a failed login attempt. Locks account if threshold is reached.
        """
        email_clean = email.lower().strip()
        now = datetime.utcnow()
        with get_db_cursor(commit=True) as cur:
            cur.execute("SELECT failed_attempts, locked_until FROM auth_lockouts WHERE email = ?", (email_clean,))
            row = cur.fetchone()
            
            attempts = 1
            if row:
                attempts = row["failed_attempts"] + 1

            if attempts >= LOCKOUT_THRESHOLD:
                locked_until = now + timedelta(minutes=LOCKOUT_DURATION_MINUTES)
                cur.execute("""
                    INSERT INTO auth_lockouts (email, failed_attempts, locked_until, last_attempt_ip, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(email) DO UPDATE SET
                        failed_attempts = excluded.failed_attempts,
                        locked_until = excluded.locked_until,
                        last_attempt_ip = excluded.last_attempt_ip,
                        updated_at = excluded.updated_at
                """, (email_clean, attempts, locked_until.isoformat(), ip_address, now.isoformat()))
                return {
                    "locked": True,
                    "attempts": attempts,
                    "remaining_attempts": 0,
                    "locked_minutes": LOCKOUT_DURATION_MINUTES
                }
            else:
                cur.execute("""
                    INSERT INTO auth_lockouts (email, failed_attempts, locked_until, last_attempt_ip, updated_at)
                    VALUES (?, ?, NULL, ?, ?)
                    ON CONFLICT(email) DO UPDATE SET
                        failed_attempts = excluded.failed_attempts,
                        last_attempt_ip = excluded.last_attempt_ip,
                        updated_at = excluded.updated_at
                """, (email_clean, attempts, ip_address, now.isoformat()))
                return {
                    "locked": False,
                    "attempts": attempts,
                    "remaining_attempts": max(0, LOCKOUT_THRESHOLD - attempts),
                    "locked_minutes": 0
                }

    @staticmethod
    def record_login_success(email: str) -> None:
        """Reset failed attempts upon successful login."""
        email_clean = email.lower().strip()
        with get_db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM auth_lockouts WHERE email = ?", (email_clean,))

    # --- Session Token Management ---
    @staticmethod
    def _hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @classmethod
    def create_session(cls, user_id: str, ip_address: str = "", user_agent: str = "") -> Dict[str, Any]:
        """Create a new authenticated session and return raw tokens for cookies/headers."""
        raw_session_token = secrets.token_urlsafe(36)
        token_hash = cls._hash_token(raw_session_token)
        csrf_token = secrets.token_hex(20)
        session_id = f"sess_{uuid.uuid4().hex[:12]}"
        
        expires_at = (datetime.utcnow() + timedelta(days=SESSION_LIFETIME_DAYS)).isoformat()
        now = datetime.utcnow().isoformat()

        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO user_sessions (id, user_id, token_hash, csrf_token, ip_address, user_agent, expires_at, created_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (session_id, user_id, token_hash, csrf_token, ip_address, user_agent, expires_at, now, now))

        return {
            "session_id": session_id,
            "token": raw_session_token,
            "csrf_token": csrf_token,
            "expires_at": expires_at
        }

    @classmethod
    def get_session_user(cls, raw_token: str) -> Optional[Dict[str, Any]]:
        """Validate session token and retrieve associated user."""
        if not raw_token:
            return None
        token_hash = cls._hash_token(raw_token)
        now = datetime.now(timezone.utc)
        now_str = now.replace(tzinfo=None).isoformat()

        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT s.id as session_id, s.user_id, s.csrf_token, s.expires_at, s.last_seen_at,
                       u.email, u.full_name, u.avatar_url, u.role, u.is_active
                FROM user_sessions s
                JOIN users u ON s.user_id = u.id
                WHERE s.token_hash = ? AND s.expires_at > ?
            """, (token_hash, now_str))
            row = cur.fetchone()
            if not row:
                return None
            
            last_seen = row["last_seen_at"]
            if isinstance(last_seen, str):
                try:
                    last_seen = datetime.fromisoformat(last_seen.replace("Z", "+00:00"))
                except ValueError:
                    last_seen = None
            if last_seen is not None:
                if last_seen.tzinfo is None:
                    last_seen = last_seen.replace(tzinfo=timezone.utc)
                else:
                    last_seen = last_seen.astimezone(timezone.utc)
            should_touch = False
            if last_seen is None or (now - last_seen).total_seconds() >= 300:
                should_touch = True
            session_user = {
                "session_id": row["session_id"],
                "user_id": row["user_id"],
                "email": row["email"],
                "full_name": row["full_name"],
                "avatar_url": row["avatar_url"],
                "role": row["role"],
                "is_active": bool(row["is_active"]),
                "csrf_token": row["csrf_token"],
                "expires_at": row["expires_at"].isoformat() if isinstance(row["expires_at"], datetime) else row["expires_at"]
            }

        if should_touch:
            with get_db_cursor(commit=True) as wcur:
                wcur.execute(
                    "UPDATE user_sessions SET last_seen_at = ? WHERE id = ?",
                    (now_str, session_user["session_id"]),
                )

        return session_user

    @classmethod
    def revoke_session(cls, raw_token: str) -> bool:
        """Revoke a single session token (logout)."""
        if not raw_token:
            return False
        token_hash = cls._hash_token(raw_token)
        with get_db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM user_sessions WHERE token_hash = ?", (token_hash,))
            return cur.rowcount > 0

    @classmethod
    def revoke_all_user_sessions(cls, user_id: str) -> int:
        """Revoke all sessions for a user (on password reset / account compromise)."""
        with get_db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
            return cur.rowcount

    # --- Core Authentication & Onboarding ---
    @classmethod
    def authenticate(cls, email: str, password: str, ip_address: str = "", user_agent: str = "") -> Dict[str, Any]:
        """Authenticate user with brute-force lockout safeguards."""
        email_clean = email.lower().strip()
        
        # 1. Check lockout
        is_locked, remaining_secs = cls.check_lockout(email_clean)
        if is_locked:
            mins = (remaining_secs + 59) // 60
            raise AuthError(f"Tài khoản đang bị tạm khóa bảo mật do nhập sai nhiều lần. Vui lòng thử lại sau {mins} phút.")

        # 2. Query user
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT id, email, password_hash, full_name, avatar_url, role, is_active
                FROM users
                WHERE LOWER(email) = ?
            """, (email_clean,))
            user = cur.fetchone()

        # 3. Check credentials
        if not user or not user["is_active"]:
            fail_info = cls.record_login_failure(email_clean, ip_address)
            if fail_info["locked"]:
                raise AuthError(f"Nhập sai {LOCKOUT_THRESHOLD} lần liên tiếp. Tài khoản đã bị tạm khóa {LOCKOUT_DURATION_MINUTES} phút.")
            raise AuthError("Email hoặc mật khẩu không chính xác.")

        if not cls.verify_password(password, user["password_hash"]):
            fail_info = cls.record_login_failure(email_clean, ip_address)
            if fail_info["locked"]:
                raise AuthError(f"Nhập sai {LOCKOUT_THRESHOLD} lần liên tiếp. Tài khoản đã bị tạm khóa {LOCKOUT_DURATION_MINUTES} phút.")
            rem = fail_info["remaining_attempts"]
            raise AuthError(f"Mật khẩu không chính xác. Bạn còn {rem} lần thử trước khi tài khoản bị khóa tạm thời.")

        # 4. Success: clear lockouts & issue session
        cls.record_login_success(email_clean)
        session_info = cls.create_session(user["id"], ip_address, user_agent)
        
        return {
            "user": {
                "id": user["id"],
                "email": user["email"],
                "full_name": user["full_name"],
                "avatar_url": user["avatar_url"],
                "role": user["role"]
            },
            "token": session_info["token"],
            "csrf_token": session_info["csrf_token"],
            "expires_at": session_info["expires_at"]
        }

    @classmethod
    def authenticate_google(
        cls,
        email: str,
        full_name: str = "",
        avatar_url: Optional[str] = None,
        mode: str = "personal",
        ip_address: str = "",
        user_agent: str = "",
    ) -> Dict[str, Any]:
        """Authenticate or onboard a user via Google OAuth 2.0 (Personal or Business mode)."""
        email_clean = (email or "").lower().strip()
        if not email_clean or "@" not in email_clean:
            raise AuthError("Google không trả về địa chỉ email hợp lệ.")

        account_mode = "business" if str(mode).lower().strip() == "business" else "personal"
        display_name = (full_name or "").strip() or email_clean.split("@", 1)[0]

        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                SELECT id, email, full_name, avatar_url, role, is_active
                FROM users
                WHERE LOWER(email) = ?
            """, (email_clean,))
            user = cur.fetchone()

            if user:
                if not user["is_active"]:
                    raise AuthError("Tài khoản này đang bị vô hiệu hóa.")
                user_id = user["id"]
                role = user["role"]
                if avatar_url and not user["avatar_url"]:
                    cur.execute("UPDATE users SET avatar_url = ? WHERE id = ?", (avatar_url, user_id))
                user_dict = {
                    "id": user_id,
                    "email": user["email"],
                    "full_name": user["full_name"] or display_name,
                    "avatar_url": avatar_url or user["avatar_url"],
                    "role": role,
                }
            else:
                user_id = f"usr_{uuid.uuid4().hex[:12]}"
                random_pw_hash = cls.hash_password(secrets.token_urlsafe(24))
                role = "admin"
                cur.execute("""
                    INSERT INTO users (id, email, password_hash, full_name, avatar_url, role, is_active)
                    VALUES (?, ?, ?, ?, ?, ?, 1)
                """, (user_id, email_clean, random_pw_hash, display_name, avatar_url, role))

                ws_id = f"ws_{uuid.uuid4().hex[:10]}"
                ws_name = (
                    f"Doanh nghiệp — {display_name}"
                    if account_mode == "business"
                    else f"Không gian cá nhân — {display_name}"
                )
                ws_slug = f"{account_mode}-{uuid.uuid4().hex[:8]}"
                invite_code = f"VNE-{secrets.token_hex(3).upper()}"
                settings_json = json.dumps({"account_mode": account_mode}, ensure_ascii=False)
                cur.execute("""
                    INSERT INTO workspaces (id, name, slug, description, owner_id, settings_json, invite_code)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    ws_id,
                    ws_name,
                    ws_slug,
                    "Khởi tạo tự động qua Google Sign-In",
                    user_id,
                    settings_json,
                    invite_code,
                ))
                mem_id = f"mem_{uuid.uuid4().hex[:12]}"
                cur.execute("""
                    INSERT INTO memberships (id, workspace_id, user_id, role)
                    VALUES (?, ?, ?, ?)
                """, (mem_id, ws_id, user_id, "admin"))

                user_dict = {
                    "id": user_id,
                    "email": email_clean,
                    "full_name": display_name,
                    "avatar_url": avatar_url,
                    "role": role,
                }

        session_info = cls.create_session(user_dict["id"], ip_address, user_agent)
        return {
            "user": user_dict,
            "account_mode": account_mode,
            "token": session_info["token"],
            "csrf_token": session_info["csrf_token"],
            "expires_at": session_info["expires_at"],
        }

    @classmethod
    def register_user(cls, full_name: str, email: str, password: str, invite_code: str, ip_address: str = "") -> Dict[str, Any]:
        """
        Enterprise onboarding: Register a new user into a workspace using its Enterprise Invite Code.
        """
        full_name_clean = full_name.strip()
        email_clean = email.lower().strip()
        code_clean = invite_code.strip().upper()

        if not full_name_clean:
            raise AuthError("Vui lòng nhập Họ và tên.")
        if not email_clean or "@" not in email_clean:
            raise AuthError("Email không hợp lệ.")
        if not code_clean:
            raise AuthError("Vui lòng nhập Mã mời doanh nghiệp (Invite Code).")

        # 1. Password complexity check
        is_strong, msg = cls.validate_password_strength(password)
        if not is_strong:
            raise AuthError(msg)

        # 2. Check invite code
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT id, name FROM workspaces WHERE invite_code = ?
            """, (code_clean,))
            ws = cur.fetchone()
            if not ws:
                raise AuthError("Mã mời doanh nghiệp không tồn tại hoặc không hợp lệ. Vui lòng liên hệ Kế toán trưởng hoặc Quản trị viên.")
            
            workspace_id = ws["id"]
            workspace_name = ws["name"]

            # 3. Check existing user
            cur.execute("SELECT id FROM users WHERE LOWER(email) = ?", (email_clean,))
            if cur.fetchone():
                raise AuthError("Email này đã tồn tại trong hệ thống. Vui lòng đăng nhập.")

        # 4. Create user & membership
        user_id = f"usr_{uuid.uuid4().hex[:10]}"
        hashed_pw = cls.hash_password(password)
        mem_id = f"mem_{uuid.uuid4().hex[:10]}"
        now = datetime.utcnow().isoformat()

        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO users (id, email, password_hash, full_name, avatar_url, role, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, NULL, 'accountant', 1, ?, ?)
            """, (user_id, email_clean, hashed_pw, full_name_clean, now, now))

            cur.execute("""
                INSERT INTO memberships (id, workspace_id, user_id, role, created_at)
                VALUES (?, ?, ?, 'accountant', ?)
            """, (mem_id, workspace_id, user_id, now))

        # 5. Issue session
        session_info = cls.create_session(user_id, ip_address, "Registration")
        return {
            "user": {
                "id": user_id,
                "email": email_clean,
                "full_name": full_name_clean,
                "role": "accountant"
            },
            "workspace": {
                "id": workspace_id,
                "name": workspace_name
            },
            "token": session_info["token"],
            "csrf_token": session_info["csrf_token"],
            "expires_at": session_info["expires_at"]
        }

    @classmethod
    def change_password(cls, user_id: str, old_password: str, new_password: str) -> bool:
        """Change user password after verifying old password and validating complexity."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,))
            user = cur.fetchone()
            if not user:
                raise AuthError("Không tìm thấy thông tin người dùng.")

            if not cls.verify_password(old_password, user["password_hash"]):
                raise AuthError("Mật khẩu hiện tại không đúng.")

        is_strong, msg = cls.validate_password_strength(new_password)
        if not is_strong:
            raise AuthError(msg)

        hashed = cls.hash_password(new_password)
        now = datetime.utcnow().isoformat()
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?", (hashed, now, user_id))

        return True

    # --- Enterprise Member Management ---
    @staticmethod
    def get_workspace_members(workspace_id: str) -> Dict[str, Any]:
        """Fetch workspace members and workspace invite code."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT id, name, invite_code FROM workspaces WHERE id = ?", (workspace_id,))
            ws = cur.fetchone()
            if not ws:
                raise AuthError("Không tìm thấy Không gian làm việc.")

            cur.execute("""
                SELECT u.id, u.email, u.full_name, u.avatar_url, m.role, m.created_at as joined_at
                FROM memberships m
                JOIN users u ON m.user_id = u.id
                WHERE m.workspace_id = ?
                ORDER BY CASE m.role 
                    WHEN 'admin' THEN 1 
                    WHEN 'chief' THEN 2 
                    WHEN 'auditor' THEN 3 
                    WHEN 'accountant' THEN 4 
                    ELSE 5 
                END, m.created_at ASC
            """, (workspace_id,))
            members = [dict(r) for r in cur.fetchall()]

            return {
                "workspace_id": ws["id"],
                "workspace_name": ws["name"],
                "invite_code": ws["invite_code"],
                "members": members
            }

    @staticmethod
    def update_member_role(workspace_id: str, target_user_id: str, new_role: str, operator_role: str) -> bool:
        """Update member role. Only admin/chief can perform this action."""
        if operator_role not in ("admin", "chief"):
            raise AuthError("Chỉ Quản trị viên (Admin) hoặc Kế toán trưởng (Chief) mới có quyền phân quyền thành viên.")

        valid_roles = ("admin", "chief", "auditor", "accountant", "viewer")
        if new_role not in valid_roles:
            raise AuthError("Vai trò không hợp lệ.")

        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                UPDATE memberships 
                SET role = ? 
                WHERE workspace_id = ? AND user_id = ?
            """, (new_role, workspace_id, target_user_id))
            if cur.rowcount == 0:
                raise AuthError("Không tìm thấy thành viên trong Không gian làm việc này.")
            return True

    @staticmethod
    def remove_workspace_member(workspace_id: str, target_user_id: str, operator_user_id: str, operator_role: str) -> bool:
        """Remove a member from workspace."""
        if operator_role not in ("admin", "chief"):
            raise AuthError("Chỉ Quản trị viên hoặc Kế toán trưởng mới có quyền xóa thành viên.")

        if target_user_id == operator_user_id:
            raise AuthError("Không thể tự xóa chính mình khỏi Không gian làm việc.")

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT owner_id FROM workspaces WHERE id = ?", (workspace_id,))
            ws = cur.fetchone()
            if ws and ws["owner_id"] == target_user_id:
                raise AuthError("Không thể xóa chủ sở hữu (Owner) của Không gian làm việc.")

        with get_db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM memberships WHERE workspace_id = ? AND user_id = ?", (workspace_id, target_user_id))
            return cur.rowcount > 0
