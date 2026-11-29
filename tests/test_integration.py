# -*- coding: utf-8 -*-
"""
Integration Test Suite for VN-Invoice-Extractor.
Tests End-to-End Workflow:
Workspace Creation -> Upload -> Ingestion -> Inspector Review -> Optimistic Locking (409) -> Approval -> Export -> Dashboard
"""
import io
import os
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
import sys
import uuid
import pytest
from pathlib import Path

# Ensure paths
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app
from src.database import get_db_cursor

@pytest.fixture
def client():
    app.config["TESTING"] = True
    from app import ModelManager
    mm = ModelManager.get()
    if mm.ocr_runner is None:
        mm._ensure_ocr()
    with app.test_client() as c:
        yield c

class TestEndToEndFlow:
    def test_complete_invoice_lifecycle(self, client):
        # 1. Create Workspace
        ws_name = f"Test Audit Q4 {uuid.uuid4().hex[:6]}"
        res = client.post("/api/v1/workspaces", json={
            "name": ws_name,
            "description": "Integration Test Workspace"
        })
        assert res.status_code == 201
        data = res.get_json()["data"]
        ws_id = data["id"]
        assert ws_id.startswith("ws_")

        # 2. Upload Document (Real valid 1-page PDF)
        try:
            import fitz
            doc = fitz.open()
            page = doc.new_page(width=595, height=842)
            page.insert_text((50, 72), "HÓA ĐƠN GIÁ TRỊ GIA TĂNG\nSố: 0001234", fontsize=14)
            pdf_bytes = doc.tobytes()
            doc.close()
        except Exception:
            pdf_bytes = (
                b"%PDF-1.4\n"
                b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
                b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
                b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] >> endobj\n"
                b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
                b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF"
            )
        data = {
            "files": (io.BytesIO(pdf_bytes), "invoice_sample_01.pdf")
        }
        upload_res = client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            data=data,
            content_type="multipart/form-data"
        )
        assert upload_res.status_code == 201
        up_json = upload_res.get_json()
        assert up_json["success"] is True
        assert up_json["data"]["uploaded_count"] == 1
        doc_info = up_json["data"]["documents"][0]
        doc_id = doc_info["id"]

        # 3. List Documents
        list_res = client.get(f"/api/v1/workspaces/{ws_id}/documents")
        assert list_res.status_code == 200
        docs_list = list_res.get_json()["data"]["items"]
        assert any(d["id"] == doc_id for d in docs_list)

        # 4. Create dummy extraction and line item in DB to test Inspector & Review
        ext_id = f"ext_{uuid.uuid4().hex[:10]}"
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO extractions (
                    id, document_id, version, is_current, engine, invoice_type,
                    invoice_number, invoice_series, invoice_date, vendor_name, vendor_tax_id,
                    buyer_name, buyer_tax_id, net_amount, vat_rate, vat_amount, total_amount, confidence_score
                ) VALUES (?, ?, 1, 1, 'layoutlmv3', 'HOA_DON_GTGT', '0001234', '1C24T', '2024-10-15',
                          'Công ty TNHH Dịch vụ Tin học', '0101234567', 'Công ty Cổ phần ABC', '0309999999',
                          10000000, '10%', 1000000, 11000000, 0.98)
            """, (ext_id, doc_id))
            cur.execute("""
                INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, total_amount)
                VALUES (?, ?, 1, 'Bảo trì hệ thống máy chủ', 'Gói', 1, 10000000, 10000000)
            """, (f"li_{uuid.uuid4().hex[:8]}", ext_id))
            cur.execute("""
                INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message)
                VALUES (?, ?, 'RULE_MATH_001', 'Math Check', 'Deterministic', 'PASS', 'Toán học hợp lệ')
            """, (f"val_{uuid.uuid4().hex[:8]}", ext_id))
            cur.execute("DELETE FROM jobs WHERE document_id = ?", (doc_id,))
            cur.execute("UPDATE documents SET status = 'extracted' WHERE id = ?", (doc_id,))

        # 5. Inspector Review: Edit extraction with Optimistic Locking
        patch_payload = {
            "version": 1,
            "field": "vendor_name",
            "value": "Công ty TNHH Dịch vụ Tin học Sài Gòn",
            "correction_type": "header"
        }
        edit_res = client.patch(
            f"/api/v1/workspaces/{ws_id}/documents/{doc_id}/extraction/field",
            json=patch_payload
        )
        assert edit_res.status_code == 200
        new_ext_data = edit_res.get_json()["data"]
        assert new_ext_data["new_version"] == 2

        # 6. Verify Optimistic Locking: Attempting update with stale version 1 MUST return 409 Conflict
        stale_res = client.patch(
            f"/api/v1/workspaces/{ws_id}/documents/{doc_id}/extraction/field",
            json=patch_payload  # still has version=1
        )
        assert stale_res.status_code == 409

        # 7. Approve Document (RBAC chief role by default usr_admin_default)
        approve_res = client.post(
            f"/api/v1/workspaces/{ws_id}/documents/{doc_id}/review",
            json={"action": "approve", "comment": "Đã kiểm tra chứng từ hợp lệ"}
        )
        assert approve_res.status_code == 200
        assert approve_res.get_json()["data"]["status"] == "approved"

        # 8. Reconciliation View
        rec_res = client.get(f"/api/v1/workspaces/{ws_id}/reconcile")
        assert rec_res.status_code == 200
        assert rec_res.get_json()["success"] is True

        # 9. Create MISA Export Batch
        export_res = client.post(
            f"/api/v1/workspaces/{ws_id}/exports",
            json={
                "batch_type": "misa_sme_2024",
                "document_ids": [doc_id],
                "force": True
            }
        )
        assert export_res.status_code == 201, f"Export failed with {export_res.status_code}: {export_res.get_json()}"
        batch_id = export_res.get_json()["data"]["batch_id"]

        # 10. Download Export File
        download_res = client.get(f"/api/v1/workspaces/{ws_id}/exports/{batch_id}/download")
        assert download_res.status_code == 200
        assert len(download_res.data) > 0

        # 11. Dashboard Verification
        dash_html = client.get(f"/workspaces/{ws_id}/dashboard")
        assert dash_html.status_code == 200

        metrics_res = client.get(f"/api/v1/workspaces/{ws_id}/dashboard/metrics")
        assert metrics_res.status_code == 200
        m_json = metrics_res.get_json()["data"]
        assert m_json["overview"]["total_documents"] >= 1
        assert m_json["overview"]["approved_count"] >= 1
