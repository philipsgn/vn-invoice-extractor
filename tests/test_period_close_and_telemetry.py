# -*- coding: utf-8 -*-
"""
Comprehensive Tests for P2.1:
  - PeriodCloseService checklist blocking, idempotent close, RBAC reopen, rollback safety
  - PeriodClose Blueprint authenticated API (`401` / `403` / `200` / cross-tenant)
  - DashboardService.get_approved_monthly_spending_breakdown (excludes unapproved drafts)
  - Structured telemetry PII/MST/bank-account/token redaction
"""
import sys
import uuid
from pathlib import Path
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app  # noqa: E402
from src.database import get_db_cursor
from src.services.dashboard_service import DashboardService
from src.services.period_close_service import PeriodCloseError, PeriodCloseService
from src.utils.telemetry import emit_structured_event


def _seed_period_ws() -> dict:
    ws_id = f"ws_p2_{uuid.uuid4().hex[:8]}"
    chief_id = f"usr_chief_{uuid.uuid4().hex[:8]}"
    acct_id = f"usr_acct_{uuid.uuid4().hex[:8]}"
    viewer_id = f"usr_view_{uuid.uuid4().hex[:8]}"
    doc_ok = f"doc_ok_{uuid.uuid4().hex[:8]}"
    doc_draft = f"doc_draft_{uuid.uuid4().hex[:8]}"
    ext_ok = f"ext_ok_{uuid.uuid4().hex[:8]}"
    ext_draft = f"ext_draft_{uuid.uuid4().hex[:8]}"

    with get_db_cursor(commit=True) as cur:
        for uid, role in ((chief_id, "chief"), (acct_id, "accountant"), (viewer_id, "viewer")):
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
                (uid, f"{uid}@test.vn", role.title(), role),
            )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, "P2 Close WS", ws_id, chief_id),
        )
        for uid, role in ((chief_id, "chief"), (acct_id, "accountant"), (viewer_id, "viewer")):
            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid, role),
            )
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'ok.xml', '/tmp/ok.xml', 100, 'text/xml', ?, 'gtgt', 'approved')",
            (doc_ok, ws_id, uuid.uuid4().hex),
        )
        cur.execute(
            "INSERT INTO extractions (id, document_id, version, is_current, invoice_number, invoice_date, "
            "vendor_name, vendor_tax_id, net_amount, vat_amount, total_amount) "
            "VALUES (?, ?, 1, 1, '0000101', '2026-11-10', 'VPP SG', '0312345678', 3000000, 300000, 3300000)",
            (ext_ok, doc_ok),
        )
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'draft.xml', '/tmp/draft.xml', 100, 'text/xml', ?, 'gtgt', 'needs_review')",
            (doc_draft, ws_id, uuid.uuid4().hex),
        )
        cur.execute(
            "INSERT INTO extractions (id, document_id, version, is_current, invoice_number, invoice_date, "
            "vendor_name, vendor_tax_id, net_amount, vat_amount, total_amount) "
            "VALUES (?, ?, 1, 1, '0000103', '2026-11-15', 'NOI THAT', '0314567890', 8000000, 800000, 8800000)",
            (ext_draft, doc_draft),
        )
        cur.execute(
            "INSERT INTO accounting_suggestions (id, workspace_id, document_id, extraction_id, debit_account, credit_account, confidence, status, reason_code) "
            "VALUES (?, ?, ?, ?, '6421', '111', 0.9, 'SUGGESTED', 'WORKSPACE_APPROVED_VENDOR_RULE')",
            (f"asug_{uuid.uuid4().hex[:8]}", ws_id, doc_ok, ext_ok),
        )
    return {
        "ws_id": ws_id,
        "chief_id": chief_id,
        "acct_id": acct_id,
        "viewer_id": viewer_id,
        "doc_ok": doc_ok,
        "doc_draft": doc_draft,
    }


