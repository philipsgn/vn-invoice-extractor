# -*- coding: utf-8 -*-
"""
Tier 1 — Core Functional Opaque-Box Contracts for VNExtract MVP 2B.
Covers R1 (6 tests), R2 (7 tests), R3 (6 tests), and R4 (5 tests).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

_TESTS_DIR = str(Path(__file__).resolve().parent.parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from e2e_mvp2b.helpers import (
    EVAL_SCRIPT,
    FACTBENCH_DIR,
    JS_E2E_TEST_FILE,
    PROJECT_ROOT,
    REPORT_MD,
    add_extraction_version,
    auth_headers,
    load_factbench_corpus,
    make_pdf_bytes,
    make_png_bytes,
    parse_html,
    run_node_junit,
    seed_document,
    seed_workspace,
)
from src.database import get_db_cursor


def _run_eval_cli(output_path: Path, split: str = "all") -> dict:
    assert EVAL_SCRIPT.exists(), f"Missing M3 evaluator script: {EVAL_SCRIPT}"
    env = os.environ.copy()
    env.setdefault("OMP_NUM_THREADS", "2")
    env.setdefault("MKL_NUM_THREADS", "2")
    env.setdefault("OPENBLAS_NUM_THREADS", "2")
    env.setdefault("NUMEXPR_NUM_THREADS", "2")
    env["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"

    proc = subprocess.run(
        [sys.executable, str(EVAL_SCRIPT), "--split", split, "--output", str(output_path)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, (
        f"eval_workplace_factbench.py failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert output_path.exists(), f"Evaluator did not create output JSON: {output_path}"
    return json.loads(output_path.read_text(encoding="utf-8"))


# ===========================================================================
# R1 — Split-View Inspector & Workslop Guard API (6 tests)
# ===========================================================================


def test_r1_create_run_and_inspect_three_verdicts(client):
    """E2E-R1-T1-01: POST /runs + GET /runs/<run_id> returns Supported, Contradicted, Unverified."""
    ws = seed_workspace(roles=["accountant", "viewer"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(
        ws_id,
        filename="bctc_q1.docx",
        doc_type="docx_knowledge",
        raw_json={
            "tables": [
                {
                    "table_id": "table_1",
                    "rows": [
                        ["Chỉ tiêu", "Q1/2026"],
                        ["Doanh thu thuần", "8,2 tỷ VND"],
                        ["Lợi nhuận sau thuế", "1,5 tỷ VND"],
                    ],
                }
            ]
        },
    )
    draft = seed_document(
        ws_id,
        filename="tom_tat_q1.pdf",
        doc_type="pdf_knowledge",
        raw_json={
            "full_text": (
                "Doanh thu thuần Q1/2026 đạt 8,2 tỷ VND. "
                "Lợi nhuận sau thuế Q1/2026 đạt 2,8 tỷ VND. "
                "Chi phí marketing châu Âu đạt 400 triệu VND."
            )
        },
    )

    create_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert create_resp.status_code == 201, create_resp.get_data(as_text=True)
    created = create_resp.get_json()
    assert created["success"] is True
    assert created["request_id"]
    run_id = created["data"]["id"]
    assert created["data"]["status"] == "completed"
    assert created["data"]["summary"]["total_claims"] == 3
    assert created["data"]["summary"]["supported_count"] == 1
    assert created["data"]["summary"]["contradicted_count"] == 1
    assert created["data"]["summary"]["unverified_count"] == 1

    get_resp = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}",
        headers=auth_headers(u_acc),
    )
    assert get_resp.status_code == 200
    run_obj = get_resp.get_json()["data"]
    claims = run_obj["claims"]
    assert [c["ordinal"] for c in claims] == [1, 2, 3]
    assert [c["verdict"] for c in claims] == ["Supported", "Contradicted", "Unverified"]
    for c in claims:
        assert c["severity"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
        assert c["reason_code"]
        assert c["explanation"]
        assert c["review_status"] == "pending"
        assert isinstance(c["anchor"], dict)
    for grounded in claims[:2]:
        assert grounded["evidences"], f"Expected grounded evidence for {grounded['verdict']}"
        ev = grounded["evidences"][0]
        assert ev["source_document_id"] == ref["doc_id"]
        assert ev["source_version"] == 1
        assert isinstance(ev["locator"], dict)
        assert ev["excerpt"]

    list_resp = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs?draft_document_id={draft['doc_id']}",
        headers=auth_headers(u_acc),
    )
    assert list_resp.status_code == 200
    list_data = list_resp.get_json()["data"]
    assert list_data["count"] >= 1
    assert any(item["id"] == run_id for item in list_data["items"])


def test_r1_inspector_html_route_and_deeplink_context(client):
    """E2E-R1-T1-02: Inspector HTML route forwards run_id, version, claim_id, evidence_id."""
    ws = seed_workspace(roles=["accountant", "viewer"])
    ws_id = ws["ws_id"]
    u_acc, u_view = ws["users"]["accountant"], ws["users"]["viewer"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201
    run_data = run_resp.get_json()["data"]
    run_id = run_data["id"]
    claim_id = run_data["claims"][0]["id"]
    evidence_id = run_data["claims"][0]["evidences"][0]["id"]

    for uid in (u_acc, u_view):
        resp = client.get(
            f"/workspaces/{ws_id}/documents/{draft['doc_id']}/inspector"
            f"?run_id={run_id}&version=1&claim_id={claim_id}&evidence_id={evidence_id}",
            headers=auth_headers(uid),
        )
        assert resp.status_code == 200
        assert "text/html" in resp.content_type
        html = resp.get_data(as_text=True)
        soup = parse_html(html)

        assert soup.select_one("#workslop-guard-panel") is not None
        assert soup.select_one("#dynamic-bbox-svg") is not None
        assert soup.select_one("#active-doc-img") is not None
        assert soup.select_one("#line-items-tbody") is not None
        assert "evidence_navigation.js" in html
        assert "inspector.js" in html

        assert run_id in html
        assert claim_id in html
        assert evidence_id in html
        assert "INSPECTOR_RUN_ID" in html
        assert "INSPECTOR_LOCKED_VERSION" in html
        assert "INSPECTOR_CLAIM_ID" in html
        assert "INSPECTOR_EVIDENCE_ID" in html

        panel_text = soup.select_one("#workslop-guard-panel").get_text()
        assert not re.search(r"[\U0001F300-\U0001FAFF]", panel_text), "Workslop panel must not contain emojis"


def test_r1_claim_review_lifecycle_and_audit_persistence(client):
    """E2E-R1-T1-03: Review transitions confirmed -> needs_edit -> dismissed -> pending + audit_log."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    run_data = run_resp.get_json()["data"]
    run_id = run_data["id"]
    claim_id = run_data["claims"][0]["id"]

    transitions = [
        ("confirmed", "Khớp BCTC Q1"),
        ("needs_edit", "Cần chỉnh số liệu"),
        ("dismissed", "Bỏ qua cảnh báo"),
        ("pending", ""),
    ]
    for status, note in transitions:
        rev_resp = client.post(
            f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review",
            json={"review_status": status, "review_note": note},
            headers=auth_headers(u_acc),
        )
        assert rev_resp.status_code == 200, rev_resp.get_data(as_text=True)
        body = rev_resp.get_json()
        assert body["success"] is True
        assert body["data"]["review_status"] == status
        assert body["data"]["review_note"] == note
        assert body["data"]["reviewed_by"] == u_acc
        assert body["data"]["reviewed_at"]

    after_get = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    assert after_get["claims"][0]["review_status"] == "pending"
    assert after_get["claims"][0]["review_note"] == ""

    with get_db_cursor(commit=False) as cur:
        audit_count = cur.execute(
            """
            SELECT count(*) FROM audit_log
            WHERE workspace_id = ? AND action = 'CLAIM_REVIEW' AND entity_id = ?
            """,
            (ws_id, claim_id),
        ).fetchone()[0]
    assert audit_count == 4


