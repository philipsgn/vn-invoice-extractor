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
import time
import uuid
import logging
import threading
from typing import Optional, Dict, Any
from src.database import get_db_cursor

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
        self.recover_crashed_jobs()
        if auto_start:
            self.worker_thread = threading.Thread(target=self._worker_loop, daemon=True, name="persistent-job-worker")
            self.worker_thread.start()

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
        return job_id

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
