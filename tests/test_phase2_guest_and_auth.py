# -*- coding: utf-8 -*-
"""
Phase 2 TDD Tests: CamScanner-style Guest Quick-Scan (HMAC cookie, IP/session quota,
24h TTL cleanup, zero-data-loss workspace claim) + Role-Scoped Workspace Invite Links.
"""
from __future__ import annotations

import atexit
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# R6-05: Establish isolated SQLite environment BEFORE importing app (which runs migrations at import time).
_COLLECT_TMP_DIR = tempfile.mkdtemp(prefix="vnextract_p2_collect_")
atexit.register(lambda: shutil.rmtree(_COLLECT_TMP_DIR, ignore_errors=True))
for _k in ("DATABASE_URL", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"):
    os.environ.pop(_k, None)
os.environ["VN_INVOICE_DB_PATH"] = str(Path(_COLLECT_TMP_DIR) / "collect.db")
os.environ["GUEST_SIGNING_SECRET"] = "phase2-test-secret-key"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app  # noqa: E402
from scripts.eval_ocr_synthetic_holdout import _render_synthetic_pdf  # noqa: E402
import src.database as db_mod  # noqa: E402
from src.database import get_db_cursor  # noqa: E402
import src.services.guest_scan_service as guest_mod  # noqa: E402
from src.services.guest_scan_service import (  # noqa: E402
    GUEST_COOKIE_NAME,
    GUEST_DAILY_FAST_LANE_LIMIT,
    GUEST_DAILY_IMAGE_LIMIT,
    GuestScanError,
    GuestScanService,
    sign_guest_token,
    verify_guest_token,
)
from src.services.hddt_xml_parser import HDDTXMLParser  # noqa: E402
from src.services.invite_service import InviteError, InviteService  # noqa: E402
import src.services.storage as storage_mod  # noqa: E402
from src.services.workspace_service import WorkspaceService  # noqa: E402

SAMPLE_XML_PATH = PROJECT_ROOT / "data/samples/golden_test_set/01_hd_gtgt_hop_le_duoi_5tr.xml"


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    orig_db = db_mod.DB_PATH
    orig_storage = storage_mod.BASE_STORAGE_DIR
    db_path = tmp_path / "phase2.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_mod.reset_connection()
    db_mod.DB_PATH = db_path
    storage_mod.BASE_STORAGE_DIR = storage_dir
    monkeypatch.setenv("VN_INVOICE_DB_PATH", str(db_path))
    monkeypatch.setenv("GUEST_SIGNING_SECRET", "phase2-test-secret-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    db_mod.run_migrations()
    yield tmp_path
    db_mod.reset_connection()
    db_mod.DB_PATH = orig_db
    storage_mod.BASE_STORAGE_DIR = orig_storage


def _seed_user(role: str = "accountant") -> str:
    uid = f"usr_p2_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
            (uid, f"{uid}@test.vn", f"User {uid}", role),
        )
    return uid


def _seed_ws_with_roles():
    admin = _seed_user("admin")
    chief = _seed_user("chief")
    acct = _seed_user("accountant")
    viewer = _seed_user("viewer")
    outsider = _seed_user("admin")
    ws = WorkspaceService.create_workspace("WS Phase2", admin)
    ws_id = ws["id"]
    with get_db_cursor(commit=True) as cur:
        for uid, role in ((chief, "chief"), (acct, "accountant"), (viewer, "viewer")):
            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid, role),
            )
    return {"ws_id": ws_id, "admin": admin, "chief": chief, "acct": acct, "viewer": viewer, "outsider": outsider}


def test_guest_hmac_cookie_tampering_and_expiry():
    secret = "phase2-test-secret-key"
    future_exp = int(time.time()) + 3600
    tok = sign_guest_token("gst_abcdef1234567890", future_exp, secret)
    parsed = verify_guest_token(tok, secret)
    assert parsed == {"sid": "gst_abcdef1234567890", "exp": future_exp}

    # Tampered signature
    bad_sig = tok[:-1] + ("0" if tok[-1] != "0" else "1")
    assert verify_guest_token(bad_sig, secret) is None

    # Wrong secret
    assert verify_guest_token(tok, "different-secret") is None

    # Expired token
    expired_tok = sign_guest_token("gst_abcdef1234567890", int(time.time()) - 10, secret)
    assert verify_guest_token(expired_tok, secret) is None

    # Invalid session prefix
    bad_prefix = sign_guest_token("ws_not_a_guest", future_exp, secret)
    assert verify_guest_token(bad_prefix, secret) is None


def test_guest_quick_scan_e2e_isolation_and_quota(monkeypatch):
    client_a = app.test_client()
    client_b = app.test_client()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    pdf_bytes = _render_synthetic_pdf(HDDTXMLParser().parse_bytes(xml_bytes), "layout_a_standard")

    # Zero-login access works even when app.testing is False
    monkeypatch.setattr(app, "testing", False)

    r_q = client_a.get("/api/v1/guest/quota", environ_overrides={"REMOTE_ADDR": "203.0.113.10"})
    assert r_q.status_code == 200
    assert r_q.get_json()["data"]["image_remaining"] == GUEST_DAILY_IMAGE_LIMIT
    assert GUEST_COOKIE_NAME in (r_q.headers.get("Set-Cookie") or "")

    # Guest A scans XML & Digital PDF
    r_xml = client_a.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(xml_bytes), "hd_01.xml")},
        content_type="multipart/form-data",
        environ_overrides={"REMOTE_ADDR": "203.0.113.10"},
    )
    assert r_xml.status_code == 201
    xml_data = r_xml.get_json()["data"]
    assert xml_data["lane"] == "fast_lane"
    assert xml_data["doc_type"] == "invoice_xml_hddt"
    scan_id_a = xml_data["scan_id"]

    r_pdf = client_a.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(pdf_bytes), "hd_02.pdf")},
        content_type="multipart/form-data",
        environ_overrides={"REMOTE_ADDR": "203.0.113.10"},
    )
    assert r_pdf.status_code == 201
    assert r_pdf.get_json()["data"]["lane"] == "fast_lane"

    # Unsupported extension rejected
    r_bad = client_a.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(b"hello"), "notes.txt")},
        content_type="multipart/form-data",
        environ_overrides={"REMOTE_ADDR": "203.0.113.10"},
    )
    assert r_bad.status_code == 400
    assert r_bad.get_json()["error"]["code"] == "UNSUPPORTED_TYPE"

    # Guest B cannot read Guest A's scan (404 isolation)
    r_list_b = client_b.get("/api/v1/guest/scans", environ_overrides={"REMOTE_ADDR": "203.0.113.20"})
    assert r_list_b.status_code == 200
    assert r_list_b.get_json()["data"]["count"] == 0
    r_get_b = client_b.get(f"/api/v1/guest/scans/{scan_id_a}", environ_overrides={"REMOTE_ADDR": "203.0.113.20"})
    assert r_get_b.status_code == 404

    # Quota enforced across cookie resets using IP hash (fast_lane limit)
    for _ in range(GUEST_DAILY_FAST_LANE_LIMIT - 2):
        r_more = client_a.post(
            "/api/v1/guest/scan",
            data={"file": (io.BytesIO(xml_bytes), "more.xml")},
            content_type="multipart/form-data",
            environ_overrides={"REMOTE_ADDR": "203.0.113.10"},
        )
        assert r_more.status_code == 201

    # Brand new client (no cookie!) from SAME IP must still hit 429
    client_fresh_same_ip = app.test_client()
    r_429 = client_fresh_same_ip.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(xml_bytes), "blocked.xml")},
        content_type="multipart/form-data",
        environ_overrides={"REMOTE_ADDR": "203.0.113.10"},
    )
    assert r_429.status_code == 429
    assert r_429.get_json()["error"]["code"] == "GUEST_QUOTA_EXCEEDED"


def test_guest_concurrent_quota_race():
    secret = "phase2-test-secret-key"
    ip_addr = "198.51.100.77"
    sid1, _t1, _e1 = GuestScanService.get_or_create_session(None, ip_addr, secret)
    sid2, _t2, _e2 = GuestScanService.get_or_create_session(None, ip_addr, secret)
    ip_hash = guest_mod.hash_client_ip(ip_addr, secret)

    # Pre-consume IP daily quota to limit - 1 so only 1 of 2 concurrent sessions on the same IP succeeds.
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_ip_quotas (ip_hash, daily_date, image_scans_used, fast_lane_scans_used)
            VALUES (?, ?, ?, 0)
            ON CONFLICT(ip_hash, daily_date) DO UPDATE SET image_scans_used = excluded.image_scans_used
            """,
            (ip_hash, today_utc, GUEST_DAILY_IMAGE_LIMIT - 1),
        )

    results: list[str] = []
    barrier = threading.Barrier(2)

    def _try_reserve(sid: str):
        barrier.wait(timeout=5)
        try:
            GuestScanService._reserve_quota(sid, ip_hash, is_image_lane=True)
            results.append("ok")
        except GuestScanError as exc:
            results.append(exc.code)

    t1 = threading.Thread(target=_try_reserve, args=(sid1,))
    t2 = threading.Thread(target=_try_reserve, args=(sid2,))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert sorted(results) == ["GUEST_QUOTA_EXCEEDED", "ok"]


def test_claim_guest_scans_auth_tenant_idempotency_and_cleanup(monkeypatch):
    ctx = _seed_ws_with_roles()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    client = app.test_client()

    # Guest uploads one XML scan
    monkeypatch.setattr(app, "testing", False)
    r_scan = client.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(xml_bytes), "claim_me.xml")},
        content_type="multipart/form-data",
        environ_overrides={"REMOTE_ADDR": "203.0.113.55"},
    )
    assert r_scan.status_code == 201
    scan_id = r_scan.get_json()["data"]["scan_id"]

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT storage_uri FROM guest_scans WHERE id = ?", (scan_id,))
        guest_rel = cur.fetchone()["storage_uri"]
    guest_file = storage_mod.BASE_STORAGE_DIR.parent / guest_rel
    assert guest_file.exists()

    # Unauthenticated claim-guest MUST return 401 (even though /api/v1/auth/ is public prefix!)
    r_unauth = client.post("/api/v1/auth/claim-guest", json={"workspace_id": ctx["ws_id"]})
    assert r_unauth.status_code == 401

    # Authenticated outsider claiming into another workspace -> 403
    monkeypatch.setattr(app, "testing", True)
    r_cross = client.post(
        "/api/v1/auth/claim-guest",
        headers={"X-User-ID": ctx["outsider"]},
        json={"workspace_id": ctx["ws_id"]},
    )
    assert r_cross.status_code == 403

    # Authorized accountant claims into target workspace -> transfers document + extraction
    r_claim = client.post(
        "/api/v1/auth/claim-guest",
        headers={"X-User-ID": ctx["acct"]},
        json={"workspace_id": ctx["ws_id"]},
    )
    assert r_claim.status_code == 200
    claim_data = r_claim.get_json()["data"]
    assert claim_data["claimed_count"] == 1
    doc_id = claim_data["documents"][0]["document_id"]
    assert not guest_file.exists()  # temp guest file deleted

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT workspace_id, status FROM documents WHERE id = ?", (doc_id,))
        drow = cur.fetchone()
        assert drow["workspace_id"] == ctx["ws_id"]
        cur.execute("SELECT COUNT(*) AS cnt FROM extractions WHERE document_id = ? AND is_current = 1", (doc_id,))
        assert cur.fetchone()["cnt"] == 1

    # Idempotent double-claim at service layer produces 0 duplicates
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT guest_session_id FROM guest_scans WHERE id = ?", (scan_id,))
        sid = cur.fetchone()["guest_session_id"]
    second = GuestScanService.claim_guest_scans(sid, ctx["acct"], ctx["ws_id"])
    assert second["claimed_count"] == 0

    # Expired scan purge removes file & DB row
    exp_past = (datetime.now(timezone.utc) - timedelta(hours=2)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    tmp_guest = storage_mod.BASE_STORAGE_DIR / "guest" / sid / "aa" / ("a" * 64 + ".xml")
    tmp_guest.parent.mkdir(parents=True, exist_ok=True)
    tmp_guest.write_bytes(xml_bytes)
    rel_exp = str(tmp_guest.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, storage_uri, status, expires_at)
            VALUES ('gsc_expired_1', ?, 'old.xml', ?, ?, 'invoice_xml_hddt', ?, 'done', ?)
            """,
            (sid, "a" * 64, len(xml_bytes), rel_exp, exp_past),
        )
    assert GuestScanService.purge_expired_guest_scans() >= 1
    assert not tmp_guest.exists()


