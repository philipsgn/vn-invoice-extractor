# -*- coding: utf-8 -*-
"""
Phase 3 UI & User-Flow Regression Tests:
- Public Quick-Scan landing (/, /quick-scan) with no auth redirect
- Authenticated / redirect to Explorer & /quick-scan workspace selector
- Public Invite Landing (/invites/<token>) with zero workspace metadata leak before auth
- /login quick-scan link & pending guest banner
- Explorer .zip batch picker & uploadZipArchive routing
- RAG Copilot mobile responsive layout rules
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

_COLLECT_TMP_DIR = tempfile.mkdtemp(prefix="vnextract_p3_collect_")
atexit.register(lambda: shutil.rmtree(_COLLECT_TMP_DIR, ignore_errors=True))
for _k in ("DATABASE_URL", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"):
    os.environ.pop(_k, None)
os.environ["VN_INVOICE_DB_PATH"] = str(Path(_COLLECT_TMP_DIR) / "collect.db")
os.environ["GUEST_SIGNING_SECRET"] = "phase3-test-secret-key"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app  # noqa: E402
import src.database as db_mod  # noqa: E402
from src.database import get_db_cursor  # noqa: E402
from src.services.guest_scan_service import GUEST_COOKIE_NAME, GuestScanService  # noqa: E402
from src.services.invite_service import InviteService  # noqa: E402
import src.services.storage as storage_mod  # noqa: E402
from src.services.workspace_service import WorkspaceService  # noqa: E402

SAMPLE_XML_PATH = PROJECT_ROOT / "data/samples/golden_test_set/01_hd_gtgt_hop_le_duoi_5tr.xml"


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    orig_db = db_mod.DB_PATH
    orig_storage = storage_mod.BASE_STORAGE_DIR
    db_path = tmp_path / "phase3.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_mod.reset_connection()
    db_mod.DB_PATH = db_path
    storage_mod.BASE_STORAGE_DIR = storage_dir
    monkeypatch.setenv("VN_INVOICE_DB_PATH", str(db_path))
    monkeypatch.setenv("GUEST_SIGNING_SECRET", "phase3-test-secret-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    db_mod.run_migrations()
    yield tmp_path
    db_mod.reset_connection()
    db_mod.DB_PATH = orig_db
    storage_mod.BASE_STORAGE_DIR = orig_storage


def _seed_user_and_ws():
    uid = f"usr_p3_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, 'chief')",
            (uid, f"{uid}@test.vn", "Chief Phase3"),
        )
    ws = WorkspaceService.create_workspace("Cong Ty Bi Mat Phase 3", uid)
    return uid, ws["id"], ws["name"]


def test_public_quick_scan_landing_and_authenticated_redirect(monkeypatch):
    monkeypatch.setattr(app, "testing", False)
    client = app.test_client()

    # Unauthenticated / and /quick-scan return 200 Quick-Scan UI (no redirect to /login)
    for path in ("/", "/quick-scan"):
        r = client.get(path)
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert 'id="qs-dropzone"' in html
        assert 'id="qs-camera-input"' in html
        assert 'capture="environment"' in html
        assert "/static/js/quick_scan.js" in html
        assert "no-store" in (r.headers.get("Cache-Control") or "")

    # Authenticated / redirects to workspace explorer; /quick-scan renders workspace selector
    uid, ws_id, ws_name = _seed_user_and_ws()
    monkeypatch.setattr(app, "testing", True)
    r_home = client.get("/", headers={"X-User-ID": uid})
    assert r_home.status_code in (301, 302)
    assert f"/workspaces/{ws_id}/explorer" in (r_home.headers.get("Location") or "")

    r_qs_auth = client.get("/quick-scan?claim=1", headers={"X-User-ID": uid})
    assert r_qs_auth.status_code == 200
    html_auth = r_qs_auth.get_data(as_text=True)
    assert 'id="qs-claim-ws"' in html_auth
    assert ws_id in html_auth
    assert ws_name in html_auth


def test_invite_landing_no_metadata_leak_and_auth_accept_cta(monkeypatch):
    uid, ws_id, ws_name = _seed_user_and_ws()
    inv = InviteService.create_invite_link(ws_id, uid, role="accountant", max_uses=5, expires_hours=24)
    raw_token = inv["raw_token"]

    # Unauthenticated visitor gets 200 landing page with login CTA & ZERO workspace metadata leak
    monkeypatch.setattr(app, "testing", False)
    client = app.test_client()
    r_pub = client.get(f"/invites/{raw_token}")
    assert r_pub.status_code == 200
    pub_html = r_pub.get_data(as_text=True)
    assert ws_name not in pub_html
    assert ws_id not in pub_html
    assert "/login?next=" in pub_html
    assert f"/invites/{raw_token}" in pub_html.replace("%2F", "/")

    # Malformed token shape shows safe error state
    r_bad = client.get("/invites/bad")
    assert r_bad.status_code == 200
    assert "không hợp lệ" in r_bad.get_data(as_text=True)

    # Authenticated visitor gets accept button calling /api/v1/invites/<token>/accept
    monkeypatch.setattr(app, "testing", True)
    r_auth = client.get(f"/invites/{raw_token}", headers={"X-User-ID": uid})
    assert r_auth.status_code == 200
    auth_html = r_auth.get_data(as_text=True)
    assert 'id="inv-accept-btn"' in auth_html
    assert "/api/v1/invites/" in auth_html


def test_login_quick_scan_link_and_pending_guest_banner(monkeypatch):
    sid, tok, _ = GuestScanService.get_or_create_session(None, "192.0.2.201", "phase3-test-secret-key")
    GuestScanService.quick_scan_bytes(sid, "192.0.2.201", "phase3-test-secret-key", "p3.xml", SAMPLE_XML_PATH.read_bytes())

    monkeypatch.setattr(app, "testing", False)
    client = app.test_client()
    r_clean = client.get("/login")
    assert r_clean.status_code == 200
    clean_html = r_clean.get_data(as_text=True)
    assert 'href="/quick-scan"' in clean_html
    assert 'id="guestPendingBanner"' not in clean_html

    client.set_cookie("localhost", GUEST_COOKIE_NAME, tok)
    r_pending = client.get("/login")
    assert r_pending.status_code == 200
    pending_html = r_pending.get_data(as_text=True)
    assert 'id="guestPendingBanner"' in pending_html
    assert "/quick-scan?claim=1" in pending_html


def test_explorer_zip_picker_invite_ui_and_rag_mobile(monkeypatch):
    uid, ws_id, _ = _seed_user_and_ws()
    monkeypatch.setattr(app, "testing", True)
    client = app.test_client()

    r_exp = client.get(f"/workspaces/{ws_id}/explorer", headers={"X-User-ID": uid})
    assert r_exp.status_code == 200
    exp_html = r_exp.get_data(as_text=True)
    assert ".zip" in exp_html
    assert 'id="file-input-zip"' in exp_html
    assert 'id="btn-upload-zip"' in exp_html
    assert "uploadZipArchive" in exp_html
    assert 'id="invite-links-section"' in exp_html
    assert "overflow-x:auto" in exp_html

    r_rag = client.get(f"/workspaces/{ws_id}/rag", headers={"X-User-ID": uid})
    assert r_rag.status_code == 200
    rag_html = r_rag.get_data(as_text=True)
    assert "rag-chat-input-bar" in rag_html
    assert "@media (max-width: 640px)" in rag_html
    assert "minmax(0, 1fr)" in rag_html


def test_p1_02_safe_next_url_and_p3_01_single_segment_invite(monkeypatch):
    from inference.web_app.blueprints.auth import _safe_next_url

    # Unit checks for _safe_next_url
    assert _safe_next_url("/workspaces") == "/workspaces"
    assert _safe_next_url("/invites/abcdefghijkl") == "/invites/abcdefghijkl"
    assert _safe_next_url("/quick-scan?claim=1") == "/quick-scan?claim=1"
    for bad in ("//evil.com", "https://evil.com", "http://evil.com/x", "/\\evil.com", "/ok\r\nLocation: evil", "", None):
        assert _safe_next_url(bad) == "/workspaces", f"Failed to reject {bad!r}"

    # HTTP /login sanitizes NEXT_URL in rendered JS
    monkeypatch.setattr(app, "testing", False)
    client = app.test_client()
    for bad_next in ("//evil.com", "https://evil.com"):
        r = client.get(f"/login?next={bad_next}")
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert "evil.com" not in html

    # P3-01 / P3-R2-01: nested /invites/a/b and empty /invites/ are NOT public (redirect to /login)
    for blocked_path in ("/invites/a/b", "/invites/"):
        r_blocked = client.get(blocked_path)
        assert r_blocked.status_code in (301, 302), f"Expected redirect for {blocked_path}, got {r_blocked.status_code}"
        assert "/login?next=" in (r_blocked.headers.get("Location") or "")

    # P2-R2-04: authenticated user hitting /login or /login?next=/invites/... redirects cleanly (never 500)
    from inference.web_app.blueprints.auth import COOKIE_NAME
    from src.services.auth_service import AuthService
    uid, ws_id, _ = _seed_user_and_ws()
    session_token = AuthService.create_session(uid)["token"]
    client.set_cookie("localhost", COOKIE_NAME, session_token)
    r_authed_login = client.get("/login")
    assert r_authed_login.status_code == 302
    assert r_authed_login.headers.get("Location", "").endswith("/workspaces")
    r_authed_next = client.get("/login?next=/invites/abcdefghijkl")
    assert r_authed_next.status_code == 302
    assert r_authed_next.headers.get("Location", "").endswith("/invites/abcdefghijkl")
    r_authed_evil = client.get("/login?next=//evil.com")
    assert r_authed_evil.status_code == 302
    assert "evil.com" not in r_authed_evil.headers.get("Location", "")
    client.delete_cookie("localhost", COOKIE_NAME)

    # P1-01 + P2-01: Real invite create/list/revoke API shape contains invite_id and status
    monkeypatch.setattr(app, "testing", True)
    r_create = client.post(
        f"/api/v1/workspaces/{ws_id}/invite-links",
        headers={"X-User-ID": uid},
        json={"role": "viewer", "max_uses": 3, "expires_hours": 12},
    )
    assert r_create.status_code == 201
    invite_id = r_create.get_json()["data"]["invite_id"]

    r_list = client.get(f"/api/v1/workspaces/{ws_id}/invite-links", headers={"X-User-ID": uid})
    assert r_list.status_code == 200
    items = r_list.get_json()["data"]["items"]
    assert items[0]["invite_id"] == invite_id
    assert items[0]["status"] == "active"

    r_rev = client.delete(f"/api/v1/workspaces/{ws_id}/invite-links/{invite_id}", headers={"X-User-ID": uid})
    assert r_rev.status_code == 200
    r_list2 = client.get(f"/api/v1/workspaces/{ws_id}/invite-links", headers={"X-User-ID": uid})
    assert r_list2.get_json()["data"]["items"][0]["status"] == "revoked"

    # Base & Explorer templates enforce safe listeners, auditor role, mobile-open toggle
    r_exp = client.get(f"/workspaces/{ws_id}/explorer", headers={"X-User-ID": uid})
    exp_html = r_exp.get_data(as_text=True)
    assert "it.invite_id" in exp_html
    assert "_inviteStatusLabel" in exp_html
    assert "reportValidity" in exp_html
    assert "revokeWorkspaceInviteLink('" not in exp_html
    assert "removeMember('" not in exp_html
    assert "selectFolder('" not in exp_html
    assert "['auditor', 'Kiểm toán viên'" in exp_html
    assert "mobile-open" in exp_html

    # Standalone explorer.js drops undefined drag handlers and polls all distinct job IDs
    exp_js = (PROJECT_ROOT / "inference/web_app/static/js/explorer.js").read_text(encoding="utf-8")
    assert "handleFolderDragOver" not in exp_js
    assert "handleFolderDrop" not in exp_js
    assert "new Set(combinedDocs" in exp_js
    assert "Promise.allSettled(jobIds" in exp_js
    assert "monitor_error" in exp_js

    # design_system.css defines mobile-open rule
    ds_css = (PROJECT_ROOT / "inference/web_app/static/css/design_system.css").read_text(encoding="utf-8")
    assert ".app-sidebar.mobile-open" in ds_css


def test_landing_and_quick_scan_copy_tooltip_and_live_camera(monkeypatch):
    # Hình 2 & Hình 4: docs/index.html removes '#demo' credentials section and renames GitHub link to 'Mã nguồn ↗'
    landing_html = (PROJECT_ROOT / "docs/index.html").read_text(encoding="utf-8")
    assert "04 / DÙNG THỬ" not in landing_html
    assert ">Dùng thử<" not in landing_html
    assert ">Trải nghiệm<" not in landing_html
    assert 'id="demo"' not in landing_html
    assert "admin@vnextract.vn" not in landing_html
    assert "chief@vnextract.vn" not in landing_html
    assert "accountant@vnextract.vn" not in landing_html
    assert ">Giới thiệu dự án<" not in landing_html
    assert ">Mã nguồn ↗<" in landing_html

    # Hình 3: exact green 'V' SVG favicon synced across web app templates
    favicon_snippet = "viewBox='0 0 32 32'%3E%3Crect width='32' height='32' fill='%23087f70'/%3E"
    for tpl_rel in (
        "inference/web_app/templates/quick_scan.html",
        "inference/web_app/templates/base.html",
        "inference/web_app/templates/auth/login.html",
        "inference/web_app/templates/auth/invite_accept.html",
    ):
        tpl_html = (PROJECT_ROOT / tpl_rel).read_text(encoding="utf-8")
        assert 'rel="icon"' in tpl_html and favicon_snippet in tpl_html, f"Missing V favicon in {tpl_rel}"

    # Hình 2, 3, 4, 5: /quick-scan polish
    monkeypatch.setattr(app, "testing", False)
    client = app.test_client()
    r = client.get("/quick-scan")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert 'rel="icon"' in html and favicon_snippet in html
    r_login = client.get("/login")
    assert r_login.status_code == 200
    assert favicon_snippet in r_login.get_data(as_text=True)

    # Hình 3: Clean heading + info tooltip (no pill, no "không cần đăng nhập")
    assert "Quét nhanh miễn phí" not in html
    assert "không cần đăng nhập" not in html.lower()
    assert "Thử quét hóa đơn ngay" in html
    assert 'id="qs-info-btn"' in html
    assert 'id="qs-info-tooltip"' in html
    assert "tự xóa sau 24 giờ cho tới khi bạn chọn lưu vào Workspace" in html

    # Hình 2: Quota caption clarifies remaining 24h allowance
    assert "Hạn mức còn lại trong 24 giờ" in html
    assert 'id="qs-quota-fast"' in html
    assert 'id="qs-quota-image"' in html

    # Hình 4: Clearly notes single-file Quick-Scan vs .ZIP batch in Workspace
    assert ".ZIP hàng loạt trong Workspace" in html

    # Hình 5: Live camera modal button + preserved capture fallback input
    assert 'id="qs-camera-btn"' in html
    assert "Chụp ảnh trực tiếp" in html
    assert 'id="qs-camera-modal"' in html
    assert 'id="qs-camera-video"' in html
    assert 'id="qs-camera-snap"' in html
    assert 'id="qs-camera-input"' in html
    assert 'capture="environment"' in html

    # quick_scan.js stops camera tracks cleanly and handles fallback
    qs_js = (PROJECT_ROOT / "inference/web_app/static/js/quick_scan.js").read_text(encoding="utf-8")
    assert "getUserMedia" in qs_js
    assert "track.stop()" in qs_js
    assert "pagehide" in qs_js
    assert "setInfoOpen" in qs_js


def test_minimal_invoice_flow_scan_alias_login_and_inspector_failed_state(monkeypatch):
    # /scan public alias redirects to / (never /login)
    monkeypatch.setattr(app, "testing", False)
    client = app.test_client()
    r_scan = client.get("/scan", follow_redirects=False)
    assert r_scan.status_code in (301, 302)
    assert r_scan.headers.get("Location") in ("/", "http://localhost/")

    # /login removes Personal/Business segmented toggle and keeps clean single-card login
    r_login = client.get("/login")
    assert r_login.status_code == 200
    login_html = r_login.get_data(as_text=True)
    assert "modePersonalBtn" not in login_html
    assert "modeBusinessBtn" not in login_html
    assert 'href="/"' in login_html
    assert 'href="/quick-scan"' in login_html

    # Inspector renders failed-extraction banner, retry button, and NEEDS_EXTRACTION guard
    uid, ws_id, _ = _seed_user_and_ws()
    doc_id = f"doc_failed_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status)
            VALUES (?, ?, ?, ?, 1024, 'image/jpeg', ?, 'invoice_image', 'failed')
            """,
            (doc_id, ws_id, "failed_invoice.jpg", f"/tmp/{doc_id}.jpg", uuid.uuid4().hex),
        )
    monkeypatch.setattr(app, "testing", True)
    r_insp = client.get(f"/workspaces/{ws_id}/documents/{doc_id}/inspector", headers={"X-User-ID": uid})
    assert r_insp.status_code == 200
    insp_html = r_insp.get_data(as_text=True)
    assert 'id="extraction-failed-banner"' in insp_html
    assert 'id="btn-retry-extraction"' in insp_html
    assert "NEEDS_EXTRACTION" in insp_html
    assert "Trích xuất thất bại" in insp_html

    # Floating Messenger Tax Copilot replaces left-sidebar nav item across workspace tabs
    assert 'id="copilot-fab"' in insp_html
    assert 'id="copilot-drawer"' in insp_html
    assert 'copilot_widget.js' in insp_html
    for tab_path in (
        f"/workspaces/{ws_id}/explorer",
        f"/workspaces/{ws_id}/reconcile",
        f"/workspaces/{ws_id}/exports",
        f"/workspaces/{ws_id}/dashboard",
    ):
        r_tab = client.get(tab_path, headers={"X-User-ID": uid})
        assert r_tab.status_code == 200
        tab_html = r_tab.get_data(as_text=True)
        assert 'id="copilot-fab"' in tab_html, f"Missing copilot FAB on {tab_path}"
        assert 'id="copilot-drawer"' in tab_html, f"Missing copilot drawer on {tab_path}"
        assert f'/workspaces/{ws_id}/rag" class="sidebar-nav-item' not in tab_html
    r_rag = client.get(f"/workspaces/{ws_id}/rag", headers={"X-User-ID": uid})
    assert r_rag.status_code == 200
    assert 'id="copilot-fab"' not in r_rag.get_data(as_text=True)

    # Server-side P0 guard: approving a failed doc without extraction MUST return 409
    r_approve = client.post(
        f"/api/v1/workspaces/{ws_id}/documents/{doc_id}/review",
        headers={"X-User-ID": uid},
        json={"action": "approve", "comment": "should be blocked"},
    )
    assert r_approve.status_code == 409
    assert r_approve.get_json()["success"] is False

    # Rejecting a failed doc remains allowed (200)
    r_reject = client.post(
        f"/api/v1/workspaces/{ws_id}/documents/{doc_id}/review",
        headers={"X-User-ID": uid},
        json={"action": "reject", "comment": "unreadable image"},
    )
    assert r_reject.status_code == 200
    assert r_reject.get_json()["success"] is True


