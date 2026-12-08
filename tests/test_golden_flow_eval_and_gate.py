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


def test_approved_invoice_can_export_misa_then_vat_but_review_withdrawal_blocks(tmp_path, monkeypatch):
    import src.services.export_service as export_module
    monkeypatch.setattr(export_module, "EXPORT_DIR", tmp_path / "exports")
    ws_id, user_id, doc_id, ext_id = (f"{prefix}_{uuid.uuid4().hex[:10]}" for prefix in ("ws", "usr", "doc", "ext"))
    with get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Chief', 'chief')", (user_id, f"{user_id}@test.vn"))
        cur.execute("INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'Re-export test', ?, ?)", (ws_id, ws_id, user_id))
        cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'chief')", (f"mem_{uuid.uuid4().hex[:10]}", ws_id, user_id))
        cur.execute("INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) VALUES (?, ?, 'invoice.xml', '/tmp/invoice.xml', 100, 'text/xml', ?, 'gtgt', 'approved')", (doc_id, ws_id, uuid.uuid4().hex))
        cur.execute("INSERT INTO extractions (id, document_id, version, is_current, invoice_number, invoice_date, vendor_name, vendor_tax_id, net_amount, vat_rate, vat_amount, total_amount, raw_json) VALUES (?, ?, 1, 1, '0000101', '2026-11-10', 'Synthetic supplier', '0312345678', 3000000, '10%', 300000, 3300000, '{}')", (ext_id, doc_id))
        for desc, qty, price, amount, vat in (("Paper", 5.0, 400000.0, 2000000.0, 200000.0), ("Ink", 1.0, 1000000.0, 1000000.0, 100000.0)):
            cur.execute("INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, total_amount, vat_rate, vat_amount) VALUES (?, ?, ?, ?, 'box', ?, ?, ?, '10%', ?)", (f"item_{uuid.uuid4().hex[:10]}", ext_id, 1 if desc == "Paper" else 2, desc, qty, price, amount, vat))

    misa = ExportService.create_export_batch(ws_id, user_id, "misa_sme_2024", document_ids=[doc_id])
    precheck = ExportService.validate_and_precheck(ws_id, document_ids=[doc_id])
    assert precheck["can_export"] is True
    assert precheck["already_exported_count"] == 1
    vat = ExportService.create_export_batch(ws_id, user_id, "vat_report", document_ids=[doc_id])
    assert misa["batch_id"] != vat["batch_id"]
    assert misa["document_count"] == vat["document_count"] == 1

    import io
    from openpyxl import load_workbook
    from src.services.misa_exporter import MISAExporter
    invoices = ExportService._load_invoices_for_export(ws_id, [doc_id])
    workbook = load_workbook(io.BytesIO(MISAExporter().export_misa_sme_2024(invoices)), data_only=True)
    sheet = workbook.active
    assert sheet.max_column == 13
    assert [sheet.cell(row, 8).value for row in (2, 3)] == [5, 1]
    assert [sheet.cell(row, 10).value for row in (2, 3)] == [2000000, 1000000]
    assert [sheet.cell(row, 12).value for row in (2, 3)] == [200000, 100000]
    assert sheet.cell(4, 10).value == 3000000
    assert sheet.cell(4, 12).value == 300000

    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET status = 'needs_review' WHERE id = ? AND workspace_id = ?", (doc_id, ws_id))
    with pytest.raises(ExportError) as exc_info:
        ExportService.create_export_batch(ws_id, user_id, "vat_report", document_ids=[doc_id], force=True)
    assert exc_info.value.code == "PRECHECK_FAILED"
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM export_batches WHERE workspace_id = ?", (ws_id,))
        assert cur.fetchone()["cnt"] == 2


def test_export_preserves_typed_decimal_and_fractional_amounts():
    from decimal import Decimal
    from src.pipeline.orchestrator import _safe_cast_to_numeric
    from src.services.misa_exporter import MISAExporter
    from src.services.vat_report_exporter import VATReportExporter
    assert _safe_cast_to_numeric(Decimal("5.000")) == 5
    invoice = {
        "invoice_date": "2026-11-10", "net_amount": Decimal("3000000.000"),
        "vat_amount": Decimal("300000.000"), "total_amount": Decimal("3300000.000"),
        "line_items": [{"quantity": Decimal("1.500"), "unit_price": 400000.0,
                        "total_amount": Decimal("600000.000"), "vat_rate": "10%", "vat_amount": 60000.0}],
    }
    line = MISAExporter()._extract_line_items(invoice)[0]
    assert line["quantity"] == 1.5
    assert line["unit_price"] == 400000
    assert line["total_before_tax"] == 600000
    assert line["vat_rate"] == 10
    assert line["vat_amount"] == 60000
    fields = VATReportExporter()._extract_invoice_fields(invoice)
    assert (fields["subtotal"], fields["vat_amt"], fields["total_amt"]) == (3000000, 300000, 3300000)