def test_workspace_invite_links_rbac_concurrency_expiry_and_no_downgrade(monkeypatch):
    ctx = _seed_ws_with_roles()
    new_user = _seed_user("accountant")
    new_user_2 = _seed_user("accountant")
    client = app.test_client()

    # Unauthenticated create/accept -> 401
    monkeypatch.setattr(app, "testing", False)
    assert client.post(f"/api/v1/workspaces/{ctx['ws_id']}/invite-links", json={"role": "accountant"}).status_code == 401
    assert client.post("/api/v1/invites/fake_token/accept").status_code == 401
    monkeypatch.setattr(app, "testing", True)

    # Accountant / viewer / outsider cannot create invite links -> 403
    for u in (ctx["acct"], ctx["viewer"], ctx["outsider"]):
        r_deny = client.post(
            f"/api/v1/workspaces/{ctx['ws_id']}/invite-links",
            headers={"X-User-ID": u},
            json={"role": "viewer"},
        )
        assert r_deny.status_code == 403

    # Disallowed privileged roles rejected -> 400
    for bad_role in ("admin", "director", "owner"):
        r_bad = client.post(
            f"/api/v1/workspaces/{ctx['ws_id']}/invite-links",
            headers={"X-User-ID": ctx["chief"]},
            json={"role": bad_role},
        )
        assert r_bad.status_code == 400
        assert r_bad.get_json()["error"]["code"] == "INVALID_INVITE_ROLE"

    # Chief creates single-use accountant invite link; raw token NOT stored in DB
    r_inv = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/invite-links",
        headers={"X-User-ID": ctx["chief"]},
        json={"role": "auditor", "max_uses": 1, "expires_hours": 24},
    )
    assert r_inv.status_code == 201
    inv_data = r_inv.get_json()["data"]
    raw_token = inv_data["raw_token"]
    inv_id = inv_data["invite_id"]

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT token_hash FROM workspace_invite_links WHERE id = ?", (inv_id,))
        assert cur.fetchone()["token_hash"] != raw_token

    # List does not expose raw_token
    r_list = client.get(f"/api/v1/workspaces/{ctx['ws_id']}/invite-links", headers={"X-User-ID": ctx["chief"]})
    assert r_list.status_code == 200
    assert "raw_token" not in str(r_list.get_json()["data"]["items"])

    # Existing admin clicking lower-privilege invite is NOT downgraded & does not consume max_uses
    r_self = client.post(f"/api/v1/invites/{raw_token}/accept", headers={"X-User-ID": ctx["admin"]})
    assert r_self.status_code == 200
    assert r_self.get_json()["data"]["already_member"] is True
    assert r_self.get_json()["data"]["role"] == "admin"

    # Concurrent race on max_uses=1: exactly 1 user joins, the other gets 410 INVITE_EXHAUSTED
    outcomes: list[str] = []
    barrier = threading.Barrier(2)

    def _accept(uid: str):
        barrier.wait(timeout=5)
        try:
            res = InviteService.accept_invite_link(raw_token, uid)
            outcomes.append(f"ok:{res['role']}")
        except InviteError as exc:
            outcomes.append(exc.code)

    ta = threading.Thread(target=_accept, args=(new_user,))
    tb = threading.Thread(target=_accept, args=(new_user_2,))
    ta.start()
    tb.start()
    ta.join(timeout=10)
    tb.join(timeout=10)
    assert sorted(outcomes) == ["INVITE_EXHAUSTED", "ok:auditor"]

    # Revoke returns 410 on accept
    inv2 = InviteService.create_invite_link(ctx["ws_id"], ctx["admin"], role="viewer", max_uses=5)
    r_rev = client.delete(
        f"/api/v1/workspaces/{ctx['ws_id']}/invite-links/{inv2['invite_id']}",
        headers={"X-User-ID": ctx["chief"]},
    )
    assert r_rev.status_code == 200
    r_acc_rev = client.post(f"/api/v1/invites/{inv2['raw_token']}/accept", headers={"X-User-ID": ctx["outsider"]})
    assert r_acc_rev.status_code == 410
    assert r_acc_rev.get_json()["error"]["code"] == "INVITE_REVOKED"

    # Expired link returns 410
    inv3 = InviteService.create_invite_link(ctx["ws_id"], ctx["admin"], role="viewer", max_uses=5)
    exp_past = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE workspace_invite_links SET expires_at = ? WHERE id = ?", (exp_past, inv3["invite_id"]))
    r_acc_exp = client.post(f"/api/v1/invites/{inv3['raw_token']}/accept", headers={"X-User-ID": ctx["outsider"]})
    assert r_acc_exp.status_code == 410
    assert r_acc_exp.get_json()["error"]["code"] == "INVITE_EXPIRED"


def test_dual_backend_migrations_parity():
    sqlite_sql = (PROJECT_ROOT / "migrations/0016_guest_quick_scan_and_invites.sql").read_text(encoding="utf-8")
    pg_sql = (PROJECT_ROOT / "migrations_pg/0005_guest_quick_scan_and_invites.sql").read_text(encoding="utf-8")
    for tbl in ("guest_sessions", "guest_ip_quotas", "guest_scans", "workspace_invite_links"):
        assert f"CREATE TABLE IF NOT EXISTS {tbl}" in sqlite_sql
        assert f"CREATE TABLE IF NOT EXISTS {tbl}" in pg_sql
    for idx in ("idx_guest_sessions_ip_date", "idx_guest_sessions_expires", "idx_guest_scans_session", "idx_guest_scans_expires", "idx_ws_invite_links_ws"):
        assert idx in sqlite_sql
        assert idx in pg_sql


def test_b01_b02_b03_b04_b05_b06_m01_m02_m05_regressions(monkeypatch):
    from src.pipeline.orchestrator import PipelineOrchestrator

    ctx = _seed_ws_with_roles()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    client = app.test_client()

    # B01: production mode without GUEST_SIGNING_SECRET / FLASK_SECRET_KEY MUST return 503
    monkeypatch.setenv("VNEXTRACT_ENV", "production")
    monkeypatch.delenv("GUEST_SIGNING_SECRET", raising=False)
    monkeypatch.delenv("FLASK_SECRET_KEY", raising=False)
    monkeypatch.setattr(app, "testing", False)
    r_503 = client.get("/api/v1/guest/quota")
    assert r_503.status_code == 503
    assert r_503.get_json()["error"]["code"] == "GUEST_CONFIG_ERROR"
    monkeypatch.setenv("VNEXTRACT_ENV", "development")
    monkeypatch.setenv("GUEST_SIGNING_SECRET", "phase2-test-secret-key")

    # B02: spoofed X-Forwarded-For ignored when TRUST_PROXY_HEADERS is unset
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    ip_client = app.test_client()
    for i in range(GUEST_DAILY_FAST_LANE_LIMIT):
        r_ok = ip_client.post(
            "/api/v1/guest/scan",
            data={"file": (io.BytesIO(xml_bytes), f"xff_{i}.xml")},
            content_type="multipart/form-data",
            headers={"X-Forwarded-For": f"10.0.0.{i + 1}"},
            environ_overrides={"REMOTE_ADDR": "203.0.113.88"},
        )
        assert r_ok.status_code == 201
    r_xff_blocked = ip_client.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(xml_bytes), "xff_blocked.xml")},
        content_type="multipart/form-data",
        headers={"X-Forwarded-For": "10.0.0.250"},
        environ_overrides={"REMOTE_ADDR": "203.0.113.88"},
    )
    assert r_xff_blocked.status_code == 429

    # M02: >10 MB upload rejected with 400 FILE_TOO_LARGE
    r_big = app.test_client().post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(b"x" * (10 * 1024 * 1024 + 2048)), "big.pdf")},
        content_type="multipart/form-data",
        environ_overrides={"REMOTE_ADDR": "203.0.113.89"},
    )
    assert r_big.status_code == 400
    assert r_big.get_json()["error"]["code"] == "FILE_TOO_LARGE"

    # B05: two identical XML scans have independent storage files and BOTH claim cleanly
    dup_client = app.test_client()
    s1 = dup_client.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(xml_bytes), "dup1.xml")},
        content_type="multipart/form-data",
        environ_overrides={"REMOTE_ADDR": "203.0.113.90"},
    )
    s2 = dup_client.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(xml_bytes), "dup2.xml")},
        content_type="multipart/form-data",
        environ_overrides={"REMOTE_ADDR": "203.0.113.90"},
    )
    assert s1.status_code == 201 and s2.status_code == 201
    sid1 = s1.get_json()["data"]["scan_id"]
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT guest_session_id, storage_uri FROM guest_scans ORDER BY created_at ASC")
        rows = cur.fetchall()
    # Grab last 2 scans belonging to dup_client
    dup_rows = rows[-2:]
    assert dup_rows[0]["storage_uri"] != dup_rows[1]["storage_uri"]
    dup_guest_sid = dup_rows[0]["guest_session_id"]

    # B03: missing workspace_id -> 400; cross-origin cookie request -> 403 CSRF_FAILED
    monkeypatch.setattr(app, "testing", True)
    r_no_ws = dup_client.post(
        "/api/v1/auth/claim-guest",
        headers={"X-User-ID": ctx["acct"]},
        json={},
    )
    assert r_no_ws.status_code == 400
    assert r_no_ws.get_json()["error"]["code"] == "MISSING_WORKSPACE_ID"

    r_csrf = dup_client.post(
        "/api/v1/auth/claim-guest",
        headers={"X-User-ID": ctx["acct"], "Origin": "https://evil.example"},
        json={"workspace_id": ctx["ws_id"]},
    )
    assert r_csrf.status_code == 403
    assert r_csrf.get_json()["error"]["code"] == "CSRF_FAILED"

    # B04: simulate extraction failure on first scan -> retry MUST reuse claimed_document_id (no orphan doc)
    orig_finalize = PipelineOrchestrator._finalize_and_persist_extraction
    fail_once = {"flag": True}

    def flaky_finalize(*args, **kwargs):
        if fail_once["flag"]:
            fail_once["flag"] = False
            raise RuntimeError("transient finalize error")
        return orig_finalize(*args, **kwargs)

    monkeypatch.setattr(PipelineOrchestrator, "_finalize_and_persist_extraction", flaky_finalize)
    res_partial = GuestScanService.claim_guest_scans(dup_guest_sid, ctx["acct"], ctx["ws_id"])
    assert res_partial["failed_count"] == 1
    assert res_partial["claimed_count"] == 1
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM documents WHERE workspace_id = ?", (ctx["ws_id"],))
        docs_after_partial = cur.fetchone()["cnt"]
    assert docs_after_partial == 2  # both docs created once

    # Retry succeeds and reuses the SAME document_id (still 2 documents, NOT 3!)
    res_retry = GuestScanService.claim_guest_scans(dup_guest_sid, ctx["acct"], ctx["ws_id"])
    assert res_retry["failed_count"] == 0
    assert res_retry["claimed_count"] == 1
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM documents WHERE workspace_id = ?", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 2

    # B06: after full claim, old guest cookie cannot view claimed scans
    monkeypatch.setattr(app, "testing", False)
    r_after_list = dup_client.get("/api/v1/guest/scans", environ_overrides={"REMOTE_ADDR": "203.0.113.90"})
    assert r_after_list.status_code == 200
    assert r_after_list.get_json()["data"]["count"] == 0
    assert dup_client.get(f"/api/v1/guest/scans/{sid1}", environ_overrides={"REMOTE_ADDR": "203.0.113.90"}).status_code == 404

    # M01: director role MUST be rejected (403) when managing invite links
    director = _seed_user("director")
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'director')",
            (f"mem_{uuid.uuid4().hex[:8]}", ctx["ws_id"], director),
        )
    monkeypatch.setattr(app, "testing", True)
    assert client.post(f"/api/v1/workspaces/{ctx['ws_id']}/invite-links", headers={"X-User-ID": director}, json={"role": "viewer"}).status_code == 403
    assert client.get(f"/api/v1/workspaces/{ctx['ws_id']}/invite-links", headers={"X-User-ID": director}).status_code == 403

    # M05: purge removes expired guest_sessions as well
    old_exp = (datetime.now(timezone.utc) - timedelta(hours=3)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO guest_sessions (id, ip_hash, daily_date, expires_at) VALUES ('gst_old_session', 'h', '2020-01-01', ?)",
            (old_exp,),
        )
    GuestScanService.purge_expired_guest_scans()
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT id FROM guest_sessions WHERE id = 'gst_old_session'")
        assert cur.fetchone() is None


