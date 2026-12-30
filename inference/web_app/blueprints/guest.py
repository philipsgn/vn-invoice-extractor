# -*- coding: utf-8 -*-
"""
Guest Quick-Scan Blueprint — CamScanner-style zero-login try-out endpoints.

Routes:
- GET  /api/v1/guest/quota
- POST /api/v1/guest/scan
- GET  /api/v1/guest/scans
- GET  /api/v1/guest/scans/<scan_id>
"""
from __future__ import annotations

import os
import uuid

from flask import Blueprint, current_app, g, jsonify, make_response, request
from werkzeug.exceptions import RequestEntityTooLarge

from src.services.guest_scan_service import (
    GUEST_COOKIE_NAME,
    GUEST_MAX_FILE_BYTES,
    GUEST_TTL_HOURS,
    GuestScanError,
    GuestScanService,
    resolve_guest_signing_secret,
)

guest_bp = Blueprint("guest_bp", __name__)
_GUEST_MULTIPART_MAX_BYTES = GUEST_MAX_FILE_BYTES + 1024 * 1024


class _BoundedWSGIStream:
    """Wrap wsgi.input to abort multipart parsing if cumulative bytes exceed limit."""

    def __init__(self, stream, max_bytes: int):
        self._stream = stream
        self._max_bytes = max_bytes
        self._read_total = 0

    def read(self, size: int = -1) -> bytes:
        remaining = self._max_bytes - self._read_total
        if remaining < 0:
            raise RequestEntityTooLarge()
        to_read = remaining + 1 if size is None or size < 0 else min(size, remaining + 1)
        data = self._stream.read(to_read)
        self._read_total += len(data)
        if self._read_total > self._max_bytes:
            raise RequestEntityTooLarge()
        return data

    def readline(self, size: int = -1) -> bytes:
        remaining = self._max_bytes - self._read_total
        if remaining < 0:
            raise RequestEntityTooLarge()
        to_read = remaining + 1 if size is None or size < 0 else min(size, remaining + 1)
        data = self._stream.readline(to_read)
        self._read_total += len(data)
        if self._read_total > self._max_bytes:
            raise RequestEntityTooLarge()
        return data

    def __getattr__(self, name: str):
        return getattr(self._stream, name)


def _req_id() -> str:
    return getattr(g, "request_id", None) or f"req_{uuid.uuid4().hex[:10]}"


def _guest_secret() -> str:
    return resolve_guest_signing_secret(str(getattr(current_app, "secret_key", "") or ""))


def _client_ip() -> str:
    # Only trust X-Forwarded-For when explicitly behind a configured reverse proxy.
    if os.getenv("TRUST_PROXY_HEADERS", "0").strip() == "1":
        xff = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if xff:
            return xff
        return request.remote_addr or "unknown"
    return request.environ.get("vnextract.raw_remote_addr") or request.remote_addr or "unknown"


def _attach_guest_cookie(resp, signed_token: str):
    resp.set_cookie(
        GUEST_COOKIE_NAME,
        signed_token,
        max_age=GUEST_TTL_HOURS * 3600,
        httponly=True,
        samesite="Lax",
        secure=os.getenv("VNEXTRACT_ENV", "").lower() == "production",
    )
    return resp


def _guest_err(code: str, message: str, status: int, req_id: str, signed_token: str | None = None):
    resp = make_response(
        jsonify({"success": False, "data": None, "error": {"code": code, "message": message}, "request_id": req_id}),
        status,
    )
    if signed_token:
        _attach_guest_cookie(resp, signed_token)
    return resp


@guest_bp.route("/api/v1/guest/quota", methods=["GET"])
def guest_quota():
    req_id = _req_id()
    try:
        secret = _guest_secret()
    except GuestScanError as exc:
        return _guest_err(exc.code, exc.message, exc.status_code, req_id)
    ip_addr = _client_ip()
    raw_cookie = request.cookies.get(GUEST_COOKIE_NAME)
    sid, signed_token, _exp = GuestScanService.get_or_create_session(raw_cookie, ip_addr, secret)
    quota = GuestScanService.get_quota_status(sid, ip_addr, secret)
    resp = make_response(jsonify({"success": True, "data": quota, "error": None, "request_id": req_id}), 200)
    return _attach_guest_cookie(resp, signed_token)


