# -*- coding: utf-8 -*-
"""
Backend API & Locator Normalization Tests for Milestone M1 (MVP 2B — SP27AI28 Workslop Guard).
Covers Features 1-5:
1. EvidenceStore entities_bbox list/dict normalization, subtotal->net_amount fallback, and line_items bbox attachment
2. GET .../documents/<doc_id>/extraction?version=<int> locked-version support & metadata
3. GET .../verification/runs/<run_id>/sources/<doc_id> locked snapshot & in-place mutation reconstruction
4. Safe /preview PDF handle closing, page bounds (404 JSON), strict ?page= validation, and image headers
5. Inspector route query context forwarding (run_id, version->locked_version, claim_id, evidence_id)
"""
import json
import os
import sys
import uuid
from pathlib import Path

import fitz
import pytest
from flask import template_rendered

os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT), str(PROJECT_ROOT / "inference" / "web_app")])

from app import app
from src.database import get_db_cursor
from src.services import storage as storage_mod
from src.services.review_service import ReviewService
from src.services.storage import StorageService
from src.verification.evidence_store import EvidenceStore, _normalize_bbox_entry, _parse_positive_page
from src.verification.workslop_service import WorkslopVerificationService, compute_document_page_count


def _seed_ws_users(prefix: str = "ws_m1"):
    ws_id = f"{prefix}_{uuid.uuid4().hex[:8]}"
    u_acc = f"usr_acc_{uuid.uuid4().hex[:6]}"
    u_view = f"usr_view_{uuid.uuid4().hex[:6]}"
    u_out = f"usr_out_{uuid.uuid4().hex[:6]}"
    with get_db_cursor(commit=True) as cur:
        for uid, role in ((u_acc, "accountant"), (u_view, "viewer"), (u_out, "viewer")):
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
                (uid, f"{uid}@test.vn", uid, role),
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
    return ws_id, u_acc, u_view, u_out