def test_r2_f01_f02_f03_f04_f05_f06_f07_p3_regressions(monkeypatch):
    from src.pipeline.orchestrator import PipelineOrchestrator

    ctx = _seed_ws_with_roles()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    client = app.test_client()

    # F07: production with ONLY FLASK_SECRET_KEY (no dedicated GUEST_SIGNING_SECRET) MUST return 503
    monkeypatch.setenv("VNEXTRACT_ENV", "production")
    monkeypatch.delenv("GUEST_SIGNING_SECRET", raising=False)
    monkeypatch.setenv("FLASK_SECRET_KEY", "flask-only-secret")
    monkeypatch.setattr(app, "testing", False)
    r_f07 = client.get("/api/v1/guest/quota")
    assert r_f07.status_code == 503
    assert r_f07.get_json()["error"]["code"] == "GUEST_CONFIG_ERROR"

    # P3: 401 JSON from before_request includes request_id
    r_401 = client.get(f"/api/v1/workspaces/{ctx['ws_id']}/documents")
    assert r_401.status_code == 401
    assert r_401.get_json().get("request_id")

    monkeypatch.setenv("VNEXTRACT_ENV", "development")
    monkeypatch.setenv("GUEST_SIGNING_SECRET", "phase2-test-secret-key")

    # F01 + F03: old scan (created 10m ago) actively in 'claiming' (started NOW) MUST NOT be stolen
    sid_f01, tok_f01, _ = GuestScanService.get_or_create_session(None, "203.0.113.101", "phase2-test-secret-key")
    scan_file = storage_mod.BASE_STORAGE_DIR / "guest" / sid_f01 / "gsc_f01_active.xml"
    scan_file.parent.mkdir(parents=True, exist_ok=True)
    scan_file.write_bytes(xml_bytes)
    rel_f01 = str(scan_file.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    created_old = (datetime.now(timezone.utc) - timedelta(minutes=10)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    started_now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    exp_future = (datetime.now(timezone.utc) + timedelta(hours=12)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (
                id, guest_session_id, filename, file_hash, file_size, doc_type, page_count,
                storage_uri, status, claim_token, claim_started_at, expires_at, created_at
            ) VALUES ('gsc_f01_active', ?, 'active.xml', 'abc', ?, 'invoice_xml_hddt', 1, ?, 'claiming', 'clm_owner_1', ?, ?, ?)
            """,
            (sid_f01, len(xml_bytes), rel_f01, started_now, exp_future, created_old),
        )
    r_busy = GuestScanService.claim_guest_scans(sid_f01, ctx["acct"], ctx["ws_id"])
    assert r_busy["claimed_count"] == 0
    assert r_busy["pending_count"] == 1

    # F03: API keeps guest cookie when pending_count > 0
    monkeypatch.setattr(app, "testing", True)
    c_f03 = app.test_client()
    c_f03.set_cookie("localhost", GUEST_COOKIE_NAME, tok_f01)
    r_f03_api = c_f03.post("/api/v1/auth/claim-guest", headers={"X-User-ID": ctx["acct"]}, json={"workspace_id": ctx["ws_id"]})
    assert r_f03_api.status_code == 200
    assert r_f03_api.get_json()["data"]["pending_count"] == 1
    set_cookie_hdr = r_f03_api.headers.get("Set-Cookie") or ""
    assert f"{GUEST_COOKIE_NAME}=;" not in set_cookie_hdr

    # F04: cross-scheme Origin (https vs http) rejected with 403 CSRF_FAILED
    r_f04 = c_f03.post(
        "/api/v1/auth/claim-guest",
        headers={"X-User-ID": ctx["acct"], "Origin": "https://localhost"},
        json={"workspace_id": ctx["ws_id"]},
    )
    assert r_f04.status_code == 403
    assert r_f04.get_json()["error"]["code"] == "CSRF_FAILED"

    # F05: JSON array payload returns 400 INVALID_PARAMS (not 500)
    r_f05 = c_f03.post("/api/v1/auth/claim-guest", headers={"X-User-ID": ctx["acct"]}, json=[1, 2, 3])
    assert r_f05.status_code == 400
    assert r_f05.get_json()["error"]["code"] == "INVALID_PARAMS"

    # F02: expired guest_session with non-expired child scan deletes child storage file BEFORE deleting session
    sid_f02 = "gst_f02_orphan_check"
    child_file = storage_mod.BASE_STORAGE_DIR / "guest" / sid_f02 / "gsc_f02_child.xml"
    child_file.parent.mkdir(parents=True, exist_ok=True)
    child_file.write_bytes(xml_bytes)
    rel_f02 = str(child_file.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    exp_past = (datetime.now(timezone.utc) - timedelta(hours=2)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO guest_sessions (id, ip_hash, daily_date, expires_at) VALUES (?, 'ipf02', '2026-01-01', ?)",
            (sid_f02, exp_past),
        )
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, storage_uri, status, expires_at)
            VALUES ('gsc_f02_child', ?, 'child.xml', 'def', ?, 'invoice_xml_hddt', ?, 'done', ?)
            """,
            (sid_f02, len(xml_bytes), rel_f02, exp_future),
        )
    # If delete fails, session MUST stay for retry (scoped monkeypatch so fixture env stays intact)
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_delete_guest_object", lambda uri: False)
        GuestScanService.purge_expired_guest_scans(batch_limit=50)
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT id FROM guest_sessions WHERE id = ?", (sid_f02,))
            assert cur.fetchone() is not None
    # Once delete succeeds, child file is removed AND session is purged
    GuestScanService.purge_expired_guest_scans(batch_limit=50)
    assert not child_file.exists()
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT id FROM guest_sessions WHERE id = ?", (sid_f02,))
        assert cur.fetchone() is None

    # F06: purge_expired_guest_scans(batch_limit=1) deletes at most 1 old guest_ip_quotas row
    with get_db_cursor(commit=True) as cur:
        for d in ("2020-01-01", "2020-01-02", "2020-01-03"):
            cur.execute(
                "INSERT INTO guest_ip_quotas (ip_hash, daily_date, image_scans_used, fast_lane_scans_used) VALUES ('ip_old', ?, 1, 0)",
                (d,),
            )
    GuestScanService.purge_expired_guest_scans(batch_limit=1)
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_ip_quotas WHERE ip_hash = 'ip_old'")
        assert cur.fetchone()["cnt"] == 2

    # P3: multi-page scanned PDF preserves page_count through quick_scan -> claim
    import fitz
    doc = fitz.open()
    for _ in range(3):
        doc.new_page()
    pdf_3p = doc.tobytes()
    sid_pdf, _, _ = GuestScanService.get_or_create_session(None, "203.0.113.105", "phase2-test-secret-key")
    monkeypatch.setattr(GuestScanService, "_is_local_image_ai_available", staticmethod(lambda: True))
    monkeypatch.setattr(
        PipelineOrchestrator,
        "extract_stateless_bytes",
        lambda fn, b, **kw: {"page_count": 3, "doc_type": "invoice_pdf_scanned", "extraction": {"raw_json": "{}"}, "line_items": []},
    )
    GuestScanService.quick_scan_bytes(sid_pdf, "203.0.113.105", "phase2-test-secret-key", "scan3p.pdf", pdf_3p)
    claimed_pdf = GuestScanService.claim_guest_scans(sid_pdf, ctx["acct"], ctx["ws_id"])
    assert claimed_pdf["claimed_count"] == 1
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT page_count FROM documents WHERE id = ?", (claimed_pdf["documents"][0]["document_id"],))
        assert cur.fetchone()["page_count"] == 3


def test_r3_01_02_03_04_05_regressions(monkeypatch):
    from src.services.document_service import DocumentService

    ctx = _seed_ws_with_roles()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()

    # R3-01: Fresh client per request (new guest session every call) + varying XFF + fixed REMOTE_ADDR
    # MUST hit 429 on request #16 even with ProxyFix installed!
    monkeypatch.setenv("VNEXTRACT_ENV", "development")
    monkeypatch.setenv("GUEST_SIGNING_SECRET", "phase2-test-secret-key")
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    monkeypatch.setattr(app, "testing", False)

    statuses = []
    for i in range(GUEST_DAILY_FAST_LANE_LIMIT + 1):
        r = app.test_client().post(
            "/api/v1/guest/scan",
            data={"file": (io.BytesIO(xml_bytes), f"r3_{i}.xml")},
            content_type="multipart/form-data",
            headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
            environ_overrides={"REMOTE_ADDR": "192.0.2.41"},
        )
        statuses.append(r.status_code)
    assert statuses[-1] == 429
    assert statuses[:-1] == [201] * GUEST_DAILY_FAST_LANE_LIMIT

    # R3-02: Ownership takeover during document creation deletes the newly created orphan doc row
    sid_r32, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.50", "phase2-test-secret-key")
    sf32 = storage_mod.BASE_STORAGE_DIR / "guest" / sid_r32 / "gsc_r32.xml"
    sf32.parent.mkdir(parents=True, exist_ok=True)
    sf32.write_bytes(xml_bytes)
    rel32 = str(sf32.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    exp_future = (datetime.now(timezone.utc) + timedelta(hours=12)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at)
            VALUES ('gsc_r32', ?, 'takeover.xml', 'h32', ?, 'invoice_xml_hddt', 1, ?, 'done', ?)
            """,
            (sid_r32, len(xml_bytes), rel32, exp_future),
        )
    orig_create = DocumentService.create_or_reference_document

    def stealing_create(**kwargs):
        res = orig_create(**kwargs)
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE guest_scans SET claim_token = 'clm_other_worker' WHERE id = 'gsc_r32'")
        return res

    monkeypatch.setattr(DocumentService, "create_or_reference_document", stealing_create)
    r32_res = GuestScanService.claim_guest_scans(sid_r32, ctx["acct"], ctx["ws_id"])
    assert r32_res["claimed_count"] == 0
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM documents WHERE workspace_id = ?", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 0
    monkeypatch.setattr(DocumentService, "create_or_reference_document", orig_create)

    # R3-03 + R3-04: Active 'extracting' scan blocks premature session purge AND blocks cookie deletion on claim
    sid_r33, tok_r33, _ = GuestScanService.get_or_create_session(None, "192.0.2.60", "phase2-test-secret-key")
    exp_past = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    now_str = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE guest_sessions SET expires_at = ? WHERE id = ?", (exp_past, sid_r33))
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at, created_at)
            VALUES ('gsc_r33_ext', ?, 'busy.xml', 'h33', 100, 'invoice_xml_hddt', 1, '', 'extracting', ?, ?)
            """,
            (sid_r33, exp_future, now_str),
        )
    GuestScanService.purge_expired_guest_scans(batch_limit=50)
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT id FROM guest_sessions WHERE id = ?", (sid_r33,))
        assert cur.fetchone() is not None  # session NOT purged while extracting

    monkeypatch.setattr(app, "testing", True)
    c_r34 = app.test_client()
    c_r34.set_cookie("localhost", GUEST_COOKIE_NAME, tok_r33)
    r_r34 = c_r34.post("/api/v1/auth/claim-guest", headers={"X-User-ID": ctx["acct"]}, json={"workspace_id": ctx["ws_id"]})
    assert r_r34.status_code == 200
    assert r_r34.get_json()["data"]["pending_count"] >= 1
    assert f"{GUEST_COOKIE_NAME}=;" not in (r_r34.headers.get("Set-Cookie") or "")

    # R3-05: POST invite-links with JSON array returns 400 INVALID_PARAMS + request_id (not 500)
    r_r35 = app.test_client().post(
        f"/api/v1/workspaces/{ctx['ws_id']}/invite-links",
        headers={"X-User-ID": ctx["chief"]},
        json=[1, 2, 3],
    )
    assert r_r35.status_code == 400
    assert r_r35.get_json()["error"]["code"] == "INVALID_PARAMS"
    assert r_r35.get_json().get("request_id")


def test_r4_01_and_r4_02_regressions(monkeypatch):
    from src.pipeline.orchestrator import PipelineOrchestrator
    from src.services.document_service import DocumentService

    ctx = _seed_ws_with_roles()
    ws_b = WorkspaceService.create_workspace("WS Phase2 B", ctx["admin"])["id"]
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
            (f"mem_{uuid.uuid4().hex[:8]}", ws_b, ctx["acct"], "accountant"),
        )
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    exp_future = (datetime.now(timezone.utc) + timedelta(hours=12)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")

    # R4-01 Scenario 1: Finalize fails in WS A leaving claimed_document_id; retry into WS B must return 409 CLAIM_WORKSPACE_MISMATCH
    sid_r41, tok_r41, _ = GuestScanService.get_or_create_session(None, "192.0.2.70", "phase2-test-secret-key")
    sf41 = storage_mod.BASE_STORAGE_DIR / "guest" / sid_r41 / "gsc_r41.xml"
    sf41.parent.mkdir(parents=True, exist_ok=True)
    sf41.write_bytes(xml_bytes)
    rel41 = str(sf41.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at)
            VALUES ('gsc_r41', ?, 'r41.xml', 'h41', ?, 'invoice_xml_hddt', 1, ?, 'done', ?)
            """,
            (sid_r41, len(xml_bytes), rel41, exp_future),
        )

    orig_finalize = PipelineOrchestrator._finalize_and_persist_extraction

    def boom_finalize(**kwargs):
        raise RuntimeError("transient finalize failure")

    monkeypatch.setattr(PipelineOrchestrator, "_finalize_and_persist_extraction", boom_finalize)
    res_a_fail = GuestScanService.claim_guest_scans(sid_r41, ctx["acct"], ctx["ws_id"])
    assert res_a_fail["failed_count"] == 1
    assert res_a_fail["claimed_count"] == 0

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT claimed_workspace_id, claimed_by_user_id FROM guest_sessions WHERE id = ?", (sid_r41,))
        srow = cur.fetchone()
        assert srow["claimed_workspace_id"] == ctx["ws_id"]
        assert srow["claimed_by_user_id"] is None
        cur.execute("SELECT status, claimed_document_id FROM guest_scans WHERE id = 'gsc_r41'")
        grow = cur.fetchone()
        assert grow["status"] == "claim_failed"
        assert grow["claimed_document_id"] is not None
        doc_a_id = grow["claimed_document_id"]

    # Cross-workspace retry via HTTP must return 409 CLAIM_WORKSPACE_MISMATCH + request_id and leave WS B empty
    monkeypatch.setattr(PipelineOrchestrator, "_finalize_and_persist_extraction", orig_finalize)
    monkeypatch.setattr(app, "testing", True)
    c_r41 = app.test_client()
    c_r41.set_cookie("localhost", GUEST_COOKIE_NAME, tok_r41)
    r_mismatch = c_r41.post(
        "/api/v1/auth/claim-guest",
        headers={"X-User-ID": ctx["acct"]},
        json={"workspace_id": ws_b},
    )
    assert r_mismatch.status_code == 409
    mismatch_json = r_mismatch.get_json()
    assert mismatch_json["error"]["code"] == "CLAIM_WORKSPACE_MISMATCH"
    assert mismatch_json.get("request_id")
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM documents WHERE workspace_id = ?", (ws_b,))
        assert cur.fetchone()["cnt"] == 0

    # Retry into original WS A succeeds and reuses the existing document (no duplicate)
    r_retry_a = c_r41.post(
        "/api/v1/auth/claim-guest",
        headers={"X-User-ID": ctx["acct"]},
        json={"workspace_id": ctx["ws_id"]},
    )
    assert r_retry_a.status_code == 200
    assert r_retry_a.get_json()["data"]["claimed_count"] == 1
    assert r_retry_a.get_json()["data"]["documents"][0]["document_id"] == doc_a_id

    # R4-01 Scenario 2: Stale claim (>300s) taken over before A reaches _finalize_and_persist_extraction
    # must NOT persist extraction twice or create a second document in another workspace.
    sid_r42, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.71", "phase2-test-secret-key")
    sf42 = storage_mod.BASE_STORAGE_DIR / "guest" / sid_r42 / "gsc_r42.xml"
    sf42.parent.mkdir(parents=True, exist_ok=True)
    sf42.write_bytes(xml_bytes)
    rel42 = str(sf42.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at)
            VALUES ('gsc_r42', ?, 'r42.xml', 'h42', ?, 'invoice_xml_hddt', 1, ?, 'done', ?)
            """,
            (sid_r42, len(xml_bytes), rel42, exp_future),
        )

    orig_create = DocumentService.create_or_reference_document
    finalize_calls = []

    def tracking_finalize(**kwargs):
        finalize_calls.append(kwargs["document_id"])
        return orig_finalize(**kwargs)

    stale_ts = (datetime.now(timezone.utc) - timedelta(seconds=600)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")

    def steal_right_after_create(**kwargs):
        res = orig_create(**kwargs)
        # Simulate stale takeover occurring after A created doc & before A reaches _finalize_and_persist_extraction
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE guest_scans SET claim_started_at = ?, claim_token = 'clm_taken_over' WHERE id = 'gsc_r42'", (stale_ts,))
        return res

    monkeypatch.setattr(DocumentService, "create_or_reference_document", steal_right_after_create)
    monkeypatch.setattr(PipelineOrchestrator, "_finalize_and_persist_extraction", tracking_finalize)
    res_stale = GuestScanService.claim_guest_scans(sid_r42, ctx["acct"], ctx["ws_id"])
    assert res_stale["claimed_count"] == 0
    assert finalize_calls == []
    monkeypatch.setattr(DocumentService, "create_or_reference_document", orig_create)
    monkeypatch.setattr(PipelineOrchestrator, "_finalize_and_persist_extraction", orig_finalize)

    # Confirm WS B cannot take over the stale claim once session is bound to WS A
    try:
        GuestScanService.claim_guest_scans(sid_r42, ctx["acct"], ws_b)
        assert False, "Expected CLAIM_WORKSPACE_MISMATCH for WS B"
    except GuestScanError as exc:
        assert exc.code == "CLAIM_WORKSPACE_MISMATCH"
        assert exc.status_code == 409

    # R4-02: Strict JSON object parsing rejects malformed JSON, null, arrays, and empty body where required
    c_r402 = app.test_client()
    for bad_body in (b"null", b"{", b"[]"):
        resp = c_r402.post(
            f"/api/v1/workspaces/{ctx['ws_id']}/invite-links",
            headers={"X-User-ID": ctx["chief"], "Content-Type": "application/json"},
            data=bad_body,
        )
        assert resp.status_code == 400, f"Expected 400 for {bad_body!r}, got {resp.status_code}"
        j = resp.get_json()
        assert j["error"]["code"] == "INVALID_PARAMS"
        assert j.get("request_id")

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM workspace_invite_links WHERE workspace_id = ?", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 0

    c_r402.set_cookie("localhost", GUEST_COOKIE_NAME, tok_r41)
    for bad_body in (b"", b"null", b"{", b"[]"):
        resp = c_r402.post(
            "/api/v1/auth/claim-guest",
            headers={"X-User-ID": ctx["acct"], "Content-Type": "application/json"},
            data=bad_body,
        )
        assert resp.status_code == 400, f"Expected 400 for {bad_body!r}, got {resp.status_code}"
        j = resp.get_json()
        assert j["error"]["code"] == "INVALID_PARAMS"
        assert j.get("request_id")


def test_r5_01_to_r5_05_regressions(monkeypatch):
    from src.pipeline.orchestrator import PipelineOrchestrator

    ctx = _seed_ws_with_roles()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    exp_future = (datetime.now(timezone.utc) + timedelta(hours=12)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")

    # R5-01: Ownership takeover occurring AFTER the pre-check (inside _evaluate_3tier_confidences)
    # must roll back cleanly inside _save_extractions_to_db's transaction -> exactly 1 extraction row.
    sid_r51, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.80", "phase2-test-secret-key")
    sf51 = storage_mod.BASE_STORAGE_DIR / "guest" / sid_r51 / "gsc_r51.xml"
    sf51.parent.mkdir(parents=True, exist_ok=True)
    sf51.write_bytes(xml_bytes)
    rel51 = str(sf51.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at)
            VALUES ('gsc_r51', ?, 'r51.xml', 'h51', ?, 'invoice_xml_hddt', 1, ?, 'done', ?)
            """,
            (sid_r51, len(xml_bytes), rel51, exp_future),
        )

    orig_eval_conf = PipelineOrchestrator._evaluate_3tier_confidences
    stale_ts = (datetime.now(timezone.utc) - timedelta(seconds=600)).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    interleaved = {"done": False}
    winner_res = {}

    def interleave_winner(ext_copy, validations_list, semantic_audit):
        res = orig_eval_conf(ext_copy, validations_list, semantic_audit)
        if not interleaved["done"]:
            interleaved["done"] = True
            with get_db_cursor(commit=True) as cur:
                cur.execute("UPDATE guest_scans SET claim_started_at = ? WHERE id = 'gsc_r51'", (stale_ts,))
            # Second claimant takes over stale claim and commits real extraction + status='claimed'
            winner_res.update(GuestScanService.claim_guest_scans(sid_r51, ctx["acct"], ctx["ws_id"]))
        return res

    with monkeypatch.context() as mp:
        mp.setattr(PipelineOrchestrator, "_evaluate_3tier_confidences", staticmethod(interleave_winner))
        stale_res = GuestScanService.claim_guest_scans(sid_r51, ctx["acct"], ctx["ws_id"])

    assert interleaved["done"] is True
    assert winner_res.get("claimed_count") == 1
    assert stale_res["claimed_count"] == 0
    doc_r51_id = winner_res["documents"][0]["document_id"]
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM extractions WHERE document_id = ?", (doc_r51_id,))
        assert cur.fetchone()["cnt"] == 1
        cur.execute("SELECT status, claimed_document_id FROM guest_scans WHERE id = 'gsc_r51'")
        grow = cur.fetchone()
        assert grow["status"] == "claimed"
        assert grow["claimed_document_id"] == doc_r51_id

    # R5-02: After session revocation, a subsequent quick_scan_bytes() on the same session
    # MUST be rejected (409 GUEST_SESSION_CLAIMED) instead of creating an invisible 'done' scan.
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT claimed_by_user_id FROM guest_sessions WHERE id = ?", (sid_r51,))
        assert cur.fetchone()["claimed_by_user_id"] == ctx["acct"]
    with pytest.raises(GuestScanError) as exc_r52:
        GuestScanService.quick_scan_bytes(sid_r51, "192.0.2.80", "phase2-test-secret-key", "late.xml", xml_bytes)
    assert exc_r52.value.status_code == 409
    assert exc_r52.value.code == "GUEST_SESSION_CLAIMED"

    # R5-02b: When an in-flight 'extracting' scan exists on the session, session_revoked is False & cookie stays.
    sid_r52, tok_r52, _ = GuestScanService.get_or_create_session(None, "192.0.2.81", "phase2-test-secret-key")
    sf52 = storage_mod.BASE_STORAGE_DIR / "guest" / sid_r52 / "gsc_r52_ok.xml"
    sf52.parent.mkdir(parents=True, exist_ok=True)
    sf52.write_bytes(xml_bytes)
    rel52 = str(sf52.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at)
            VALUES ('gsc_r52_ok', ?, 'ok52.xml', 'h52a', ?, 'invoice_xml_hddt', 1, ?, 'done', ?)
            """,
            (sid_r52, len(xml_bytes), rel52, exp_future),
        )
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at)
            VALUES ('gsc_r52_busy', ?, 'busy52.xml', 'h52b', 100, 'invoice_xml_hddt', 1, '', 'extracting', ?)
            """,
            (sid_r52, exp_future),
        )
    monkeypatch.setattr(app, "testing", True)
    c_r52 = app.test_client()
    c_r52.set_cookie("localhost", GUEST_COOKIE_NAME, tok_r52)
    r_r52 = c_r52.post("/api/v1/auth/claim-guest", headers={"X-User-ID": ctx["acct"]}, json={"workspace_id": ctx["ws_id"]})
    assert r_r52.status_code == 200
    assert r_r52.get_json()["data"]["session_revoked"] is False
    assert r_r52.get_json()["data"]["pending_count"] == 1
    assert f"{GUEST_COOKIE_NAME}=;" not in (r_r52.headers.get("Set-Cookie") or "")

    # R5-03: Missing temp file on scan #1 marks ONLY scan #1 'claim_failed' and still claims valid scan #2.
    sid_r53, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.82", "phase2-test-secret-key")
    sf53_ok = storage_mod.BASE_STORAGE_DIR / "guest" / sid_r53 / "gsc_r53_ok.xml"
    sf53_ok.parent.mkdir(parents=True, exist_ok=True)
    sf53_ok.write_bytes(xml_bytes)
    rel53_ok = str(sf53_ok.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    rel53_miss = f"{storage_mod.BASE_STORAGE_DIR.name}/guest/{sid_r53}/does_not_exist.xml"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at, created_at)
            VALUES ('gsc_r53_miss', ?, 'miss53.xml', 'h53a', 100, 'invoice_xml_hddt', 1, ?, 'done', ?, '2026-01-01 00:00:01')
            """,
            (sid_r53, rel53_miss, exp_future),
        )
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at, created_at)
            VALUES ('gsc_r53_ok', ?, 'ok53.xml', 'h53b', ?, 'invoice_xml_hddt', 1, ?, 'done', ?, '2026-01-01 00:00:02')
            """,
            (sid_r53, len(xml_bytes), rel53_ok, exp_future),
        )
    res_r53 = GuestScanService.claim_guest_scans(sid_r53, ctx["acct"], ctx["ws_id"])
    assert res_r53["failed_count"] == 1
    assert res_r53["claimed_count"] == 1
    assert res_r53["session_revoked"] is False
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT id, status FROM guest_scans WHERE guest_session_id = ? ORDER BY id", (sid_r53,))
        statuses_53 = {r["id"]: r["status"] for r in cur.fetchall()}
    assert statuses_53 == {"gsc_r53_miss": "claim_failed", "gsc_r53_ok": "claimed"}

    # R5-04: Invite endpoint accepts truly empty body b"" (201 defaults), rejects whitespace-only, scalars, invalid UTF-8
    c_r54 = app.test_client()
    r_empty_ok = c_r54.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/invite-links",
        headers={"X-User-ID": ctx["chief"]},
        data=b"",
    )
    assert r_empty_ok.status_code == 201
    for bad_body in (b" \r\n", b"0", b"true", b'"x"', b"\xff"):
        r_bad = c_r54.post(
            f"/api/v1/workspaces/{ctx['ws_id']}/invite-links",
            headers={"X-User-ID": ctx["chief"], "Content-Type": "application/json"},
            data=bad_body,
        )
        assert r_bad.status_code == 400, f"Expected 400 for {bad_body!r}, got {r_bad.status_code}"
        assert r_bad.get_json()["error"]["code"] == "INVALID_PARAMS"
        assert r_bad.get_json().get("request_id")

    # R5-05: Strict integer validation rejects 1e999 (no OverflowError 500), booleans, floats, strings
    for bad_raw in (
        b'{"max_uses":1e999}',
        b'{"max_uses":true}',
        b'{"expires_hours":1.2}',
        b'{"max_uses":"10"}',
        b'{"expires_hours":false}',
    ):
        r_num = c_r54.post(
            f"/api/v1/workspaces/{ctx['ws_id']}/invite-links",
            headers={"X-User-ID": ctx["chief"], "Content-Type": "application/json"},
            data=bad_raw,
        )
        assert r_num.status_code == 400, f"Expected 400 for {bad_raw!r}, got {r_num.status_code}"
        assert r_num.get_json()["error"]["code"] == "INVALID_PARAMS"
        assert r_num.get_json().get("request_id")


def test_r6_01_to_r6_04_regressions(monkeypatch):
    import src.services.invite_service as invite_mod

    ctx = _seed_ws_with_roles()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()

    # R6-02: Timezone-aware UTC (+00:00) on PostgreSQL, naive UTC on SQLite, round-trip safe
    sample_dt = datetime(2026, 12, 29, 5, 30, 0, tzinfo=timezone.utc)
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "is_postgres", lambda: True)
        mp.setattr(invite_mod, "is_postgres", lambda: True)
        g_pg = guest_mod._format_utc(sample_dt)
        i_pg = invite_mod._format_utc(sample_dt)
        assert g_pg.endswith("+00:00"), g_pg
        assert i_pg.endswith("+00:00"), i_pg
        assert guest_mod._parse_utc(g_pg) == sample_dt
        assert invite_mod._parse_utc(i_pg) == sample_dt
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "is_postgres", lambda: False)
        mp.setattr(invite_mod, "is_postgres", lambda: False)
        g_sq = guest_mod._format_utc(sample_dt)
        i_sq = invite_mod._format_utc(sample_dt)
        assert "+" not in g_sq and "+" not in i_sq
        assert guest_mod._parse_utc(g_sq) == sample_dt
        assert invite_mod._parse_utc(i_sq) == sample_dt

    # R6-01: Document-link UPDATE rejects overwriting an already-linked claimed_document_id
    # and removes the orphan 'uploaded' document row.
    from src.services.document_service import DocumentService
    sid_r61, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.90", "phase2-test-secret-key")
    sf61 = storage_mod.BASE_STORAGE_DIR / "guest" / sid_r61 / "gsc_r61.xml"
    sf61.parent.mkdir(parents=True, exist_ok=True)
    sf61.write_bytes(xml_bytes)
    rel61 = str(sf61.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    exp_future = guest_mod._format_utc(guest_mod._utc_now() + timedelta(hours=12))
    existing_doc, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx["ws_id"], filename="existing_r61.xml", file_bytes=xml_bytes, doc_type="invoice_xml_hddt"
    )
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at)
            VALUES ('gsc_r61', ?, 'r61.xml', 'h61', ?, 'invoice_xml_hddt', 1, ?, 'done', ?)
            """,
            (sid_r61, len(xml_bytes), rel61, exp_future),
        )
    orig_create = DocumentService.create_or_reference_document

    def race_link_before_ours(**kwargs):
        # Create a distinct doc row and simulate another claimant linking existing_doc first
        res = orig_create(
            workspace_id=kwargs["workspace_id"],
            filename="orphan_r61.xml",
            file_bytes=kwargs["file_bytes"] + b"<!-- orphan -->",
            doc_type=kwargs["doc_type"],
        )
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE guest_scans SET claimed_document_id = ? WHERE id = 'gsc_r61'", (existing_doc["id"],))
        return res

    with monkeypatch.context() as mp:
        mp.setattr(DocumentService, "create_or_reference_document", race_link_before_ours)
        r61_res = GuestScanService.claim_guest_scans(sid_r61, ctx["acct"], ctx["ws_id"])
    assert r61_res["claimed_count"] == 0
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM documents WHERE workspace_id = ?", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 1  # orphan deleted, only existing_doc survives
        cur.execute("SELECT claimed_document_id FROM guest_scans WHERE id = 'gsc_r61'")
        assert cur.fetchone()["claimed_document_id"] == existing_doc["id"]

    # R6-03 + R6-04: Upload crossing session expiration returns 410, creates zero 'done' scans,
    # cleans up temp storage, AND refunds reserved quota.
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    clock = {"now": t0}
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: clock["now"])
        sid_r63, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.91", "phase2-test-secret-key")
        # Force session to expire at t0 + 1s
        exp_1s = guest_mod._format_utc(t0 + timedelta(seconds=1))
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE guest_sessions SET expires_at = ? WHERE id = ?", (exp_1s, sid_r63))

        # Scenario A: expires right after _reserve_quota (before placeholder INSERT)
        orig_reserve = GuestScanService._reserve_quota

        def advance_after_reserve(*args, **kwargs):
            r = orig_reserve(*args, **kwargs)
            clock["now"] = t0 + timedelta(seconds=5)
            return r

        mp.setattr(GuestScanService, "_reserve_quota", advance_after_reserve)
        with pytest.raises(GuestScanError) as exc_a:
            GuestScanService.quick_scan_bytes(sid_r63, "192.0.2.91", "phase2-test-secret-key", "late_a.xml", xml_bytes)
        assert exc_a.value.status_code == 410
        assert exc_a.value.code == "GUEST_SESSION_EXPIRED"

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT fast_lane_scans_used FROM guest_sessions WHERE id = ?", (sid_r63,))
            assert cur.fetchone()["fast_lane_scans_used"] == 0
            cur.execute("SELECT COUNT(*) AS cnt FROM guest_scans WHERE guest_session_id = ?", (sid_r63,))
            assert cur.fetchone()["cnt"] == 0

        # Scenario B: expires during extraction (before completion UPDATE -> status='done')
        clock["now"] = t0
        mp.setattr(GuestScanService, "_reserve_quota", orig_reserve)
        from src.pipeline.orchestrator import PipelineOrchestrator
        orig_extract = PipelineOrchestrator.extract_stateless_bytes

        def advance_during_extract(*args, **kwargs):
            r = orig_extract(*args, **kwargs)
            clock["now"] = t0 + timedelta(seconds=5)
            return r

        mp.setattr(PipelineOrchestrator, "extract_stateless_bytes", advance_during_extract)
        with pytest.raises(GuestScanError) as exc_b:
            GuestScanService.quick_scan_bytes(sid_r63, "192.0.2.91", "phase2-test-secret-key", "late_b.xml", xml_bytes)
        assert exc_b.value.status_code == 410
        assert exc_b.value.code == "GUEST_SESSION_EXPIRED"

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT fast_lane_scans_used FROM guest_sessions WHERE id = ?", (sid_r63,))
            assert cur.fetchone()["fast_lane_scans_used"] == 0
            cur.execute("SELECT status FROM guest_scans WHERE guest_session_id = ?", (sid_r63,))
            assert [r["status"] for r in cur.fetchall()] == ["failed"]
        guest_dir = storage_mod.BASE_STORAGE_DIR / "guest" / sid_r63
        assert not guest_dir.exists() or list(guest_dir.iterdir()) == []


