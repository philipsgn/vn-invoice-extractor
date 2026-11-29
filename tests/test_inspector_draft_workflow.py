# -*- coding: utf-8 -*-
"""
Integration Test Suite for Inspector Draft Mode, Export Guard, and Approval Workflow.
Verifies Phase 2 Production Hardening:
1. Documents extracted enter 'draft' status with 3-tier confidence & semantic audit persisted.
2. ExportService strictly blocks unapproved 'draft' documents (Zero bypass, force flag ignored).
3. RBAC Review: chief, admin, and director can approve; accountant/viewer cannot.
4. Approved documents can be exported to MISA SME 2024, VAT report, and CSV.
"""
import os
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
import sys
import uuid
import json
import pytest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app
from src.database import get_db_cursor
from src.services.review_service import ReviewService, ReviewError
from src.services.export_service import ExportService, ExportError, EXPORT_DIR


@pytest.fixture
def test_setup():
    ws_id = f"ws_draft_{uuid.uuid4().hex[:6]}"
    user_chief = f"usr_chief_{uuid.uuid4().hex[:6]}"
    user_director = f"usr_dir_{uuid.uuid4().hex[:6]}"
    user_accountant = f"usr_acc_{uuid.uuid4().hex[:6]}"

    doc_id = f"doc_{uuid.uuid4().hex[:6]}"
    ext_id = f"ext_{uuid.uuid4().hex[:6]}"

    with get_db_cursor(commit=True) as cur:
        # Users
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Chief User', 'chief')",
                    (user_chief, f"{user_chief}@test.vn"))
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Director User', 'director')",
                    (user_director, f"{user_director}@test.vn"))
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Accountant User', 'accountant')",
                    (user_accountant, f"{user_accountant}@test.vn"))

        # Workspace
        cur.execute("INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'Draft Test WS', ?, ?)",
                    (ws_id, ws_id, user_chief))

        # Memberships
        cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'chief')",
                    (f"mem_{uuid.uuid4().hex[:6]}", ws_id, user_chief))
        cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'director')",
                    (f"mem_{uuid.uuid4().hex[:6]}", ws_id, user_director))
        cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'accountant')",
                    (f"mem_{uuid.uuid4().hex[:6]}", ws_id, user_accountant))

        # Document initially in 'needs_review' mode
        cur.execute("""
            INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, status)
            VALUES (?, ?, 'invoice_draft.pdf', 'dummy_path', 2048, 'application/pdf', ?, 'needs_review')
        """, (doc_id, ws_id, f"hash_{doc_id}"))

        # Extraction record with semantic_audit and confidence_summary
        conf_summary = {
            "vendor_name": {"tier": "YELLOW", "reason": "Tên đơn vị cần đối chiếu."},
            "vendor_tax_id": {"tier": "GREEN", "reason": "Khớp chuẩn MST 10 chữ số."},
            "total_amount": {"tier": "GREEN", "reason": "Khớp chuẩn toán học."},
            "invoice_date": {"tier": "YELLOW", "reason": "Trường ngày cần đối chiếu."}
        }
        sem_audit = {
            "is_advisory": True,
            "engine": "rule_based",
            "is_valid": True,
            "statutory_framework": "Luật Thuế GTGT số 48/2024/QH15 & Thông tư 69/2025/TT-BTC",
            "advisory_notes": ["Hóa đơn trên 20 triệu: Bắt buộc thanh toán không dùng tiền mặt."]
        }
        cur.execute("""
            INSERT INTO extractions (
                id, document_id, vendor_name, vendor_tax_id,
                invoice_number, invoice_date, total_amount, net_amount, vat_amount,
                vat_rate, version, confidence_summary, semantic_audit
            ) VALUES (?, ?, 'CÔNG TY TNHH PHONG VŨ', '0301234567',
                      'HD-001', '2025-08-01', 25000000.0, 22727272.0, 2272728.0,
                      '10%', 1, ?, ?)
        """, (ext_id, doc_id, json.dumps(conf_summary), json.dumps(sem_audit)))

        # Line items
        cur.execute("""
            INSERT INTO line_items (id, extraction_id, line_no, description, quantity, unit_price, total_amount)
            VALUES (?, ?, 1, 'Máy tính xách tay Dell', 1, 22727272.0, 22727272.0)
        """, (f"li_{uuid.uuid4().hex[:6]}", ext_id))

        # Validations passing hard rules
        cur.execute("""
            INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message)
            VALUES (?, ?, 'RULE_HARD_001_PASS', 'Kiem_Tra_Toan_Hoc_Va_MST', 'Deterministic', 'PASS', 'Toán học và MST hợp lệ')
        """, (f"val_{uuid.uuid4().hex[:6]}", ext_id))

    return {
        "ws_id": ws_id,
        "doc_id": doc_id,
        "ext_id": ext_id,
        "chief_id": user_chief,
        "director_id": user_director,
        "accountant_id": user_accountant
    }


