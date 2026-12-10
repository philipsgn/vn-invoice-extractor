# -*- coding: utf-8 -*-
"""
End-to-End Integration Tests for P1 Wiring:
  1. Duplicate payment detected during BankMatcher.reconcile_invoice persists FAIL
     to `validations` and hard-blocks ExportService.create_export_batch (`PRECHECK_FAILED`).
  2. Authenticated Flask CoA API endpoints enforce server-side RBAC (`401` / `403` / `200`),
     log `COA_RULE_APPROVED` to `audit_log`, persist suggestions to `accounting_suggestions`
     via BankMatcher, and isolate workspaces.
"""
import sys
import uuid
from pathlib import Path
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app  # noqa: E402
from src.database import get_db_cursor
from src.reconcile.bank_matcher import BankMatcher
from src.services.export_service import ExportError, ExportService


def _seed_full_ws() -> dict:
    ws_id = f"ws_p1e2e_{uuid.uuid4().hex[:8]}"
    chief_id = f"usr_chief_{uuid.uuid4().hex[:8]}"
    acct_id = f"usr_acct_{uuid.uuid4().hex[:8]}"
    viewer_id = f"usr_view_{uuid.uuid4().hex[:8]}"
    doc_inv = f"doc_inv_{uuid.uuid4().hex[:8]}"
    ext_id = f"ext_inv_{uuid.uuid4().hex[:8]}"

    with get_db_cursor(commit=True) as cur:
        for uid, role in ((chief_id, "chief"), (acct_id, "accountant"), (viewer_id, "viewer")):
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
                (uid, f"{uid}@test.vn", role.title(), role),
            )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, "P1 E2E WS", ws_id, chief_id),
        )
        for uid, role in ((chief_id, "chief"), (acct_id, "accountant"), (viewer_id, "viewer")):
            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid, role),
            )
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'inv_p1.xml', '/tmp/inv_p1.xml', 100, 'text/xml', ?, 'gtgt', 'approved')",
            (doc_inv, ws_id, uuid.uuid4().hex),
        )
        cur.execute(
            "INSERT INTO extractions (id, document_id, version, is_current, invoice_number, invoice_date, "
            "vendor_name, vendor_tax_id, buyer_name, buyer_tax_id, net_amount, vat_amount, total_amount, payment_method) "
            "VALUES (?, ?, 1, 1, '0000102', '2026-11-12', 'CONG TY CLOUD VN', '0313456789', 'CONG TY MINH ANH', '0318889991', 10000000, 1000000, 11000000, 'CK')",
            (ext_id, doc_inv),
        )
        cur.execute(
            "INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, total_amount, vat_rate, vat_amount) "
            "VALUES (?, ?, 1, 'Dich vu may chu dac biet theo hop dong rieng', 'Goi', 1, 10000000, 10000000, 10, 1000000)",
            (f"li_{uuid.uuid4().hex[:8]}", ext_id),
        )
    return {
        "ws_id": ws_id,
        "chief_id": chief_id,
        "acct_id": acct_id,
        "viewer_id": viewer_id,
        "doc_inv": doc_inv,
        "ext_id": ext_id,
    }


def test_duplicate_payment_in_reconcile_blocks_export_precheck():
    ctx = _seed_full_ws()
    # Import two bank rows with identical reference FT26316001 & 11,000,000 VND
    dup_csv = (
        "Transaction Date,Reference,Debit,Description,Counterpart Account\n"
        "2026-11-12,FT26316001,11000000,CK HD 0000102 MST 0313456789,19034567890011\n"
        "2026-11-12,FT26316001,11000000,CK HD 0000102 MST 0313456789,19034567890011\n"
    ).encode("utf-8")
    BankMatcher.import_bank_statement(ctx["ws_id"], "tcb_dup.csv", dup_csv)

    rec = BankMatcher.reconcile_invoice(ctx["ws_id"], ctx["doc_inv"], auto_commit=True)
    assert rec["duplicate_payment_rule"]["status"] == "FAIL"
    assert rec["duplicate_payment_rule"]["match_type"] == "EXACT_REFERENCE_AMOUNT"

    precheck = ExportService.validate_and_precheck(ctx["ws_id"], [ctx["doc_inv"]])
    assert precheck["failed_validation_count"] == 1
    assert precheck["can_export"] is False

    with pytest.raises(ExportError) as exc_info:
        ExportService.create_export_batch(
            workspace_id=ctx["ws_id"],
            user_id=ctx["chief_id"],
            batch_type="misa_sme_2024",
            document_ids=[ctx["doc_inv"]],
        )
    assert exc_info.value.code == "PRECHECK_FAILED"


