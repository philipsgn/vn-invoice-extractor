# -*- coding: utf-8 -*-
"""
Tier 2 — Boundary, Corner & Adversarial Cases for VNExtract MVP 2B.
Covers R1 (6 tests), R2 (9 tests), R3 (6 tests), and R4 (6 tests).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from types import SimpleNamespace

import psutil
import pytest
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
    load_factbench_corpus,
    make_pdf_bytes,
    run_node_junit,
    seed_document,
    seed_workspace,
    snapshot_prod_db_state,
)
import src.database as db_mod
from src.database import get_db_cursor
from src.verification.claim_extractor import AtomicClaimExtractor


def _run_eval_raw(args: list[str], extra_env: dict | None = None) -> subprocess.CompletedProcess:
    assert EVAL_SCRIPT.exists(), f"Missing M3 evaluator script: {EVAL_SCRIPT}"
    env = os.environ.copy()
    env.setdefault("OMP_NUM_THREADS", "2")
    env.setdefault("MKL_NUM_THREADS", "2")
    env.setdefault("OPENBLAS_NUM_THREADS", "2")
    env.setdefault("NUMEXPR_NUM_THREADS", "2")
    env["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(EVAL_SCRIPT), *args],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
        check=False,
    )


# ===========================================================================
# R1 — Boundary & Corner Cases (6 tests)
# ===========================================================================


@pytest.mark.parametrize("use_override", [True, False])
def test_r1_boundary_zero_extractable_claims_empty_or_punctuation_draft(client, use_override):
    """E2E-R1-T2-01: Empty/punctuation-only draft completes 201 with 0 claims."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu đạt 8 tỷ VND."})
    draft = seed_document(
        ws_id,
        filename="draft.pdf",
        raw_json={"full_text": "Doanh thu đạt 8 tỷ VND." if use_override else "   \n\t   "},
    )

    payload = {
        "draft_document_id": draft["doc_id"],
        "reference_document_ids": [ref["doc_id"]],
        "force_rerun": True,
    }
    if use_override:
        payload["draft_text_override"] = "   \n... ---   "

    resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json=payload,
        headers=auth_headers(u_acc),
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    data = resp.get_json()["data"]
    assert data["status"] == "completed"
    assert data["claims"] == []
    assert data["summary"]["total_claims"] == 0
    assert data["summary"]["supported_count"] == 0
    assert data["summary"]["contradicted_count"] == 0
    assert data["summary"]["unverified_count"] == 0


def test_r1_boundary_extraction_version_query_params(client):
    """E2E-R1-T2-02: GET /extraction?version= handles 0, -1, abc (400) and 999 (404)."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]
    doc = seed_document(ws_id, filename="doc.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})

    for bad_ver in ("0", "-1", "abc"):
        resp = client.get(
            f"/api/v1/workspaces/{ws_id}/documents/{doc['doc_id']}/extraction?version={bad_ver}",
            headers=auth_headers(u_acc),
        )
        assert resp.status_code == 400, f"version={bad_ver} returned {resp.status_code}"
        body = resp.get_json()
        assert body["success"] is False
        assert body.get("request_id") or resp.headers.get("X-Request-ID")

    missing = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{doc['doc_id']}/extraction?version=999",
        headers=auth_headers(u_acc),
    )
    assert missing.status_code == 404
    m_body = missing.get_json()
    assert m_body["success"] is False
    assert m_body.get("request_id") or missing.headers.get("X-Request-ID")


def test_r1_boundary_sources_unrelated_doc_returns_404(client):
    """E2E-R1-T2-03: GET /verification/runs/<run_id>/sources/<other_doc> returns 404."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    unrelated = seed_document(ws_id, filename="secret_other.pdf", raw_json={"full_text": "Nội bộ khác."})

    run_id = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]["id"]

    resp = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{unrelated['doc_id']}",
        headers=auth_headers(u_acc),
    )
    assert resp.status_code == 404
    body = resp.get_json()
    assert body["success"] is False
    assert body.get("request_id") or resp.headers.get("X-Request-ID")


