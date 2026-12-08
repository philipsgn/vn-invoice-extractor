# -*- coding: utf-8 -*-
"""Stage 3 offline tests for Stateless HF AI Worker, Async 202 Dispatch & HMAC Callback."""
import io
import json
import sys
import time
import urllib.error
import urllib.parse
import uuid
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

import app as web_app
import src.jobs.remote_worker as rw_mod
import src.services.storage as storage_mod
from src.database import get_db_cursor
from src.jobs.queue import PersistentJobQueue
from src.jobs.remote_worker import (
    HMAC_SIGNATURE_HEADER,
    HMAC_TIMESTAMP_HEADER,
    is_remote_worker_enabled,
    process_and_callback_async,
    sign_payload,
    verify_signature,
)


SAMPLE_TT78_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<HDon>
  <DLHDon Id="data">
    <TTChung>
      <PBan>2.0.0</PBan>
      <THDon>HOA DON GIA TRI GIA TANG</THDon>
      <KHMSHDon>1</KHMSHDon>
      <KHHDon>C26TAA</KHHDon>
      <SHDon>0000456</SHDon>
      <NLap>2026-07-15</NLap>
      <DVTTe>VND</DVTTe>
      <HTTToan>CK</HTTToan>
    </TTChung>
    <NDHDon>
      <NBan>
        <Ten>CONG TY TNHH TEST STAGE 3</Ten>
        <MST>0101234567</MST>
        <DChi>Ha Noi</DChi>
      </NBan>
      <NMua>
        <Ten>CONG TY MUA DEMO</Ten>
        <MST>0309876543</MST>
        <DChi>TP HCM</DChi>
      </NMua>
      <DSHHDVu>
        <HHDVu>
          <STT>1</STT>
          <THHDVu>Dich vu phan mem ke toan</THHDVu>
          <DVTinh>Goi</DVTinh>
          <SLuong>1</SLuong>
          <DGia>10000000</DGia>
          <ThTien>10000000</ThTien>
          <TSuat>10%</TSuat>
        </HHDVu>
      </DSHHDVu>
      <TToan>
        <TgTCThue>10000000</TgTCThue>
        <TgTThue>1000000</TgTThue>
        <TgTTTBSo>11000000</TgTTTBSo>
      </TToan>
    </NDHDon>
  </DLHDon>