def test_reconciliation_retires_stale_duplicate_family_without_touching_other_rules():
    ctx = _seed_full_ws()
    other = _seed_full_ws()
    rec = BankMatcher.reconcile_invoice(ctx["ws_id"], ctx["doc_inv"], auto_commit=False)
    with get_db_cursor(commit=True) as cur:
        for eid, rule_id in ((ctx["ext_id"], "KEEP_SEMANTIC"),
                             (ctx["ext_id"], "RULEXDUPEKEEP"),
                             (other["ext_id"], "RULE_DUP_EXACT")):
            cur.execute(
                "INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message) "
                "VALUES (?, ?, ?, 'fixture', 'Deterministic', 'PASS', 'keep')",
                (f"val_{uuid.uuid4().hex[:12]}", eid, rule_id),
            )

    for rule_id, status in (("RULE_DUP_EXACT", "FAIL"),
                            ("RULE_DUP_NEAR", "WARNING"),
                            ("RULE_DUP_CLEAN", "PASS")):
        rec["duplicate_rule"] = {"rule_id": rule_id, "rule_name": "Duplicate fixture",
                                 "status": status, "message": "transition"}
        BankMatcher._save_reconciliation(ctx["ws_id"], rec)
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT rule_id, status FROM validations WHERE extraction_id = ?", (ctx["ext_id"],))
            rules = {r["rule_id"]: r["status"] for r in cur.fetchall()}
            cur.execute("SELECT COUNT(*) AS n FROM validations WHERE extraction_id = ? AND rule_id = ?",
                        (other["ext_id"], "RULE_DUP_EXACT"))
            assert cur.fetchone()["n"] == 1
        assert rules[rule_id] == status
        assert rules["KEEP_SEMANTIC"] == "PASS"
        assert rules["RULEXDUPEKEEP"] == "PASS"
        if rule_id != "RULE_DUP_EXACT":
            assert "RULE_DUP_EXACT" not in rules
        if rule_id == "RULE_DUP_CLEAN":
            assert "RULE_DUP_NEAR" not in rules
        precheck = ExportService.validate_and_precheck(ctx["ws_id"], [ctx["doc_inv"]])
        assert precheck["can_export"] is (status != "FAIL")
        assert precheck["failed_validation_count"] == int(status == "FAIL")


def test_authenticated_coa_api_learns_persists_and_isolates(monkeypatch):
    ctx = _seed_full_ws()
    ctx_other = _seed_full_ws()
    client = app.test_client()

    payload = {
        "vendor_tax_id": "0313456789",
        "item_keyword": "may chu dac biet",
        "debit_account": "6427",
        "credit_account": "331",
    }

    # 1. Unauthenticated (non-testing session check) -> 401
    monkeypatch.setattr(app, "testing", False)
    r401 = client.post(f"/api/v1/workspaces/{ctx['ws_id']}/accounting-rules/approve", json=payload)
    assert r401.status_code == 401
    monkeypatch.setattr(app, "testing", True)

    # 2. Accountant -> 403
    r403 = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/accounting-rules/approve",
        json=payload,
        headers={"X-User-Id": ctx["acct_id"]},
    )
    assert r403.status_code == 403

    # 3. Chief -> 200 & writes audit_log
    r200 = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/accounting-rules/approve",
        json=payload,
        headers={"X-User-Id": ctx["chief_id"]},
    )
    assert r200.status_code == 200
    assert r200.get_json()["data"]["approved_role"] == "chief"

    with get_db_cursor(commit=False) as cur:
        cur.execute(
            "SELECT COUNT(*) as cnt FROM audit_log WHERE workspace_id = ? AND action = 'COA_RULE_APPROVED'",
            (ctx["ws_id"],),
        )
        assert cur.fetchone()["cnt"] == 1

    # 4. Reconcile persists CoA suggestion into `accounting_suggestions`
    rec = BankMatcher.reconcile_invoice(ctx["ws_id"], ctx["doc_inv"], auto_commit=True)
    assert rec["accounting_suggestion"]["status"] == "SUGGESTED"
    assert rec["accounting"]["debit"] == "6427"
    assert rec["accounting"]["credit"] == "331"

    # 5. Viewer in same workspace reads persisted suggestion -> 200; other workspace -> 403
    r_get = client.get(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/{ctx['doc_inv']}/accounting-suggestion",
        headers={"X-User-Id": ctx["viewer_id"]},
    )
    assert r_get.status_code == 200
    sug = r_get.get_json()["data"]["suggestion"]
    assert sug["debit_account"] == "6427"
    assert sug["reason_code"] == "WORKSPACE_APPROVED_VENDOR_RULE"

    r_cross = client.get(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/{ctx['doc_inv']}/accounting-suggestion",
        headers={"X-User-Id": ctx_other["chief_id"]},
    )
    assert r_cross.status_code == 403