def test_r7_01_to_r7_04_regressions(monkeypatch):
    from src.pipeline.orchestrator import PipelineOrchestrator
    import src.services.invite_service as invite_mod

    ctx = _seed_ws_with_roles()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()

    # R7-01: Missing/purged or expired session MUST NOT be recreated inside _reserve_quota().
    with pytest.raises(GuestScanError) as exc_missing:
        GuestScanService.quick_scan_bytes("gsess_purged_r71", "192.0.2.95", "phase2-test-secret-key", "r71.xml", xml_bytes)
    assert exc_missing.value.status_code == 410
    assert exc_missing.value.code == "GUEST_SESSION_EXPIRED"
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_sessions WHERE id = 'gsess_purged_r71'")
        assert cur.fetchone()["cnt"] == 0
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_ip_quotas")
        assert cur.fetchone()["cnt"] == 0

    sid_exp, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.96", "phase2-test-secret-key")
    past_str = guest_mod._format_utc(guest_mod._utc_now() - timedelta(seconds=10))
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE guest_sessions SET expires_at = ? WHERE id = ?", (past_str, sid_exp))
    with pytest.raises(GuestScanError) as exc_exp:
        GuestScanService.quick_scan_bytes(sid_exp, "192.0.2.96", "phase2-test-secret-key", "r71b.xml", xml_bytes)
    assert exc_exp.value.status_code == 410
    assert exc_exp.value.code == "GUEST_SESSION_EXPIRED"
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_scans WHERE guest_session_id = ?", (sid_exp,))
        assert cur.fetchone()["cnt"] == 0

    # R7-02: Failed temp deletion on completion expiry preserves storage_uri so purge can retry later.
    t0 = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
    clock = {"now": t0}
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: clock["now"])
        sid_r72, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.97", "phase2-test-secret-key")
        exp_1s = guest_mod._format_utc(t0 + timedelta(seconds=1))
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE guest_sessions SET expires_at = ? WHERE id = ?", (exp_1s, sid_r72))
        orig_save = guest_mod._save_guest_object

        def expire_after_save(gsid, scan_id, ext, data):
            uri = orig_save(gsid, scan_id, ext, data)
            clock["now"] = t0 + timedelta(seconds=5)
            return uri

        mp.setattr(guest_mod, "_save_guest_object", expire_after_save)
        mp.setattr(guest_mod, "_delete_guest_object", lambda uri: False)
        with pytest.raises(GuestScanError) as exc_r72:
            GuestScanService.quick_scan_bytes(sid_r72, "192.0.2.97", "phase2-test-secret-key", "r72.xml", xml_bytes)
        assert exc_r72.value.status_code == 410
        assert exc_r72.value.code == "GUEST_SESSION_EXPIRED"

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT fast_lane_scans_used FROM guest_sessions WHERE id = ?", (sid_r72,))
            assert cur.fetchone()["fast_lane_scans_used"] == 0
            cur.execute("SELECT status, storage_uri FROM guest_scans WHERE guest_session_id = ?", (sid_r72,))
            r72_row = cur.fetchone()
            assert r72_row["status"] == "failed"
            assert r72_row["storage_uri"] != ""
            kept_uri = r72_row["storage_uri"]
        assert (storage_mod.BASE_STORAGE_DIR.parent / kept_uri).exists()
    # Once deletion succeeds (with session expired), purge removes the retained temp file.
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: t0 + timedelta(seconds=5))
        GuestScanService.purge_expired_guest_scans(batch_limit=50)
    assert not (storage_mod.BASE_STORAGE_DIR.parent / kept_uri).exists()

    # R7-03: Soft-deleting the linked doc after a failed claim lets retry create & link a replacement cleanly.
    sid_r73, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.98", "phase2-test-secret-key")
    sf73 = storage_mod.BASE_STORAGE_DIR / "guest" / sid_r73 / "gsc_r73.xml"
    sf73.parent.mkdir(parents=True, exist_ok=True)
    sf73.write_bytes(xml_bytes)
    rel73 = str(sf73.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    exp_future = guest_mod._format_utc(guest_mod._utc_now() + timedelta(hours=12))
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at)
            VALUES ('gsc_r73', ?, 'r73.xml', 'h73', ?, 'invoice_xml_hddt', 1, ?, 'done', ?)
            """,
            (sid_r73, len(xml_bytes), rel73, exp_future),
        )
    with monkeypatch.context() as mp:
        mp.setattr(PipelineOrchestrator, "_finalize_and_persist_extraction", lambda **kw: (_ for _ in ()).throw(RuntimeError("boom")))
        fail_res = GuestScanService.claim_guest_scans(sid_r73, ctx["acct"], ctx["ws_id"])
    assert fail_res["failed_count"] == 1
    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT claimed_document_id FROM guest_scans WHERE id = 'gsc_r73'")
        d1_id = cur.fetchone()["claimed_document_id"]
        assert d1_id is not None
        cur.execute("UPDATE documents SET deleted_at = CURRENT_TIMESTAMP WHERE id = ?", (d1_id,))

    retry_res = GuestScanService.claim_guest_scans(sid_r73, ctx["acct"], ctx["ws_id"])
    assert retry_res["claimed_count"] == 1
    assert retry_res["failed_count"] == 0
    d2_id = retry_res["documents"][0]["document_id"]
    assert d2_id != d1_id
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, claimed_document_id FROM guest_scans WHERE id = 'gsc_r73'")
        r73_row = cur.fetchone()
        assert r73_row["status"] == "claimed"
        assert r73_row["claimed_document_id"] == d2_id

    # R7-04: accept_invite_link evaluates _utc_now() AFTER acquiring the write lock.
    t_inv = datetime(2026, 12, 29, 14, 0, 0, tzinfo=timezone.utc)
    inv_clock = {"now": t_inv}
    with monkeypatch.context() as mp:
        mp.setattr(invite_mod, "_utc_now", lambda: inv_clock["now"])
        inv = InviteService.create_invite_link(ctx["ws_id"], ctx["chief"], role="accountant", max_uses=5, expires_hours=1)
        orig_lock = invite_mod.begin_write_lock

        def expire_while_waiting_for_lock(cur, lock_key=None):
            res = orig_lock(cur, lock_key=lock_key)
            inv_clock["now"] = t_inv + timedelta(hours=1, seconds=1)
            return res

        mp.setattr(invite_mod, "begin_write_lock", expire_while_waiting_for_lock)
        new_user = _seed_user("viewer")
        with pytest.raises(InviteError) as exc_inv:
            InviteService.accept_invite_link(inv["raw_token"], new_user)
        assert exc_inv.value.status_code == 410
        assert exc_inv.value.code == "INVITE_EXPIRED"


def test_r8_01_and_r8_02_regressions(monkeypatch):
    from src.pipeline.orchestrator import PipelineOrchestrator

    xml_bytes = SAMPLE_XML_PATH.read_bytes()

    # R8-01 Case A: Slow extraction (+310s) purged mid-flight -> returns 410, saves NO temp file, refunds IP quota.
    t0 = datetime(2026, 12, 29, 15, 0, 0, tzinfo=timezone.utc)
    clock_a = {"now": t0}
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: clock_a["now"])
        sid_a, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.101", "phase2-test-secret-key")
        exp_10s = guest_mod._format_utc(t0 + timedelta(seconds=10))
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE guest_sessions SET expires_at = ? WHERE id = ?", (exp_10s, sid_a))
        orig_extract = PipelineOrchestrator.extract_stateless_bytes

        def slow_extract_with_purge(*args, **kwargs):
            res = orig_extract(*args, **kwargs)
            clock_a["now"] = t0 + timedelta(seconds=310)
            GuestScanService.purge_expired_guest_scans(batch_limit=50)
            return res

        mp.setattr(PipelineOrchestrator, "extract_stateless_bytes", slow_extract_with_purge)
        with pytest.raises(GuestScanError) as exc_a:
            GuestScanService.quick_scan_bytes(sid_a, "192.0.2.101", "phase2-test-secret-key", "slow_a.xml", xml_bytes)
        assert exc_a.value.status_code == 410
        assert exc_a.value.code == "GUEST_SESSION_EXPIRED"
        guest_dir_a = storage_mod.BASE_STORAGE_DIR / "guest" / sid_a
        assert not guest_dir_a.exists() or list(guest_dir_a.iterdir()) == []
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT fast_lane_scans_used FROM guest_ip_quotas WHERE daily_date = ?", (t0.strftime("%Y-%m-%d"),))
            qrow = cur.fetchone()
            assert not qrow or qrow["fast_lane_scans_used"] == 0

    # R8-01 Case B: Purge deletes session/scan AFTER _save_guest_object and deletion fails ->
    # durable expired tombstone row retains storage_uri so a later purge deletes the file.
    clock_b = {"now": t0}
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: clock_b["now"])
        sid_b, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.102", "phase2-test-secret-key")
        orig_save = guest_mod._save_guest_object

        def save_then_purge(gsid, scan_id, ext, data):
            uri = orig_save(gsid, scan_id, ext, data)
            clock_b["now"] = t0 + timedelta(hours=25)
            with get_db_cursor(commit=True) as cur:
                cur.execute("DELETE FROM guest_sessions WHERE id = ?", (gsid,))
            return uri

        mp.setattr(guest_mod, "_save_guest_object", save_then_purge)
        mp.setattr(guest_mod, "_delete_guest_object", lambda uri: False)
        with pytest.raises(GuestScanError) as exc_b:
            GuestScanService.quick_scan_bytes(sid_b, "192.0.2.102", "phase2-test-secret-key", "slow_b.xml", xml_bytes)
        assert exc_b.value.status_code == 410
        assert exc_b.value.code == "GUEST_SESSION_EXPIRED"

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT status, storage_uri FROM guest_scans WHERE guest_session_id = ?", (sid_b,))
            tomb = cur.fetchone()
            assert tomb is not None
            assert tomb["status"] == "failed"
            assert tomb["storage_uri"] != ""
            tomb_uri = tomb["storage_uri"]
        assert (storage_mod.BASE_STORAGE_DIR.parent / tomb_uri).exists()

    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: t0 + timedelta(days=2))
        GuestScanService.purge_expired_guest_scans(batch_limit=50)
    assert not (storage_mod.BASE_STORAGE_DIR.parent / tomb_uri).exists()
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_scans WHERE guest_session_id = ?", (sid_b,))
        assert cur.fetchone()["cnt"] == 0

    # R8-02: Session at quota limit expires while waiting for _reserve_quota lock -> 410 (NOT 429).
    t_q = datetime(2026, 12, 29, 16, 0, 0, tzinfo=timezone.utc)
    q_clock = {"now": t_q}
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: q_clock["now"])
        sid_q, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.103", "phase2-test-secret-key")
        exp_3s = guest_mod._format_utc(t_q + timedelta(seconds=3))
        daily_q = t_q.strftime("%Y-%m-%d")
        with get_db_cursor(commit=True) as cur:
            cur.execute(
                "UPDATE guest_sessions SET daily_date = ?, fast_lane_scans_used = ?, expires_at = ? WHERE id = ?",
                (daily_q, GUEST_DAILY_FAST_LANE_LIMIT, exp_3s, sid_q),
            )
        orig_lock = guest_mod.begin_write_lock

        def expire_during_lock_wait(cur, lock_key=None):
            res = orig_lock(cur, lock_key=lock_key)
            q_clock["now"] = t_q + timedelta(seconds=5)
            return res

        mp.setattr(guest_mod, "begin_write_lock", expire_during_lock_wait)
        with pytest.raises(GuestScanError) as exc_q:
            GuestScanService.quick_scan_bytes(sid_q, "192.0.2.103", "phase2-test-secret-key", "r82.xml", xml_bytes)
        assert exc_q.value.status_code == 410
        assert exc_q.value.code == "GUEST_SESSION_EXPIRED"

    # R8-01 Case C (caught via R9 pg.log): Concurrent purge Step 1 reading storage_uri=''
    # must NOT delete a failed row after quick_scan_bytes writes a non-empty storage_uri.
    sid_c, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.104", "phase2-test-secret-key")
    sf_c = storage_mod.BASE_STORAGE_DIR / "guest" / sid_c / "gsc_r81c.xml"
    sf_c.parent.mkdir(parents=True, exist_ok=True)
    sf_c.write_bytes(xml_bytes)
    rel_c = str(sf_c.relative_to(storage_mod.BASE_STORAGE_DIR.parent))
    past_c = guest_mod._format_utc(t0 - timedelta(seconds=10))
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO guest_scans (id, guest_session_id, filename, file_hash, file_size, doc_type, page_count, storage_uri, status, expires_at)
            VALUES ('gsc_r81c', ?, 'c.xml', 'hc', ?, 'invoice_xml_hddt', 1, '', 'extracting', ?)
            """,
            (sid_c, len(xml_bytes), past_c),
        )

    def mutate_uri_during_delete(uri):
        if not uri:
            with get_db_cursor(commit=True) as cur:
                cur.execute("UPDATE guest_scans SET status = 'failed', storage_uri = ? WHERE id = 'gsc_r81c'", (rel_c,))
            return True
        return False

    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: t0)
        mp.setattr(guest_mod, "_delete_guest_object", mutate_uri_during_delete)
        GuestScanService.purge_expired_guest_scans(batch_limit=50)
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT storage_uri FROM guest_scans WHERE id = 'gsc_r81c'")
        row_c = cur.fetchone()
        assert row_c is not None and row_c["storage_uri"] == rel_c
    assert sf_c.exists()
    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: t0 + timedelta(hours=1))
        GuestScanService.purge_expired_guest_scans(batch_limit=50)
    assert not sf_c.exists()


