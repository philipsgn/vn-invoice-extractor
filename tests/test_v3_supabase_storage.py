# -*- coding: utf-8 -*-
"""Stage 2 offline unit & API tests for Supabase Storage + Direct Signed Upload."""
import hashlib
import io
import json
import sys
import urllib.parse
import uuid
from pathlib import Path

import fitz
import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

import app as web_app
import src.services.storage as storage_mod
from src.database import get_db_cursor
from src.services.document_service import DocumentService
from src.services.export_service import ExportService
from src.services.storage import MAX_FILE_SIZE_BYTES, StorageError, StorageService
from src.verification.workslop_service import compute_document_page_count


class _MockHTTPResponse:
    def __init__(self, status: int, body: bytes, headers=None):
        self.status = status
        self._stream = io.BytesIO(body)
        self.headers = headers or {}

    def read(self, amt=-1):
        return self._stream.read(amt)

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _install_fake_supabase(monkeypatch, bucket="vnextract-docs"):
    monkeypatch.setenv("SUPABASE_URL", "https://demo-proj.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "sb_secret_test_key_never_leak")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", bucket)

    store = {}
    calls = []
    signed_tokens = {}

    def _make_http_error(url, code, msg_dict):
        raw = json.dumps(msg_dict).encode("utf-8")
        return urllib.error.HTTPError(url, code, "Error", {}, io.BytesIO(raw))

    def _fake_urlopen(req, timeout=30):
        method = req.get_method().upper()
        url = req.full_url
        parsed = urllib.parse.urlparse(url)
        path = urllib.parse.unquote(parsed.path)
        calls.append((method, url))

        # 1. Presign upload: POST /storage/v1/object/upload/sign/<bucket>/<object_path>
        if method == "POST" and path.startswith("/storage/v1/object/upload/sign/"):
            rest = path[len("/storage/v1/object/upload/sign/"):]
            bkt, obj_path = rest.split("/", 1)
            tok = f"tok_{uuid.uuid4().hex[:8]}"
            signed_tokens[tok] = (bkt, obj_path)
            payload = {
                "url": f"/object/upload/sign/{urllib.parse.quote(bkt)}/{urllib.parse.quote(obj_path, safe='/')}?token={tok}",
                "token": tok,
            }
            return _MockHTTPResponse(200, json.dumps(payload).encode("utf-8"))

        # 2. Presign download: POST /storage/v1/object/sign/<bucket>/<object_path>
        if method == "POST" and path.startswith("/storage/v1/object/sign/"):
            rest = path[len("/storage/v1/object/sign/"):]
            bkt, obj_path = rest.split("/", 1)
            tok = f"dl_{uuid.uuid4().hex[:8]}"
            payload = {
                "signedURL": f"/object/sign/{urllib.parse.quote(bkt)}/{urllib.parse.quote(obj_path, safe='/')}?token={tok}"
            }
            return _MockHTTPResponse(200, json.dumps(payload).encode("utf-8"))

        # 3. Authenticated upload: POST /storage/v1/object/<bucket>/<object_path>
        if method == "POST" and path.startswith("/storage/v1/object/"):
            rest = path[len("/storage/v1/object/"):]
            bkt, obj_path = rest.split("/", 1)
            body = req.data or b""
            ctype = req.get_header("Content-type") or "application/octet-stream"
            store[(bkt, obj_path)] = (body, ctype)
            return _MockHTTPResponse(200, json.dumps({"Key": f"{bkt}/{obj_path}"}).encode("utf-8"))

        # 4. Authenticated download: GET /storage/v1/object/authenticated/<bucket>/<object_path>
        if method == "GET" and path.startswith("/storage/v1/object/authenticated/"):
            rest = path[len("/storage/v1/object/authenticated/"):]
            bkt, obj_path = rest.split("/", 1)
            if (bkt, obj_path) not in store:
                raise _make_http_error(url, 404, {"statusCode": "404", "error": "not_found"})
            body, ctype = store[(bkt, obj_path)]
            return _MockHTTPResponse(200, body, headers={"Content-Type": ctype, "Content-Length": str(len(body))})

        # 5. Delete object(s): DELETE /storage/v1/object/<bucket>
        if method == "DELETE" and path.startswith("/storage/v1/object/"):
            bkt = path[len("/storage/v1/object/"):].split("/", 1)[0]
            data = json.loads((req.data or b"{}").decode("utf-8"))
            for prefix in data.get("prefixes", []):
                store.pop((bkt, prefix), None)
            return _MockHTTPResponse(200, b"[]")

        raise _make_http_error(url, 400, {"error": f"Unhandled fake URL {method} {path}"})

    monkeypatch.setattr(storage_mod.urllib.request, "urlopen", _fake_urlopen)
    return store, calls


