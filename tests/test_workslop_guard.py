# -*- coding: utf-8 -*-
"""
Regression test suite for MVP 2A — SP27AI28 Workslop Guard (ADR-031).
Covers:
- Migration 0009 (evidence_units, verification_runs, document_claims, claim_evidences + FTS5)
- Normalized locators across Image BBox, PDF pages/spans, DOCX tables, and Excel line_items
- AtomicClaimExtractor (Vietnamese numbers, compound clauses, Unicode offsets)
- NumericTableChecker (% vs pp, VND vs USD, sign mismatch, period mismatch, conflicting evidence)
- WorkslopVerificationService (manifest locking, idempotency, tenant isolation, audit_log)
- Flask REST API Blueprint (/api/v1/workspaces/<ws>/verification/*) & RBAC
"""
import json
import os
import sqlite3
import sys
import uuid
from pathlib import Path
import pytest

os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT), str(PROJECT_ROOT / "inference" / "web_app")])

from app import app
from src.database import get_db_cursor
from src.verification.evidence_store import EvidenceStore, parse_vn_numeric_with_unit
from src.verification.claim_extractor import AtomicClaimExtractor
from src.verification.numeric_table_checker import NumericTableChecker
from src.verification.workslop_service import WorkslopVerificationService
from src.verification import evidence_store, workslop_service


def _seed_ws_with_members(prefix: str = "ws_wg"):
    ws_id = f"{prefix}_{uuid.uuid4().hex[:8]}"
    u_acc = f"usr_acc_{uuid.uuid4().hex[:6]}"
    u_view = f"usr_view_{uuid.uuid4().hex[:6]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Accountant', 'accountant')",
            (u_acc, f"{u_acc}@test.vn"),
        )
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Viewer', 'viewer')",
            (u_view, f"{u_view}@test.vn"),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, ws_id, ws_id, u_acc),
        )
        cur.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'accountant')",
            (f"mem_{uuid.uuid4().hex[:8]}", ws_id, u_acc),
        )
        cur.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'viewer')",
            (f"mem_{uuid.uuid4().hex[:8]}", ws_id, u_view),
        )
    return ws_id, u_acc, u_view


def _seed_doc(
    ws_id: str,
    *,
    filename: str,
    doc_type: str = "pdf_knowledge",
    invoice_type: str = "TAI_LIEU_NOI_BO",
    vendor_name: str = "",
    invoice_date: str = "2026-03-31",
    total_amount: float = 0.0,
    raw_json: dict = None,
    line_items: list = None,
):
    doc_id = f"doc_{uuid.uuid4().hex[:8]}"
    ext_id = f"ext_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status)
            VALUES (?, ?, ?, 'dummy', 100, 'application/pdf', ?, ?, 'extracted')
            """,
            (doc_id, ws_id, filename, f"hash_{doc_id}", doc_type),
        )
        cur.execute(
            """
            INSERT INTO extractions (
                id, document_id, version, is_current, engine, invoice_type,
                invoice_date, vendor_name, total_amount, raw_json
            ) VALUES (?, ?, 1, 1, 'test', ?, ?, ?, ?, ?)
            """,
            (
                ext_id, doc_id, invoice_type, invoice_date, vendor_name,
                total_amount, json.dumps(raw_json or {}, ensure_ascii=False),
            ),
        )
        for idx, it in enumerate(line_items or [], start=1):
            cur.execute(
                """
                INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, total_amount, vat_amount)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"li_{uuid.uuid4().hex[:8]}", ext_id, it.get("line_no", idx),
                    it["description"], it.get("unit", "Gói"), it.get("quantity", 1),
                    it.get("unit_price", it["total_amount"]), it["total_amount"], it.get("vat_amount", 0),
                ),
            )
    return doc_id, ext_id


