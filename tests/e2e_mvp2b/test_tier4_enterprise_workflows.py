# -*- coding: utf-8 -*-
"""
Tier 4 — Realistic Vietnamese Enterprise E2E Workflows for VNExtract MVP 2B.
Exercises full stack: real files (fitz PDF, PIL PNG, python-docx DOCX, openpyxl XLSX),
multipart upload / CAS storage, SQLite WAL, Split-View Inspector HTML/API, WorkslopNav JS,
Workslop Guard verification + claim reviews, RBAC/Tenant Isolation, FactBench RQ1/RQ2,
healthcheck.py, and backup.py --test-restore.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

_TESTS_DIR = str(Path(__file__).resolve().parent.parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from e2e_mvp2b.helpers import (
    BACKUP_SCRIPT,
    EVAL_SCRIPT,
    HEALTHCHECK_SCRIPT,
    JS_E2E_TEST_FILE,
    PROJECT_ROOT,
    add_extraction_version,
    auth_headers,
    make_docx_bytes,
    make_pdf_bytes,
    make_png_bytes,
    make_xlsx_bytes,
    parse_html,
    run_node_junit,
    seed_document,
    seed_workspace,
    snapshot_prod_db_state,
)
import src.database as db_mod
from src.database import get_db_cursor


def _upload_via_api(
    client,
    ws_id: str,
    user_id: str,
    filename: str,
    raw_bytes: bytes,
    category_hint: str = "auto",
    doc_type: str | None = None,
) -> str:
    resp = client.post(
        f"/api/v1/workspaces/{ws_id}/documents/upload",
        data={
            "files": (io.BytesIO(raw_bytes), filename),
            "auto_extract": "false",
            "category_hint": category_hint,
        },
        content_type="multipart/form-data",
        headers=auth_headers(user_id),
    )
    assert resp.status_code == 201, f"Upload failed for {filename}: {resp.get_data(as_text=True)}"
    docs = resp.get_json()["data"]["documents"]
    assert len(docs) == 1
    doc_id = docs[0]["id"]
    if doc_type:
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE documents SET doc_type = ? WHERE id = ?", (doc_type, doc_id))
    return doc_id


def _attach_extraction(
    doc_id: str,
    *,
    version: int = 1,
    is_current: int = 1,
    invoice_type: str = "TAI_LIEU_NOI_BO",
    invoice_date: str = "2026-03-31",
    vendor_name: str = "",
    vendor_tax_id: str = "",
    net_amount: float = 0.0,
    vat_amount: float = 0.0,
    total_amount: float = 0.0,
    raw_json: dict | None = None,
    line_items: list | None = None,
):
    add_extraction_version(
        doc_id,
        version=version,
        is_current=is_current,
        invoice_type=invoice_type,
        invoice_date=invoice_date,
        vendor_name=vendor_name,
        vendor_tax_id=vendor_tax_id,
        net_amount=net_amount,
        vat_amount=vat_amount,
        total_amount=total_amount,
        raw_json=raw_json,
        line_items=line_items,
    )


def _run_nav_bridge(js_code: str, payload: dict):
    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js binary required"
    nav_path = str(PROJECT_ROOT / "inference" / "web_app" / "static" / "js" / "evidence_navigation.js")
    script = (
        "const assert = require('node:assert/strict');\n"
        "const fs = require('node:fs');\n"
        f"assert.ok(fs.existsSync({json.dumps(nav_path)}), 'Missing evidence_navigation.js');\n"
        f"const nav = require({json.dumps(nav_path)});\n"
        f"const payload = {json.dumps(payload, ensure_ascii=False)};\n"
        f"{js_code}\n"
    )
    proc = subprocess.run(
        [node_bin, "-e", script],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"WorkslopNav JS bridge error:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


# ===========================================================================
# T4-E2E-01 — BCTC vs GTGT Invoice & AI Memo (Multi-Source + Locked v1 vs v2)
# ===========================================================================


def test_t4_e2e_01_bctc_vs_gtgt_invoice_ai_memo_locked_versions(client):
    """T4-E2E-01: Real PDF + PNG + DOCX uploaded via HTTP, 3 verdicts, locked v1 vs v2, review & RBAC."""
    ws = seed_workspace(prefix="ws_t4_01", roles=["accountant", "viewer"])
    ws_id = ws["ws_id"]
    u_acc, u_view = ws["users"]["accountant"], ws["users"]["viewer"]

    bctc_id = _upload_via_api(
        client, ws_id, u_acc, "bctc_q1_2026.pdf",
        make_pdf_bytes(["BCTC Q1/2026 - Bang B02-DN", "Doanh thu thuan: 8.2 ty VND; Bien loi nhuan: 14%"]),
        category_hint="knowledge",
        doc_type="pdf_knowledge",
    )
    _attach_extraction(
        bctc_id,
        raw_json={
            "tables": [
                {
                    "table_id": "table_1",
                    "rows": [
                        ["Chỉ tiêu", "Q1/2026"],
                        ["Doanh thu thuần", "8,2 tỷ VND"],
                        ["Biên lợi nhuận", "14%"],
                    ],
                }
            ]
        },
    )

    hd_id = _upload_via_api(
        client, ws_id, u_acc, "hd_gtgt_001.png",
        make_png_bytes(label="HD GTGT 001 - 110.000.000 VND"),
        category_hint="gtgt",
    )
    _attach_extraction(
        hd_id,
        invoice_type="HOA_DON_GTGT",
        vendor_name="Công ty TNHH Giải Pháp Số ABC",
        vendor_tax_id="0312345678",
        net_amount=100_000_000.0,
        vat_amount=10_000_000.0,
        total_amount=110_000_000.0,
        raw_json={
            "vendor": {"name": "Công ty TNHH Giải Pháp Số ABC", "tax_id": "0312345678"},
            "total_amount": 110_000_000.0,
            "entities_bbox": {
                "total_amount": {"page": 1, "bbox": [520, 740, 880, 790]},
                "vendor_tax_id": {"page": 1, "bbox": [160, 210, 420, 250]},
            },
        },
    )

    memo_text = (
        "Doanh thu thuần Q1/2026 đạt 8,2 tỷ VND. "
        "Biên lợi nhuận Q1/2026 đạt 14 điểm phần trăm. "
        "Tổng tiền thanh toán đạt 150.000.000 VND. "
        "Chi phí marketing châu Âu đạt 350 triệu VND."
    )
    memo_id = _upload_via_api(
        client, ws_id, u_acc, "tom_tat_q1.docx",
        make_docx_bytes([memo_text]),
        category_hint="knowledge",
        doc_type="docx_knowledge",
    )
    _attach_extraction(memo_id, raw_json={"full_text": memo_text})

    # 1. Run verification locking v1 of both sources
    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": memo_id, "reference_document_ids": [bctc_id, hd_id]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201, run_resp.get_data(as_text=True)
    run_data = run_resp.get_json()["data"]
    run_id = run_data["id"]
    claims = run_data["claims"]
    assert [c["verdict"] for c in claims] == ["Supported", "Contradicted", "Contradicted", "Unverified"]
    assert claims[1]["reason_code"] == "PERCENT_VS_PP_MISMATCH"
    assert claims[1]["severity"] == "CRITICAL"
    assert claims[3]["reason_code"] in {"INSUFFICIENT_EVIDENCE", "NO_ALIGNED_NUMERIC_EVIDENCE"}

    # 2. Mutate BCTC to version 2 with altered 9,9 tỷ VND
    _attach_extraction(
        bctc_id,
        version=2,
        is_current=1,
        raw_json={"full_text": "Doanh thu thuần Q1/2026 đạt 9,9 tỷ VND."},
    )

    # 3. Inspector HTML + locked /sources + locked /extraction?version=1 still serve v1
    insp_resp = client.get(
        f"/workspaces/{ws_id}/documents/{memo_id}/inspector?run_id={run_id}&claim_id={claims[1]['id']}",
        headers=auth_headers(u_acc),
    )
    assert insp_resp.status_code == 200
    soup = parse_html(insp_resp.get_data(as_text=True))
    assert soup.select_one("#workslop-guard-panel") is not None

    src_bctc = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{bctc_id}",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    assert src_bctc["source_version"] == 1
    assert src_bctc["is_locked_version"] is True
    assert src_bctc["document"]["current_version"] == 2

    ext_v1 = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{bctc_id}/extraction?version=1",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    assert ext_v1["is_locked_version"] is True
    assert ext_v1["extraction"]["version"] == 1

    # 4. Accountant reviews claim -> audit_log; viewer -> 403
    rev_ok = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claims[1]['id']}/review",
        json={"review_status": "confirmed", "review_note": "Sai đơn vị % vs điểm phần trăm"},
        headers=auth_headers(u_acc),
    )
    assert rev_ok.status_code == 200

    assert client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claims[2]['id']}/review",
        json={"review_status": "confirmed"},
        headers=auth_headers(u_view),
    ).status_code == 403


# ===========================================================================
# T4-E2E-02 — Contract (DOCX) vs Payment Voucher (PNG bare-list BBox) & Currency Mismatch
# ===========================================================================


def test_t4_e2e_02_contract_vs_payment_voucher_bare_list_bbox_and_currency_mismatch(client):
    """T4-E2E-02: Bare list entities_bbox normalized, /preview PNG, CURRENCY_MISMATCH CRITICAL, needs_edit."""
    ws = seed_workspace(prefix="ws_t4_02", roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    hd_id = _upload_via_api(
        client, ws_id, u_acc, "hop_dong_it_2026.docx",
        make_docx_bytes(
            ["Hợp đồng cung cấp hạ tầng CNTT số 2026/HĐKT", "Giá trị hợp đồng: 44.000.000 VND."],
            tables=[[["Hạng mục", "Giá trị"], ["Gói bảo trì năm 2026", "44.000.000 VND"]]],
        ),
        category_hint="knowledge",
    )
    _attach_extraction(
        hd_id,
        raw_json={
            "tables": [[["Hạng mục", "Giá trị"], ["Gói bảo trì năm 2026", "44.000.000 VND"]]],
            "paragraphs": ["Giá trị hợp đồng: 44.000.000 VND."],
        },
    )

    unc_id = _upload_via_api(
        client, ws_id, u_acc, "unc_vcb_01.png",
        make_png_bytes(width=900, height=600, label="UNC VCB 44.000.000 VND"),
        category_hint="gtgt",
    )
    _attach_extraction(
        unc_id,
        invoice_type="CHUNG_TU_NGAN_HANG",
        vendor_name="Công ty Hạ Tầng Việt",
        vendor_tax_id="0108889991",
        total_amount=44_000_000.0,
        raw_json={
            "total_amount": 44_000_000.0,
            "entities_bbox": {
                "total_amount": [120, 420, 680, 470],
                "vendor_tax_id": [120, 180, 450, 220],
            },
        },
    )

    draft_text = "Gói bảo trì năm 2026 đạt 44.000.000 USD."
    draft = seed_document(ws_id, filename="de_nghi_chi.pdf", raw_json={"full_text": draft_text})

    # Verify /preview on PNG returns valid PNG + X-Total-Pages: 1
    prev = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{unc_id}/preview?page=0",
        headers=auth_headers(u_acc),
    )
    assert prev.status_code == 200
    assert prev.data.startswith(b"\x89PNG")
    assert prev.headers.get("X-Total-Pages") == "1"

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [hd_id, unc_id]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201
    run_id = run_resp.get_json()["data"]["id"]
    claims = run_resp.get_json()["data"]["claims"]
    assert claims[0]["verdict"] == "Contradicted"
    assert claims[0]["reason_code"] == "CURRENCY_MISMATCH"
    assert claims[0]["severity"] == "CRITICAL"

    # Check bare list bbox normalized in locked /sources/<unc_id> and in WorkslopNav
    unc_src = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{unc_id}",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    bbox_units = [u for u in unc_src["evidence_units"] if u["locator"].get("kind") == "bbox"]
    assert bbox_units
    _run_nav_bridge(
        """
        const norm = nav.normalizeBBoxLocator(payload.bare, 1);
        assert.deepEqual(norm, { kind: 'bbox', page: 1, bbox_0_1000: [120, 420, 680, 470] });
        """,
        {"bare": [120, 420, 680, 470]},
    )

    rev = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claims[0]['id']}/review",
        json={"review_status": "needs_edit", "review_note": "Đổi USD thành VND"},
        headers=auth_headers(u_acc),
    )
    assert rev.status_code == 200
    with get_db_cursor(commit=False) as cur:
        assert cur.execute(
            "SELECT count(*) FROM audit_log WHERE workspace_id = ? AND entity_id = ? AND action = 'CLAIM_REVIEW'",
            (ws_id, claims[0]["id"]),
        ).fetchone()[0] == 1


# ===========================================================================
# T4-E2E-03 — Multi-Page PDF + DOCX Table + XLSX Line Items Mixed Navigation
# ===========================================================================


def test_t4_e2e_03_multipage_pdf_docx_table_xlsx_line_items_mixed_navigation(client):
    """T4-E2E-03: 3-page PDF + DOCX table_1 + XLSX line_items, /preview bounds, and WorkslopNav."""
    ws = seed_workspace(prefix="ws_t4_03", roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    pdf_id = _upload_via_api(
        client, ws_id, u_acc, "bao_cao_3p.pdf",
        make_pdf_bytes(["Trang 1: Bia", "Trang 2: Tong chi phi 120.000.000 VND", "Trang 3: Ngan sach du phong 30.000.000 VND"]),
        category_hint="knowledge",
    )
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET page_count = 3 WHERE id = ?", (pdf_id,))
    _attach_extraction(
        pdf_id,
        total_amount=120_000_000.0,
        raw_json={
            "pages": [
                {"page": 1, "text": "Báo cáo tổng hợp năm 2026"},
                {"page": 2, "text": "Tổng chi phí hạ tầng đạt 120.000.000 VND."},
                {"page": 3, "text": "Ngân sách dự phòng vận hành đạt 30.000.000 VND."},
            ],
            "entities_bbox": {"total_amount": {"page": 2, "bbox": [400, 600, 880, 650]}},
        },
    )

    docx_id = _upload_via_api(
        client, ws_id, u_acc, "ke_hoach_q1_q2.docx",
        make_docx_bytes(
            ["Kế hoạch doanh thu bán niên"],
            tables=[[["Chỉ tiêu", "Q1/2026", "Q2/2026"], ["Doanh thu phần mềm", "4,5 tỷ VND", "5,1 tỷ VND"]]],
        ),
        category_hint="knowledge",
    )
    _attach_extraction(
        docx_id,
        raw_json={
            "tables": [
                {
                    "table_id": "table_1",
                    "rows": [["Chỉ tiêu", "Q1/2026", "Q2/2026"], ["Doanh thu phần mềm", "4,5 tỷ VND", "5,1 tỷ VND"]],
                }
            ]
        },
    )

    xlsx_id = _upload_via_api(
        client, ws_id, u_acc, "bang_ke_thiet_bi.xlsx",
        make_xlsx_bytes(
            ["STT", "Mô tả", "ĐVT", "SL", "Đơn giá", "Thành tiền"],
            [
                [1, "Máy chủ Dell R750", "Bộ", 1, 50_000_000, 50_000_000],
                [2, "Switch Cisco 24P", "Cái", 2, 15_000_000, 30_000_000],
                [3, "Tủ rack 42U", "Cái", 1, 12_000_000, 12_000_000],
            ],
        ),
        category_hint="excel",
    )
    _attach_extraction(
        xlsx_id,
        invoice_type="BANG_KE_CHUNG_TU",
        total_amount=92_000_000.0,
        line_items=[
            {"line_no": 1, "description": "Máy chủ Dell R750", "unit": "Bộ", "quantity": 1, "unit_price": 50_000_000, "total_amount": 50_000_000},
            {"line_no": 2, "description": "Switch Cisco 24P", "unit": "Cái", "quantity": 2, "unit_price": 15_000_000, "total_amount": 30_000_000},
            {"line_no": 3, "description": "Tủ rack 42U", "unit": "Cái", "quantity": 1, "unit_price": 12_000_000, "total_amount": 12_000_000},
        ],
    )

    draft_text = (
        "Tổng chi phí hạ tầng đạt 120.000.000 VND. "
        "Doanh thu phần mềm Q1/2026 đạt 4,5 tỷ VND. "
        "Đơn giá Máy chủ Dell R750 đạt 50.000.000 VND. "
        "Ngân sách dự phòng vận hành đạt 30.000.000 VND."
    )
    draft = seed_document(ws_id, filename="tong_hop.pdf", raw_json={"full_text": draft_text})

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [pdf_id, docx_id, xlsx_id]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201
    claims = run_resp.get_json()["data"]["claims"]
    assert all(c["verdict"] == "Supported" for c in claims)

    # /preview page=1 (page 2 of 3) succeeds; page=3 (out-of-bounds) returns 404 JSON
    ok_prev = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{pdf_id}/preview?page=1",
        headers=auth_headers(u_acc),
    )
    assert ok_prev.status_code == 200
    assert ok_prev.headers.get("X-Total-Pages") == "3"
    assert ok_prev.headers.get("X-Current-Page") == "2"

    oob_prev = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{pdf_id}/preview?page=3",
        headers=auth_headers(u_acc),
    )
    assert oob_prev.status_code == 404
    assert "application/json" in oob_prev.content_type
    assert oob_prev.get_json()["success"] is False

    # Verify locator diversity & JS navigation suite
    kinds = {c["evidences"][0]["locator"].get("kind") for c in claims if c.get("evidences")}
    assert "table_cell" in kinds
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T1-R2-")


# ===========================================================================
# T4-E2E-04 — Non-BMP Draft + Missing Geometry + Conflicting Sources + Accessibility
# ===========================================================================


def test_t4_e2e_04_non_bmp_draft_missing_geometry_conflicting_sources_and_accessibility(client):
    """T4-E2E-04: Non-BMP emojis, CONFLICTING_EVIDENCE, field fallback, reduced-motion & claim reviews."""
    ws = seed_workspace(prefix="ws_t4_04", roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref1 = seed_document(ws_id, filename="bctc_v1.pdf", raw_json={"full_text": "Doanh thu thuần Q1/2026 đạt 8,2 tỷ VND."})
    ref2 = seed_document(
        ws_id,
        filename="bctc_adj.pdf",
        raw_json={
            "full_text": "Doanh thu thuần Q1/2026 đạt 8,5 tỷ VND.",
            "fields": {"net_profit": "Lợi nhuận sau thuế đạt 1,5 tỷ VND."},
            "total_amount": 1_500_000_000.0,
        },
        total_amount=1_500_000_000.0,
    )

    draft_text = (
        "📊 Doanh thu thuần Q1/2026 đạt 8,2 tỷ VND. "
        "🚀 Lợi nhuận sau thuế đạt 1,5 tỷ VND. "
        "Khoản chi phí khác đạt 200 triệu VND."
    )
    draft = seed_document(ws_id, filename="draft_emoji.pdf", raw_json={"full_text": draft_text})

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref1["doc_id"], ref2["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201
    run_data = run_resp.get_json()["data"]
    run_id = run_data["id"]
    claims = run_data["claims"]

    # 1. Exact Python code-point slice for every claim anchor
    for c in claims:
        a = c["anchor"]
        assert draft_text[a["start"]:a["end"]] == c["claim_text"]

    # 2. First claim has CONFLICTING_EVIDENCE across ref1 (8.2B) & ref2 (8.5B)
    assert claims[0]["verdict"] == "Unverified"
    assert claims[0]["reason_code"] == "CONFLICTING_EVIDENCE"
    assert len({ev["source_document_id"] for ev in claims[0]["evidences"]}) >= 2

    # 3. Last claim is ungrounded (INSUFFICIENT_EVIDENCE or NO_ALIGNED_NUMERIC_EVIDENCE)
    assert claims[-1]["verdict"] == "Unverified"
    assert claims[-1]["reason_code"] in {"INSUFFICIENT_EVIDENCE", "NO_ALIGNED_NUMERIC_EVIDENCE"}

    # 4. Verify non-BMP UTF-16 conversion via WorkslopNav
    _run_nav_bridge(
        """
        for (const a of payload.anchors) {
            const sliced = nav.sliceByCodePoints(payload.draft, a.start, a.end);
            assert.equal(sliced, a.claim_text);
        }
        """,
        {
            "draft": draft_text,
            "anchors": [
                {"start": c["anchor"]["start"], "end": c["anchor"]["end"], "claim_text": c["claim_text"]}
                for c in claims
            ],
        },
    )

    # 5. Accessibility CSS & JS checks
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-")

    # 6. Confirm and dismiss reviews persist across reload
    assert client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claims[0]['id']}/review",
        json={"review_status": "confirmed", "review_note": "Cần đối chiếu lại 2 BCTC"},
        headers=auth_headers(u_acc),
    ).status_code == 200
    assert client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claims[-1]['id']}/review",
        json={"review_status": "dismissed", "review_note": "Khoản ngoài phạm vi"},
        headers=auth_headers(u_acc),
    ).status_code == 200

    reloaded = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    assert reloaded["claims"][0]["review_status"] == "confirmed"
    assert reloaded["claims"][-1]["review_status"] == "dismissed"


# ===========================================================================
# T4-E2E-05 — FactBench RQ1/RQ2 + Healthcheck + Backup/Restore + Prod DB Safe
# ===========================================================================


def test_t4_e2e_05_factbench_rq1_rq2_healthcheck_backup_restore_and_prod_non_pollution(client, tmp_path):
    """T4-E2E-05: Full R3 benchmark + healthcheck.py + PRAGMA foreign_key_check + backup.py --test-restore."""
    before_prod = snapshot_prod_db_state()

    # 1. Run WorkplaceFactBench-VN mini evaluator
    assert EVAL_SCRIPT.exists(), f"Missing M3 evaluator script: {EVAL_SCRIPT}"
    eval_out_path = tmp_path / "t4_factbench.json"
    env = os.environ.copy()
    env.update(
        {
            "OMP_NUM_THREADS": "2",
            "MKL_NUM_THREADS": "2",
            "OPENBLAS_NUM_THREADS": "2",
            "NUMEXPR_NUM_THREADS": "2",
            "PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION": "python",
            "GEMINI_API_KEY": "",
        }
    )
    eval_proc = subprocess.run(
        [sys.executable, str(EVAL_SCRIPT), "--split", "all", "--output", str(eval_out_path)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
        check=False,
    )
    assert eval_proc.returncode == 0, f"Eval failed:\n{eval_proc.stdout}\n{eval_proc.stderr}"
    eval_data = json.loads(eval_out_path.read_text(encoding="utf-8"))
    assert eval_data["use_embedding_rrf"] is False
    assert eval_data["use_selective_nli"] is False
    assert 0.0 <= float(eval_data["rq1"]["macro_f1"]) <= 1.0
    assert float(eval_data["rq2"]["peak_rss_mb"]) < 2048.0

    # 2. Seed an isolated WAL DB with Workslop Guard records & verify healthcheck + backup --test-restore
    iso_db = tmp_path / "gate_app.db"
    orig_db = db_mod.DB_PATH
    orig_env = os.environ.get("VN_INVOICE_DB_PATH")
    try:
        db_mod.reset_connection()
        db_mod.DB_PATH = iso_db
        os.environ["VN_INVOICE_DB_PATH"] = str(iso_db)
        db_mod.run_migrations()

        ws = seed_workspace(prefix="ws_gate", roles=["accountant"])
        ref = seed_document(ws["ws_id"], filename="ref.pdf", raw_json={"full_text": "Doanh thu đạt 8 tỷ VND."})
        draft = seed_document(ws["ws_id"], filename="draft.pdf", raw_json={"full_text": "Doanh thu đạt 8 tỷ VND."})
        run_resp = client.post(
            f"/api/v1/workspaces/{ws['ws_id']}/verification/runs",
            json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
            headers=auth_headers(ws["users"]["accountant"]),
        )
        assert run_resp.status_code == 201
        db_mod.reset_connection()

        gate_env = env.copy()
        gate_env["VN_INVOICE_DB_PATH"] = str(iso_db)

        hc_proc = subprocess.run(
            [sys.executable, str(HEALTHCHECK_SCRIPT)],
            cwd=str(PROJECT_ROOT),
            env=gate_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        assert hc_proc.returncode == 0, f"healthcheck failed:\n{hc_proc.stdout}\n{hc_proc.stderr}"
        assert "HEALTHY" in hc_proc.stdout

        conn = sqlite3.connect(str(iso_db))
        try:
            conn.execute("PRAGMA foreign_keys = ON;")
            assert conn.execute("PRAGMA journal_mode;").fetchone()[0].lower() == "wal"
            assert conn.execute("PRAGMA foreign_key_check;").fetchall() == []
        finally:
            conn.close()

        bk_proc = subprocess.run(
            [sys.executable, str(BACKUP_SCRIPT), "--test-restore"],
            cwd=str(PROJECT_ROOT),
            env=gate_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        assert bk_proc.returncode == 0, f"backup --test-restore failed:\n{bk_proc.stdout}\n{bk_proc.stderr}"
        assert "PASSED 100%" in bk_proc.stdout
    finally:
        db_mod.reset_connection()
        db_mod.DB_PATH = orig_db
        if orig_env is None:
            os.environ.pop("VN_INVOICE_DB_PATH", None)
        else:
            os.environ["VN_INVOICE_DB_PATH"] = orig_env

    after_prod = snapshot_prod_db_state()
    assert before_prod == after_prod, "Production data/app.db was mutated!"


# ===========================================================================
# T4-E2E-06 — Multi-Tenant Isolation, Full RBAC Matrix & Atomic Audit Rollback
# ===========================================================================


def test_t4_e2e_06_multi_tenant_rbac_matrix_and_atomic_audit_rollback(client, monkeypatch):
    """T4-E2E-06: Full role matrix (director/chief/accountant/viewer), cross-tenant 403/404, 401 non-testing, rollback."""
    ws_a = seed_workspace(prefix="ws_ent_a", roles=["director", "chief", "accountant", "viewer"])
    ws_b = seed_workspace(prefix="ws_ent_b", roles=["admin"])
    ws_a_id, ws_b_id = ws_a["ws_id"], ws_b["ws_id"]
    u_dir = ws_a["users"]["director"]
    u_chief = ws_a["users"]["chief"]
    u_acc = ws_a["users"]["accountant"]
    u_view = ws_a["users"]["viewer"]
    u_admin_b = ws_b["users"]["admin"]

    ref_a = seed_document(ws_a_id, filename="bctc_a.pdf", raw_json={"full_text": "Doanh thu A đạt 10 tỷ VND."})
    draft_a = seed_document(ws_a_id, filename="memo_a.pdf", raw_json={"full_text": "Doanh thu A đạt 10 tỷ VND."})

    run_a = client.post(
        f"/api/v1/workspaces/{ws_a_id}/verification/runs",
        json={"draft_document_id": draft_a["doc_id"], "reference_document_ids": [ref_a["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    run_id = run_a["id"]
    claim_id = run_a["claims"][0]["id"]

    # 1. Tenant B admin blocked from Tenant A across all surfaces
    assert client.get(f"/api/v1/workspaces/{ws_a_id}/verification/runs/{run_id}", headers=auth_headers(u_admin_b)).status_code == 403
    assert client.get(f"/api/v1/workspaces/{ws_a_id}/verification/runs/{run_id}/sources/{ref_a['doc_id']}", headers=auth_headers(u_admin_b)).status_code == 403
    assert client.get(f"/api/v1/workspaces/{ws_a_id}/documents/{ref_a['doc_id']}/extraction?version=1", headers=auth_headers(u_admin_b)).status_code == 403
    assert client.post(f"/api/v1/workspaces/{ws_b_id}/verification/claims/{claim_id}/review", json={"review_status": "confirmed"}, headers=auth_headers(u_admin_b)).status_code == 404

    # 2. Role matrix in Workspace A: viewer (read=200, write=403), accountant/chief/director (write=200)
    assert client.get(f"/workspaces/{ws_a_id}/documents/{draft_a['doc_id']}/inspector?run_id={run_id}", headers=auth_headers(u_view)).status_code == 200
    assert client.post(f"/api/v1/workspaces/{ws_a_id}/verification/claims/{claim_id}/review", json={"review_status": "confirmed"}, headers=auth_headers(u_view)).status_code == 403

    for role_user, status in ((u_acc, "needs_edit"), (u_chief, "confirmed"), (u_dir, "confirmed")):
        r = client.post(
            f"/api/v1/workspaces/{ws_a_id}/verification/claims/{claim_id}/review",
            json={"review_status": status, "review_note": f"Reviewed by {role_user}"},
            headers=auth_headers(role_user),
        )
        assert r.status_code == 200

    # 3. Atomic rollback on audit_log failure
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS abort_audit_t4_e2e_06
            BEFORE INSERT ON audit_log
            WHEN NEW.action = 'CLAIM_REVIEW' AND NEW.workspace_id = '{ws_a_id}'
            BEGIN
                SELECT RAISE(ABORT, 'internal_sqlite_trigger_abort');
            END;
            """
        )
    try:
        r_fail = client.post(
            f"/api/v1/workspaces/{ws_a_id}/verification/claims/{claim_id}/review",
            json={"review_status": "dismissed", "review_note": "Must rollback"},
            headers=auth_headers(u_dir),
        )
        assert r_fail.status_code == 500
        err_json = r_fail.get_json()
        assert err_json["success"] is False
        assert err_json.get("request_id")
        assert "internal_sqlite_trigger_abort" not in json.dumps(err_json)

        run_after = client.get(
            f"/api/v1/workspaces/{ws_a_id}/verification/runs/{run_id}",
            headers=auth_headers(u_dir),
        ).get_json()["data"]
        assert run_after["claims"][0]["review_status"] == "confirmed"
    finally:
        with get_db_cursor(commit=True) as cur:
            cur.execute("DROP TRIGGER IF EXISTS abort_audit_t4_e2e_06")

    # 4. TESTING=False rejects forged X-User-ID with 401
    monkeypatch.setitem(client.application.config, "TESTING", False)
    unauth = client.get(
        f"/api/v1/workspaces/{ws_a_id}/verification/runs/{run_id}",
        headers=auth_headers(u_dir),
    )
    assert unauth.status_code == 401
