# -*- coding: utf-8 -*-
"""
Guest Quick-Scan Service — CamScanner-style free try-before-login with strict
tenant separation, HMAC-signed cookie identity (production secret required),
dual-locked daily IP/session quota protection, per-scan isolated temp files,
24-hour TTL cleanup, and idempotent retry-safe workspace claim transfer.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from src.database import begin_write_lock, get_db_cursor, is_postgres
from src.services.document_service import DocumentService
from src.services.storage import (
    StorageError,
    StorageService,
    _active_storage_dir,
    get_supabase_bucket,
    is_supabase_storage,
)
from src.services.workspace_service import WorkspaceService

logger = logging.getLogger("invoice_api.guest_scan")

GUEST_COOKIE_NAME = "vninvoice_guest"
GUEST_TTL_HOURS = 24
GUEST_MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB per quick-scan file
GUEST_DAILY_IMAGE_LIMIT = 5
GUEST_DAILY_FAST_LANE_LIMIT = 15
GUEST_ALLOWED_EXTENSIONS = {"xml", "pdf", "png", "jpg", "jpeg"}
GUEST_REMOTE_TIMEOUT_SECONDS = 180
_DEV_FALLBACK_SECRET = "vnextract-guest-dev-fallback-key"

_last_purge_mono = 0.0


class _ClaimOwnershipLost(Exception):
    """Internal signal to roll back extraction persistence when claim ownership changed."""


class GuestScanError(Exception):
    """Structured error raised by GuestQuickScan operations."""

    def __init__(self, message: str, code: str = "GUEST_SCAN_ERROR", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def resolve_guest_signing_secret(app_secret: str = "") -> str:
    """Resolve HMAC signing secret; production strictly requires dedicated GUEST_SIGNING_SECRET."""
    guest_secret = os.getenv("GUEST_SIGNING_SECRET", "").strip()
    is_prod = os.getenv("VNEXTRACT_ENV", "").strip().lower() == "production"
    if is_prod:
        if not guest_secret or guest_secret == _DEV_FALLBACK_SECRET:
            raise GuestScanError(
                "Production bắt buộc cấu hình GUEST_SIGNING_SECRET riêng biệt.",
                code="GUEST_CONFIG_ERROR",
                status_code=503,
            )
        return guest_secret
    if guest_secret:
        return guest_secret
    flask_secret = os.getenv("FLASK_SECRET_KEY", "").strip()
    if flask_secret:
        return flask_secret
    fallback = str(app_secret or "").strip()
    return fallback if fallback else _DEV_FALLBACK_SECRET


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc)
    if is_postgres():
        return utc_dt.isoformat(timespec="seconds")
    return utc_dt.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")


def _refund_quota_in_tx(
    cur: Any,
    guest_session_id: str,
    ip_hash: str,
    daily_date: str,
    *,
    is_image_lane: bool,
) -> None:
    """Decrement session and IP daily quota counters inside the caller's transaction (clamped at 0)."""
    col = "image_scans_used" if is_image_lane else "fast_lane_scans_used"
    cur.execute(
        f"""
        UPDATE guest_sessions
        SET {col} = CASE WHEN {col} > 0 THEN {col} - 1 ELSE 0 END,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND daily_date = ?
        """,
        (guest_session_id, daily_date),
    )
    cur.execute(
        f"""
        UPDATE guest_ip_quotas
        SET {col} = CASE WHEN {col} > 0 THEN {col} - 1 ELSE 0 END,
            updated_at = CURRENT_TIMESTAMP
        WHERE ip_hash = ? AND daily_date = ?
        """,
        (ip_hash, daily_date),
    )


def _parse_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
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
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _today_utc() -> str:
    return _utc_now().strftime("%Y-%m-%d")


def _validate_secret(secret: str) -> bytes:
    clean = (secret or "").strip()
    if not clean:
        raise GuestScanError("Thiếu khóa ký phiên khách.", code="GUEST_CONFIG_ERROR", status_code=503)
    return clean.encode("utf-8")