def test_r1_locked_source_version_preservation_across_upgrades(client):
    """E2E-R1-T1-04: Run locks ref v1 even after ref v2 is created and indexed."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(
        ws_id,
        filename="bctc.pdf",
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."},
        total_amount=8_200_000_000.0,
    )
    draft = seed_document(
        ws_id,
        filename="memo.pdf",
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."},
    )

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201
    run_id = run_resp.get_json()["data"]["id"]

    # Upgrade ref to version 2 and index v2
    add_extraction_version(
        ref["doc_id"],
        version=2,
        is_current=1,
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 9,0 tỷ VND."},
        total_amount=9_000_000_000.0,
    )
    idx_v2 = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/documents/{ref['doc_id']}/index",
        json={"force": True},
        headers=auth_headers(u_acc),
    )
    assert idx_v2.status_code == 200
    assert idx_v2.get_json()["data"]["source_version"] == 2

    # Locked run still points to v1
    locked_run = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    assert locked_run["reference_manifest"][0]["source_version"] == 1
    assert locked_run["claims"][0]["verdict"] == "Supported"
    assert locked_run["claims"][0]["evidences"][0]["source_version"] == 1
    assert locked_run["claims"][0]["evidences"][0]["normalized_value"] == 8.2e9

    # Locked source endpoint returns v1 snapshot while document.current_version is 2
    src_resp = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{ref['doc_id']}",
        headers=auth_headers(u_acc),
    )
    assert src_resp.status_code == 200, src_resp.get_data(as_text=True)
    src_data = src_resp.get_json()["data"]
    assert src_data["source_version"] == 1
    assert src_data["is_locked_version"] is True
    assert src_data["role"] == "reference"
    assert src_data["document"]["current_version"] == 2
    assert src_data["extraction"]["version"] == 1
    assert src_data["evidence_units"]
    assert all(u["source_version"] == 1 for u in src_data["evidence_units"])

    # Extraction ?version=1 vs default (current v2)
    ext_v1_resp = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{ref['doc_id']}/extraction?version=1",
        headers=auth_headers(u_acc),
    )
    assert ext_v1_resp.status_code == 200
    ext_v1 = ext_v1_resp.get_json()["data"]
    assert ext_v1["is_locked_version"] is True
    assert ext_v1["requested_version"] == 1
    assert ext_v1["extraction"]["version"] == 1

    ext_cur_resp = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{ref['doc_id']}/extraction",
        headers=auth_headers(u_acc),
    )
    assert ext_cur_resp.status_code == 200
    ext_cur = ext_cur_resp.get_json()["data"]
    assert ext_cur["is_locked_version"] is False
    assert ext_cur["extraction"]["version"] == 2


def test_r1_idempotent_replay_force_rerun_and_snapshot_lock(client):
    """E2E-R1-T1-05: Idempotent replay returns 200, force_rerun=True returns 201, locked v1 blocks overwrite."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})

    payload = {"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]}
    r1 = client.post(f"/api/v1/workspaces/{ws_id}/verification/runs", json=payload, headers=auth_headers(u_acc))
    assert r1.status_code == 201
    d1 = r1.get_json()["data"]
    assert d1["idempotent_replay"] is False

    r2 = client.post(f"/api/v1/workspaces/{ws_id}/verification/runs", json=payload, headers=auth_headers(u_acc))
    assert r2.status_code == 200
    d2 = r2.get_json()["data"]
    assert d2["idempotent_replay"] is True
    assert d2["id"] == d1["id"]

    idx = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/documents/{ref['doc_id']}/index",
        json={"force": True},
        headers=auth_headers(u_acc),
    )
    assert idx.status_code == 200
    idx_data = idx.get_json()["data"]
    assert idx_data["reindexed"] is False
    assert idx_data["snapshot_locked"] is True

    r3 = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={**payload, "force_rerun": True},
        headers=auth_headers(u_acc),
    )
    assert r3.status_code == 201
    d3 = r3.get_json()["data"]
    assert d3["idempotent_replay"] is False
    assert d3["id"] != d1["id"]