class TestEvidenceStoreAndLocators:
    @pytest.mark.parametrize("delete_workspace", [False, True])
    def test_fts_and_business_cascades(self, delete_workspace):
        ws, acc, _ = _seed_ws_with_members()
        draft, _ = _seed_doc(ws, filename="draft.pdf", raw_json={"full_text": "Doanh thu đạt 8 tỷ VND."})
        ref, _ = _seed_doc(ws, filename="ref.pdf", raw_json={"full_text": "Doanh thu đạt 8 tỷ VND."})
        run = WorkslopVerificationService.run_verification(ws, draft, [ref], created_by=acc)
        assert run["summary"]["supported_count"] == 1
        with get_db_cursor(commit=True) as cur:
            assert cur.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert cur.execute("PRAGMA foreign_key_check").fetchall() == []
            assert cur.execute("SELECT count(*) FROM evidence_units_fts WHERE workspace_id=? AND document_id=?", (ws, ref)).fetchone()[0]
            if delete_workspace:
                cur.execute("DELETE FROM workspaces WHERE id=?", (ws,))
            else:
                cur.execute("DELETE FROM documents WHERE workspace_id=? AND id=?", (ws, ref))
            for table, field in (("evidence_units", "document_id"), ("evidence_units_fts", "document_id"), ("claim_evidences", "source_document_id")):
                assert cur.execute(f"SELECT count(*) FROM {table} WHERE workspace_id=? AND {field}=?", (ws, ref)).fetchone()[0] == 0
            if delete_workspace:
                for table in ("verification_runs", "document_claims"):
                    assert cur.execute(f"SELECT count(*) FROM {table} WHERE workspace_id=?", (ws,)).fetchone()[0] == 0
            assert cur.execute("PRAGMA foreign_key_check").fetchall() == []

    def test_fts_missing_falls_back_to_lexical(self, monkeypatch):
        ws, _, _ = _seed_ws_with_members()
        ref, _ = _seed_doc(ws, filename="ref.pdf", raw_json={"full_text": "Doanh thu đạt 8 tỷ VND."})
        idx = EvidenceStore.index_document(ws, ref)
        original = evidence_store.get_db_cursor

        def unavailable(*, commit=True):
            if not getattr(unavailable, "raised", False):
                unavailable.raised = True
                raise sqlite3.OperationalError("no such module: fts5")
            return original(commit=commit)

        monkeypatch.setattr(evidence_store, "get_db_cursor", unavailable)
        hits, mode = EvidenceStore.search(ws, [idx], "Doanh thu")
        assert mode == "lexical_fallback"
        assert hits and all(hit["document_id"] == ref for hit in hits)

    def test_locked_snapshot_survives_force_reindex_and_new_version(self):
        ws, acc, _ = _seed_ws_with_members()
        draft, _ = _seed_doc(ws, filename="draft.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})
        ref, v1 = _seed_doc(ws, filename="ref.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})
        first = WorkslopVerificationService.run_verification(ws, draft, [ref], created_by=acc)
        with get_db_cursor(commit=True) as cur:
            changed = json.dumps({"full_text": "Doanh thu Q1/2026 đạt 9 tỷ VND."})
            cur.execute("UPDATE extractions SET raw_json=? WHERE id=?", (changed, v1))
        assert EvidenceStore.index_document(ws, ref, force=True)["snapshot_locked"] is True
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE extractions SET is_current=0 WHERE id=?", (v1,))
            cur.execute("""
                INSERT INTO extractions (id, document_id, version, is_current, engine, invoice_type, raw_json)
                VALUES (?, ?, 2, 1, 'test', 'TAI_LIEU_NOI_BO', ?)
            """, (f"{v1}_next", ref, changed))
        assert EvidenceStore.index_document(ws, ref, force=True)["source_version"] == 2
        cached = WorkslopVerificationService.get_run(ws, first["id"])
        assert cached["claims"][0]["evidences"][0]["source_version"] == 1
        assert cached["claims"][0]["evidences"][0]["normalized_value"] == 8.2e9
        hits, _ = EvidenceStore.search(ws, first["reference_manifest"], "Doanh thu Q1/2026 9 tỷ", top_k=1)
        assert hits[0]["source_version"] == 1 and hits[0]["normalized_value"] == 8.2e9
        second = WorkslopVerificationService.run_verification(ws, draft, [ref], created_by=acc)
        assert second["id"] != first["id"]
        assert second["claims"][0]["verdict"] == "Contradicted"

    def test_normalizes_image_pdf_docx_and_excel_locators(self):
        ws_id, _, _ = _seed_ws_with_members("ws_loc")

        # 1. Image invoice with entities_bbox
        img_doc, _ = _seed_doc(
            ws_id,
            filename="inv.png",
            doc_type="invoice_image",
            invoice_type="HOA_DON_GTGT",
            vendor_name="Công ty FPT Telecom",
            total_amount=15_000_000.0,
            raw_json={"entities_bbox": {"total_amount": {"page": 1, "bbox": [500, 800, 900, 850]}}},
        )
        # 2. Digital PDF with pages
        pdf_text = "Doanh thu thuần Q1/2026 đạt 8,2 tỷ VND.\nBiên lợi nhuận gộp đạt 12,5%."
        pdf_doc, _ = _seed_doc(
            ws_id,
            filename="report.pdf",
            doc_type="pdf_knowledge",
            raw_json={"pages": [{"page": 2, "text": pdf_text}]},
        )
        # 3. DOCX with structured table
        docx_doc, _ = _seed_doc(
            ws_id,
            filename="summary.docx",
            doc_type="docx_knowledge",
            raw_json={
                "tables": [[
                    ["Chỉ tiêu", "Q1/2026", "Q2/2026"],
                    ["Lợi nhuận sau thuế", "1,5 tỷ VND", "2,1 tỷ VND"],
                ]]
            },
        )
        # 4. Excel spreadsheet with line_items
        xls_doc, _ = _seed_doc(
            ws_id,
            filename="bangke.xlsx",
            doc_type="spreadsheet",
            invoice_type="BANG_KE_EXCEL",
            total_amount=50_000_000.0,
            line_items=[{"description": "Máy chủ Dell R750", "quantity": 2, "unit_price": 25_000_000.0, "total_amount": 50_000_000.0}],
        )

        for did in (img_doc, pdf_doc, docx_doc, xls_doc):
            res = EvidenceStore.index_document(ws_id, did, force=True)
            assert res["indexed_units"] >= 1
            assert res["fts5_enabled"] is True

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT locator_json, text_content FROM evidence_units WHERE document_id = ? AND header_path = 'Tổng tiền thanh toán'", (img_doc,))
            img_loc = json.loads(cur.fetchone()["locator_json"])
            assert img_loc["kind"] == "bbox" and img_loc["bbox_0_1000"] == [500, 800, 900, 850]

            cur.execute("SELECT locator_json, text_content FROM evidence_units WHERE document_id = ? AND unit_type = 'paragraph'", (pdf_doc,))
            pdf_row = cur.fetchone()
            pdf_loc = json.loads(pdf_row["locator_json"])
            assert pdf_loc["page"] == 2
            assert pdf_text[pdf_loc["start"]:pdf_loc["end"]] == pdf_row["text_content"]

            cur.execute("SELECT locator_json, normalized_value FROM evidence_units WHERE document_id = ? AND unit_type = 'table_cell'", (docx_doc,))
            docx_cells = [dict(r) for r in cur.fetchall()]
            assert any(json.loads(c["locator_json"])["header_path"] == ["Lợi nhuận sau thuế", "Q1/2026"] and c["normalized_value"] == 1_500_000_000.0 for c in docx_cells)

            cur.execute("SELECT locator_json, normalized_value FROM evidence_units WHERE document_id = ? AND unit_type = 'table_cell'", (xls_doc,))
            xls_cells = [dict(r) for r in cur.fetchall()]
            assert any(json.loads(c["locator_json"])["table_id"] == "line_items" and c["normalized_value"] == 50_000_000.0 for c in xls_cells)

    def test_search_locks_to_manifest_and_workspace(self):
        ws1, _, _ = _seed_ws_with_members("ws_m1")
        ws2, _, _ = _seed_ws_with_members("ws_m2")

        doc_allowed, _ = _seed_doc(ws1, filename="allowed.pdf", raw_json={"paragraphs": ["Doanh thu thuần năm 2026 đạt 8,2 tỷ VND."]})
        doc_outside, _ = _seed_doc(ws1, filename="outside.pdf", raw_json={"paragraphs": ["Doanh thu thuần năm 2026 đạt 99,9 tỷ VND."]})
        doc_other_ws, _ = _seed_doc(ws2, filename="other_ws.pdf", raw_json={"paragraphs": ["Doanh thu thuần năm 2026 đạt 77,7 tỷ VND."]})

        EvidenceStore.index_document(ws1, doc_allowed, force=True)
        EvidenceStore.index_document(ws1, doc_outside, force=True)
        EvidenceStore.index_document(ws2, doc_other_ws, force=True)

        hits, mode = EvidenceStore.search(
            ws1,
            allowed_manifest=[{"document_id": doc_allowed, "source_version": 1}],
            query="Doanh thu thuần năm 2026",
            top_k=5,
        )
        assert mode == "fts5_bm25"
        assert len(hits) >= 1
        assert all(h["document_id"] == doc_allowed for h in hits)


class TestClaimExtractorAndNumericTableChecker:
    @pytest.mark.parametrize(("source", "expected"), [
        ("lỗ 500 triệu", (-5e8, "VND")),
        ("1.234.567,50 đ", (1_234_567.5, "VND")),
        ("1,234,567.50 USD", (1_234_567.5, "USD")),
        ("Ngày 15/03/2026 doanh thu đạt 8,2 tỷ VND", (8.2e9, "VND")),
        ("Chi phí đạt 8 nghìn đồng", (8000.0, "VND")),
        ("Doanh thu 8 tỷ VND, chi phí 4 tỷ VND", (None, "")),
    ])
    def test_number_parsing_adversarial(self, source, expected):
        assert parse_vn_numeric_with_unit(source) == expected

    def test_independent_clauses_and_unicode_offsets(self):
        draft = "📊 Doanh thu đạt 8 tỷ VND và chi phí đạt 4 tỷ VND. Lợi nhuận đạt 0."
        claims = AtomicClaimExtractor.extract_from_text(draft)
        assert [claim["normalized_value"] for claim in claims] == [8e9, 4e9, 0]
        for claim in claims:
            anchor = json.loads(claim["anchor_json"])
            assert draft[anchor["start"]:anchor["end"]] == claim["claim_text"]

    @pytest.mark.parametrize(("claim", "source", "verdict"), [
        ("Doanh thu khoảng 101 triệu VND", "Doanh thu đạt 100 triệu VND", "Supported"),
        ("Doanh thu xấp xỉ 98,99 triệu VND", "Doanh thu đạt 100 triệu VND", "Contradicted"),
        ("Doanh thu làm tròn 99 triệu VND", "Doanh thu đạt 100 triệu VND", "Supported"),
        ("Doanh thu năm 2025 đạt 100 triệu VND", "Doanh thu năm 2026 đạt 100 triệu VND", "Unverified"),
        ("Doanh thu công ty B đạt 100 triệu VND", "Doanh thu công ty A đạt 100 triệu VND", "Unverified"),
        ("Doanh thu đạt 100 triệu VND", "Doanh thu không đạt 100 triệu VND", "Unverified"),
        ("Hợp đồng có hiệu lực.", "Hợp đồng không có hiệu lực.", "Unverified"),
    ])
    def test_checker_does_not_equate_different_facts(self, claim, source, verdict):
        value, unit = parse_vn_numeric_with_unit(source)
        row = {"unit_type": "table_cell", "text_content": source, "normalized_value": value, "unit": unit}
        result = NumericTableChecker.verify_claim(AtomicClaimExtractor.extract_from_text(claim)[0], [row])
        assert result["verdict"] == verdict

    def test_same_document_conflict_survives_top_k_one(self, monkeypatch):
        ws, acc, _ = _seed_ws_with_members()
        draft, _ = _seed_doc(ws, filename="draft.pdf", raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."})
        ref, _ = _seed_doc(ws, filename="ref.pdf", raw_json={
            "tables": [[["Chỉ tiêu", "Q1/2026", "Q2/2026"], ["Doanh thu", "8,2 tỷ VND", "9,5 tỷ VND"]]],
            "paragraphs": ["Doanh thu Q1/2026 đạt 8,4 tỷ VND."],
        })
        monkeypatch.setattr(workslop_service, "_get_available_ram_mb", lambda: 700)
        run = WorkslopVerificationService.run_verification(
            ws, draft, [ref], created_by=acc, top_k=1, use_selective_nli=True, use_embedding_rrf=True,
        )
        claim = run["claims"][0]
        assert claim["verdict"] == "Unverified" and claim["reason_code"] == "CONFLICTING_EVIDENCE"
        assert {ev["normalized_value"] for ev in claim["evidences"]} == {8.2e9, 8.4e9}
        assert run["summary"]["nli_skipped_reason"].startswith("RAM_GUARD_TRIGGERED")
        assert run["summary"]["embedding_skipped_reason"] == "RAM_GUARD_TRIGGERED"

    def test_vn_number_unit_parsing_and_unicode_spans(self):
        assert parse_vn_numeric_with_unit("8,2 tỷ VND") == (8_200_000_000.0, "VND")
        assert parse_vn_numeric_with_unit("12.500.000đ") == (12_500_000.0, "VND")
        assert parse_vn_numeric_with_unit("5 điểm phần trăm") == (5.0, "pp")
        assert parse_vn_numeric_with_unit("5%") == (5.0, "%")
        assert parse_vn_numeric_with_unit("-500 triệu") == (-500_000_000.0, "VND")

        draft = "Doanh thu thuần Q1/2026 đạt 8,2 tỷ VND; lợi nhuận sau thuế đạt 1,5 tỷ VND."
        claims = AtomicClaimExtractor.extract_from_text(draft)
        assert len(claims) == 2
        for c in claims:
            anc = json.loads(c["anchor_json"])
            assert draft[anc["start"]:anc["end"]] == c["claim_text"]

    def test_checker_verdicts_units_signs_periods_and_conflicts(self):
        # 1. Exact match -> Supported
        c_ok = AtomicClaimExtractor.extract_from_text("Doanh thu thuần Q1/2026 đạt 8,2 tỷ VND.")[0]
        res_ok = NumericTableChecker.verify_claim(c_ok, [{
            "id": "e1", "document_id": "d1", "source_version": 1, "header_path": "Doanh thu thuần > Q1/2026",
            "text_content": "Doanh thu thuần Q1/2026: 8.200.000.000 VND", "normalized_value": 8_200_000_000.0, "unit": "VND", "period": "Q1/2026",
        }])
        assert res_ok["verdict"] == "Supported" and res_ok["severity"] == "LOW"

        # 2. % vs điểm phần trăm (pp) -> Contradicted (CRITICAL)
        c_pp = AtomicClaimExtractor.extract_from_text("Biên lợi nhuận tăng 5 điểm phần trăm.")[0]
        res_pp = NumericTableChecker.verify_claim(c_pp, [{
            "id": "e2", "document_id": "d1", "source_version": 1, "header_path": "Biên lợi nhuận",
            "text_content": "Biên lợi nhuận tăng 5%", "normalized_value": 5.0, "unit": "%", "period": "",
        }])
        assert res_pp["verdict"] == "Contradicted"
        assert res_pp["reason_code"] == "PERCENT_VS_PP_MISMATCH"
        assert res_pp["severity"] == "CRITICAL"

        # 3. Sign mismatch (+500M vs -500M) -> Contradicted (CRITICAL)
        c_sign = AtomicClaimExtractor.extract_from_text("Lợi nhuận sau thuế đạt 500 triệu VND.")[0]
        res_sign = NumericTableChecker.verify_claim(c_sign, [{
            "id": "e3", "document_id": "d1", "source_version": 1, "header_path": "Lợi nhuận sau thuế",
            "text_content": "Lợi nhuận sau thuế: -500 triệu VND", "normalized_value": -500_000_000.0, "unit": "VND", "period": "",
        }])
        assert res_sign["verdict"] == "Contradicted"
        assert res_sign["reason_code"] == "SIGN_MISMATCH"
        assert res_sign["severity"] == "CRITICAL"

        # 4. Period mismatch (Q2/2026 vs Q1/2026) -> Unverified (never compare across periods!)
        c_q2 = AtomicClaimExtractor.extract_from_text("Doanh thu thuần Q2/2026 đạt 8,2 tỷ VND.")[0]
        res_q2 = NumericTableChecker.verify_claim(c_q2, [{
            "id": "e4", "document_id": "d1", "source_version": 1, "header_path": "Doanh thu thuần > Q1/2026",
            "text_content": "Doanh thu thuần Q1/2026: 8.200.000.000 VND", "normalized_value": 8_200_000_000.0, "unit": "VND", "period": "Q1/2026",
        }])
        assert res_q2["verdict"] == "Unverified"

        # 5. Conflicting reference documents -> Unverified (CONFLICTING_EVIDENCE)
        res_conf = NumericTableChecker.verify_claim(c_ok, [
            {"id": "e5", "document_id": "d1", "source_version": 1, "header_path": "Doanh thu thuần > Q1/2026", "text_content": "Doanh thu thuần Q1/2026: 8.200.000.000 VND", "normalized_value": 8_200_000_000.0, "unit": "VND", "period": "Q1/2026"},
            {"id": "e6", "document_id": "d2", "source_version": 1, "header_path": "Doanh thu thuần > Q1/2026", "text_content": "Doanh thu thuần Q1/2026: 9.500.000.000 VND", "normalized_value": 9_500_000_000.0, "unit": "VND", "period": "Q1/2026"},
        ])
        assert res_conf["verdict"] == "Unverified"
        assert res_conf["reason_code"] == "CONFLICTING_EVIDENCE"


class TestWorkslopAPIRBACAndIsolation:
    def test_auth_and_bad_inputs_are_clean_client_errors(self, monkeypatch):
        ws, acc, _ = _seed_ws_with_members()
        ref, _ = _seed_doc(ws, filename="ref.pdf", raw_json={"full_text": "Doanh thu đạt 8 tỷ VND."})
        draft, _ = _seed_doc(ws, filename="draft.pdf", raw_json={"full_text": "Doanh thu đạt 8 tỷ VND."})
        base = f"/api/v1/workspaces/{ws}/verification"
        run_request = {"draft_document_id": draft, "reference_document_ids": [ref]}
        auth = {"X-User-ID": acc}
        with app.test_client() as client:
            monkeypatch.setitem(app.config, "TESTING", False)
            assert client.get(f"{base}/runs", headers=auth).status_code == 401
            monkeypatch.setitem(app.config, "TESTING", True)
            cases = [
                [], ["draft"], {**run_request, "top_k": "abc"}, {**run_request, "top_k": -5},
                {**run_request, "top_k": 10000}, {**run_request, "top_k": None},
                {**run_request, "draft_text_override": ["wrong type"]},
                {**run_request, "reference_document_ids": [{}]},
                {**run_request, "use_embedding_rrf": "false"},
                {**run_request, "reference_document_ids": [draft]},
            ]
            for payload in cases:
                response = client.post(f"{base}/runs", json=payload, headers=auth)
                assert response.status_code == 400
                assert response.get_json()["request_id"]
            punctuation = client.post(
                f"{base}/runs", json={**run_request, "draft_text_override": '""" OR * NEAR/0 ()'}, headers=auth,
            )
            assert punctuation.status_code == 201
            assert punctuation.get_json()["data"]["summary"]["supported_count"] == 0
            indexed = client.post(f"{base}/documents/{ref}/index", json=["wrong type"], headers=auth)
            assert indexed.status_code == 400 and indexed.get_json()["request_id"]
            assert client.post(f"{base}/documents/{ref}/index", json={"force": False}, headers=auth).status_code == 200

    def test_end_to_end_api_idempotency_review_audit_and_tenant_isolation(self):
        app.config["TESTING"] = True
        ws_a, acc_a, view_a = _seed_ws_with_members("ws_api_a")
        ws_b, acc_b, _ = _seed_ws_with_members("ws_api_b")

        ref_a, _ = _seed_doc(
            ws_a,
            filename="bctc_q1.docx",
            doc_type="docx_knowledge",
            raw_json={
                "tables": [[
                    ["Chỉ tiêu", "Q1/2026"],
                    ["Doanh thu thuần", "8,2 tỷ VND"],
                    ["Lợi nhuận sau thuế", "1,5 tỷ VND"],
                ]]
            },
        )
        draft_a, _ = _seed_doc(
            ws_a,
            filename="ai_memo.docx",
            doc_type="docx_knowledge",
            raw_json={
                "full_text": (
                    "Doanh thu thuần Q1/2026 đạt 8,2 tỷ VND. "
                    "Lợi nhuận sau thuế Q1/2026 đạt 2,8 tỷ VND. "
                    "Chi phí marketing châu Âu đạt 400 triệu VND."
                )
            },
        )
        ref_b, _ = _seed_doc(ws_b, filename="secret_b.pdf", raw_json={"paragraphs": ["Doanh thu thuần Q1/2026 đạt 99 tỷ VND."]})

        with app.test_client() as client:
            # Viewer cannot create verification run -> 403
            r_forb = client.post(
                f"/api/v1/workspaces/{ws_a}/verification/runs",
                json={"draft_document_id": draft_a, "reference_document_ids": [ref_a]},
                headers={"X-User-ID": view_a},
            )
            assert r_forb.status_code == 403

            # Foreign and missing references share the same 404.
            r_cross = client.post(
                f"/api/v1/workspaces/{ws_a}/verification/runs",
                json={"draft_document_id": draft_a, "reference_document_ids": [ref_b]},
                headers={"X-User-ID": acc_a},
            )
            assert r_cross.status_code == 404
            assert r_cross.get_json()["request_id"]

            # Valid run creation -> 201
            r1 = client.post(
                f"/api/v1/workspaces/{ws_a}/verification/runs",
                json={"draft_document_id": draft_a, "reference_document_ids": [ref_a]},
                headers={"X-User-ID": acc_a},
            )
            assert r1.status_code == 201
            data1 = r1.get_json()["data"]
            assert data1["status"] == "completed"
            assert data1["summary"]["supported_count"] == 1
            assert data1["summary"]["contradicted_count"] == 1
            assert data1["summary"]["unverified_count"] == 1
            run_id = data1["id"]

            # Idempotent replay -> 200 with same run_id
            r2 = client.post(
                f"/api/v1/workspaces/{ws_a}/verification/runs",
                json={"draft_document_id": draft_a, "reference_document_ids": [ref_a]},
                headers={"X-User-ID": acc_a},
            )
            assert r2.status_code == 200
            assert r2.get_json()["data"]["id"] == run_id
            assert r2.get_json()["data"]["idempotent_replay"] is True

            # Cross-tenant GET on run_id -> 404
            r_other_get = client.get(
                f"/api/v1/workspaces/{ws_b}/verification/runs/{run_id}",
                headers={"X-User-ID": acc_b},
            )
            assert r_other_get.status_code == 404

            # Claim review feedback -> 200 + persisted in audit_log
            claim_id = data1["claims"][1]["id"]
            base_a = f"/api/v1/workspaces/{ws_a}/verification"
            base_b = f"/api/v1/workspaces/{ws_b}/verification"
            viewer = {"X-User-ID": view_a}
            assert client.get(f"{base_a}/runs", headers=viewer).status_code == 200
            run_get = client.get(f"{base_a}/runs/{run_id}", headers=viewer)
            assert run_get.status_code == 200
            claim = run_get.get_json()["data"]["claims"][0]
            assert {"anchor", "verdict", "severity", "reason_code", "explanation", "review_status"} <= claim.keys()
            assert {"kind", "table_id", "row", "column", "header_path"} <= claim["evidences"][0]["locator"].keys()
            assert client.post(f"{base_a}/claims/{claim_id}/review", headers=viewer).status_code == 403
            assert client.post(f"{base_a}/documents/{ref_a}/index", headers=viewer).status_code == 403
            assert client.post(f"{base_b}/claims/{claim_id}/review", headers={"X-User-ID": acc_b},
                               json={"review_status": "confirmed"}).status_code == 404
            cross_draft = client.post(f"{base_a}/runs", headers={"X-User-ID": acc_a},
                                      json={"draft_document_id": ref_b, "reference_document_ids": [ref_a]})
            assert cross_draft.status_code == 404
            invalid_review = client.post(f"{base_a}/claims/{claim_id}/review", headers={"X-User-ID": acc_a},
                                         json={"review_status": "hacked"})
            assert invalid_review.status_code == 400 and invalid_review.get_json()["request_id"]
            r_rev = client.post(
                f"/api/v1/workspaces/{ws_a}/verification/claims/{claim_id}/review",
                json={"review_status": "confirmed", "review_note": "Đã xác nhận sai lệch lợi nhuận so với BCTC"},
                headers={"X-User-ID": acc_a},
            )
            assert r_rev.status_code == 200
            assert r_rev.get_json()["data"]["review_status"] == "confirmed"

            with get_db_cursor(commit=False) as cur:
                cur.execute(
                    "SELECT action, entity_id FROM audit_log WHERE workspace_id = ? AND entity_id = ?",
                    (ws_a, claim_id),
                )
                aud = cur.fetchone()
                assert aud is not None and aud["action"] == "CLAIM_REVIEW"

            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    CREATE TEMP TRIGGER reject_claim_audit BEFORE INSERT ON audit_log
                    WHEN NEW.action = 'CLAIM_REVIEW'
                    BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END
                """)
            try:
                failed = client.post(
                    f"{base_a}/claims/{claim_id}/review", headers={"X-User-ID": acc_a},
                    json={"review_status": "dismissed"},
                )
                assert failed.status_code == 500
                body = failed.get_json()
                assert body["request_id"] and "audit unavailable" not in body["error"]
                saved = WorkslopVerificationService.get_run(ws_a, run_id)
                assert saved["claims"][1]["review_status"] == "confirmed"
            finally:
                with get_db_cursor(commit=True) as cur:
                    cur.execute("DROP TRIGGER reject_claim_audit")
