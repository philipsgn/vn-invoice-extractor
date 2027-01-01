# -*- coding: utf-8 -*-
"""
Audit Service - Append-only audit logger for compliance and tracking.
Stores full diffs: {field, old, new, user, timestamp}
"""
import json
import uuid
from typing import List, Dict, Any, Optional
from src.database import get_db_cursor

class AuditService:
    @staticmethod
    def log_change(
        workspace_id: str,
        user_id: str,
        action: str,
        entity_type: str,
        entity_id: str,
        diff: dict,
        ip_address: str = ""
    ) -> str:
        """Appends audit record to append-only audit_log table."""
        audit_id = f"aud_{uuid.uuid4().hex[:12]}"
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO audit_log (
                    id, workspace_id, user_id, action, entity_type, 
                    entity_id, change_diff_json, ip_address
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                audit_id, workspace_id, user_id, action, entity_type, entity_id,
                json.dumps(diff, ensure_ascii=False), ip_address
            ))
        return audit_id

    @staticmethod
    def get_document_audit_trail(document_id: str, workspace_id: str) -> List[Dict[str, Any]]:
        """Fetch audit trail for a specific document strictly scoped to workspace_id."""
        if not workspace_id or not str(workspace_id).strip():
            raise ValueError("workspace_id is required for tenant-isolated audit history lookup.")
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT a.*, COALESCE(u.full_name, 'Hệ thống') as user_name, u.email as user_email
                FROM audit_log a
                LEFT JOIN users u ON a.user_id = u.id
                WHERE a.workspace_id = ? AND a.entity_id = ?
                ORDER BY a.created_at DESC
            """, (workspace_id, document_id))
            rows = cur.fetchall()
            return [dict(r) for r in rows]