def _seed_doc(
    ws_id: str,
    *,
    filename: str = "doc.pdf",
    file_path: str = "dummy.pdf",
    mime_type: str = "application/pdf",
    doc_type: str = "invoice_image",
    invoice_type: str = "HOA_DON_GTGT",
    vendor_name: str = "Công ty ABC",
    vendor_tax_id: str = "0301234567",
    invoice_number: str = "HD-001",
    invoice_date: str = "2026-03-31",
    net_amount: float = 10_000_000.0,
    vat_rate: str = "10%",
    vat_amount: float = 1_000_000.0,
    total_amount: float = 11_000_000.0,
    raw_json=None,
    line_items=None,
    page_count: int = 1,
    deleted_at=None,
    with_extraction: bool = True,
):
    doc_id = f"doc_{uuid.uuid4().hex[:8]}"
    ext_id = f"ext_{uuid.uuid4().hex[:8]}"
    raw_str = raw_json if isinstance(raw_json, str) else json.dumps(raw_json if raw_json is not None else {}, ensure_ascii=False)
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO documents (
                id, workspace_id, filename, file_path, file_size, mime_type,
                file_hash, doc_type, page_count, status, deleted_at
            ) VALUES (?, ?, ?, ?, 128, ?, ?, ?, ?, 'extracted', ?)
            """,
            (doc_id, ws_id, filename, file_path, mime_type, f"hash_{doc_id}", doc_type, page_count, deleted_at),
        )
        if with_extraction:
            cur.execute(
                """
                INSERT INTO extractions (
                    id, document_id, version, is_current, engine, invoice_type,
                    invoice_number, invoice_date, vendor_name, vendor_tax_id,
                    net_amount, vat_rate, vat_amount, total_amount, raw_json
                ) VALUES (?, ?, 1, 1, 'test', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ext_id, doc_id, invoice_type, invoice_number, invoice_date,
                    vendor_name, vendor_tax_id, net_amount, vat_rate, vat_amount,
                    total_amount, raw_str,
                ),
            )
            for idx, it in enumerate(line_items or [], start=1):
                cur.execute(
                    """
                    INSERT INTO line_items (
                        id, extraction_id, line_no, description, unit,
                        quantity, unit_price, total_amount, vat_amount
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"li_{uuid.uuid4().hex[:8]}",
                        ext_id,
                        it.get("line_no", idx),
                        it["description"],
                        it.get("unit", "Cái"),
                        it.get("quantity", 1),
                        it.get("unit_price", it["total_amount"]),
                        it["total_amount"],
                        it.get("vat_amount", 0),
                    ),
                )
    return doc_id, ext_id


def _make_pdf_bytes(num_pages: int = 2) -> bytes:
    doc = fitz.open()
    try:
        for idx in range(num_pages):
            page = doc.new_page(width=200, height=200)
            page.insert_text((20, 40), f"Page {idx + 1}")
        return doc.tobytes()
    finally:
        doc.close()


def _make_png_bytes() -> bytes:
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 10, 10), False)
    pix.clear_with(255)
    return pix.tobytes("png")


class TestFeature1EvidenceStoreBBoxNormalization:
    def test_normalize_bbox_entry_variants_and_rejections(self):
        assert _normalize_bbox_entry([10, 20, 300, 400]) == (1, [10, 20, 300, 400])
        assert _normalize_bbox_entry({"page": 2, "bbox": [10.4, 20.6, 300, 400]}) == (2, [10, 21, 300, 400])
        assert _normalize_bbox_entry({"page": "3", "bbox_0_1000": [1, 2, 3, 4]}) == (3, [1, 2, 3, 4])
        assert _normalize_bbox_entry({"page": "bad", "bbox": [10, 20, 30, 40]}) == (1, [10, 20, 30, 40])
        assert _normalize_bbox_entry({"page": True, "bbox": [10, 20, 30, 40]}) == (1, [10, 20, 30, 40])

        invalid_cases = [
            None,
            {},
            [0, 0, 0, 0],
            [10, 20],
            ["a", "b", "c", "d"],
            [True, 10, 20, 30],
            [float("nan"), 10, 20, 30],
            [float("inf"), 10, 20, 30],
            [-0.1, 0, 100, 100],
            [0, 0, 1000.4, 100],
            [-1, 10, 20, 30],
            [50, 1200, 950, 1214],
            [500, 500, 100, 600],
            [100, 500, 200, 500],
            [10**400, 0, 100, 100],
        ]
        for bad in invalid_cases:
            assert _normalize_bbox_entry(bad) is None

        assert _parse_positive_page("9" * 5000) == 1
        assert _parse_positive_page("0" * 5000 + "2") == 2

    def test_extract_units_normalizes_lists_dicts_subtotal_and_line_items(self):
        ws, acc, _, _ = _seed_ws_users("ws_f1")
        doc_id, _ = _seed_doc(
            ws,
            filename="invoice_list_bbox.png",
            doc_type="invoice_image",
            net_amount=10_000_000.0,
            vat_amount=1_000_000.0,
            total_amount=11_000_000.0,
            raw_json={
                "entities_bbox": {
                    "vendor_name": [100, 50, 500, 90],
                    "net_amount": [0, 0, 0, 0],
                    "subtotal": [600, 700, 900, 740],
                    "vat_amount": {"page": "bad", "bbox": [600, 750, 900, 790]},
                    "total_amount": {"page": 2, "bbox": [600, 800, 900, 850]},
                    "vendor_tax_id": [50, 1200, 950, 1214],
                    "items": [
                        [50, 300, 950, 340],
                        {"page": 2, "bbox": [50, 350, 950, 390]},
                        [0, 0, 0, 0],
                    ],
                },
                "items": [
                    {"description": "Dịch vụ A", "bbox": [50, 300, 950, 340]},
                    {"description": "Dịch vụ B"},
                    {"description": "Dịch vụ C", "bbox": [50, 400, 950, 440]},
                ],
            },
            line_items=[
                {"line_no": 1, "description": "Dịch vụ A", "quantity": 1, "unit_price": 4_000_000.0, "total_amount": 4_000_000.0},
                {"line_no": 2, "description": "Dịch vụ B", "quantity": 2, "unit_price": 3_000_000.0, "total_amount": 6_000_000.0},
                {"line_no": 3, "description": "Dịch vụ C", "quantity": 1, "unit_price": 0.0, "total_amount": 0.0},
            ],
        )

        res = EvidenceStore.index_document(ws, doc_id, force=True)
        assert res["indexed_units"] >= 5

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT unit_type, locator_json, header_path FROM evidence_units WHERE workspace_id = ? AND document_id = ?", (ws, doc_id))
            rows = [dict(r) for r in cur.fetchall()]

        by_field = {}
        row_locs = {}
        cell_locs = []
        for r in rows:
            loc = json.loads(r["locator_json"])
            if r["unit_type"] == "field":
                by_field[loc["field"]] = loc
            elif r["unit_type"] == "table_row":
                row_locs[loc["row"]] = loc
            elif r["unit_type"] == "table_cell":
                cell_locs.append(loc)

        assert by_field["vendor_name"] == {"kind": "bbox", "page": 1, "bbox_0_1000": [100, 50, 500, 90], "field": "vendor_name"}
        assert by_field["net_amount"] == {"kind": "bbox", "page": 1, "bbox_0_1000": [600, 700, 900, 740], "field": "net_amount"}
        assert by_field["vat_amount"] == {"kind": "bbox", "page": 1, "bbox_0_1000": [600, 750, 900, 790], "field": "vat_amount"}
        assert by_field["total_amount"] == {"kind": "bbox", "page": 2, "bbox_0_1000": [600, 800, 900, 850], "field": "total_amount"}
        assert by_field["vendor_tax_id"] == {"kind": "field", "page": 1, "field": "vendor_tax_id"}

        assert row_locs[1]["kind"] == "table_row"
        assert row_locs[1]["table_id"] == "line_items"
        assert row_locs[1]["page"] == 1
        assert row_locs[1]["bbox_0_1000"] == [50, 300, 950, 340]

        assert row_locs[2]["page"] == 2
        assert row_locs[2]["bbox_0_1000"] == [50, 350, 950, 390]

        # Row 3 had [0,0,0,0] in entities_bbox.items, falls back to raw.items[2]["bbox"]
        assert row_locs[3]["page"] == 1
        assert row_locs[3]["bbox_0_1000"] == [50, 400, 950, 440]

        row2_cells = [c for c in cell_locs if c["row"] == 2]
        assert row2_cells
        for c in row2_cells:
            assert {"kind", "table_id", "row", "column", "header_path", "page", "bbox_0_1000"} <= c.keys()
            assert c["table_id"] == "line_items"
            assert c["page"] == 2
            assert c["bbox_0_1000"] == [50, 350, 950, 390]

        # Full run_verification compatibility with flat-list entities_bbox + items bboxes
        draft_id, _ = _seed_doc(
            ws,
            filename="draft.pdf",
            doc_type="pdf_knowledge",
            raw_json={"full_text": "Tổng tiền thanh toán đạt 11 triệu VND."},
        )
        run = WorkslopVerificationService.run_verification(ws, draft_id, [doc_id], created_by=acc)
        assert run["summary"]["supported_count"] == 1
        ev_loc = run["claims"][0]["evidences"][0]["locator"]
        assert ev_loc["kind"] == "bbox" and ev_loc["page"] == 2 and ev_loc["bbox_0_1000"] == [600, 800, 900, 850]

    def test_index_handles_malformed_page_and_non_finite_line_no(self):
        ws, _, _, _ = _seed_ws_users("ws_f1_mal")
        doc_id, _ = _seed_doc(
            ws,
            filename="bad_locators.pdf",
            doc_type="pdf_knowledge",
            raw_json={
                "pages": [
                    {"page": "bad", "text": "Dòng trang lỗi chuỗi"},
                    {"page": True, "text": "Dòng trang lỗi bool"},
                    {"page": float("inf"), "text": "Dòng trang lỗi inf"},
                ]
            },
            line_items=[
                {"line_no": float("inf"), "description": "Mặt hàng inf", "total_amount": 1000.0},
                {"line_no": float("-inf"), "description": "Mặt hàng -inf", "total_amount": 2000.0},
                {"line_no": "bad", "description": "Mặt hàng bad", "total_amount": 3000.0},
            ],
        )

        res = EvidenceStore.index_document(ws, doc_id, force=True)
        assert res["indexed_units"] >= 6

        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT unit_type, locator_json FROM evidence_units WHERE workspace_id = ? AND document_id = ?",
                (ws, doc_id),
            )
            rows = [dict(r) for r in cur.fetchall()]

        para_pages = [json.loads(r["locator_json"])["page"] for r in rows if r["unit_type"] == "paragraph"]
        assert para_pages == [1, 1, 1]

        row_nums = sorted(json.loads(r["locator_json"])["row"] for r in rows if r["unit_type"] == "table_row")
        assert row_nums == [1, 2, 3]


class TestFeature2ExtractionVersionAPI:
    def test_locked_version_metadata_validation_and_rbac(self, monkeypatch, tmp_path):
        storage_dir = tmp_path / "storage"
        storage_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(storage_mod, "BASE_STORAGE_DIR", storage_dir)

        ws, acc, view, out = _seed_ws_users("ws_f2")
        ws_other, _, _, _ = _seed_ws_users("ws_f2_other")

        pdf_bytes = _make_pdf_bytes(num_pages=3)
        rel_path, _, _, _ = StorageService.save_file(ws, "multi.pdf", pdf_bytes)

        doc_id, ext_v1 = _seed_doc(
            ws,
            filename="multi.pdf",
            file_path=rel_path,
            mime_type="application/pdf",
            total_amount=11_000_000.0,
            raw_json={"entities_bbox": {"total_amount": [10, 20, 30, 40], "items": [[1, 2, 3, 4]]}},
            line_items=[{"description": "Hàng v1", "total_amount": 11_000_000.0}],
            page_count=1,
        )
        # Insert version 2 as current
        ext_v2 = f"ext_{uuid.uuid4().hex[:8]}"
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE extractions SET is_current = 0 WHERE id = ?", (ext_v1,))
            cur.execute(
                """
                INSERT INTO extractions (
                    id, document_id, version, is_current, engine, invoice_type,
                    total_amount, raw_json
                ) VALUES (?, ?, 2, 1, 'test', 'HOA_DON_GTGT', 22000000.0, ?)
                """,
                (ext_v2, doc_id, json.dumps({"entities_bbox": {"total_amount": [50, 60, 70, 80]}})),
            )
            cur.execute(
                "INSERT INTO line_items (id, extraction_id, line_no, description, total_amount) VALUES (?, ?, 1, 'Hàng v2', 22000000.0)",
                (f"li_{uuid.uuid4().hex[:8]}", ext_v2),
            )

        # Document with non-dict raw_json and synthetic pages
        doc_nondict, _ = _seed_doc(
            ws,
            filename="nondict.pdf",
            raw_json="[1, 2, 3]",
            page_count=1,
        )
        doc_pages_fb, _ = _seed_doc(
            ws,
            filename="synthetic_pages.pdf",
            raw_json={"pages": [{"page": 1, "text": "a"}, {"page": 4, "text": "b"}]},
            page_count=1,
        )
        doc_deleted, _ = _seed_doc(ws, filename="deleted.pdf", deleted_at="2026-01-01T00:00:00")

        base_url = f"/api/v1/workspaces/{ws}/documents/{doc_id}/extraction"
        with app.test_client() as client:
            # Unauthenticated when TESTING=False -> 401
            monkeypatch.setitem(app.config, "TESTING", False)
            assert client.get(base_url).status_code == 401
            monkeypatch.setitem(app.config, "TESTING", True)

            # Non-member -> 403
            r_forb = client.get(base_url, headers={"X-User-ID": out})
            assert r_forb.status_code == 403 and r_forb.get_json()["request_id"]

            # Viewer allowed (default current = v2)
            r_cur = client.get(base_url, headers={"X-User-ID": view})
            assert r_cur.status_code == 200
            body_cur = r_cur.get_json()
            assert body_cur["request_id"]
            d_cur = body_cur["data"]
            assert d_cur["is_locked_version"] is False
            assert d_cur["requested_version"] is None
            assert d_cur["extraction"]["version"] == 2
            assert d_cur["extraction"]["total_amount"] == 22_000_000.0
            assert d_cur["line_items"][0]["description"] == "Hàng v2"
            assert d_cur["document"] == {
                "id": doc_id,
                "filename": "multi.pdf",
                "mime_type": "application/pdf",
                "doc_type": "invoice_image",
                "page_count": 3,
                "current_version": 2,
            }

            # Locked version ?version=1
            r_v1 = client.get(f"{base_url}?version=1", headers={"X-User-ID": view})
            assert r_v1.status_code == 200
            d_v1 = r_v1.get_json()["data"]
            assert d_v1["is_locked_version"] is True
            assert d_v1["requested_version"] == 1
            assert d_v1["extraction"]["version"] == 1
            assert d_v1["extraction"]["total_amount"] == 11_000_000.0
            assert d_v1["line_items"][0]["description"] == "Hàng v1"
            assert d_v1["document"]["current_version"] == 2
            assert d_v1["document"]["page_count"] == 3

            # Invalid ?version= (including 64-bit SQLite signed int overflow & >4300-digit int_max_str_digits) -> 400 + request_id
            for bad_ver in ("abc", "0", "-2", "1.5", "", "9223372036854775808", "999999999999999999999999", "9" * 5000):
                r_bad = client.get(f"{base_url}?version={bad_ver}", headers={"X-User-ID": view})
                assert r_bad.status_code == 400
                bad_body = r_bad.get_json()
                assert bad_body["error"]["code"] == "INVALID_VERSION"
                assert bad_body["request_id"]

            # Max 64-bit signed int (absent) -> 404 + request_id
            r_max = client.get(f"{base_url}?version=9223372036854775807", headers={"X-User-ID": view})
            assert r_max.status_code == 404
            assert r_max.get_json()["error"]["code"] == "VERSION_NOT_FOUND"
            assert r_max.get_json()["request_id"]

            # Missing version -> 404 + request_id
            r_miss_ver = client.get(f"{base_url}?version=99", headers={"X-User-ID": view})
            assert r_miss_ver.status_code == 404 and r_miss_ver.get_json()["request_id"]

            # Deleted / cross-tenant / non-existent doc -> 404
            assert client.get(f"/api/v1/workspaces/{ws}/documents/{doc_deleted}/extraction", headers={"X-User-ID": acc}).status_code == 404
            assert client.get(f"/api/v1/workspaces/{ws_other}/documents/{doc_id}/extraction", headers={"X-User-ID": acc}).status_code in (403, 404)
            assert client.get(f"/api/v1/workspaces/{ws}/documents/doc_missing/extraction", headers={"X-User-ID": acc}).status_code == 404

            # Non-dict raw_json -> 200 (no AttributeError 500)
            r_nd = client.get(f"/api/v1/workspaces/{ws}/documents/{doc_nondict}/extraction", headers={"X-User-ID": view})
            assert r_nd.status_code == 200
            assert r_nd.get_json()["data"]["entities_bbox"] == {}

            # Synthetic raw_json.pages fallback page_count
            r_pf = client.get(f"/api/v1/workspaces/{ws}/documents/{doc_pages_fb}/extraction", headers={"X-User-ID": view})
            assert r_pf.status_code == 200
            assert r_pf.get_json()["data"]["document"]["page_count"] == 4


class TestFeature3LockedRunSourceSnapshotAPI:
    def test_source_snapshot_draft_ref_isolation_and_inplace_reconstruction(self, monkeypatch):
        ws, acc, view, out = _seed_ws_users("ws_f3")
        ws_other, acc_other, _, _ = _seed_ws_users("ws_f3_other")

        page_text = "📊 Doanh thu Q1/2026 đạt 8,2 tỷ VND.\nChi phí vận hành đạt 1,2 tỷ VND."
        ref_id, _ = _seed_doc(
            ws,
            filename="ref_invoice.pdf",
            doc_type="invoice_image",
            vendor_name="Công ty Nguồn",
            vendor_tax_id="0309998887",
            invoice_number="INV-99",
            invoice_date="2026-03-31",
            net_amount=8_000_000_000.0,
            vat_rate="10%",
            vat_amount=200_000_000.0,
            total_amount=8_200_000_000.0,
            raw_json={
                "entities_bbox": {
                    "total_amount": {"page": 2, "bbox": [500, 800, 900, 850]},
                    "items": [[50, 300, 950, 340]],
                },
                "pages": [{"page": 2, "text": page_text}],
                "tables": [
                    {
                        "page": 2,
                        "rows": [
                            ["Chỉ tiêu", "Q1/2026"],
                            ["Doanh thu thuần", "8,2 tỷ VND"],
                        ],
                    }
                ],
            },
            line_items=[{"line_no": 1, "description": "Gói phần mềm", "quantity": 2, "unit_price": 4_100_000_000.0, "total_amount": 8_200_000_000.0}],
        )
        draft_id, _ = _seed_doc(
            ws,
            filename="draft_memo.pdf",
            doc_type="pdf_knowledge",
            raw_json={"full_text": "Doanh thu Q1/2026 đạt 8,2 tỷ VND."},
        )
        unrelated_id, _ = _seed_doc(ws, filename="unrelated.pdf", raw_json={"full_text": "Không liên quan."})

        run = WorkslopVerificationService.run_verification(ws, draft_id, [ref_id], created_by=acc)
        run_id = run["id"]

        # Mutate ref_id extraction IN-PLACE (version 1 -> 2, total_amount changed to 9.9B)
        upd = ReviewService.update_field_optimistic(
            workspace_id=ws,
            document_id=ref_id,
            expected_version=1,
            field_name="total_amount",
            new_value=9_900_000_000.0,
            user_id=acc,
        )
        assert upd["new_version"] == 2

        with app.test_client() as client:
            # Auth & RBAC checks
            monkeypatch.setitem(app.config, "TESTING", False)
            assert client.get(f"/api/v1/workspaces/{ws}/verification/runs/{run_id}/sources/{ref_id}").status_code == 401
            monkeypatch.setitem(app.config, "TESTING", True)

            assert client.get(
                f"/api/v1/workspaces/{ws}/verification/runs/{run_id}/sources/{ref_id}",
                headers={"X-User-ID": out},
            ).status_code == 403

            # Unrelated document in same workspace -> 404
            r_unrel = client.get(
                f"/api/v1/workspaces/{ws}/verification/runs/{run_id}/sources/{unrelated_id}",
                headers={"X-User-ID": view},
            )
            assert r_unrel.status_code == 404 and r_unrel.get_json()["request_id"]

            # Cross-workspace run -> 404
            r_cross = client.get(
                f"/api/v1/workspaces/{ws_other}/verification/runs/{run_id}/sources/{ref_id}",
                headers={"X-User-ID": acc_other},
            )
            assert r_cross.status_code == 404 and r_cross.get_json()["request_id"]

            # Draft snapshot -> 200
            r_draft = client.get(
                f"/api/v1/workspaces/{ws}/verification/runs/{run_id}/sources/{draft_id}",
                headers={"X-User-ID": view},
            )
            assert r_draft.status_code == 200
            d_draft = r_draft.get_json()["data"]
            assert d_draft["role"] == "draft"
            assert d_draft["source_version"] == 1
            assert d_draft["is_locked_version"] is True
            assert d_draft["extraction"]["reconstructed_from_evidence"] is False

            # The exact extraction/rows are frozen even when the live row is repurposed.
            r_ref = client.get(
                f"/api/v1/workspaces/{ws}/verification/runs/{run_id}/sources/{ref_id}",
                headers={"X-User-ID": view},
            )
            assert r_ref.status_code == 200
            snap = r_ref.get_json()["data"]
            assert snap["role"] == "reference"
            assert snap["source_version"] == 1
            assert snap["is_locked_version"] is True
            assert snap["document"]["current_version"] == 2
            assert snap["document"]["page_count"] == 2
            assert snap["snapshot_origin"] == "frozen_extraction"
            assert snap["extraction"]["reconstructed_from_evidence"] is False
            assert snap["extraction"]["version"] == 1
            assert snap["extraction"]["total_amount"] == 8_200_000_000.0
            assert snap["extraction"]["vendor_name"] == "Công ty Nguồn"
            assert snap["extraction"]["entities_bbox"]["total_amount"] == {"page": 2, "bbox": [500, 800, 900, 850]}
            assert snap["line_items"][0]["description"] == "Gói phần mềm"
            assert snap["line_items"][0]["total_amount"] == 8_200_000_000.0
            assert snap["line_items"][0]["bbox"] == [50, 300, 950, 340]

            raw_recon = json.loads(snap["extraction"]["raw_json"])
            assert raw_recon["tables"][0]["page"] == 2
            assert raw_recon["tables"][0]["rows"][1] == ["Doanh thu thuần", "8,2 tỷ VND"]
            # Offset preservation including non-BMP emoji (📊)
            recon_page_txt = raw_recon["pages"][0]["text"]
            for u in snap["evidence_units"]:
                if u["unit_type"] == "paragraph":
                    loc = u["locator"]
                    assert recon_page_txt[loc["start"]:loc["end"]] == u["text_content"]

        # Malformed JSON in DB must not raise 500 in get_run / list_runs / get_run_source_snapshot
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE verification_runs SET summary_json = '{bad' WHERE id = ?", (run_id,))
            cur.execute("UPDATE evidence_units SET locator_json = '{bad' WHERE workspace_id = ? AND document_id = ? AND rowid = (SELECT MIN(rowid) FROM evidence_units WHERE workspace_id = ? AND document_id = ?)", (ws, ref_id, ws, ref_id))
        with app.test_client() as client:
            assert client.get(f"/api/v1/workspaces/{ws}/verification/runs", headers={"X-User-ID": view}).status_code == 200
            assert client.get(f"/api/v1/workspaces/{ws}/verification/runs/{run_id}", headers={"X-User-ID": view}).status_code == 200
            assert client.get(f"/api/v1/workspaces/{ws}/verification/runs/{run_id}/sources/{ref_id}", headers={"X-User-ID": view}).status_code == 200


class TestFeature4SafePreviewAndBounds:
    def test_pdf_and_image_preview_bounds_headers_and_handle_release(self, monkeypatch, tmp_path):
        storage_dir = tmp_path / "storage"
        storage_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(storage_mod, "BASE_STORAGE_DIR", storage_dir)

        ws, acc, view, out = _seed_ws_users("ws_f4")
        pdf_rel, _, _, _ = StorageService.save_file(ws, "two_pages.pdf", _make_pdf_bytes(num_pages=2))
        png_rel, _, _, _ = StorageService.save_file(ws, "scan.png", _make_png_bytes())

        pdf_doc_id, _ = _seed_doc(ws, filename="two_pages.pdf", file_path=pdf_rel, mime_type="application/pdf")
        img_doc_id, _ = _seed_doc(ws, filename="scan.png", file_path=png_rel, mime_type="image/png")
        missing_doc_id, _ = _seed_doc(ws, filename="missing.pdf", file_path=f"{ws}/00/does_not_exist.pdf")
        soft_deleted_id, _ = _seed_doc(
            ws,
            filename="deleted_existing.pdf",
            file_path=pdf_rel,
            mime_type="application/pdf",
            deleted_at="2026-01-01T00:00:00",
        )
        null_byte_doc_id, _ = _seed_doc(
            ws,
            filename="null_path.pdf",
            file_path=f"{ws}/00/bad\x00file.pdf",
            mime_type="application/pdf",
        )

        with app.test_client() as client:
            # Unauthenticated when TESTING=False -> 401
            monkeypatch.setitem(app.config, "TESTING", False)
            assert client.get(f"/api/v1/workspaces/{ws}/documents/{pdf_doc_id}/preview").status_code == 401
            monkeypatch.setitem(app.config, "TESTING", True)

            # Non-member -> 403
            assert client.get(
                f"/api/v1/workspaces/{ws}/documents/{pdf_doc_id}/preview",
                headers={"X-User-ID": out},
            ).status_code == 403

            # PDF preview page 0 & page 1
            r0 = client.get(
                f"/api/v1/workspaces/{ws}/documents/{pdf_doc_id}/preview?page=0",
                headers={"X-User-ID": view},
            )
            assert r0.status_code == 200
            assert r0.mimetype == "image/png"
            assert r0.headers["X-Total-Pages"] == "2"
            assert r0.headers["X-Current-Page"] == "1"
            assert r0.data.startswith(b"\x89PNG")

            r1 = client.get(
                f"/api/v1/workspaces/{ws}/documents/{pdf_doc_id}/preview?page=1",
                headers={"X-User-ID": view},
            )
            assert r1.status_code == 200
            assert r1.headers["X-Total-Pages"] == "2"
            assert r1.headers["X-Current-Page"] == "2"

            # Out-of-range page -> 404 JSON (not raw PDF send_file!)
            r_oob = client.get(
                f"/api/v1/workspaces/{ws}/documents/{pdf_doc_id}/preview?page=2",
                headers={"X-User-ID": view},
            )
            assert r_oob.status_code == 404
            oob_body = r_oob.get_json()
            assert oob_body["success"] is False
            assert oob_body["error"]["code"] == "PAGE_OUT_OF_RANGE"
            assert oob_body["request_id"]

            # Invalid ?page= (including >4300-digit int_max_str_digits & >64-bit) -> 400 INVALID_PAGE + request_id
            for bad_p in ("abc", "-1", "1.5", "", "9223372036854775808", "9" * 5000):
                r_bad = client.get(
                    f"/api/v1/workspaces/{ws}/documents/{pdf_doc_id}/preview?page={bad_p}",
                    headers={"X-User-ID": view},
                )
                assert r_bad.status_code == 400
                bad_p_body = r_bad.get_json()
                assert bad_p_body["error"]["code"] == "INVALID_PAGE"
                assert bad_p_body["request_id"]

            # Image preview headers
            r_img = client.get(
                f"/api/v1/workspaces/{ws}/documents/{img_doc_id}/preview",
                headers={"X-User-ID": view},
            )
            assert r_img.status_code == 200
            assert r_img.headers["X-Total-Pages"] == "1"
            assert r_img.headers["X-Current-Page"] == "1"
            r_img.close()
            r_img_oob = client.get(
                f"/api/v1/workspaces/{ws}/documents/{img_doc_id}/preview?page=1",
                headers={"X-User-ID": view},
            )
            assert r_img_oob.status_code == 404
            assert r_img_oob.get_json()["error"]["code"] == "PAGE_OUT_OF_RANGE"
            assert r_img_oob.get_json()["request_id"]

            # Raw /file still serves original PDF
            r_file = client.get(
                f"/api/v1/workspaces/{ws}/documents/{pdf_doc_id}/file",
                headers={"X-User-ID": view},
            )
            assert r_file.status_code == 200
            assert r_file.mimetype == "application/pdf"
            assert r_file.data.startswith(b"%PDF")
            r_file.close()

            # Missing file on disk -> 404 JSON + request_id
            r_miss = client.get(
                f"/api/v1/workspaces/{ws}/documents/{missing_doc_id}/preview",
                headers={"X-User-ID": acc},
            )
            assert r_miss.status_code == 404 and r_miss.get_json()["request_id"]

            # Soft-deleted document with existing physical file -> 404 JSON + request_id on /preview and /file
            for suffix in ("preview", "file"):
                r_del = client.get(
                    f"/api/v1/workspaces/{ws}/documents/{soft_deleted_id}/{suffix}",
                    headers={"X-User-ID": view},
                )
                assert r_del.status_code == 404
                del_body = r_del.get_json()
                assert del_body["success"] is False
                assert del_body["error"]["code"] == "NOT_FOUND"
                assert del_body["request_id"]

            # Null-byte file_path -> 400 INVALID_FILE_PATH + request_id on both /preview and /file
            for suffix in ("preview", "file"):
                r_null = client.get(
                    f"/api/v1/workspaces/{ws}/documents/{null_byte_doc_id}/{suffix}",
                    headers={"X-User-ID": view},
                )
                assert r_null.status_code == 400
                null_body = r_null.get_json()
                assert null_body["success"] is False
                assert null_body["error"]["code"] == "INVALID_FILE_PATH"
                assert null_body["request_id"]

        # Verify Windows fitz file handle was released (unlink succeeds without PermissionError)
        abs_pdf = StorageService.get_absolute_path(pdf_rel)
        abs_pdf.unlink()
        assert not abs_pdf.exists()


class TestFeature5InspectorRouteQueryContext:
    def test_inspector_route_forwards_query_context_to_template(self):
        ws, acc, _, _ = _seed_ws_users("ws_f5")
        doc_id, _ = _seed_doc(ws, filename="inspect.pdf")

        captured = []

        def _record(sender, template, context, **extra):
            captured.append((template.name, context))

        template_rendered.connect(_record, app)
        try:
            with app.test_client() as client:
                r_ok = client.get(
                    f"/workspaces/{ws}/documents/{doc_id}/inspector?run_id=vrun_abc&version=3&claim_id=clm_xyz&evidence_id=evu_123",
                    headers={"X-User-ID": acc},
                )
                assert r_ok.status_code == 200
                assert captured[-1][0] == "workspaces/inspector.html"
                ctx_ok = captured[-1][1]
                assert ctx_ok["run_id"] == "vrun_abc"
                assert ctx_ok["locked_version"] == 3
                assert ctx_ok["claim_id"] == "clm_xyz"
                assert ctx_ok["evidence_id"] == "evu_123"

                r_bad = client.get(
                    f"/workspaces/{ws}/documents/{doc_id}?run_id=%20%20&version=0&claim_id=&evidence_id=evu_9",
                    headers={"X-User-ID": acc},
                )
                assert r_bad.status_code == 200
                ctx_bad = captured[-1][1]
                assert ctx_bad["run_id"] is None
                assert ctx_bad["locked_version"] is None
                assert ctx_bad["claim_id"] is None
                assert ctx_bad["evidence_id"] == "evu_9"

                for bad_ver in ("abc", "9223372036854775808", "9" * 5000):
                    r_bad_ver = client.get(
                        f"/workspaces/{ws}/documents/{doc_id}/inspector?version={bad_ver}",
                        headers={"X-User-ID": acc},
                    )
                    assert r_bad_ver.status_code == 200
                    assert captured[-1][1]["locked_version"] is None

                soft_deleted_id, _ = _seed_doc(
                    ws,
                    filename="deleted_inspect.pdf",
                    deleted_at="2026-01-01T00:00:00",
                )
                r_del_insp = client.get(
                    f"/workspaces/{ws}/documents/{soft_deleted_id}/inspector",
                    headers={"X-User-ID": acc},
                )
                assert r_del_insp.status_code == 302
                assert r_del_insp.headers["Location"].endswith(f"/workspaces/{ws}/explorer")
        finally:
            template_rendered.disconnect(_record, app)


class TestBoundedOverflowAndPageBounds:
    def test_parse_positive_page_and_compute_page_count_64bit_bounds(self):
        assert _parse_positive_page(10**400) == 1
        assert _parse_positive_page(1 << 63) == 1
        assert _parse_positive_page(1e100) == 1
        assert _parse_positive_page(float(1 << 63)) == 1
        assert _parse_positive_page(float((1 << 63) - 1)) == 1
        assert _parse_positive_page(-5) == 1
        assert _parse_positive_page(float("inf")) == 1
        assert _parse_positive_page(float("nan")) == 1
        assert _parse_positive_page(True) == 1
        assert _parse_positive_page(0, default_page=10**400) == 1
        assert _parse_positive_page((1 << 63) - 1) == (1 << 63) - 1
        assert _parse_positive_page(3.0) == 3
        assert _parse_positive_page(3.5) == 1

        assert (
            compute_document_page_count(
                {"page_count": 1},
                {"pages": [{"page": 10**400, "text": "x"}], "page_count": 10**400},
            )
            == 1
        )
        assert (
            compute_document_page_count(
                {"page_count": 10**400},
                {"pages": [{"page": 1 << 63, "text": "a"}, {"page": 1e100, "text": "b"}], "page_count": 1e100},
            )
            == 2
        )
        assert (
            compute_document_page_count(
                {"page_count": float("inf")},
                {"pages": [{"page": True, "text": "a"}], "page_count": (1 << 63) - 1},
            )
            == (1 << 63) - 1
        )

    def test_huge_int_in_raw_json_does_not_500_or_crash_indexing(self, monkeypatch, tmp_path):
        storage_dir = tmp_path / "storage"
        storage_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(storage_mod, "BASE_STORAGE_DIR", storage_dir)

        ws, acc, view, _ = _seed_ws_users("ws_huge")

        doc_pages_id, _ = _seed_doc(
            ws,
            filename="huge_pages.pdf",
            doc_type="pdf_knowledge",
            raw_json={"pages": [{"page": 10**400, "text": "Trang lon"}], "page_count": 10**400},
            page_count=1,
        )
        doc_metrics_id, _ = _seed_doc(
            ws,
            filename="huge_metrics.pdf",
            doc_type="docx_knowledge",
            raw_json={
                "revenue": 10**400,
                "tables": [
                    {"page": 10**400, "headers": ["A"], "rows": [["1"]]},
                    {"page": 10**400, "rows": [["Chỉ tiêu", "Giá trị"], ["Doanh thu", "100 VND"]]},
                ],
            },
            page_count=1,
        )
        draft_id, _ = _seed_doc(
            ws,
            filename="draft_huge.pdf",
            doc_type="pdf_knowledge",
            raw_json={"full_text": "Trang lon"},
            page_count=1,
        )

        # EvidenceStore.index_document must succeed without OverflowError on huge revenue & table page
        res_metrics = EvidenceStore.index_document(ws, doc_metrics_id, force=True)
        assert res_metrics["indexed_units"] >= 3
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT unit_type, locator_json, normalized_value FROM evidence_units WHERE workspace_id = ? AND document_id = ?",
                (ws, doc_metrics_id),
            )
            units = [dict(r) for r in cur.fetchall()]
        rev_units = [u for u in units if json.loads(u["locator_json"]).get("field") == "revenue"]
        assert len(rev_units) == 1 and rev_units[0]["normalized_value"] is None
        tbl_units = [u for u in units if u["unit_type"] in ("table_row", "table_cell")]
        assert tbl_units and all(json.loads(u["locator_json"]).get("page") == 1 for u in tbl_units)

        # Run verification locking doc_pages_id (v1), then verify GET .../extraction & GET .../sources/<doc_id> return 200
        run = WorkslopVerificationService.run_verification(ws, draft_id, [doc_pages_id], created_by=acc)
        run_id = run["id"]

        with app.test_client() as client:
            r_ext = client.get(
                f"/api/v1/workspaces/{ws}/documents/{doc_pages_id}/extraction",
                headers={"X-User-ID": view},
            )
            assert r_ext.status_code == 200
            ext_body = r_ext.get_json()
            assert ext_body["success"] is True and ext_body["request_id"]
            assert ext_body["data"]["document"]["page_count"] == 1

            r_snap = client.get(
                f"/api/v1/workspaces/{ws}/verification/runs/{run_id}/sources/{doc_pages_id}",
                headers={"X-User-ID": view},
            )
            assert r_snap.status_code == 200
            snap_body = r_snap.get_json()
            assert snap_body["success"] is True and snap_body["request_id"]
            assert snap_body["data"]["document"]["page_count"] == 1

        # Simulate a run from before immutable snapshots were introduced.
        with get_db_cursor(commit=True) as cur:
            cur.execute(
                "DELETE FROM verification_source_snapshots WHERE workspace_id=? AND document_id=?",
                (ws, doc_pages_id),
            )
        ReviewService.update_field_optimistic(
            workspace_id=ws,
            document_id=doc_pages_id,
            expected_version=1,
            field_name="vendor_name",
            new_value="Updated Vendor",
            user_id=acc,
        )
        with app.test_client() as client:
            r_snap_recon = client.get(
                f"/api/v1/workspaces/{ws}/verification/runs/{run_id}/sources/{doc_pages_id}",
                headers={"X-User-ID": view},
            )
            assert r_snap_recon.status_code == 200
            recon_data = r_snap_recon.get_json()["data"]
            assert recon_data["extraction"]["reconstructed_from_evidence"] is True
            assert recon_data["document"]["page_count"] == 1