def test_r1_preview_pdf_image_bounds_and_locked_draft_snapshot(client):
    """E2E-R1-T1-06: Multi-page PDF /preview returns PNG + X-Total-Pages + locked draft /sources snapshot."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    pdf_bytes = make_pdf_bytes(["Trang 1: BCTC", "Trang 2: Doanh thu 8.2 ty VND"])
    pdf_doc = seed_document(
        ws_id,
        filename="bctc_2p.pdf",
        file_bytes=pdf_bytes,
        mime_type="application/pdf",
        page_count=2,
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."},
    )
    draft_doc = seed_document(
        ws_id,
        filename="draft.png",
        file_bytes=make_png_bytes(label="Draft"),
        mime_type="image/png",
        page_count=1,
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."},
    )

    p0 = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{pdf_doc['doc_id']}/preview?page=0",
        headers=auth_headers(u_acc),
    )
    p1 = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{pdf_doc['doc_id']}/preview?page=1",
        headers=auth_headers(u_acc),
    )
    assert p0.status_code == 200 and p1.status_code == 200
    assert p0.content_type == "image/png" and p1.content_type == "image/png"
    assert p0.headers.get("X-Total-Pages") == "2"
    assert p0.headers.get("X-Current-Page") == "1"
    assert p1.headers.get("X-Total-Pages") == "2"
    assert p1.headers.get("X-Current-Page") == "2"
    assert p0.data.startswith(b"\x89PNG") and p1.data.startswith(b"\x89PNG")

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft_doc["doc_id"], "reference_document_ids": [pdf_doc["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201
    run_id = run_resp.get_json()["data"]["id"]
    draft_src = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{draft_doc['doc_id']}",
        headers=auth_headers(u_acc),
    )
    assert draft_src.status_code == 200
    ds = draft_src.get_json()["data"]
    assert ds["role"] == "draft"
    assert ds["is_locked_version"] is True
    assert ds["source_version"] == 1


# ===========================================================================
# R2 — Multi-Source Evidence Navigation & Inspector DOM/JS (7 tests)
# ===========================================================================


def test_r2_js_pdf_multipage_preview_and_focus_pulse():
    """T1-R2-01: Node JS E2E for 1-based page -> 0-based preview + SVG 0..1000 Focus Pulse."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T1-R2-01")


