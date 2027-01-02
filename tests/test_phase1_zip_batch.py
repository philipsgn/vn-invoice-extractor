# -*- coding: utf-8 -*-
"""
Phase 1 TDD Tests: Safe ZIP Batch Processing, Fast-Lane XML/Digital PDF,
HF ZeroGPU Batch Worker (`extract-batch`), and Auth/Tenant Isolation.
"""
from __future__ import annotations

import io
import json
import sys
import urllib.error
import uuid
import zipfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app  # noqa: E402
from scripts.eval_ocr_synthetic_holdout import _render_synthetic_pdf  # noqa: E402
import src.database as db_mod  # noqa: E402
from src.database import get_db_cursor  # noqa: E402
import src.jobs.queue as queue_mod  # noqa: E402
from src.jobs.queue import PersistentJobQueue  # noqa: E402
import src.jobs.remote_worker as rw_mod  # noqa: E402
from src.services.document_service import DocumentService  # noqa: E402
from src.services.hddt_xml_parser import HDDTXMLParser  # noqa: E402
import src.services.storage as storage_mod  # noqa: E402
from src.services.zip_batch_service import ZipBatchError, ZipBatchService  # noqa: E402

SAMPLE_XML_PATH = PROJECT_ROOT / "data/samples/golden_test_set/01_hd_gtgt_hop_le_duoi_5tr.xml"
MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _seed_workspace():
    tag = uuid.uuid4().hex[:8]
    ws_id = f"ws_zip_{tag}"
    uid_acct = f"usr_acct_{tag}"
    uid_viewer = f"usr_view_{tag}"
    uid_out = f"usr_out_{tag}"
    with get_db_cursor(commit=True) as cur:
        for uid, role in ((uid_acct, "accountant"), (uid_viewer, "viewer"), (uid_out, "admin")):
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
                (uid, f"{uid}@test.vn", uid, role),
            )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'ZIP Test WS', ?, ?)",
            (ws_id, ws_id, uid_acct),
        )
        cur.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'accountant')",
            (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid_acct),
        )
        cur.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'viewer')",
            (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid_viewer),
        )
    return {"ws_id": ws_id, "acct": uid_acct, "viewer": uid_viewer, "outsider": uid_out}


def test_zip_security_guards_zip_slip_xxe_spoof_and_bomb():
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    xxe_xml = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><HDon>&xxe;</HDon>'
    dirty_zip = _make_zip({
        "__MACOSX/._junk.xml": xml_bytes,
        "../evil_traversal.xml": xml_bytes,
        "xxe_attack.xml": xxe_xml,
        "fake_invoice.pdf": b"NOT A REAL PDF FILE",
        "notes.exe": b"MZbinary",
        "valid_01.xml": xml_bytes,
    })

    valid, skipped = ZipBatchService.extract_safe_entries(dirty_zip)
    assert len(valid) == 1
    assert valid[0][0] == "valid_01.xml"
    skipped_codes = {item["code"] for item in skipped}
    assert "UNSAFE_PATH" in skipped_codes
    assert "INVALID_FILE" in skipped_codes
    assert "UNSUPPORTED_TYPE" in skipped_codes

    # Zip-bomb guard (high compression ratio on > 1 MB entry)
    bomb_bytes = _make_zip({"huge_zeros.xml": b"<x>" + (b"0" * (2 * 1024 * 1024)) + b"</x>"})
    with pytest.raises(ZipBatchError) as exc_info:
        ZipBatchService.extract_safe_entries(bomb_bytes)
    assert exc_info.value.code == "ZIP_BOMB_DETECTED"

    # Bad magic bytes rejected
    with pytest.raises(ZipBatchError) as exc_magic:
        ZipBatchService.extract_safe_entries(b"not-a-zip-archive")
    assert exc_magic.value.code == "INVALID_ZIP_MAGIC"


def test_upload_zip_mixed_fast_lane_auth_and_dedup(monkeypatch):
    ctx = _seed_workspace()
    client = app.test_client()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    invoice = HDDTXMLParser().parse_bytes(xml_bytes)
    digital_pdf = _render_synthetic_pdf(invoice, "layout_a_standard")

    mixed_zip = _make_zip({
        "inv_01.xml": xml_bytes,
        "inv_02.pdf": digital_pdf,
        "inv_03.png": MINIMAL_PNG,
        "__MACOSX/._inv_01.xml": b"appledouble",
    })

    # 1) Unauthenticated -> 401
    monkeypatch.setattr(app, "testing", False)
    r_unauth = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        data={"file": (io.BytesIO(mixed_zip), "batch.zip")},
        content_type="multipart/form-data",
    )
    assert r_unauth.status_code == 401
    monkeypatch.setattr(app, "testing", True)

    # 2) Viewer / Outsider -> 403
    assert client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx["viewer"]},
        data={"file": (io.BytesIO(mixed_zip), "batch.zip")},
        content_type="multipart/form-data",
    ).status_code == 403
    assert client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx["outsider"]},
        data={"file": (io.BytesIO(mixed_zip), "batch.zip")},
        content_type="multipart/form-data",
    ).status_code == 403

    # 3) Accountant uploads mixed ZIP -> XML & Digital PDF finish on Fast-Lane, PNG queued
    monkeypatch.delenv("AI_WORKER_URL", raising=False)
    monkeypatch.delenv("AI_WORKER_SECRET", raising=False)
    PersistentJobQueue.reset_instance()
    r_ok = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx["acct"]},
        data={"file": (io.BytesIO(mixed_zip), "batch.zip"), "auto_extract": "true"},
        content_type="multipart/form-data",
    )
    assert r_ok.status_code == 201
    payload = r_ok.get_json()
    assert payload["success"] is True
    data = payload["data"]
    assert data["uploaded_count"] == 3
    assert data["fast_lane_done_count"] == 2
    assert data["queued_gpu_count"] == 1
    assert data["elapsed_ms"] >= 0

    # Verify XML & Digital PDF jobs completed via fast_lane_done
    lanes = {j["lane"]: j["status"] for j in data["jobs"]}
    assert lanes["fast_lane"] == "done"
    assert lanes["local_queue"] == "pending"

    # 4) Re-upload detects duplicates cleanly
    r_dup = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx["acct"]},
        data={"file": (io.BytesIO(mixed_zip), "batch.zip"), "auto_extract": "false"},
        content_type="multipart/form-data",
    )
    assert r_dup.status_code == 201
    assert r_dup.get_json()["data"]["dedup_count"] == 3


