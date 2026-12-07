# -*- coding: utf-8 -*-
"""
Regression Tests for Reproducible Golden XML Eval, Export Hard-Block & Review Audit Trail.
"""
import os
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
import sys
import uuid
from pathlib import Path
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

import app  # noqa: F401, E402  -- ensures schema bootstrap
from scripts.eval_golden_xml import run_eval
from src.database import get_db_cursor
from src.services.export_service import ExportError, ExportService
from src.services.review_service import ReviewService


def test_golden_xml_eval_reproducible():
    report = run_eval()
    assert report["sample_count"] == 10
    assert report["sha256_integrity_rate"] == 1.0
    assert len(report["field_exact_match"]) == 6
    assert report["overall_field_exact_match"] == 1.0
    assert report["rule_verdict_accuracy"] == 1.0
    assert report["all_passed"] is True


def test_export_hard_blocks_unapproved_and_red_validation():
    ws_id = f"ws_gate_{uuid.uuid4().hex[:8]}"
    user_id = f"usr_gate_{uuid.uuid4().hex[:8]}"
    doc_review = f"doc_rev_{uuid.uuid4().hex[:8]}"
    doc_approved = f"doc_app_{uuid.uuid4().hex[:8]}"
    ext_red = f"ext_red_{uuid.uuid4().hex[:8]}"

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
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'chief')",
            (f"mem_{uuid.uuid4().hex[:8]}", ws_id, user_id),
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
        cur.execute(
            "INSERT INTO extractions (id, document_id, version, is_current, raw_json, total_amount) "
            "VALUES (?, ?, 1, 1, '{}', 8800000)",
            (ext_red, doc_approved),
        )
        cur.execute(
            "INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message) "
            "VALUES (?, ?, 'RULE_HARD_001', 'Math Check', 'Deterministic', 'FAIL', 'Lech cong thuc tong tien')",
            (f"val_{uuid.uuid4().hex[:8]}", ext_red),
        )

    precheck = ExportService.validate_and_precheck(ws_id)
    assert precheck["total_candidates"] == 2
    assert precheck["approved_count"] == 1
    assert precheck["unapproved_count"] == 1
    assert precheck["failed_validation_count"] == 1
    assert precheck["can_export"] is False
    assert any(w["document_id"] == doc_review and w["type"] == "UNAPPROVED" for w in precheck["warnings"])

    with pytest.raises(ExportError) as exc_info:
        ExportService.create_export_batch(
            workspace_id=ws_id,
            user_id=user_id,
            batch_type="misa_sme_2024",
            document_ids=[doc_review, doc_approved],
        )
    assert exc_info.value.code == "PRECHECK_FAILED"

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) as cnt FROM export_batches WHERE workspace_id = ?", (ws_id,))
        assert cur.fetchone()["cnt"] == 0


def test_review_approval_writes_audit_log():
    ws_id = f"ws_rev_{uuid.uuid4().hex[:8]}"
    user_id = f"usr_rev_{uuid.uuid4().hex[:8]}"
    doc_id = f"doc_rev_{uuid.uuid4().hex[:8]}"

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Chief', 'chief')",
            (user_id, f"{user_id}@test.vn"),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, "Audit Test WS", ws_id, user_id),
        )
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'inv.xml', '/tmp/inv.xml', 1024, 'text/xml', ?, 'gtgt', 'needs_review')",
            (doc_id, ws_id, uuid.uuid4().hex),
        )

    res = ReviewService.review_document(
        workspace_id=ws_id,
        document_id=doc_id,
        action="approve",
        comment="Da doi chieu hoa don goc",
        user_id=user_id,
        user_role="chief",
    )
    assert res["status"] == "approved"

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status FROM documents WHERE id = ?", (doc_id,))
        assert cur.fetchone()["status"] == "approved"

        cur.execute(
            "SELECT user_id, action, entity_id FROM audit_log WHERE workspace_id = ? AND entity_id = ?",
            (ws_id, doc_id),
        )
        audit_row = cur.fetchone()
        assert audit_row is not None
        assert audit_row["user_id"] == user_id
        assert audit_row["action"] == "REVIEW_APPROVE"
