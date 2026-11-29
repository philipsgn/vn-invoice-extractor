# -*- coding: utf-8 -*-
"""
Workspace Service - Multi-tenant workspace management, memberships, and isolation checks.
"""
import uuid
from typing import List, Dict, Optional, Any
from src.database import get_db_cursor

class WorkspaceError(Exception):
    pass

class WorkspaceService:
    @staticmethod
    def list_workspaces(user_id: str) -> List[Dict[str, Any]]:
        """List all workspaces that the user owns or is a member of."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT w.id, w.name, w.slug, w.description, m.role,
                       (SELECT COUNT(*) FROM documents d WHERE d.workspace_id = w.id AND d.deleted_at IS NULL) as documents_count
                FROM workspaces w
                JOIN memberships m ON w.id = m.workspace_id
                WHERE m.user_id = ?
                ORDER BY w.created_at ASC
            """, (user_id,))
            rows = cur.fetchall()
            return [dict(r) for r in rows]

    @staticmethod
    def get_workspace(workspace_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        """Get workspace details and verify user membership (Tenant Isolation)."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT w.id, w.name, w.slug, w.description, m.role,
                       (SELECT COUNT(*) FROM documents d WHERE d.workspace_id = w.id AND d.deleted_at IS NULL) as documents_count
                FROM workspaces w
                JOIN memberships m ON w.id = m.workspace_id
                WHERE w.id = ? AND m.user_id = ?
            """, (workspace_id, user_id))
            row = cur.fetchone()
            return dict(row) if row else None

    @staticmethod
    def create_workspace(name: str, owner_id: str, description: str = "") -> Dict[str, Any]:
        """Create a new workspace and assign owner membership."""
        ws_id = f"ws_{uuid.uuid4().hex[:10]}"
        slug = name.lower().replace(" ", "-").replace("/", "-")
        # Ensure unique slug
        slug = f"{slug}-{uuid.uuid4().hex[:4]}"
        
        invite_code = f"INVITE-{uuid.uuid4().hex[:8].upper()}"
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO workspaces (id, name, slug, description, owner_id, invite_code)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (ws_id, name, slug, description, owner_id, invite_code))
            
            cur.execute("""
                INSERT INTO memberships (id, workspace_id, user_id, role)
                VALUES (?, ?, ?, 'admin')
            """, (f"mem_{uuid.uuid4().hex[:10]}", ws_id, owner_id))
            
        return {"id": ws_id, "name": name, "slug": slug, "description": description}

    @classmethod
    def enforce_access(cls, workspace_id: str, user_id: str, required_role: Optional[str] = None) -> Dict[str, Any]:
        """Enforces tenant isolation. Raises WorkspaceError if access is denied."""
        ws = cls.get_workspace(workspace_id, user_id)
        if not ws:
            raise WorkspaceError("Truy cập bị từ chối: Không có quyền truy cập Workspace này (403/404).")
            
        if required_role:
            role_ranks = {"viewer": 1, "accountant": 2, "auditor": 3, "chief": 4, "director": 4, "admin": 5}
            user_rank = role_ranks.get(ws["role"], 0)
            req_rank = role_ranks.get(required_role, 5)
            if user_rank < req_rank:
                raise WorkspaceError(f"Truy cập bị từ chối: Yêu cầu quyền tối thiểu là '{required_role}'.")
        return ws
