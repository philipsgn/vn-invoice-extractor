# -*- coding: utf-8 -*-
"""
Regression Tests for Reproducible Golden XML Eval & Export Review Gate.
"""
import os
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

import app  # noqa: F401, E402  -- ensures schema bootstrap
from scripts.eval_golden_xml import run_eval
from src.database import get_db_cursor
from src.services.export_service import ExportService


def test_golden_xml_eval_reproducible():
    report = run_eval()
    assert report["sample_count"] == 3
    assert report["overall_field_exact_match"] == 1.0
    assert report["rule_verdict_accuracy"] == 1.0
    assert report["all_passed"] is True


def test_export_precheck_flags_unapproved_documents():
    ws_id = f"ws_gate_{uuid.uuid4().hex[:8]}"
    user_id = f"usr_gate_{uuid.uuid4().hex[:8]}"
    doc_review = f"doc_rev_{uuid.uuid4().hex[:8]}"
    doc_approved = f"doc_app_{uuid.uuid4().hex[:8]}"

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Chief', 'chief')",
            (user_id, f"{user_id}@test.vn"),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, "Gate Test WS", ws_id, user_id),
        )
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'unapproved.xml', '/tmp/a.xml', 1024, 'text/xml', ?, 'gtgt', 'needs_review')",
            (doc_review, ws_id, uuid.uuid4().hex),
        )
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'approved.xml', '/tmp/b.xml', 1024, 'text/xml', ?, 'gtgt', 'approved')",
            (doc_approved, ws_id, uuid.uuid4().hex),
        )

    precheck = ExportService.validate_and_precheck(ws_id)
    assert precheck["total_candidates"] == 2
    assert precheck["approved_count"] == 1
    assert precheck["unapproved_count"] == 1
    assert any(w["document_id"] == doc_review and w["type"] == "UNAPPROVED" for w in precheck["warnings"])