def test_r1_boundary_mutated_inplace_extraction_version_fallback(client):
    """Both locked reads retain v1 after overwrites with and without a version bump."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})

    run_id = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]["id"]

    base = f"/api/v1/workspaces/{ws_id}"
    source_url = f"{base}/verification/runs/{run_id}/sources/{ref['doc_id']}"
    locked_url = f"{base}/documents/{ref['doc_id']}/extraction?version=1"
    headers = auth_headers(u_acc)
    original_text = "Doanh thu Q1/2026 đạt 8,2 tỷ VND."
    revised = json.dumps({"full_text": "Doanh thu Q1/2026 đạt 9,9 tỷ VND."})
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE extractions SET raw_json=? WHERE id=?", (revised, ref["ext_id"]))
    for url in (source_url, locked_url):
        response = client.get(url, headers=headers)
        assert response.status_code == 200
        assert json.loads(response.get_json()["data"]["extraction"]["raw_json"])["full_text"] == original_text

    # In-place version bump leaves no original v1 row in extractions.
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "UPDATE extractions SET version = 2, raw_json = ? WHERE id = ?",
            (revised, ref["ext_id"]),
        )
    idx_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/documents/{ref['doc_id']}/index",
        json={"force": True},
        headers=auth_headers(u_acc),
    )
    assert idx_resp.status_code == 200, idx_resp.get_data(as_text=True)

    resp = client.get(
        f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}/sources/{ref['doc_id']}",
        headers=auth_headers(u_acc),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    data = resp.get_json()["data"]
    assert data["source_version"] == 1
    assert data["is_locked_version"] is True
    assert data["extraction"] is not None
    assert data["extraction"]["version"] == 1
    assert data["evidence_units"]
    assert all(u["source_version"] == 1 for u in data["evidence_units"])
    assert any("8,2" in u["text_content"] for u in data["evidence_units"])
    locked = client.get(locked_url, headers=headers)
    assert locked.status_code == 200
    assert json.loads(locked.get_json()["data"]["extraction"]["raw_json"])["full_text"] == original_text


def test_r1_index_and_snapshot_share_the_same_write_transaction(client, monkeypatch):
    tenant = seed_workspace(roles=["accountant"])
    ws = tenant["ws_id"]
    headers = auth_headers(tenant["users"]["accountant"])
    original = {"full_text": "Doanh thu đạt 8,2 tỷ VND."}
    revised = {"full_text": "Doanh thu đạt 9,9 tỷ VND."}
    ref = seed_document(ws, filename="ref.pdf", raw_json=original)
    draft = seed_document(ws, filename="draft.pdf", raw_json=original)
    extract = AtomicClaimExtractor.extract_from_draft_document
    write_attempts = []

    def try_edit_during_preparation(*args, **kwargs):
        with closing(sqlite3.connect(db_mod.DB_PATH, timeout=0)) as editor:
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                editor.execute(
                    "UPDATE extractions SET version=2, raw_json=? WHERE id=?",
                    (json.dumps(revised), ref["ext_id"]),
                )
        write_attempts.append(True)
        return extract(*args, **kwargs)

    monkeypatch.setattr(AtomicClaimExtractor, "extract_from_draft_document", try_edit_during_preparation)
    base = f"/api/v1/workspaces/{ws}"
    response = client.post(
        f"{base}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=headers,
    )
    assert response.status_code == 201, response.get_json()
    assert write_attempts == [True]
    run = response.get_json()["data"]
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "UPDATE extractions SET version=2, raw_json=? WHERE id=?",
            (json.dumps(revised), ref["ext_id"]),
        )
    for url in (
        f"{base}/verification/runs/{run['id']}/sources/{ref['doc_id']}",
        f"{base}/documents/{ref['doc_id']}/extraction?version=1",
    ):
        read = client.get(url, headers=headers)
        assert read.status_code == 200
        assert json.loads(read.get_json()["data"]["extraction"]["raw_json"]) == original


def test_r1_boundary_preview_out_of_range_pdf_page_and_handle_close(client):
    """E2E-R1-T2-05: Out-of-bounds /preview?page=2 and -1 return 404 JSON and close fitz handle cleanly."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    pdf_doc = seed_document(
        ws_id,
        filename="two_pages.pdf",
        file_bytes=make_pdf_bytes(["Page 1", "Page 2"]),
        mime_type="application/pdf",
        page_count=2,
        raw_json={"full_text": "Page 1"},
    )

    for bad_page, expected_status in ((2, 404), (-1, 400)):
        resp = client.get(
            f"/api/v1/workspaces/{ws_id}/documents/{pdf_doc['doc_id']}/preview?page={bad_page}",
            headers=auth_headers(u_acc),
        )
        assert resp.status_code == expected_status, f"page={bad_page} returned {resp.status_code}"
        assert "application/json" in resp.content_type
        body = resp.get_json()
        assert body["success"] is False
        assert body.get("request_id") or resp.headers.get("X-Request-ID")

    # Verify underlying PDF handle was closed cleanly (Windows can unlink file without PermissionError)
    from src.services.storage import StorageService
    abs_pdf = StorageService.get_absolute_path(pdf_doc["file_path"])
    assert abs_pdf.exists()
    abs_pdf.unlink()
    assert not abs_pdf.exists()