def _seed_ws_users():
    suffix = uuid.uuid4().hex[:6]
    ws_id = f"ws_s2_{suffix}"
    ws_other = f"ws_other_{suffix}"
    acct_id = f"usr_acct_{suffix}"
    chief_id = f"usr_chief_{suffix}"
    viewer_id = f"usr_view_{suffix}"
    outsider_id = f"usr_out_{suffix}"

    with get_db_cursor(commit=True) as cur:
        for uid, role in (
            (acct_id, "accountant"),
            (chief_id, "chief"),
            (viewer_id, "viewer"),
            (outsider_id, "admin"),
        ):
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
                (uid, f"{uid}@test.vn", uid, role),
            )
        cur.execute("INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'Stage2 WS', ?, ?)", (ws_id, ws_id, chief_id))
        cur.execute("INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'Other WS', ?, ?)", (ws_other, ws_other, outsider_id))

        for uid, target_ws, role in (
            (acct_id, ws_id, "accountant"),
            (chief_id, ws_id, "chief"),
            (viewer_id, ws_id, "viewer"),
            (outsider_id, ws_other, "admin"),
        ):
            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                (f"mem_{uuid.uuid4().hex[:8]}", target_ws, uid, role),
            )
    return {
        "ws_id": ws_id,
        "ws_other": ws_other,
        "acct": acct_id,
        "chief": chief_id,
        "viewer": viewer_id,
        "outsider": outsider_id,
    }


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (24, 24), color=(13, 148, 136))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_two_page_pdf_bytes() -> bytes:
    doc = fitz.open()
    p1 = doc.new_page(width=400, height=400)
    p1.insert_text((40, 60), "Hoa don trang 1")
    p2 = doc.new_page(width=400, height=400)
    p2.insert_text((40, 60), "Hoa don trang 2")
    raw = doc.tobytes()
    doc.close()
    return raw


def test_supabase_storage_env_and_uri_helpers(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    assert StorageService.is_supabase_storage() is False

    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.co/")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "secret-key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "custom-bucket")
    assert StorageService.is_supabase_storage() is True
    assert storage_mod.get_supabase_bucket() == "custom-bucket"

    sha = "a" * 64
    obj_path = StorageService.build_object_path("ws_demo", sha, "PDF")
    assert obj_path == f"ws_demo/aa/{sha}.pdf"
    uri = StorageService.build_supabase_uri("custom-bucket", obj_path)
    assert uri == f"supabase://custom-bucket/{obj_path}"
    assert StorageService.is_remote_uri(uri) is True
    assert StorageService.parse_supabase_uri(uri) == ("custom-bucket", obj_path)

    with pytest.raises(StorageError):
        StorageService.build_object_path("../evil", sha, "pdf")
    with pytest.raises(StorageError):
        StorageService.parse_supabase_uri("supabase://bucket/../secret.pdf")
    with pytest.raises(StorageError):
        StorageService.validate_sha256_hex("not-a-sha256")
    with pytest.raises(StorageError):
        StorageService.get_absolute_path(uri)