def test_direct_signed_zip_url_and_cleanup(monkeypatch):
    ctx = _seed_workspace()
    client = app.test_client()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    zip_bytes = _make_zip({"inv_01.xml": xml_bytes})
    zip_sha = storage_mod.StorageService.compute_sha256(zip_bytes)

    deleted_uris: list[str] = []
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-role-key")
    monkeypatch.setattr(
        storage_mod.StorageService,
        "create_signed_upload_url",
        lambda ws, fn, sha, sz, allow_zip=False: {
            "signed_url": "https://example.supabase.co/signed-put",
            "storage_uri": f"supabase://vnextract-docs/{ws}/{sha[:2]}/{sha}.zip",
            "object_path": f"{ws}/{sha[:2]}/{sha}.zip",
            "sha256": sha,
            "ext": "zip",
            "clean_filename": fn,
        },
    )

    # Without purpose="zip_batch", .zip must remain rejected
    r_deny = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-url",
        headers={"X-User-ID": ctx["acct"]},
        json={"filename": "batch.zip", "size_bytes": len(zip_bytes), "sha256": zip_sha},
    )
    assert r_deny.status_code == 400

    # With purpose="zip_batch", signed URL is issued
    r_url = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-url",
        headers={"X-User-ID": ctx["acct"]},
        json={"filename": "batch.zip", "size_bytes": len(zip_bytes), "sha256": zip_sha, "purpose": "zip_batch"},
    )
    assert r_url.status_code == 200
    storage_uri = r_url.get_json()["data"]["storage_uri"]

    # Mock remote read/save/delete for unpacking
    monkeypatch.setattr(storage_mod.StorageService, "read_bytes", lambda uri, max_bytes=None: zip_bytes)
    monkeypatch.setattr(storage_mod.StorageService, "delete_object", lambda uri: (deleted_uris.append(uri), True)[1])
    monkeypatch.setattr(
        storage_mod.StorageService,
        "upload_object",
        lambda bucket, path, data, content_type="": f"supabase://{bucket}/{path}",
    )

    # Cross-tenant storage_uri blocked with 403
    r_cross = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx["acct"]},
        json={"storage_uri": f"supabase://vnextract-docs/ws_other/{zip_sha[:2]}/{zip_sha}.zip", "sha256": zip_sha},
    )
    assert r_cross.status_code == 403

    # Authorized call unpacks & deletes temporary .zip object
    r_unpack = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx["acct"]},
        json={"storage_uri": storage_uri, "sha256": zip_sha, "auto_extract": False},
    )
    assert r_unpack.status_code == 201
    assert r_unpack.get_json()["data"]["uploaded_count"] == 1
    assert storage_uri in deleted_uris


def test_remote_batch_worker_single_gpu_call_isolation_and_fallback(monkeypatch):
    gpu_calls = 0
    callbacks: list[dict] = []

    def fake_download(url: str) -> bytes:
        if "bad" in url:
            raise RuntimeError("DOWNLOAD_FAILED")
        return MINIMAL_PNG

    def fake_batch_extractor(items: list[dict]) -> list[dict]:
        nonlocal gpu_calls
        gpu_calls += 1
        out = []
        for it in items:
            if it["job_id"] == "job_err":
                out.append({"error": "OCR_PARSE_ERROR"})
            else:
                out.append({"doc_type": "invoice_image", "page_count": 1, "extraction": {"invoice_number": it["job_id"]}, "line_items": []})
        return out

    def fake_callback(url: str, payload: dict, secret: str):
        callbacks.append(payload)
        return 200

    rw_mod.process_batch_and_callback_async(
        {
            "batch_id": "bat_test",
            "jobs": [
                {"job_id": f"job_{i}", "workspace_id": "ws1", "document_id": f"doc_{i}", "filename": f"{i}.png", "file_download_url": f"https://ok/{i}", "callback_url": f"https://cb/{i}"}
                for i in ("1", "2", "err")
            ] + [
                {"job_id": "job_bad", "workspace_id": "ws1", "document_id": "doc_bad", "filename": "bad.png", "file_download_url": "https://bad/dl", "callback_url": "https://cb/bad"}
            ],
        },
        secret="s3cr3t",
        batch_extractor_fn=fake_batch_extractor,
        download_fn=fake_download,
        callback_fn=fake_callback,
        background=False,
    )

    assert gpu_calls == 1
    by_job = {c["job_id"]: c for c in callbacks}
    assert by_job["job_1"]["status"] == "done"
    assert by_job["job_2"]["status"] == "done"
    assert by_job["job_err"]["status"] == "failed"
    assert by_job["job_bad"]["status"] == "failed"

    # 404 fallback to single /extract dispatch
    singles: list[str] = []

    def fake_urlopen(req, timeout=15):
        if req.full_url.endswith("/extract-batch"):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        singles.append(req.full_url)
        class _Resp:
            status = 202
            def read(self, n=-1): return b'{"accepted": true}'
            def getcode(self): return 202
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return _Resp()

    monkeypatch.setenv("AI_WORKER_URL", "https://worker.example")
    monkeypatch.setenv("AI_WORKER_SECRET", "sec")
    monkeypatch.setattr(rw_mod.urllib.request, "urlopen", fake_urlopen)
    fb = rw_mod.dispatch_extraction_batch(
        [{"job_id": "j1", "workspace_id": "w", "document_id": "d1", "filename": "a.png", "file_download_url": "https://x/a", "callback_url": "https://y/1"}],
        worker_url="https://worker.example",
        secret="sec",
    )
    assert fb["mode"] == "single_fallback"
    assert fb["dispatched"] == 1
    assert len(singles) == 1


