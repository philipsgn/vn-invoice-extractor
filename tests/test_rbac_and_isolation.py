# -*- coding: utf-8 -*-
"""
RBAC & Multi-Tenant Isolation Test Suite.
Verifies:
- Strict cross-workspace isolation (Zero cross-tenant data leakage)
- Role-based access control: director, chief, admin, accountant, viewer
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
from src.services.workspace_service import WorkspaceService, WorkspaceError
from src.services.review_service import ReviewService, ReviewError

@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c

class TestRBACAndIsolation:
    def test_tenant_isolation_between_workspaces(self, client):
        # Create two distinct workspaces
        ws_a = f"ws_tenant_a_{uuid.uuid4().hex[:6]}"
        ws_b = f"ws_tenant_b_{uuid.uuid4().hex[:6]}"

        user_a = f"usr_a_{uuid.uuid4().hex[:6]}"
        user_b = f"usr_b_{uuid.uuid4().hex[:6]}"

        with get_db_cursor(commit=True) as cur:
            # Users
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'User A', 'admin')",
                        (user_a, f"{user_a}@test.vn"))
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'User B', 'admin')",
                        (user_b, f"{user_b}@test.vn"))

            # Workspaces
            cur.execute("INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'Tenant A', ?, ?)",
                        (ws_a, ws_a, user_a))
            cur.execute("INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'Tenant B', ?, ?)",
                        (ws_b, ws_b, user_b))

            # Memberships
            cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'admin')",
                        (f"mem_{uuid.uuid4().hex[:6]}", ws_a, user_a))
            cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'admin')",
                        (f"mem_{uuid.uuid4().hex[:6]}", ws_b, user_b))

            # Document in Workspace A
            doc_a = f"doc_a_{uuid.uuid4().hex[:6]}"
            cur.execute("""
                INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, status)
                VALUES (?, ?, 'doc_a.pdf', 'dummy_path', 100, 'application/pdf', 'hash_a', 'approved')
            """, (doc_a, ws_a))

        # User B attempts to access Workspace A -> MUST be denied (403/WorkspaceError)
        with pytest.raises(WorkspaceError):
            WorkspaceService.enforce_access(workspace_id=ws_a, user_id=user_b)

        # User A can access Workspace A
        ws_data = WorkspaceService.enforce_access(workspace_id=ws_a, user_id=user_a)
        assert ws_data["id"] == ws_a

    def test_rbac_roles_permissions(self):
        ws_id = f"ws_rbac_{uuid.uuid4().hex[:6]}"
        owner_id = f"usr_admin_{uuid.uuid4().hex[:6]}"

        u_director = f"usr_dir_{uuid.uuid4().hex[:6]}"
        u_chief = f"usr_chief_{uuid.uuid4().hex[:6]}"
        u_accountant = f"usr_acc_{uuid.uuid4().hex[:6]}"
        u_viewer = f"usr_view_{uuid.uuid4().hex[:6]}"

        with get_db_cursor(commit=True) as cur:
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Admin', 'admin')", (owner_id, f"{owner_id}@test.vn"))
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Director', 'director')", (u_director, f"{u_director}@test.vn"))
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Chief', 'chief')", (u_chief, f"{u_chief}@test.vn"))
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Accountant', 'accountant')", (u_accountant, f"{u_accountant}@test.vn"))
            cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Viewer', 'viewer')", (u_viewer, f"{u_viewer}@test.vn"))

            cur.execute("INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'RBAC Test', ?, ?)", (ws_id, ws_id, owner_id))
            cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'admin')", (f"m_{uuid.uuid4().hex[:6]}", ws_id, owner_id))
            cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'director')", (f"m_{uuid.uuid4().hex[:6]}", ws_id, u_director))
            cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'chief')", (f"m_{uuid.uuid4().hex[:6]}", ws_id, u_chief))
            cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'accountant')", (f"m_{uuid.uuid4().hex[:6]}", ws_id, u_accountant))
            cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'viewer')", (f"m_{uuid.uuid4().hex[:6]}", ws_id, u_viewer))

            doc_id = f"doc_{uuid.uuid4().hex[:6]}"
            cur.execute("""
                INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, status)
                VALUES (?, ?, 'sample.pdf', 'path', 100, 'application/pdf', 'hash', 'extracted')
            """, (doc_id, ws_id))

        # 1. Director can access with 'viewer' and 'chief' requirements (dashboard overview)
        ws_dir = WorkspaceService.enforce_access(ws_id, u_director, required_role="viewer")
        assert ws_dir["role"] == "director"

        # 2. Chief can approve document
        res_chief = ReviewService.review_document(ws_id, doc_id, "approve", "Duyệt bởi Chief", u_chief, "chief")
        assert res_chief["status"] == "approved"

        # 2b. Director can approve document
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE documents SET status = 'extracted' WHERE id = ?", (doc_id,))
        res_dir = ReviewService.review_document(ws_id, doc_id, "approve", "Duyệt bởi Director", u_director, "director")
        assert res_dir["status"] == "approved"

        # Reset status to extracted for next test
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE documents SET status = 'extracted' WHERE id = ?", (doc_id,))

        # 3. Accountant CANNOT approve document (raises ReviewError 403)
        with pytest.raises(ReviewError) as exc_acc:
            ReviewService.review_document(ws_id, doc_id, "approve", "Duyệt bởi Accountant", u_accountant, "accountant")
        assert exc_acc.value.status_code == 403

        # 4. Viewer CANNOT approve document (raises ReviewError 403)
        with pytest.raises(ReviewError) as exc_view:
            ReviewService.review_document(ws_id, doc_id, "approve", "Duyệt bởi Viewer", u_viewer, "viewer")
        assert exc_view.value.status_code == 403
