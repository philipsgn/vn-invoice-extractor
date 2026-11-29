# -*- coding: utf-8 -*-
"""
MVP 3 (3-Way Match: PO/Contract <-> Invoice <-> Payment Allocations) Test Suite.
Covers schema & foreign key integrity, many-to-many allocations (partial & grouped),
over-allocation prevention, concurrent SQLite BEGIN IMMEDIATE guards, duplicate exact
amounts -> conflict, cash deposit exclusion, void reversal + Rule Pack 2026
recalculation, RBAC & cross-tenant isolation, audit atomicity, and UI/API safety.
"""
import hashlib
import json
import sqlite3
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(1, str(PROJECT_ROOT / "inference" / "web_app"))

import src.database as db_mod  # noqa: E402
from app import app  # noqa: E402
from src.reconcile.three_way_matcher import ThreeWayMatcher  # noqa: E402
from src.rules.rule_pack import evaluate_workspace_same_day_non_cash  # noqa: E402


def _seed_ws_and_users(roles=("admin", "chief", "auditor", "accountant", "viewer")):
    ws_id = f"ws_3way_{uuid.uuid4().hex[:8]}"
    users = {}
    with db_mod.get_db_cursor(commit=True) as cur:
        owner_id = f"usr_owner_{uuid.uuid4().hex[:8]}"
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Owner', 'admin')",
            (owner_id, f"{owner_id}@test.vn"),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, f"WS {ws_id}", ws_id, owner_id),
        )
        for r in roles:
            uid = f"usr_{r}_{uuid.uuid4().hex[:8]}"
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
                (uid, f"{uid}@test.vn", r.title(), r),
            )
            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                (f"wm_{uuid.uuid4().hex[:8]}", ws_id, uid, r),
            )
            users[r] = uid
    return ws_id, users