def test_copilot_aggregate_routing_and_vi_labels_polish():
    from src.rag.router import IntentRouter

    routed = IntentRouter.route_query(
        "Tổng số hóa đơn và tổng giá trị trong workspace hiện tại là bao nhiêu?"
    )
    assert routed["primary_intent"] == "ANALYTICS_SQL"
    assert routed["sub_type"] == "TOTAL_EXPENSE"

    insp_js = (PROJECT_ROOT / "inference/web_app/static/js/inspector.js").read_text(encoding="utf-8")
    for token in (
        "Kiem_Tra_Thue_Suat_GTGT",
        "Thanh_Toan_Khong_Dung_Tien_Mat_RulePack_2026",
        "Kiem_Tra_Duy_Nhat",
        "Kiem_Tra_Chi_Trung_Thanh_Toan",
        "REVIEW_APPROVE",
    ):
        assert token in insp_js

    dash_html = (PROJECT_ROOT / "inference/web_app/templates/dashboard_workspace.html").read_text(encoding="utf-8")
    assert "warn: 'Cảnh báo'" in dash_html

    qs_html = (PROJECT_ROOT / "inference/web_app/templates/quick_scan.html").read_text(encoding="utf-8")
    assert ".qs-nav a:not(.qs-btn)" in qs_html


