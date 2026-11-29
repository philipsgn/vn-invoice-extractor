# -*- coding: utf-8 -*-
"""
Tier 3 — Cross-Feature Pairwise Integration Tests for VNExtract MVP 2B.
Covers R1×R4, R1×R2, R2×R4, and R3×R4 interactions (>=10 pairwise tests).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

_TESTS_DIR = str(Path(__file__).resolve().parent.parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from e2e_mvp2b.helpers import (
    EVAL_SCRIPT,
    JS_E2E_TEST_FILE,
    PROJECT_ROOT,
    add_extraction_version,
    auth_headers,
    make_pdf_bytes,
    parse_html,
    run_node_junit,
    seed_document,
    seed_workspace,
    snapshot_prod_db_state,
)
from src.database import get_db_cursor


def _eval_workslop_nav_with_api_payload(js_snippet: str, payload: dict) -> dict:
    """Feeds live Flask API JSON into real evidence_navigation.js via Node."""
    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js binary is required"
    nav_path = str(PROJECT_ROOT / "inference" / "web_app" / "static" / "js" / "evidence_navigation.js")
    script = (
        "const assert = require('node:assert/strict');\n"
        "const fs = require('node:fs');\n"
        f"assert.ok(fs.existsSync({json.dumps(nav_path)}), 'Missing evidence_navigation.js');\n"
        f"const nav = require({json.dumps(nav_path)});\n"
        f"const payload = {json.dumps(payload, ensure_ascii=False)};\n"
        f"{js_snippet}\n"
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
    assert proc.returncode == 0, (
        f"Live API->WorkslopNav bridge check failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout.strip()) if proc.stdout.strip().startswith("{") else {}


# ===========================================================================
# R1 × R4 Pairwise Tests (5 tests)
# ===========================================================================


def test_t3_r1_r4_cross_tenant_locked_source_and_extraction_probing(client):
    """E2E-R1R4-T3-01: Cross-tenant probing of locked /sources, /extraction?version=1, and /inspector."""
    ws_a = seed_workspace(prefix="ws_a", roles=["accountant"])
    ws_b = seed_workspace(prefix="ws_b", roles=["accountant"])
    u_a, u_b = ws_a["users"]["accountant"], ws_b["users"]["accountant"]

    ref_a = seed_document(
        ws_a["ws_id"],
        filename="ref_a.pdf",
        raw_json={"full_text": "Doanh thu bí mật A đạt 8,2 tỷ VND."},
        total_amount=8_200_000_000.0,
    )
    draft_a = seed_document(
        ws_a["ws_id"],
        filename="draft_a.pdf",
        raw_json={"full_text": "Doanh thu bí mật A đạt 8,2 tỷ VND."},
    )

    run_a = client.post(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs",
        json={"draft_document_id": draft_a["doc_id"], "reference_document_ids": [ref_a["doc_id"]]},
        headers=auth_headers(u_a),
    ).get_json()["data"]["id"]

    add_extraction_version(
        ref_a["doc_id"],
        version=2,
        is_current=1,
        raw_json={"full_text": "Doanh thu bí mật A v2 đạt 9,5 tỷ VND."},
    )

    assert client.get(
        f"/api/v1/workspaces/{ws_b['ws_id']}/verification/runs/{run_a}/sources/{ref_a['doc_id']}",
        headers=auth_headers(u_b),
    ).status_code == 404
    assert client.get(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs/{run_a}/sources/{ref_a['doc_id']}",
        headers=auth_headers(u_b),
    ).status_code == 403
    assert client.get(
        f"/api/v1/workspaces/{ws_b['ws_id']}/documents/{ref_a['doc_id']}/extraction?version=1",
        headers=auth_headers(u_b),
    ).status_code == 404
    assert client.get(
        f"/api/v1/workspaces/{ws_a['ws_id']}/documents/{ref_a['doc_id']}/extraction?version=1",
        headers=auth_headers(u_b),
    ).status_code == 403

    r_html = client.get(
        f"/workspaces/{ws_a['ws_id']}/documents/{ref_a['doc_id']}/inspector?run_id={run_a}&version=1",
        headers=auth_headers(u_b),
    )
    assert r_html.status_code == 302
    assert "Doanh thu bí mật" not in r_html.get_data(as_text=True)


def test_t3_r1_r4_viewer_readonly_locked_run_and_preview_blocked_on_review(client):
    """E2E-R1R4-T3-02: viewer inspects locked run, sources, extraction v1, preview (200) but blocked on review (403)."""
    ws = seed_workspace(roles=["accountant", "viewer"])
    ws_id = ws["ws_id"]
    u_acc, u_view = ws["users"]["accountant"], ws["users"]["viewer"]

    pdf_doc = seed_document(
        ws_id,
        filename="bctc.pdf",
        file_bytes=make_pdf_bytes(["Trang 1 BCTC"]),
        mime_type="application/pdf",
        page_count=1,
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."},
    )
    draft_doc = seed_document(
        ws_id,
        filename="draft.pdf",
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."},
    )
    run_data = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft_doc["doc_id"], "reference_document_ids": [pdf_doc["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    run_id = run_data["id"]
    claim_id = run_data["claims"][0]["id"]

    assert client.get(
        f"/workspaces/{ws_id}/documents/{draft_doc['doc_id']}/inspector?run_id={run_id}&version=1&claim_id={claim_id}",
        headers=auth_headers(u_view),
    ).status_code == 200
    assert client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}",
        headers=auth_headers(u_view),
    ).status_code == 200
    assert client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{pdf_doc['doc_id']}",
        headers=auth_headers(u_view),
    ).status_code == 200
    assert client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{pdf_doc['doc_id']}/extraction?version=1",
        headers=auth_headers(u_view),
    ).status_code == 200
    assert client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{pdf_doc['doc_id']}/preview?page=0",
        headers=auth_headers(u_view),
    ).status_code == 200

    blocked = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review",
        json={"review_status": "confirmed", "review_note": "Viewer attempt"},
        headers=auth_headers(u_view),
    )
    assert blocked.status_code == 403

    after = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    assert after["claims"][0]["review_status"] == "pending"
    with get_db_cursor(commit=False) as cur:
        cnt = cur.execute(
            "SELECT count(*) FROM audit_log WHERE workspace_id = ? AND user_id = ? AND action = 'CLAIM_REVIEW'",
            (ws_id, u_view),
        ).fetchone()[0]
    assert cnt == 0


def test_t3_r1_r4_accountant_claim_review_vs_legacy_doc_approval(client):
    """E2E-R1R4-T3-03: accountant can review Workslop claims (200) without auto-approving doc (approve -> 403)."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})
    claim_id = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]["claims"][0]["id"]

    rev_ok = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review",
        json={"review_status": "confirmed", "review_note": "Đã đối chiếu"},
        headers=auth_headers(u_acc),
    )
    assert rev_ok.status_code == 200

    doc_approve = client.post(
        f"/api/v1/workspaces/{ws_id}/documents/{draft['doc_id']}/review",
        json={"action": "approve", "comment": "Try approve"},
        headers=auth_headers(u_acc),
    )
    assert doc_approve.status_code == 403

    with get_db_cursor(commit=False) as cur:
        status_row = cur.execute(
            "SELECT status FROM documents WHERE workspace_id = ? AND id = ?",
            (ws_id, draft["doc_id"]),
        ).fetchone()
    assert status_row["status"] != "approved"