def test_b01_cross_workspace_batch_extract_blocked(monkeypatch):
    ctx_a = _seed_workspace()
    ctx_b = _seed_workspace()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    doc_b, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx_b["ws_id"],
        filename="secret_b.xml",
        file_bytes=xml_bytes,
        doc_type="invoice_xml_hddt",
    )
    client = app.test_client()

    # Unauthenticated -> 401
    monkeypatch.setattr(app, "testing", False)
    r_unauth = client.post(
        f"/api/v1/workspaces/{ctx_a['ws_id']}/documents/batch-extract",
        json={"document_ids": [doc_b["id"]]},
    )
    assert r_unauth.status_code == 401
    monkeypatch.setattr(app, "testing", True)

    # Cross-workspace doc ID -> 403 and zero jobs created
    r_cross = client.post(
        f"/api/v1/workspaces/{ctx_a['ws_id']}/documents/batch-extract",
        headers={"X-User-ID": ctx_a["acct"]},
        json={"document_ids": [doc_b["id"]]},
    )
    assert r_cross.status_code == 403

    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM jobs WHERE workspace_id = ?", (ctx_a["ws_id"],))
        assert cur.fetchone()["cnt"] == 0

    # Defense-in-depth at queue layer
    q = queue_mod.PersistentJobQueue(auto_start=False)
    with pytest.raises(PermissionError):
        q.submit_batch_jobs(ctx_a["ws_id"], [doc_b["id"]])


def test_b02_unsafe_storage_uri_never_deleted(monkeypatch):
    ctx = _seed_workspace()
    client = app.test_client()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    zip_bytes = _make_zip({"inv.xml": xml_bytes})
    zip_sha = storage_mod.StorageService.compute_sha256(zip_bytes)

    deleted_uris: list[str] = []
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-role-key")
    monkeypatch.setattr(storage_mod.StorageService, "delete_object", lambda uri: (deleted_uris.append(uri), True)[1])

    # Non-.zip existing document URI inside same workspace -> 403 and NOT deleted
    r_non_zip = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx["acct"]},
        json={"storage_uri": f"supabase://vnextract-docs/{ctx['ws_id']}/{zip_sha[:2]}/{zip_sha}.pdf", "sha256": zip_sha},
    )
    assert r_non_zip.status_code == 403
    assert deleted_uris == []

    # Wrong bucket -> 403 and NOT deleted
    r_wrong_bucket = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx["acct"]},
        json={"storage_uri": f"supabase://other-bucket/{ctx['ws_id']}/{zip_sha[:2]}/{zip_sha}.zip", "sha256": zip_sha},
    )
    assert r_wrong_bucket.status_code == 403
    assert deleted_uris == []

    # Missing sha256 -> 400 and NOT deleted
    r_no_sha = client.post(
        f"/api/v1/workspaces/{ctx['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx["acct"]},
        json={"storage_uri": f"supabase://vnextract-docs/{ctx['ws_id']}/{zip_sha[:2]}/{zip_sha}.zip"},
    )
    assert r_no_sha.status_code == 400
    assert deleted_uris == []


def test_b03_m08_hf_batch_worker_signature_and_no_global_mutation(monkeypatch):
    import importlib
    import inspect
    import sys
    import types

    # Stub ZeroGPU/Gradio/FastAPI runtime dependencies so we can import deploy.hf_space_app safely without GPU.
    fake_spaces = types.ModuleType("spaces")
    fake_spaces.GPU = lambda *a, **kw: (lambda fn: fn)
    monkeypatch.setitem(sys.modules, "spaces", fake_spaces)

    class _DummyCtx:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class _DummyBtn:
        def click(self, *a, **kw): return None

    fake_gr = types.ModuleType("gradio")
    fake_gr.Blocks = lambda *a, **kw: _DummyCtx()
    fake_gr.Markdown = lambda *a, **kw: None
    fake_gr.Button = lambda *a, **kw: _DummyBtn()
    fake_gr.Textbox = lambda *a, **kw: None
    fake_gr.mount_gradio_app = lambda host, *a, **kw: host
    monkeypatch.setitem(sys.modules, "gradio", fake_gr)

    fake_torch = types.ModuleType("torch")
    fake_torch.set_num_threads = lambda n: None
    fake_torch.get_num_interop_threads = lambda: 2
    fake_torch.set_num_interop_threads = lambda n: None
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    class _DummyFastAPI:
        def __init__(self, *a, **kw): pass
        def get(self, *a, **kw): return lambda fn: fn
        def post(self, *a, **kw): return lambda fn: fn
        def mount(self, *a, **kw): pass

    fake_fastapi = types.ModuleType("fastapi")
    fake_fastapi.FastAPI = _DummyFastAPI
    fake_fastapi.Request = object
    monkeypatch.setitem(sys.modules, "fastapi", fake_fastapi)

    fake_responses = types.ModuleType("fastapi.responses")
    fake_responses.JSONResponse = lambda *a, **kw: (a, kw)
    monkeypatch.setitem(sys.modules, "fastapi.responses", fake_responses)

    fake_wsgi = types.ModuleType("starlette.middleware.wsgi")
    fake_wsgi.WSGIMiddleware = lambda app_obj: app_obj
    monkeypatch.setitem(sys.modules, "starlette.middleware.wsgi", fake_wsgi)

    import inference.web_app.app as flask_app_mod
    import src.data_paths as data_paths_mod

    called_args: list[tuple] = []

    def fake_run_full_pipeline(image_bytes, filename, log=None, met=None, enable_cloud_ai=False):
        called_args.append((filename, enable_cloud_ai))
        return {"invoice_number": "HD-001", "total_amount": 110000, "line_items": []}

    class _DummyMM:
        def load(self, logger): pass

    monkeypatch.setattr(data_paths_mod, "require_persistent_storage", lambda: False)
    monkeypatch.setattr(flask_app_mod.ModelManager, "get", classmethod(lambda cls: _DummyMM()))
    monkeypatch.setattr(flask_app_mod, "run_full_pipeline", fake_run_full_pipeline)
    monkeypatch.setenv("ENABLE_MODEL_PRELOAD", "0")

    monkeypatch.delitem(sys.modules, "deploy.hf_space_app", raising=False)
    hf_mod = importlib.import_module("deploy.hf_space_app")

    try:
        sig = inspect.signature(hf_mod._execute_pipeline)
        sig.bind(b"img", "a.jpg", None, None, enable_cloud_ai=False)

        adapter_before = flask_app_mod.run_full_pipeline
        outcomes = hf_mod._flask_zero_gpu_batch_pipeline([
            {"filename": "sample.png", "file_bytes": MINIMAL_PNG, "enable_cloud_ai": True},
        ])
        assert flask_app_mod.run_full_pipeline is adapter_before
        assert len(outcomes) == 1
        assert "error" not in outcomes[0]
        assert called_args == [("sample.png", True)]
    finally:
        sys.modules.pop("deploy.hf_space_app", None)