def _seed_doc(
    ws_id: str,
    *,
    filename: str,
    doc_type: str,
    invoice_type: str,
    invoice_number: str,
    invoice_date: str,
    vendor_name: str,
    vendor_tax_id: str,
    total_amount: float,
    buyer_name: str = "Cong ty Mua ABC",
    buyer_tax_id: str = "0101234567",
    payment_method: str = "",
    raw_json: dict = None,
    status: str = "needs_review",
    version: int = 1,
    line_items: list = None,
) -> str:
    doc_id = f"doc_{uuid.uuid4().hex[:10]}"
    ext_id = f"ext_{uuid.uuid4().hex[:10]}"
    net_amt = round(total_amount / 1.1, 2) if doc_type == "pdf_invoice" else total_amount
    vat_amt = round(total_amount - net_amt, 2) if doc_type == "pdf_invoice" else 0.0
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO documents (
                id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, page_count, status
            ) VALUES (?, ?, ?, '', 128, 'application/pdf', ?, ?, 1, ?)
            """,
            (doc_id, ws_id, filename, hashlib.sha256(f"{ws_id}:{doc_id}".encode()).hexdigest(), doc_type, status),
        )
        cur.execute(
            """
            INSERT INTO extractions (
                id, document_id, version, is_current, engine, invoice_type, invoice_number,
                invoice_date, vendor_name, vendor_tax_id, buyer_name, buyer_tax_id,
                net_amount, vat_amount, total_amount, payment_method, raw_json
            ) VALUES (?, ?, ?, 1, 'test_3way', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ext_id, doc_id, version, invoice_type, invoice_number, invoice_date,
                vendor_name, vendor_tax_id, buyer_name, buyer_tax_id,
                net_amt, vat_amt, total_amount, payment_method,
                json.dumps(raw_json or {}, ensure_ascii=False),
            ),
        )
        for idx, it in enumerate(line_items or [], start=1):
            cur.execute(
                """
                INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, total_amount, vat_amount)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    f"li_{uuid.uuid4().hex[:8]}", ext_id, idx,
                    it["description"], it.get("unit", "Goi"),
                    it.get("quantity", 1), it.get("unit_price", it["total_amount"]), it["total_amount"],
                ),
            )
    return doc_id


def _seed_bank_tx(
    ws_id: str,
    *,
    tx_date: str,
    amount: int,
    description: str,
    ref_no: str,
    counterpart_name: str = "Cong ty Ban XYZ",
) -> str:
    btx_id = f"btx_{uuid.uuid4().hex[:10]}"
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO bank_transactions (
                id, workspace_id, transaction_date, amount, description, reference_no, counterpart_name
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (btx_id, ws_id, tx_date, int(amount), description, ref_no, counterpart_name),
        )
    return btx_id


def test_migration_0011_tables_and_fk_integrity():
    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r["name"] for r in cur.fetchall()}
        assert {"match_runs", "match_links", "payment_allocations"}.issubset(tables)
        assert len(tables) >= 29
        cur.execute("PRAGMA foreign_key_check")
        assert cur.fetchall() == []


def test_po_multiple_invoices_and_exceeds_po_conflict():
    ws_id, users = _seed_ws_and_users()
    po_id = _seed_doc(
        ws_id,
        filename="po_2026_001.pdf",
        doc_type="contract_quote",
        invoice_type="HOP_DONG_BAO_GIA",
        invoice_number="PO-2026-001",
        invoice_date="2026-07-01",
        vendor_name="Cong ty Ban XYZ",
        vendor_tax_id="0309998888",
        total_amount=10_000_000.0,
        version=2,
        line_items=[{"description": "May chu rack", "unit_price": 5_000_000.0, "total_amount": 10_000_000.0}],
    )
    inv1 = _seed_doc(
        ws_id,
        filename="hd_01.pdf",
        doc_type="pdf_invoice",
        invoice_type="GTGT",
        invoice_number="000101",
        invoice_date="2026-07-10",
        vendor_name="Cong ty Ban XYZ",
        vendor_tax_id="0309998888",
        total_amount=4_000_000.0,
        raw_json={"po_number": "PO-2026-001"},
        line_items=[{"description": "May chu rack", "unit_price": 4_000_000.0, "total_amount": 4_000_000.0}],
    )
    inv2 = _seed_doc(
        ws_id,
        filename="hd_02.pdf",
        doc_type="pdf_invoice",
        invoice_type="GTGT",
        invoice_number="000102",
        invoice_date="2026-07-12",
        vendor_name="Cong ty Ban XYZ",
        vendor_tax_id="0309998888",
        total_amount=6_000_000.0,
        raw_json={"po_number": "PO-2026-001"},
    )
    inv3 = _seed_doc(
        ws_id,
        filename="hd_03.pdf",
        doc_type="pdf_invoice",
        invoice_type="GTGT",
        invoice_number="000103",
        invoice_date="2026-07-14",
        vendor_name="Cong ty Ban XYZ",
        vendor_tax_id="0309998888",
        total_amount=3_000_000.0,
        raw_json={"po_number": "PO-2026-001"},
    )

    run_out = ThreeWayMatcher.run_three_way_match(ws_id, created_by=users["auditor"])
    assert run_out["summary"]["po_links_created"] == 3
    assert run_out["summary"]["conflicts_detected"] >= 1

    view = ThreeWayMatcher.get_workspace_three_way_view(ws_id)
    by_id = {it["document_id"]: it for it in view["items"]}
    assert by_id[inv1]["po_links"][0]["po_source_version"] == 2
    assert by_id[inv1]["po_links"][0]["status"] == "partial"
    assert by_id[inv2]["po_links"][0]["status"] == "partial"
    assert by_id[inv3]["po_links"][0]["status"] == "conflict"
    assert by_id[inv3]["po_links"][0]["evidence"]["conflict_reason"] == "EXCEEDS_PO_VALUE"


def test_partial_installment_payments_and_rule_pack_recalculation():
    ws_id, users = _seed_ws_and_users()
    inv_id = _seed_doc(
        ws_id,
        filename="inv_6m.pdf",
        doc_type="pdf_invoice",
        invoice_type="GTGT",
        invoice_number="000600",
        invoice_date="2026-07-15",
        vendor_name="Nha cung cap A",
        vendor_tax_id="0105556667",
        total_amount=6_000_000.0,
        status="needs_review",
    )
    tx1 = _seed_bank_tx(
        ws_id, tx_date="2026-07-15", amount=2_500_000,
        description="Thanh toan dot 1 HD 000600", ref_no="FT260715_1",
    )
    unc2 = _seed_doc(
        ws_id,
        filename="unc_dot2.pdf",
        doc_type="bank_voucher",
        invoice_type="CHUNG_TU_NGAN_HANG",
        invoice_number="UNC-002",
        invoice_date="2026-07-18",
        vendor_name="Nha cung cap A",
        vendor_tax_id="0105556667",
        total_amount=3_500_000.0,
        raw_json={"doc_category": "bank_voucher", "memo": "Thanh toan dot 2 HD 000600"},
    )

    # Candidate run stays unreviewed (must NOT pass Rule Pack yet)
    ThreeWayMatcher.run_three_way_match(ws_id, created_by=users["auditor"])
    rp_before = evaluate_workspace_same_day_non_cash(ws_id, inv_id)
    assert rp_before["status"] != "PASS"

    view1 = ThreeWayMatcher.get_workspace_three_way_view(ws_id)
    links = view1["items"][0]["payment_links"]
    assert len(links) == 2

    # Confirm installment 1 (2.5M / 6M) -> still partial, Rule Pack still not PASS
    btx_link = next(l for l in links if l["payment_kind"] == "bank_tx")
    ThreeWayMatcher.confirm_match_link(ws_id, btx_link["id"], user_id=users["auditor"])
    rp_partial = evaluate_workspace_same_day_non_cash(ws_id, inv_id)
    assert rp_partial["status"] != "PASS"
    view_partial = ThreeWayMatcher.get_workspace_three_way_view(ws_id)
    assert view_partial["items"][0]["three_way_status"] == "partial"
    ThreeWayMatcher.run_three_way_match(ws_id, created_by=users["auditor"])
    links = ThreeWayMatcher.get_workspace_three_way_view(ws_id)["items"][0]["payment_links"]
    assert next(link for link in links if link["payment_kind"] == "bank_tx")["id"] == btx_link["id"]

    # Confirm installment 2 via UNC (3.5M -> total 6M) -> Rule Pack PASS & status independent of doc_status
    vch_link = next(l for l in links if l["payment_kind"] == "bank_voucher")
    ThreeWayMatcher.confirm_match_link(ws_id, vch_link["id"], user_id=users["auditor"])
    rp_full = evaluate_workspace_same_day_non_cash(ws_id, inv_id)
    assert rp_full["status"] == "PASS"
    assert rp_full["payment_allocated_vnd"] == 6_000_000.0
    assert set(rp_full["evidence_ids"]) == {tx1, unc2}

    view_full = ThreeWayMatcher.get_workspace_three_way_view(ws_id)
    assert view_full["items"][0]["three_way_status"] == "reviewed"
    assert view_full["items"][0]["doc_status"] == "needs_review"


def test_grouped_single_payment_across_multiple_invoices_and_over_allocation():
    ws_id, users = _seed_ws_and_users()
    inv_a = _seed_doc(
        ws_id,
        filename="inv_a_3m.pdf",
        doc_type="pdf_invoice",
        invoice_type="GTGT",
        invoice_number="000701",
        invoice_date="2026-07-20",
        vendor_name="Nha cung cap B",
        vendor_tax_id="0301112223",
        total_amount=3_000_000.0,
    )
    inv_b = _seed_doc(
        ws_id,
        filename="inv_b_5m.pdf",
        doc_type="pdf_invoice",
        invoice_type="GTGT",
        invoice_number="000702",
        invoice_date="2026-07-20",
        vendor_name="Nha cung cap B",
        vendor_tax_id="0301112223",
        total_amount=5_000_000.0,
    )
    inv_c = _seed_doc(
        ws_id,
        filename="inv_c_1m.pdf",
        doc_type="pdf_invoice",
        invoice_type="GTGT",
        invoice_number="000703",
        invoice_date="2026-07-20",
        vendor_name="Nha cung cap B",
        vendor_tax_id="0301112223",
        total_amount=1_000_000.0,
    )
    btx_8m = _seed_bank_tx(
        ws_id, tx_date="2026-07-21", amount=8_000_000,
        description="Tra gop HD 000701 va HD 000702", ref_no="FT_GROUP_8M",
    )

    ThreeWayMatcher.create_manual_allocation(
        ws_id, inv_a, payment_kind="bank_tx", bank_transaction_id=btx_8m,
        allocated_amount_vnd=3_000_000, user_id=users["auditor"], confirm=True,
    )
    ThreeWayMatcher.create_manual_allocation(
        ws_id, inv_b, payment_kind="bank_tx", bank_transaction_id=btx_8m,
        allocated_amount_vnd=5_000_000, user_id=users["auditor"], confirm=True,
    )

    assert evaluate_workspace_same_day_non_cash(ws_id, inv_a)["status"] == "PASS"
    assert evaluate_workspace_same_day_non_cash(ws_id, inv_b)["status"] == "PASS"

    # Over-allocating remaining 0 VND of btx_8m to inv_c MUST fail
    with pytest.raises(ValueError, match="vượt quá"):
        ThreeWayMatcher.create_manual_allocation(
            ws_id, inv_c, payment_kind="bank_tx", bank_transaction_id=btx_8m,
            allocated_amount_vnd=500_000, user_id=users["auditor"], confirm=True,
        )

    # Duplicate active allocation on (inv_a, btx_8m) MUST fail
    with pytest.raises(ValueError):
        ThreeWayMatcher.create_manual_allocation(
            ws_id, inv_a, payment_kind="bank_tx", bank_transaction_id=btx_8m,
            allocated_amount_vnd=100_000, user_id=users["auditor"], confirm=True,
        )


def test_concurrent_payment_allocations_cannot_overcommit_transaction():
    ws_id, users = _seed_ws_and_users()
    inv1 = _seed_doc(
        ws_id, filename="c1.pdf", doc_type="pdf_invoice", invoice_type="GTGT",
        invoice_number="000801", invoice_date="2026-08-01",
        vendor_name="Vendor C", vendor_tax_id="0107778889", total_amount=5_000_000.0,
    )
    inv2 = _seed_doc(
        ws_id, filename="c2.pdf", doc_type="pdf_invoice", invoice_type="GTGT",
        invoice_number="000802", invoice_date="2026-08-02",
        vendor_name="Vendor C", vendor_tax_id="0107778889", total_amount=5_000_000.0,
    )
    btx_5m = _seed_bank_tx(
        ws_id, tx_date="2026-08-02", amount=5_000_000,
        description="Chuyen khoan thanh toan", ref_no="FT_CONC_5M",
    )

    def _worker(target_inv):
        try:
            ThreeWayMatcher.create_manual_allocation(
                ws_id, target_inv, payment_kind="bank_tx", bank_transaction_id=btx_5m,
                allocated_amount_vnd=5_000_000, user_id=users["auditor"], confirm=True,
            )
            return "ok"
        except Exception as exc:
            return f"err:{exc}"
        finally:
            db_mod.reset_connection()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_worker, [inv1, inv2]))

    assert outcomes.count("ok") == 1
    assert sum(1 for o in outcomes if o.startswith("err:")) == 1

    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute(
            "SELECT COALESCE(SUM(allocated_amount_vnd), 0) AS total_used FROM payment_allocations WHERE workspace_id = ? AND bank_transaction_id = ? AND allocation_status = 'active'",
            (ws_id, btx_5m),
        )
        assert float(cur.fetchone()["total_used"]) == 5_000_000.0


def test_two_transactions_same_amount_conflict_and_cash_deposit_excluded():
    ws_id, users = _seed_ws_and_users()
    inv_amb = _seed_doc(
        ws_id, filename="amb.pdf", doc_type="pdf_invoice", invoice_type="GTGT",
        invoice_number="000901", invoice_date="2026-08-05",
        vendor_name="Vendor D", vendor_tax_id="0304445556", total_amount=5_500_000.0,
    )
    _seed_bank_tx(ws_id, tx_date="2026-08-05", amount=5_500_000, description="Chuyen tien dich vu", ref_no="FT_AMB_1")
    _seed_bank_tx(ws_id, tx_date="2026-08-06", amount=5_500_000, description="Thanh toan phi tu van",
                  ref_no="FT_AMB_2", counterpart_name="Vendor D")

    res = ThreeWayMatcher.run_three_way_match(ws_id, created_by=users["auditor"])
    assert res["summary"]["conflicts_detected"] == 2
    view = ThreeWayMatcher.get_workspace_three_way_view(ws_id)
    assert view["items"][0]["three_way_status"] == "conflict"
    assert evaluate_workspace_same_day_non_cash(ws_id, inv_amb)["status"] != "PASS"

    # Cash deposit directly into seller's bank account MUST NEVER satisfy Rule Pack even if confirmed
    inv_cash = _seed_doc(
        ws_id, filename="cash_dep.pdf", doc_type="pdf_invoice", invoice_type="GTGT",
        invoice_number="000902", invoice_date="2026-08-07",
        vendor_name="Vendor E", vendor_tax_id="0304445557", total_amount=6_000_000.0,
    )
    btx_cash = _seed_bank_tx(
        ws_id, tx_date="2026-08-07", amount=6_000_000,
        description="Nop tien mat vao tai khoan ben ban HD 000902", ref_no="CASH_01",
    )
    alloc = ThreeWayMatcher.create_manual_allocation(
        ws_id, inv_cash, payment_kind="bank_tx", bank_transaction_id=btx_cash,
        allocated_amount_vnd=6_000_000, user_id=users["auditor"], confirm=True,
    )
    assert alloc["cash_deposit_excluded"] is True
    rp_cash = evaluate_workspace_same_day_non_cash(ws_id, inv_cash)
    assert rp_cash["status"] == "WARNING"
    assert rp_cash["non_cash_verified"] is False


def test_void_reversal_frees_funds_recalculates_rule_pack_and_atomic_audit_rollback():
    from src.services.export_service import ExportService

    ws_id, users = _seed_ws_and_users()
    inv1 = _seed_doc(
        ws_id, filename="v1.pdf", doc_type="pdf_invoice", invoice_type="GTGT",
        invoice_number="000951", invoice_date="2026-08-10",
        vendor_name="Vendor F", vendor_tax_id="0103334445", total_amount=7_000_000.0,
    )
    inv2 = _seed_doc(
        ws_id, filename="v2.pdf", doc_type="pdf_invoice", invoice_type="GTGT",
        invoice_number="000952", invoice_date="2026-08-11",
        vendor_name="Vendor F", vendor_tax_id="0103334445", total_amount=7_000_000.0,
    )
    btx = _seed_bank_tx(
        ws_id, tx_date="2026-08-11", amount=7_000_000,
        description="CK thanh toan", ref_no="FT_VOID_7M",
    )

    created = ThreeWayMatcher.create_manual_allocation(
        ws_id, inv1, payment_kind="bank_tx", bank_transaction_id=btx,
        allocated_amount_vnd=7_000_000, user_id=users["auditor"], confirm=True,
    )
    assert evaluate_workspace_same_day_non_cash(ws_id, inv1)["status"] == "PASS"
    assert ExportService._load_invoices_for_export(ws_id, [inv1])[0]["rule_evaluation"]["status"] == "PASS"

    # Void link -> frees 7M, revokes PASS back to WARNING, logs audit_log
    ThreeWayMatcher.void_match_link(ws_id, created["link_id"], user_id=users["auditor"], reason="Hoan huy giao dich")
    assert evaluate_workspace_same_day_non_cash(ws_id, inv1)["status"] == "WARNING"
    assert ExportService._load_invoices_for_export(ws_id, [inv1])[0]["rule_evaluation"]["status"] == "WARNING"

    # Now btx can be allocated to inv2
    reused = ThreeWayMatcher.create_manual_allocation(
        ws_id, inv2, payment_kind="bank_tx", bank_transaction_id=btx,
        allocated_amount_vnd=7_000_000, user_id=users["auditor"], confirm=True,
    )
    assert reused["is_reviewed"] is True
    assert evaluate_workspace_same_day_non_cash(ws_id, inv2)["status"] == "PASS"

    # Audit failure rollback check: force trigger abort on audit_log
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute("""
            CREATE TEMP TRIGGER abort_audit_insert_3way BEFORE INSERT ON audit_log
            BEGIN SELECT RAISE(ABORT, 'simulated audit failure'); END;
        """)
    try:
        with pytest.raises(Exception, match="simulated audit failure"):
            ThreeWayMatcher.void_match_link(ws_id, reused["link_id"], user_id=users["auditor"], reason="Should rollback")
    finally:
        with db_mod.get_db_cursor(commit=True) as cur:
            cur.execute("DROP TRIGGER IF EXISTS abort_audit_insert_3way")

    # Void rolled back cleanly -> inv2 STILL PASS
    assert evaluate_workspace_same_day_non_cash(ws_id, inv2)["status"] == "PASS"


def test_three_way_api_rbac_cross_tenant_and_ui_template(monkeypatch):
    ws_a, users_a = _seed_ws_and_users()
    ws_b, users_b = _seed_ws_and_users()
    inv_a = _seed_doc(
        ws_a, filename="api_a.pdf", doc_type="pdf_invoice", invoice_type="GTGT",
        invoice_number="001001", invoice_date="2026-09-01",
        vendor_name="Vendor G", vendor_tax_id="0308887776", total_amount=6_000_000.0,
    )
    btx_a = _seed_bank_tx(
        ws_a, tx_date="2026-09-01", amount=6_000_000,
        description="TT HD 001001", ref_no="FT_API_6M",
    )

    client = app.test_client()

    # Viewer can GET, blocked 403 on write endpoints
    assert client.get(f"/api/v1/workspaces/{ws_a}/reconcile/three-way", headers={"X-User-ID": users_a["viewer"]}).status_code == 200
    assert client.post(f"/api/v1/workspaces/{ws_a}/reconcile/three-way/runs", json={}, headers={"X-User-ID": users_a["viewer"]}).status_code == 403

    # Accountant blocked 403 on reconciliation write operations
    assert client.post(
        f"/api/v1/workspaces/{ws_a}/reconcile/three-way/links",
        json={"link_type": "invoice_payment", "invoice_document_id": inv_a, "payment_kind": "bank_tx", "bank_transaction_id": btx_a},
        headers={"X-User-ID": users_a["accountant"]},
    ).status_code == 403

    # Cross-tenant ws_b user blocked 403 from ws_a
    assert client.get(f"/api/v1/workspaces/{ws_a}/reconcile/three-way", headers={"X-User-ID": users_b["admin"]}).status_code == 403
    assert client.post(
        f"/api/v1/workspaces/{ws_a}/reconcile/three-way/runs",
        json={},
        headers={"X-User-ID": users_b["auditor"]},
    ).status_code == 403

    # Malformed non-JSON payload returns 400 with request_id (no HTTP 500)
    bad = client.post(
        f"/api/v1/workspaces/{ws_a}/reconcile/three-way/links",
        data="not-json",
        content_type="text/plain",
        headers={"X-User-ID": users_a["auditor"]},
    )
    assert bad.status_code == 400
    assert "request_id" in bad.get_json()["error"]

    # Auditor allocates & confirms, then voids via REST API
    create_resp = client.post(
        f"/api/v1/workspaces/{ws_a}/reconcile/three-way/links",
        json={
            "link_type": "invoice_payment",
            "invoice_document_id": inv_a,
            "payment_kind": "bank_tx",
            "bank_transaction_id": btx_a,
            "allocated_amount_vnd": "6.000.000",
            "confirm": False,
        },
        headers={"X-User-ID": users_a["auditor"]},
    )
    assert create_resp.status_code == 201
    link_id = create_resp.get_json()["data"]["link_id"]

    # Auditor still blocked 403 from approving document status (independent workflow)
    assert client.post(
        f"/api/v1/workspaces/{ws_a}/documents/{inv_a}/review",
        json={"action": "approve"},
        headers={"X-User-ID": users_a["auditor"]},
    ).status_code == 403

    conf_resp = client.post(
        f"/api/v1/workspaces/{ws_a}/reconcile/three-way/links/{link_id}/confirm",
        json={},
        headers={"X-User-ID": users_a["auditor"]},
    )
    assert conf_resp.status_code == 200
    routes = [
        ("GET", ""),
        ("POST", "/runs"),
        ("POST", "/links"),
        ("POST", f"/links/{link_id}/confirm"),
        ("POST", f"/links/{link_id}/void"),
    ]
    base = f"/api/v1/workspaces/{ws_a}/reconcile/three-way"
    for method, endpoint in routes:
        assert client.open(base + endpoint, method=method, json={},
                           headers={"X-User-ID": users_b["auditor"]}).status_code == 403
        if method == "POST":
            for role in ("viewer", "accountant"):
                assert client.post(base + endpoint, json={}, headers={"X-User-ID": users_a[role]}).status_code == 403
    with monkeypatch.context() as changed:
        changed.setitem(app.config, "TESTING", False)
        for method, endpoint in routes:
            assert client.open(base + endpoint, method=method, json={},
                               headers={"X-User-ID": users_a["auditor"]}).status_code == 401

    void_resp = client.post(
        f"/api/v1/workspaces/{ws_a}/reconcile/three-way/links/{link_id}/void",
        json={"reason": "API void test"},
        headers={"X-User-ID": users_a["auditor"]},
    )
    assert void_resp.status_code == 200

    # SSR HTML check for 3-Way Match tab in reconcile.html
    html_resp = client.get(f"/workspaces/{ws_a}/reconcile", headers={"X-User-ID": users_a["auditor"]})
    assert html_resp.status_code == 200
    body_text = html_resp.get_data(as_text=True)
    assert "panel-three-way" in body_text
    assert "threeway-alloc-modal" in body_text


def _audit_invoice(ws, number, amount=6_000_000):
    return _seed_doc(ws, filename=f"{number}.pdf", doc_type="pdf_invoice", invoice_type="GTGT",
                     invoice_number=number, invoice_date="2026-07-15",
                     vendor_name="Vendor A", vendor_tax_id="0105556667", total_amount=amount)


def test_day7_strict_amounts_and_fake_voucher_rejected():
    ws, users = _seed_ws_and_users()
    inv = _audit_invoice(ws, "000701")
    other = _audit_invoice(ws, "000702", 10_000_000)
    tx = _seed_bank_tx(ws, tx_date="2026-07-15", amount=6_000_000, description="Chuyen khoan", ref_no="FT")
    with pytest.raises(ValueError, match="chứng từ UNC"):
        ThreeWayMatcher.create_manual_allocation(ws, inv, payment_kind="bank_voucher", payment_document_id=other)
    ThreeWayMatcher.create_manual_allocation(
        ws, inv, payment_kind="bank_tx", bank_transaction_id=tx, allocated_amount_vnd=5_999_999,
        user_id=users["auditor"],
    )
    assert evaluate_workspace_same_day_non_cash(ws, inv)["non_cash_verified"] is False
    item = next(row for row in ThreeWayMatcher.get_workspace_three_way_view(ws)["items"] if row["document_id"] == inv)
    assert item["three_way_status"] == "partial" and item["remaining_due_vnd"] == 1
    with pytest.raises(ValueError, match="số dư"):
        ThreeWayMatcher.create_manual_allocation(ws, other, payment_kind="bank_tx",
                                                bank_transaction_id=tx, allocated_amount_vnd=2)


def test_day7_legacy_and_three_way_cannot_share_a_bank_transaction():
    from src.reconcile.bank_matcher import BankMatcher

    ws, users = _seed_ws_and_users()
    inv = _audit_invoice(ws, "000711")
    other = _audit_invoice(ws, "000712")
    tx = _seed_bank_tx(ws, tx_date="2026-07-15", amount=6_000_000, description="Chuyen khoan", ref_no="FT")
    assert BankMatcher.match_manual(ws, inv, tx)["success"]
    with pytest.raises(ValueError, match="đối soát sao kê"):
        ThreeWayMatcher.create_manual_allocation(ws, other, payment_kind="bank_tx", bank_transaction_id=tx)
    assert BankMatcher.unmatch(ws, inv)
    ThreeWayMatcher.create_manual_allocation(
        ws, other, payment_kind="bank_tx", bank_transaction_id=tx, allocated_amount_vnd=3_000_000,
        user_id=users["auditor"],
    )
    with pytest.raises(ValueError, match="Giao dịch"):
        BankMatcher.match_manual(ws, inv, tx)


def test_day7_deleted_voucher_revokes_proof_and_voids_allocation():
    from src.services.document_service import DocumentService

    ws, users = _seed_ws_and_users()
    inv = _audit_invoice(ws, "000721")
    voucher = _seed_doc(ws, filename="unc.pdf", doc_type="invoice_pdf_digital", invoice_type="UY_NHIEM_CHI",
                        invoice_number="UNC-01", invoice_date="2026-07-15", vendor_name="Vendor A",
                        vendor_tax_id="0105556667", total_amount=6_000_000, raw_json={"memo": "Chuyen khoan"})
    allocation = ThreeWayMatcher.create_manual_allocation(ws, inv, payment_kind="bank_voucher",
        payment_document_id=voucher, user_id=users["auditor"])
    assert evaluate_workspace_same_day_non_cash(ws, inv)["non_cash_verified"] is True
    assert DocumentService.soft_delete_document(ws, voucher, user_id=users["auditor"])
    assert evaluate_workspace_same_day_non_cash(ws, inv)["non_cash_verified"] is False
    with db_mod.get_db_cursor(commit=False) as cur:
        assert cur.execute("SELECT allocation_status FROM payment_allocations WHERE id=?",
                           (allocation["allocation_id"],)).fetchone()[0] == "voided"
        assert cur.execute("SELECT status FROM match_links WHERE id=?", (allocation["link_id"],)).fetchone()[0] == "voided"
        assert cur.execute("PRAGMA foreign_key_check").fetchall() == []


def test_day7_po_deferred_terms_follow_reviewed_link_and_rerun():
    ws, users = _seed_ws_and_users()
    inv = _audit_invoice(ws, "000731")
    po = _seed_doc(ws, filename="po.pdf", doc_type="contract_quote", invoice_type="HOP_DONG_BAO_GIA",
                   invoice_number="PO-731", invoice_date="2026-07-01", vendor_name="Vendor A",
                   vendor_tax_id="0105556667", total_amount=6_000_000,
                   raw_json={"payment_terms": "Trả chậm", "payment_due_date": "2026-08-15"})
    pending = ThreeWayMatcher.create_manual_po_link(ws, inv, po, user_id=users["auditor"], confirm=False)
    prior = evaluate_workspace_same_day_non_cash(ws, inv, evaluation_date="2026-07-16")
    ThreeWayMatcher.confirm_match_link(ws, pending["link_id"], user_id=users["auditor"])
    reviewed = evaluate_workspace_same_day_non_cash(ws, inv, evaluation_date="2026-07-16")
    assert reviewed["trigger"] == "DEFERRED_PENDING_DUE_DATE"
    assert reviewed["snapshot"]["payment_due_date"] == "2026-08-15"
    ThreeWayMatcher.run_three_way_match(ws, created_by=users["auditor"])
    assert len(ThreeWayMatcher.get_workspace_three_way_view(ws)["items"][0]["po_links"]) == 1
    ThreeWayMatcher.void_match_link(ws, pending["link_id"], user_id=users["auditor"])
    assert evaluate_workspace_same_day_non_cash(ws, inv, evaluation_date="2026-07-16")["trigger"] == prior["trigger"]


def test_day7_auditor_reject_and_invalid_source_id():
    ws, users = _seed_ws_and_users()
    inv = _audit_invoice(ws, "000741")
    headers = {"X-User-ID": users["auditor"]}
    with app.test_client() as client:
        root = f"/api/v1/workspaces/{ws}"
        rejected = client.post(f"{root}/documents/{inv}/review", json={"action": "reject"}, headers=headers)
        assert rejected.status_code == 403
        bad = client.post(f"{root}/reconcile/three-way/links", headers=headers, json={
            "link_type": "invoice_payment", "invoice_document_id": inv,
            "payment_kind": "bank_tx", "bank_transaction_id": [],
        })
        assert bad.status_code == 400 and bad.get_json()["error"]["request_id"]


def test_day7_bank_tenant_guard_and_run_detachment():
    ws, _ = _seed_ws_and_users()
    other, _ = _seed_ws_and_users()
    inv = _audit_invoice(ws, "000751")
    tx = _seed_bank_tx(other, tx_date="2026-07-15", amount=6_000_000, description="CK", ref_no="FT")
    with db_mod.get_db_cursor(commit=True) as cur:
        with pytest.raises(sqlite3.IntegrityError, match="different workspace"):
            cur.execute("""INSERT INTO match_links (id,workspace_id,link_type,invoice_document_id,
                        payment_kind,bank_transaction_id) VALUES (?,?,?,?,?,?)""",
                        ("foreign-link", ws, "invoice_payment", inv, "bank_tx", tx))
        cur.execute("INSERT INTO match_runs (id,workspace_id) VALUES (?,?)", ("audit-day7-run", ws))
        cur.execute("""INSERT INTO match_links (id,workspace_id,run_id,link_type,invoice_document_id)
                    VALUES (?,?,?,?,?)""", ("audit-day7-link", ws, "audit-day7-run", "po_invoice", inv))
        cur.execute("DELETE FROM match_runs WHERE id=? AND workspace_id=?", ("audit-day7-run", ws))
        row = cur.execute("SELECT workspace_id,run_id FROM match_links WHERE id=?", ("audit-day7-link",)).fetchone()
        assert tuple(row) == (ws, None)
        assert cur.execute("PRAGMA foreign_key_check").fetchall() == []


def test_remaining_po_excludes_conflicted_links_and_healthcheck_respects_model_env(tmp_path, monkeypatch):
    ws, users = _seed_ws_and_users()
    po = _seed_doc(
        ws,
        filename="po_99.pdf",
        doc_type="contract_quote",
        invoice_type="HOP_DONG_BAO_GIA",
        invoice_number="HD-2026-99",
        invoice_date="2026-07-01",
        vendor_name="Vendor A",
        vendor_tax_id="0105556667",
        total_amount=10_000_000,
    )
    inv_ok = _audit_invoice(ws, "000801", amount=4_000_000)
    inv_over = _audit_invoice(ws, "000802", amount=8_000_000)
    ThreeWayMatcher.create_manual_po_link(ws, inv_ok, po, user_id=users["auditor"], confirm=True)
    res_over = ThreeWayMatcher.create_manual_po_link(ws, inv_over, po, user_id=users["auditor"], confirm=True)
    assert res_over["status"] == "conflict"

    view = ThreeWayMatcher.get_workspace_three_way_view(ws)
    po_entry = next(p for p in view["po_documents"] if p["document_id"] == po)
    assert po_entry["remaining_po_vnd"] == 6_000_000.0

    # Verify healthcheck honors MODEL_PATH_ALL_IN_ONE env var with real weight check
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import healthcheck  # noqa: E402

    fake_model_dir = tmp_path / "custom_all_in_one"
    fake_model_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MODEL_PATH_ALL_IN_ONE", str(fake_model_dir))
    assert healthcheck.check_system_health()["components"]["models"]["layoutlmv3_present"] is False

    (fake_model_dir / "model.safetensors").write_bytes(b"weights")
    assert healthcheck.check_system_health()["components"]["models"]["layoutlmv3_present"] is True
