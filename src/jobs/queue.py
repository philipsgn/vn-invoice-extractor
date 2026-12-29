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
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List
from src.database import get_db_cursor
from src.jobs.remote_worker import (
    dispatch_extraction_batch,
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
        self._last_remote_recovery_ts = None
        if not is_remote_worker_enabled():
            self.recover_crashed_jobs()
            if auto_start:
                self.worker_thread = threading.Thread(
                    target=self._worker_loop, daemon=True, name="persistent-job-worker"
                )
                self.worker_thread.start()
        else:
            self.recover_stale_remote_jobs()
            self._last_remote_recovery_ts = time.monotonic()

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

    @staticmethod
    def _parse_utc_timestamp(value: Any) -> Optional[datetime]:
        """Parse SQLite timestamp strings or PostgreSQL TIMESTAMPTZ values into aware UTC datetimes."""
        if value is None:
            return None
        if isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc)
        raw = str(value).strip()
        if not raw:
            return None
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            try:
                dt = datetime.strptime(raw.split(".")[0], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                return None
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def recover_stale_remote_jobs(self, stale_minutes: int = 15) -> int:
        """Mark remote jobs stuck before or after dispatch past stale_minutes as failed."""
        try:
            now_utc = datetime.now(timezone.utc)
            cutoff_seconds = max(60, int(stale_minutes) * 60)
            with get_db_cursor(commit=False) as cur:
                cur.execute("""
                    SELECT id, workspace_id, document_id, started_at, created_at
                    FROM jobs
                    WHERE (status = 'processing' AND (stage LIKE 'dispatching_%' OR stage LIKE 'dispatched_%' OR stage = 'fast_lane_check'))
                       OR (status = 'pending' AND stage = 'queued')
                """)
                rows = [dict(r) for r in cur.fetchall()]
            stale_rows = []
            for row in rows:
                ts = self._parse_utc_timestamp(row.get("started_at")) or self._parse_utc_timestamp(row.get("created_at"))
                if ts is not None and (now_utc - ts).total_seconds() >= cutoff_seconds:
                    stale_rows.append(row)
            if not stale_rows:
                return 0
            timeout_msg = f"Quá thời gian chờ phản hồi từ AI Worker ({stale_minutes} phút)."
            recovered = 0
            with get_db_cursor(commit=True) as cur:
                for row in stale_rows:
                    cur.execute("""
                        UPDATE jobs
                        SET status = 'failed', stage = 'remote_worker_timeout',
                            error_message = ?, completed_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                          AND (
                              (status = 'processing' AND (stage LIKE 'dispatching_%' OR stage LIKE 'dispatched_%' OR stage = 'fast_lane_check'))
                              OR (status = 'pending' AND stage = 'queued')
                          )
                    """, (timeout_msg, row["id"]))
                    if cur.rowcount:
                        recovered += cur.rowcount
                        cur.execute("""
                            UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP
                            WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'processing')
                        """, (row["document_id"], row["workspace_id"]))
            if recovered > 0:
                logger.info("PersistentJobQueue: Timed out %d stale remote jobs.", recovered)
            return recovered
        except Exception as e:
            logger.error("Error recovering stale remote jobs: %s", e)
            return 0

    def _maybe_recover_stale_remote_jobs(self, interval_seconds: float = 60.0) -> int:
        """Throttled periodic stale remote-job recovery for long-lived processes."""
        if not is_remote_worker_enabled():
            return 0
        now_mono = time.monotonic()
        last_ts = getattr(self, "_last_remote_recovery_ts", None)
        if last_ts is not None and (now_mono - last_ts) < max(0.0, float(interval_seconds)):
            return 0
        self._last_remote_recovery_ts = now_mono
        return self.recover_stale_remote_jobs()

    def submit_job(self, workspace_id: str, document_id: str) -> str:
        """Enqueues a new extraction job in SQLite."""
        self._maybe_recover_stale_remote_jobs()
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT status FROM documents WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL",
                (document_id, workspace_id),
            )
            doc_row = cur.fetchone()
            if not doc_row:
                raise PermissionError("Tài liệu không thuộc workspace hiện tại.")
            if doc_row["status"] in ("approved", "exported"):
                raise ValueError("DOCUMENT_LOCKED: Không thể trích xuất lại chứng từ đã duyệt hoặc đã xuất.")

        job_id = f"job_{uuid.uuid4().hex[:12]}"
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts)
                VALUES (?, ?, ?, 'pending', 0, 'queued', 0)
            """, (job_id, workspace_id, document_id))
            
            cur.execute("""
                UPDATE documents SET status = 'queued', updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'failed')
            """, (document_id, workspace_id))
            
        logger.info("Enqueued job %s for document %s", job_id, document_id)

        if is_remote_worker_enabled():
            self._dispatch_to_remote_worker(job_id, workspace_id, document_id)

        return job_id

    def _try_serverless_fast_lane(self, job_id: str, workspace_id: str, document_id: str) -> bool:
        """Process XML TT78 and Digital PDF directly in-process (bypassing GPU worker queue)."""
        try:
            with get_db_cursor(commit=False) as cur:
                cur.execute(
                    "SELECT filename, file_path FROM documents WHERE id = ? AND workspace_id = ?",
                    (document_id, workspace_id),
                )
                doc_row = cur.fetchone()
            if not doc_row:
                return False

            filename = str(doc_row["filename"] or "")
            file_path = str(doc_row["file_path"] or "")
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            if ext not in ("xml", "pdf"):
                return False

            file_bytes = StorageService.read_bytes(file_path)
            from src.pipeline.orchestrator import DocumentClassifier, PipelineOrchestrator

            doc_type, page_count = DocumentClassifier.classify(filename, file_bytes)
            if ext == "pdf" and doc_type != "invoice_pdf_digital":
                return False
            if ext == "xml" and doc_type != "invoice_xml_hddt":
                return False

            if ext == "pdf":
                from src.pipeline.pdf_fastpath import extract_digital_pdf_pages
                from src.rules.column_table_extractor import ColumnTableExtractor
                from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner

                pages = extract_digital_pdf_pages(file_bytes)
                if not pages:
                    return False

                all_words, all_boxes, all_confs = [], [], []
                line_items_list = []
                for p_idx, (p_words, p_boxes) in enumerate(pages, start=1):
                    p_confs = [0.95] * len(p_words)
                    if p_idx == 1:
                        all_words, all_boxes, all_confs = p_words, p_boxes, p_confs
                    for it in ColumnTableExtractor.extract_items(p_words, p_boxes, p_confs):
                        def _val(field_obj):
                            return field_obj.get("value") if isinstance(field_obj, dict) else field_obj
                        line_items_list.append({
                            "description": str(_val(it.get("name")) or ""),
                            "unit": str(_val(it.get("unit")) or ""),
                            "quantity": _val(it.get("quantity")) or 0,
                            "unit_price": _val(it.get("unit_price")) or 0,
                            "total_amount": _val(it.get("total")) or 0,
                            "vat_rate": str(_val(it.get("vat_rate")) or ""),
                            "vat_amount": _val(it.get("line_tax")) or 0,
                            "bbox": it.get("bbox"),
                        })

                refined = HeuristicAnchorRefiner.refine_all(all_words, all_boxes, all_confs)
                extraction_result = {
                    "extraction_engine": "pymupdf_fast_lane",
                    "doc_category": "invoice_pdf_digital",
                    "invoice_type": "HOA_DON_GTGT",
                    "invoice_number": refined.get("invoice_number") or "",
                    "invoice_series": refined.get("invoice_symbol") or "",
                    "invoice_date": refined.get("invoice_date") or "",
                    "vendor_name": refined.get("seller_name") or "",
                    "vendor_tax_id": refined.get("seller_tax_id") or "",
                    "buyer_name": refined.get("buyer_name") or "",
                    "buyer_tax_id": refined.get("buyer_tax_id") or "",
                    "net_amount": refined.get("subtotal") or 0.0,
                    "vat_amount": refined.get("vat_amount") or 0.0,
                    "total_amount": refined.get("total_amount") or 0.0,
                    "vat_rate": refined.get("vat_rate") or "",
                    "payment_method": refined.get("payment_method") or "",
                    "document_confidence": 0.90,
                    "raw_json": json.dumps({"engine": "pymupdf_fast_lane", "refined": refined}, ensure_ascii=False, default=str),
                }
                extracted = {
                    "doc_type": "invoice_pdf_digital",
                    "page_count": len(pages),
                    "extraction": extraction_result,
                    "line_items": line_items_list,
                }
            else:
                extracted = PipelineOrchestrator.extract_stateless_bytes(
                    filename,
                    file_bytes,
                    enable_cloud_ai=False,
                )

            PipelineOrchestrator.apply_remote_extraction_result(
                workspace_id=workspace_id,
                document_id=document_id,
                doc_type=extracted.get("doc_type") or doc_type,
                page_count=int(extracted.get("page_count") or page_count or 1),
                extraction_result=extracted.get("extraction") or {},
                line_items_list=extracted.get("line_items") or [],
                skip_auto_index=True,
            )
            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    UPDATE jobs
                    SET status = 'done', progress = 100, stage = 'fast_lane_done',
                        attempts = 1, completed_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (job_id,))
            return True
        except Exception as exc:
            logger.warning("Fast-lane skipped for job %s (%s): %s", job_id, document_id, exc)
            return False

    def submit_batch_jobs(
        self,
        workspace_id: str,
        document_ids: List[str],
        *,
        batch_size: int = 5,
    ) -> Dict[str, Any]:
        """Enqueue a batch of documents, running XML/Digital PDF on Fast-Lane and chunking GPU items."""
        self._maybe_recover_stale_remote_jobs()
        clean_doc_ids = list(dict.fromkeys(str(d).strip() for d in document_ids if isinstance(d, str) and d.strip()))
        if not clean_doc_ids:
            return {"jobs": [], "fast_lane_done_count": 0, "queued_gpu_count": 0}

        # Defense-in-depth tenant isolation + approval lock check BEFORE creating any job rows.
        placeholders = ",".join(["?"] * len(clean_doc_ids))
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                f"SELECT id, status FROM documents WHERE workspace_id = ? AND deleted_at IS NULL AND id IN ({placeholders})",
                (workspace_id, *clean_doc_ids),
            )
            owned_rows = [dict(row) for row in cur.fetchall()]
        if len(owned_rows) != len(clean_doc_ids):
            raise PermissionError("Một hoặc nhiều tài liệu không thuộc workspace hiện tại.")
        if any(r.get("status") in ("approved", "exported") for r in owned_rows):
            raise ValueError("DOCUMENT_LOCKED: Không thể trích xuất lại chứng từ đã duyệt hoặc đã xuất.")

        jobs_out: List[Dict[str, Any]] = []
        fast_lane_done_count = 0
        pending_gpu_items: List[Dict[str, str]] = []

        for doc_id in clean_doc_ids:
            job_id = f"job_{uuid.uuid4().hex[:12]}"
            # Claim as 'processing' during Fast-Lane attempt so a local worker thread cannot steal it.
            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage, attempts)
                    VALUES (?, ?, ?, 'processing', 5, 'fast_lane_check', 0)
                """, (job_id, workspace_id, doc_id))
                cur.execute("""
                    UPDATE documents SET status = 'queued', updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'failed')
                """, (doc_id, workspace_id))

            if self._try_serverless_fast_lane(job_id, workspace_id, doc_id):
                fast_lane_done_count += 1
                jobs_out.append({
                    "document_id": doc_id,
                    "job_id": job_id,
                    "lane": "fast_lane",
                    "status": "done",
                })
            else:
                with get_db_cursor(commit=True) as cur:
                    cur.execute("""
                        UPDATE jobs SET status = 'pending', progress = 0, stage = 'queued'
                        WHERE id = ?
                    """, (job_id,))
                pending_gpu_items.append({"document_id": doc_id, "job_id": job_id})

        queued_gpu_count = 0
        if pending_gpu_items and is_remote_worker_enabled():
            app_url = get_app_public_url()
            enable_cloud_ai = False
            with get_db_cursor(commit=False) as cur:
                cur.execute("SELECT settings_json FROM workspaces WHERE id = ?", (workspace_id,))
                ws_row = cur.fetchone()
                if ws_row and ws_row["settings_json"]:
                    try:
                        ws_settings = json.loads(ws_row["settings_json"])
                        if isinstance(ws_settings, dict):
                            enable_cloud_ai = bool(ws_settings.get("enable_cloud_ai", False))
                    except Exception:
                        enable_cloud_ai = False

            dispatch_ready: List[Dict[str, Any]] = []
            for item in pending_gpu_items:
                jid, did = item["job_id"], item["document_id"]
                try:
                    with get_db_cursor(commit=False) as cur:
                        cur.execute(
                            "SELECT filename, file_path FROM documents WHERE id = ? AND workspace_id = ?",
                            (did, workspace_id),
                        )
                        doc_row = cur.fetchone()
                    if not doc_row:
                        raise RuntimeError("Tài liệu không tồn tại trong workspace để gửi AI Worker.")
                    file_path = str(doc_row["file_path"] or "")
                    if not StorageService.is_remote_uri(file_path):
                        raise RuntimeError("Remote AI Worker yêu cầu tệp đã lưu trên Supabase Storage.")
                    dispatch_ready.append({
                        "job_id": jid,
                        "workspace_id": workspace_id,
                        "document_id": did,
                        "filename": str(doc_row["filename"] or "document"),
                        "file_download_url": StorageService.create_signed_download_url(file_path, expires_in=600),
                        "callback_url": f"{app_url}/api/v1/jobs/{jid}/callback" if app_url else "",
                        "enable_cloud_ai": enable_cloud_ai,
                    })
                except Exception as exc:
                    err_msg = sanitize_worker_error(str(exc))
                    with get_db_cursor(commit=True) as cur:
                        cur.execute("""
                            UPDATE jobs SET status = 'failed', stage = 'dispatch_failed',
                                error_message = ?, completed_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                        """, (err_msg, jid))
                        cur.execute("""
                            UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP
                            WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'processing')
                        """, (did, workspace_id))
                    jobs_out.append({"document_id": did, "job_id": jid, "lane": "gpu_batch", "status": "failed"})

            chunk_size = max(1, int(batch_size or 5))
            for idx in range(0, len(dispatch_ready), chunk_size):
                chunk = dispatch_ready[idx : idx + chunk_size]
                # Claim BEFORE dispatching so an early callback cannot be overwritten back to 'processing'.
                with get_db_cursor(commit=True) as cur:
                    for c_item in chunk:
                        cur.execute("""
                            UPDATE jobs
                            SET status = 'processing', attempts = 1, started_at = CURRENT_TIMESTAMP,
                                progress = 15, stage = 'dispatching_batch_to_remote_worker'
                            WHERE id = ? AND status IN ('pending', 'processing')
                        """, (c_item["job_id"],))
                        cur.execute("""
                            UPDATE documents SET status = 'processing', updated_at = CURRENT_TIMESTAMP
                            WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'failed')
                        """, (c_item["document_id"], workspace_id))
                try:
                    dispatch_res = dispatch_extraction_batch(chunk)
                    failed_map = (
                        dispatch_res.get("failed_items")
                        if isinstance(dispatch_res, dict) and isinstance(dispatch_res.get("failed_items"), dict)
                        else {}
                    )
                    with get_db_cursor(commit=True) as cur:
                        for c_item in chunk:
                            jid = c_item["job_id"]
                            did = c_item["document_id"]
                            if jid in failed_map:
                                item_err = sanitize_worker_error(failed_map[jid])
                                cur.execute("""
                                    UPDATE jobs SET status = 'failed', stage = 'dispatch_failed',
                                        error_message = ?, completed_at = CURRENT_TIMESTAMP
                                    WHERE id = ? AND status = 'processing' AND stage = 'dispatching_batch_to_remote_worker'
                                """, (item_err, jid))
                                actual_status = "failed"
                                if cur.rowcount:
                                    cur.execute("""
                                        UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP
                                        WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'processing')
                                    """, (did, workspace_id))
                                else:
                                    cur.execute("SELECT status FROM jobs WHERE id = ?", (jid,))
                                    srow = cur.fetchone()
                                    if srow and srow["status"]:
                                        actual_status = str(srow["status"])
                                jobs_out.append({
                                    "document_id": did,
                                    "job_id": jid,
                                    "lane": "gpu_batch",
                                    "status": actual_status,
                                })
                            else:
                                cur.execute("""
                                    UPDATE jobs
                                    SET stage = 'dispatched_batch_to_remote_worker'
                                    WHERE id = ? AND status = 'processing' AND stage = 'dispatching_batch_to_remote_worker'
                                """, (jid,))
                                actual_status = "processing"
                                if cur.rowcount == 0:
                                    cur.execute("SELECT status FROM jobs WHERE id = ?", (jid,))
                                    srow = cur.fetchone()
                                    if srow and srow["status"]:
                                        actual_status = str(srow["status"])
                                jobs_out.append({
                                    "document_id": did,
                                    "job_id": jid,
                                    "lane": "gpu_batch",
                                    "status": actual_status,
                                })
                                if actual_status == "processing":
                                    queued_gpu_count += 1
                except Exception as exc:
                    err_msg = sanitize_worker_error(str(exc))
                    with get_db_cursor(commit=True) as cur:
                        for c_item in chunk:
                            cur.execute("""
                                UPDATE jobs SET status = 'failed', stage = 'dispatch_failed',
                                    error_message = ?, completed_at = CURRENT_TIMESTAMP
                                WHERE id = ? AND status = 'processing' AND stage = 'dispatching_batch_to_remote_worker'
                            """, (err_msg, c_item["job_id"]))
                            actual_status = "failed"
                            if cur.rowcount:
                                cur.execute("""
                                    UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP
                                    WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'processing')
                                """, (c_item["document_id"], workspace_id))
                            else:
                                cur.execute("SELECT status FROM jobs WHERE id = ?", (c_item["job_id"],))
                                srow = cur.fetchone()
                                if srow and srow["status"]:
                                    actual_status = str(srow["status"])
                            jobs_out.append({
                                "document_id": c_item["document_id"],
                                "job_id": c_item["job_id"],
                                "lane": "gpu_batch",
                                "status": actual_status,
                            })
        else:
            for item in pending_gpu_items:
                jobs_out.append({
                    "document_id": item["document_id"],
                    "job_id": item["job_id"],
                    "lane": "local_queue",
                    "status": "pending",
                })
                queued_gpu_count += 1

        return {
            "enqueued_count": len(jobs_out),
            "fast_lane_done_count": fast_lane_done_count,
            "queued_gpu_count": queued_gpu_count,
            "jobs": jobs_out,
        }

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

            # Claim BEFORE HTTP dispatch so an early callback cannot be overwritten back to 'processing'.
            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    UPDATE jobs
                    SET status = 'processing', attempts = 1, started_at = CURRENT_TIMESTAMP,
                        progress = 15, stage = 'dispatching_to_remote_worker'
                    WHERE id = ? AND status IN ('pending', 'processing')
                """, (job_id,))
                cur.execute("""
                    UPDATE documents SET status = 'processing', updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'failed')
                """, (document_id, workspace_id))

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
                    SET stage = 'dispatched_to_remote_worker'
                    WHERE id = ? AND status = 'processing' AND stage = 'dispatching_to_remote_worker'
                """, (job_id,))

        except Exception as exc:
            err_msg = sanitize_worker_error(str(exc))
            logger.error("Remote dispatch failed for job %s: %s", job_id, err_msg)
            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    UPDATE jobs
                    SET status = 'failed', stage = 'dispatch_failed', error_message = ?, completed_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND status IN ('pending', 'processing')
                      AND (stage = 'queued' OR stage = 'dispatching_to_remote_worker')
                """, (err_msg, job_id))
                if cur.rowcount:
                    cur.execute("""
                        UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP
                        WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'processing', 'failed')
                    """, (document_id, workspace_id))

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Fetch job status without exposing internal stack traces."""
        self._maybe_recover_stale_remote_jobs()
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
            ws_id = job.get("workspace_id")
            if not ws_id:
                with get_db_cursor(commit=False) as cur:
                    cur.execute("SELECT workspace_id FROM jobs WHERE id = ?", (job_id,))
                    jrow = cur.fetchone()
                    ws_id = jrow["workspace_id"] if jrow else None
            attempts = job["attempts"] + 1

            # Mark as processing
            with get_db_cursor(commit=True) as cur:
                cur.execute("""
                    UPDATE jobs 
                    SET status = 'processing', attempts = ?, started_at = CURRENT_TIMESTAMP, progress = 10, stage = 'starting'
                    WHERE id = ?
                """, (attempts, job_id))
                if ws_id:
                    cur.execute("""
                        UPDATE documents SET status = 'processing', updated_at = CURRENT_TIMESTAMP
                        WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'failed')
                    """, (doc_id, ws_id))
                else:
                    cur.execute("""
                        UPDATE documents SET status = 'processing', updated_at = CURRENT_TIMESTAMP
                        WHERE id = ? AND status IN ('uploaded', 'queued', 'failed')
                    """, (doc_id,))

            try:
                # Lazy import orchestrator to prevent circular imports
                import inspect
                from src.pipeline.orchestrator import PipelineOrchestrator
                run_fn = PipelineOrchestrator.run_pipeline_for_job
                if ws_id and "workspace_id" in inspect.signature(run_fn).parameters:
                    run_fn(job_id, doc_id, self.update_progress, workspace_id=ws_id)
                else:
                    run_fn(job_id, doc_id, self.update_progress)

                with get_db_cursor(commit=True) as cur:
                    cur.execute("""
                        UPDATE jobs 
                        SET status = 'done', progress = 100, stage = 'completed', completed_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                    """, (job_id,))
                    # The orchestrator owns the domain status (needs_review for
                    # financial records, extracted for knowledge prose).
                    if ws_id:
                        cur.execute("""
                            UPDATE documents SET status = 'extracted', updated_at = CURRENT_TIMESTAMP
                            WHERE id = ? AND workspace_id = ? AND status = 'processing'
                        """, (doc_id, ws_id))
                    else:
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
                        if ws_id:
                            cur.execute("""
                                UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP
                                WHERE id = ? AND workspace_id = ? AND status IN ('uploaded', 'queued', 'processing', 'failed')
                            """, (doc_id, ws_id))
                        else:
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