def test_accountant_minimal_ui_collapses_governance_and_simplifies_roles():
    dash_html = (PROJECT_ROOT / "inference/web_app/templates/dashboard_workspace.html").read_text(encoding="utf-8")
    assert 'id="p2-governance-details"' in dash_html
    assert 'id="p2-governance-grid"' in dash_html
    assert "Tùy chọn nâng cao: Chốt kỳ" in dash_html
    assert "Yêu cầu Chief" not in dash_html
    assert "Chief+" not in dash_html
    assert "(Kế toán trưởng)" not in dash_html

    insp_html = (PROJECT_ROOT / "inference/web_app/templates/workspaces/inspector.html").read_text(encoding="utf-8")
    assert "(Kế toán trưởng)" not in insp_html
    assert "Chief+" not in insp_html

    base_html = (PROJECT_ROOT / "inference/web_app/templates/base.html").read_text(encoding="utf-8")
    assert 'id="invite-link-role"' in base_html
    assert '<option value="chief" selected>Kế toán</option>' in base_html
    assert '<option value="viewer">Chỉ xem</option>' in base_html


def test_phase_c_ui_preview_and_sidebar_regressions(monkeypatch):
    uid, ws_id, _ = _seed_user_and_ws()
    monkeypatch.setattr(app, "testing", True)
    client = app.test_client()

    workspaces_html = client.get("/workspaces", headers={"X-User-ID": uid}).get_data(as_text=True)
    assert workspaces_html.count('id="ws-account-mode"') == 1

    root = PROJECT_ROOT
    css = (root / "inference/web_app/static/css/design_system.css").read_text(encoding="utf-8")
    fab_z = int(__import__("re").search(r"\.copilot-fab\s*\{[^}]*z-index:\s*(\d+)", css, __import__("re").S).group(1))
    modal_z = int(__import__("re").search(r"\.modal-overlay\s*\{[^}]*z-index:\s*(\d+)", css, __import__("re").S).group(1))
    assert modal_z > fab_z

    inspector_js = (root / "inference/web_app/static/js/inspector.js").read_text(encoding="utf-8")
    preview_fn = inspector_js[inspector_js.index("async function loadDocumentPreview"):inspector_js.index("async function loadDocumentPreview") + 900]
    assert "if (isCurrentDocXml())" in preview_fn
    assert preview_fn.index("showXmlPreviewPlaceholder(img, 0)") < preview_fn.index("fetch(url)")

    from inference.web_app.blueprints import documents as documents_blueprint
    monkeypatch.setattr(documents_blueprint.DocumentService, "get_document", lambda workspace_id, document_id: {
        "id": document_id, "workspace_id": workspace_id, "filename": "invoice.xml",
        "file_path": f"supabase://vnextract-docs/{workspace_id}/invoice.xml", "mime_type": "text/xml",
    })
    monkeypatch.setattr(storage_mod.StorageService, "create_signed_download_url", lambda *args, **kwargs: "https://storage.test/signed")
    preview = client.get(f"/api/v1/workspaces/{ws_id}/documents/doc_xml/preview?page=0", headers={"X-User-ID": uid})
    assert preview.status_code == 415
    assert preview.is_json and preview.get_json()["error"]["code"] == "PREVIEW_NOT_SUPPORTED"
    download = client.get(f"/api/v1/workspaces/{ws_id}/documents/doc_xml/file", headers={"X-User-ID": uid})
    assert download.status_code == 302
    assert download.headers["Location"] == "https://storage.test/signed"

    documents_source = (root / "inference/web_app/blueprints/documents.py").read_text(encoding="utf-8")
    assert '"code": "PREVIEW_NOT_SUPPORTED"' in documents_source and "}), 415" in documents_source
    dashboard = (root / "inference/web_app/templates/dashboard_workspace.html").read_text(encoding="utf-8")
    assert dashboard.count('<table class="data-table"') == 2
    assert dashboard.count('<div class="table-wrap"') >= 2
    splitter = (root / "inference/web_app/static/js/splitter.js").read_text(encoding="utf-8")
    assert "!document.getElementById('app-sidebar')" in splitter
    assert "base.html owns Ctrl+B" in splitter