def test_b04_m05_m06_dispatch_callback_race_partial_fallback_and_missing_outcome(monkeypatch):
    ctx = _seed_workspace()
    doc1, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx["ws_id"], filename="img1.png", file_bytes=MINIMAL_PNG, doc_type="invoice_image"
    )
    doc2, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx["ws_id"], filename="img2.png", file_bytes=MINIMAL_PNG + b"x", doc_type="invoice_image"
    )
    # Mark doc file paths as remote URIs for remote dispatch path
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET file_path = ? WHERE id = ?", (f"supabase://vnextract-docs/{ctx['ws_id']}/aa/{'a'*64}.png", doc1["id"]))
        cur.execute("UPDATE documents SET file_path = ? WHERE id = ?", (f"supabase://vnextract-docs/{ctx['ws_id']}/bb/{'b'*64}.png", doc2["id"]))

    monkeypatch.setenv("AI_WORKER_URL", "https://worker.example")
    monkeypatch.setenv("AI_WORKER_SECRET", "sec")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-role-key")
    monkeypatch.setattr(storage_mod.StorageService, "create_signed_download_url", lambda uri, expires_in=600: f"https://dl/{uri}")

    def fake_dispatch_with_early_callback(chunk):
        # Simulate job1 completing via early callback BEFORE dispatch_extraction_batch returns,
        # while job2 fails in partial 404 fallback.
        j1 = chunk[0]["job_id"]
        j2 = chunk[1]["job_id"]
        with db_mod.get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE jobs SET status = 'done', stage = 'completed', progress = 100 WHERE id = ?", (j1,))
        return {
            "accepted": True,
            "mode": "single_fallback",
            "dispatched": 1,
            "dispatched_ids": [j1],
            "failed_items": {j2: "TIMEOUT"},
        }

    monkeypatch.setattr(queue_mod, "dispatch_extraction_batch", fake_dispatch_with_early_callback)
    q = queue_mod.PersistentJobQueue(auto_start=False)
    q.submit_batch_jobs(ctx["ws_id"], [doc1["id"], doc2["id"]], batch_size=5)

    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT document_id, status, stage FROM jobs WHERE workspace_id = ?", (ctx["ws_id"],))
        rows = {r["document_id"]: (r["status"], r["stage"]) for r in cur.fetchall()}
    assert rows[doc1["id"]] == ("done", "completed")
    assert rows[doc2["id"]] == ("failed", "dispatch_failed")

    # Stale remote recovery
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts, started_at) "
            "VALUES ('job_stale_test', ?, ?, 'processing', 15, 'dispatched_batch_to_remote_worker', 1, '2020-01-01 00:00:00')",
            (ctx["ws_id"], doc1["id"]),
        )
    assert q.recover_stale_remote_jobs(stale_minutes=15) >= 1
    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, stage FROM jobs WHERE id = 'job_stale_test'")
        st = cur.fetchone()
        assert st["status"] == "failed"
        assert st["stage"] == "remote_worker_timeout"

    # M06: missing outcome emits failed callback instead of dropping item
    cbs: list[dict] = []
    rw_mod.process_batch_and_callback_async(
        {
            "batch_id": "bat_short",
            "jobs": [
                {"job_id": "ja", "workspace_id": "w", "document_id": "da", "filename": "a.png", "file_download_url": "https://ok/a", "callback_url": "https://cb/a"},
                {"job_id": "jb", "workspace_id": "w", "document_id": "db", "filename": "b.png", "file_download_url": "https://ok/b", "callback_url": "https://cb/b"},
            ],
        },
        secret="s",
        batch_extractor_fn=lambda items: [{"doc_type": "invoice_image", "page_count": 1, "extraction": {}, "line_items": []}],
        download_fn=lambda url: MINIMAL_PNG,
        callback_fn=lambda url, payload, sec: cbs.append(payload),
        background=False,
    )
    by_j = {c["job_id"]: c["status"] for c in cbs}
    assert by_j == {"ja": "done", "jb": "failed"}