def test_r9_01_partial_write_cleanup_and_refund(monkeypatch):
    from src.pipeline.orchestrator import PipelineOrchestrator

    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    t0 = datetime(2026, 12, 29, 17, 0, 0, tzinfo=timezone.utc)
    daily_str = t0.strftime("%Y-%m-%d")

    # Case A: Partial write (512 bytes) + immediate delete succeeds -> file removed, storage_uri='', quota refunded.
    written_a = []

    def partial_write_a(self_path, data):
        written_a.append(self_path)
        with self_path.open("wb") as fh:
            fh.write(data[:512])
        raise OSError(28, "simulated disk full after short write")

    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: t0)
        sid_a, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.111", "phase2-test-secret-key")
        mp.setattr(Path, "write_bytes", partial_write_a)
        mp.setattr(PipelineOrchestrator, "extract_stateless_bytes", lambda *a, **k: {})
        with pytest.raises(OSError):
            GuestScanService.quick_scan_bytes(sid_a, "192.0.2.111", "phase2-test-secret-key", "partial_a.xml", xml_bytes)
    assert len(written_a) == 1
    assert not written_a[0].exists()
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, storage_uri FROM guest_scans WHERE guest_session_id = ?", (sid_a,))
        row_a = cur.fetchone()
        assert row_a["status"] == "failed"
        assert row_a["storage_uri"] == ""
        cur.execute("SELECT fast_lane_scans_used FROM guest_sessions WHERE id = ?", (sid_a,))
        assert cur.fetchone()["fast_lane_scans_used"] == 0
        cur.execute("SELECT fast_lane_scans_used FROM guest_ip_quotas WHERE daily_date = ?", (daily_str,))
        assert cur.fetchone()["fast_lane_scans_used"] == 0

    # Case B: Partial write (512 bytes) + immediate delete fails -> URI retained on failed row,
    # quota refunded, and subsequent purge removes both the 512-byte file and DB rows.
    written_b = []

    def partial_write_b(self_path, data):
        written_b.append(self_path)
        with self_path.open("wb") as fh:
            fh.write(data[:512])
        raise OSError(28, "simulated disk full after short write")

    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: t0)
        sid_b, _, _ = GuestScanService.get_or_create_session(None, "192.0.2.112", "phase2-test-secret-key")
        mp.setattr(Path, "write_bytes", partial_write_b)
        mp.setattr(guest_mod, "_delete_guest_object", lambda uri: False)
        mp.setattr(PipelineOrchestrator, "extract_stateless_bytes", lambda *a, **k: {})
        with pytest.raises(OSError):
            GuestScanService.quick_scan_bytes(sid_b, "192.0.2.112", "phase2-test-secret-key", "partial_b.xml", xml_bytes)
    assert len(written_b) == 1
    assert written_b[0].exists() and written_b[0].stat().st_size == 512
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, storage_uri FROM guest_scans WHERE guest_session_id = ?", (sid_b,))
        row_b = cur.fetchone()
        assert row_b["status"] == "failed"
        assert row_b["storage_uri"] != ""
        cur.execute("SELECT fast_lane_scans_used FROM guest_sessions WHERE id = ?", (sid_b,))
        assert cur.fetchone()["fast_lane_scans_used"] == 0
        cur.execute("SELECT fast_lane_scans_used FROM guest_ip_quotas WHERE ip_hash = ?", (guest_mod.hash_client_ip("192.0.2.112", "phase2-test-secret-key"),))
        assert cur.fetchone()["fast_lane_scans_used"] == 0

    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: t0 + timedelta(hours=25))
        GuestScanService.purge_expired_guest_scans(batch_limit=50)
    assert not written_b[0].exists()
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_scans WHERE guest_session_id = ?", (sid_b,))
        assert cur.fetchone()["cnt"] == 0
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_sessions WHERE id = ?", (sid_b,))
        assert cur.fetchone()["cnt"] == 0