def test_r2_js_image_bbox_focus_pulse_and_normalization():
    """T1-R2-02: Node JS E2E for image BBox Focus Pulse and list/dict locator normalization."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T1-R2-02")


def test_r2_js_structured_table_cell_navigation():
    """T1-R2-03: Node JS E2E for DOCX/PDF table_1 cell navigation & header_path display."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T1-R2-03")


def test_r2_js_line_items_table_cell_navigation():
    """T1-R2-04: Node JS E2E for #line-items-tbody cell navigation with data-table-id='line_items'."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T1-R2-04")


def test_r2_js_non_bmp_unicode_utf16_offset_mapping():
    """T1-R2-05: Node JS E2E for codePointToUtf16Index & <mark> highlight on non-BMP page_text."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T1-R2-05")


def test_r2_js_excerpt_fallback_card_when_geometry_missing():
    """T1-R2-06: Node JS E2E for Excerpt Fallback Card when geometry is absent."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T1-R2-06")


def test_r2_ssr_inspector_dom_scripts_and_css_contract(client):
    """T1-R2-07: SSR Inspector HTML has required hooks, script load order, and reduced-motion CSS."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]
    doc = seed_document(ws_id, filename="inv.pdf", raw_json={"full_text": "Doanh thu 1 tỷ VND."})

    resp = client.get(
        f"/workspaces/{ws_id}/documents/{doc['doc_id']}/inspector?run_id=vrun_demo&version=1&claim_id=clm_demo&evidence_id=cev_demo",
        headers=auth_headers(u_acc),
    )
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    soup = parse_html(html)

    svg = soup.select_one("#dynamic-bbox-svg")
    assert svg is not None and svg.get("viewbox", svg.get("viewBox")) == "0 0 1000 1000"
    assert soup.select_one("#workslop-guard-panel") is not None
    assert soup.select_one("#workslop-claims-list") is not None
    assert soup.select_one("#workslop-evidence-detail") is not None
    assert soup.select_one("#kr-tables-container") is not None

    scripts = [s.get("src", "") for s in soup.find_all("script") if s.get("src")]
    nav_idx = next((i for i, src in enumerate(scripts) if "evidence_navigation.js" in src), -1)
    insp_idx = next((i for i, src in enumerate(scripts) if "inspector.js" in src), -1)
    assert nav_idx != -1 and insp_idx != -1, f"Missing required scripts in {scripts}"
    assert nav_idx < insp_idx, "evidence_navigation.js must load before inspector.js"

    design_css_path = PROJECT_ROOT / "inference" / "web_app" / "static" / "css" / "design_system.css"
    css_bundle = html + "\n" + (design_css_path.read_text(encoding="utf-8") if design_css_path.exists() else "")
    assert "prefers-reduced-motion" in css_bundle


# ===========================================================================
# R3 — WorkplaceFactBench-VN mini & RQ1/RQ2 Fast Offline BM25 Eval (6 tests)
# ===========================================================================