def test_storage_service_save_read_and_overflow_cap(monkeypatch):
    store, _calls = _install_fake_supabase(monkeypatch)
    png_bytes = _make_png_bytes()

    uri, sha, ext, is_dup = StorageService.save_file("ws_alpha", "inv 01.png", png_bytes)
    assert uri == f"supabase://vnextract-docs/ws_alpha/{sha[:2]}/{sha}.png"
    assert ext == "png"
    assert is_dup is False
    assert ("vnextract-docs", f"ws_alpha/{sha[:2]}/{sha}.png") in store

    loaded = StorageService.read_bytes(uri)
    assert loaded == png_bytes

    with pytest.raises(StorageError, match="vượt quá giới hạn"):
        StorageService.read_bytes(uri, max_bytes=4)

    with pytest.raises(FileNotFoundError):
        StorageService.read_bytes(f"supabase://vnextract-docs/ws_alpha/00/{'0' * 64}.png")


def test_upload_config_and_three_step_direct_signed_upload(monkeypatch):
    ids = _seed_ws_users()
    client = web_app.app.test_client()
    acct_headers = {"X-User-Id": ids["acct"]}

    # Local mode (default when env not set)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    cfg_local = client.get(f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-config", headers=acct_headers)
    assert cfg_local.status_code == 200
    assert cfg_local.get_json()["data"]["mode"] == "multipart"

    disabled_url = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-url",
        json={"filename": "a.png", "size_bytes": 100, "sha256": "b" * 64},
        headers=acct_headers,
    )
    assert disabled_url.status_code == 400
    assert disabled_url.get_json()["error"]["code"] == "DIRECT_UPLOAD_NOT_ENABLED"

    # Enable Supabase Storage mock
    store, calls = _install_fake_supabase(monkeypatch)
    cfg_remote = client.get(f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-config", headers=acct_headers)
    assert cfg_remote.status_code == 200
    assert cfg_remote.get_json()["data"]["mode"] == "direct_signed"
    assert cfg_remote.get_json()["data"]["max_file_size_bytes"] == MAX_FILE_SIZE_BYTES

    png_bytes = _make_png_bytes()
    sha = hashlib.sha256(png_bytes).hexdigest()

    url_resp = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-url",
        json={"filename": "hoa_don_01.png", "size_bytes": len(png_bytes), "sha256": sha},
        headers=acct_headers,
    )
    assert url_resp.status_code == 200
    url_data = url_resp.get_json()["data"]
    assert url_data["mode"] == "direct_signed"
    assert url_data["already_uploaded"] is False
    assert url_data["storage_uri"].startswith(f"supabase://vnextract-docs/{ids['ws_id']}/")

    # Simulate browser PUT to Supabase signed URL
    store[(url_data["bucket"], url_data["object_path"])] = (png_bytes, "image/png")

    queued_jobs = []
    monkeypatch.setattr(
        "src.jobs.queue.PersistentJobQueue.submit_job",
        lambda self, ws_id, doc_id: queued_jobs.append((ws_id, doc_id)) or "job_mock_001",
    )

    comp_resp = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-complete",
        json={
            "filename": "hoa_don_01.png",
            "sha256": sha,
            "storage_uri": url_data["storage_uri"],
            "auto_extract": True,
            "category_hint": "auto",
        },
        headers=acct_headers,
    )
    assert comp_resp.status_code == 201
    comp_data = comp_resp.get_json()["data"]
    doc = comp_data["document"]
    assert doc["file_path"] == url_data["storage_uri"]
    assert doc["mime_type"] == "image/png"
    assert doc["file_hash"] == sha
    assert doc["job_id"] == "job_mock_001"
    assert queued_jobs == [(ids["ws_id"], doc["id"])]
    assert comp_data["is_duplicate"] is False

    # Re-requesting upload-url with identical SHA-256 returns dedup_hit
    dedup_resp = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-url",
        json={"filename": "ban_sao.png", "size_bytes": len(png_bytes), "sha256": sha},
        headers=acct_headers,
    )
    assert dedup_resp.status_code == 200
    dedup_data = dedup_resp.get_json()["data"]
    assert dedup_data["mode"] == "dedup_hit"
    assert dedup_data["already_uploaded"] is True
    assert any(m == "POST" and "/object/upload/sign/" in u for m, u in calls)