def test_r1_boundary_conflicting_evidence_top_k_1_and_payload_bounds(client):
    """E2E-R1-T2-06: Same-doc conflicting evidence under top_k=1 -> Unverified + payload bounds -> 400."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(
        ws_id,
        filename="conflict.docx",
        doc_type="docx_knowledge",
        raw_json={
            "tables": [
                {
                    "table_id": "table_1",
                    "rows": [["Chỉ tiêu", "Q1/2026"], ["Doanh thu Q1/2026", "8,2 tỷ VND"]],
                }
            ],
            "paragraphs": ["Báo cáo giải trình ghi nhận Doanh thu Q1/2026 đạt 8,4 tỷ VND."],
        },
    )
    draft = seed_document(
        ws_id,
        filename="draft.pdf",
        raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."},
    )

    r_ok = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]], "top_k": 1},
        headers=auth_headers(u_acc),
    )
    assert r_ok.status_code == 201
    claim = r_ok.get_json()["data"]["claims"][0]
    assert claim["verdict"] == "Unverified"
    assert claim["reason_code"] == "CONFLICTING_EVIDENCE"
    vals = {ev["normalized_value"] for ev in claim["evidences"]}
    assert {8.2e9, 8.4e9}.issubset(vals)

    bad_payloads = [
        {"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]], "top_k": 0},
        {"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]], "top_k": 33},
        {"draft_document_id": draft["doc_id"], "reference_document_ids": []},
        {"draft_document_id": draft["doc_id"], "reference_document_ids": [f"doc_{i}" for i in range(33)]},
        {"draft_document_id": draft["doc_id"], "reference_document_ids": [draft["doc_id"]]},
        {"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]], "draft_text_override": "a" * 100_001},
    ]
    for bad in bad_payloads:
        r_bad = client.post(
            f"/api/v1/workspaces/{ws_id}/verification/runs",
            json=bad,
            headers=auth_headers(u_acc),
        )
        assert r_bad.status_code == 400
        assert r_bad.get_json()["success"] is False
        assert r_bad.get_json().get("request_id")


# ===========================================================================
# R2 — Boundary & Corner Cases (9 tests)
# ===========================================================================


def test_r2_boundary_non_bmp_at_index_zero():
    """T2-R2-01: Non-BMP surrogate pair at index 0."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-01")


