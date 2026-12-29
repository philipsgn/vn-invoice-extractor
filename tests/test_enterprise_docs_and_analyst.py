# -*- coding: utf-8 -*-
"""Tests for VNExtract Multi-Document Extraction, XML GDT Parsing,
2-Level Data Analyst Narratives, Tenant-Isolated Master-Detail KPIs,
and Opt-in Cloud AI Workspace Settings.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "inference" / "web_app") not in sys.path:
    sys.path.insert(0, str(ROOT / "inference" / "web_app"))

from src.services.storage import StorageService, StorageError
from src.pipeline.classifier import DocumentClassifier
from src.pipeline.orchestrator import PipelineOrchestrator
from src.extractors.enterprise_doc_extractor import EnterpriseDocExtractor
from src.rag.financial_analyst import (
    generate_financial_audit_report,
    generate_workspace_narrative,
)
from src.services.document_service import DocumentService
from src.services.workspace_service import WorkspaceService


SAMPLE_TT78_XML = """<?xml version="1.0" encoding="UTF-8"?>
<HDon>
  <DLHDon>
    <TTChung>
      <PBan>2.0.1</PBan>
      <THDon>Hóa đơn giá trị gia tăng</THDon>
      <KHMSHDon>1</KHMSHDon>
      <KHHDon>C25TAA</KHHDon>
      <SHDon>00012345</SHDon>
      <NLap>2025-08-15</NLap>
      <DVTTe>VND</DVTTe>
    </TTChung>
    <NDHDon>
      <NBan>
        <Ten>CÔNG TY TNHH GIẢI PHÁP CÔNG NGHỆ SAO MAI</Ten>
        <MST>0312345678</MST>
        <DChi>120 Nguyễn Thị Minh Khai, Q.3, TP.HCM</DChi>
      </NBan>
      <NMua>
        <Ten>CÔNG TY CỔ PHẦN THƯƠNG MẠI AN PHÁT</Ten>
        <MST>0109876543</MST>
        <DChi>55 Trần Duy Hưng, Cầu Giấy, Hà Nội</DChi>
      </NMua>
      <DSHHDVu>
        <HHDVu>
          <STT>1</STT>
          <THHDVu>Gói bản quyền phần mềm kế toán doanh nghiệp</THHDVu>
          <DVTinh>Gói</DVTinh>
          <SLuong>1</SLuong>
          <DGia>25000000</DGia>
          <ThTien>25000000</ThTien>
          <TSuat>10%</TSuat>
        </HHDVu>
      </DSHHDVu>
      <TToan>
        <TgTCThue>25000000</TgTCThue>
        <TgTThue>2500000</TgTThue>
        <TgTTTBSo>27500000</TgTTTBSo>
      </TToan>
    </NDHDon>
  </DLHDon>