def test_direct_upload_security_validation_and_rbac(monkeypatch):
    ids = _seed_ws_users()
    store, calls = _install_fake_supabase(monkeypatch)
    client = web_app.app.test_client()
    acct_headers = {"X-User-Id": ids["acct"]}
    viewer_headers = {"X-User-Id": ids["viewer"]}
    outsider_headers = {"X-User-Id": ids["outsider"]}

    png_bytes = _make_png_bytes()
    sha = hashlib.sha256(png_bytes).hexdigest()

    # RBAC viewer forbidden on upload-url / upload-complete
    r_view = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-url",
        json={"filename": "a.png", "size_bytes": len(png_bytes), "sha256": sha},
        headers=viewer_headers,
    )
    assert r_view.status_code == 403

    # Cross-tenant outsider forbidden
    r_out = client.get(f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-config", headers=outsider_headers)
    assert r_out.status_code == 403

    # Forged cross-tenant storage_uri blocked cleanly
    r_forged = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-complete",
        json={
            "filename": "a.png",
            "sha256": sha,
            "storage_uri": f"supabase://vnextract-docs/{ids['ws_other']}/{sha[:2]}/{sha}.png",
        },
        headers=acct_headers,
    )
    assert r_forged.status_code == 400
    assert r_forged.get_json()["error"]["code"] == "INVALID_STORAGE_URI"

    # Missing remote object returns 404
    r_missing = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-complete",
        json={"filename": "missing.png", "sha256": sha},
        headers=acct_headers,
    )
    assert r_missing.status_code == 404
    assert r_missing.get_json()["error"]["code"] == "OBJECT_NOT_FOUND"

    # SHA-256 mismatch triggers purge DELETE + 400 HASH_MISMATCH
    bad_obj_path = StorageService.build_object_path(ids["ws_id"], sha, "png")
    store[("vnextract-docs", bad_obj_path)] = (b"corrupted-bytes", "image/png")
    r_mismatch = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-complete",
        json={"filename": "bad.png", "sha256": sha},
        headers=acct_headers,
    )
    assert r_mismatch.status_code == 400
    assert r_mismatch.get_json()["error"]["code"] == "HASH_MISMATCH"
    assert ("vnextract-docs", bad_obj_path) not in store
    assert any(m == "DELETE" for m, _ in calls)

    # Spoofed PDF bytes with matching hash rejected + purged
    spoof_bytes = b"NOT_REALLY_A_PDF_DOCUMENT"
    spoof_sha = hashlib.sha256(spoof_bytes).hexdigest()
    spoof_path = StorageService.build_object_path(ids["ws_id"], spoof_sha, "pdf")
    store[("vnextract-docs", spoof_path)] = (spoof_bytes, "application/pdf")
    r_spoof = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-complete",
        json={"filename": "fake.pdf", "sha256": spoof_sha, "auto_extract": False},
        headers=acct_headers,
    )
    assert r_spoof.status_code == 400
    assert r_spoof.get_json()["error"]["code"] == "UPLOAD_FAILED"
    assert ("vnextract-docs", spoof_path) not in store

    # Existing valid referenced CAS object MUST NOT be deleted if a failed re-verify occurs
    valid_path = StorageService.build_object_path(ids["ws_id"], sha, "png")
    valid_uri = StorageService.build_supabase_uri("vnextract-docs", valid_path)
    store[("vnextract-docs", valid_path)] = (png_bytes, "image/png")
    DocumentService.register_preuploaded_document(
        ids["ws_id"], "valid.png", valid_uri, sha, len(png_bytes), "png"
    )
    # Tamper mock bytes temporarily to trigger HASH_MISMATCH while DB still references valid_uri
    store[("vnextract-docs", valid_path)] = (b"tampered", "image/png")
    del_count_before = sum(1 for m, _ in calls if m == "DELETE")
    r_ref_safe = client.post(
        f"/api/v1/workspaces/{ids['ws_id']}/documents/upload-complete",
        json={"filename": "valid.png", "sha256": sha, "auto_extract": False},
        headers=acct_headers,
    )
    assert r_ref_safe.status_code == 400
    del_count_after = sum(1 for m, _ in calls if m == "DELETE")
    assert del_count_after == del_count_before
    assert ("vnextract-docs", valid_path) in store