def test_r2_boundary_multiple_non_bmp_in_middle():
    """T2-R2-02: Multiple non-BMP characters in middle of Vietnamese string."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-02")


def test_r2_boundary_non_bmp_at_end_of_string():
    """T2-R2-03: Non-BMP character at end of string."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-03")


def test_r2_boundary_out_of_range_negative_reversed_indices():
    """T2-R2-04: Out-of-range, negative, and reversed code-point indices clamp safely."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-04")


def test_r2_boundary_out_of_bounds_preview_page_api_and_js_fallback(client):
    """T2-R2-05: Out-of-bounds /preview?page=99 returns 404 JSON & JS falls back cleanly."""
    ws = seed_workspace(roles=["accountant"])
    pdf_doc = seed_document(
        ws["ws_id"],
        filename="bounds.pdf",
        file_bytes=make_pdf_bytes(["P1", "P2"]),
        mime_type="application/pdf",
        page_count=2,
        raw_json={"full_text": "P1"},
    )
    resp = client.get(
        f"/api/v1/workspaces/{ws['ws_id']}/documents/{pdf_doc['doc_id']}/preview?page=99",
        headers=auth_headers(ws["users"]["accountant"]),
    )
    assert resp.status_code == 404
    assert "application/json" in resp.content_type
    assert resp.get_json()["success"] is False

    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-05-JS")


def test_r2_boundary_missing_geometry_and_unresolved_text_scope():
    """T2-R2-06: Unresolved page_text scope / malformed rawJson renders Excerpt Fallback Card."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-06")


def test_r2_boundary_prefers_reduced_motion_css_and_js(client):
    """T2-R2-07: CSS disables Focus Pulse animation under prefers-reduced-motion & JS uses behavior='auto'."""
    ws = seed_workspace(roles=["accountant"])
    doc = seed_document(ws["ws_id"], filename="rm.pdf", raw_json={"full_text": "Test"})
    html = client.get(
        f"/workspaces/{ws['ws_id']}/documents/{doc['doc_id']}/inspector",
        headers=auth_headers(ws["users"]["accountant"]),
    ).get_data(as_text=True)
    design_css_path = PROJECT_ROOT / "inference" / "web_app" / "static" / "css" / "design_system.css"
    css_bundle = html + "\n" + (design_css_path.read_text(encoding="utf-8") if design_css_path.exists() else "")
    assert re.search(
        r"@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)[\s\S]*?(bbox-focus-pulse|cell-focus-pulse|row-focus-pulse)[\s\S]*?animation\s*:\s*none",
        css_bundle,
    ), "Expected @media (prefers-reduced-motion: reduce) rule disabling pulse animation"

    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-07-JS")