def test_period_close_blocks_unapproved_then_closes_idempotently_and_reopens():
    ctx = _seed_period_ws()

    # 1. Blocking draft present -> checklist blocks & close_period raises PERIOD_BLOCKED
    chk = PeriodCloseService.build_checklist(ctx["ws_id"], "2026-11")
    assert chk["can_close"] is False
    assert chk["blocking_count"] == 1
    with pytest.raises(PeriodCloseError) as exc:
        PeriodCloseService.close_period(
            workspace_id=ctx["ws_id"],
            period_key="2026-11",
            user_id=ctx["chief_id"],
            idempotency_key="idem_key_1",
        )
    assert exc.value.code == "PERIOD_BLOCKED"

    # Approve the remaining draft
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET status = 'approved' WHERE id = ?", (ctx["doc_draft"],))

    # 2. Accountant cannot close (RBAC enforced server-side)
    with pytest.raises(PeriodCloseError) as exc_rbac:
        PeriodCloseService.close_period(
            workspace_id=ctx["ws_id"],
            period_key="2026-11",
            user_id=ctx["acct_id"],
            idempotency_key="idem_key_1",
        )
    assert exc_rbac.value.code == "FORBIDDEN"

    # 3. Chief closes atomically -> snapshot + PERIOD_CLOSED audit
    res1 = PeriodCloseService.close_period(
        workspace_id=ctx["ws_id"],
        period_key="2026-11",
        user_id=ctx["chief_id"],
        idempotency_key="idem_key_1",
    )
    assert res1["status"] == "closed"
    assert res1["current_period_status"] == "closed"
    assert res1["idempotent_replay"] is False

    # 4. Idempotent replay with same key -> exactly 1 snapshot row
    res2 = PeriodCloseService.close_period(
        workspace_id=ctx["ws_id"],
        period_key="2026-11",
        user_id=ctx["chief_id"],
        idempotency_key="idem_key_1",
    )
    assert res2["idempotent_replay"] is True
    assert res2["snapshot_id"] == res1["snapshot_id"]
    assert res2["current_period_status"] == "closed"

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) as cnt FROM period_close_snapshots WHERE workspace_id = ?", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 1
        cur.execute("SELECT COUNT(*) as cnt FROM audit_log WHERE workspace_id = ? AND action = 'PERIOD_CLOSED'", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 1

    # 5. Reopen requires reason + chief+ -> logs PERIOD_REOPENED
    with pytest.raises(PeriodCloseError):
        PeriodCloseService.reopen_period(
            workspace_id=ctx["ws_id"],
            period_key="2026-11",
            user_id=ctx["chief_id"],
            reason="   ",
        )
    reopen_res = PeriodCloseService.reopen_period(
        workspace_id=ctx["ws_id"],
        period_key="2026-11",
        user_id=ctx["chief_id"],
        reason="Bo sung chung tu UNC thieu",
    )
    assert reopen_res["status"] == "open"
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) as cnt FROM audit_log WHERE workspace_id = ? AND action = 'PERIOD_REOPENED'", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 1

    # 6. Replay after reopen reports honest current_period_status == 'open'
    res_replay_after_reopen = PeriodCloseService.close_period(
        workspace_id=ctx["ws_id"],
        period_key="2026-11",
        user_id=ctx["chief_id"],
        idempotency_key="idem_key_1",
    )
    assert res_replay_after_reopen["idempotent_replay"] is True
    assert res_replay_after_reopen["status"] == "open"
    assert res_replay_after_reopen["current_period_status"] == "open"
    assert res_replay_after_reopen["snapshot_status"] == "closed"

    # 7. TOCTOU protection: reverting a document to needs_review blocks closing with a fresh key
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET status = 'needs_review' WHERE id = ?", (ctx["doc_draft"],))
    with pytest.raises(PeriodCloseError) as exc_reverted:
        PeriodCloseService.close_period(
            workspace_id=ctx["ws_id"],
            period_key="2026-11",
            user_id=ctx["chief_id"],
            idempotency_key="idem_key_after_revert",
        )
    assert exc_reverted.value.code == "PERIOD_BLOCKED"