def test_b05_m01_m02_m03_m04_security_regressions():
    from src.pipeline.classifier import DocumentClassifier

    # B05: small-entry high-ratio zip-bomb (< 1 MiB) MUST be rejected
    small_bomb = _make_zip({"tiny.xml": b"<xml>" + b"A" * 200_000 + b"</xml>"})
    with pytest.raises(ZipBatchError) as exc_bomb:
        ZipBatchService.extract_safe_entries(small_bomb)
    assert exc_bomb.value.code == "ZIP_BOMB_DETECTED"

    # B05: >50 total entries even if unsupported extensions MUST be rejected
    too_many = {f"skip_{i}.txt": b"hi" for i in range(51)}
    with pytest.raises(ZipBatchError) as exc_many:
        ZipBatchService.extract_safe_entries(_make_zip(too_many))
    assert exc_many.value.code == "TOO_MANY_FILES"

    # M01: symlink skipped + duplicate basenames deduplicated
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("folder_a/inv.xml", xml_bytes)
        zf.writestr("folder_b/inv.xml", xml_bytes)
        sym = zipfile.ZipInfo("evil_link.xml")
        sym.external_attr = (0o120777 << 16)
        zf.writestr(sym, b"/etc/passwd")
    entries, skipped = ZipBatchService.extract_safe_entries(buf.getvalue())
    names = [n for n, _ in entries]
    assert len(names) == 2 and names[0] != names[1]
    assert any(s["code"] == "UNSAFE_SYMLINK" for s in skipped)

    # M01: encrypted entry returns ZipBatchError (400), never unhandled RuntimeError (500)
    # Note: zipfile.writestr() clears flag_bits bit 0 when writing, so flip the central directory header bit directly.
    enc_buf = io.BytesIO()
    with zipfile.ZipFile(enc_buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("secret.xml", b"<xml/>")
    enc_raw = bytearray(enc_buf.getvalue())
    cd_idx = enc_raw.index(b"PK\x01\x02")
    enc_raw[cd_idx + 8] |= 0x1
    with pytest.raises(ZipBatchError) as exc_enc:
        ZipBatchService.extract_safe_entries(bytes(enc_raw))
    assert exc_enc.value.code == "ENCRYPTED_ZIP_ENTRY"
    assert exc_enc.value.status_code == 400

    # M02: NUL byte check uses orig_filename before Python truncates info.filename.
    # Flip placeholder byte 'X' -> '\x00' inside both local and central directory headers.
    assert ZipBatchService._is_unsafe_zip_path("inv.xml\x00.txt") is True
    nul_buf = io.BytesIO()
    with zipfile.ZipFile(nul_buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("inv.xmlX.txt", xml_bytes)
        zf.writestr("clean.xml", xml_bytes)
    nul_raw = nul_buf.getvalue().replace(b"inv.xmlX.txt", b"inv.xml\x00.txt")
    n_entries, n_skipped = ZipBatchService.extract_safe_entries(nul_raw)
    assert [n for n, _ in n_entries] == ["clean.xml"]
    assert any(s["code"] == "UNSAFE_PATH" for s in n_skipped)

    # M03: XXE payload placed past byte 4096 MUST still be rejected
    late_xxe = b"<?xml version='1.0'?>" + b" " * 5000 + b"<!ENTITY xxe SYSTEM 'file:///etc/passwd'><root/>"
    with pytest.raises(storage_mod.StorageError):
        storage_mod.StorageService.validate_file("late_xxe.xml", late_xxe)

    # M04: English quotation PDF with supporting invoice terms must NOT false-positive as invoice_pdf_digital
    dom = DocumentClassifier.classify_pdf_text_domain(
        "Quotation Tax Code VAT Amount Grand Total",
        "quotation_ncc.pdf",
    )
    assert dom != "invoice_pdf_digital"


def test_n01_b01_n02_n03_n04_m01_n05_final_regressions(monkeypatch):
    from src.pipeline.orchestrator import PipelineOrchestrator

    ctx_a = _seed_workspace()
    ctx_b = _seed_workspace()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    doc_a, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx_a["ws_id"], filename="a.xml", file_bytes=xml_bytes, doc_type="invoice_xml_hddt"
    )
    doc_b, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx_b["ws_id"], filename="b.xml", file_bytes=xml_bytes + b" ", doc_type="invoice_xml_hddt"
    )

    q = queue_mod.PersistentJobQueue(auto_start=False)
    # B01: submit_job rejects cross-workspace document BEFORE insert
    with pytest.raises(PermissionError):
        q.submit_job(ctx_a["ws_id"], doc_b["id"])

    job_a_id = q.submit_job(ctx_a["ws_id"], doc_a["id"])
    # B01: run_pipeline_for_job rejects mismatched workspace
    with pytest.raises(ValueError):
        PipelineOrchestrator.run_pipeline_for_job(job_a_id, doc_a["id"], workspace_id=ctx_b["ws_id"])

    # N01: GET /api/v1/jobs/<job_id> enforces 401 unauth, 403 outsider, 200 member
    client = app.test_client()
    monkeypatch.setattr(app, "testing", False)
    assert client.get(f"/api/v1/jobs/{job_a_id}").status_code == 401
    monkeypatch.setattr(app, "testing", True)
    assert client.get(f"/api/v1/jobs/{job_a_id}", headers={"X-User-ID": ctx_b["acct"]}).status_code == 403
    r_member = client.get(f"/api/v1/jobs/{job_a_id}", headers={"X-User-ID": ctx_a["acct"]})
    assert r_member.status_code == 200
    assert r_member.get_json()["data"]["job_id"] == job_a_id

    # N02: single dispatch does not clobber an early done callback
    doc_r, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx_a["ws_id"], filename="r.png", file_bytes=MINIMAL_PNG, doc_type="invoice_image"
    )
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET file_path = ? WHERE id = ?", (f"supabase://vnextract-docs/{ctx_a['ws_id']}/cc/{'c'*64}.png", doc_r["id"]))
    monkeypatch.setenv("AI_WORKER_URL", "https://worker.example")
    monkeypatch.setenv("AI_WORKER_SECRET", "sec")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-role-key")
    monkeypatch.setattr(storage_mod.StorageService, "create_signed_download_url", lambda uri, expires_in=600: f"https://dl/{uri}")

    def fake_single_early_cb(**kwargs):
        with db_mod.get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE jobs SET status = 'done', stage = 'completed', progress = 100 WHERE id = ?", (kwargs["job_id"],))
        return {"accepted": True}

    monkeypatch.setattr(queue_mod, "dispatch_extraction_job", fake_single_early_cb)
    single_jid = q.submit_job(ctx_a["ws_id"], doc_r["id"])
    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, stage FROM jobs WHERE id = ?", (single_jid,))
        st = cur.fetchone()
    assert (st["status"], st["stage"]) == ("done", "completed")

    # N04: batch response returns actual status when early callback finished before dispatch returned
    def fake_batch_early_cb(chunk):
        jid = chunk[0]["job_id"]
        with db_mod.get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE jobs SET status = 'done', stage = 'completed', progress = 100 WHERE id = ?", (jid,))
        return {"accepted": True, "mode": "batch", "dispatched": 1}

    monkeypatch.setattr(queue_mod, "dispatch_extraction_batch", fake_batch_early_cb)
    batch_res = q.submit_batch_jobs(ctx_a["ws_id"], [doc_r["id"]], batch_size=5)
    assert batch_res["jobs"][0]["status"] == "done"
    assert batch_res["queued_gpu_count"] == 0

    # N03: throttled recovery recovers stale jobs after singleton init
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts, started_at) "
            "VALUES ('job_periodic_stale', ?, ?, 'processing', 15, 'dispatched_to_remote_worker', 1, '2020-01-01 00:00:00')",
            (ctx_a["ws_id"], doc_r["id"]),
        )
    assert q._maybe_recover_stale_remote_jobs(interval_seconds=0) >= 1
    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, stage FROM jobs WHERE id = 'job_periodic_stale'")
        pst = cur.fetchone()
    assert (pst["status"], pst["stage"]) == ("failed", "remote_worker_timeout")

    # M01: dedup must not collide with an explicit inv_2.xml entry
    col_buf = io.BytesIO()
    with zipfile.ZipFile(col_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a/inv.xml", xml_bytes)
        zf.writestr("b/inv.xml", xml_bytes)
        zf.writestr("c/inv_2.xml", xml_bytes)
    col_entries, _ = ZipBatchService.extract_safe_entries(col_buf.getvalue())
    col_names = [n for n, _ in col_entries]
    assert len(col_names) == 3
    assert len(set(n.lower() for n in col_names)) == 3

    # N05: outcomes containing None MUST emit failed callback, never done
    null_cbs: list[dict] = []
    rw_mod.process_batch_and_callback_async(
        {
            "batch_id": "bat_none",
            "jobs": [
                {"job_id": "jn", "workspace_id": "w", "document_id": "dn", "filename": "n.png", "file_download_url": "https://ok/n", "callback_url": "https://cb/n"},
            ],
        },
        secret="s",
        batch_extractor_fn=lambda items: [None],
        download_fn=lambda url: MINIMAL_PNG,
        callback_fn=lambda url, payload, sec: null_cbs.append(payload),
        background=False,
    )
    assert len(null_cbs) == 1
    assert null_cbs[0]["status"] == "failed"


def test_f01_f02_f03_f04_final_go_regressions(monkeypatch):
    from src.pipeline.orchestrator import PipelineOrchestrator
    from src.services.folder_service import FolderService

    ctx_a = _seed_workspace()
    ctx_b = _seed_workspace()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    folder_b = FolderService.create_folder(ctx_b["ws_id"], "WS B Private Folder")
    client = app.test_client()

    # F01: multipart ZIP upload into another workspace's folder -> 403 and count stays 0
    zip_bytes = _make_zip({"inv.xml": xml_bytes})
    r_f01_mp = client.post(
        f"/api/v1/workspaces/{ctx_a['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx_a["acct"]},
        data={"file": (io.BytesIO(zip_bytes), "b.zip"), "folder_id": folder_b["id"], "auto_extract": "false"},
        content_type="multipart/form-data",
    )
    assert r_f01_mp.status_code == 403
    assert r_f01_mp.get_json()["error"]["code"] == "FORBIDDEN_FOLDER"

    # F01: direct_signed ZIP upload into another workspace's folder -> 403
    zip_sha = storage_mod.StorageService.compute_sha256(zip_bytes)
    r_f01_ds = client.post(
        f"/api/v1/workspaces/{ctx_a['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx_a["acct"]},
        json={
            "storage_uri": f"supabase://vnextract-docs/{ctx_a['ws_id']}/{zip_sha[:2]}/{zip_sha}.zip",
            "sha256": zip_sha,
            "folder_id": folder_b["id"],
        },
    )
    assert r_f01_ds.status_code == 403
    assert r_f01_ds.get_json()["error"]["code"] == "FORBIDDEN_FOLDER"

    # F01: direct service call also rejects foreign folder_id
    with pytest.raises(ZipBatchError) as exc_fld:
        ZipBatchService.ingest_zip_bytes(ctx_a["ws_id"], ctx_a["acct"], zip_bytes, folder_id=folder_b["id"], auto_extract=False)
    assert exc_fld.value.code == "FORBIDDEN_FOLDER"
    b_folders = FolderService.list_folders(ctx_b["ws_id"])
    assert b_folders[0]["direct_documents_count"] == 0

    # F02: approved document cannot be re-extracted or overwritten by late callback
    doc_a, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx_a["ws_id"], filename="approved.xml", file_bytes=xml_bytes, doc_type="invoice_xml_hddt"
    )
    PipelineOrchestrator.run_pipeline_for_job("job_init_f02", doc_a["id"], workspace_id=ctx_a["ws_id"])
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET status = 'approved' WHERE id = ?", (doc_a["id"],))
        cur.execute("UPDATE extractions SET invoice_number = 'REVIEWED' WHERE document_id = ? AND is_current = 1", (doc_a["id"],))

    r_locked = client.post(
        f"/api/v1/workspaces/{ctx_a['ws_id']}/documents/batch-extract",
        headers={"X-User-ID": ctx_a["acct"]},
        json={"document_ids": [doc_a["id"]]},
    )
    assert r_locked.status_code == 409
    assert r_locked.get_json()["error"]["code"] == "DOCUMENT_LOCKED"

    q = queue_mod.PersistentJobQueue(auto_start=False)
    with pytest.raises(ValueError, match="DOCUMENT_LOCKED"):
        q.submit_job(ctx_a["ws_id"], doc_a["id"])
    with pytest.raises(ValueError, match="DOCUMENT_LOCKED"):
        q.submit_batch_jobs(ctx_a["ws_id"], [doc_a["id"]])
    with pytest.raises(PermissionError, match="DOCUMENT_LOCKED"):
        PipelineOrchestrator._save_extractions_to_db(
            doc_a["id"],
            {"invoice_number": "OVERWRITTEN", "total_amount": 999, "net_amount": 999, "vat_amount": 0},
            [],
            [],
            skip_auto_index=True,
        )
    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT invoice_number FROM extractions WHERE document_id = ? AND is_current = 1", (doc_a["id"],))
        assert cur.fetchone()["invoice_number"] == "REVIEWED"

    # Re-uploading ZIP containing the same bytes as an approved doc creates a separate dup row
    # (per DocumentService design) and NEVER re-extracts or modifies the approved doc_a.
    r_reup = client.post(
        f"/api/v1/workspaces/{ctx_a['ws_id']}/documents/upload-zip",
        headers={"X-User-ID": ctx_a["acct"]},
        data={"file": (io.BytesIO(zip_bytes), "dup_approved.zip"), "auto_extract": "true"},
        content_type="multipart/form-data",
    )
    assert r_reup.status_code == 201
    reup_data = r_reup.get_json()["data"]
    assert reup_data["dedup_count"] == 1
    assert all(j["document_id"] != doc_a["id"] for j in reup_data["jobs"])
    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status FROM documents WHERE id = ?", (doc_a["id"],))
        assert cur.fetchone()["status"] == "approved"
        cur.execute("SELECT invoice_number FROM extractions WHERE document_id = ? AND is_current = 1", (doc_a["id"],))
        assert cur.fetchone()["invoice_number"] == "REVIEWED"

    # F03: recover_stale_remote_jobs covers fast_lane_check, queued, and dispatching_*
    with db_mod.get_db_cursor(commit=True) as cur:
        for jid, st, stg in (
            ("job_f03_fl", "processing", "fast_lane_check"),
            ("job_f03_q", "pending", "queued"),
            ("job_f03_d", "processing", "dispatching_to_remote_worker"),
            ("job_f03_done", "done", "completed"),
        ):
            cur.execute(
                "INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts, started_at, created_at) "
                "VALUES (?, ?, ?, ?, 10, ?, 1, '2020-01-01 00:00:00', '2020-01-01 00:00:00')",
                (jid, ctx_a["ws_id"], doc_a["id"], st, stg),
            )
    recovered = q.recover_stale_remote_jobs(stale_minutes=15)
    assert recovered == 3
    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT id, status, stage FROM jobs WHERE id LIKE 'job_f03_%'")
        states = {r["id"]: (r["status"], r["stage"]) for r in cur.fetchall()}
    assert states["job_f03_fl"] == ("failed", "remote_worker_timeout")
    assert states["job_f03_q"] == ("failed", "remote_worker_timeout")
    assert states["job_f03_d"] == ("failed", "remote_worker_timeout")
    assert states["job_f03_done"] == ("done", "completed")

    # F04: early callback done before dispatch raises exception -> response returns 'done'
    doc_img, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx_a["ws_id"], filename="f04.png", file_bytes=MINIMAL_PNG + b"f04", doc_type="invoice_image"
    )
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute(
            "UPDATE documents SET file_path = ? WHERE id = ?",
            (f"supabase://vnextract-docs/{ctx_a['ws_id']}/dd/{'d'*64}.png", doc_img["id"]),
        )
    monkeypatch.setenv("AI_WORKER_URL", "https://worker.example")
    monkeypatch.setenv("AI_WORKER_SECRET", "sec")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-role-key")
    monkeypatch.setattr(storage_mod.StorageService, "create_signed_download_url", lambda uri, expires_in=600: f"https://dl/{uri}")

    def fake_dispatch_cb_then_timeout(chunk):
        jid = chunk[0]["job_id"]
        with db_mod.get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE jobs SET status = 'done', stage = 'completed', progress = 100 WHERE id = ?", (jid,))
        raise TimeoutError("HTTP read timeout after worker received job")

    monkeypatch.setattr(queue_mod, "dispatch_extraction_batch", fake_dispatch_cb_then_timeout)
    f04_res = q.submit_batch_jobs(ctx_a["ws_id"], [doc_img["id"]], batch_size=5)
    assert f04_res["jobs"][0]["status"] == "done"


