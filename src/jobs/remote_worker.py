# -*- coding: utf-8 -*-
"""
Stateless Remote AI Worker Client & Runner (VNExtract v3 Stage 3, ADR-039).
- Web App dispatches extraction jobs over HTTP POST with HMAC-SHA256 signatures
  and short-lived Supabase Signed Download URLs.
- Worker remains 100% Zero-DB (`NO DATABASE_URL / SUPABASE_SERVICE_ROLE_KEY`),
  returns HTTP 202 immediately, executes OCR/LayoutLMv3 in the background, and
  posts HMAC-signed structured results back to `/api/v1/jobs/<job_id>/callback`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.services.storage import MAX_FILE_SIZE_BYTES

logger = logging.getLogger(__name__)

HMAC_TIMESTAMP_HEADER = "X-VNExtract-Timestamp"
HMAC_SIGNATURE_HEADER = "X-VNExtract-Signature"
HMAC_REPLAY_WINDOW_SECONDS = 300
DISPATCH_TIMEOUT_SECONDS = 15
CALLBACK_TIMEOUT_SECONDS = 20


class RemoteWorkerError(Exception):
    """Raised on remote worker configuration, signing, or HTTP dispatch failure."""


def get_ai_worker_url() -> str:
    """Return configured HF AI Worker base URL without trailing slash."""
    return os.environ.get("AI_WORKER_URL", "").strip().rstrip("/")


def get_ai_worker_secret() -> str:
    """Return configured shared HMAC-SHA256 secret for worker dispatch & callback."""
    return os.environ.get("AI_WORKER_SECRET", "").strip()


def get_app_public_url() -> str:
    """Return Web App public base URL so remote worker can reach the callback route."""
    explicit = os.environ.get("APP_PUBLIC_URL", "").strip().rstrip("/")
    if explicit:
        return explicit
    vercel_url = os.environ.get("VERCEL_URL", "").strip().rstrip("/")
    if vercel_url:
        if vercel_url.lower().startswith(("http://", "https://")):
            return vercel_url
        return f"https://{vercel_url}"
    return ""


def is_remote_worker_enabled() -> bool:
    """Return True when both AI_WORKER_URL (http/https) and AI_WORKER_SECRET are configured."""
    url = get_ai_worker_url().lower()
    return url.startswith(("https://", "http://")) and bool(get_ai_worker_secret())


def sanitize_worker_error(raw: Any, max_len: int = 400) -> str:
    """Strip stack traces and secrets from worker error text before saving or returning."""
    text = str(raw or "Lỗi không xác định từ AI Worker.").strip()
    if "Traceback" in text:
        text = text.split("Traceback", 1)[0].strip() or "Đã xảy ra lỗi xử lý tại AI Worker."
    secret = get_ai_worker_secret()
    if secret and secret in text:
        text = text.replace(secret, "[REDACTED]")
    text = " ".join(text.splitlines()).strip()
    if len(text) > max_len:
        text = text[:max_len].rstrip() + "..."
    return text or "Lỗi không xác định từ AI Worker."


def sign_payload(
    raw_body: bytes,
    secret: str,
    *,
    timestamp: Optional[int] = None,
) -> Dict[str, str]:
    """Build `X-VNExtract-Timestamp` and `X-VNExtract-Signature` HMAC-SHA256 headers."""
    clean_secret = (secret or "").strip()
    if not clean_secret:
        raise RemoteWorkerError("Thiếu AI_WORKER_SECRET để ký payload.")
    ts = str(int(timestamp if timestamp is not None else time.time()))
    signing_input = f"{ts}.".encode("utf-8") + raw_body
    digest = hmac.new(clean_secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    return {
        HMAC_TIMESTAMP_HEADER: ts,
        HMAC_SIGNATURE_HEADER: f"sha256={digest}",
    }


def verify_signature(
    raw_body: bytes,
    timestamp_header: Optional[str],
    signature_header: Optional[str],
    secret: str,
    *,
    now: Optional[float] = None,
    max_skew_seconds: int = HMAC_REPLAY_WINDOW_SECONDS,
) -> Tuple[bool, str]:
    """Verify HMAC-SHA256 signature in constant time and enforce replay timestamp window."""
    clean_secret = (secret or "").strip()
    if not clean_secret:
        return False, "WORKER_SECRET_NOT_CONFIGURED"

    ts_raw = (timestamp_header or "").strip()
    sig_raw = (signature_header or "").strip()
    if not ts_raw or not sig_raw:
        return False, "MISSING_SIGNATURE_HEADERS"

    try:
        parsed_ts = int(ts_raw)
    except (TypeError, ValueError):
        return False, "INVALID_TIMESTAMP"

    current = time.time() if now is None else float(now)
    if abs(current - parsed_ts) > max_skew_seconds:
        return False, "SIGNATURE_EXPIRED"

    if not sig_raw.lower().startswith("sha256="):
        return False, "INVALID_SIGNATURE_FORMAT"
    provided_hex = sig_raw.split("=", 1)[1].strip().lower()

    signing_input = f"{parsed_ts}.".encode("utf-8") + raw_body
    expected_hex = hmac.new(clean_secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(provided_hex, expected_hex):
        return False, "SIGNATURE_MISMATCH"
    return True, "OK"


def dispatch_extraction_job(
    *,
    job_id: str,
    workspace_id: str,
    document_id: str,
    filename: str,
    file_download_url: str,
    callback_url: str,
    enable_cloud_ai: bool = False,
    timeout: int = DISPATCH_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """POST an HMAC-signed extraction job to the remote stateless AI worker expecting HTTP 202."""
    if not is_remote_worker_enabled():
        raise RemoteWorkerError("Chưa cấu hình AI_WORKER_URL hoặc AI_WORKER_SECRET.")

    if not callback_url or not callback_url.lower().startswith(("http://", "https://")):
        raise RemoteWorkerError("Thiếu APP_PUBLIC_URL hợp lệ để Worker gọi callback.")
    if not file_download_url or not file_download_url.lower().startswith(("http://", "https://")):
        raise RemoteWorkerError("URL tải tệp cho AI Worker không hợp lệ.")

    payload = {
        "job_id": job_id,
        "workspace_id": workspace_id,
        "document_id": document_id,
        "filename": filename,
        "file_download_url": file_download_url,
        "callback_url": callback_url,
        "enable_cloud_ai": bool(enable_cloud_ai),
    }
    raw_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sig_headers = sign_payload(raw_body, get_ai_worker_secret())
    headers = {
        "Content-Type": "application/json",
        **sig_headers,
    }
    target_url = f"{get_ai_worker_url()}/api/v1/worker/extract"
    req = urllib.request.Request(target_url, data=raw_body, headers=headers, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode() or 200
            raw_resp = resp.read()
    except urllib.error.HTTPError as exc:
        raise RemoteWorkerError(f"AI Worker từ chối job (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise RemoteWorkerError(f"Không thể kết nối AI Worker: {exc.reason}") from exc

    if int(status) not in (200, 202):
        raise RemoteWorkerError(f"AI Worker trả về mã trạng thái không mong đợi: HTTP {status}.")

    if not raw_resp:
        return {"accepted": True, "job_id": job_id}
    try:
        parsed = json.loads(raw_resp.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {"accepted": True, "job_id": job_id}
    except Exception:
        return {"accepted": True, "job_id": job_id}


def download_signed_file(
    file_download_url: str,
    *,
    max_bytes: int = MAX_FILE_SIZE_BYTES,
    timeout: int = 30,
) -> bytes:
    """Stream document bytes from a signed download URL with strict size guard."""
    url = str(file_download_url or "").strip()
    if not url.lower().startswith(("https://", "http://")):
        raise RemoteWorkerError("file_download_url phải là HTTP/HTTPS hợp lệ.")

    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            headers = getattr(resp, "headers", None)
            cl = headers.get("Content-Length") if headers else None
            if cl and cl.strip().isdigit() and int(cl.strip()) > max_bytes:
                raise RemoteWorkerError("Kích thước tệp vượt quá giới hạn cho phép của AI Worker.")

            chunks = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise RemoteWorkerError("Kích thước tệp vượt quá giới hạn cho phép của AI Worker.")
                chunks.append(chunk)
            return b"".join(chunks)
    except urllib.error.HTTPError as exc:
        raise RemoteWorkerError(f"Không tải được tệp từ Signed URL (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise RemoteWorkerError(f"Lỗi mạng khi tải tệp từ Signed URL: {exc.reason}") from exc


def extract_document_stateless(
    filename: str,
    file_bytes: bytes,
    *,
    enable_cloud_ai: bool = False,
) -> Dict[str, Any]:
    """Run Zero-DB document classification + AI/parser extraction on raw bytes."""
    from src.pipeline.orchestrator import PipelineOrchestrator

    return PipelineOrchestrator.extract_stateless_bytes(
        filename,
        file_bytes,
        enable_cloud_ai=enable_cloud_ai,
    )


def send_signed_callback(
    callback_url: str,
    payload: Dict[str, Any],
    secret: str,
    *,
    timeout: int = CALLBACK_TIMEOUT_SECONDS,
) -> int:
    """POST HMAC-signed extraction outcome back to Web App callback endpoint."""
    raw_body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    sig_headers = sign_payload(raw_body, secret)
    headers = {
        "Content-Type": "application/json",
        **sig_headers,
    }
    req = urllib.request.Request(callback_url, data=raw_body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(getattr(resp, "status", None) or resp.getcode() or 200)
    except urllib.error.HTTPError as exc:
        raise RemoteWorkerError(f"Callback thất bại với HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise RemoteWorkerError(f"Không thể gửi callback tới Web App: {exc.reason}") from exc


def process_and_callback_async(
    job_payload: Dict[str, Any],
    *,
    secret: str,
    extractor_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    download_fn: Optional[Callable[[str], bytes]] = None,
    callback_fn: Optional[Callable[[str, Dict[str, Any], str], Any]] = None,
    background: bool = True,
) -> Optional[threading.Thread]:
    """Execute stateless extraction and emit HMAC-signed callback (async or sync for testing)."""
    job_id = str(job_payload.get("job_id") or "")
    workspace_id = str(job_payload.get("workspace_id") or "")
    document_id = str(job_payload.get("document_id") or "")
    filename = str(job_payload.get("filename") or "document")
    file_download_url = str(job_payload.get("file_download_url") or "")
    callback_url = str(job_payload.get("callback_url") or "")
    enable_cloud_ai = bool(job_payload.get("enable_cloud_ai", False))

    dl = download_fn or download_signed_file
    ext_fn = extractor_fn or extract_document_stateless
    cb_fn = callback_fn or send_signed_callback

    def _run() -> None:
        try:
            file_bytes = dl(file_download_url)
            result = ext_fn(filename, file_bytes, enable_cloud_ai=enable_cloud_ai)
            out_payload = {
                "job_id": job_id,
                "workspace_id": workspace_id,
                "document_id": document_id,
                "status": "done",
                "doc_type": result.get("doc_type") or "invoice_image",
                "page_count": int(result.get("page_count") or 1),
                "extraction": result.get("extraction") or {},
                "line_items": result.get("line_items") or [],
            }
            cb_fn(callback_url, out_payload, secret)
        except Exception as exc:
            logger.exception("Stateless remote worker failed for job %s", job_id)
            fail_payload = {
                "job_id": job_id,
                "workspace_id": workspace_id,
                "document_id": document_id,
                "status": "failed",
                "error_message": sanitize_worker_error(str(exc)),
            }
            try:
                cb_fn(callback_url, fail_payload, secret)
            except Exception:
                logger.exception("Failed sending failure callback for job %s", job_id)

    if background:
        t = threading.Thread(target=_run, daemon=True, name=f"hf-worker-{job_id}")
        t.start()
        return t

    _run()
    return None


def dispatch_extraction_batch(
    jobs: List[Dict[str, Any]],
    *,
    worker_url: Optional[str] = None,
    secret: Optional[str] = None,
    timeout: int = DISPATCH_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """POST an HMAC-signed batch of jobs to `/api/v1/worker/extract-batch` (falls back to single `/extract` on 404/405)."""
    if not jobs:
        return {"accepted": True, "mode": "empty", "dispatched": 0}

    url_base = (worker_url if worker_url is not None else get_ai_worker_url()).strip().rstrip("/")
    hmac_secret = secret if secret is not None else get_ai_worker_secret()
    if not url_base or not hmac_secret:
        raise RemoteWorkerError("Chưa cấu hình AI_WORKER_URL hoặc AI_WORKER_SECRET.")

    batch_id = f"bat_{uuid.uuid4().hex[:10]}"
    payload = {
        "batch_id": batch_id,
        "jobs": jobs,
    }
    raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sig_headers = sign_payload(raw_body, hmac_secret)
    headers = {
        "Content-Type": "application/json",
        **sig_headers,
    }
    endpoint = f"{url_base}/api/v1/worker/extract-batch"
    req = urllib.request.Request(endpoint, data=raw_body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = int(getattr(resp, "status", None) or resp.getcode() or 0)
            body = resp.read(65536) or b"{}"
            if status_code not in (200, 202):
                raise RemoteWorkerError(f"AI Worker batch từ chối job với HTTP {status_code}.")
            try:
                parsed = json.loads(body.decode("utf-8"))
            except Exception:
                parsed = {"accepted": True}
            parsed.setdefault("mode", "batch")
            parsed.setdefault("batch_id", batch_id)
            parsed.setdefault("dispatched", len(jobs))
            return parsed
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 405):
            logger.info("Remote worker lacks /extract-batch (HTTP %d); falling back to single dispatch.", exc.code)
            dispatched_ids: List[str] = []
            failed_items: Dict[str, str] = {}
            for job_item in jobs:
                jid = str(job_item["job_id"])
                try:
                    dispatch_extraction_job(
                        job_id=jid,
                        workspace_id=str(job_item["workspace_id"]),
                        document_id=str(job_item["document_id"]),
                        filename=str(job_item["filename"]),
                        file_download_url=str(job_item["file_download_url"]),
                        callback_url=str(job_item["callback_url"]),
                        enable_cloud_ai=bool(job_item.get("enable_cloud_ai", False)),
                        timeout=timeout,
                    )
                    dispatched_ids.append(jid)
                except Exception as item_exc:
                    failed_items[jid] = sanitize_worker_error(str(item_exc))
            if not dispatched_ids:
                first_err = next(iter(failed_items.values()), "Single dispatch fallback failed.")
                raise RemoteWorkerError(f"AI Worker fallback thất bại toàn bộ batch: {first_err}") from exc
            return {
                "accepted": True,
                "mode": "single_fallback",
                "batch_id": batch_id,
                "dispatched": len(dispatched_ids),
                "dispatched_ids": dispatched_ids,
                "failed_items": failed_items,
            }
        raise RemoteWorkerError(f"AI Worker batch trả lỗi HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise RemoteWorkerError(f"Không thể kết nối AI Worker batch: {exc.reason}") from exc


def process_batch_and_callback_async(
    batch_payload: Dict[str, Any],
    *,
    secret: str,
    batch_extractor_fn: Optional[Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = None,
    extractor_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    download_fn: Optional[Callable[[str], bytes]] = None,
    callback_fn: Optional[Callable[[str, Dict[str, Any], str], Any]] = None,
    background: bool = True,
) -> Optional[threading.Thread]:
    """Download each item, run ONE batched GPU extraction call when available, and emit per-job HMAC callbacks."""
    batch_id = str(batch_payload.get("batch_id") or f"bat_{uuid.uuid4().hex[:8]}")
    jobs_list = list(batch_payload.get("jobs") or [])

    dl = download_fn or download_signed_file
    ext_fn = extractor_fn or extract_document_stateless
    cb_fn = callback_fn or send_signed_callback

    def _safe_cb(cb_url: str, body: Dict[str, Any], job_id: str) -> None:
        try:
            cb_fn(cb_url, body, secret)
        except Exception:
            logger.exception("Failed sending batch callback for job %s (batch=%s)", job_id, batch_id)

    def _run_batch() -> None:
        ready_items: List[Dict[str, Any]] = []
        for item in jobs_list:
            job_id = str(item.get("job_id") or "")
            ws_id = str(item.get("workspace_id") or "")
            doc_id = str(item.get("document_id") or "")
            filename = str(item.get("filename") or "document")
            dl_url = str(item.get("file_download_url") or "")
            cb_url = str(item.get("callback_url") or "")
            enable_cloud_ai = bool(item.get("enable_cloud_ai", False))
            try:
                file_bytes = dl(dl_url)
                ready_items.append({
                    "job_id": job_id,
                    "workspace_id": ws_id,
                    "document_id": doc_id,
                    "filename": filename,
                    "callback_url": cb_url,
                    "file_bytes": file_bytes,
                    "enable_cloud_ai": enable_cloud_ai,
                })
            except Exception as exc:
                _safe_cb(cb_url, {
                    "job_id": job_id,
                    "workspace_id": ws_id,
                    "document_id": doc_id,
                    "status": "failed",
                    "error_message": sanitize_worker_error(str(exc)),
                }, job_id)

        if not ready_items:
            return

        if batch_extractor_fn is not None:
            try:
                outcomes = batch_extractor_fn(ready_items)
            except Exception as exc:
                err_msg = sanitize_worker_error(str(exc))
                for it in ready_items:
                    _safe_cb(it["callback_url"], {
                        "job_id": it["job_id"],
                        "workspace_id": it["workspace_id"],
                        "document_id": it["document_id"],
                        "status": "failed",
                        "error_message": err_msg,
                    }, it["job_id"])
                return

            outcomes_list = outcomes if isinstance(outcomes, list) else []
            for idx, it in enumerate(ready_items):
                if idx >= len(outcomes_list):
                    _safe_cb(it["callback_url"], {
                        "job_id": it["job_id"],
                        "workspace_id": it["workspace_id"],
                        "document_id": it["document_id"],
                        "status": "failed",
                        "error_message": "Worker batch trả thiếu kết quả cho chứng từ.",
                    }, it["job_id"])
                    continue
                outcome = outcomes_list[idx]
                if not isinstance(outcome, dict):
                    _safe_cb(it["callback_url"], {
                        "job_id": it["job_id"],
                        "workspace_id": it["workspace_id"],
                        "document_id": it["document_id"],
                        "status": "failed",
                        "error_message": "Worker batch trả kết quả rỗng hoặc không hợp lệ.",
                    }, it["job_id"])
                elif outcome.get("error"):
                    _safe_cb(it["callback_url"], {
                        "job_id": it["job_id"],
                        "workspace_id": it["workspace_id"],
                        "document_id": it["document_id"],
                        "status": "failed",
                        "error_message": sanitize_worker_error(outcome.get("error")),
                    }, it["job_id"])
                else:
                    _safe_cb(it["callback_url"], {
                        "job_id": it["job_id"],
                        "workspace_id": it["workspace_id"],
                        "document_id": it["document_id"],
                        "status": "done",
                        "doc_type": outcome.get("doc_type") or "invoice_image",
                        "page_count": int(outcome.get("page_count") or 1),
                        "extraction": outcome.get("extraction") or {},
                        "line_items": outcome.get("line_items") or [],
                    }, it["job_id"])
            return

        # Sequential fallback inside worker if no batch_extractor_fn is provided
        for it in ready_items:
            try:
                res = ext_fn(it["filename"], it["file_bytes"], enable_cloud_ai=it["enable_cloud_ai"])
                _safe_cb(it["callback_url"], {
                    "job_id": it["job_id"],
                    "workspace_id": it["workspace_id"],
                    "document_id": it["document_id"],
                    "status": "done",
                    "doc_type": res.get("doc_type") or "invoice_image",
                    "page_count": int(res.get("page_count") or 1),
                    "extraction": res.get("extraction") or {},
                    "line_items": res.get("line_items") or [],
                }, it["job_id"])
            except Exception as exc:
                _safe_cb(it["callback_url"], {
                    "job_id": it["job_id"],
                    "workspace_id": it["workspace_id"],
                    "document_id": it["document_id"],
                    "status": "failed",
                    "error_message": sanitize_worker_error(str(exc)),
                }, it["job_id"])

    if background:
        t = threading.Thread(target=_run_batch, daemon=True, name=f"hf-worker-batch-{batch_id}")
        t.start()
        return t

    _run_batch()
    return None