def test_r10_01_placeholder_insert_failure_refunds_quota(monkeypatch):
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    secret = "phase2-test-secret-key"
    today = guest_mod._today_utc()

    # Case 1: Fresh session (0 prior usage) -> placeholder INSERT failure leaves (0, 0, 0)
    ip1 = "192.0.2.121"
    sid1, _, _ = GuestScanService.get_or_create_session(None, ip1, secret)
    ip1_hash = guest_mod.hash_client_ip(ip1, secret)
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            CREATE TRIGGER trg_fail_guest_scan_insert
            BEFORE INSERT ON guest_scans
            BEGIN
                SELECT RAISE(ABORT, 'simulated insert failure');
            END;
            """
        )
    try:
        with pytest.raises(sqlite3.DatabaseError):
            GuestScanService.quick_scan_bytes(sid1, ip1, secret, "fail1.xml", xml_bytes)
    finally:
        with get_db_cursor(commit=True) as cur:
            cur.execute("DROP TRIGGER IF EXISTS trg_fail_guest_scan_insert")

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_scans WHERE guest_session_id = ?", (sid1,))
        assert cur.fetchone()["cnt"] == 0
        cur.execute("SELECT fast_lane_scans_used FROM guest_sessions WHERE id = ?", (sid1,))
        assert cur.fetchone()["fast_lane_scans_used"] == 0
        cur.execute("SELECT fast_lane_scans_used FROM guest_ip_quotas WHERE ip_hash = ? AND daily_date = ?", (ip1_hash, today))
        assert cur.fetchone()["fast_lane_scans_used"] == 0

    # Case 2: Session with 1 prior successful scan -> failed 2nd INSERT preserves usage at (1, 1) and count 1
    ip2 = "192.0.2.122"
    sid2, _, _ = GuestScanService.get_or_create_session(None, ip2, secret)
    ip2_hash = guest_mod.hash_client_ip(ip2, secret)
    ok_res = GuestScanService.quick_scan_bytes(sid2, ip2, secret, "ok2.xml", xml_bytes)
    assert ok_res["status"] == "done"

    refund_calls = []
    orig_refund = guest_mod._refund_quota_in_tx

    def count_refund(*args, **kwargs):
        refund_calls.append(1)
        return orig_refund(*args, **kwargs)

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            CREATE TRIGGER trg_fail_guest_scan_insert
            BEFORE INSERT ON guest_scans
            BEGIN
                SELECT RAISE(ABORT, 'simulated insert failure');
            END;
            """
        )
    try:
        with monkeypatch.context() as mp:
            mp.setattr(guest_mod, "_refund_quota_in_tx", count_refund)
            with pytest.raises(sqlite3.DatabaseError):
                GuestScanService.quick_scan_bytes(sid2, ip2, secret, "fail2.xml", xml_bytes)
    finally:
        with get_db_cursor(commit=True) as cur:
            cur.execute("DROP TRIGGER IF EXISTS trg_fail_guest_scan_insert")

    assert len(refund_calls) == 1
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_scans WHERE guest_session_id = ?", (sid2,))
        assert cur.fetchone()["cnt"] == 1
        cur.execute("SELECT fast_lane_scans_used FROM guest_sessions WHERE id = ?", (sid2,))
        assert cur.fetchone()["fast_lane_scans_used"] == 1
        cur.execute("SELECT fast_lane_scans_used FROM guest_ip_quotas WHERE ip_hash = ? AND daily_date = ?", (ip2_hash, today))
        assert cur.fetchone()["fast_lane_scans_used"] == 1


