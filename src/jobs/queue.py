# -*- coding: utf-8 -*-
"""
SQLite-backed Persistent Job Queue.
Features:
- Crash survival: Any jobs stuck in 'processing' on server boot are reset to 'pending'.
- Single inference worker with threading.Lock (inference_lock) to preserve Core i3 RAM.
- Retries with attempts <= 2.
- Progress (0-100) and stage reporting.
- Sanitized error messages.
"""
import json
import time
import uuid
import logging
import threading
from typing import Optional, Dict, Any
from src.database import get_db_cursor
from src.jobs.remote_worker import (
    dispatch_extraction_job,
    get_app_public_url,
    is_remote_worker_enabled,
    sanitize_worker_error,
)
from src.services.storage import StorageService

logger = logging.getLogger(__name__)

# Global lock to ensure only 1 deep-learning model inference runs at a time
inference_lock = threading.RLock()

class PersistentJobQueue:
    _instance = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(PersistentJobQueue, cls).__new__(cls)
                cls._instance._initialized = False
        return cls._instance

    def __init__(self, auto_start: bool = True):
        if getattr(self, "_initialized", False):
            return
        self._initialized = True
        self.stop_event = threading.Event()
        self.worker_thread = None
        if not is_remote_worker_enabled():
            self.recover_crashed_jobs()
            if auto_start:
                self.worker_thread = threading.Thread(
                    target=self._worker_loop, daemon=True, name="persistent-job-worker"
                )
                self.worker_thread.start()

    @classmethod
    def reset_instance(cls):
        """Reset singleton instance cleanly (primarily for unit tests toggling worker mode)."""
        with cls._lock:
            if cls._instance is not None:
                try:
                    cls._instance.stop_event.set()
                except Exception:
                    pass
                cls._instance = None

    def recover_crashed_jobs(self):
        """Reset any 'processing' jobs left over from previous crashes back to 'pending'."""
        try:
            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    UPDATE jobs 
                    SET status = 'pending', stage = 'recovered_after_restart', 
                        error_message = 'Tiến trình được phục hồi tự động sau khi server khởi động lại.'
                    WHERE status = 'processing'
                """)
                count = cur.rowcount
                if count > 0:
                    logger.info("PersistentJobQueue: Recovered %d crashed jobs back to 'pending'.", count)
                return count
        except Exception as e:
            logger.error("Error recovering crashed jobs: %s", e)
            return 0

    def submit_job(self, workspace_id: str, document_id: str) -> str:
        """Enqueues a new extraction job in SQLite."""
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts)
                VALUES (?, ?, ?, 'pending', 0, 'queued', 0)
            """, (job_id, workspace_id, document_id))
            
            cur.execute("""
                UPDATE documents SET status = 'queued', updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status IN ('uploaded', 'queued', 'failed')
            """, (document_id,))
            
        logger.info("Enqueued job %s for document %s", job_id, document_id)

        if is_remote_worker_enabled():
            self._dispatch_to_remote_worker(job_id, workspace_id, document_id)

        return job_id

    def _dispatch_to_remote_worker(self, job_id: str, workspace_id: str, document_id: str) -> None:
        """Dispatch job over HTTPS+HMAC to stateless HF AI Worker (fails safely without local OCR)."""
        try:
            with get_db_cursor(commit=False) as cur:
                cur.execute(
                    "SELECT filename, file_path FROM documents WHERE id = ? AND workspace_id = ?",
                    (document_id, workspace_id),
                )
                doc_row = cur.fetchone()
                if not doc_row:
                    raise RuntimeError("Tài liệu không tồn tại trong workspace để gửi AI Worker.")

                enable_cloud_ai = False
                cur.execute("SELECT settings_json FROM workspaces WHERE id = ?", (workspace_id,))
                ws_row = cur.fetchone()
                if ws_row and ws_row["settings_json"]:
                    try:
                        ws_settings = json.loads(ws_row["settings_json"])
                        if isinstance(ws_settings, dict):
                            enable_cloud_ai = bool(ws_settings.get("enable_cloud_ai", False))
                    except Exception:
                        enable_cloud_ai = False

            file_path = str(doc_row["file_path"] or "")
            if not StorageService.is_remote_uri(file_path):
                raise RuntimeError("Remote AI Worker yêu cầu tệp đã lưu trên Supabase Storage.")

            file_download_url = StorageService.create_signed_download_url(file_path, expires_in=600)
            app_url = get_app_public_url()
            callback_url = f"{app_url}/api/v1/jobs/{job_id}/callback" if app_url else ""

            dispatch_extraction_job(
                job_id=job_id,
                workspace_id=workspace_id,
                document_id=document_id,
                filename=str(doc_row["filename"] or "document"),
                file_download_url=file_download_url,
                callback_url=callback_url,
                enable_cloud_ai=enable_cloud_ai,
            )

            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    UPDATE jobs
                    SET status = 'processing', attempts = 1, started_at = CURRENT_TIMESTAMP,
                        progress = 15, stage = 'dispatched_to_remote_worker'
                    WHERE id = ?
                """, (job_id,))
                cur.execute("""
                    UPDATE documents SET status = 'processing', updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'failed')
                """, (document_id, workspace_id))

        except Exception as exc:
            err_msg = sanitize_worker_error(str(exc))
            logger.error("Remote dispatch failed for job %s: %s", job_id, err_msg)
            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    UPDATE jobs
                    SET status = 'failed', stage = 'dispatch_failed', error_message = ?, completed_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (err_msg, job_id))
                cur.execute("""
                    UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'processing', 'failed')
                """, (document_id, workspace_id))

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Fetch job status without exposing internal stack traces."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT j.id, j.workspace_id, j.document_id, j.status, j.progress, 
                       j.stage, j.error_message, j.attempts, j.created_at, j.started_at, j.completed_at,
                       d.filename, d.doc_type, d.file_path
                FROM jobs j
                LEFT JOIN documents d ON j.document_id = d.id
                WHERE j.id = ?
            """, (job_id,))
            row = cur.fetchone()
            if not row:
                return None
            data = dict(row)
            # Ensure sanitized error message
            if data.get("error_message") and "Traceback" in data["error_message"]:
                data["error_message"] = "Đã xảy ra lỗi trong quá trình trích xuất. Vui lòng kiểm tra lại tệp."
            return data

    def update_progress(self, job_id: str, progress: int, stage: str):
        """Updates job progress step."""
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                UPDATE jobs SET progress = ?, stage = ? WHERE id = ?
            """, (progress, stage, job_id))

    def _worker_loop(self):
        """Background single worker loop."""
        while not self.stop_event.is_set():
            if is_remote_worker_enabled():
                time.sleep(1.0)
                continue
            job = self._fetch_next_pending_job()
            if not job:
                time.sleep(1.0)
                continue

            job_id = job["id"]
            doc_id = job["document_id"]
            attempts = job["attempts"] + 1

            # Mark as processing
            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    UPDATE jobs 
                    SET status = 'processing', attempts = ?, started_at = CURRENT_TIMESTAMP, progress = 10, stage = 'starting'
                    WHERE id = ?
                """, (attempts, job_id))
                cur.execute("""
                    UPDATE documents SET status = 'processing', updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND status IN ('uploaded', 'queued', 'failed')
                """, (doc_id,))

            try:
                # Lazy import orchestrator to prevent circular imports
                from src.pipeline.orchestrator import PipelineOrchestrator
                PipelineOrchestrator.run_pipeline_for_job(job_id, doc_id, self.update_progress)

                with get_db_cursor(commit=True) as cur:
                    cur.execute("""
                        UPDATE jobs 
                        SET status = 'done', progress = 100, stage = 'completed', completed_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                    """, (job_id,))
                    # The orchestrator owns the domain status (needs_review for
                    # financial records, extracted for knowledge prose).
                    cur.execute("""
                        UPDATE documents SET status = 'extracted', updated_at = CURRENT_TIMESTAMP
                        WHERE id = ? AND status = 'processing'
                    """, (doc_id,))

            except Exception as exc:
                logger.error("Job %s failed on attempt %d: %s", job_id, attempts, exc, exc_info=True)
                err_msg = str(exc)
                if attempts < job["max_attempts"]:
                    # Backoff retry
                    time.sleep(2.0 * attempts)
                    with get_db_cursor(commit=True) as cur:
                        cur.execute("""
                            UPDATE jobs SET status = 'pending', stage = 'retry_scheduled', error_message = ?
                            WHERE id = ?
                        """, (err_msg, job_id))
                else:
                    with get_db_cursor(commit=True) as cur:
                        cur.execute("""
                            UPDATE jobs 
                            SET status = 'failed', stage = 'failed', error_message = ?, completed_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                        """, (f"Trích xuất thất bại sau {attempts} lần thử: {err_msg}", job_id))
                        cur.execute("""
                            UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP
                            WHERE id = ? AND status IN ('uploaded', 'queued', 'processing', 'failed')
                        """, (doc_id,))

    def _fetch_next_pending_job(self) -> Optional[Dict[str, Any]]:
        """Picks the oldest pending job from SQLite atomically."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT id, workspace_id, document_id, attempts, max_attempts
                FROM jobs
                WHERE status = 'pending'
                ORDER BY created_at ASC
                LIMIT 1
            """)
            row = cur.fetchone()
            return dict(row) if row else None
