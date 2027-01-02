from __future__ import annotations

import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_COLLECT_DB_DIR = Path(tempfile.mkdtemp(prefix="vnextract_wave1_collect_"))
os.environ["VN_INVOICE_DB_PATH"] = str(_COLLECT_DB_DIR / "collect.db")
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])
os.environ.pop("DATABASE_URL", None)
os.environ.pop("SUPABASE_URL", None)

from app import app  # noqa: E402
import src.database as db_mod  # noqa: E402
from src.database import get_db_cursor  # noqa: E402
from src.rules.rule_pack import evaluate_workspace_same_day_non_cash  # noqa: E402
from src.services.auth_service import AuthService  # noqa: E402
from src.services.workspace_service import WorkspaceService  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    old_db = db_mod.DB_PATH
    db_mod.reset_connection()
    db_mod.DB_PATH = tmp_path / "wave1.db"
    monkeypatch.setenv("VN_INVOICE_DB_PATH", str(db_mod.DB_PATH))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    db_mod.run_migrations()
    monkeypatch.setattr(app, "testing", True)
    yield
    db_mod.reset_connection()
    db_mod.DB_PATH = old_db


def make_workspace(suffix):
    return WorkspaceService.create_workspace(f"Wave 1 {suffix}", "usr_admin_default")["id"]


def test_static_with_session_cookie_runs_no_sql_and_is_cacheable():
    session = AuthService.create_session("usr_admin_default")
    statements = []
    conn = db_mod.get_connection()
    conn.set_trace_callback(statements.append)
    client = app.test_client()
    client.set_cookie("localhost", "vninvoice_session", session["token"])
    response = client.get("/static/css/design_system.css")
    conn.set_trace_callback(None)
    assert response.status_code == 200
    assert statements == []
    cache = response.headers.get("Cache-Control", "")
    assert "public" in cache and "max-age=3600" in cache


def test_session_last_seen_update_is_throttled_on_two_fresh_requests():
    session = AuthService.create_session("usr_admin_default")
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE user_sessions SET last_seen_at = ? WHERE id = ?", ((datetime.utcnow() - timedelta(minutes=6)).isoformat(), session["session_id"]))
    statements = []
    conn = db_mod.get_connection()
    conn.set_trace_callback(statements.append)
    client = app.test_client()
    client.set_cookie("localhost", "vninvoice_session", session["token"])
    assert client.get("/api/v1/health").status_code == 200
    first_updates = sum("UPDATE USER_SESSIONS" in sql.upper() for sql in statements)
    statements.clear()
    assert client.get("/api/v1/health").status_code == 200
    second_updates = sum("UPDATE USER_SESSIONS" in sql.upper() for sql in statements)
    conn.set_trace_callback(None)
    assert first_updates == 1
    assert second_updates == 0


def test_reconcile_50_documents_is_batched_and_tenant_scoped():
    ws_id = make_workspace("primary")
    foreign_ws_id = make_workspace("foreign")
    doc_ids = []
    extraction_ids = []
    with get_db_cursor(commit=True) as cur:
        for index in range(50):
            doc_id = f"doc_w1_{index}_{uuid.uuid4().hex[:6]}"
            extraction_id = f"ext_w1_{index}_{uuid.uuid4().hex[:6]}"
            doc_ids.append(doc_id)
            extraction_ids.append(extraction_id)
            cur.execute(
                "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) VALUES (?, ?, ?, ?, 1, 'application/xml', ?, 'invoice_xml', 'extracted')",
                (doc_id, ws_id, f"{index}.xml", f"/tmp/{doc_id}", uuid.uuid4().hex),
            )
            cur.execute(
                "INSERT INTO extractions (id, document_id, invoice_number, invoice_date, vendor_name, vendor_tax_id, buyer_name, buyer_tax_id, total_amount) VALUES (?, ?, ?, '2026-08-01', 'Vendor', '0312345678', 'Buyer', '0312345678', 6000000)",
                (extraction_id, doc_id, str(index + 1)),
            )
            cur.execute(
                "INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message) VALUES (?, ?, 'RULE_TEST', 'Test', 'Deterministic', 'PASS', 'ok')",
                (f"val_{uuid.uuid4().hex[:12]}", extraction_id),
            )
        foreign_doc = f"doc_foreign_{uuid.uuid4().hex[:8]}"
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) VALUES (?, ?, 'foreign.xml', '/tmp/foreign.xml', 1, 'application/xml', ?, 'invoice_xml', 'extracted')",
            (foreign_doc, foreign_ws_id, uuid.uuid4().hex),
        )
        cur.execute(
            "INSERT INTO extractions (id, document_id, invoice_number, invoice_date, vendor_tax_id, buyer_tax_id, total_amount) VALUES (?, ?, 'foreign', '2026-08-01', '0312345678', '0312345678', 6000000)",
            (f"ext_foreign_{uuid.uuid4().hex[:8]}", foreign_doc),
        )
    statements = []
    conn = db_mod.get_connection()
    conn.set_trace_callback(statements.append)
    response = app.test_client().get(
        f"/api/v1/workspaces/{ws_id}/reconcile", headers={"X-User-ID": "usr_admin_default"}
    )
    conn.set_trace_callback(None)
    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_json()["data"]
    assert data["count"] == 50
    assert len(data["items"]) == 50
    assert foreign_doc not in {item["document_id"] for item in data["items"]}
    sql_count = len(statements)
    assert sql_count <= 18, f"reconcile executed {sql_count} SQL statements"
    expected = evaluate_workspace_same_day_non_cash(ws_id, doc_ids[0])
    first_item = next(item for item in data["items"] if item["document_id"] == doc_ids[0])
    assert first_item["rule_evaluation"] == expected
    assert first_item["validations"][0]["rule_id"] == "RULE_TEST"


def test_accounting_api_is_no_store():
    ws_id = make_workspace("cache")
    response = app.test_client().get(
        f"/api/v1/workspaces/{ws_id}/reconcile", headers={"X-User-ID": "usr_admin_default"}
    )
    assert response.status_code == 200
    assert "no-store" in response.headers.get("Cache-Control", "")
    assert "public" not in response.headers.get("Cache-Control", "")


def test_wave1_template_and_dead_css_contract():
    explorer = (PROJECT_ROOT / "inference/web_app/templates/workspaces/explorer.html").read_text(encoding="utf-8")
    dashboard = (PROJECT_ROOT / "inference/web_app/templates/dashboard_workspace.html").read_text(encoding="utf-8")
    assert "Promise.allSettled([" in explorer or "Promise.all([" in explorer
    assert "defer src=\"https://cdn.jsdelivr.net/npm/chart.js\"" in dashboard
    assert not (PROJECT_ROOT / "inference/web_app/static/style.css").exists()
