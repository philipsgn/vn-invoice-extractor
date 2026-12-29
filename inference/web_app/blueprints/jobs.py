# -*- coding: utf-8 -*-
"""
Jobs Blueprint - Persistent Job Queue polling & status checks.
Never returns early 404 for existing jobs.
"""
import json
import uuid
from flask import Blueprint, current_app, g, jsonify, request
from src.database import get_db_cursor
from src.jobs.queue import PersistentJobQueue
from src.jobs.remote_worker import (
    HMAC_SIGNATURE_HEADER,
    HMAC_TIMESTAMP_HEADER,
    get_ai_worker_secret,
    sanitize_worker_error,
    verify_signature,
)
from src.pipeline.orchestrator import PipelineOrchestrator
from src.services.workspace_service import WorkspaceError, WorkspaceService

jobs_bp = Blueprint("jobs_bp", __name__)


def _cb_err(code: str, message: str, status: int):
    return jsonify({
        "success": False,
        "data": None,
        "error": {"code": code, "message": message},
        "request_id": f"cb_{uuid.uuid4().hex[:10]}",
    }), status

@jobs_bp.route("/api/v1/jobs/<job_id>", methods=["GET"])
def get_job(job_id):
    user_id = getattr(g, "user_id", None)
    if not user_id:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": "Chưa xác thực phiên đăng nhập."}}), 401

    queue = PersistentJobQueue()
    job = queue.get_job(job_id)
    if not job:
        return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": "Không tìm thấy job."}}), 404

    try:
        WorkspaceService.enforce_access(job["workspace_id"], user_id, "viewer")
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
        
    return jsonify({
        "success": True,
        "data": {
            "job_id": job["id"],
            "status": job["status"],
            "progress": job["progress"],
            "stage": job["stage"],
            "attempts": job["attempts"],
            "error_message": job["error_message"],
            "document_id": job["document_id"],
            "filename": job.get("filename"),
            "created_at": job["created_at"],
            "started_at": job["started_at"],
            "completed_at": job["completed_at"]
        },
        "error": None
    })


@jobs_bp.route("/api/v1/jobs/<job_id>/callback", methods=["POST"])
def receive_worker_callback(job_id):
    """Receive HMAC-SHA256 signed result from stateless HF ZeroGPU AI Worker."""
    secret = get_ai_worker_secret()
    if not secret:
        return _cb_err("WORKER_SECRET_NOT_CONFIGURED", "Chưa cấu hình AI_WORKER_SECRET trên Web App.", 503)

    raw_body = request.get_data(cache=True) or b""
    ok, reason = verify_signature(
        raw_body,
        request.headers.get(HMAC_TIMESTAMP_HEADER),
        request.headers.get(HMAC_SIGNATURE_HEADER),
        secret,
    )
    if not ok:
        return _cb_err("INVALID_SIGNATURE", f"Chữ ký callback không hợp lệ ({reason}).", 401)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return _cb_err("INVALID_JSON", "Payload callback không phải JSON hợp lệ.", 400)

    if not isinstance(payload, dict):
        return _cb_err("INVALID_JSON", "Payload callback phải là JSON object.", 400)

    if payload.get("job_id") and str(payload.get("job_id")) != job_id:
        return _cb_err("JOB_ID_MISMATCH", "job_id trong payload không khớp với endpoint.", 400)

    queue = PersistentJobQueue(auto_start=False)
    job = queue.get_job(job_id)
    if not job:
        return _cb_err("NOT_FOUND", "Không tìm thấy job.", 404)

    if (
        str(payload.get("workspace_id") or "") != job["workspace_id"]
        or str(payload.get("document_id") or "") != job["document_id"]
    ):
        return _cb_err("TENANT_MISMATCH", "workspace_id hoặc document_id không khớp với bản ghi job.", 400)

    # Idempotency guard against retried callbacks
    if job["status"] in ("done", "failed"):
        return jsonify({
            "success": True,
            "data": {"job_id": job_id, "status": job["status"], "idempotent": True},
            "error": None,
        }), 200

    worker_status = str(payload.get("status") or "").strip().lower()
    if worker_status == "done":
        doc_type = str(payload.get("doc_type") or job.get("doc_type") or "invoice_image")
        try:
            page_count = int(payload.get("page_count") or 1)
        except (TypeError, ValueError):
            page_count = 1
        extraction_result = payload.get("extraction")
        line_items = payload.get("line_items")
        if not isinstance(extraction_result, dict) or not isinstance(line_items, list):
            return _cb_err("INVALID_EXTRACTION_PAYLOAD", "Thiếu extraction dict hoặc line_items list.", 400)

        try:
            PipelineOrchestrator.apply_remote_extraction_result(
                workspace_id=job["workspace_id"],
                document_id=job["document_id"],
                doc_type=doc_type,
                page_count=page_count,
                extraction_result=extraction_result,
                line_items_list=line_items,
            )
            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    UPDATE jobs
                    SET status = 'done', progress = 100, stage = 'completed', completed_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (job_id,))
                cur.execute("""
                    UPDATE documents SET status = 'extracted', updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND workspace_id = ? AND status = 'processing'
                """, (job["document_id"], job["workspace_id"]))
        except PermissionError as pe:
            if "DOCUMENT_LOCKED" in str(pe):
                err_msg = sanitize_worker_error(str(pe))
                with get_db_cursor(commit=True) as cur:
                    cur.execute("""
                        UPDATE jobs
                        SET status = 'failed', stage = 'document_locked',
                            error_message = ?, completed_at = CURRENT_TIMESTAMP
                        WHERE id = ? AND status NOT IN ('done', 'failed')
                    """, (err_msg, job_id))
                return _cb_err("DOCUMENT_LOCKED", err_msg, 409)
            current_app.logger.exception("Permission error persisting remote callback for job %s", job_id)
            return _cb_err("CALLBACK_PERSIST_FAILED", "Không thể lưu kết quả trích xuất từ AI Worker.", 500)
        except Exception:
            current_app.logger.exception("Failed persisting remote callback for job %s", job_id)
            return _cb_err("CALLBACK_PERSIST_FAILED", "Không thể lưu kết quả trích xuất từ AI Worker.", 500)

        return jsonify({
            "success": True,
            "data": {"job_id": job_id, "status": "done", "idempotent": False},
            "error": None,
        }), 200

    if worker_status == "failed":
        err_msg = sanitize_worker_error(payload.get("error_message") or "AI Worker xử lý thất bại.")
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                UPDATE jobs
                SET status = 'failed', stage = 'failed', error_message = ?, completed_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (err_msg, job_id))
            cur.execute("""
                UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'processing', 'failed')
            """, (job["document_id"], job["workspace_id"]))
        return jsonify({
            "success": True,
            "data": {"job_id": job_id, "status": "failed", "idempotent": False},
            "error": None,
        }), 200

    return _cb_err("INVALID_STATUS", "Trạng thái callback phải là 'done' hoặc 'failed'.", 400)