def test_t3_r1_r4_workspace_deletion_cascade_multi_version_runs(client):
    """E2E-R1R4-T3-04: Deleting ws_a cascades multi-version runs/claims/audit_log without harming ws_b."""
    ws_a = seed_workspace(prefix="ws_del_a", roles=["accountant"])
    ws_b = seed_workspace(prefix="ws_keep_b", roles=["accountant"])
    u_a, u_b = ws_a["users"]["accountant"], ws_b["users"]["accountant"]

    ref_a = seed_document(ws_a["ws_id"], filename="ref_a.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    draft_a = seed_document(ws_a["ws_id"], filename="draft_a.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    r1 = client.post(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs",
        json={"draft_document_id": draft_a["doc_id"], "reference_document_ids": [ref_a["doc_id"]]},
        headers=auth_headers(u_a),
    ).get_json()["data"]
    client.post(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/claims/{r1['claims'][0]['id']}/review",
        json={"review_status": "confirmed"},
        headers=auth_headers(u_a),
    )
    add_extraction_version(ref_a["doc_id"], version=2, is_current=1, raw_json={"full_text": "Doanh thu 9 tỷ VND."})
    client.post(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/documents/{ref_a['doc_id']}/index",
        json={"force": True},
        headers=auth_headers(u_a),
    )
    client.post(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs",
        json={"draft_document_id": draft_a["doc_id"], "reference_document_ids": [ref_a["doc_id"]], "force_rerun": True},
        headers=auth_headers(u_a),
    )

    ref_b = seed_document(ws_b["ws_id"], filename="ref_b.pdf", raw_json={"full_text": "Doanh thu 5 tỷ VND."})
    draft_b = seed_document(ws_b["ws_id"], filename="draft_b.pdf", raw_json={"full_text": "Doanh thu 5 tỷ VND."})
    run_b_id = client.post(
        f"/api/v1/workspaces/{ws_b['ws_id']}/verification/runs",
        json={"draft_document_id": draft_b["doc_id"], "reference_document_ids": [ref_b["doc_id"]]},
        headers=auth_headers(u_b),
    ).get_json()["data"]["id"]

    with get_db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM workspaces WHERE id = ?", (ws_a["ws_id"],))
        assert cur.execute("PRAGMA foreign_key_check").fetchall() == []
        for tbl in ("verification_runs", "document_claims", "claim_evidences", "evidence_units", "evidence_units_fts", "audit_log"):
            assert cur.execute(f"SELECT count(*) FROM {tbl} WHERE workspace_id = ?", (ws_a["ws_id"],)).fetchone()[0] == 0

    assert client.get(
        f"/api/v1/workspaces/{ws_b['ws_id']}/verification/runs/{run_b_id}",
        headers=auth_headers(u_b),
    ).status_code == 200


def test_t3_r1_r4_malformed_injection_across_roles_and_locked_versions(client):
    """E2E-R1R4-T3-05: viewer invalid review -> 403; SQL-like version -> 400; non-BMP + FTS5 ops -> 201."""
    ws = seed_workspace(roles=["accountant", "viewer"])
    ws_id = ws["ws_id"]
    u_acc, u_view = ws["users"]["accountant"], ws["users"]["viewer"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu đạt 1.200.000 đ."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu đạt 1.200.000 đ."})
    claim_id = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]["claims"][0]["id"]

    # RBAC runs before payload validation -> 403
    assert client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review",
        json={"review_status": "hacked"},
        headers=auth_headers(u_view),
    ).status_code == 403

    # SQL-injection-like version param -> 400 and table remains intact
    bad_ext = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{ref['doc_id']}/extraction?version=1;DROP TABLE documents",
        headers=auth_headers(u_acc),
    )
    assert bad_ext.status_code == 400
    with get_db_cursor(commit=False) as cur:
        assert cur.execute("SELECT count(*) FROM documents WHERE id = ?", (ref["doc_id"],)).fetchone()[0] == 1

    draft_text = '📊 Doanh thu 1.200.000 đ; "OR" *'
    r_op = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={
            "draft_document_id": draft["doc_id"],
            "reference_document_ids": [ref["doc_id"]],
            "draft_text_override": draft_text,
            "force_rerun": True,
        },
        headers=auth_headers(u_acc),
    )
    assert r_op.status_code == 201
    clm = r_op.get_json()["data"]["claims"][0]
    assert clm["normalized_value"] == 1_200_000.0
    anchor = clm["anchor"]
    assert draft_text[anchor["start"]:anchor["end"]] == clm["claim_text"]