def test_r3_dataset_manifest_hash_and_family_split():
    """T1-R3-01: Dataset manifest, SHA-256 hash, zero source_family leakage, and verdict coverage."""
    corpus = load_factbench_corpus()
    manifest = corpus["manifest"]
    scenarios = corpus["scenarios"]

    guide_exists = any((FACTBENCH_DIR / name).exists() for name in ("ANNOTATION_GUIDE.md", "README.md"))
    assert guide_exists, f"Missing ANNOTATION_GUIDE.md or README.md in {FACTBENCH_DIR}"

    assert isinstance(manifest.get("dataset_version"), str) and manifest["dataset_version"].strip()
    assert isinstance(manifest.get("seed"), int)
    dataset_hash = manifest.get("dataset_hash", "")
    assert re.fullmatch(r"[0-9a-f]{64}", str(dataset_hash)), f"Invalid SHA-256 dataset_hash: {dataset_hash!r}"

    # Verify canonical digest matches scenarios.jsonl raw bytes when external, or inline/manifest fallback
    if corpus["scenarios_raw_bytes"] is not None:
        candidates = [hashlib.sha256(corpus["scenarios_raw_bytes"]).hexdigest()]
    else:
        manifest_no_hash = {k: v for k, v in manifest.items() if k != "dataset_hash"}
        candidates = [
            hashlib.sha256(json.dumps(scenarios, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest(),
            hashlib.sha256(json.dumps(manifest_no_hash, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest(),
        ]
    assert dataset_hash in candidates, f"dataset_hash {dataset_hash} does not match dataset corpus digest"

    dev_families = {sc["source_family"] for sc in scenarios if sc.get("split") == "dev"}
    test_families = {sc["source_family"] for sc in scenarios if sc.get("split") == "test"}
    assert dev_families and test_families, "Both dev and test splits must be non-empty"
    assert dev_families.isdisjoint(test_families), f"Source-family leakage between dev and test: {dev_families & test_families}"

    verdict_counts = {"Supported": 0, "Contradicted": 0, "Unverified": 0}
    for sc in scenarios:
        assert sc.get("reference_documents"), f"Scenario {sc.get('scenario_id')} missing reference_documents"
        assert sc.get("gold_claims"), f"Scenario {sc.get('scenario_id')} missing gold_claims"
        for gc in sc["gold_claims"]:
            v = gc["gold_verdict"]
            assert v in verdict_counts, f"Unexpected gold_verdict: {v!r}"
            verdict_counts[v] += 1
    assert all(cnt >= 3 for cnt in verdict_counts.values()), f"Need >=3 claims per verdict, got {verdict_counts}"


def test_r3_eval_cli_fast_offline_bm25_and_rq1_schema(tmp_path):
    """T1-R3-02: Evaluator CLI runs Fast Offline BM25 and emits full RQ1 schema."""
    out = _run_eval_cli(tmp_path / "eval_rq1.json", split="all")
    assert out.get("use_embedding_rrf") is False
    assert out.get("use_selective_nli") is False
    assert "fts5_bm25" in str(out.get("retrieval_mode", ""))

    rq1 = out["rq1"]
    for metric in ("overall_accuracy", "macro_f1", "micro_f1", "localization_accuracy"):
        assert 0.0 <= float(rq1[metric]) <= 1.0

    per_verdict = rq1["per_verdict"]
    f1s = []
    total_support = 0
    for verdict in ("Supported", "Contradicted", "Unverified"):
        entry = per_verdict[verdict]
        for k in ("accuracy", "precision", "recall", "f1"):
            assert 0.0 <= float(entry[k]) <= 1.0
        assert int(entry["support"]) >= 3
        p = float(entry["precision"])
        r = float(entry["recall"])
        f1 = float(entry["f1"])
        expected_f1 = (2.0 * p * r / (p + r)) if (p + r) > 0.0 else 0.0
        assert abs(f1 - expected_f1) <= 1e-4, f"F1 mismatch for {verdict}: {f1} != {expected_f1}"
        f1s.append(f1)
        total_support += int(entry["support"])

    assert abs(float(rq1["macro_f1"]) - (sum(f1s) / 3.0)) <= 1e-4
    assert abs(float(rq1["micro_f1"]) - float(rq1["overall_accuracy"])) <= 1e-4
    assert total_support == int(out["total_claims"])


def test_r3_eval_cli_rq2_timing_and_peak_rss_budget(tmp_path):
    """T1-R3-03: Evaluator CLI reports RQ2 verification + review triage timing and Peak RSS < 2048 MiB."""
    out = _run_eval_cli(tmp_path / "eval_rq2.json", split="all")
    rq2 = out["rq2"]
    total_ms = float(rq2.get("total_verification_ms", rq2.get("total_elapsed_ms", 0.0)))
    mean_ms = float(rq2.get("mean_verification_ms_per_scenario", rq2.get("mean_verification_ms", 0.0)))
    p95_ms = float(rq2.get("p95_verification_ms", 0.0))
    triage_ms = float(rq2.get("review_triage_ms", 0.0))
    peak_rss = float(rq2.get("peak_rss_mb", 0.0))

    assert total_ms > 0.0
    assert mean_ms > 0.0
    assert p95_ms >= mean_ms
    assert triage_ms > 0.0
    assert 0.0 < peak_rss < 2048.0


def test_r3_eval_cli_deterministic_repeatability(tmp_path):
    """T1-R3-04: Repeated --split test invocations yield identical dataset_hash and RQ1 metrics."""
    r1 = _run_eval_cli(tmp_path / "run1.json", split="test")
    r2 = _run_eval_cli(tmp_path / "run2.json", split="test")
    assert r1["dataset_hash"] == r2["dataset_hash"]
    assert r1["rq1"] == r2["rq1"]


def test_r3_eval_locked_source_versions_enforced(tmp_path):
    """T1-R3-05: Every FactBench scenario declares locked source_version >= 1 and eval enforces them."""
    corpus = load_factbench_corpus()
    for sc in corpus["scenarios"]:
        for ref_doc in sc["reference_documents"]:
            assert int(ref_doc["source_version"]) >= 1

    out = _run_eval_cli(tmp_path / "eval_locked.json", split="all")
    assert 0.0 <= float(out["rq1"]["localization_accuracy"]) <= 1.0
    # If per-scenario or locked manifest audit is present, verify all locked source versions >= 1
    for sc_res in out.get("scenarios", []):
        for ref in sc_res.get("reference_manifest", []):
            assert int(ref["source_version"]) >= 1


def _metric_value_in_report(val: float, report_text: str) -> bool:
    """Matches a [0, 1] metric expressed either as decimal (0.90 / 0.9000) or percentage (90% / 90.0%)."""
    candidates = {
        f"{val:.4f}",
        f"{val:.3f}",
        f"{val:.2f}",
        f"{val * 100.0:.2f}%",
        f"{val * 100.0:.1f}%",
        f"{val * 100.0:.2f} %",
        f"{val * 100.0:.1f} %",
    }
    pct = val * 100.0
    if abs(pct - round(pct)) < 1e-6:
        candidates.add(f"{int(round(pct))}%")
        candidates.add(f"{int(round(pct))} %")
    return any(re.search(rf"(?<!\d){re.escape(tok)}", report_text) for tok in candidates)


def test_r3_benchmark_report_synced_with_evaluator(tmp_path):
    """T1-R3-06: WORKPLACE_FACTBENCH_MINI_REPORT.md exists and matches evaluator dataset_hash & metrics."""
    assert REPORT_MD.exists(), f"Missing benchmark report: {REPORT_MD}"
    report_text = REPORT_MD.read_text(encoding="utf-8")
    out = _run_eval_cli(tmp_path / "eval_sync.json", split="all")

    for token in ("Supported", "Contradicted", "Unverified", "Macro-F1", "Micro-F1", "RQ1", "RQ2"):
        assert token in report_text, f"Report missing required section/term: {token}"
    assert "fts5_bm25" in report_text or "Fast Offline BM25" in report_text
    assert out["dataset_hash"][:12] in report_text or out["dataset_hash"] in report_text

    rq1 = out["rq1"]
    rq2 = out["rq2"]
    assert str(out["total_scenarios"]) in report_text
    assert str(out["total_claims"]) in report_text
    for metric_name in ("overall_accuracy", "macro_f1", "micro_f1"):
        val = float(rq1[metric_name])
        assert _metric_value_in_report(val, report_text), (
            f"Report missing evaluator rq1.{metric_name}={val:.4f}"
        )
    assert re.search(r"\d+(?:\.\d+)?\s*ms", report_text), "Report missing numeric RQ2 timing in ms"
    assert re.search(r"\d+(?:\.\d+)?\s*(?:MiB|MB)", report_text, re.IGNORECASE), (
        "Report missing numeric RQ2 Peak RSS in MiB/MB"
    )
    assert any(
        isinstance(rq2.get(k), (int, float)) and float(rq2[k]) > 0.0
        for k in ("p95_verification_ms", "review_triage_ms", "peak_rss_mb")
    )


# ===========================================================================
# R4 — Tenant Isolation, RBAC, WAL/FK, Zero-Trust & No-500 (5 tests)
# ===========================================================================


def test_r4_multi_tenant_isolation_zero_cross_tenant_leakage(client):
    """E2E-R4-T1-01: Member of ws_b cannot access ws_a runs, sources, extractions, or inspector."""
    ws_a = seed_workspace(prefix="ws_a", roles=["accountant"])
    ws_b = seed_workspace(prefix="ws_b", roles=["accountant"])
    u_a = ws_a["users"]["accountant"]
    u_b = ws_b["users"]["accountant"]

    ref_a = seed_document(
        ws_a["ws_id"],
        filename="ref_a.pdf",
        file_bytes=make_pdf_bytes(["Doanh thu bi mat A 8 ty VND"]),
        mime_type="application/pdf",
        page_count=1,
        raw_json={"full_text": "Doanh thu 8 tỷ VND."},
    )
    draft_a = seed_document(ws_a["ws_id"], filename="draft_a.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    draft_b = seed_document(ws_b["ws_id"], filename="draft_b.pdf", raw_json={"full_text": "Doanh thu 5 tỷ VND."})

    run_a = client.post(
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs",
        json={"draft_document_id": draft_a["doc_id"], "reference_document_ids": [ref_a["doc_id"]]},
        headers=auth_headers(u_a),
    ).get_json()["data"]
    run_id = run_a["id"]
    claim_id = run_a["claims"][0]["id"]

    # Direct ws_a endpoints -> 403
    for path in (
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs",
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs/{run_id}",
        f"/api/v1/workspaces/{ws_a['ws_id']}/verification/runs/{run_id}/sources/{ref_a['doc_id']}",
        f"/api/v1/workspaces/{ws_a['ws_id']}/documents/{ref_a['doc_id']}/extraction?version=1",
        f"/api/v1/workspaces/{ws_a['ws_id']}/documents/{ref_a['doc_id']}/preview?page=0",
    ):
        r = client.get(path, headers=auth_headers(u_b))
        assert r.status_code == 403
        assert r.get_json()["success"] is False

    # Mixed foreign IDs under ws_b -> 404
    r_run_mix = client.get(
        f"/api/v1/workspaces/{ws_b['ws_id']}/verification/runs/{run_id}",
        headers=auth_headers(u_b),
    )
    assert r_run_mix.status_code == 404

    r_prev_mix = client.get(
        f"/api/v1/workspaces/{ws_b['ws_id']}/documents/{ref_a['doc_id']}/preview?page=0",
        headers=auth_headers(u_b),
    )
    assert r_prev_mix.status_code == 404

    r_rev_mix = client.post(
        f"/api/v1/workspaces/{ws_b['ws_id']}/verification/claims/{claim_id}/review",
        json={"review_status": "confirmed"},
        headers=auth_headers(u_b),
    )
    assert r_rev_mix.status_code == 404

    # Foreign IDs in POST /runs receive the same response as missing IDs.
    r_cross_ref = client.post(
        f"/api/v1/workspaces/{ws_b['ws_id']}/verification/runs",
        json={"draft_document_id": draft_b["doc_id"], "reference_document_ids": [ref_a["doc_id"]]},
        headers=auth_headers(u_b),
    )
    assert r_cross_ref.status_code == 404

    r_cross_draft = client.post(
        f"/api/v1/workspaces/{ws_b['ws_id']}/verification/runs",
        json={"draft_document_id": draft_a["doc_id"], "reference_document_ids": [draft_b["doc_id"]]},
        headers=auth_headers(u_b),
    )
    assert r_cross_draft.status_code == 404

    # Verify zero DB mutation after rejected cross-tenant mutations
    with get_db_cursor(commit=False) as cur:
        clm_row = cur.execute(
            "SELECT review_status, review_note, reviewed_by FROM document_claims WHERE workspace_id = ? AND id = ?",
            (ws_a["ws_id"], claim_id),
        ).fetchone()
        assert clm_row["review_status"] == "pending"
        assert (clm_row["review_note"] or "") == ""
        assert clm_row["reviewed_by"] is None
        wsb_runs = cur.execute(
            "SELECT count(*) FROM verification_runs WHERE workspace_id = ?",
            (ws_b["ws_id"],),
        ).fetchone()[0]
        assert wsb_runs == 0

    # HTML Inspector -> 302 redirect (no HTML leak)
    r_html = client.get(
        f"/workspaces/{ws_a['ws_id']}/documents/{draft_a['doc_id']}/inspector",
        headers=auth_headers(u_b),
    )
    assert r_html.status_code == 302


def test_r4_rbac_viewer_vs_accountant_enforcement(client):
    """E2E-R4-T1-02: viewer allowed on all 5 read routes, blocked (403) on all 3 mutation routes."""
    ws = seed_workspace(roles=["accountant", "viewer"])
    ws_id = ws["ws_id"]
    u_acc, u_view = ws["users"]["accountant"], ws["users"]["viewer"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})

    run_data = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    run_id = run_data["id"]
    claim_id = run_data["claims"][0]["id"]

    # Viewer reads -> 200
    for path in (
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}",
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{ref['doc_id']}",
        f"/api/v1/workspaces/{ws_id}/documents/{ref['doc_id']}/extraction?version=1",
        f"/workspaces/{ws_id}/documents/{draft['doc_id']}/inspector",
    ):
        assert client.get(path, headers=auth_headers(u_view)).status_code == 200

    # Viewer mutations -> 403
    assert client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]], "force_rerun": True},
        headers=auth_headers(u_view),
    ).status_code == 403
    assert client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review",
        json={"review_status": "confirmed"},
        headers=auth_headers(u_view),
    ).status_code == 403
    assert client.post(
        f"/api/v1/workspaces/{ws_id}/verification/documents/{ref['doc_id']}/index",
        json={"force": True},
        headers=auth_headers(u_view),
    ).status_code == 403

    # Verify claim status remained pending
    after = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}",
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    assert after["claims"][0]["review_status"] == "pending"

    # Accountant mutations -> 200/201
    assert client.post(
        f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review",
        json={"review_status": "confirmed", "review_note": "OK"},
        headers=auth_headers(u_acc),
    ).status_code == 200