</HDon>
""".encode("utf-8")


def test_xml_storage_validation_blocks_xxe_and_accepts_tt78():
    ext = StorageService.validate_file("hddt_tt78.xml", SAMPLE_TT78_XML)
    assert ext == "xml"
    doc_type, pages = DocumentClassifier.classify("hddt_tt78.xml", SAMPLE_TT78_XML)
    assert doc_type == "invoice_xml_hddt"
    assert pages == 1

    xxe_payload = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><HDon>&xxe;</HDon>'
    try:
        StorageService.validate_file("evil.xml", xxe_payload)
        assert False, "Expected StorageError for XXE payload"
    except StorageError:
        pass


def test_enterprise_doc_extractor_covers_all_four_categories():
    extractor = EnterpriseDocExtractor()

    contract_text = (
        "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\n"
        "HỢP ĐỒNG KINH TẾ\n"
        "Số hợp đồng: HĐ-2025/09/NV\n"
        "Ngày 18/09/2025\n"
        "BÊN A: CÔNG TY CỔ PHẦN VẬN TẢI ĐÔNG DƯƠNG\n"
        "Mã số thuế: 0309988776\n"
        "BÊN B: CÔNG TY TNHH HẠ TẦNG SỐ MIỀN NAM\n"
        "MST: 0311223344\n"
        "1. Triển khai hệ thống lưu trữ chứng từ 1 năm - Thành tiền: 40.000.000 VNĐ\n"
        "Thuế GTGT 10%: 4.000.000 VNĐ\n"
        "Tổng giá trị hợp đồng: 44.000.000 VNĐ\n"
    )
    cat_c = EnterpriseDocExtractor.detect_category(contract_text, "hop_dong_01.pdf")
    assert cat_c == "contract_quote"
    res_c = extractor.extract(contract_text, filename="hop_dong_01.pdf", category=cat_c)
    assert res_c["raw_json"]["doc_category"] == "contract_quote"
    assert res_c["invoice_type"] == "HOP_DONG_BAO_GIA"
    assert res_c["total_amount"] == 44000000.0

    bank_text = (
        "ỦY NHIỆM CHI / LỆNH CHUYỂN TIỀN\n"
        "Số chứng từ: UNC-99812\n"
        "Ngày 20/09/2025\n"
        "Ngân hàng Vietcombank - CN TP.HCM\n"
        "Đơn vị trả tiền: CÔNG TY CP AN PHÁT\n"
        "Đơn vị thụ hưởng: CÔNG TY TNHH SAO MAI\n"
        "Số tiền: 27.500.000 VNĐ\n"
        "Nội dung thanh toán: Thanh toán tiền hóa đơn số 00012345\n"
    )
    cat_b = EnterpriseDocExtractor.detect_category(bank_text, "unc_vcb.pdf")
    assert cat_b == "bank_voucher"
    res_b = extractor.extract(bank_text, filename="unc_vcb.pdf", category=cat_b)
    assert res_b["invoice_type"] == "UY_NHIEM_CHI"
    assert res_b["total_amount"] == 27500000.0

    wh_text = (
        "PHIẾU NHẬP KHO\n"
        "Số: PNK-0045\n"
        "Ngày 22/09/2025\n"
        "Đơn vị: Kho nguyên vật liệu chính\n"
        "Tổng cộng: 12.600.000 VNĐ\n"
    )
    cat_w = EnterpriseDocExtractor.detect_category(wh_text, "phieu_nhap_kho.png")
    assert cat_w == "warehouse_cash_voucher"
    res_w = extractor.extract(wh_text, filename="phieu_nhap_kho.png", category=cat_w)
    assert res_w["invoice_type"] == "PHIEU_KHO"
    assert res_w["total_amount"] == 12600000.0

    tax_text = (
        "CHỨNG TỪ KHẤU TRỪ THUẾ THU NHẬP CÁ NHÂN\n"
        "Kỳ tính thuế: 09/2025\n"
        "Tên tổ chức trả thu nhập: CÔNG TY TNHH MINH ĐỨC\n"
        "MST: 0104455667\n"
        "Tổng thu nhập chịu thuế: 35.000.000 VNĐ\n"
        "Số thuế TNCN đã khấu trừ: 2.150.000 VNĐ\n"
    )
    cat_t = EnterpriseDocExtractor.detect_category(tax_text, "tncn_thang9.pdf")
    assert cat_t == "tax_payroll"
    res_t = extractor.extract(tax_text, filename="tncn_thang9.pdf", category=cat_t)
    assert res_t["invoice_type"] == "THUE_TNCN_LUONG"
    assert res_t["total_amount"] == 35000000.0


def test_data_analyst_2level_narratives_plain_vietnamese():
    doc_report = generate_financial_audit_report({
        "invoice_type": "HOA_DON_XML",
        "invoice_number": "00012345",
        "invoice_date": "2025-08-15",
        "vendor_name": "CÔNG TY TNHH SAO MAI",
        "vendor_tax_id": "0312345678",
        "buyer_name": "CÔNG TY CP AN PHÁT",
        "net_amount": 25000000,
        "vat_amount": 2500000,
        "total_amount": 27500000,
        "line_items": [{"description": "Bản quyền phần mềm kế toán", "total_amount": 25000000}],
    })
    summary = doc_report["executive_summary"]
    assert "CÔNG TY TNHH SAO MAI" in summary
    assert "27.500.000" in summary
    assert "Luật Thuế GTGT 48/2024/QH15" in summary
    # Zero technical ML jargon allowed in user-facing analyst prose
    for forbidden in ("OCR", "LayoutLMv3", "JSON", "confidence"):
        assert forbidden.lower() not in summary.lower()

    ws_narrative = generate_workspace_narrative([
        {"status": "approved", "total_amount": 27500000, "vat_amount": 2500000, "invoice_type": "HOA_DON_XML"},
        {"status": "needs_review", "total_amount": 15000000, "vat_amount": 0, "invoice_type": "HOP_DONG_BAO_GIA"},
    ])
    assert "2 chứng từ" in ws_narrative
    assert "42.500.000" in ws_narrative
    assert "1 chờ soát xét" in ws_narrative
    knowledge_narrative = generate_workspace_narrative([
        {"doc_type": "docx_knowledge", "invoice_type": "TAI_LIEU_NOI_BO", "status": "extracted", "total_amount": 0}
    ])
    assert "tài liệu tri thức nội bộ" in knowledge_narrative
    assert "0 đ" not in knowledge_narrative


def test_xml_orchestrator_and_master_detail_api_with_tenant_isolation():
    import uuid
    import app as web_app
    from src.database import get_db_cursor
    app_client = web_app.app.test_client()

    user_id = f"usr_vne_{uuid.uuid4().hex[:8]}"
    outsider_id = f"usr_out_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
            (user_id, f"{user_id}@vnextract.local", "Kế toán trưởng", "chief"),
        )
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
            (outsider_id, f"{outsider_id}@vnextract.local", "Outsider", "accountant"),
        )

    ws = WorkspaceService.create_workspace("Công ty Test VNExtract", user_id)
    ws_id = ws["id"]

    doc_row, _ = DocumentService.create_or_reference_document(
        workspace_id=ws_id,
        filename="hoa_don_dien_tu_00012345.xml",
        file_bytes=SAMPLE_TT78_XML,
        doc_type="invoice_xml_hddt",
    )

    # Run PipelineOrchestrator directly without racing the background job worker thread
    PipelineOrchestrator.run_pipeline_for_job("job_sync_xml_test", doc_row["id"], workspace_id=ws_id)

    headers = {"X-User-Id": user_id}
    resp = app_client.get(f"/api/v1/workspaces/{ws_id}/documents", headers=headers)
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["success"] is True
    data = payload["data"]
    assert "kpis" in data
    assert data["kpis"]["pending_count"] >= 1
    assert data["workspace_narrative"]
    xml_item = next((it for it in data["items"] if it["id"] == doc_row["id"]), None)
    assert xml_item is not None
    assert xml_item["invoice_number"] == "00012345"
    assert xml_item["total_amount"] == 27500000.0
    assert "SAO MAI" in (xml_item.get("analyst_summary") or "")
    assert "AN PHÁT" in (xml_item.get("buyer_name") or "")

    # Verify per-workspace Cloud AI opt-in setting defaults to False
    s_resp = app_client.get(f"/api/v1/workspaces/{ws_id}/settings", headers=headers)
    assert s_resp.status_code == 200
    assert s_resp.get_json()["data"]["enable_cloud_ai"] is False

    # Verify explorer renders VNExtract full-width single-table & slide-over preview cleanly
    page_resp = app_client.get(f"/workspaces/{ws_id}/explorer", headers=headers)
    assert page_resp.status_code == 200
    html = page_resp.get_data(as_text=True)
    assert "VNExtract" in html
    assert "preview-slideover" in html
    assert "Preview &amp; Thao tác" in html
    assert "workspace-analyst-banner" not in html

    # Verify tenant isolation
    ws2 = WorkspaceService.create_workspace("Công ty Biệt lập", outsider_id)
    res_ws2 = DocumentService.list_documents(ws2["id"])
    assert res_ws2["kpis"]["total_count"] == 0
    assert all(it["id"] != doc_row["id"] for it in res_ws2["items"])

    cross_resp = app_client.get(f"/api/v1/workspaces/{ws2['id']}/documents", headers=headers)
    assert cross_resp.status_code == 403


def test_nonfinancial_docx_stays_knowledge_text_through_pipeline_and_rag():
    import io
    import json
    from docx import Document
    from src.database import get_db_cursor

    user_id = f"usr_knowledge_{__import__('uuid').uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, 'admin')",
            (user_id, f"{user_id}@vnextract.local", "Người quản trị"),
        )
    ws = WorkspaceService.create_workspace("Workspace tri thức", user_id)

    word_doc = Document()
    word_doc.add_paragraph("Báo cáo tổng kết công tác quý ba của phòng vận hành.")
    word_doc.add_paragraph("Nhóm đã hoàn thành chuẩn hóa quy trình tiếp nhận và lưu trữ hồ sơ.")
    table = word_doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Hạng mục"
    table.cell(0, 1).text = "Kết quả"
    table.cell(1, 0).text = "Lưu trữ hồ sơ"
    table.cell(1, 1).text = "Đã hoàn thành"
    payload = io.BytesIO()
    word_doc.save(payload)

    doc, _ = DocumentService.create_or_reference_document(
        workspace_id=ws["id"],
        filename="bao_cao_cong_tac_quy.docx",
        file_bytes=payload.getvalue(),
        doc_type="docx_knowledge",
    )
    PipelineOrchestrator.run_pipeline_for_job("job_knowledge_regression", doc["id"], workspace_id=ws["id"])

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status FROM documents WHERE id = ?", (doc["id"],))
        assert cur.fetchone()["status"] == "extracted"
        cur.execute("SELECT invoice_type, vat_rate, raw_json, semantic_audit, confidence_summary FROM extractions WHERE document_id = ? AND is_current = 1", (doc["id"],))
        extraction = dict(cur.fetchone())
        cur.execute("SELECT COUNT(*) FROM validations WHERE extraction_id = (SELECT id FROM extractions WHERE document_id = ? AND is_current = 1)", (doc["id"],))
        validation_count = cur.fetchone()[0]
        cur.execute("SELECT chunk_type, content FROM rag_chunks WHERE document_id = ?", (doc["id"],))
        chunks = [dict(row) for row in cur.fetchall()]

    assert extraction["invoice_type"] == "TAI_LIEU_NOI_BO"
    raw = json.loads(extraction["raw_json"])
    audit = json.loads(extraction["semantic_audit"])
    confidence = json.loads(extraction["confidence_summary"])
    assert raw["paragraphs_count"] == 2
    assert extraction["vat_rate"] is None
    assert validation_count == 0
    assert confidence["overall_tier"] == "NOT_APPLICABLE"
    assert confidence["red_fields"] == []
    assert "Báo cáo tổng kết công tác quý ba" in raw["full_text"]
    assert "Tài liệu tri thức" in audit["analyst_summary"]
    assert "Hóa đơn GTGT" not in audit["analyst_summary"]
    assert "0 VNĐ" not in audit["analyst_summary"]
    assert "VAT 10%" not in audit["analyst_summary"]
    assert chunks and all(chunk["chunk_type"] == "text_passage" for chunk in chunks)
    chunk_content = " ".join(chunk["content"] for chunk in chunks)
    assert "Báo cáo tổng kết công tác quý ba" in chunk_content
    assert "Lưu trữ hồ sơ" in chunk_content
    assert "VAT 10%" not in chunk_content
    listing = DocumentService.list_documents(ws["id"])
    assert listing["kpis"]["pending_count"] == 0
    listed_doc = next(item for item in listing["items"] if item["id"] == doc["id"])
    assert listed_doc["knowledge_paragraph_count"] == 2
    assert listed_doc["knowledge_table_count"] == 1
    assert "Lưu trữ hồ sơ" in listed_doc["knowledge_preview"]


def test_queue_completion_does_not_regress_invoice_needs_review(monkeypatch):
    import uuid
    import src.jobs.queue as queue_module
    from src.database import get_db_cursor

    user_id = f"usr_queue_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, 'admin')",
            (user_id, f"{user_id}@vnextract.local", "Người quản trị"),
        )
    ws = WorkspaceService.create_workspace("Workspace queue", user_id)
    doc, _ = DocumentService.create_or_reference_document(
        workspace_id=ws["id"], filename="invoice.xml", file_bytes=SAMPLE_TT78_XML,
        doc_type="invoice_xml_hddt",
    )
    job_id = f"job_{uuid.uuid4().hex[:10]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO jobs (id, workspace_id, document_id, status) VALUES (?, ?, ?, 'pending')",
            (job_id, ws["id"], doc["id"]),
        )

    def orchestrator_marks_review(_job_id, document_id, _progress_cb):
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE documents SET status = 'needs_review' WHERE id = ?", (document_id,))

    monkeypatch.setattr("src.pipeline.orchestrator.PipelineOrchestrator.run_pipeline_for_job", orchestrator_marks_review)
    monkeypatch.setattr(queue_module.time, "sleep", lambda *_args: None)
    queue = queue_module.PersistentJobQueue.__new__(queue_module.PersistentJobQueue)

    class StopAfterOneJob:
        calls = 0

        def is_set(self):
            self.calls += 1
            return self.calls > 1

    queue.stop_event = StopAfterOneJob()
    queued_job = {"id": job_id, "document_id": doc["id"], "attempts": 0, "max_attempts": 2}
    pending = iter([queued_job, None])
    queue._fetch_next_pending_job = lambda: next(pending, None)
    queue._worker_loop()

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status FROM documents WHERE id = ?", (doc["id"],))
        assert cur.fetchone()["status"] == "needs_review"
        cur.execute("SELECT status FROM jobs WHERE id = ?", (job_id,))
        assert cur.fetchone()["status"] == "done"


def test_financial_report_extractor_and_analyst_no_vat_alert():
    bctc_text = (
        "CÔNG TY CỔ PHẦN CÔNG NGHỆ VNEXTRACT\n"
        "Đơn vị báo cáo: CÔNG TY CỔ PHẦN CÔNG NGHỆ VNEXTRACT\n"
        "Mã số thuế: 0316677889\n"
        "MẪU SỐ B01-DN\n"
        "BẢNG CÂN ĐỐI KẾ TOÁN\n"
        "Năm tài chính: 2025\n"
        "TỔNG CỘNG TÀI SẢN: 12.500.000.000 VNĐ\n"
        "Doanh thu thuần: 8.200.000.000 VNĐ\n"
        "Lợi nhuận sau thuế: 1.450.000.000 VNĐ\n"
    )
    cat = EnterpriseDocExtractor.detect_category(bctc_text, "bctc_2025.pdf")
    assert cat == "financial_report"
    extracted = EnterpriseDocExtractor().extract(bctc_text, filename="bctc_2025.pdf", category=cat)
    assert extracted["invoice_type"] == "BAO_CAO_TAI_CHINH"
    assert extracted["total_amount"] == 12500000000.0
    assert extracted["raw_json"]["revenue"] == 8200000000.0
    assert extracted["raw_json"]["net_profit"] == 1450000000.0

    report = generate_financial_audit_report(extracted)
    assert report["audit_flags"] == []
    assert "Bảng cân đối kế toán (B01-DN)" in report["executive_summary"]
    assert "Không thuộc phạm vi kiểm toán thuế GTGT" in report["executive_summary"]


def test_document_category_tag_override_api_and_tenant_isolation():
    import uuid
    import app as web_app
    from src.database import get_db_cursor

    client = web_app.app.test_client()
    u1 = f"usr_tag1_{uuid.uuid4().hex[:8]}"
    u2 = f"usr_tag2_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Tag User 1', 'accountant')", (u1, f"{u1}@vnextract.local"))
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Tag User 2', 'accountant')", (u2, f"{u2}@vnextract.local"))

    ws1 = WorkspaceService.create_workspace("WS Tag 1", u1)
    ws2 = WorkspaceService.create_workspace("WS Tag 2", u2)
    doc, _ = DocumentService.create_or_reference_document(
        workspace_id=ws1["id"],
        filename="bctc_test.xml",
        file_bytes=SAMPLE_TT78_XML,
        doc_type="invoice_xml_hddt",
    )
    PipelineOrchestrator.run_pipeline_for_job("job_tag_sync", doc["id"], workspace_id=ws1["id"])

    resp = client.patch(
        f"/api/v1/workspaces/{ws1['id']}/documents/{doc['id']}/category",
        headers={"X-User-Id": u1},
        json={"category": "financial_report"},
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert body["data"]["doc_category"] == "financial_report"
    assert body["data"]["invoice_type"] == "BAO_CAO_TAI_CHINH"

    # Cross-workspace override must be rejected with 403
    forbidden = client.patch(
        f"/api/v1/workspaces/{ws1['id']}/documents/{doc['id']}/category",
        headers={"X-User-Id": u2},
        json={"category": "contract_quote"},
    )
    assert forbidden.status_code == 403


def test_new_workspace_has_no_empty_default_category_folders():
    import uuid
    from src.database import get_db_cursor
    from src.services.folder_service import FolderService

    uid = f"usr_nodflt_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'No Default User', 'admin')", (uid, f"{uid}@vnextract.local"))

    ws = WorkspaceService.create_workspace("WS Clean Drive", uid)
    folders = FolderService.list_folders(ws["id"])
    assert folders == []


def test_folder_recursive_counts_and_workspace_summary():
    import uuid
    import app as web_app
    from src.database import get_db_cursor
    from src.services.folder_service import FolderService

    uid = f"usr_rec_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Recursive User', 'admin')", (uid, f"{uid}@vnextract.local"))

    ws = WorkspaceService.create_workspace("WS Recursive Counts", uid)
    parent = FolderService.create_folder(ws["id"], "Quy 4")
    child = FolderService.create_folder(ws["id"], "Thang 11", parent_id=parent["id"])

    # 1 document at root (folder_id=None), 1 document inside nested child folder
    DocumentService.create_or_reference_document(
        workspace_id=ws["id"],
        filename="root_invoice.xml",
        file_bytes=SAMPLE_TT78_XML,
        folder_id=None,
        doc_type="invoice_xml",
    )
    DocumentService.create_or_reference_document(
        workspace_id=ws["id"],
        filename="nested_invoice.xml",
        file_bytes=SAMPLE_TT78_XML + b"\n<!-- nested -->",
        folder_id=child["id"],
        doc_type="invoice_xml",
    )

    client = web_app.app.test_client()
    resp = client.get(f"/api/v1/workspaces/{ws['id']}/folders", headers={"X-User-Id": uid})
    assert resp.status_code == 200
    payload = resp.get_json()["data"]
    by_id = {f["id"]: f for f in payload["folders"]}
    assert by_id[parent["id"]]["direct_documents_count"] == 0
    assert by_id[parent["id"]]["documents_count"] == 1
    assert by_id[child["id"]]["documents_count"] == 1
    assert payload["summary"] == {
        "total_documents_count": 2,
        "root_documents_count": 1,
        "foldered_documents_count": 1,
    }


def test_accountant_rbac_can_manage_folders_and_upload_while_viewer_forbidden():
    import io
    import uuid
    import app as web_app
    from src.database import get_db_cursor

    admin_id = f"usr_adm_{uuid.uuid4().hex[:8]}"
    acct_id = f"usr_acc_{uuid.uuid4().hex[:8]}"
    view_id = f"usr_viw_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Admin', 'admin')", (admin_id, f"{admin_id}@vnextract.local"))
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Accountant', 'accountant')", (acct_id, f"{acct_id}@vnextract.local"))
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Viewer', 'viewer')", (view_id, f"{view_id}@vnextract.local"))

    ws = WorkspaceService.create_workspace("WS RBAC Folder", admin_id)
    with get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'accountant')", (f"mem_{uuid.uuid4().hex[:8]}", ws["id"], acct_id))
        cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'viewer')", (f"mem_{uuid.uuid4().hex[:8]}", ws["id"], view_id))

    client = web_app.app.test_client()

    # Accountant MUST be allowed to create folder & upload (per AGENTS.md Section 6)
    r_create = client.post(
        f"/api/v1/workspaces/{ws['id']}/folders",
        headers={"X-User-Id": acct_id},
        json={"name": "Chung tu Thang 11"},
    )
    assert r_create.status_code == 201

    r_upload = client.post(
        f"/api/v1/workspaces/{ws['id']}/documents/upload",
        headers={"X-User-Id": acct_id},
        data={"auto_extract": "false", "files": (io.BytesIO(SAMPLE_TT78_XML), "acct_inv.xml")},
        content_type="multipart/form-data",
    )
    assert r_upload.status_code == 201

    # Viewer MUST be forbidden (403) from creating folders & uploading
    r_v_create = client.post(
        f"/api/v1/workspaces/{ws['id']}/folders",
        headers={"X-User-Id": view_id},
        json={"name": "Forbidden Folder"},
    )
    assert r_v_create.status_code == 403

    r_v_upload = client.post(
        f"/api/v1/workspaces/{ws['id']}/documents/upload",
        headers={"X-User-Id": view_id},
        data={"auto_extract": "false", "files": (io.BytesIO(SAMPLE_TT78_XML), "viewer_inv.xml")},
        content_type="multipart/form-data",
    )
    assert r_v_upload.status_code == 403


def test_pdf_content_gate_routes_non_invoice_jd_to_pdf_knowledge_and_keeps_invoice_pdf():
    import fitz
    import uuid
    from src.database import get_db_cursor
    from src.pipeline.classifier import DocumentClassifier
    from src.rag.vector_store import LocalInvoiceVectorStore

    def _make_pdf(text: str) -> bytes:
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((50, 60), text, fontsize=11)
        data = doc.tobytes()
        doc.close()
        return data

    jd_text = (
        "[PHONG GIA GROUP] CHUYEN VIEN GIAI PHAP AI & QUAN LY DU AN\n"
        "Muc luong: 18-25 trieu dong/thang (Gross)\n"
        "Dia diem: 29 Duong so 55, phuong An Khanh, TP.HCM\n"
        "1. MO TA CONG VIEC\n"
        "- Dieu phoi cac du an AI, tu dong hoa va chuyen doi so tu giai doan tu van den trien khai.\n"
        "- Theo doi tien do, ke hoach, cac moc quan trong va ket qua thuc hien du an.\n"
        "- Lam viec voi khach hang, doi ngu ky thuat va doi tac de xac dinh nhu cau.\n"
        "2. YEU CAU UNG VIEN\n"
        "- Uu tien co 2-4 nam kinh nghiem trong linh vuc dieu phoi du an, quan ly du an.\n"
        "- Thanh thao tieng Anh hoac tieng Trung pho thong trong cong viec.\n"
    )
    jd_bytes = _make_pdf(jd_text)
    doc_type, pages = DocumentClassifier.classify("CHUYEN_VIEN_AI.pdf", jd_bytes)
    assert doc_type == "pdf_knowledge"
    assert pages == 1

    inv_text = (
        "HOA DON GIA TRI GIA TANG\n"
        "Mau so: 1C25TAA  Ky hieu: 1C25TAA  So: 0001234\n"
        "Don vi ban hang: CONG TY TNHH ABC\n"
        "Ma so thue: 0101248141\n"
        "Nguoi mua hang: CONG TY XYZ\n"
        "Cong tien hang: 10.000.000\n"
        "Tien thue GTGT (10%): 1.000.000\n"
        "Tong cong tien thanh toan: 11.000.000\n"
        "Hinh thuc thanh toan: Chuyen khoan ngan hang ngay lap hoa don 26/11/2026\n"
    )
    inv_bytes = _make_pdf(inv_text)
    inv_type, _ = DocumentClassifier.classify("hoa_don_gtgt.pdf", inv_bytes)
    assert inv_type == "invoice_pdf_digital"

    # Run full orchestrator on JD PDF -> must become TAI_LIEU_NOI_BO, status=extracted, zero validations, RAG indexed
    uid = f"usr_pdfk_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'PDF K User', 'admin')", (uid, f"{uid}@vnextract.local"))
    ws = WorkspaceService.create_workspace("WS PDF Knowledge", uid)
    doc, _ = DocumentService.create_or_reference_document(
        workspace_id=ws["id"],
        filename="CHUYEN_VIEN_AI.pdf",
        file_bytes=jd_bytes,
        doc_type="invoice_pdf_digital",
    )
    PipelineOrchestrator.run_pipeline_for_job("job_pdf_knowledge", doc["id"], workspace_id=ws["id"])

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT doc_type, status FROM documents WHERE id = ?", (doc["id"],))
        d_row = dict(cur.fetchone())
        cur.execute("SELECT id, invoice_type, confidence_summary FROM extractions WHERE document_id = ? AND is_current = 1", (doc["id"],))
        e_row = dict(cur.fetchone())
        cur.execute("SELECT COUNT(*) as cnt FROM validations WHERE extraction_id = ?", (e_row["id"],))
        val_cnt = cur.fetchone()["cnt"]

    assert d_row["doc_type"] == "pdf_knowledge"
    assert d_row["status"] == "extracted"
    assert e_row["invoice_type"] == "TAI_LIEU_NOI_BO"
    assert val_cnt == 0
    assert json.loads(e_row["confidence_summary"])["overall_tier"] == "NOT_APPLICABLE"

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) as cnt FROM rag_chunks WHERE document_id = ?", (doc["id"],))
        chunk_cnt = cur.fetchone()["cnt"]
    assert chunk_cnt >= 1


def test_finder_root_view_and_folder_scoped_kpis():
    import uuid
    from src.database import get_db_cursor
    from src.services.folder_service import FolderService

    uid = f"usr_fnd_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Finder User', 'admin')", (uid, f"{uid}@vnextract.local"))

    ws = WorkspaceService.create_workspace("WS Finder Scope", uid)
    f1 = FolderService.create_folder(ws["id"], "26_11")

    d_root, _ = DocumentService.create_or_reference_document(
        workspace_id=ws["id"], filename="root_doc.xml", file_bytes=SAMPLE_TT78_XML, folder_id=None, doc_type="invoice_xml"
    )
    d_sub, _ = DocumentService.create_or_reference_document(
        workspace_id=ws["id"], filename="sub_doc.xml", file_bytes=SAMPLE_TT78_XML + b"\n<!-- sub -->", folder_id=f1["id"], doc_type="invoice_xml"
    )

    root_res = DocumentService.list_documents(ws["id"], folder_id="__root__")
    assert [it["id"] for it in root_res["items"]] == [d_root["id"]]
    assert root_res["kpis"]["total_count"] == 1
    assert root_res["kpis"]["pending_count"] == 1

    sub_res = DocumentService.list_documents(ws["id"], folder_id=f1["id"])
    assert [it["id"] for it in sub_res["items"]] == [d_sub["id"]]
    assert sub_res["kpis"]["total_count"] == 1
    assert sub_res["kpis"]["pending_count"] == 1