</HDon>"""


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


def _seed_remote_doc(file_path: str = "supabase://vnextract-docs/ws_demo/aa/doc.xml", filename: str = "hddt.xml"):
    suffix = uuid.uuid4().hex[:6]
    ws_id = f"ws_rw_{suffix}"
    uid = f"usr_rw_{suffix}"
    doc_id = f"doc_rw_{suffix}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, 'admin')",
            (uid, f"{uid}@test.vn", uid),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'Remote Worker WS', ?, ?)",
            (ws_id, ws_id, uid),
        )
        cur.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'admin')",
            (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid),
        )
        cur.execute("""
            INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, status)
            VALUES (?, ?, ?, ?, ?, 'application/xml', ?, 'uploaded')
        """, (doc_id, ws_id, filename, file_path, len(SAMPLE_TT78_XML), uuid.uuid4().hex + uuid.uuid4().hex))
    return ws_id, uid, doc_id


def test_hmac_sign_and_verify_replay_and_tamper():
    secret = "super-secret-worker-key-2026"
    body = b'{"job_id":"job_1","status":"done"}'
    now_ts = 1_764_730_000

    headers = sign_payload(body, secret, timestamp=now_ts)
    ok, reason = verify_signature(
        body, headers[HMAC_TIMESTAMP_HEADER], headers[HMAC_SIGNATURE_HEADER], secret, now=now_ts + 5
    )
    assert ok is True
    assert reason == "OK"

    # Tampered body rejected
    ok_tamper, reason_tamper = verify_signature(
        b'{"job_id":"job_1","status":"failed"}',
        headers[HMAC_TIMESTAMP_HEADER],
        headers[HMAC_SIGNATURE_HEADER],
        secret,
        now=now_ts + 5,
    )
    assert ok_tamper is False
    assert reason_tamper == "SIGNATURE_MISMATCH"

    # Wrong secret rejected
    ok_wrong, reason_wrong = verify_signature(
        body, headers[HMAC_TIMESTAMP_HEADER], headers[HMAC_SIGNATURE_HEADER], "other-secret", now=now_ts + 5
    )
    assert ok_wrong is False
    assert reason_wrong == "SIGNATURE_MISMATCH"

    # Expired/replay outside ±300s rejected
    ok_exp, reason_exp = verify_signature(
        body, headers[HMAC_TIMESTAMP_HEADER], headers[HMAC_SIGNATURE_HEADER], secret, now=now_ts + 301
    )
    assert ok_exp is False
    assert reason_exp == "SIGNATURE_EXPIRED"

    ok_miss, reason_miss = verify_signature(body, None, None, secret, now=now_ts)
    assert ok_miss is False
    assert reason_miss == "MISSING_SIGNATURE_HEADERS"


def test_remote_xml_line_vat_survives_stateless_extraction_and_persistence():
    from src.pipeline.orchestrator import PipelineOrchestrator
    sample = PROJECT_ROOT / "data/samples/golden_test_set/01_hd_gtgt_hop_le_duoi_5tr.xml"
    extracted = PipelineOrchestrator.extract_stateless_bytes(sample.name, sample.read_bytes())
    assert [x["vat_amount"] for x in extracted["line_items"]] == [200000, 100000]
    assert [x["vat_rate"] for x in extracted["line_items"]] == [10, 10]
    ws_id, _, doc_id = _seed_remote_doc(filename=sample.name)
    PipelineOrchestrator.apply_remote_extraction_result(
        workspace_id=ws_id, document_id=doc_id, doc_type=extracted["doc_type"],
        page_count=extracted["page_count"], extraction_result=extracted["extraction"],
        line_items_list=extracted["line_items"],
    )
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT l.vat_rate, l.vat_amount FROM line_items l JOIN extractions e ON l.extraction_id = e.id JOIN documents d ON e.document_id = d.id WHERE d.id = ? AND d.workspace_id = ? ORDER BY l.line_no", (doc_id, ws_id))
        rows = [dict(r) for r in cur.fetchall()]
    assert [float(r["vat_rate"]) for r in rows] == [10, 10]
    assert [r["vat_amount"] for r in rows] == [200000, 100000]


def test_remote_dispatch_202_and_failure_isolation(monkeypatch):
    monkeypatch.delenv("AI_WORKER_URL", raising=False)
    monkeypatch.delenv("AI_WORKER_SECRET", raising=False)
    assert is_remote_worker_enabled() is False

    monkeypatch.setenv("AI_WORKER_URL", "https://demo-worker.hf.space")
    monkeypatch.setenv("AI_WORKER_SECRET", "worker-secret-test-999")
    monkeypatch.setenv("APP_PUBLIC_URL", "https://vnextract.vercel.app")
    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "sb_service_key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "vnextract-docs")
    assert is_remote_worker_enabled() is True

    ws_id, _uid, doc_id = _seed_remote_doc(
        file_path="supabase://vnextract-docs/ws_demo/aa/" + ("a" * 64) + ".xml",
        filename="hddt.xml",
    )

    dispatched_requests = []
    worker_mode = {"fail": False}

    def _mock_combined_urlopen(req, timeout=15):
        if "/storage/v1/object/sign/" in req.full_url:
            return _MockHTTPResponse(
                200,
                json.dumps({"signedURL": "/object/sign/vnextract-docs/ws_demo/aa/file.xml?token=dl123"}).encode("utf-8"),
            )
        raw_body = req.data or b""
        dispatched_requests.append((req.full_url, dict(req.header_items()), raw_body))
        if worker_mode["fail"]:
            raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, io.BytesIO(b"down"))
        return _MockHTTPResponse(202, json.dumps({"accepted": True}).encode("utf-8"))

    monkeypatch.setattr(rw_mod.urllib.request, "urlopen", _mock_combined_urlopen)

    try:
        PersistentJobQueue.reset_instance()
        q = PersistentJobQueue(auto_start=True)
        # Must NOT start background local worker thread in remote mode
        assert q.worker_thread is None

        job_id = q.submit_job(ws_id, doc_id)
        job = q.get_job(job_id)
        assert job is not None
        assert job["status"] == "processing"
        assert job["stage"] == "dispatched_to_remote_worker"
        assert len(dispatched_requests) == 1

        url, hdrs, body_bytes = dispatched_requests[0]
        assert url == "https://demo-worker.hf.space/api/v1/worker/extract"
        # Header names get title-cased by urllib.request
        ts_val = hdrs.get("X-vnextract-timestamp") or hdrs.get(HMAC_TIMESTAMP_HEADER)
        sig_val = hdrs.get("X-vnextract-signature") or hdrs.get(HMAC_SIGNATURE_HEADER)
        ok_sig, _ = verify_signature(body_bytes, ts_val, sig_val, "worker-secret-test-999")
        assert ok_sig is True
        sent_payload = json.loads(body_bytes.decode("utf-8"))
        assert sent_payload["callback_url"] == f"https://vnextract.vercel.app/api/v1/jobs/{job_id}/callback"
        assert "token=dl123" in sent_payload["file_download_url"]

        # Simulate worker 502 error -> marks job failed cleanly without running local OCR
        worker_mode["fail"] = True
        fail_job_id = q.submit_job(ws_id, doc_id)
        fail_job = q.get_job(fail_job_id)
        assert fail_job["status"] == "failed"
        assert fail_job["stage"] == "dispatch_failed"
        assert "worker-secret-test-999" not in (fail_job.get("error_message") or "")
    finally:
        PersistentJobQueue.reset_instance()


def test_job_callback_hmac_auth_tenant_idempotency_and_persistence(monkeypatch):
    monkeypatch.setattr(web_app.app, "testing", False)
    client = web_app.app.test_client()

    ws_id, _uid, doc_id = _seed_remote_doc()
    ws_other = f"ws_other_{uuid.uuid4().hex[:6]}"
    job_id = f"job_cb_{uuid.uuid4().hex[:10]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts)
            VALUES (?, ?, ?, 'processing', 15, 'dispatched_to_remote_worker', 1)
        """, (job_id, ws_id, doc_id))

    # Anonymous GET job polling MUST remain protected when app.testing is False
    anon_get = client.get(f"/api/v1/jobs/{job_id}")
    assert anon_get.status_code == 401

    # Missing secret -> 503
    monkeypatch.delenv("AI_WORKER_SECRET", raising=False)
    r_503 = client.post(f"/api/v1/jobs/{job_id}/callback", data=b"{}", content_type="application/json")
    assert r_503.status_code == 503

    secret = "callback-hmac-secret-2026"
    monkeypatch.setenv("AI_WORKER_SECRET", secret)

    # Bad signature -> 401
    r_401 = client.post(
        f"/api/v1/jobs/{job_id}/callback",
        data=b"{}",
        headers={HMAC_TIMESTAMP_HEADER: str(int(time.time())), HMAC_SIGNATURE_HEADER: "sha256=deadbeef"},
        content_type="application/json",
    )
    assert r_401.status_code == 401

    def _signed_post(target_job_id, payload_dict):
        raw = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
        hdrs = sign_payload(raw, secret)
        return client.post(
            f"/api/v1/jobs/{target_job_id}/callback",
            data=raw,
            headers=hdrs,
            content_type="application/json",
        )

    # Cross-tenant mismatch -> 400
    r_cross = _signed_post(job_id, {"job_id": job_id, "workspace_id": ws_other, "document_id": doc_id, "status": "done"})
    assert r_cross.status_code == 400
    assert r_cross.get_json()["error"]["code"] == "TENANT_MISMATCH"

    # Unknown job -> 404
    r_404 = _signed_post("job_missing_999", {"workspace_id": ws_id, "document_id": doc_id, "status": "done"})
    assert r_404.status_code == 404

    # Valid 'done' callback (no session cookie / no X-User-Id!)
    done_payload = {
        "job_id": job_id,
        "workspace_id": ws_id,
        "document_id": doc_id,
        "status": "done",
        "doc_type": "invoice_xml_hddt",
        "page_count": 1,
        "extraction": {
            "invoice_type": "HOA_DON_XML",
            "doc_category": "invoice_xml_hddt",
            "invoice_number": "0000456",
            "invoice_series": "1C26TAA",
            "invoice_date": "2026-07-15",
            "vendor_name": "CONG TY TNHH TEST STAGE 3",
            "vendor_tax_id": "0101234567",
            "buyer_name": "CONG TY MUA DEMO",
            "buyer_tax_id": "0309876543",
            "net_amount": 10000000.0,
            "vat_rate": "10%",
            "vat_amount": 1000000.0,
            "total_amount": 11000000.0,
            "confidence": 0.99,
            "raw_json": "{}",
        },
        "line_items": [
            {"line_no": 1, "description": "Dich vu phan mem ke toan", "unit": "Goi", "quantity": 1, "unit_price": 10000000, "total_amount": 10000000}
        ],
    }
    r_ok = _signed_post(job_id, done_payload)
    assert r_ok.status_code == 200
    assert r_ok.get_json()["data"]["status"] == "done"
    assert r_ok.get_json()["data"]["idempotent"] is False

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, stage, progress FROM jobs WHERE id = ?", (job_id,))
        jrow = cur.fetchone()
        assert jrow["status"] == "done"
        assert jrow["progress"] == 100
        cur.execute("SELECT status FROM documents WHERE id = ?", (doc_id,))
        assert cur.fetchone()["status"] == "needs_review"
        cur.execute("SELECT COUNT(*) AS cnt FROM extractions WHERE document_id = ?", (doc_id,))
        assert cur.fetchone()["cnt"] == 1

    # Duplicate/retry callback MUST be idempotent and NOT insert a second extraction version
    r_dup = _signed_post(job_id, done_payload)
    assert r_dup.status_code == 200
    assert r_dup.get_json()["data"]["idempotent"] is True
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM extractions WHERE document_id = ?", (doc_id,))
        assert cur.fetchone()["cnt"] == 1

    # Valid 'failed' callback sanitizes traceback
    fail_job_id = f"job_cbfail_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts)
            VALUES (?, ?, ?, 'processing', 15, 'dispatched_to_remote_worker', 1)
        """, (fail_job_id, ws_id, doc_id))

    r_fail = _signed_post(
        fail_job_id,
        {
            "job_id": fail_job_id,
            "workspace_id": ws_id,
            "document_id": doc_id,
            "status": "failed",
            "error_message": f"Boom {secret}\nTraceback (most recent call last):\nFile x",
        },
    )
    assert r_fail.status_code == 200
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, error_message FROM jobs WHERE id = ?", (fail_job_id,))
        f_row = cur.fetchone()
        assert f_row["status"] == "failed"
        assert "Traceback" not in f_row["error_message"]
        assert secret not in f_row["error_message"]


def test_stateless_worker_end_to_end_xml_callback(monkeypatch):
    """Run Zero-DB worker extraction on TT78 XML and deliver HMAC callback into Flask callback route."""
    monkeypatch.setattr(web_app.app, "testing", False)
    secret = "e2e-stage3-secret"
    monkeypatch.setenv("AI_WORKER_SECRET", secret)
    client = web_app.app.test_client()

    ws_id, _uid, doc_id = _seed_remote_doc()
    job_id = f"job_e2e_{uuid.uuid4().hex[:10]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts)
            VALUES (?, ?, ?, 'processing', 15, 'dispatched_to_remote_worker', 1)
        """, (job_id, ws_id, doc_id))

    def _fake_download(url: str) -> bytes:
        assert url == "https://proj.supabase.co/storage/v1/object/sign/mock.xml?token=ok"
        return SAMPLE_TT78_XML

    def _deliver_to_flask(cb_url: str, payload: dict, sec: str) -> int:
        raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        hdrs = sign_payload(raw, sec)
        path = urllib.parse.urlparse(cb_url).path
        resp = client.post(path, data=raw, headers=hdrs, content_type="application/json")
        assert resp.status_code == 200
        return resp.status_code

    process_and_callback_async(
        {
            "job_id": job_id,
            "workspace_id": ws_id,
            "document_id": doc_id,
            "filename": "hoa_don_tt78.xml",
            "file_download_url": "https://proj.supabase.co/storage/v1/object/sign/mock.xml?token=ok",
            "callback_url": f"https://vnextract.vercel.app/api/v1/jobs/{job_id}/callback",
            "enable_cloud_ai": False,
        },
        secret=secret,
        download_fn=_fake_download,
        callback_fn=_deliver_to_flask,
        background=False,
    )

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT status, stage, progress FROM jobs WHERE id = ?", (job_id,))
        jrow = cur.fetchone()
        assert jrow["status"] == "done"
        assert jrow["stage"] == "completed"
        assert jrow["progress"] == 100

        cur.execute(
            "SELECT invoice_number, vendor_tax_id, total_amount FROM extractions WHERE document_id = ? AND is_current = 1",
            (doc_id,),
        )
        erow = cur.fetchone()
        assert erow["invoice_number"] == "0000456"
        assert erow["vendor_tax_id"] == "0101234567"
        assert float(erow["total_amount"]) == 11000000.0

        # Non-cash validation ran on Web App via Rule Pack 2026 (>5M CK after 01/07/2025)
        cur.execute("SELECT COUNT(*) AS cnt FROM validations v JOIN extractions e ON v.extraction_id = e.id WHERE e.document_id = ?", (doc_id,))
        assert cur.fetchone()["cnt"] >= 1