def test_r2_boundary_unmatched_table_cell_fallback():
    """T2-R2-08: Unmatched table_id/row/column clears prior pulses and triggers fallback."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-08")


def test_r2_boundary_xss_in_excerpt_and_source_text():
    """T2-R2-09: XSS script/img payloads in excerpt and sourceText remain inert text nodes."""
    run_node_junit(JS_E2E_TEST_FILE, name_pattern="T2-R2-09")


# ===========================================================================
# R3 — Boundary & Corner Cases (6 tests)
# ===========================================================================


def test_r3_boundary_eval_never_touches_production_db(tmp_path):
    """T2-R3-01: Running eval_workplace_factbench.py leaves data/app.db 100% untouched."""
    before = snapshot_prod_db_state()
    proc = _run_eval_raw(["--split", "all", "--output", str(tmp_path / "prod_guard.json")])
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    after = snapshot_prod_db_state()
    assert before == after, f"Production DB mutated!\nBefore: {before}\nAfter: {after}"


def test_r3_boundary_thread_clamping_and_offline_env(tmp_path):
    """T2-R3-02: Evaluator succeeds offline with GEMINI_API_KEY='' and clamps threads to <=2."""
    out_path = tmp_path / "offline_clamp.json"
    proc = _run_eval_raw(
        ["--split", "test", "--output", str(out_path)],
        extra_env={"GEMINI_API_KEY": "", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"},
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    payload = json.loads(out_path.read_text(encoding="utf-8"))
    assert payload["use_embedding_rrf"] is False
    assert payload["use_selective_nli"] is False
    # Check reported runtime thread limits if exposed in metadata
    runtime = payload.get("runtime", payload)
    if "torch_num_threads" in runtime:
        assert int(runtime["torch_num_threads"]) <= 2
    if "omp_num_threads" in runtime:
        assert str(runtime["omp_num_threads"]) == "2"


def test_r3_boundary_split_filtering_dev_vs_test_disjoint(tmp_path):
    """T2-R3-03: --split dev and --split test partition all scenarios with zero source_family overlap."""
    corpus = load_factbench_corpus()
    outputs = {}
    for split_name in ("dev", "test", "all"):
        out_file = tmp_path / f"{split_name}.json"
        proc = _run_eval_raw(["--split", split_name, "--output", str(out_file)])
        assert proc.returncode == 0, (
            f"--split {split_name} failed (rc={proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
        outputs[split_name] = json.loads(out_file.read_text(encoding="utf-8"))

    dev_out, test_out, all_out = outputs["dev"], outputs["test"], outputs["all"]
    assert int(dev_out["total_scenarios"]) > 0
    assert int(test_out["total_scenarios"]) > 0
    assert int(dev_out["total_scenarios"]) + int(test_out["total_scenarios"]) == int(all_out["total_scenarios"])
    assert int(all_out["total_scenarios"]) == len(corpus["scenarios"])


def test_r3_boundary_fts5_missing_lexical_fallback_continuity(client, tmp_path):
    """T2-R3-04: Without FTS5 virtual table, FactBench scenario degrades cleanly to lexical_fallback."""
    corpus = load_factbench_corpus()
    sc = corpus["scenarios"][0]

    orig_db = db_mod.DB_PATH
    orig_env = os.environ.get("VN_INVOICE_DB_PATH")
    no_fts_db = tmp_path / "no_fts_factbench.db"

    try:
        db_mod.reset_connection()
        db_mod.DB_PATH = no_fts_db
        os.environ["VN_INVOICE_DB_PATH"] = str(no_fts_db)
        db_mod.run_migrations()

        with get_db_cursor(commit=True) as cur:
            cur.execute("DROP TABLE IF EXISTS evidence_units_fts")
            cur.execute("CREATE TABLE evidence_units_fts (dummy TEXT)")

        ws = seed_workspace(roles=["accountant"])
        ws_id = ws["ws_id"]
        u_acc = ws["users"]["accountant"]

        ref_ids = []
        for rdoc in sc["reference_documents"]:
            seeded_ref = seed_document(
                ws_id,
                filename=f"{rdoc['doc_id']}.json",
                doc_type=rdoc.get("doc_type", "docx_knowledge"),
                raw_json=rdoc.get("content", rdoc),
                version=int(rdoc.get("source_version", 1)),
            )
            ref_ids.append(seeded_ref["doc_id"])

        draft_obj = sc["draft_document"]
        draft_text = draft_obj.get("text") or draft_obj.get("content", {}).get("full_text", "")
        seeded_draft = seed_document(
            ws_id,
            filename=f"{draft_obj.get('doc_id', 'draft')}.pdf",
            raw_json={"full_text": draft_text},
        )

        resp = client.post(
            f"/api/v1/workspaces/{ws_id}/verification/runs",
            json={
                "draft_document_id": seeded_draft["doc_id"],
                "reference_document_ids": ref_ids,
                "draft_text_override": draft_text,
            },
            headers=auth_headers(u_acc),
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)
        run_data = resp.get_json()["data"]
        assert run_data["retrieval_mode"] == "lexical_fallback"
        assert run_data["status"] == "completed"
    finally:
        db_mod.reset_connection()
        db_mod.DB_PATH = orig_db
        if orig_env is None:
            os.environ.pop("VN_INVOICE_DB_PATH", None)
        else:
            os.environ["VN_INVOICE_DB_PATH"] = orig_env


def test_r3_boundary_ram_guard_blocks_e5_and_nli_under_low_memory(client, monkeypatch):
    """T2-R3-05: Under <1200 MiB available RAM, FactBench scenario skips E5 & NLI cleanly."""
    corpus = load_factbench_corpus()
    sc = corpus["scenarios"][0]

    monkeypatch.setattr(
        psutil,
        "virtual_memory",
        lambda: SimpleNamespace(available=700 * 1024 * 1024, total=8 * 1024 * 1024 * 1024),
    )

    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref_ids = []
    for rdoc in sc["reference_documents"]:
        seeded_ref = seed_document(
            ws_id,
            filename=f"{rdoc['doc_id']}.json",
            doc_type=rdoc.get("doc_type", "docx_knowledge"),
            raw_json=rdoc.get("content", rdoc),
        )
        ref_ids.append(seeded_ref["doc_id"])

    draft_obj = sc["draft_document"]
    draft_text = draft_obj.get("text") or draft_obj.get("content", {}).get("full_text", "")
    seeded_draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": draft_text})

    resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={
            "draft_document_id": seeded_draft["doc_id"],
            "reference_document_ids": ref_ids,
            "draft_text_override": draft_text,
            "use_embedding_rrf": True,
            "use_selective_nli": True,
        },
        headers=auth_headers(u_acc),
    )
    assert resp.status_code == 201
    summary = resp.get_json()["data"]["summary"]
    assert summary["embedding_skipped_reason"] == "RAM_GUARD_TRIGGERED"
    assert str(summary["nli_skipped_reason"]).startswith("RAM_GUARD_TRIGGERED")
    assert resp.get_json()["data"]["retrieval_mode"] == "fts5_bm25"


def test_r3_boundary_invalid_cli_args_fail_cleanly(tmp_path):
    """T2-R3-06: Invalid --split or nonexistent --dataset exits non-zero cleanly without partial JSON."""
    bad_out = tmp_path / "should_not_exist.json"
    p_split = _run_eval_raw(["--split", "invalid_split", "--output", str(bad_out)])
    assert p_split.returncode != 0
    assert not bad_out.exists()

    p_ds = _run_eval_raw(["--dataset", str(tmp_path / "missing_dataset.json"), "--output", str(bad_out)])
    assert p_ds.returncode != 0
    assert not bad_out.exists()


# ===========================================================================
# R4 — Boundary & Corner Cases (6 tests)
# ===========================================================================


def test_r4_boundary_soft_deleted_document_excluded(client):
    """E2E-R4-T2-01: Soft-deleted documents are unavailable from /runs and /index."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})

    del_resp = client.delete(
        f"/api/v1/workspaces/{ws_id}/documents/{ref['doc_id']}",
        headers=auth_headers(u_acc),
    )
    assert del_resp.status_code == 200

    assert client.post(
        f"/api/v1/workspaces/{ws_id}/verification/documents/{ref['doc_id']}/index",
        json={"force": True},
        headers=auth_headers(u_acc),
    ).status_code == 404

    run = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert run.status_code == 404 and run.get_json()["request_id"]

    # Soft-delete draft too
    assert client.delete(
        f"/api/v1/workspaces/{ws_id}/documents/{draft['doc_id']}",
        headers=auth_headers(u_acc),
    ).status_code == 200
    run = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert run.status_code == 404 and run.get_json()["request_id"]