@guest_bp.route("/api/v1/guest/scan", methods=["POST"])
def guest_scan():
    req_id = _req_id()
    try:
        secret = _guest_secret()
    except GuestScanError as exc:
        return _guest_err(exc.code, exc.message, exc.status_code, req_id)

    ip_addr = _client_ip()
    raw_cookie = request.cookies.get(GUEST_COOKIE_NAME)
    sid, signed_token, _exp = GuestScanService.get_or_create_session(raw_cookie, ip_addr, secret)

    try:
        if request.content_length is not None and request.content_length > _GUEST_MULTIPART_MAX_BYTES:
            max_mb = GUEST_MAX_FILE_BYTES // (1024 * 1024)
            raise GuestScanError(f"Chế độ dùng thử chỉ hỗ trợ tệp tối đa {max_mb} MB.", code="FILE_TOO_LARGE", status_code=400)

        # Enforce 10 MB (+ overhead) limit BEFORE multipart parsing buffers the stream.
        orig_input = request.environ.get("wsgi.input")
        if orig_input is not None:
            request.environ["wsgi.input"] = _BoundedWSGIStream(orig_input, _GUEST_MULTIPART_MAX_BYTES)
        if "file" not in request.files:
            raise GuestScanError("Vui lòng chọn tệp chứng từ để quét nhanh.", code="MISSING_FILE", status_code=400)

        upload = request.files["file"]
        filename = upload.filename or "document"
        file_bytes = upload.stream.read(GUEST_MAX_FILE_BYTES + 1)
        if len(file_bytes) > GUEST_MAX_FILE_BYTES:
            max_mb = GUEST_MAX_FILE_BYTES // (1024 * 1024)
            raise GuestScanError(f"Chế độ dùng thử chỉ hỗ trợ tệp tối đa {max_mb} MB.", code="FILE_TOO_LARGE", status_code=400)

        result = GuestScanService.quick_scan_bytes(sid, ip_addr, secret, filename, file_bytes)
        http_status = 202 if result.get("status") == "extracting" else 201
        resp = make_response(jsonify({"success": True, "data": result, "error": None, "request_id": req_id}), http_status)
        return _attach_guest_cookie(resp, signed_token)
    except RequestEntityTooLarge:
        max_mb = GUEST_MAX_FILE_BYTES // (1024 * 1024)
        return _guest_err("FILE_TOO_LARGE", f"Chế độ dùng thử chỉ hỗ trợ tệp tối đa {max_mb} MB.", 400, req_id, signed_token)
    except GuestScanError as exc:
        return _guest_err(exc.code, exc.message, exc.status_code, req_id, signed_token)
    except Exception:
        current_app.logger.exception("guest_scan failed (request_id=%s)", req_id)
        return _guest_err("INTERNAL_ERROR", "Không thể xử lý tệp quét nhanh lúc này.", 500, req_id, signed_token)


@guest_bp.route("/api/v1/guest/scans", methods=["GET"])
def guest_list_scans():
    req_id = _req_id()
    try:
        secret = _guest_secret()
    except GuestScanError as exc:
        return _guest_err(exc.code, exc.message, exc.status_code, req_id)
    ip_addr = _client_ip()
    raw_cookie = request.cookies.get(GUEST_COOKIE_NAME)
    sid, signed_token, _exp = GuestScanService.get_or_create_session(raw_cookie, ip_addr, secret)
    scans = GuestScanService.list_scans(sid)
    resp = make_response(jsonify({"success": True, "data": {"items": scans, "count": len(scans)}, "error": None, "request_id": req_id}), 200)
    return _attach_guest_cookie(resp, signed_token)


@guest_bp.route("/api/v1/guest/scans/<scan_id>", methods=["GET"])
def guest_get_scan(scan_id: str):
    req_id = _req_id()
    try:
        secret = _guest_secret()
    except GuestScanError as exc:
        return _guest_err(exc.code, exc.message, exc.status_code, req_id)
    ip_addr = _client_ip()
    raw_cookie = request.cookies.get(GUEST_COOKIE_NAME)
    sid, signed_token, _exp = GuestScanService.get_or_create_session(raw_cookie, ip_addr, secret)
    scan = GuestScanService.get_scan(sid, scan_id)
    if not scan:
        return _guest_err("NOT_FOUND", "Không tìm thấy kết quả quét nhanh.", 404, req_id, signed_token)
    resp = make_response(jsonify({"success": True, "data": scan, "error": None, "request_id": req_id}), 200)
    return _attach_guest_cookie(resp, signed_token)


@guest_bp.route("/api/v1/guest/scans/<scan_id>/callback", methods=["POST"])
def guest_scan_callback(scan_id: str):
    """HMAC-SHA256 authenticated callback from stateless HF ZeroGPU Worker for Guest Quick-Scan."""
    from src.jobs.remote_worker import (
        HMAC_SIGNATURE_HEADER,
        HMAC_TIMESTAMP_HEADER,
        get_ai_worker_secret,
        verify_signature,
    )

    req_id = _req_id()
    worker_secret = get_ai_worker_secret()
    if not worker_secret:
        return _guest_err("WORKER_SECRET_NOT_CONFIGURED", "AI_WORKER_SECRET chưa được cấu hình.", 503, req_id)

    raw_body = request.get_data(cache=True) or b""
    ok, reason = verify_signature(
        raw_body,
        request.headers.get(HMAC_TIMESTAMP_HEADER),
        request.headers.get(HMAC_SIGNATURE_HEADER),
        worker_secret,
    )
    if not ok:
        return _guest_err("INVALID_SIGNATURE", f"Chữ ký callback không hợp lệ ({reason}).", 401, req_id)

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _guest_err("INVALID_PAYLOAD", "Payload callback phải là JSON object.", 400, req_id)

    doc_id = str(payload.get("document_id") or "")
    ws_id = str(payload.get("workspace_id") or "")
    if doc_id != scan_id or not ws_id.startswith("guest:"):
        return _guest_err("INVALID_PAYLOAD", "document_id hoặc workspace_id callback không khớp phiên quét khách.", 400, req_id)

    guest_session_id = ws_id.split("guest:", 1)[1].strip()
    if not guest_session_id.startswith("gst_"):
        return _guest_err("INVALID_PAYLOAD", "workspace_id callback không hợp lệ.", 400, req_id)

    try:
        outcome = GuestScanService.apply_remote_callback(guest_session_id, scan_id, payload)
        return make_response(jsonify({"success": True, "data": outcome, "error": None, "request_id": req_id}), 200)
    except GuestScanError as exc:
        return _guest_err(exc.code, exc.message, exc.status_code, req_id)
    except Exception:
        current_app.logger.exception("guest_scan_callback failed (request_id=%s, scan_id=%s)", req_id, scan_id)
        return _guest_err("INTERNAL_ERROR", "Không thể xử lý callback quét nhanh lúc này.", 500, req_id)