def test_r11_01_and_r11_02_regressions(monkeypatch):
    from contextlib import contextmanager
    from src.services.storage import StorageService

    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    secret = "phase2-test-secret-key"
    today = guest_mod._today_utc()

    # R11-01: Hash failure runs BEFORE _reserve_quota -> zero quota consumed, tuple stays (1, 1, 1)
    ip1 = "192.0.2.131"
    sid1, _, _ = GuestScanService.get_or_create_session(None, ip1, secret)
    ip1_hash = guest_mod.hash_client_ip(ip1, secret)
    assert GuestScanService.quick_scan_bytes(sid1, ip1, secret, "ok1.xml", xml_bytes)["status"] == "done"
    with monkeypatch.context() as mp:
        mp.setattr(StorageService, "compute_sha256", staticmethod(lambda b: (_ for _ in ()).throw(OSError("hash unavailable"))))
        with pytest.raises(OSError, match="hash unavailable"):
            GuestScanService.quick_scan_bytes(sid1, ip1, secret, "fail_hash.xml", xml_bytes)
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_scans WHERE guest_session_id = ?", (sid1,))
        assert cur.fetchone()["cnt"] == 1
        cur.execute("SELECT fast_lane_scans_used FROM guest_sessions WHERE id = ?", (sid1,))
        assert cur.fetchone()["fast_lane_scans_used"] == 1
        cur.execute("SELECT fast_lane_scans_used FROM guest_ip_quotas WHERE ip_hash = ? AND daily_date = ?", (ip1_hash, today))
        assert cur.fetchone()["fast_lane_scans_used"] == 1

    # R11-02: Commit-time failure on placeholder_rejected refund transaction rolls back,
    # leaves quota_refunded=False, and outer except compensates cleanly -> (1, 1, 1).
    ip2 = "192.0.2.132"
    sid2, _, _ = GuestScanService.get_or_create_session(None, ip2, secret)
    ip2_hash = guest_mod.hash_client_ip(ip2, secret)
    assert GuestScanService.quick_scan_bytes(sid2, ip2, secret, "ok2.xml", xml_bytes)["status"] == "done"

    t0 = guest_mod._utc_now()
    clock = {"now": t0}
    orig_reserve = GuestScanService._reserve_quota
    orig_get_cursor = guest_mod.get_db_cursor
    tx_state = {"armed": False, "failed_once": False}

    def expire_after_reserve(*args, **kwargs):
        res = orig_reserve(*args, **kwargs)
        with get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE guest_sessions SET expires_at = ? WHERE id = ?", (guest_mod._format_utc(t0 - timedelta(seconds=1)), sid2))
        tx_state["armed"] = True
        return res

    @contextmanager
    def failing_commit_cursor(commit=False):
        if commit and tx_state["armed"] and not tx_state["failed_once"]:
            tx_state["failed_once"] = True
            with orig_get_cursor(commit=False) as cur:
                yield cur
                raise RuntimeError("rollback before commit")
        else:
            with orig_get_cursor(commit=commit) as cur:
                yield cur

    with monkeypatch.context() as mp:
        mp.setattr(guest_mod, "_utc_now", lambda: clock["now"])
        mp.setattr(GuestScanService, "_reserve_quota", expire_after_reserve)
        mp.setattr(guest_mod, "get_db_cursor", failing_commit_cursor)
        with pytest.raises(RuntimeError, match="rollback before commit"):
            GuestScanService.quick_scan_bytes(sid2, ip2, secret, "fail_commit.xml", xml_bytes)

    assert tx_state["failed_once"] is True
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM guest_scans WHERE guest_session_id = ?", (sid2,))
        assert cur.fetchone()["cnt"] == 1
        cur.execute("SELECT fast_lane_scans_used FROM guest_sessions WHERE id = ?", (sid2,))
        assert cur.fetchone()["fast_lane_scans_used"] == 1
        cur.execute("SELECT fast_lane_scans_used FROM guest_ip_quotas WHERE ip_hash = ? AND daily_date = ?", (ip2_hash, today))
        assert cur.fetchone()["fast_lane_scans_used"] == 1