def test_period_close_fails_closed_on_rule_pack_error(monkeypatch):
    ctx = _seed_period_ws()
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET status = 'approved' WHERE id = ?", (ctx["doc_draft"],))

    def _rule_boom(*args, **kwargs):
        raise RuntimeError("Rule Pack failure simulation")

    monkeypatch.setattr("src.services.period_close_service.evaluate_workspace_same_day_non_cash", _rule_boom)
    chk = PeriodCloseService.build_checklist(ctx["ws_id"], "2026-11")
    assert chk["can_close"] is False
    assert chk["blocking_count"] >= 1
    assert any(it["item_type"] == "RULE_PACK_ERROR" for it in chk["items"])

    with pytest.raises(PeriodCloseError) as exc:
        PeriodCloseService.close_period(
            workspace_id=ctx["ws_id"],
            period_key="2026-11",
            user_id=ctx["chief_id"],
            idempotency_key="idem_rule_err",
        )
    assert exc.value.code == "PERIOD_BLOCKED"


def test_period_close_rollback_on_snapshot_failure(monkeypatch):
    ctx = _seed_period_ws()
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET status = 'approved' WHERE id = ?", (ctx["doc_draft"],))

    def _boom(*args, **kwargs):
        raise RuntimeError("Simulated snapshot DB write failure")

    monkeypatch.setattr(PeriodCloseService, "_insert_snapshot_record", staticmethod(_boom))
    with pytest.raises(RuntimeError):
        PeriodCloseService.close_period(
            workspace_id=ctx["ws_id"],
            period_key="2026-11",
            user_id=ctx["chief_id"],
            idempotency_key="idem_rollback",
        )

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) as cnt FROM accounting_periods WHERE workspace_id = ? AND status = 'closed'", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 0
        cur.execute("SELECT COUNT(*) as cnt FROM audit_log WHERE workspace_id = ? AND action = 'PERIOD_CLOSED'", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 0


def test_period_close_api_auth_and_tenant_isolation(monkeypatch):
    ctx = _seed_period_ws()
    ctx_other = _seed_period_ws()
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET status = 'approved' WHERE id = ?", (ctx["doc_draft"],))

    client = app.test_client()

    monkeypatch.setattr(app, "testing", False)
    r401 = client.post(f"/api/v1/workspaces/{ctx['ws_id']}/periods/2026-11/close", json={"idempotency_key": "k1"})
    assert r401.status_code == 401
    monkeypatch.setattr(app, "testing", True)

    r403 = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/periods/2026-11/close",
        json={"idempotency_key": "k1"},
        headers={"X-User-Id": ctx["acct_id"]},
    )
    assert r403.status_code == 403

    r_cross = client.get(
        f"/api/v1/workspaces/{ctx['ws_id']}/periods/2026-11/checklist",
        headers={"X-User-Id": ctx_other["chief_id"]},
    )
    assert r_cross.status_code == 403

    r200 = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/periods/2026-11/close",
        json={"idempotency_key": "k_api_1"},
        headers={"X-User-Id": ctx["chief_id"]},
    )
    assert r200.status_code == 200
    assert r200.get_json()["data"]["status"] == "closed"


def test_approved_monthly_spending_breakdown_excludes_drafts():
    ctx = _seed_period_ws()
    # doc_ok is approved (3,300,000, debit 6421); doc_draft is needs_review (8,800,000) -> MUST be excluded!
    res = DashboardService.get_approved_monthly_spending_breakdown(ctx["ws_id"], period_key="2026-11")
    assert res["approved_documents_count"] == 1
    assert res["total_approved_spend"] == 3_300_000.0
    assert len(res["breakdown"]) == 1
    assert res["breakdown"][0]["month"] == "2026-11"
    assert res["breakdown"][0]["by_account"] == {"6421": 3_300_000.0}