def test_r4_auth_guard_when_testing_false(client, monkeypatch):
    """E2E-R4-T1-03: With TESTING=False, forged X-User-ID is rejected (401 API / 302 HTML)."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]
    ref = seed_document(
        ws_id,
        filename="ref.pdf",
        file_bytes=make_pdf_bytes(["Doanh thu 8 ty VND"]),
        mime_type="application/pdf",
        page_count=1,
        raw_json={"full_text": "Doanh thu 8 tỷ VND."},
    )
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    run_data = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]
    run_id = run_data["id"]
    claim_id = run_data["claims"][0]["id"]

    monkeypatch.setitem(client.application.config, "TESTING", False)
    for method, path, body in (
        ("GET", f"/api/v1/workspaces/{ws_id}/verification/runs", None),
        ("GET", f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}", None),
        ("GET", f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{ref['doc_id']}", None),
        ("POST", f"/api/v1/workspaces/{ws_id}/verification/runs", {"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]}),
        ("POST", f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review", {"review_status": "confirmed"}),
        ("POST", f"/api/v1/workspaces/{ws_id}/verification/documents/{ref['doc_id']}/index", {"force": True}),
        ("GET", f"/api/v1/workspaces/{ws_id}/documents/{ref['doc_id']}/extraction", None),
        ("GET", f"/api/v1/workspaces/{ws_id}/documents/{ref['doc_id']}/preview?page=0", None),
    ):
        resp = client.open(path, method=method, json=body, headers=auth_headers(u_acc))
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"

    html_resp = client.get(
        f"/workspaces/{ws_id}/documents/{draft['doc_id']}/inspector",
        headers=auth_headers(u_acc),
    )
    assert html_resp.status_code == 302
    assert "/login" in (html_resp.headers.get("Location") or "")


def test_r4_sqlite_wal_fk_integrity_and_cascade_delete(client):
    """E2E-R4-T1-04: SQLite WAL mode, PRAGMA foreign_keys=1, and cascade delete leave 0 orphans."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})

    resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert resp.status_code == 201

    with get_db_cursor(commit=True) as cur:
        assert cur.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert cur.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert cur.execute("PRAGMA foreign_key_check").fetchall() == []

        cur.execute("DELETE FROM documents WHERE workspace_id = ? AND id = ?", (ws_id, ref["doc_id"]))
        for table, col in (
            ("evidence_units", "document_id"),
            ("evidence_units_fts", "document_id"),
            ("claim_evidences", "source_document_id"),
        ):
            assert cur.execute(
                f"SELECT count(*) FROM {table} WHERE workspace_id = ? AND {col} = ?",
                (ws_id, ref["doc_id"]),
            ).fetchone()[0] == 0
        assert cur.execute("PRAGMA foreign_key_check").fetchall() == []

        cur.execute("DELETE FROM workspaces WHERE id = ?", (ws_id,))
        for table in ("verification_runs", "document_claims"):
            assert cur.execute(f"SELECT count(*) FROM {table} WHERE workspace_id = ?", (ws_id,)).fetchone()[0] == 0
        assert cur.execute("PRAGMA foreign_key_check").fetchall() == []