def test_r12_01_image_lane_returns_503_without_local_ai(monkeypatch):
    import sys
    import fitz

    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 800, 1000), False)
    pix.clear_with(255)
    png_bytes = pix.tobytes("png")
    xml_bytes = SAMPLE_XML_PATH.read_bytes()

    web_app_mod = sys.modules["app"]
    with monkeypatch.context() as mp:
        mp.setenv("VNEXTRACT_SERVERLESS", "1")
        mp.setattr(web_app_mod, "LOCAL_AI_AVAILABLE", False)
        mp.setattr(web_app_mod, "cv2", None)
        client = app.test_client()
        r_png = client.post(
            "/api/v1/guest/scan",
            data={"file": (io.BytesIO(png_bytes), "receipt.png")},
            content_type="multipart/form-data",
            environ_overrides={"REMOTE_ADDR": "192.0.2.141"},
        )
        assert r_png.status_code == 503
        body = r_png.get_json()
        assert body["success"] is False
        assert body["error"]["code"] == "LOCAL_AI_UNAVAILABLE"
        assert body.get("request_id")

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM guest_scans")
            assert cur.fetchone()["cnt"] == 0
            cur.execute("SELECT COALESCE(SUM(image_scans_used), 0) AS s FROM guest_sessions")
            assert cur.fetchone()["s"] == 0
            cur.execute("SELECT COALESCE(SUM(image_scans_used), 0) AS s FROM guest_ip_quotas")
            assert cur.fetchone()["s"] == 0

        # XML fast-lane remains fully operational in the same lightweight serverless runtime
        r_xml = client.post(
            "/api/v1/guest/scan",
            data={"file": (io.BytesIO(xml_bytes), "fast.xml")},
            content_type="multipart/form-data",
            environ_overrides={"REMOTE_ADDR": "192.0.2.141"},
        )
        assert r_xml.status_code == 201
        assert r_xml.get_json()["data"]["lane"] == "fast_lane"


def test_guest_image_scan_remote_worker_dispatch_callback_and_refund(monkeypatch):
    """Serverless image upload proxies to HF ZeroGPU Worker via signed callback with idempotency & refund on failure."""
    import json
    import sys
    import fitz
    from src.jobs import remote_worker as rw
    from src.services import guest_scan_service as gss
    from src.services.storage import StorageService

    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 800, 1000), False)
    pix.clear_with(255)
    png_bytes = pix.tobytes("png")

    worker_secret = "test-guest-worker-secret-2026"
    saved_objs = {}
    deleted_objs = []
    dispatched_jobs = []

    def fake_upload_object(bucket, obj_path, data, content_type=""):
        uri = f"supabase://{bucket}/{obj_path}"
        saved_objs[uri] = data
        return uri

    def fake_signed_url(uri, *, expires_in=120):
        return f"https://storage.example.test/signed?uri={uri}&exp={expires_in}"

    def fake_delete_object(uri):
        deleted_objs.append(uri)
        saved_objs.pop(uri, None)
        return True

    def fake_dispatch(**kwargs):
        dispatched_jobs.append(kwargs)
        return {"accepted": True, "job_id": kwargs["job_id"]}

    web_app_mod = sys.modules["app"]
    monkeypatch.setenv("VNEXTRACT_SERVERLESS", "1")
    monkeypatch.setenv("AI_WORKER_URL", "https://worker.example.test")
    monkeypatch.setenv("AI_WORKER_SECRET", worker_secret)
    monkeypatch.setenv("APP_PUBLIC_URL", "https://app.example.test")
    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "srv-role-test")
    monkeypatch.setattr(web_app_mod, "LOCAL_AI_AVAILABLE", False)
    monkeypatch.setattr(web_app_mod, "cv2", None)
    monkeypatch.setattr(gss, "is_supabase_storage", lambda: True)
    monkeypatch.setattr(StorageService, "upload_object", staticmethod(fake_upload_object))
    monkeypatch.setattr(StorageService, "create_signed_download_url", classmethod(lambda cls, uri, *, expires_in=120: fake_signed_url(uri, expires_in=expires_in)))
    monkeypatch.setattr(StorageService, "delete_object", staticmethod(fake_delete_object))
    monkeypatch.setattr(rw, "dispatch_extraction_job", fake_dispatch)

    client = app.test_client()
    ip_env = {"REMOTE_ADDR": "192.0.2.155"}

    # 1. Dispatch image scan -> 202 extracting
    r_up = client.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(png_bytes), "receipt_remote.png")},
        content_type="multipart/form-data",
        environ_overrides=ip_env,
    )
    assert r_up.status_code == 202
    up_data = r_up.get_json()["data"]
    assert up_data["status"] == "extracting"
    assert up_data["lane"] == "image"
    scan_id = up_data["scan_id"]
    assert len(dispatched_jobs) == 1
    assert dispatched_jobs[0]["workspace_id"].startswith("guest:gst_")
    assert dispatched_jobs[0]["callback_url"] == f"https://app.example.test/api/v1/guest/scans/{scan_id}/callback"
    guest_ws_id = dispatched_jobs[0]["workspace_id"]

    # 2. Polling GET returns 200 extracting
    r_poll_1 = client.get(f"/api/v1/guest/scans/{scan_id}", environ_overrides=ip_env)
    assert r_poll_1.status_code == 200
    assert r_poll_1.get_json()["data"]["status"] == "extracting"

    # 3. Invalid HMAC callback is rejected with 401
    bad_cb = json.dumps({"job_id": scan_id, "workspace_id": guest_ws_id, "document_id": scan_id, "status": "done"}).encode("utf-8")
    r_bad = client.post(
        f"/api/v1/guest/scans/{scan_id}/callback",
        data=bad_cb,
        content_type="application/json",
        headers={rw.HMAC_TIMESTAMP_HEADER: "1000", rw.HMAC_SIGNATURE_HEADER: "sha256=deadbeef"},
    )
    assert r_bad.status_code == 401

    # 4. Valid HMAC callback marks scan done with extracted fields & line items
    ok_payload = {
        "job_id": scan_id,
        "workspace_id": guest_ws_id,
        "document_id": scan_id,
        "status": "done",
        "doc_type": "invoice_image",
        "page_count": 1,
        "extraction": {"seller_name": "Cong ty Remote OCR", "invoice_number": "000999", "total_amount": 3300000},
        "line_items": [{"description": "Van phong pham", "total_amount": 3000000}],
    }
    ok_bytes = json.dumps(ok_payload).encode("utf-8")
    r_ok = client.post(
        f"/api/v1/guest/scans/{scan_id}/callback",
        data=ok_bytes,
        content_type="application/json",
        headers=rw.sign_payload(ok_bytes, worker_secret),
    )
    assert r_ok.status_code == 200
    assert r_ok.get_json()["data"]["status"] == "done"

    # 5. Duplicate callback is idempotent 200
    r_dup = client.post(
        f"/api/v1/guest/scans/{scan_id}/callback",
        data=ok_bytes,
        content_type="application/json",
        headers=rw.sign_payload(ok_bytes, worker_secret),
    )
    assert r_dup.status_code == 200
    assert r_dup.get_json()["data"]["idempotent"] is True

    r_poll_2 = client.get(f"/api/v1/guest/scans/{scan_id}", environ_overrides=ip_env)
    assert r_poll_2.status_code == 200
    assert r_poll_2.get_json()["data"]["status"] == "done"
    assert r_poll_2.get_json()["data"]["extraction"]["seller_name"] == "Cong ty Remote OCR"
    assert len(r_poll_2.get_json()["data"]["line_items"]) == 1

    # 6. Worker failure callback transitions to failed, deletes object, and refunds quota
    r_up2 = client.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(png_bytes), "receipt_fail.png")},
        content_type="multipart/form-data",
        environ_overrides=ip_env,
    )
    assert r_up2.status_code == 202
    scan_id_2 = r_up2.get_json()["data"]["scan_id"]
    fail_payload = {
        "job_id": scan_id_2,
        "workspace_id": guest_ws_id,
        "document_id": scan_id_2,
        "status": "failed",
        "error_message": "OCR timeout",
    }
    fail_bytes = json.dumps(fail_payload).encode("utf-8")
    r_fail_cb = client.post(
        f"/api/v1/guest/scans/{scan_id_2}/callback",
        data=fail_bytes,
        content_type="application/json",
        headers=rw.sign_payload(fail_bytes, worker_secret),
    )
    assert r_fail_cb.status_code == 200
    assert r_fail_cb.get_json()["data"]["status"] == "failed"
    r_poll_fail = client.get(f"/api/v1/guest/scans/{scan_id_2}", environ_overrides=ip_env)
    assert r_poll_fail.status_code == 200
    assert r_poll_fail.get_json()["data"]["status"] == "failed"
    assert "OCR timeout" in r_poll_fail.get_json()["data"]["error_message"]
    assert any(scan_id_2 in u for u in deleted_objs)
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT image_scans_used FROM guest_sessions WHERE id = ?", (guest_ws_id.split("guest:", 1)[1],))
        assert cur.fetchone()["image_scans_used"] == 1

    # 7. Dispatch failure cleans up storage, refunds quota, and returns 503 REMOTE_WORKER_DISPATCH_FAILED
    def boom_dispatch(**kwargs):
        raise rw.RemoteWorkerError("Worker unreachable")

    monkeypatch.setattr(rw, "dispatch_extraction_job", boom_dispatch)
    r_up3 = client.post(
        "/api/v1/guest/scan",
        data={"file": (io.BytesIO(png_bytes), "receipt_disp_err.png")},
        content_type="multipart/form-data",
        environ_overrides=ip_env,
    )
    assert r_up3.status_code == 503
    assert r_up3.get_json()["error"]["code"] == "REMOTE_WORKER_DISPATCH_FAILED"
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT image_scans_used FROM guest_sessions WHERE id = ?", (guest_ws_id.split("guest:", 1)[1],))
        assert cur.fetchone()["image_scans_used"] == 1