def test_n06_n07_concurrent_approval_and_late_callback_locked(monkeypatch):
    import sqlite3
    import threading
    import time
    from src.pipeline.orchestrator import PipelineOrchestrator
    from src.services.review_service import ReviewService

    ctx = _seed_workspace()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()

    # N06: 2-connection SQLite race — approval commits while save thread waits on write lock.
    doc_race, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx["ws_id"], filename="race.xml", file_bytes=xml_bytes, doc_type="invoice_xml_hddt"
    )
    PipelineOrchestrator.run_pipeline_for_job("job_race_init", doc_race["id"], workspace_id=ctx["ws_id"])
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE extractions SET invoice_number = 'BEFORE' WHERE document_id = ? AND is_current = 1", (doc_race["id"],))

    conn2 = sqlite3.connect(str(db_mod.DB_PATH), timeout=15.0)
    conn2.isolation_level = None
    save_exc: list[BaseException] = []
    started = threading.Event()

    def _writer_thread():
        started.set()
        try:
            PipelineOrchestrator._save_extractions_to_db(
                doc_race["id"],
                {"invoice_number": "AFTER", "total_amount": 999, "net_amount": 999, "vat_amount": 0},
                [],
                [],
                skip_auto_index=True,
                doc_type="invoice_image",
                page_count=5,
            )
        except BaseException as exc:
            save_exc.append(exc)

    conn2.execute("BEGIN IMMEDIATE")
    t = threading.Thread(target=_writer_thread)
    t.start()
    started.wait(timeout=5)
    time.sleep(0.15)
    conn2.execute("UPDATE documents SET status = 'approved' WHERE id = ?", (doc_race["id"],))
    conn2.execute("COMMIT")
    conn2.close()
    t.join(timeout=15)
    assert not t.is_alive()
    assert len(save_exc) == 1
    assert isinstance(save_exc[0], PermissionError)
    assert "DOCUMENT_LOCKED" in str(save_exc[0])

    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, doc_type, page_count FROM documents WHERE id = ?", (doc_race["id"],))
        d_row = cur.fetchone()
        assert (d_row["status"], d_row["doc_type"], d_row["page_count"]) == ("approved", "invoice_xml_hddt", 1)
        cur.execute("SELECT invoice_number, version FROM extractions WHERE document_id = ? AND is_current = 1", (doc_race["id"],))
        e_row = cur.fetchone()
        assert (e_row["invoice_number"], e_row["version"]) == ("BEFORE", 1)

    # Also verify ReviewService.review_document acquires write lock without deadlock
    doc_rev, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx["ws_id"], filename="rev.xml", file_bytes=xml_bytes + b" ", doc_type="invoice_xml_hddt"
    )
    PipelineOrchestrator.run_pipeline_for_job("job_rev_init", doc_rev["id"], workspace_id=ctx["ws_id"])
    rev_res = ReviewService.review_document(ctx["ws_id"], doc_rev["id"], "approve", "ok", ctx["acct"], "chief")
    assert rev_res["status"] == "approved"

    # N07: late HMAC-signed callback on exported document returns 409, keeps metadata, closes job.
    doc_exp, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx["ws_id"], filename="exported.xml", file_bytes=xml_bytes + b"  ", doc_type="invoice_xml_hddt"
    )
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET status = 'exported', doc_type = 'invoice_xml_hddt', page_count = 1 WHERE id = ?", (doc_exp["id"],))
        cur.execute(
            "INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts) "
            "VALUES ('job_late_n07', ?, ?, 'processing', 15, 'dispatched_to_remote_worker', 1)",
            (ctx["ws_id"], doc_exp["id"]),
        )

    secret = "n07-hmac-secret"
    monkeypatch.setenv("AI_WORKER_SECRET", secret)
    cb_payload = {
        "job_id": "job_late_n07",
        "workspace_id": ctx["ws_id"],
        "document_id": doc_exp["id"],
        "status": "done",
        "doc_type": "invoice_image",
        "page_count": 7,
        "extraction": {"invoice_number": "LATE-OVERWRITE", "total_amount": 500},
        "line_items": [],
    }
    raw_body = json.dumps(cb_payload).encode("utf-8")
    sig_headers = rw_mod.sign_payload(raw_body, secret)

    client = app.test_client()
    r_cb = client.post(
        "/api/v1/jobs/job_late_n07/callback",
        data=raw_body,
        content_type="application/json",
        headers=sig_headers,
    )
    assert r_cb.status_code == 409
    assert r_cb.get_json()["error"]["code"] == "DOCUMENT_LOCKED"

    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, doc_type, page_count FROM documents WHERE id = ?", (doc_exp["id"],))
        exp_row = cur.fetchone()
        assert (exp_row["status"], exp_row["doc_type"], exp_row["page_count"]) == ("exported", "invoice_xml_hddt", 1)
        cur.execute("SELECT status, stage FROM jobs WHERE id = 'job_late_n07'")
        j_row = cur.fetchone()
        assert (j_row["status"], j_row["stage"]) == ("failed", "document_locked")