def test_r4_zero_trust_numeric_normalization_and_no_unhandled_500(client):
    """E2E-R4-T1-05: Vietnamese number normalization & % vs pp detection + clean 400 JSON with request_id."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(
        ws_id,
        filename="ref_num.pdf",
        raw_json={
            "paragraphs": [
                "Chi phí thuê văn phòng đạt 1.250.000 đ.",
                "Doanh thu thuần đạt 8,2 tỷ VND.",
                "Kết quả kinh doanh lỗ 500 triệu.",
                "Biên lợi nhuận tăng 5%.",
            ]
        },
    )
    draft = seed_document(
        ws_id,
        filename="draft_num.pdf",
        raw_json={
            "full_text": (
                "Chi phí thuê văn phòng đạt 1.250.000 đ. "
                "Doanh thu thuần đạt 8,2 tỷ VND. "
                "Kết quả kinh doanh lỗ 500 triệu. "
                "Biên lợi nhuận tăng 5 điểm phần trăm."
            )
        },
    )

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201
    claims = run_resp.get_json()["data"]["claims"]
    assert claims[0]["normalized_value"] == 1_250_000.0
    assert claims[1]["normalized_value"] == 8_200_000_000.0
    assert claims[2]["normalized_value"] == -500_000_000.0
    assert claims[3]["verdict"] == "Contradicted"
    assert claims[3]["reason_code"] == "PERCENT_VS_PP_MISMATCH"
    assert claims[3]["severity"] == "CRITICAL"

    for method, path, data in (
        ("POST", f"/api/v1/workspaces/{ws_id}/verification/runs", "{bad_json"),
        ("POST", f"/api/v1/workspaces/{ws_id}/verification/runs", json.dumps({"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]], "top_k": 999})),
        ("GET", f"/api/v1/workspaces/{ws_id}/documents/{ref['doc_id']}/extraction?version=abc", None),
    ):
        resp = client.open(
            path,
            method=method,
            data=data,
            content_type="application/json" if data is not None else None,
            headers=auth_headers(u_acc),
        )
        assert resp.status_code == 400
        body = resp.get_json()
        assert body["success"] is False
        assert body.get("request_id") or resp.headers.get("X-Request-ID")