def test_structured_telemetry_redacts_pii_mst_bank_account_and_tokens():
    ev = emit_structured_event(
        "reconcile_completed",
        request_id="req_1234",
        workspace_id="ws_test",
        payload={
            "vendor_tax_id": "0312345678",
            "numeric_mst": 3123456789,
            "counterpart_account": "19034567890011",
            "numeric_bank_account": 19034567890011,
            "user_email": "chief@vnextract.vn",
            "auth_token": "secret_jwt_123",
            "note": "MST 0313456789 STK 0071001234567 Bearer abcdef123456 api_key=sk_live_987654 email foo@bar.com",
        },
    )
    d = ev["data"]
    assert "0312345678" not in d["vendor_tax_id"]
    assert "3123456789" not in str(d["numeric_mst"])
    assert "19034567890011" not in d["counterpart_account"]
    assert "19034567890011" not in str(d["numeric_bank_account"])
    assert d["user_email"] == "[REDACTED_EMAIL]"
    assert d["auth_token"] == "[REDACTED_SECRET]"
    assert "0313456789" not in d["note"]
    assert "0071001234567" not in d["note"]
    assert "abcdef123456" not in d["note"]
    assert "sk_live_987654" not in d["note"]
    assert "foo@bar.com" not in d["note"]


def test_telemetry_redacts_quoted_and_plain_inline_secrets():
    from src.utils.telemetry import redact_payload

    raw = {
        "numeric_mst": 3123456789,
        "numeric_bank_account": 19034567890011,
        "note": '''api_key=plain123 secret=secret456 token=token789
            {"api_key": "quoted key with spaces", "secret": "escaped\\\"secret"}
            {'token': 'single quoted token'}''',
    }
    safe = redact_payload(raw)
    assert "3123456789" not in str(safe)
    assert "19034567890011" not in str(safe)
    for secret in ("plain123", "secret456", "token789", "quoted key with spaces",
                   "escaped", "single quoted token"):
        assert secret not in safe["note"]


def test_close_rechecks_stale_checklist_on_same_locked_cursor(monkeypatch):
    import src.services.period_close_service as module

    ctx = _seed_period_ws()
    with get_db_cursor() as cur:
        cur.execute("UPDATE documents SET status = 'approved' WHERE workspace_id = ?", (ctx["ws_id"],))
    assert PeriodCloseService.build_checklist(ctx["ws_id"], "2026-11")["can_close"]
    original_lock = module.begin_write_lock
    original_build = PeriodCloseService._build_checklist_with_cursor
    seen = {}

    def lock_and_revert(cur, lock_key):
        original_lock(cur, lock_key)
        seen["cursor"] = cur
        cur.execute("UPDATE documents SET status = 'needs_review' WHERE id = ?", (ctx["doc_draft"],))

    def check_with_cursor(cur, workspace_id, period_key):
        assert cur is seen["cursor"]
        seen["checked"] = True
        return original_build(cur, workspace_id, period_key)

    monkeypatch.setattr(module, "begin_write_lock", lock_and_revert)
    monkeypatch.setattr(PeriodCloseService, "_build_checklist_with_cursor", check_with_cursor)
    with pytest.raises(PeriodCloseError) as exc:
        PeriodCloseService.close_period(workspace_id=ctx["ws_id"], period_key="2026-11",
                                       user_id=ctx["chief_id"], idempotency_key="stale_probe")
    assert exc.value.code == "PERIOD_BLOCKED"
    assert seen["checked"]
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM period_close_snapshots WHERE workspace_id = ?", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 0


def test_period_bounds_december_and_undated_document_range():
    assert PeriodCloseService._period_bounds("2026-12") == (
        "2026-12-01 00:00:00", "2027-01-01 00:00:00")
    ctx = _seed_period_ws()
    with get_db_cursor() as cur:
        cur.execute("UPDATE extractions SET invoice_date = NULL WHERE document_id = ?", (ctx["doc_draft"],))
        cur.execute("UPDATE documents SET created_at = '2026-12-31 23:59:59' WHERE id = ?", (ctx["doc_draft"],))
    assert PeriodCloseService.build_checklist(ctx["ws_id"], "2026-12")["blocking_count"] == 1
    assert PeriodCloseService.build_checklist(ctx["ws_id"], "2027-01")["total_documents"] == 0
