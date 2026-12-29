# -*- coding: utf-8 -*-
"""
Workspace Invite Link Service — Role-scoped enterprise onboarding links.

Security invariants:
- Only hashed tokens (SHA-256) are stored in DB; raw tokens are returned once on creation.
- Scoped roles strictly exclude 'admin' and 'director' (only viewer, accountant, auditor, chief).
- Creation, listing, and revocation require at least 'chief' rank in the target workspace.
- Acceptance serializes via begin_write_lock() so max_uses cannot be bypassed concurrently.
- Existing workspace members are never downgraded when clicking a lower-privilege invite link.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from src.database import begin_write_lock, get_db_cursor, is_postgres
from src.services.workspace_service import WorkspaceError, WorkspaceService

INVITE_ALLOWED_ROLES = {"viewer", "accountant", "auditor", "chief"}
INVITE_MANAGER_ROLES = {"chief", "admin"}


class InviteError(Exception):
    """Structured error raised by Workspace Invite Link operations."""

    def __init__(self, message: str, code: str = "INVITE_ERROR", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc)
    if is_postgres():
        return utc_dt.isoformat(timespec="seconds")
    return utc_dt.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")


def _parse_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    raw = str(value).strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        try:
            dt = datetime.strptime(raw.split(".")[0], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").strip().encode("utf-8")).hexdigest()


def _parse_bounded_int(value: Any, *, name: str, min_val: int, max_val: int) -> int:
    """Strictly require an actual int (rejecting bool, float/inf, None, and strings) within bounds."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise InviteError(f"{name} phải là số nguyên hợp lệ.", code="INVALID_PARAMS", status_code=400)
    if value < min_val or value > max_val:
        raise InviteError(f"{name} phải nằm trong khoảng {min_val}–{max_val}.", code="INVALID_PARAMS", status_code=400)
    return value