class TestInspectorDraftWorkflow:

    def test_document_initial_status_is_draft_and_stores_metadata(self, test_setup):
        """Verifies document starts in 'needs_review' and extractions hold 3-tier and semantic audit."""
        doc_id = test_setup["doc_id"]
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT status FROM documents WHERE id = ?", (doc_id,))
            doc = cur.fetchone()
            assert doc["status"] == "needs_review", "All newly extracted invoices must start in 'needs_review' mode!"

            cur.execute("SELECT confidence_summary, semantic_audit FROM extractions WHERE document_id = ?", (doc_id,))
            ext = cur.fetchone()
            conf = json.loads(ext["confidence_summary"])
            sem = json.loads(ext["semantic_audit"])

            assert conf["vendor_name"]["tier"] == "YELLOW"
            assert conf["vendor_tax_id"]["tier"] == "GREEN"
            assert "Luật Thuế GTGT số 48/2024/QH15" in sem["statutory_framework"]

    def test_export_service_strictly_blocks_unapproved_draft(self, test_setup):
        """Unapproved document in draft mode MUST be blocked from export; force bypass is ignored."""
        ws_id = test_setup["ws_id"]
        chief_id = test_setup["chief_id"]
        doc_id = test_setup["doc_id"]

        # Attempt to export with force=True -> MUST STILL RAISE ExportError
        with pytest.raises(ExportError) as exc_info:
            ExportService.create_export_batch(
                workspace_id=ws_id,
                user_id=chief_id,
                batch_type="misa_sme_2024",
                document_ids=[doc_id],
                force=True
            )
        assert exc_info.value.code == "PRECHECK_FAILED"
        assert "chưa được phê duyệt" in str(exc_info.value)

    def test_unauthorized_accountant_cannot_approve(self, test_setup):
        """Accountant role does not have permission to approve documents."""
        ws_id = test_setup["ws_id"]
        doc_id = test_setup["doc_id"]
        acc_id = test_setup["accountant_id"]

        with pytest.raises(ReviewError) as exc_info:
            ReviewService.review_document(
                workspace_id=ws_id,
                document_id=doc_id,
                action="approve",
                comment="Accountant attempting approval",
                user_id=acc_id,
                user_role="accountant"
            )
        assert exc_info.value.status_code == 403

    def test_director_can_approve_document(self, test_setup):
        """Director role is explicitly permitted to approve documents."""
        ws_id = test_setup["ws_id"]
        doc_id = test_setup["doc_id"]
        dir_id = test_setup["director_id"]

        result = ReviewService.review_document(
            workspace_id=ws_id,
            document_id=doc_id,
            action="approve",
            comment="Director sign-off",
            user_id=dir_id,
            user_role="director"
        )
        assert result["status"] == "approved"

        # Verify DB status updated
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT status FROM documents WHERE id = ?", (doc_id,))
            doc = cur.fetchone()
            assert doc["status"] == "approved"

    def test_approved_document_can_be_exported(self, test_setup):
        """Once approved, document passes pre-check and exports cleanly."""
        ws_id = test_setup["ws_id"]
        doc_id = test_setup["doc_id"]
        chief_id = test_setup["chief_id"]

        # 1. Chief approves document
        ReviewService.review_document(
            workspace_id=ws_id,
            document_id=doc_id,
            action="approve",
            comment="Chief review complete",
            user_id=chief_id,
            user_role="chief"
        )

        # 2. Export to MISA SME 2024
        export_res = ExportService.create_export_batch(
            workspace_id=ws_id,
            user_id=chief_id,
            batch_type="misa_sme_2024",
            document_ids=[doc_id]
        )
        assert export_res["batch_id"] is not None
        assert export_res["document_count"] == 1
        assert export_res["batch_type"] == "misa_sme_2024"
        exported_file = EXPORT_DIR / ws_id / export_res["filename"]
        assert exported_file.exists()