def test_remote_file_and_preview_serving_pdf_image_and_isolation(monkeypatch):
    ids = _seed_ws_users()
    store, _calls = _install_fake_supabase(monkeypatch)
    client = web_app.app.test_client()
    viewer_headers = {"X-User-Id": ids["viewer"]}

    # 1. Seed remote 2-page PDF
    pdf_bytes = _make_two_page_pdf_bytes()
    pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()
    pdf_obj = StorageService.build_object_path(ids["ws_id"], pdf_sha, "pdf")
    pdf_uri = StorageService.build_supabase_uri("vnextract-docs", pdf_obj)
    store[("vnextract-docs", pdf_obj)] = (pdf_bytes, "application/pdf")
    pdf_doc, _ = DocumentService.register_preuploaded_document(
        ids["ws_id"], "multi.pdf", pdf_uri, pdf_sha, len(pdf_bytes), "pdf"
    )

    assert compute_document_page_count(pdf_doc) == 2

    # /file redirects 302 with Cache-Control: no-store
    r_file = client.get(f"/api/v1/workspaces/{ids['ws_id']}/documents/{pdf_doc['id']}/file", headers=viewer_headers)
    assert r_file.status_code == 302
    assert "download=multi.pdf" in r_file.headers["Location"]
    assert r_file.headers.get("Cache-Control") == "no-store"

    # /preview?page=0 renders PNG with X-Total-Pages=2
    r_p0 = client.get(f"/api/v1/workspaces/{ids['ws_id']}/documents/{pdf_doc['id']}/preview?page=0", headers=viewer_headers)
    assert r_p0.status_code == 200
    assert r_p0.mimetype == "image/png"
    assert r_p0.headers.get("X-Total-Pages") == "2"
    assert r_p0.headers.get("X-Current-Page") == "1"
    assert r_p0.data.startswith(b"\x89PNG\r\n\x1a\n")

    # /preview?page=5 returns 404 PAGE_OUT_OF_RANGE
    r_oob = client.get(f"/api/v1/workspaces/{ids['ws_id']}/documents/{pdf_doc['id']}/preview?page=5", headers=viewer_headers)
    assert r_oob.status_code == 404
    assert r_oob.get_json()["error"]["code"] == "PAGE_OUT_OF_RANGE"

    # 2. Seed remote PNG
    png_bytes = _make_png_bytes()
    png_sha = hashlib.sha256(png_bytes).hexdigest()
    png_obj = StorageService.build_object_path(ids["ws_id"], png_sha, "png")
    png_uri = StorageService.build_supabase_uri("vnextract-docs", png_obj)
    store[("vnextract-docs", png_obj)] = (png_bytes, "image/png")
    png_doc, _ = DocumentService.register_preuploaded_document(
        ids["ws_id"], "img.png", png_uri, png_sha, len(png_bytes), "png"
    )

    r_img_p0 = client.get(f"/api/v1/workspaces/{ids['ws_id']}/documents/{png_doc['id']}/preview?page=0", headers=viewer_headers)
    assert r_img_p0.status_code == 200
    assert r_img_p0.headers.get("X-Total-Pages") == "1"
    assert r_img_p0.data == png_bytes

    r_img_redir = client.get(f"/api/v1/workspaces/{ids['ws_id']}/documents/{png_doc['id']}/preview", headers=viewer_headers)
    assert r_img_redir.status_code == 302
    assert r_img_redir.headers.get("Cache-Control") == "no-store"

    # 3. Cross-tenant URI defense inside DB row -> 403 FORBIDDEN
    tampered_doc_id = f"doc_tamp_{uuid.uuid4().hex[:6]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, status)
            VALUES (?, ?, 'stolen.pdf', ?, 100, 'application/pdf', 'h', 'approved')
        """, (tampered_doc_id, ids["ws_id"], f"supabase://vnextract-docs/{ids['ws_other']}/ab/{'b' * 64}.pdf"))

    r_tamp = client.get(f"/api/v1/workspaces/{ids['ws_id']}/documents/{tampered_doc_id}/file", headers=viewer_headers)
    assert r_tamp.status_code == 403


def test_export_service_and_download_supabase_storage(monkeypatch):
    ids = _seed_ws_users()
    store, _calls = _install_fake_supabase(monkeypatch)
    client = web_app.app.test_client()

    doc_id = f"doc_exp_{uuid.uuid4().hex[:6]}"
    ext_id = f"ext_exp_{uuid.uuid4().hex[:6]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, status)
            VALUES (?, ?, 'inv_approved.pdf', 'supabase://vnextract-docs/dummy.pdf', 100, 'application/pdf', 'h1', 'approved')
        """, (doc_id, ids["ws_id"]))
        cur.execute("""
            INSERT INTO extractions (
                id, document_id, invoice_type, invoice_number, invoice_series,
                invoice_date, vendor_name, vendor_tax_id, net_amount, vat_rate, vat_amount, total_amount, is_current
            ) VALUES (?, ?, 'HOA_DON_GTGT', '0000123', '1C26TAA', '2026-07-10', 'NCC Test', '0101234567', 1000000, '10%', 100000, 1100000, 1)
        """, (ext_id, doc_id))

    batch = ExportService.create_export_batch(
        workspace_id=ids["ws_id"],
        user_id=ids["chief"],
        batch_type="raw_csv",
        document_ids=[doc_id],
        force=True,
    )
    batch_record = ExportService.get_export_batch(ids["ws_id"], batch["batch_id"])
    assert batch_record is not None
    assert batch_record["file_path"].startswith(f"supabase://vnextract-docs/{ids['ws_id']}/exports/")
    stored_key = ("vnextract-docs", batch_record["file_path"][len("supabase://vnextract-docs/"):])
    assert stored_key in store

    dl_resp = client.get(
        f"/api/v1/workspaces/{ids['ws_id']}/exports/{batch['batch_id']}/download",
        headers={"X-User-Id": ids["viewer"]},
    )
    assert dl_resp.status_code == 302
    assert dl_resp.headers.get("Cache-Control") == "no-store"
    assert "/object/sign/vnextract-docs/" in dl_resp.headers["Location"]
    assert f"download={batch['filename']}" in dl_resp.headers["Location"]

    # Tampered cross-tenant export file_path -> 403 FORBIDDEN
    tamp_batch = f"exp_tamp_{uuid.uuid4().hex[:6]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO export_batches (
                id, workspace_id, user_id, batch_type, filename, file_path,
                file_size, file_hash, document_count, document_ids_json, filters_json, status
            ) VALUES (?, ?, ?, 'raw_csv', 'evil.csv', ?, 10, 'h', 1, '[]', '{}', 'completed')
        """, (tamp_batch, ids["ws_id"], ids["chief"], f"supabase://vnextract-docs/{ids['ws_other']}/exports/evil.csv"))

    tamp_dl = client.get(
        f"/api/v1/workspaces/{ids['ws_id']}/exports/{tamp_batch}/download",
        headers={"X-User-Id": ids["viewer"]},
    )
    assert tamp_dl.status_code == 403