def sign_guest_token(guest_session_id: str, exp_ts: int, secret: str) -> str:
    """Create HMAC-SHA256 signed guest session cookie token."""
    payload = {"sid": str(guest_session_id), "exp": int(exp_ts)}
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(_validate_secret(secret), raw.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def verify_guest_token(token: Optional[str], secret: str, *, now_ts: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Verify HMAC signature and expiry of a guest session token. Returns None if invalid/expired."""
    if not token or not isinstance(token, str) or "." not in token:
        return None
    try:
        key = _validate_secret(secret)
        raw, sig = token.rsplit(".", 1)
        expected = hmac.new(key, raw.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8"))
        sid = str(payload.get("sid") or "").strip()
        exp = int(payload.get("exp") or 0)
        current = int(now_ts if now_ts is not None else time.time())
        if not sid.startswith("gst_") or exp <= current:
            return None
        return {"sid": sid, "exp": exp}
    except Exception:
        return None


def hash_client_ip(ip_addr: str, secret: str) -> str:
    """Keyed SHA-256 hash of client IP (never stores raw IP addresses)."""
    clean_ip = (ip_addr or "unknown").strip()
    return hmac.new(_validate_secret(secret), f"ip:{clean_ip}".encode("utf-8"), hashlib.sha256).hexdigest()


def _build_guest_storage_uri(guest_session_id: str, scan_id: str, ext: str) -> str:
    """Compute the deterministic guest storage URI before attempting any write (R9-01)."""
    clean_ext = ext.lower().lstrip(".")
    obj_path = f"guest/{guest_session_id}/{scan_id}.{clean_ext}"
    if is_supabase_storage():
        bucket = get_supabase_bucket()
        return f"supabase://{bucket}/{obj_path}"
    storage_root = _active_storage_dir().resolve()
    target = (storage_root / obj_path).resolve()
    target.relative_to((storage_root / "guest").resolve())
    return str(target.relative_to(storage_root.parent))


def _save_guest_object(guest_session_id: str, scan_id: str, ext: str, file_bytes: bytes) -> str:
    """Persist temporary guest file under per-scan isolated path `guest/<sid>/<scan_id>.<ext>`."""
    clean_ext = ext.lower().lstrip(".")
    obj_path = f"guest/{guest_session_id}/{scan_id}.{clean_ext}"
    if is_supabase_storage():
        bucket = get_supabase_bucket()
        return StorageService.upload_object(
            bucket,
            obj_path,
            file_bytes,
            content_type=StorageService.guess_mime_type(clean_ext),
        )
    storage_root = _active_storage_dir().resolve()
    target = (storage_root / obj_path).resolve()
    target.relative_to((storage_root / "guest").resolve())
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(file_bytes)
    return str(target.relative_to(storage_root.parent))


def _read_guest_object(storage_uri: str, max_bytes: int = GUEST_MAX_FILE_BYTES) -> bytes:
    """Safely read a temporary object strictly inside the `guest/` namespace."""
    if not storage_uri:
        raise GuestScanError("Thiếu đường dẫn tệp tạm.", code="MISSING_GUEST_FILE", status_code=404)
    if StorageService.is_remote_uri(storage_uri):
        _, obj_path = StorageService.parse_supabase_uri(storage_uri)
        if not obj_path.startswith("guest/"):
            raise GuestScanError("Đường dẫn tệp khách không hợp lệ.", code="FORBIDDEN", status_code=403)
        return StorageService.download_object(storage_uri, max_bytes=max_bytes)
    storage_root = _active_storage_dir().resolve()
    guest_root = (storage_root / "guest").resolve()
    target = (storage_root.parent / storage_uri).resolve()
    target.relative_to(guest_root)
    if not target.is_file():
        raise GuestScanError("Tệp quét tạm không còn tồn tại.", code="MISSING_GUEST_FILE", status_code=404)
    data = target.read_bytes()
    if len(data) > max_bytes:
        raise GuestScanError("Kích thước tệp vượt giới hạn.", code="FILE_TOO_LARGE", status_code=400)
    return data


def _delete_guest_object(storage_uri: str) -> bool:
    """Safely delete a temporary object strictly inside the `guest/` namespace.

    Returns True if deleted or already absent; False on namespace violation or I/O/remote error.
    """
    if not storage_uri:
        return True
    try:
        if StorageService.is_remote_uri(storage_uri):
            _, obj_path = StorageService.parse_supabase_uri(storage_uri)
            if not obj_path.startswith("guest/"):
                return False
            return bool(StorageService.delete_object(storage_uri))
        storage_root = _active_storage_dir().resolve()
        guest_root = (storage_root / "guest").resolve()
        target = (storage_root.parent / storage_uri).resolve()
        target.relative_to(guest_root)
        if not target.exists():
            return True
        if target.is_file():
            target.unlink()
            return True
        return False
    except Exception:
        return False


def _extract_page_count(ext_data: Dict[str, Any]) -> int:
    try:
        raw_val = ext_data.get("raw_json")
        if raw_val:
            parsed = json.loads(raw_val) if isinstance(raw_val, str) else raw_val
            if isinstance(parsed, dict) and parsed.get("pages"):
                return max(1, int(parsed["pages"]))
    except Exception:
        pass
    return 1


class GuestScanService:
    """Stateless-friendly Guest Quick-Scan lifecycle and workspace claim service."""

    @classmethod
    def _ensure_session_row(cls, sid: str, ip_hash: str, daily_date: str, expires_at_str: str) -> None:
        with get_db_cursor(commit=True) as cur:
            cur.execute("SELECT id FROM guest_sessions WHERE id = ?", (sid,))
            if not cur.fetchone():
                cur.execute(
                    """
                    INSERT INTO guest_sessions (id, ip_hash, daily_date, image_scans_used, fast_lane_scans_used, expires_at)
                    VALUES (?, ?, ?, 0, 0, ?)
                    """,
                    (sid, ip_hash, daily_date, expires_at_str),
                )

    @classmethod
    def get_or_create_session(
        cls,
        guest_token: Optional[str],
        ip_addr: str,
        secret: str,
    ) -> Tuple[str, str, int]:
        """Resolve existing valid unclaimed guest session or mint a new one."""
        now_dt = _utc_now()
        now_ts = int(now_dt.timestamp())
        daily_date = now_dt.strftime("%Y-%m-%d")
        ip_hash = hash_client_ip(ip_addr, secret)

        verified = verify_guest_token(guest_token, secret, now_ts=now_ts)
        if verified:
            sid = verified["sid"]
            exp_ts = verified["exp"]
            with get_db_cursor(commit=False) as cur:
                cur.execute(
                    "SELECT id, expires_at, claimed_by_user_id FROM guest_sessions WHERE id = ?",
                    (sid,),
                )
                row = cur.fetchone()
            if row and row["claimed_by_user_id"] is None:
                exp_dt = _parse_utc(row["expires_at"])
                if exp_dt and exp_dt > now_dt:
                    return sid, str(guest_token), exp_ts

        sid = f"gst_{uuid.uuid4().hex[:16]}"
        exp_dt = now_dt + timedelta(hours=GUEST_TTL_HOURS)
        exp_ts = int(exp_dt.timestamp())
        signed = sign_guest_token(sid, exp_ts, secret)
        cls._ensure_session_row(sid, ip_hash, daily_date, _format_utc(exp_dt))
        return sid, signed, exp_ts

    @classmethod
    def get_quota_status(cls, guest_session_id: str, ip_addr: str, secret: str) -> Dict[str, Any]:
        """Return remaining daily image & fast-lane quota for session + IP hash."""
        daily_date = _today_utc()
        ip_hash = hash_client_ip(ip_addr, secret)
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT image_scans_used, fast_lane_scans_used, daily_date, expires_at FROM guest_sessions WHERE id = ?",
                (guest_session_id,),
            )
            sess_row = cur.fetchone()
            cur.execute(
                """
                SELECT image_scans_used, fast_lane_scans_used
                FROM guest_ip_quotas
                WHERE ip_hash = ? AND daily_date = ?
                """,
                (ip_hash, daily_date),
            )
            ip_row = cur.fetchone()

        sess_img = int(sess_row["image_scans_used"]) if sess_row and str(sess_row["daily_date"]) == daily_date else 0
        sess_fl = int(sess_row["fast_lane_scans_used"]) if sess_row and str(sess_row["daily_date"]) == daily_date else 0
        ip_img = int(ip_row["image_scans_used"]) if ip_row else 0
        ip_fl = int(ip_row["fast_lane_scans_used"]) if ip_row else 0

        img_used = max(sess_img, ip_img)
        fl_used = max(sess_fl, ip_fl)
        expires_at = str(sess_row["expires_at"]) if sess_row else _format_utc(_utc_now() + timedelta(hours=GUEST_TTL_HOURS))
        return {
            "guest_session_id": guest_session_id,
            "daily_date": daily_date,
            "image_used": img_used,
            "image_limit": GUEST_DAILY_IMAGE_LIMIT,
            "image_remaining": max(0, GUEST_DAILY_IMAGE_LIMIT - img_used),
            "fast_lane_used": fl_used,
            "fast_lane_limit": GUEST_DAILY_FAST_LANE_LIMIT,
            "fast_lane_remaining": max(0, GUEST_DAILY_FAST_LANE_LIMIT - fl_used),
            "expires_at": expires_at,
        }

    @classmethod
    def _reserve_quota(cls, guest_session_id: str, ip_hash: str, is_image_lane: bool) -> Dict[str, Any]:
        """Atomically check and increment BOTH session and IP daily quotas under deterministic locks."""
        for attempt in range(2):
            daily_date = _today_utc()
            rolled_over = False

            with get_db_cursor(commit=True) as cur:
                # Deterministic lock ordering on Postgres; single BEGIN IMMEDIATE on SQLite.
                lock_keys = sorted([f"guest_ip:{ip_hash}:{daily_date}", f"guest_sess:{guest_session_id}:{daily_date}"])
                if is_postgres():
                    for lk in lock_keys:
                        begin_write_lock(cur, lock_key=lk)
                else:
                    begin_write_lock(cur, lock_key=lock_keys[0])

                # R8-02: Evaluate current UTC time AFTER acquiring locks; retry once if UTC day rolled over.
                now_dt = _utc_now()
                current_daily_date = now_dt.strftime("%Y-%m-%d")
                if current_daily_date != daily_date and attempt == 0:
                    rolled_over = True
                else:
                    daily_date = current_daily_date
                    cur.execute(
                        "SELECT id, daily_date, image_scans_used, fast_lane_scans_used, claimed_by_user_id, expires_at FROM guest_sessions WHERE id = ?",
                        (guest_session_id,),
                    )
                    sess_row = cur.fetchone()
                    if not sess_row:
                        # R7-01: Never recreate a purged/missing session inside _reserve_quota; only get_or_create_session() creates sessions.
                        raise GuestScanError("Phiên khách đã hết hạn hoặc không tồn tại.", code="GUEST_SESSION_EXPIRED", status_code=410)
                    if sess_row["claimed_by_user_id"] is not None:
                        raise GuestScanError("Phiên khách đã được chuyển vào workspace.", code="GUEST_SESSION_CLAIMED", status_code=409)
                    sess_exp = _parse_utc(sess_row["expires_at"])
                    if sess_exp is not None and sess_exp <= now_dt:
                        raise GuestScanError("Phiên khách đã hết hạn.", code="GUEST_SESSION_EXPIRED", status_code=410)
                    if str(sess_row["daily_date"]) != daily_date:
                        cur.execute(
                            """
                            UPDATE guest_sessions
                            SET daily_date = ?, image_scans_used = 0, fast_lane_scans_used = 0, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (daily_date, guest_session_id),
                        )
                        sess_img, sess_fl = 0, 0
                    else:
                        sess_img = int(sess_row["image_scans_used"] or 0)
                        sess_fl = int(sess_row["fast_lane_scans_used"] or 0)

                    cur.execute(
                        """
                        SELECT image_scans_used, fast_lane_scans_used
                        FROM guest_ip_quotas
                        WHERE ip_hash = ? AND daily_date = ?
                        """,
                        (ip_hash, daily_date),
                    )
                    ip_row = cur.fetchone()
                    ip_img = int(ip_row["image_scans_used"]) if ip_row else 0
                    ip_fl = int(ip_row["fast_lane_scans_used"]) if ip_row else 0

                    if is_image_lane:
                        if max(sess_img, ip_img) >= GUEST_DAILY_IMAGE_LIMIT:
                            raise GuestScanError(
                                f"Bạn đã hết lượt quét ảnh miễn phí hôm nay ({GUEST_DAILY_IMAGE_LIMIT} ảnh/ngày). Hãy đăng nhập để tiếp tục không giới hạn.",
                                code="GUEST_QUOTA_EXCEEDED",
                                status_code=429,
                            )
                        cur.execute(
                            """
                            UPDATE guest_sessions
                            SET image_scans_used = image_scans_used + 1, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (guest_session_id,),
                        )
                        cur.execute(
                            """
                            INSERT INTO guest_ip_quotas (ip_hash, daily_date, image_scans_used, fast_lane_scans_used, updated_at)
                            VALUES (?, ?, 1, 0, CURRENT_TIMESTAMP)
                            ON CONFLICT(ip_hash, daily_date) DO UPDATE SET
                                image_scans_used = guest_ip_quotas.image_scans_used + 1,
                                updated_at = CURRENT_TIMESTAMP
                            """,
                            (ip_hash, daily_date),
                        )
                    else:
                        if max(sess_fl, ip_fl) >= GUEST_DAILY_FAST_LANE_LIMIT:
                            raise GuestScanError(
                                f"Bạn đã hết lượt đọc nhanh XML/PDF miễn phí hôm nay ({GUEST_DAILY_FAST_LANE_LIMIT} tệp/ngày). Hãy đăng nhập để tiếp tục.",
                                code="GUEST_QUOTA_EXCEEDED",
                                status_code=429,
                            )
                        cur.execute(
                            """
                            UPDATE guest_sessions
                            SET fast_lane_scans_used = fast_lane_scans_used + 1, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (guest_session_id,),
                        )
                        cur.execute(
                            """
                            INSERT INTO guest_ip_quotas (ip_hash, daily_date, image_scans_used, fast_lane_scans_used, updated_at)
                            VALUES (?, ?, 0, 1, CURRENT_TIMESTAMP)
                            ON CONFLICT(ip_hash, daily_date) DO UPDATE SET
                                fast_lane_scans_used = guest_ip_quotas.fast_lane_scans_used + 1,
                                updated_at = CURRENT_TIMESTAMP
                            """,
                            (ip_hash, daily_date),
                        )

            if not rolled_over:
                return {"daily_date": daily_date, "lane": "image" if is_image_lane else "fast_lane"}

        return {"daily_date": daily_date, "lane": "image" if is_image_lane else "fast_lane"}

    @staticmethod
    def _extract_fast_digital_pdf(filename: str, file_bytes: bytes) -> Dict[str, Any]:
        """Extract digital PDF invoice without importing heavy ML frameworks."""
        from src.pipeline.orchestrator import _safe_cast_to_numeric
        from src.pipeline.pdf_fastpath import extract_digital_pdf_pages
        from src.rules.column_table_extractor import ColumnTableExtractor
        from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner

        pages = extract_digital_pdf_pages(file_bytes)
        if not pages:
            raise GuestScanError("Không đọc được nội dung văn bản từ tệp PDF.", code="PDF_READ_FAILED", status_code=400)

        all_words, all_boxes, all_confs = [], [], []
        line_items: List[Dict[str, Any]] = []
        for p_idx, (p_words, p_boxes) in enumerate(pages, start=1):
            p_confs = [0.95] * len(p_words)
            if p_idx == 1:
                all_words, all_boxes, all_confs = p_words, p_boxes, p_confs
            for it in ColumnTableExtractor.extract_items(p_words, p_boxes, p_confs):
                def _val(field_obj):
                    return field_obj.get("value") if isinstance(field_obj, dict) else field_obj
                line_items.append({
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
        ext = {
            "extraction_engine": "guest_digital_pdf_fast_lane",
            "doc_category": "invoice_pdf_digital",
            "invoice_type": "HOA_DON_GTGT",
            "invoice_number": refined.get("invoice_number") or "",
            "invoice_series": refined.get("invoice_symbol") or "",
            "invoice_date": refined.get("invoice_date") or "",
            "vendor_name": refined.get("seller_name") or "",
            "vendor_tax_id": refined.get("seller_tax_id") or "",
            "buyer_name": refined.get("buyer_name") or "",
            "buyer_tax_id": refined.get("buyer_tax_id") or "",
            "net_amount": _safe_cast_to_numeric(refined.get("subtotal"), 0.0),
            "vat_rate": str(refined.get("vat_rate") or ""),
            "vat_amount": _safe_cast_to_numeric(refined.get("vat_amount"), 0.0),
            "total_amount": _safe_cast_to_numeric(refined.get("total_amount"), 0.0),
            "payment_method": refined.get("payment_method") or "",
            "document_confidence": 0.90,
            "raw_json": json.dumps({"engine": "guest_digital_pdf_fast_lane", "refined": refined, "pages": len(pages)}, ensure_ascii=False, default=str),
        }
        return {
            "doc_type": "invoice_pdf_digital",
            "page_count": len(pages),
            "extraction": ext,
            "line_items": line_items,
        }

    @staticmethod
    def _is_local_image_ai_available() -> bool:
        """Check whether the local OpenCV/OCR stack is available in this runtime (R12-01)."""
        mod = sys.modules.get("app") or sys.modules.get("inference.web_app.app")
        if mod is None:
            try:
                import app as mod  # type: ignore[no-redef]
            except Exception:
                return False
        return bool(getattr(mod, "LOCAL_AI_AVAILABLE", False) and getattr(mod, "cv2", None) is not None)

    @staticmethod
    def _is_remote_image_worker_available() -> bool:
        """Return True when remote HF ZeroGPU worker, Supabase Storage, and public callback URL are configured."""
        from src.jobs.remote_worker import get_app_public_url, is_remote_worker_enabled

        return bool(is_remote_worker_enabled() and is_supabase_storage() and get_app_public_url())

    @classmethod
    def quick_scan_bytes(
        cls,
        guest_session_id: str,
        ip_addr: str,
        secret: str,
        filename: str,
        file_bytes: bytes,
    ) -> Dict[str, Any]:
        """Validate, quota-gate, extract (or dispatch to HF ZeroGPU Worker), and persist a temporary 24h Guest Quick-Scan."""
        from src.jobs.remote_worker import (
            dispatch_extraction_job,
            get_app_public_url,
            sanitize_worker_error,
        )
        from src.pipeline.classifier import DocumentClassifier
        from src.pipeline.orchestrator import PipelineOrchestrator

        cls._maybe_purge_expired()
        if not file_bytes:
            raise GuestScanError("Tệp tải lên rỗng (0 bytes).", code="EMPTY_FILE", status_code=400)
        if len(file_bytes) > GUEST_MAX_FILE_BYTES:
            max_mb = GUEST_MAX_FILE_BYTES // (1024 * 1024)
            raise GuestScanError(f"Chế độ dùng thử chỉ hỗ trợ tệp tối đa {max_mb} MB.", code="FILE_TOO_LARGE", status_code=400)

        clean_name = StorageService.sanitize_filename(filename)
        if "." not in clean_name:
            raise GuestScanError("Tên tệp thiếu phần mở rộng hợp lệ.", code="UNSUPPORTED_TYPE", status_code=400)
        ext = clean_name.rsplit(".", 1)[-1].lower().strip()
        if ext not in GUEST_ALLOWED_EXTENSIONS:
            raise GuestScanError(
                f"Định dạng '.{ext}' chưa được hỗ trợ trong chế độ quét nhanh (chỉ nhận XML, PDF, PNG, JPG).",
                code="UNSUPPORTED_TYPE",
                status_code=400,
            )

        try:
            StorageService.validate_file(clean_name, file_bytes)
        except StorageError as exc:
            raise GuestScanError(str(exc), code="INVALID_FILE", status_code=400) from exc

        doc_type, _page_count = DocumentClassifier.classify(clean_name, file_bytes)
        is_image_lane = doc_type not in ("invoice_xml_hddt", "invoice_pdf_digital")
        use_remote_worker = is_image_lane and not cls._is_local_image_ai_available()
        # R12-01: Reject image/scanned-PDF uploads cleanly with 503 BEFORE reserving quota
        # when neither local OCR stack nor remote HF ZeroGPU worker is available.
        if use_remote_worker and not cls._is_remote_image_worker_available():
            raise GuestScanError(
                "Chức năng quét ảnh/PDF scan tạm tắt ở chế độ serverless nhẹ. Hãy dùng XML/PDF điện tử hoặc đăng nhập vào Workspace để xử lý qua AI Worker.",
                code="LOCAL_AI_UNAVAILABLE",
                status_code=503,
            )
        ip_hash = hash_client_ip(ip_addr, secret)
        # R11-01: Pre-compute scan_id & SHA-256 BEFORE reserving quota so nothing unprotected runs after reservation.
        scan_id = f"gsc_{uuid.uuid4().hex[:14]}"
        sha256 = StorageService.compute_sha256(file_bytes)
        storage_uri = ""
        quota_refunded = False
        quota_daily_date = _today_utc()
        remote_dispatched_attempted = False
        quota_res = cls._reserve_quota(guest_session_id, ip_hash, is_image_lane=is_image_lane)
        try:
            quota_daily_date = str(quota_res.get("daily_date") or quota_daily_date)
            expires_at = _format_utc(_utc_now() + timedelta(hours=GUEST_TTL_HOURS))
            # R10-01: Guard placeholder INSERT inside the same refunding try/except so any
            # post-reservation failure refunds both session and IP quotas exactly once.
            # Register placeholder row BEFORE extraction under the shared guest_claim lock
            # so purge, expiry, and session revocation strictly serialize with in-flight uploads (R5-02, R6-03).
            placeholder_rejected = False
            with get_db_cursor(commit=True) as cur:
                begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
                cur.execute(
                    "SELECT claimed_by_user_id, expires_at FROM guest_sessions WHERE id = ?",
                    (guest_session_id,),
                )
                sess_chk = cur.fetchone()
                exp_chk = _parse_utc(sess_chk["expires_at"]) if sess_chk else None
                if (
                    not sess_chk
                    or sess_chk["claimed_by_user_id"] is not None
                    or (exp_chk is not None and exp_chk <= _utc_now())
                ):
                    # Commit quota refund cleanly before raising 410 (R6-04).
                    _refund_quota_in_tx(cur, guest_session_id, ip_hash, quota_daily_date, is_image_lane=is_image_lane)
                    placeholder_rejected = True
                else:
                    cur.execute(
                        """
                        INSERT INTO guest_scans (
                            id, guest_session_id, filename, file_hash, file_size,
                            doc_type, page_count, storage_uri, status, extraction_json, line_items_json, expires_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, '', 'extracting', '{}', '[]', ?)
                        """,
                        (scan_id, guest_session_id, clean_name, sha256, len(file_bytes), doc_type, max(1, int(_page_count or 1)), expires_at),
                    )
            if placeholder_rejected:
                # R11-02: Only mark quota_refunded AFTER the refund transaction commits cleanly.
                quota_refunded = True
                raise GuestScanError(
                    "Phiên khách đã hết hạn hoặc đã được chuyển vào workspace.",
                    code="GUEST_SESSION_EXPIRED",
                    status_code=410,
                )

            if use_remote_worker:
                storage_uri = _build_guest_storage_uri(guest_session_id, scan_id, ext)
                storage_uri = _save_guest_object(guest_session_id, scan_id, ext, file_bytes)
                pre_dispatch_rejected = False
                with get_db_cursor(commit=True) as cur:
                    begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
                    cur.execute(
                        "SELECT claimed_by_user_id, expires_at FROM guest_sessions WHERE id = ?",
                        (guest_session_id,),
                    )
                    sess_pre = cur.fetchone()
                    exp_pre = _parse_utc(sess_pre["expires_at"]) if sess_pre else None
                    cur.execute(
                        "SELECT status FROM guest_scans WHERE id = ? AND guest_session_id = ?",
                        (scan_id, guest_session_id),
                    )
                    scan_pre = cur.fetchone()
                    if (
                        not sess_pre
                        or sess_pre["claimed_by_user_id"] is not None
                        or (exp_pre is not None and exp_pre <= _utc_now())
                        or not scan_pre
                        or scan_pre["status"] != "extracting"
                    ):
                        _refund_quota_in_tx(cur, guest_session_id, ip_hash, quota_daily_date, is_image_lane=is_image_lane)
                        pre_dispatch_rejected = True
                    else:
                        cur.execute(
                            """
                            UPDATE guest_scans
                            SET storage_uri = ?
                            WHERE id = ? AND guest_session_id = ? AND status = 'extracting'
                            """,
                            (storage_uri, scan_id, guest_session_id),
                        )
                        if cur.rowcount == 0:
                            _refund_quota_in_tx(cur, guest_session_id, ip_hash, quota_daily_date, is_image_lane=is_image_lane)
                            pre_dispatch_rejected = True
                if pre_dispatch_rejected:
                    quota_refunded = True
                    if _delete_guest_object(storage_uri):
                        storage_uri = ""
                    raise GuestScanError(
                        "Phiên quét tạm đã hết hạn trong quá trình xử lý.",
                        code="GUEST_SESSION_EXPIRED",
                        status_code=410,
                    )

                file_download_url = StorageService.create_signed_download_url(storage_uri, expires_in=600)
                callback_url = f"{get_app_public_url()}/api/v1/guest/scans/{scan_id}/callback"
                remote_dispatched_attempted = True
                try:
                    dispatch_extraction_job(
                        job_id=scan_id,
                        workspace_id=f"guest:{guest_session_id}",
                        document_id=scan_id,
                        filename=clean_name,
                        file_download_url=file_download_url,
                        callback_url=callback_url,
                        enable_cloud_ai=False,
                    )
                except Exception as disp_exc:
                    logger.warning("Guest remote worker dispatch failed for %s: %s", scan_id, sanitize_worker_error(disp_exc))
                    raise GuestScanError(
                        "Không thể gửi ảnh tới AI Worker lúc này. Vui lòng thử lại sau ít phút.",
                        code="REMOTE_WORKER_DISPATCH_FAILED",
                        status_code=503,
                    ) from disp_exc

                quota = cls.get_quota_status(guest_session_id, ip_addr, secret)
                return {
                    "scan_id": scan_id,
                    "filename": clean_name,
                    "doc_type": doc_type,
                    "lane": "image",
                    "status": "extracting",
                    "extraction": {},
                    "line_items": [],
                    "expires_at": expires_at,
                    "quota": quota,
                }

            if doc_type == "invoice_xml_hddt":
                extracted = PipelineOrchestrator.extract_stateless_bytes(clean_name, file_bytes, enable_cloud_ai=False)
            elif doc_type == "invoice_pdf_digital":
                extracted = cls._extract_fast_digital_pdf(clean_name, file_bytes)
            else:
                extracted = PipelineOrchestrator.extract_stateless_bytes(clean_name, file_bytes, enable_cloud_ai=False)

            # R8-01 Layer 1: Re-verify session and placeholder BEFORE saving any temporary object to storage.
            pre_save_rejected = False
            with get_db_cursor(commit=True) as cur:
                begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
                cur.execute(
                    "SELECT claimed_by_user_id, expires_at FROM guest_sessions WHERE id = ?",
                    (guest_session_id,),
                )
                sess_pre = cur.fetchone()
                exp_pre = _parse_utc(sess_pre["expires_at"]) if sess_pre else None
                cur.execute(
                    "SELECT status FROM guest_scans WHERE id = ? AND guest_session_id = ?",
                    (scan_id, guest_session_id),
                )
                scan_pre = cur.fetchone()
                if (
                    not sess_pre
                    or sess_pre["claimed_by_user_id"] is not None
                    or (exp_pre is not None and exp_pre <= _utc_now())
                    or not scan_pre
                    or scan_pre["status"] != "extracting"
                ):
                    _refund_quota_in_tx(cur, guest_session_id, ip_hash, quota_daily_date, is_image_lane=is_image_lane)
                    pre_save_rejected = True
            if pre_save_rejected:
                quota_refunded = True
                raise GuestScanError(
                    "Phiên quét tạm đã hết hạn trong quá trình xử lý.",
                    code="GUEST_SESSION_EXPIRED",
                    status_code=410,
                )

            # R9-01: Record deterministic URI BEFORE writing so partial local writes are cleaned up or tracked.
            storage_uri = _build_guest_storage_uri(guest_session_id, scan_id, ext)
            storage_uri = _save_guest_object(guest_session_id, scan_id, ext, file_bytes)
            ext_data = extracted.get("extraction") or {}
            line_items = extracted.get("line_items") or []
            final_doc_type = str(extracted.get("doc_type") or doc_type)
            final_page_count = max(1, int(extracted.get("page_count") or _page_count or 1))

            completion_refunded = False
            with get_db_cursor(commit=True) as cur:
                begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
                cur.execute(
                    "SELECT claimed_by_user_id, expires_at FROM guest_sessions WHERE id = ?",
                    (guest_session_id,),
                )
                sess_done = cur.fetchone()
                exp_done = _parse_utc(sess_done["expires_at"]) if sess_done else None
                if (
                    not sess_done
                    or sess_done["claimed_by_user_id"] is not None
                    or (exp_done is not None and exp_done <= _utc_now())
                ):
                    _refund_quota_in_tx(cur, guest_session_id, ip_hash, quota_daily_date, is_image_lane=is_image_lane)
                    completion_refunded = True
                    updated = False
                else:
                    cur.execute(
                        """
                        UPDATE guest_scans
                        SET doc_type = ?, page_count = ?, storage_uri = ?, status = 'done',
                            extraction_json = ?, line_items_json = ?
                        WHERE id = ? AND guest_session_id = ? AND status = 'extracting'
                        """,
                        (
                            final_doc_type,
                            final_page_count,
                            storage_uri,
                            json.dumps(ext_data, ensure_ascii=False, default=str),
                            json.dumps(line_items, ensure_ascii=False, default=str),
                            scan_id,
                            guest_session_id,
                        ),
                    )
                    updated = cur.rowcount > 0
            if completion_refunded:
                quota_refunded = True
            if not updated:
                # R7-02: Preserve storage_uri on the failed row if deletion returns False so purge retries cleanup.
                deleted = _delete_guest_object(storage_uri)
                if deleted:
                    storage_uri = ""
                raise GuestScanError(
                    "Phiên quét tạm đã hết hạn trong quá trình xử lý.",
                    code="GUEST_SESSION_EXPIRED",
                    status_code=410,
                )
        except Exception:
            # If remote dispatch was already attempted, check atomically whether an early callback
            # already moved the row to a terminal state before refunding or deleting the object.
            if remote_dispatched_attempted:
                already_terminal = False
                with get_db_cursor(commit=True) as cur:
                    begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
                    cur.execute(
                        "SELECT status FROM guest_scans WHERE id = ? AND guest_session_id = ?",
                        (scan_id, guest_session_id),
                    )
                    cur_row = cur.fetchone()
                    if cur_row and cur_row["status"] != "extracting":
                        already_terminal = True
                    elif cur_row and cur_row["status"] == "extracting":
                        if not quota_refunded:
                            _refund_quota_in_tx(cur, guest_session_id, ip_hash, quota_daily_date, is_image_lane=is_image_lane)
                            quota_refunded = True
                        cur.execute(
                            """
                            UPDATE guest_scans
                            SET status = 'failed',
                                extraction_json = ?
                            WHERE id = ? AND guest_session_id = ? AND status = 'extracting'
                            """,
                            (
                                json.dumps({"error": "Không thể gửi ảnh tới AI Worker lúc này."}, ensure_ascii=False),
                                scan_id,
                                guest_session_id,
                            ),
                        )
                if not already_terminal and storage_uri:
                    if _delete_guest_object(storage_uri):
                        with get_db_cursor(commit=True) as cur:
                            cur.execute(
                                "UPDATE guest_scans SET storage_uri = '' WHERE id = ? AND guest_session_id = ? AND status = 'failed'",
                                (scan_id, guest_session_id),
                            )
                raise

            retained_uri = ""
            if storage_uri:
                if not _delete_guest_object(storage_uri):
                    retained_uri = storage_uri
            attempted_refund = False
            with get_db_cursor(commit=True) as cur:
                begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
                if not quota_refunded:
                    _refund_quota_in_tx(cur, guest_session_id, ip_hash, quota_daily_date, is_image_lane=is_image_lane)
                    attempted_refund = True
                cur.execute(
                    """
                    UPDATE guest_scans
                    SET status = 'failed',
                        storage_uri = CASE WHEN ? != '' THEN ? ELSE storage_uri END
                    WHERE id = ? AND status = 'extracting'
                    """,
                    (retained_uri, retained_uri, scan_id),
                )
                if retained_uri and cur.rowcount == 0:
                    # R8-01 Layer 2: Session/scan was purged after file save and deletion failed.
                    # Persist an already-expired tombstone reference so future purge retries cleanup.
                    past_exp = _format_utc(_utc_now() - timedelta(seconds=1))
                    cur.execute(
                        """
                        INSERT INTO guest_sessions (id, ip_hash, daily_date, image_scans_used, fast_lane_scans_used, expires_at)
                        VALUES (?, ?, ?, 0, 0, ?)
                        ON CONFLICT(id) DO NOTHING
                        """,
                        (guest_session_id, ip_hash, quota_daily_date, past_exp),
                    )
                    cur.execute(
                        """
                        INSERT INTO guest_scans (
                            id, guest_session_id, filename, file_hash, file_size,
                            doc_type, page_count, storage_uri, status, extraction_json, line_items_json, expires_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, 'failed', '{}', '[]', ?)
                        ON CONFLICT(id) DO UPDATE SET
                            status = 'failed',
                            storage_uri = EXCLUDED.storage_uri,
                            expires_at = EXCLUDED.expires_at
                        """,
                        (scan_id, guest_session_id, clean_name, sha256, len(file_bytes), doc_type, retained_uri, past_exp),
                    )
            if attempted_refund:
                quota_refunded = True
            raise

        quota = cls.get_quota_status(guest_session_id, ip_addr, secret)
        return {
            "scan_id": scan_id,
            "filename": clean_name,
            "doc_type": final_doc_type,
            "lane": "image" if is_image_lane else "fast_lane",
            "status": "done",
            "extraction": ext_data,
            "line_items": line_items,
            "expires_at": expires_at,
            "quota": quota,
        }

    @classmethod
    def apply_remote_callback(
        cls,
        guest_session_id: str,
        scan_id: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Atomically apply an HMAC-verified HF ZeroGPU Worker callback to a guest scan."""
        from src.jobs.remote_worker import sanitize_worker_error

        uri_to_delete = ""
        outcome: Dict[str, Any]
        now_dt = _utc_now()
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
            cur.execute(
                """
                SELECT id, filename, doc_type, page_count, storage_uri, status, expires_at
                FROM guest_scans
                WHERE id = ? AND guest_session_id = ?
                """,
                (scan_id, guest_session_id),
            )
            scan = cur.fetchone()
            if not scan:
                raise GuestScanError("Không tìm thấy phiên quét khách.", code="NOT_FOUND", status_code=404)

            cur_status = str(scan["status"] or "")
            if cur_status in ("done", "failed", "claimed", "claim_failed"):
                return {"scan_id": scan_id, "status": cur_status, "idempotent": True}

            cur.execute(
                """
                SELECT claimed_by_user_id, expires_at, ip_hash, daily_date
                FROM guest_sessions
                WHERE id = ?
                """,
                (guest_session_id,),
            )
            sess = cur.fetchone()
            sess_exp = _parse_utc(sess["expires_at"]) if sess else None
            scan_exp = _parse_utc(scan["expires_at"])
            is_expired = (
                not sess
                or sess["claimed_by_user_id"] is not None
                or (sess_exp is not None and sess_exp <= now_dt)
                or (scan_exp is not None and scan_exp <= now_dt)
            )
            if is_expired:
                if sess:
                    _refund_quota_in_tx(cur, guest_session_id, sess["ip_hash"], str(sess["daily_date"]), is_image_lane=True)
                cur.execute(
                    """
                    UPDATE guest_scans
                    SET status = 'failed', extraction_json = ?
                    WHERE id = ? AND guest_session_id = ? AND status = 'extracting'
                    """,
                    (json.dumps({"error": "Phiên quét tạm đã hết hạn trong quá trình xử lý."}, ensure_ascii=False), scan_id, guest_session_id),
                )
                uri_to_delete = str(scan["storage_uri"] or "")
                outcome = {"scan_id": scan_id, "status": "failed", "expired": True}
            elif str(payload.get("status") or "").lower() == "done":
                ext_data = payload.get("extraction") if isinstance(payload.get("extraction"), dict) else {}
                line_items = payload.get("line_items") if isinstance(payload.get("line_items"), list) else []
                final_doc_type = str(payload.get("doc_type") or scan["doc_type"] or "invoice_image")
                try:
                    final_page_count = max(1, int(payload.get("page_count") or scan["page_count"] or 1))
                except (TypeError, ValueError):
                    final_page_count = max(1, int(scan["page_count"] or 1))
                cur.execute(
                    """
                    UPDATE guest_scans
                    SET doc_type = ?, page_count = ?, status = 'done',
                        extraction_json = ?, line_items_json = ?
                    WHERE id = ? AND guest_session_id = ? AND status = 'extracting'
                    """,
                    (
                        final_doc_type,
                        final_page_count,
                        json.dumps(ext_data, ensure_ascii=False, default=str),
                        json.dumps(line_items, ensure_ascii=False, default=str),
                        scan_id,
                        guest_session_id,
                    ),
                )
                outcome = {"scan_id": scan_id, "status": "done"}
            else:
                raw_err = payload.get("error_message") or payload.get("error") or "AI Worker không thể trích xuất chứng từ này."
                err_msg = sanitize_worker_error(raw_err)
                _refund_quota_in_tx(cur, guest_session_id, sess["ip_hash"], str(sess["daily_date"]), is_image_lane=True)
                cur.execute(
                    """
                    UPDATE guest_scans
                    SET status = 'failed', extraction_json = ?
                    WHERE id = ? AND guest_session_id = ? AND status = 'extracting'
                    """,
                    (json.dumps({"error": err_msg}, ensure_ascii=False), scan_id, guest_session_id),
                )
                uri_to_delete = str(scan["storage_uri"] or "")
                outcome = {"scan_id": scan_id, "status": "failed", "error": err_msg}

        if uri_to_delete and _delete_guest_object(uri_to_delete):
            with get_db_cursor(commit=True) as cur:
                cur.execute(
                    "UPDATE guest_scans SET storage_uri = '' WHERE id = ? AND guest_session_id = ? AND status = 'failed'",
                    (scan_id, guest_session_id),
                )
        return outcome

    @classmethod
    def has_unclaimed_scans(cls, guest_session_id: str) -> bool:
        """Boolean-only check (no document data leaked) for post-login claim prompts."""
        now_dt = _utc_now()
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT claimed_by_user_id FROM guest_sessions WHERE id = ?", (guest_session_id,))
            srow = cur.fetchone()
            if not srow or srow["claimed_by_user_id"] is not None:
                return False
            cur.execute(
                """
                SELECT expires_at FROM guest_scans
                WHERE guest_session_id = ? AND status IN ('done', 'claim_failed')
                """,
                (guest_session_id,),
            )
            rows = cur.fetchall()
        return any((exp := _parse_utc(r["expires_at"])) and exp > now_dt for r in rows)

    @classmethod
    def list_scans(cls, guest_session_id: str) -> List[Dict[str, Any]]:
        now_dt = _utc_now()
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT claimed_by_user_id FROM guest_sessions WHERE id = ?", (guest_session_id,))
            srow = cur.fetchone()
            if not srow or srow["claimed_by_user_id"] is not None:
                return []
            cur.execute(
                """
                SELECT id, filename, file_size, doc_type, status, extraction_json, line_items_json,
                       claimed_document_id, expires_at, created_at
                FROM guest_scans
                WHERE guest_session_id = ? AND status IN ('done', 'claim_failed')
                ORDER BY created_at DESC
                """,
                (guest_session_id,),
            )
            rows = cur.fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            exp_dt = _parse_utc(r["expires_at"])
            if exp_dt and exp_dt <= now_dt:
                continue
            out.append({
                "scan_id": r["id"],
                "filename": r["filename"],
                "file_size": int(r["file_size"] or 0),
                "doc_type": r["doc_type"],
                "status": r["status"],
                "extraction": json.loads(r["extraction_json"] or "{}"),
                "line_items": json.loads(r["line_items_json"] or "[]"),
                "claimed_document_id": None,
                "expires_at": str(r["expires_at"]),
                "created_at": str(r["created_at"]),
            })
        return out

    @classmethod
    def get_scan(cls, guest_session_id: str, scan_id: str) -> Optional[Dict[str, Any]]:
        now_dt = _utc_now()
        timed_out_uri = ""
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT claimed_by_user_id FROM guest_sessions WHERE id = ?", (guest_session_id,))
            srow = cur.fetchone()
            if not srow or srow["claimed_by_user_id"] is not None:
                return None
            cur.execute(
                """
                SELECT id, filename, file_size, doc_type, status, storage_uri, extraction_json, line_items_json,
                       claimed_document_id, expires_at, created_at
                FROM guest_scans
                WHERE id = ? AND guest_session_id = ? AND status IN ('extracting', 'done', 'claim_failed', 'failed')
                """,
                (scan_id, guest_session_id),
            )
            r = cur.fetchone()
        if not r:
            return None
        exp_dt = _parse_utc(r["expires_at"])
        if exp_dt and exp_dt <= now_dt:
            return None

        status_val = str(r["status"] or "")
        doc_type_val = r["doc_type"]
        extraction_obj = json.loads(r["extraction_json"] or "{}")
        if not isinstance(extraction_obj, dict):
            extraction_obj = {}
        line_items_val = json.loads(r["line_items_json"] or "[]")

        if status_val == "extracting":
            created_dt = _parse_utc(r["created_at"])
            if created_dt and (now_dt - created_dt).total_seconds() >= GUEST_REMOTE_TIMEOUT_SECONDS:
                timeout_msg = f"Quá thời gian chờ phản hồi từ AI Worker ({GUEST_REMOTE_TIMEOUT_SECONDS} giây). Lượt quét ảnh đã được hoàn lại."
                did_timeout = False
                with get_db_cursor(commit=True) as cur:
                    begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
                    cur.execute(
                        "SELECT ip_hash, daily_date FROM guest_sessions WHERE id = ?",
                        (guest_session_id,),
                    )
                    sess_to = cur.fetchone()
                    cur.execute(
                        "SELECT status, storage_uri, doc_type, extraction_json, line_items_json FROM guest_scans WHERE id = ? AND guest_session_id = ?",
                        (scan_id, guest_session_id),
                    )
                    scan_to = cur.fetchone()
                    if scan_to and scan_to["status"] == "extracting":
                        if sess_to:
                            _refund_quota_in_tx(cur, guest_session_id, sess_to["ip_hash"], str(sess_to["daily_date"]), is_image_lane=True)
                        cur.execute(
                            """
                            UPDATE guest_scans
                            SET status = 'failed', extraction_json = ?
                            WHERE id = ? AND guest_session_id = ? AND status = 'extracting'
                            """,
                            (json.dumps({"error": timeout_msg}, ensure_ascii=False), scan_id, guest_session_id),
                        )
                        if cur.rowcount:
                            did_timeout = True
                            timed_out_uri = str(scan_to["storage_uri"] or "")
                    elif scan_to:
                        status_val = str(scan_to["status"] or status_val)
                        doc_type_val = scan_to["doc_type"]
                        fresh_ext = json.loads(scan_to["extraction_json"] or "{}")
                        extraction_obj = fresh_ext if isinstance(fresh_ext, dict) else {}
                        line_items_val = json.loads(scan_to["line_items_json"] or "[]")
                if did_timeout:
                    status_val = "failed"
                    extraction_obj = {"error": timeout_msg}
                    if timed_out_uri and _delete_guest_object(timed_out_uri):
                        with get_db_cursor(commit=True) as cur:
                            cur.execute(
                                "UPDATE guest_scans SET storage_uri = '' WHERE id = ? AND guest_session_id = ? AND status = 'failed'",
                                (scan_id, guest_session_id),
                            )

        out: Dict[str, Any] = {
            "scan_id": r["id"],
            "filename": r["filename"],
            "file_size": int(r["file_size"] or 0),
            "doc_type": doc_type_val,
            "status": status_val,
            "extraction": extraction_obj,
            "line_items": line_items_val,
            "claimed_document_id": None,
            "expires_at": str(r["expires_at"]),
            "created_at": str(r["created_at"]),
        }
        if status_val == "failed":
            out["error_message"] = str(extraction_obj.get("error") or "AI Worker không thể trích xuất chứng từ này.")
        return out

    @classmethod
    def claim_guest_scans(
        cls,
        guest_session_id: str,
        user_id: str,
        target_workspace_id: str,
    ) -> Dict[str, Any]:
        """Idempotently transfer unclaimed non-expired guest scans into target_workspace_id."""
        from src.pipeline.orchestrator import PipelineOrchestrator

        WorkspaceService.enforce_access(target_workspace_id, user_id, "accountant")
        now_dt = _utc_now()

        # Atomically claim candidate rows under lock with per-attempt claim_token & claim_started_at.
        claim_token = f"clm_{uuid.uuid4().hex[:16]}"
        claim_started_str = _format_utc(now_dt)
        to_transfer: List[Dict[str, Any]] = []
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
            cur.execute(
                "SELECT claimed_workspace_id FROM guest_sessions WHERE id = ?",
                (guest_session_id,),
            )
            sess_row = cur.fetchone()
            if sess_row and sess_row["claimed_workspace_id"] and str(sess_row["claimed_workspace_id"]) != str(target_workspace_id):
                raise GuestScanError(
                    "Phiên khách đang được chuyển sang workspace khác.",
                    code="CLAIM_WORKSPACE_MISMATCH",
                    status_code=409,
                )
            cur.execute(
                """
                SELECT d.workspace_id
                FROM guest_scans gs
                JOIN documents d ON d.id = gs.claimed_document_id
                WHERE gs.guest_session_id = ? AND gs.claimed_document_id IS NOT NULL
                """,
                (guest_session_id,),
            )
            for drow in cur.fetchall():
                if str(drow["workspace_id"]) != str(target_workspace_id):
                    raise GuestScanError(
                        "Phiên khách có chứng từ đã gắn với workspace khác.",
                        code="CLAIM_WORKSPACE_MISMATCH",
                        status_code=409,
                    )
            pg = is_postgres()
            select_sql = """
                SELECT id, filename, doc_type, page_count, storage_uri, extraction_json, line_items_json,
                       claimed_document_id, status, claim_started_at, expires_at
                FROM guest_scans
                WHERE guest_session_id = ? AND status IN ('done', 'claim_failed', 'claiming')
                ORDER BY created_at ASC
                """
            if pg:
                select_sql += " FOR UPDATE"
            cur.execute(select_sql, (guest_session_id,))
            for row in cur.fetchall():
                exp_dt = _parse_utc(row["expires_at"])
                if exp_dt and exp_dt <= now_dt:
                    continue
                if row["status"] == "claiming":
                    # Check actual claim_started_at (NOT created_at) before recovering stale claim.
                    started_dt = _parse_utc(row["claim_started_at"])
                    if started_dt is None or (now_dt - started_dt).total_seconds() < 300:
                        continue
                if pg:
                    cur.execute(
                        """
                        UPDATE guest_scans
                        SET status = 'claiming', claim_token = ?, claim_started_at = ?
                        WHERE id = ? AND status IN ('done', 'claim_failed', 'claiming')
                        RETURNING claimed_document_id
                        """,
                        (claim_token, claim_started_str, row["id"]),
                    )
                    ret_row = cur.fetchone()
                    if ret_row is not None:
                        item_dict = dict(row)
                        item_dict["claimed_document_id"] = ret_row["claimed_document_id"]
                        to_transfer.append(item_dict)
                else:
                    cur.execute(
                        """
                        UPDATE guest_scans
                        SET status = 'claiming', claim_token = ?, claim_started_at = ?
                        WHERE id = ? AND status IN ('done', 'claim_failed', 'claiming')
                        """,
                        (claim_token, claim_started_str, row["id"]),
                    )
                    if cur.rowcount:
                        to_transfer.append(dict(row))
            if to_transfer:
                # Bind target workspace before releasing the lock while keeping claimed_by_user_id NULL
                # until every scan succeeds (so retries remain bound to the same workspace).
                cur.execute(
                    """
                    UPDATE guest_sessions
                    SET claimed_workspace_id = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND claimed_workspace_id IS NULL
                    """,
                    (target_workspace_id, guest_session_id),
                )

        claimed_docs: List[Dict[str, Any]] = []
        failed_count = 0

        for item in to_transfer:
            scan_id = item["id"]
            storage_uri = str(item.get("storage_uri") or "")
            existing_doc_id = item.get("claimed_document_id")
            try:
                doc_id: Optional[str] = None
                replacing_doc_id: Optional[str] = None
                if existing_doc_id:
                    with get_db_cursor(commit=False) as cur:
                        cur.execute(
                            "SELECT id, workspace_id, deleted_at FROM documents WHERE id = ?",
                            (existing_doc_id,),
                        )
                        drow = cur.fetchone()
                        if drow:
                            if str(drow["workspace_id"]) != str(target_workspace_id):
                                raise GuestScanError(
                                    "Chứng từ đã được gắn với workspace khác.",
                                    code="CLAIM_WORKSPACE_MISMATCH",
                                    status_code=409,
                                )
                            if drow["deleted_at"] is None:
                                doc_id = str(existing_doc_id)
                            else:
                                # R7-03: Soft-deleted linked doc in same workspace may be safely replaced.
                                replacing_doc_id = str(existing_doc_id)
                        else:
                            replacing_doc_id = str(existing_doc_id)

                if not doc_id:
                    # Verify we still hold claim_token right before creating a document row.
                    with get_db_cursor(commit=False) as cur:
                        cur.execute("SELECT claim_token FROM guest_scans WHERE id = ?", (scan_id,))
                        tok_row = cur.fetchone()
                    if not tok_row or tok_row["claim_token"] != claim_token:
                        logger.warning("Claim ownership lost for scan %s before document creation.", scan_id)
                        continue

                    file_bytes = _read_guest_object(storage_uri, max_bytes=GUEST_MAX_FILE_BYTES)
                    doc_row, _is_dup = DocumentService.create_or_reference_document(
                        workspace_id=target_workspace_id,
                        filename=item["filename"],
                        file_bytes=file_bytes,
                        doc_type=item["doc_type"],
                    )
                    doc_id = doc_row["id"]
                    # Link scan_id -> document_id under guest_claim lock only if still owned and unchanged (R6-01, R7-03).
                    with get_db_cursor(commit=True) as cur:
                        begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
                        if replacing_doc_id is not None:
                            cur.execute(
                                """
                                UPDATE guest_scans
                                SET claimed_document_id = ?
                                WHERE id = ? AND claim_token = ? AND claimed_document_id = ?
                                """,
                                (doc_id, scan_id, claim_token, replacing_doc_id),
                            )
                        else:
                            cur.execute(
                                """
                                UPDATE guest_scans
                                SET claimed_document_id = ?
                                WHERE id = ? AND claim_token = ? AND claimed_document_id IS NULL
                                """,
                                (doc_id, scan_id, claim_token),
                            )
                        if cur.rowcount == 0:
                            # Clean up orphan 'uploaded' document created after takeover or parallel link.
                            cur.execute(
                                "DELETE FROM documents WHERE id = ? AND workspace_id = ? AND status = 'uploaded'",
                                (doc_id, target_workspace_id),
                            )
                            logger.warning("Claim ownership lost for scan %s; removed orphan doc %s.", scan_id, doc_id)
                            continue

                # Re-verify claim ownership right before finalizing extraction to prevent stale-claim double persist.
                with get_db_cursor(commit=False) as cur:
                    cur.execute("SELECT claim_token FROM guest_scans WHERE id = ?", (scan_id,))
                    tok_row = cur.fetchone()
                if not tok_row or tok_row["claim_token"] != claim_token:
                    logger.warning("Claim ownership lost for scan %s before finalizing extraction.", scan_id)
                    continue

                ext_data = json.loads(item.get("extraction_json") or "{}")
                line_items = json.loads(item.get("line_items_json") or "[]")
                page_count = max(1, int(item.get("page_count") or _extract_page_count(ext_data)))

                # R5-01: Verify claim ownership and mark scan 'claimed' atomically inside
                # _save_extractions_to_db's write transaction so stale takeover cannot double-finalize.
                def _guard_claim_ownership(tx_cur, _sid=scan_id, _tok=claim_token):
                    if is_postgres():
                        tx_cur.execute(
                            "SELECT claim_token, status FROM guest_scans WHERE id = ? FOR UPDATE",
                            (_sid,),
                        )
                    else:
                        tx_cur.execute(
                            "SELECT claim_token, status FROM guest_scans WHERE id = ?",
                            (_sid,),
                        )
                    tok_r = tx_cur.fetchone()
                    if not tok_r or tok_r["status"] != "claiming" or tok_r["claim_token"] != _tok:
                        raise _ClaimOwnershipLost()

                def _mark_scan_claimed(tx_cur, _doc_id=doc_id, _sid=scan_id, _tok=claim_token):
                    tx_cur.execute(
                        """
                        UPDATE guest_scans
                        SET status = 'claimed', claimed_document_id = ?, claim_token = NULL, claim_started_at = NULL
                        WHERE id = ? AND status = 'claiming' AND claim_token = ?
                        """,
                        (_doc_id, _sid, _tok),
                    )
                    if tx_cur.rowcount == 0:
                        raise _ClaimOwnershipLost()

                PipelineOrchestrator._finalize_and_persist_extraction(
                    workspace_id=target_workspace_id,
                    document_id=doc_id,
                    filename=item["filename"],
                    doc_type=item["doc_type"],
                    page_count=page_count,
                    extraction_result=ext_data,
                    line_items_list=line_items,
                    skip_auto_index=True,
                    pre_commit_guard=_guard_claim_ownership,
                    post_persist_in_tx=_mark_scan_claimed,
                )
                _delete_guest_object(storage_uri)
                claimed_docs.append({"scan_id": scan_id, "document_id": doc_id, "filename": item["filename"]})
            except _ClaimOwnershipLost:
                logger.warning("Claim ownership lost for scan %s inside finalize transaction; rolled back.", scan_id)
                continue
            except GuestScanError as exc:
                if exc.code == "CLAIM_WORKSPACE_MISMATCH":
                    # R5-03: Release remaining 'claiming' rows owned by this token before propagating fatal error.
                    with get_db_cursor(commit=True) as cur:
                        cur.execute(
                            """
                            UPDATE guest_scans
                            SET status = 'claim_failed', claim_token = NULL, claim_started_at = NULL
                            WHERE guest_session_id = ? AND status = 'claiming' AND claim_token = ?
                            """,
                            (guest_session_id, claim_token),
                        )
                    raise
                failed_count += 1
                logger.warning("Failed claiming guest scan %s (%s): %s", scan_id, exc.code, exc.message)
                with get_db_cursor(commit=True) as cur:
                    cur.execute(
                        """
                        UPDATE guest_scans
                        SET status = 'claim_failed', claim_token = NULL, claim_started_at = NULL
                        WHERE id = ? AND status = 'claiming' AND claim_token = ?
                        """,
                        (scan_id, claim_token),
                    )
            except Exception as exc:
                failed_count += 1
                logger.warning("Failed claiming guest scan %s: %s", scan_id, exc)
                with get_db_cursor(commit=True) as cur:
                    cur.execute(
                        """
                        UPDATE guest_scans
                        SET status = 'claim_failed', claim_token = NULL, claim_started_at = NULL
                        WHERE id = ? AND status = 'claiming' AND claim_token = ?
                        """,
                        (scan_id, claim_token),
                    )

        # R5-02: Recount pending scans and conditionally revoke session in ONE transaction
        # under the same guest_claim lock used by quick_scan_bytes() placeholder insertion.
        session_revoked = False
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, lock_key=f"guest_claim:{guest_session_id}")
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM guest_scans WHERE guest_session_id = ? AND status IN ('done', 'claim_failed', 'claiming', 'extracting')",
                (guest_session_id,),
            )
            pending_count = int(cur.fetchone()["cnt"] or 0)
            if failed_count == 0 and pending_count == 0 and claimed_docs:
                cur.execute(
                    """
                    UPDATE guest_sessions
                    SET claimed_by_user_id = ?, claimed_workspace_id = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND claimed_by_user_id IS NULL
                    """,
                    (user_id, target_workspace_id, guest_session_id),
                )
                session_revoked = cur.rowcount > 0

        return {
            "claimed_count": len(claimed_docs),
            "failed_count": failed_count,
            "pending_count": pending_count,
            "session_revoked": session_revoked,
            "workspace_id": target_workspace_id,
            "documents": claimed_docs,
        }

    @classmethod
    def purge_expired_guest_scans(cls, batch_limit: int = 200) -> int:
        """Delete expired scans (files first), expired sessions (dependent scan files first), and bounded old IP quotas."""
        now_dt = _utc_now()
        purged = 0
        limit_int = max(1, int(batch_limit))

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT id, guest_session_id, storage_uri, expires_at FROM guest_scans ORDER BY expires_at ASC LIMIT ?", (limit_int,))
            scan_rows = cur.fetchall()
        expired_scans: List[Tuple[str, str, str]] = []
        for r in scan_rows:
            exp_dt = _parse_utc(r["expires_at"])
            if exp_dt and exp_dt <= now_dt:
                r_uri = str(r["storage_uri"] or "")
                if _delete_guest_object(r_uri):
                    expired_scans.append((r["id"], r["guest_session_id"], r_uri))
        if expired_scans:
            for sid, gsid, expected_uri in expired_scans:
                with get_db_cursor(commit=True) as cur:
                    begin_write_lock(cur, lock_key=f"guest_claim:{gsid}")
                    cur.execute(
                        "DELETE FROM guest_scans WHERE id = ? AND COALESCE(storage_uri, '') = ?",
                        (sid, expected_uri),
                    )
                    purged += cur.rowcount

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT id, expires_at FROM guest_sessions ORDER BY expires_at ASC LIMIT ?", (limit_int,))
            sess_rows = cur.fetchall()
        deletable_sess_ids: List[Tuple[str, set]] = []
        for r in sess_rows:
            exp_dt = _parse_utc(r["expires_at"])
            if not (exp_dt and exp_dt <= now_dt):
                continue
            # Delete ALL dependent scan storage objects BEFORE deleting the session (avoids CASCADE orphans).
            # Never purge a session while an extraction is actively running.
            with get_db_cursor(commit=False) as cur:
                cur.execute(
                    "SELECT id, status, storage_uri, created_at FROM guest_scans WHERE guest_session_id = ?",
                    (r["id"],),
                )
                child_scans = cur.fetchall()
            has_active_extract = any(
                c["status"] == "extracting"
                and (cdt := _parse_utc(c["created_at"])) is not None
                and (now_dt - cdt).total_seconds() < 300
                for c in child_scans
            )
            if has_active_extract:
                continue
            all_children_cleaned = True
            cleaned_uris = set()
            for child in child_scans:
                c_uri = str(child["storage_uri"] or "")
                if _delete_guest_object(c_uri):
                    if c_uri:
                        cleaned_uris.add(c_uri)
                else:
                    all_children_cleaned = False
            if all_children_cleaned:
                deletable_sess_ids.append((r["id"], cleaned_uris))
        if deletable_sess_ids:
            for sess_id, cleaned_uris in deletable_sess_ids:
                with get_db_cursor(commit=True) as cur:
                    begin_write_lock(cur, lock_key=f"guest_claim:{sess_id}")
                    cur.execute(
                        "SELECT status, storage_uri, created_at FROM guest_scans WHERE guest_session_id = ?",
                        (sess_id,),
                    )
                    fresh_children = cur.fetchall()
                    still_active = any(
                        c["status"] == "extracting"
                        and (cdt := _parse_utc(c["created_at"])) is not None
                        and (now_dt - cdt).total_seconds() < 300
                        for c in fresh_children
                    )
                    uncleaned = any(
                        (u := str(c["storage_uri"] or "")) and u not in cleaned_uris
                        for c in fresh_children
                    )
                    if still_active or uncleaned:
                        continue
                    cur.execute("DELETE FROM guest_sessions WHERE id = ?", (sess_id,))
                    purged += cur.rowcount

        cutoff_date = (now_dt - timedelta(days=7)).strftime("%Y-%m-%d")
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT ip_hash, daily_date FROM guest_ip_quotas WHERE daily_date < ? ORDER BY daily_date ASC LIMIT ?",
                (cutoff_date, limit_int),
            )
            old_quotas = cur.fetchall()
        if old_quotas:
            with get_db_cursor(commit=True) as cur:
                for qrow in old_quotas:
                    cur.execute(
                        "DELETE FROM guest_ip_quotas WHERE ip_hash = ? AND daily_date = ?",
                        (qrow["ip_hash"], qrow["daily_date"]),
                    )
                    purged += cur.rowcount

        return purged

    @classmethod
    def _maybe_purge_expired(cls, interval_seconds: float = 300.0) -> None:
        global _last_purge_mono
        now_mono = time.monotonic()
        if now_mono - _last_purge_mono < interval_seconds:
            return
        _last_purge_mono = now_mono
        try:
            cls.purge_expired_guest_scans()
        except Exception:
            pass