def test_n08_signed_url_failure_preserves_approved_and_exported_status(monkeypatch):
    from src.services.review_service import ReviewService

    ctx = _seed_workspace()
    doc1, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx["ws_id"], filename="n08_app.png", file_bytes=MINIMAL_PNG + b"n08a", doc_type="invoice_image"
    )
    doc2, _ = DocumentService.create_or_reference_document(
        workspace_id=ctx["ws_id"], filename="n08_exp.png", file_bytes=MINIMAL_PNG + b"n08b", doc_type="invoice_image"
    )
    uri1 = f"supabase://vnextract-docs/{ctx['ws_id']}/e1/{'e'*64}.png"
    uri2 = f"supabase://vnextract-docs/{ctx['ws_id']}/f1/{'f'*64}.png"
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET file_path = ? WHERE id = ?", (uri1, doc1["id"]))
        cur.execute("UPDATE documents SET file_path = ? WHERE id = ?", (uri2, doc2["id"]))

    monkeypatch.setenv("AI_WORKER_URL", "https://worker.example")
    monkeypatch.setenv("AI_WORKER_SECRET", "sec")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-role-key")

    def fake_sign_then_fail(uri, expires_in=600):
        if uri == uri1:
            ReviewService.review_document(ctx["ws_id"], doc1["id"], "approve", "ok", ctx["acct"], "chief")
        else:
            with db_mod.get_db_cursor(commit=True) as cur:
                cur.execute("UPDATE documents SET status = 'exported' WHERE id = ?", (doc2["id"],))
        raise TimeoutError("signing timeout")

    monkeypatch.setattr(storage_mod.StorageService, "create_signed_download_url", fake_sign_then_fail)
    q = queue_mod.PersistentJobQueue(auto_start=False)
    res = q.submit_batch_jobs(ctx["ws_id"], [doc1["id"], doc2["id"]], batch_size=5)
    assert all(j["status"] == "failed" for j in res["jobs"])

    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT id, status FROM documents WHERE id IN (?, ?)", (doc1["id"], doc2["id"]))
        statuses = {r["id"]: r["status"] for r in cur.fetchall()}
    assert statuses[doc1["id"]] == "approved"
    assert statuses[doc2["id"]] == "exported"