class InviteService:
    """Role-scoped, revocable, expiring workspace invite links."""

    @staticmethod
    def _enforce_invite_manager(workspace_id: str, user_id: str) -> Dict[str, Any]:
        """Strictly allow only exact roles {'chief', 'admin'} (excludes 'director')."""
        ws = WorkspaceService.enforce_access(workspace_id, user_id)
        if ws.get("role") not in INVITE_MANAGER_ROLES:
            raise WorkspaceError("Chỉ Trưởng kế toán (chief) hoặc Quản trị viên (admin) mới được quản lý liên kết mời.")
        return ws

    @classmethod
    def create_invite_link(
        cls,
        workspace_id: str,
        created_by: str,
        role: str = "accountant",
        *,
        max_uses: int = 10,
        expires_hours: int = 72,
    ) -> Dict[str, Any]:
        cls._enforce_invite_manager(workspace_id, created_by)
        clean_role = str(role or "").strip().lower()
        if clean_role not in INVITE_ALLOWED_ROLES:
            raise InviteError(
                f"Vai trò '{role}' không được phép gán qua liên kết mời (chỉ cho phép: viewer, accountant, auditor, chief).",
                code="INVALID_INVITE_ROLE",
                status_code=400,
            )
        max_uses_int = _parse_bounded_int(max_uses, name="max_uses", min_val=1, max_val=500)
        exp_hours_int = _parse_bounded_int(expires_hours, name="expires_hours", min_val=1, max_val=720)

        invite_id = f"inv_{uuid.uuid4().hex[:14]}"
        raw_token = secrets.token_urlsafe(24)
        token_hash = _hash_token(raw_token)
        expires_at = _format_utc(_utc_now() + timedelta(hours=exp_hours_int))

        with get_db_cursor(commit=True) as cur:
            cur.execute(
                """
                INSERT INTO workspace_invite_links (
                    id, workspace_id, token_hash, role, created_by, max_uses, used_count, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (invite_id, workspace_id, token_hash, clean_role, created_by, max_uses_int, expires_at),
            )

        return {
            "invite_id": invite_id,
            "workspace_id": workspace_id,
            "raw_token": raw_token,
            "accept_api_path": f"/api/v1/invites/{raw_token}/accept",
            "role": clean_role,
            "max_uses": max_uses_int,
            "used_count": 0,
            "expires_at": expires_at,
        }

    @classmethod
    def list_invite_links(cls, workspace_id: str, user_id: str) -> List[Dict[str, Any]]:
        cls._enforce_invite_manager(workspace_id, user_id)
        now_dt = _utc_now()
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                """
                SELECT id, workspace_id, role, created_by, max_uses, used_count, expires_at, revoked_at, created_at
                FROM workspace_invite_links
                WHERE workspace_id = ?
                ORDER BY created_at DESC
                """,
                (workspace_id,),
            )
            rows = cur.fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            exp_dt = _parse_utc(r["expires_at"])
            is_revoked = r["revoked_at"] is not None
            is_expired = bool(exp_dt and exp_dt <= now_dt)
            is_exhausted = int(r["used_count"] or 0) >= int(r["max_uses"] or 0)
            status = "revoked" if is_revoked else ("expired" if is_expired else ("exhausted" if is_exhausted else "active"))
            out.append({
                "invite_id": r["id"],
                "workspace_id": r["workspace_id"],
                "role": r["role"],
                "created_by": r["created_by"],
                "max_uses": int(r["max_uses"] or 0),
                "used_count": int(r["used_count"] or 0),
                "expires_at": str(r["expires_at"]),
                "revoked_at": str(r["revoked_at"]) if r["revoked_at"] is not None else None,
                "status": status,
                "created_at": str(r["created_at"]),
            })
        return out

    @classmethod
    def revoke_invite_link(cls, workspace_id: str, invite_id: str, user_id: str) -> Dict[str, Any]:
        cls._enforce_invite_manager(workspace_id, user_id)
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT token_hash FROM workspace_invite_links WHERE id = ? AND workspace_id = ?",
                (invite_id, workspace_id),
            )
            row = cur.fetchone()
        if not row:
            raise InviteError("Không tìm thấy liên kết mời trong workspace.", code="INVITE_NOT_FOUND", status_code=404)

        token_hash = str(row["token_hash"])
        with get_db_cursor(commit=True) as cur:
            # Use identical lock key as accept_invite_link so revoke & accept serialize on Postgres & SQLite.
            begin_write_lock(cur, lock_key=f"invite:{token_hash}")
            cur.execute(
                """
                UPDATE workspace_invite_links
                SET revoked_at = CURRENT_TIMESTAMP
                WHERE id = ? AND workspace_id = ? AND revoked_at IS NULL
                """,
                (invite_id, workspace_id),
            )
        return {"invite_id": invite_id, "workspace_id": workspace_id, "revoked": True}

    @classmethod
    def accept_invite_link(cls, raw_token: str, user_id: str) -> Dict[str, Any]:
        clean_token = str(raw_token or "").strip()
        if not clean_token:
            raise InviteError("Mã mời không hợp lệ.", code="INVITE_NOT_FOUND", status_code=404)
        token_hash = _hash_token(clean_token)

        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, lock_key=f"invite:{token_hash}")
            cur.execute(
                """
                SELECT id, workspace_id, role, max_uses, used_count, expires_at, revoked_at
                FROM workspace_invite_links
                WHERE token_hash = ?
                """,
                (token_hash,),
            )
            inv = cur.fetchone()
            if not inv:
                raise InviteError("Liên kết mời không tồn tại.", code="INVITE_NOT_FOUND", status_code=404)
            if inv["revoked_at"] is not None:
                raise InviteError("Liên kết mời đã bị thu hồi.", code="INVITE_REVOKED", status_code=410)
            # R7-04: Evaluate current UTC time AFTER acquiring the lock and reading the invite row.
            now_dt = _utc_now()
            exp_dt = _parse_utc(inv["expires_at"])
            if exp_dt and exp_dt <= now_dt:
                raise InviteError("Liên kết mời đã hết hạn.", code="INVITE_EXPIRED", status_code=410)

            ws_id = inv["workspace_id"]
            cur.execute(
                "SELECT role FROM memberships WHERE workspace_id = ? AND user_id = ?",
                (ws_id, user_id),
            )
            existing_mem = cur.fetchone()
            if existing_mem:
                return {
                    "workspace_id": ws_id,
                    "role": existing_mem["role"],
                    "already_member": True,
                }

            if int(inv["used_count"] or 0) >= int(inv["max_uses"] or 0):
                raise InviteError("Liên kết mời đã đạt số lượt sử dụng tối đa.", code="INVITE_EXHAUSTED", status_code=410)

            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                (f"mem_{uuid.uuid4().hex[:10]}", ws_id, user_id, inv["role"]),
            )
            cur.execute(
                "UPDATE workspace_invite_links SET used_count = used_count + 1 WHERE id = ?",
                (inv["id"],),
            )
            return {
                "workspace_id": ws_id,
                "role": inv["role"],
                "already_member": False,
            }