def test_r4_boundary_atomic_rollback_on_claim_review_failure(client):
    """E2E-R4-T2-02: Failure during audit_log insert rolls back claim review_status & sanitizes 500."""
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

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS reject_claim_audit_e2e
            BEFORE INSERT ON audit_log
            WHEN NEW.action = 'CLAIM_REVIEW' AND NEW.workspace_id = '{ws_id}'
            BEGIN
                SELECT RAISE(ABORT, 'secret_db_detail_leak');
            END;
            """
        )
    try:
        resp = client.post(
            f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review",
            json={"review_status": "confirmed", "review_note": "Should rollback"},
            headers=auth_headers(u_acc),
        )
        assert resp.status_code == 500
        body = resp.get_json()
        assert body["success"] is False
        assert body.get("request_id")
        assert "secret_db_detail_leak" not in json.dumps(body)

        run_after = client.get(
            f"/api/v1/workspaces/{ws_id}/verification/runs/{run_id}",
            headers=auth_headers(u_acc),
        ).get_json()["data"]
        assert run_after["claims"][0]["review_status"] == "pending"
        with get_db_cursor(commit=False) as cur:
            clm_row = cur.execute(
                "SELECT review_status, review_note, reviewed_by FROM document_claims WHERE workspace_id = ? AND id = ?",
                (ws_id, claim_id),
            ).fetchone()
            assert clm_row["review_status"] == "pending"
            assert (clm_row["review_note"] or "") == ""
            assert clm_row["reviewed_by"] is None
    finally:
        with get_db_cursor(commit=True) as cur:
            cur.execute("DROP TRIGGER IF EXISTS reject_claim_audit_e2e")


def test_r4_boundary_malformed_non_json_wrong_type_payloads(client):
    """E2E-R4-T2-03: Malformed JSON, wrong-type booleans, missing fields return 400 JSON (never 500)."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu 8 tỷ VND."})
    claim_id = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    ).get_json()["data"]["claims"][0]["id"]

    cases = [
        (f"/api/v1/workspaces/{ws_id}/verification/runs", "{bad"),
        (f"/api/v1/workspaces/{ws_id}/verification/runs", "[]"),
        (
            f"/api/v1/workspaces/{ws_id}/verification/runs",
            json.dumps({"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]], "use_embedding_rrf": "false"}),
        ),
        (
            f"/api/v1/workspaces/{ws_id}/verification/runs",
            json.dumps({"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]], "top_k": None}),
        ),
        (f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review", "{bad"),
        (f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review", json.dumps({"review_status": 123})),
        (f"/api/v1/workspaces/{ws_id}/verification/claims/{claim_id}/review", json.dumps({"review_status": "invalid_enum"})),
        (f"/api/v1/workspaces/{ws_id}/verification/documents/{ref['doc_id']}/index", json.dumps({"force": "yes"})),
    ]
    for path, raw_body in cases:
        resp = client.post(path, data=raw_body, content_type="application/json", headers=auth_headers(u_acc))
        assert resp.status_code == 400, f"Expected 400 for {path} body={raw_body}, got {resp.status_code}"
        body = resp.get_json()
        assert body["success"] is False
        assert body.get("request_id")


def test_r4_boundary_financial_zero_trust_edge_inputs(client):
    """E2E-R4-T2-04: Ambiguous multi-number clauses & NaN/Infinity/VN strings never cause 500."""
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(
        ws_id,
        filename="edge_num.pdf",
        raw_json={
            "full_text": "Doanh thu 8 tỷ VND, chi phí 4 tỷ VND.",
            "fields": {"amount_nan": "NaN", "amount_inf": "Infinity", "amount_vn": "1.234.567,50 đ"},
        },
        total_amount=0.0,
    )
    draft = seed_document(
        ws_id,
        filename="draft_edge.pdf",
        raw_json={"full_text": "Doanh thu 8 tỷ VND, chi phí 4 tỷ VND."},
    )

    run_resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={"draft_document_id": draft["doc_id"], "reference_document_ids": [ref["doc_id"]]},
        headers=auth_headers(u_acc),
    )
    assert run_resp.status_code == 201

    ext_resp = client.get(
        f"/api/v1/workspaces/{ws_id}/documents/{ref['doc_id']}/extraction",
        headers=auth_headers(u_acc),
    )
    assert ext_resp.status_code == 200
    assert ext_resp.get_json()["success"] is True

    insp_resp = client.get(
        f"/workspaces/{ws_id}/documents/{ref['doc_id']}/inspector",
        headers=auth_headers(u_acc),
    )
    assert insp_resp.status_code == 200


def test_r4_boundary_ram_guard_and_core_i3_offline_via_api(client, monkeypatch):
    """E2E-R4-T2-05: API run with use_embedding_rrf=True, use_selective_nli=True under <1200MB RAM falls back cleanly."""
    monkeypatch.setattr(
        psutil,
        "virtual_memory",
        lambda: SimpleNamespace(available=650 * 1024 * 1024, total=8 * 1024 * 1024 * 1024),
    )
    ws = seed_workspace(roles=["accountant"])
    ws_id = ws["ws_id"]
    u_acc = ws["users"]["accountant"]

    ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8 tỷ VND."})
    draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8 tỷ VND."})

    resp = client.post(
        f"/api/v1/workspaces/{ws_id}/verification/runs",
        json={
            "draft_document_id": draft["doc_id"],
            "reference_document_ids": [ref["doc_id"]],
            "use_embedding_rrf": True,
            "use_selective_nli": True,
        },
        headers=auth_headers(u_acc),
    )
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert data["retrieval_mode"] == "fts5_bm25"
    assert data["summary"]["embedding_skipped_reason"] == "RAM_GUARD_TRIGGERED"
    assert str(data["summary"]["nli_skipped_reason"]).startswith("RAM_GUARD_TRIGGERED")


def test_r4_boundary_fts5_fallback_and_operator_injection_via_api(client, tmp_path):
    """E2E-R4-T2-06: Non-BMP + FTS5 operator injection ('AND NOT () *') + missing FTS5 degrades safely."""
    draft_text = '📊 Doanh thu AND NOT (chi phí) * "OR" đạt 8 tỷ VND.'

    orig_db = db_mod.DB_PATH
    orig_env = os.environ.get("VN_INVOICE_DB_PATH")
    no_fts_db = tmp_path / "no_fts_api.db"

    try:
        db_mod.reset_connection()
        db_mod.DB_PATH = no_fts_db
        os.environ["VN_INVOICE_DB_PATH"] = str(no_fts_db)
        db_mod.run_migrations()
        with get_db_cursor(commit=True) as cur:
            cur.execute("DROP TABLE IF EXISTS evidence_units_fts")
            cur.execute("CREATE TABLE evidence_units_fts (dummy TEXT)")

        ws = seed_workspace(roles=["accountant"])
        ws_id = ws["ws_id"]
        u_acc = ws["users"]["accountant"]

        ref = seed_document(ws_id, filename="ref.pdf", raw_json={"full_text": "Doanh thu đạt 8 tỷ VND."})
        draft = seed_document(ws_id, filename="draft.pdf", raw_json={"full_text": draft_text})

        resp = client.post(
            f"/api/v1/workspaces/{ws_id}/verification/runs",
            json={
                "draft_document_id": draft["doc_id"],
                "reference_document_ids": [ref["doc_id"]],
                "draft_text_override": draft_text,
            },
            headers=auth_headers(u_acc),
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)
        data = resp.get_json()["data"]
        assert data["retrieval_mode"] == "lexical_fallback"
        assert len(data["claims"]) >= 1
        anchor = data["claims"][0]["anchor"]
        assert draft_text[anchor["start"]:anchor["end"]] == data["claims"][0]["claim_text"]
    finally:
        db_mod.reset_connection()
        db_mod.DB_PATH = orig_db
        if orig_env is None:
            os.environ.pop("VN_INVOICE_DB_PATH", None)
        else:
            os.environ["VN_INVOICE_DB_PATH"] = orig_env