def test_stage2_zip_ingest_caps_inline_fast_lane_and_reports_deferred(monkeypatch):
    ctx = _seed_workspace()
    xml_bytes = SAMPLE_XML_PATH.read_bytes()
    entries = {
        f"inv_{i}.xml": xml_bytes.replace(b"0000101", f"00002{i:02d}".encode("ascii"))
        for i in range(4)
    }
    zip_bytes = _make_zip(entries)
    submitted: list[list[str]] = []

    def fake_submit(self, workspace_id, doc_ids, **kwargs):
        submitted.append(list(doc_ids))
        return {
            "jobs": [{"id": f"job_{i}", "status": "done"} for i in range(len(doc_ids))],
            "fast_lane_done_count": len(doc_ids),
            "queued_gpu_count": 0,
        }

    from src.services.zip_batch_service import ZipBatchService

    monkeypatch.setattr(queue_mod.PersistentJobQueue, "submit_batch_jobs", fake_submit)
    res = ZipBatchService.ingest_zip_bytes(
        workspace_id=ctx["ws_id"],
        user_id=ctx["acct"],
        zip_bytes=zip_bytes,
        auto_extract=True,
        max_sync_fast_lane=2,
    )
    assert res["uploaded_count"] == 4
    assert res["fast_lane_done_count"] == 2
    assert res["deferred_extract_count"] == 2
    assert len(submitted) == 1 and len(submitted[0]) == 2
    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM documents WHERE workspace_id = ? AND deleted_at IS NULL", (ctx["ws_id"],))
        assert cur.fetchone()["cnt"] == 4