# ===========================================================================
# R1 × R2 Pairwise Tests (5 tests)
# ===========================================================================


def test_t3_r1_r2_locked_source_version_with_multipage_pdf_bbox_focus(client):
    """T3-PAIR-01: Locked ref v1 (page 2 BBox) vs v2 -> API locked snapshot + WorkslopNav BBox normalization."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    pdf_ref = seed_document(
        ws_id,
        filename="ref_2p.pdf",
        file_bytes=make_pdf_bytes(["Trang 1", "Trang 2: Doanh thu 80.000.000 VND"]),
        mime_type="application/pdf",
        page_count=2,
        total_amount=80_000_000.0,
        raw_json={
            "pages": [
                {"page": 1, "text": "Trang 1"},
                {"page": 2, "text": "Doanh thu Q1/2026 đạt 80.000.000 VND."},
            ],
            "entities_bbox": {"total_amount": {"page": 2, "bbox": [100, 200, 400, 250]}},
        },
    )
    draft = seed_document(
        ws_id,
        filename="draft.pdf",
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 95.000.000 VND."},
    )

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [pdf_ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201
    run_data = run_resp.get_json()["data"]
    run_id = run_data["id"]
    claim = run_data["claims"][0]
    assert claim["verdict"] == "Contradicted"

    # Mutate ref to v2
    add_extraction_version(
        pdf_ref["doc_id"],
        version=2,
        is_current=1,
        total_amount=95_000_000.0,
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 95.000.000 VND."},
    )

    src_data = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{pdf_ref['doc_id']}",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    assert src_data["source_version"] == 1
    assert src_data["is_locked_version"] is True

    ext_v1 = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{pdf_ref['doc_id']}/extraction?version=1",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    assert ext_v1["is_locked_version"] is True
    assert ext_v1["extraction"]["total_amount"] == 80_000_000.0

    # Real preview page 1 (0-indexed for page 2)
    prev = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{pdf_ref['doc_id']}/preview?page=1",
        headers=auth_headers(u_acc),
    )
    assert prev.status_code == 200
    assert prev.headers.get("X-Total-Pages") == "2"

    # Feed real API bbox locator from evidence_units into real WorkslopNav
    bbox_units = [u for u in src_data["evidence_units"] if u["locator"].get("kind") == "bbox"]
    assert bbox_units, f"Expected bbox locator in locked evidence_units, got {src_data['evidence_units']}"
    _eval_workslop_nav_with_api_payload(
        """
        const norm = nav.normalizeBBoxLocator(payload.locator, 1);
        assert.equal(norm.kind, 'bbox');
        assert.equal(norm.page, 2);
        assert.deepEqual(norm.bbox_0_1000, [100, 200, 400, 250]);
        """,
        {"locator": bbox_units[0]["locator"]},
    )


def test_t3_r1_r2_claim_review_confirmed_with_knowledge_table_cell_nav(client):
    """T3-PAIR-02: Knowledge table cell locator from API + claim review persistence."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(
        ws_id,
        filename="bctc_tbl.docx",
        doc_type="docx_knowledge",
        raw_json={
            "tables": [
                {"table_id": "table_1", "rows": [["Chỉ tiêu", "Q1"], ["Doanh thu", "8,2 tỷ VND"]]}
            ]
        },
    )
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu đạt 9,0 tỷ VND."})

    run_data = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    claim = run_data["claims"][0]
    assert claim["verdict"] == "Contradicted"
    ev = claim["evidences"][0]
    assert ev["locator"]["kind"] == "table_cell"
    assert ev["locator"]["table_id"] == "table_1"

    rev = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claim['id']}/review",
        json={"review_status": "confirmed", "review_note": "Khớp bảng Q1"},
        headers=auth_headers(u_acc),
    )
    assert rev.status_code == 200
    assert rev.get_json()["data"]["review_status"] == "confirmed"


