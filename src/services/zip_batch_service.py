# -*- coding: utf-8 -*-
"""
ZIP Batch Service — Safe archive unpacking & high-speed batch ingestion.

Security defenses:
- Outer archive size limit (<= 25 MB) and ZIP magic-byte verification.
- Per-entry & cumulative uncompressed size guard (<= 100 MB) and compression ratio guard (<= 50x)
  checked BEFORE decompressing entry payload bytes (zip-bomb defense).
- Strict Zip-Slip / path-traversal / drive-letter / null-byte rejection.
- Per-entry extension whitelist (`xml`, `pdf`, `png`, `jpg`, `jpeg`), magic-byte validation,
  and XML XXE defense delegated to `StorageService.validate_file`.
"""
from __future__ import annotations

import io
import logging
import os
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.database import get_db_cursor
from src.services.document_service import DocumentService
from src.services.storage import MAX_FILE_SIZE_BYTES, StorageError, StorageService

logger = logging.getLogger("invoice_api.zip_batch")

MAX_ZIP_FILES = 50
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_ZIP_COMPRESSION_RATIO = 50.0
ZIP_ALLOWED_INNER_EXTENSIONS = {"xml", "pdf", "png", "jpg", "jpeg"}


class ZipBatchError(Exception):
    """Structured error raised when a ZIP archive fails batch safety checks."""

    def __init__(self, message: str, code: str = "ZIP_BATCH_ERROR", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class ZipBatchService:
    """Safely unpacks ZIP archives and routes entries through Fast-Lane + GPU Batch Worker."""

    @staticmethod
    def _is_unsafe_zip_path(raw_name: str) -> bool:
        if not raw_name or "\x00" in raw_name:
            return True
        if raw_name.startswith(("/", "\\")):
            return True
        normalized = raw_name.replace("\\", "/")
        parts = normalized.split("/")
        if any(p == ".." for p in parts):
            return True
        if ":" in parts[0]:
            return True
        return False

    @classmethod
    def extract_safe_entries(
        cls,
        zip_bytes: bytes,
        *,
        max_files: int = MAX_ZIP_FILES,
    ) -> Tuple[List[Tuple[str, bytes]], List[Dict[str, Any]]]:
        """Validate and unpack safe document entries from raw ZIP bytes."""
        if not zip_bytes:
            raise ZipBatchError("Tệp ZIP rỗng (0 bytes).", code="EMPTY_ZIP", status_code=400)
        if len(zip_bytes) > MAX_FILE_SIZE_BYTES:
            max_mb = MAX_FILE_SIZE_BYTES // (1024 * 1024)
            raise ZipBatchError(
                f"Tệp ZIP vượt quá giới hạn cho phép ({max_mb} MB).",
                code="ZIP_TOO_LARGE",
                status_code=400,
            )
        if not zip_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            raise ZipBatchError(
                "Nội dung không phải tệp nén ZIP hợp lệ.",
                code="INVALID_ZIP_MAGIC",
                status_code=400,
            )

        valid_entries: List[Tuple[str, bytes]] = []
        skipped_entries: List[Dict[str, Any]] = []
        meta_total_uncompressed = 0
        actual_total_uncompressed = 0
        candidate_infos: List[Tuple[zipfile.ZipInfo, str, str]] = []
        candidate_file_count = 0
        used_names: set[str] = set()

        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                # Pass 1: Metadata pre-check on ALL entries before reading any payload bytes.
                for info in zf.infolist():
                    orig_name = getattr(info, "orig_filename", None) or ""
                    raw_name = info.filename or ""
                    if "\x00" in orig_name or "\x00" in raw_name:
                        display_name = (orig_name or raw_name).split("\x00", 1)[0]
                        skipped_entries.append({
                            "filename": Path(display_name.replace("\\", "/")).name or "unsafe_entry",
                            "code": "UNSAFE_PATH",
                            "message": "Bỏ qua đường dẫn chứa ký tự NUL không an toàn.",
                        })
                        continue

                    if info.is_dir() or raw_name.endswith("/"):
                        continue

                    normalized = raw_name.replace("\\", "/")
                    base_name = Path(normalized).name
                    if normalized.startswith("__MACOSX/") or "/__MACOSX/" in normalized or base_name.startswith("._"):
                        continue

                    candidate_file_count += 1
                    if candidate_file_count > max_files:
                        raise ZipBatchError(
                            f"Tệp ZIP vượt quá giới hạn tối đa {max_files} tệp bên trong.",
                            code="TOO_MANY_FILES",
                            status_code=400,
                        )

                    if cls._is_unsafe_zip_path(orig_name or raw_name) or cls._is_unsafe_zip_path(raw_name):
                        skipped_entries.append({
                            "filename": base_name or raw_name,
                            "code": "UNSAFE_PATH",
                            "message": "Bỏ qua đường dẫn không an toàn (Zip-Slip).",
                        })
                        continue

                    # Reject POSIX symlinks encoded in external_attr.
                    if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                        skipped_entries.append({
                            "filename": base_name or raw_name,
                            "code": "UNSAFE_SYMLINK",
                            "message": "Bỏ qua liên kết tượng trưng (symlink) trong tệp ZIP.",
                        })
                        continue

                    # Reject encrypted entries explicitly instead of letting zipfile raise RuntimeError (500).
                    if info.flag_bits & 0x1:
                        raise ZipBatchError(
                            f"Tệp '{base_name}' bên trong ZIP được mã hóa mật khẩu, không được hỗ trợ.",
                            code="ENCRYPTED_ZIP_ENTRY",
                            status_code=400,
                        )

                    if info.file_size > MAX_FILE_SIZE_BYTES:
                        raise ZipBatchError(
                            f"Tệp '{base_name}' bên trong ZIP vượt quá giới hạn 25 MB.",
                            code="ZIP_BOMB_DETECTED",
                            status_code=400,
                        )
                    meta_total_uncompressed += info.file_size
                    if meta_total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                        raise ZipBatchError(
                            "Phát hiện nguy cơ Zip-bomb: tổng dung lượng giải nén vượt quá 100 MB.",
                            code="ZIP_BOMB_DETECTED",
                            status_code=400,
                        )
                    if info.file_size > 0:
                        ratio = info.file_size / max(1, info.compress_size)
                        if ratio > MAX_ZIP_COMPRESSION_RATIO:
                            raise ZipBatchError(
                                f"Phát hiện nguy cơ Zip-bomb: tỷ lệ nén bất thường ({ratio:.1f}x).",
                                code="ZIP_BOMB_DETECTED",
                                status_code=400,
                            )

                    clean_name = StorageService.sanitize_filename(base_name)
                    if "." not in clean_name:
                        skipped_entries.append({
                            "filename": clean_name,
                            "code": "UNSUPPORTED_TYPE",
                            "message": "Tệp thiếu phần mở rộng hợp lệ.",
                        })
                        continue
                    ext = clean_name.rsplit(".", 1)[-1].lower().strip()
                    if ext not in ZIP_ALLOWED_INNER_EXTENSIONS:
                        skipped_entries.append({
                            "filename": clean_name,
                            "code": "UNSUPPORTED_TYPE",
                            "message": f"Định dạng '.{ext}' không được hỗ trợ trong lô ZIP.",
                        })
                        continue

                    candidate_infos.append((info, clean_name, ext))

                # Pass 2: Streaming decompression with cumulative actual-byte & ratio enforcement.
                chunk_size = 64 * 1024
                for info, clean_name, ext in candidate_infos:
                    buf = io.BytesIO()
                    entry_len = 0
                    with zf.open(info, "r") as member:
                        while True:
                            chunk = member.read(chunk_size)
                            if not chunk:
                                break
                            entry_len += len(chunk)
                            actual_total_uncompressed += len(chunk)
                            if entry_len > MAX_FILE_SIZE_BYTES:
                                raise ZipBatchError(
                                    f"Tệp '{clean_name}' sau giải nén vượt quá giới hạn 25 MB.",
                                    code="ZIP_BOMB_DETECTED",
                                    status_code=400,
                                )
                            if actual_total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                                raise ZipBatchError(
                                    "Phát hiện nguy cơ Zip-bomb: tổng dung lượng giải nén thực tế vượt quá 100 MB.",
                                    code="ZIP_BOMB_DETECTED",
                                    status_code=400,
                                )
                            buf.write(chunk)
                    entry_bytes = buf.getvalue()
                    if entry_len > 0:
                        actual_ratio = entry_len / max(1, info.compress_size)
                        if actual_ratio > MAX_ZIP_COMPRESSION_RATIO:
                            raise ZipBatchError(
                                f"Phát hiện nguy cơ Zip-bomb: tỷ lệ giải nén thực tế bất thường ({actual_ratio:.1f}x).",
                                code="ZIP_BOMB_DETECTED",
                                status_code=400,
                            )

                    try:
                        StorageService.validate_file(clean_name, entry_bytes)
                    except StorageError as exc:
                        skipped_entries.append({
                            "filename": clean_name,
                            "code": "INVALID_FILE",
                            "message": str(exc),
                        })
                        continue

                    # Deduplicate normalized filenames so distinct files (including pre-suffixed ones) never collide.
                    unique_name = clean_name
                    if unique_name.lower() in used_names:
                        stem, dot_ext = clean_name.rsplit(".", 1)
                        suffix = 2
                        while f"{stem}_{suffix}.{dot_ext}".lower() in used_names:
                            suffix += 1
                        unique_name = f"{stem}_{suffix}.{dot_ext}"
                    used_names.add(unique_name.lower())

                    valid_entries.append((unique_name, entry_bytes))
        except zipfile.BadZipFile as exc:
            raise ZipBatchError("Tệp ZIP bị hỏng hoặc không thể đọc.", code="CORRUPT_ZIP", status_code=400) from exc
        except RuntimeError as exc:
            raise ZipBatchError(
                f"Không thể giải nén tệp ZIP an toàn: {exc}",
                code="UNSUPPORTED_ZIP_ENTRY",
                status_code=400,
            ) from exc

        if not valid_entries:
            raise ZipBatchError(
                "Tệp ZIP không chứa chứng từ hợp lệ nào.",
                code="EMPTY_VALID_ZIP",
                status_code=400,
            )

        return valid_entries, skipped_entries

    @classmethod
    def ingest_zip_bytes(
        cls,
        workspace_id: str,
        user_id: str,
        zip_bytes: bytes,
        *,
        folder_id: Optional[str] = None,
        category_hint: str = "auto",
        auto_extract: bool = True,
        max_files: int = MAX_ZIP_FILES,
        max_sync_fast_lane: Optional[int] = None,
        sync_budget_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Unpack a ZIP archive into workspace documents and trigger Fast-Lane + GPU batch extraction."""
        from src.jobs.queue import PersistentJobQueue

        t0 = time.perf_counter()
        is_serverless = os.getenv("VERCEL") == "1" or os.getenv("VNEXTRACT_SERVERLESS") == "1"
        effective_sync_cap = max_sync_fast_lane
        if effective_sync_cap is None and is_serverless:
            effective_sync_cap = 5
        effective_sync_budget_s = sync_budget_s
        if effective_sync_budget_s is None and is_serverless:
            effective_sync_budget_s = 12.0
        if folder_id:
            with get_db_cursor(commit=False) as cur:
                cur.execute(
                    "SELECT 1 FROM folders WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL",
                    (folder_id, workspace_id),
                )
                if not cur.fetchone():
                    raise ZipBatchError(
                        "Thư mục đích không tồn tại hoặc không thuộc workspace hiện tại.",
                        code="FORBIDDEN_FOLDER",
                        status_code=403,
                    )

        valid_entries, skipped_entries = cls.extract_safe_entries(zip_bytes, max_files=max_files)

        documents: List[Dict[str, Any]] = []
        doc_ids: List[str] = []
        dedup_count = 0

        preuploaded: Optional[List[Tuple[str, bytes, str, str, str]]] = None
        if StorageService.is_supabase_storage() and len(valid_entries) > 1:
            def _save_remote(item: Tuple[str, bytes]) -> Tuple[str, bytes, str, str, str]:
                cname, cbytes = item
                rel_path, sha256, ext, _cas_dup = StorageService.save_file(workspace_id, cname, cbytes)
                return cname, cbytes, rel_path, sha256, ext

            with ThreadPoolExecutor(max_workers=min(4, len(valid_entries))) as pool:
                preuploaded = list(pool.map(_save_remote, valid_entries))

        if preuploaded is not None:
            for clean_name, entry_bytes, rel_path, sha256, ext in preuploaded:
                doc_type = "invoice_xml_hddt" if ext == "xml" else ("invoice_pdf_digital" if ext == "pdf" else "invoice_image")
                doc_row, is_dup = DocumentService.register_preuploaded_document(
                    workspace_id=workspace_id,
                    filename=clean_name,
                    storage_uri=rel_path,
                    sha256=sha256,
                    file_size=len(entry_bytes),
                    ext=ext,
                    folder_id=folder_id,
                    doc_type=doc_type,
                )
                doc_row["is_duplicate"] = bool(is_dup)
                doc_status = doc_row.get("status")
                if is_dup:
                    dedup_count += 1
                    with get_db_cursor(commit=False) as cur:
                        cur.execute(
                            "SELECT status FROM documents WHERE id = ? AND workspace_id = ?",
                            (doc_row["id"], workspace_id),
                        )
                        srow = cur.fetchone()
                        if srow and srow["status"]:
                            doc_status = srow["status"]
                            doc_row["status"] = doc_status
                documents.append(doc_row)
                if doc_status not in ("approved", "exported"):
                    doc_ids.append(doc_row["id"])
        else:
            for clean_name, entry_bytes in valid_entries:
                ext = clean_name.rsplit(".", 1)[-1].lower()
                doc_type = "invoice_xml_hddt" if ext == "xml" else ("invoice_pdf_digital" if ext == "pdf" else "invoice_image")
                doc_row, is_dup = DocumentService.create_or_reference_document(
                    workspace_id=workspace_id,
                    filename=clean_name,
                    file_bytes=entry_bytes,
                    folder_id=folder_id,
                    doc_type=doc_type,
                )
                doc_row["is_duplicate"] = bool(is_dup)
                doc_status = doc_row.get("status")
                if is_dup:
                    dedup_count += 1
                    with get_db_cursor(commit=False) as cur:
                        cur.execute(
                            "SELECT status FROM documents WHERE id = ? AND workspace_id = ?",
                            (doc_row["id"], workspace_id),
                        )
                        srow = cur.fetchone()
                        if srow and srow["status"]:
                            doc_status = srow["status"]
                            doc_row["status"] = doc_status
                documents.append(doc_row)
                if doc_status not in ("approved", "exported"):
                    doc_ids.append(doc_row["id"])

        jobs_summary: Dict[str, Any] = {
            "jobs": [],
            "fast_lane_done_count": 0,
            "queued_gpu_count": 0,
        }
        sync_doc_ids = doc_ids
        if effective_sync_cap is not None:
            if effective_sync_budget_s is not None and (time.perf_counter() - t0) > effective_sync_budget_s:
                sync_doc_ids = []
            else:
                sync_doc_ids = doc_ids[: max(0, int(effective_sync_cap))]
        deferred_extract_count = max(0, len(doc_ids) - len(sync_doc_ids))
        if auto_extract and sync_doc_ids:
            queue = PersistentJobQueue()
            jobs_summary = queue.submit_batch_jobs(workspace_id, sync_doc_ids)

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "uploaded_count": len(documents),
            "dedup_count": dedup_count,
            "fast_lane_done_count": int(jobs_summary.get("fast_lane_done_count") or 0),
            "queued_gpu_count": int(jobs_summary.get("queued_gpu_count") or 0),
            "deferred_extract_count": deferred_extract_count if auto_extract else 0,
            "skipped_count": len(skipped_entries),
            "documents": documents,
            "jobs": jobs_summary.get("jobs") or [],
            "skipped_entries": skipped_entries,
            "elapsed_ms": elapsed_ms,
        }