def test_t3_r1_r2_unverified_needs_edit_with_non_bmp_utf16_span(client):
    """T3-PAIR-03: Non-BMP page_text anchor from backend maps 1:1 to WorkslopNav UTF-16 slice + needs_edit."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    page1 = "📌 Ghi chú: Tỷ lệ 12%"
    ref = seed_document(ws_id, filename="other.pdf", raw_json={"full_text": "Doanh thu Q1 đạt 8 tỷ VND."})
    draft = seed_document(
        ws_id,
        filename="memo.pdf",
        raw_json={"pages": [{"page": 1, "text": page1}], "full_text": page1},
    )

    run_data = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={
            "draft_document_id": draft["doc_id"],
            "reference_document_ids": [ref["doc_id"]],
            "draft_text_override": page1,
        },
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    claim = run_data["claims"][0]
    assert claim["verdict"] == "Unverified"
    anchor = claim["anchor"]
    expected_slice = page1[anchor["start"]:anchor["end"]]
    assert expected_slice == claim["claim_text"]

    _eval_workslop_nav_with_api_payload(
        """
        const sliced = nav.sliceByCodePoints(payload.text, payload.start, payload.end);
        assert.equal(sliced, payload.expected);
        """,
        {"text": page1, "start": anchor["start"], "end": anchor["end"], "expected": expected_slice},
    )

    rev = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claim['id']}/review",
        json={"review_status": "needs_edit", "review_note": "Bổ sung nguồn cho tỷ lệ 12%"},
        headers=auth_headers(u_acc),
    )
    assert rev.status_code == 200
    assert rev.get_json()["data"]["review_status"] == "needs_edit"


def test_t3_r1_r2_deeplink_query_params_autofocus_and_inspector_init(client):
    """T3-PAIR-05: SSR deep-link query params -> JS inspector init loads run and selects claim."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    run_data = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    run_id = run_data["id"]
    claim_id = run_data["claims"][0]["id"]
    evidence_id = run_data["claims"][0]["evidences"][0]["id"]

    html = client.get(
        f"/workspaces/{ws_id}/documents/{draft['doc_id']}/inspector"
        f"?run_id={run_id}&claim_id={claim_id}&evidence_id={evidence_id}",
        headers=auth_headers(u_acc),
    ).get_data(as_text=True)
    soup = parse_html(html)
    assert soup.select_one("#workslop-guard-panel") is not None
    assert run_id in html and claim_id in html and evidence_id in html

    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T3-JS-01")


def test_t3_r1_r2_inspector_js_full_lifecycle_and_pagination_fallback():
    """T3-JS-01 & T3-JS-02: Full inspector.js VM integration for multi-page preview + 404 fallback + review."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T3-JS-")


# ===========================================================================
# R2 × R4 & R3 × R4 Pairwise Tests (2 tests)
# ===========================================================================


def test_t3_r2_r4_rbac_tenant_isolation_with_missing_geometry_excerpt_fallback(client):
    """T3-PAIR-04: Missing-geometry field claim obeys viewer read / 403 mutation & cross-tenant isolation."""
    ws_a = seed_workspace(prefix="ws_pair_a", roles=["accountant", "viewer"])
    ws_b = seed_workspace(prefix="ws_pair_b", roles=["accountant"])
    u_acc_a = ws_a["users"]["accountant"]
    u_view_a = ws_a["users"]["viewer"]
    u_acc_b = ws_b["users"]["accountant"]

    ref = seed_document(
        ws_a["ws_id"],
        filename="header_only.pdf",
        raw_json={"fields": {"vendor_name": "Công ty ABC"}, "total_amount": 8_000_000_000.0},
        total_amount=8_000_000_000.0,
    )
    draft = seed_document(ws_a["ws_id"], filename="draft.pdf", raw_json={"full_text": "Tổng thanh toán đạt 8 tỷ VND."})

    run_data = client.post(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc_a),
    ).get_json()["data"]
    run_id = run_data["id"]
    claim = run_data["claims"][0]
    claim_id = claim["id"]

    assert client.get(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs/{run_id}/sources/{ref['doc_id']}",
        headers=auth_headers(u_view_a),
    ).status_code == 200
    assert client.get(
        f"/api/v1/workspaces/{ws_a['ws_id']}/documents/{ref['doc_id']}/extraction?version=1",
        headers=auth_headers(u_view_a),
    ).status_code == 200
    assert client.post(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/claims/{claim_id}/review",
        json={"review_status": "confirmed"},
        headers=auth_headers(u_view_a),
    ).status_code == 403

    assert client.get(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs/{run_id}/sources/{ref['doc_id']}",
        headers=auth_headers(u_acc_b),
    ).status_code == 403
    assert client.get(
        f"/workspaces/{ws_a['ws_id']}/documents/{draft['doc_id']}/inspector",
        headers=auth_headers(u_acc_b),
    ).status_code == 302

    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T1-R2-06")


def test_t3_r3_r4_factbench_offline_isolation_and_storage_db_non_pollution(tmp_path):
    """R3×R4: WorkplaceFactBench-VN mini runs strictly offline with zero mutation to data/app.db or data/storage."""
    assert EVAL_SCRIPT.exists(), f"Missing M3 evaluator script: {EVAL_SCRIPT}"
    before_db = snapshot_prod_db_state()
    storage_root = PROJECT_ROOT / "data" / "storage"
    before_files = sorted(str(p.relative_to(storage_root)) for p in storage_root.rglob("*")) if storage_root.exists() else []

    env = os.environ.copy()
    env.update(
        {
            "OMP_NUM_THREADS": "2",
            "MKL_NUM_THREADS": "2",
            "OPENBLAS_NUM_THREADS": "2",
            "NUMEXPR_NUM_THREADS": "2",
            "PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION": "python",
            "GEMINI_API_KEY": "",
            "HF_HUB_OFFLINE": "1",
        }
    )
    out_file = tmp_path / "r3_r4_eval.json"
    proc = subprocess.run(
        [sys.executable, str(EVAL_SCRIPT), "--split", "all", "--output", str(out_file)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

    after_db = snapshot_prod_db_state()
    after_files = sorted(str(p.relative_to(storage_root)) for p in storage_root.rglob("*")) if storage_root.exists() else []
    assert before_db == after_db, "Production DB was touched by FactBench evaluator"
    assert before_files == after_files, "Production data/storage was modified by FactBench evaluator"
