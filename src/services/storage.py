# -*- coding: utf-8 -*-
"""
Storage Service - Content-Addressed Storage (CAS) using SHA-256.
Storage layout: data/storage/<workspace_id>/<sha256[:2]>/<sha256>.<ext>
Ensures:
- Path traversal & unicode attack protection
- Extension & magic bytes validation (anti-spoofing)
- Zip-bomb inspection for Office documents (XLSX, DOCX)
- File size limit checks
- Deduplication by content hash
"""
import io
import json
import os
import re
import hashlib
import zipfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ALLOWED_EXTENSIONS = {
    "pdf", "png", "jpg", "jpeg", "xlsx", "xls", "csv", "docx", "xml"
}
MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024       # 25 MB max upload
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024   # 100 MB max uncompressed for zip
SUPABASE_URI_PREFIX = "supabase://"
DEFAULT_SUPABASE_BUCKET = "vnextract-docs"
SUPABASE_HTTP_TIMEOUT = 30

from src.data_paths import STORAGE_DIR as _CONFIGURED_STORAGE_DIR

_DEFAULT_STORAGE_DIR = _CONFIGURED_STORAGE_DIR
BASE_STORAGE_DIR = _DEFAULT_STORAGE_DIR


def get_supabase_url() -> str:
    """Return configured Supabase base URL without trailing slash."""
    return os.environ.get("SUPABASE_URL", "").strip().rstrip("/")


def get_supabase_service_key() -> str:
    """Return configured Supabase service_role key (server-side only)."""
    return os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()


def is_supabase_storage() -> bool:
    """Return True when Supabase Storage REST backend is configured."""
    url = get_supabase_url().lower()
    return url.startswith(("https://", "http://")) and bool(get_supabase_service_key())


def _validate_safe_segment(value: str, label: str = "segment") -> str:
    """Reject traversal, separators, whitespace, or control chars in path segments."""
    if not value or not isinstance(value, str):
        raise StorageError(f"Giá trị {label} không hợp lệ.")
    cleaned = value.strip()
    if (
        "\0" in cleaned
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or not re.fullmatch(r"[A-Za-z0-9._-]+", cleaned)
    ):
        raise StorageError(f"Phát hiện ký tự không an toàn trong {label}.")
    return cleaned


def get_supabase_bucket() -> str:
    """Return validated Supabase Storage bucket name."""
    raw = os.environ.get("SUPABASE_STORAGE_BUCKET", DEFAULT_SUPABASE_BUCKET).strip()
    bucket = raw or DEFAULT_SUPABASE_BUCKET
    return _validate_safe_segment(bucket, "bucket")


if not is_supabase_storage():
    try:
        BASE_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


def _active_storage_dir() -> Path:
    """Returns active CAS directory honoring test monkeypatches or VN_STORAGE_DIR env."""
    if BASE_STORAGE_DIR != _DEFAULT_STORAGE_DIR:
        return BASE_STORAGE_DIR
    env_dir = os.environ.get("VN_STORAGE_DIR", "").strip()
    return Path(env_dir) if env_dir else BASE_STORAGE_DIR

class StorageError(Exception):
    pass

class StorageService:
    @staticmethod
    def sanitize_filename(filename: str) -> str:
        """
        Sanitizes filename against unicode normalization attacks, path traversal,
        and illegal filesystem characters, while preserving Vietnamese characters.
        """
        if not filename or not isinstance(filename, str):
            raise StorageError("Tên tệp không hợp lệ.")

        # 1. NFKC Unicode normalization
        normalized = unicodedata.normalize("NFKC", filename).strip()

        # 2. Check for null byte and traversal sequences
        if "\0" in normalized or ".." in normalized or "/" in normalized or "\\" in normalized:
            raise StorageError("Phát hiện ký tự hoặc đường dẫn độc hại trong tên tệp (Path Traversal).")

        # 3. Clean dangerous shell/OS characters while keeping Vietnamese accented chars
        cleaned = re.sub(r'[<>:"|?*]', '_', normalized)
        cleaned = re.sub(r'\s+', ' ', cleaned).strip('. ')

        if not cleaned:
            raise StorageError("Tên tệp không hợp lệ sau khi chuẩn hóa.")

        return cleaned

    @staticmethod
    def compute_sha256(file_bytes: bytes) -> str:
        """Compute hexadecimal SHA-256 hash of bytes."""
        hasher = hashlib.sha256()
        hasher.update(file_bytes)
        return hasher.hexdigest()

    @staticmethod
    def validate_file(filename: str, file_bytes: bytes) -> str:
        """
        Validates file extension, magic bytes, size limits, and zip-bomb safety.
        Returns sanitized lowercase extension.
        """
        sanitized_name = StorageService.sanitize_filename(filename)
        if "." not in sanitized_name:
            raise StorageError("Tên tệp thiếu phần mở rộng hợp lệ.")

        ext = sanitized_name.rsplit(".", 1)[-1].lower().strip()
        if ext not in ALLOWED_EXTENSIONS:
            raise StorageError(f"Định dạng tệp '.{ext}' không được hỗ trợ. Chỉ hỗ trợ: {', '.join(sorted(ALLOWED_EXTENSIONS))}")

        byte_len = len(file_bytes)
        if byte_len == 0:
            raise StorageError("Tệp tải lên rỗng (0 bytes).")

        if byte_len > MAX_FILE_SIZE_BYTES:
            max_mb = MAX_FILE_SIZE_BYTES // (1024 * 1024)
            raise StorageError(f"Dung lượng tệp ({byte_len // (1024 * 1024)} MB) vượt quá giới hạn cho phép ({max_mb} MB).")

        # Magic bytes validation to reject spoofed extensions
        if ext == "pdf":
            if not file_bytes.startswith(b"%PDF"):
                raise StorageError("Tệp giả mạo phần mở rộng: nội dung không phải định dạng PDF chuẩn.")
        elif ext == "png":
            if not file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                raise StorageError("Tệp giả mạo phần mở rộng: nội dung không phải định dạng PNG chuẩn.")
        elif ext in ("jpg", "jpeg"):
            if not file_bytes.startswith(b"\xff\xd8\xff"):
                raise StorageError("Tệp giả mạo phần mở rộng: nội dung không phải định dạng JPEG chuẩn.")
        elif ext in ("xlsx", "docx"):
            if not (file_bytes.startswith(b"PK\x03\x04") or file_bytes.startswith(b"PK\x05\x06") or file_bytes.startswith(b"PK\x07\x08")):
                raise StorageError(f"Tệp giả mạo phần mở rộng: nội dung không phải định dạng Office Open XML ({ext.upper()}) chuẩn.")
            
            # Zip-bomb inspection
            try:
                with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                    total_uncompressed = 0
                    for info in zf.infolist():
                        # Prevent traversal inside zip
                        if info.filename.startswith(("/", "\\")) or ".." in info.filename:
                            raise StorageError("Tệp nén chứa đường dẫn không an toàn (Zip Path Traversal).")
                        total_uncompressed += info.file_size
                        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                            raise StorageError("Phát hiện nguy cơ tệp nén độc hại (Zip-bomb: kích thước giải nén vượt quá 100MB).")
                    
                    if byte_len > 0 and total_uncompressed > 10 * 1024 * 1024:
                        ratio = total_uncompressed / byte_len
                        if ratio > 50.0:
                            raise StorageError(f"Phát hiện nguy cơ tệp nén độc hại (Zip-bomb: tỷ lệ nén bất thường {ratio:.1f}x).")
            except zipfile.BadZipFile:
                raise StorageError("Tệp Office bị hỏng hoặc định dạng zip không hợp lệ.")
        elif ext == "xml":
            stripped = file_bytes.lstrip(b"\xef\xbb\xbf \t\r\n")
            if not stripped.startswith(b"<"):
                raise StorageError("Tệp giả mạo phần mở rộng: nội dung không phải định dạng XML chuẩn.")
            if re.search(rb"<!(?:ENTITY|DOCTYPE)\b", file_bytes, re.IGNORECASE):
                raise StorageError("Từ chối tệp XML chứa khai báo DTD/ENTITY không an toàn (XXE defense).")
        elif ext == "xls":
            if not (file_bytes.startswith(b"\xd0\xcf\x11\xe0") or file_bytes.startswith(b"\x09\x08\x00\x00")):
                raise StorageError("Tệp giả mạo phần mở rộng: nội dung không phải định dạng Excel XLS chuẩn.")
        elif ext == "csv":
            # Reject dangerous binary headers
            if file_bytes.startswith((b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe", b"<!DOCTYPE", b"<html")):
                raise StorageError("Tệp giả mạo phần mở rộng: nội dung tệp CSV chứa dữ liệu thực thi hoặc mã web.")

        return ext

    @staticmethod
    def is_supabase_storage() -> bool:
        """Return True when Supabase Storage REST backend is active."""
        return is_supabase_storage()

    @staticmethod
    def is_remote_uri(storage_path: Optional[str]) -> bool:
        """Return True when path is a Supabase Storage URI (`supabase://...`)."""
        return isinstance(storage_path, str) and storage_path.startswith(SUPABASE_URI_PREFIX)

    @staticmethod
    def validate_sha256_hex(sha256: str) -> str:
        """Normalize and validate 64-character SHA-256 hex digest."""
        if not sha256 or not isinstance(sha256, str):
            raise StorageError("Thiếu mã băm SHA-256 hợp lệ.")
        normalized = sha256.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", normalized):
            raise StorageError("Định dạng mã băm SHA-256 không hợp lệ (phải gồm 64 ký tự hex).")
        return normalized

    @staticmethod
    def guess_mime_type(ext: str) -> str:
        """Map validated extension to canonical MIME type."""
        clean_ext = (ext or "").strip().lstrip(".").lower()
        mapping = {
            "pdf": "application/pdf",
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "xml": "application/xml",
            "csv": "text/csv",
            "xls": "application/vnd.ms-excel",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        }
        return mapping.get(clean_ext, f"application/{clean_ext or 'octet-stream'}")

    @classmethod
    def build_object_path(cls, workspace_id: str, sha256: str, ext: str, *, allow_zip: bool = False) -> str:
        """Build tenant-isolated CAS object key `<ws_id>/<sha256[:2]>/<sha256>.<ext>`."""
        ws = _validate_safe_segment(workspace_id, "workspace_id")
        clean_sha = cls.validate_sha256_hex(sha256)
        clean_ext = _validate_safe_segment(ext.lower().lstrip("."), "ext").lower()
        allowed = ALLOWED_EXTENSIONS | ({"zip"} if allow_zip else set())
        if clean_ext not in allowed:
            raise StorageError(f"Định dạng tệp '.{clean_ext}' không được hỗ trợ.")
        return f"{ws}/{clean_sha[:2]}/{clean_sha}.{clean_ext}"

    @classmethod
    def build_export_object_path(cls, workspace_id: str, filename: str) -> str:
        """Build tenant-isolated export object key `<ws_id>/exports/<filename>`."""
        ws = _validate_safe_segment(workspace_id, "workspace_id")
        clean_filename = cls.sanitize_filename(filename)
        return f"{ws}/exports/{clean_filename}"

    @staticmethod
    def build_supabase_uri(bucket: str, object_path: str) -> str:
        """Format canonical `supabase://<bucket>/<object_path>` URI."""
        safe_bucket = _validate_safe_segment(bucket, "bucket")
        rel = str(object_path or "").strip().lstrip("/")
        if not rel or "\0" in rel or ".." in rel.split("/"):
            raise StorageError("Object path không hợp lệ.")
        return f"{SUPABASE_URI_PREFIX}{safe_bucket}/{rel}"

    @staticmethod
    def parse_supabase_uri(storage_uri: str) -> Tuple[str, str]:
        """Parse and validate `(bucket, object_path)` from `supabase://<bucket>/<object_path>`."""
        if not isinstance(storage_uri, str) or not storage_uri.startswith(SUPABASE_URI_PREFIX):
            raise StorageError("URI lưu trữ Supabase không hợp lệ.")
        rest = storage_uri[len(SUPABASE_URI_PREFIX):]
        if "/" not in rest:
            raise StorageError("URI lưu trữ thiếu object path.")
        bucket_raw, obj_path = rest.split("/", 1)
        bucket = _validate_safe_segment(bucket_raw, "bucket")
        if (
            not obj_path
            or "\0" in obj_path
            or "\\" in obj_path
            or obj_path.startswith("/")
            or any(part in ("", ".", "..") for part in obj_path.split("/"))
        ):
            raise StorageError("Object path trong URI Supabase không an toàn.")
        return bucket, obj_path

    @staticmethod
    def _normalize_supabase_signed_url(base_url: str, raw_url: str) -> str:
        clean_base = base_url.rstrip("/")
        raw = str(raw_url or "").strip()
        if not raw:
            raise StorageError("Supabase Storage không trả về signed URL hợp lệ.")
        if raw.startswith(("https://", "http://")):
            return raw
        if raw.startswith("/storage/v1/"):
            return f"{clean_base}{raw}"
        if raw.startswith("/"):
            return f"{clean_base}/storage/v1{raw}"
        return f"{clean_base}/storage/v1/{raw.lstrip('/')}"

    @classmethod
    def _supabase_request(
        cls,
        method: str,
        path: str,
        *,
        body: Optional[bytes] = None,
        content_type: Optional[str] = None,
        extra_headers: Optional[Dict[str, str]] = None,
        max_response_bytes: Optional[int] = None,
    ) -> Tuple[int, bytes]:
        if not is_supabase_storage():
            raise StorageError("Chưa cấu hình SUPABASE_URL hoặc SUPABASE_SERVICE_ROLE_KEY.")
        base_url = get_supabase_url()
        service_key = get_supabase_service_key()
        target_url = f"{base_url}/storage/v1{path}"

        headers: Dict[str, str] = {
            "Authorization": f"Bearer {service_key}",
            "apikey": service_key,
        }
        if content_type:
            headers["Content-Type"] = content_type
        if extra_headers:
            headers.update(extra_headers)

        req = urllib.request.Request(target_url, data=body, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=SUPABASE_HTTP_TIMEOUT) as resp:
                status = getattr(resp, "status", None) or resp.getcode() or 200
                if max_response_bytes is not None:
                    cl_header = resp.headers.get("Content-Length") if getattr(resp, "headers", None) else None
                    if cl_header and cl_header.strip().isdigit() and int(cl_header.strip()) > max_response_bytes:
                        raise StorageError("Kích thước tệp tải về từ kho lưu trữ vượt quá giới hạn cho phép.")
                    chunks = []
                    total = 0
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_response_bytes:
                            raise StorageError("Kích thước tệp tải về từ kho lưu trữ vượt quá giới hạn cho phép.")
                        chunks.append(chunk)
                    payload = b"".join(chunks)
                else:
                    payload = resp.read()
                return int(status), payload
        except urllib.error.HTTPError as exc:
            err_body = b""
            try:
                err_body = exc.read(1024) or b""
            except Exception:
                pass
            lower_err = err_body.decode("utf-8", errors="replace").lower()
            if method.upper() == "GET" and (
                exc.code == 404
                or (exc.code == 400 and ("not_found" in lower_err or "not found" in lower_err))
            ):
                raise FileNotFoundError("Tệp không tồn tại trên kho lưu trữ từ xa.") from exc
            raise StorageError(f"Lỗi Supabase Storage HTTP {exc.code} khi gọi {method.upper()}.") from exc
        except urllib.error.URLError as exc:
            raise StorageError(f"Không thể kết nối Supabase Storage: {exc.reason}") from exc

    @classmethod
    def create_signed_upload_url(
        cls,
        workspace_id: str,
        filename: str,
        sha256: str,
        size_bytes: int,
        *,
        allow_zip: bool = False,
    ) -> Dict[str, Any]:
        """Generate a one-shot presigned PUT upload URL scoped to `<workspace_id>/<sha256[:2]>/<sha256>.<ext>`."""
        clean_filename = cls.sanitize_filename(filename)
        if "." not in clean_filename:
            raise StorageError("Tên tệp thiếu phần mở rộng hợp lệ.")
        ext = clean_filename.rsplit(".", 1)[-1].lower().strip()
        allowed = ALLOWED_EXTENSIONS | ({"zip"} if allow_zip else set())
        if ext not in allowed:
            raise StorageError(
                f"Định dạng tệp '.{ext}' không được hỗ trợ. Chỉ hỗ trợ: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
            )
        try:
            parsed_size = int(size_bytes)
        except (TypeError, ValueError):
            raise StorageError("Dung lượng tệp (size_bytes) không hợp lệ.")
        if parsed_size <= 0:
            raise StorageError("Tệp tải lên rỗng (0 bytes).")
        if parsed_size > MAX_FILE_SIZE_BYTES:
            max_mb = MAX_FILE_SIZE_BYTES // (1024 * 1024)
            raise StorageError(f"Dung lượng tệp vượt quá giới hạn cho phép ({max_mb} MB).")

        clean_sha = cls.validate_sha256_hex(sha256)
        bucket = get_supabase_bucket()
        object_path = cls.build_object_path(workspace_id, clean_sha, ext, allow_zip=allow_zip)
        storage_uri = cls.build_supabase_uri(bucket, object_path)

        api_path = f"/object/upload/sign/{urllib.parse.quote(bucket, safe='')}/{urllib.parse.quote(object_path, safe='/')}"
        _, raw_payload = cls._supabase_request(
            "POST",
            api_path,
            body=b"{}",
            content_type="application/json",
            extra_headers={"x-upsert": "true"},
        )
        try:
            data = json.loads(raw_payload.decode("utf-8"))
        except Exception as exc:
            raise StorageError("Phản hồi JSON từ Supabase create_signed_upload_url không hợp lệ.") from exc

        signed_raw = data.get("url") or data.get("signedURL") or data.get("signedUrl")
        signed_url = cls._normalize_supabase_signed_url(get_supabase_url(), signed_raw)
        return {
            "signed_url": signed_url,
            "token": data.get("token") or "",
            "bucket": bucket,
            "object_path": object_path,
            "storage_uri": storage_uri,
            "sha256": clean_sha,
            "ext": ext,
            "clean_filename": clean_filename,
        }

    @classmethod
    def upload_object(
        cls,
        bucket: str,
        object_path: str,
        file_bytes: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Upload raw object bytes directly via Supabase Storage REST API."""
        storage_uri = cls.build_supabase_uri(bucket, object_path)
        parsed_bucket, parsed_path = cls.parse_supabase_uri(storage_uri)
        api_path = f"/object/{urllib.parse.quote(parsed_bucket, safe='')}/{urllib.parse.quote(parsed_path, safe='/')}"
        cls._supabase_request(
            "POST",
            api_path,
            body=file_bytes,
            content_type=content_type or "application/octet-stream",
            extra_headers={"x-upsert": "true"},
        )
        return storage_uri

    @classmethod
    def download_object(
        cls,
        storage_uri: str,
        *,
        max_bytes: int = MAX_FILE_SIZE_BYTES,
    ) -> bytes:
        """Download raw object bytes from authenticated Supabase Storage endpoint."""
        bucket, object_path = cls.parse_supabase_uri(storage_uri)
        api_path = (
            f"/object/authenticated/{urllib.parse.quote(bucket, safe='')}/"
            f"{urllib.parse.quote(object_path, safe='/')}"
        )
        _, payload = cls._supabase_request("GET", api_path, max_response_bytes=max_bytes)
        return payload

    @classmethod
    def create_signed_download_url(
        cls,
        storage_uri: str,
        *,
        expires_in: int = 120,
        download_filename: Optional[str] = None,
    ) -> str:
        """Create a short-lived signed download URL for browser direct download / redirect."""
        bucket, object_path = cls.parse_supabase_uri(storage_uri)
        api_path = f"/object/sign/{urllib.parse.quote(bucket, safe='')}/{urllib.parse.quote(object_path, safe='/')}"
        _, raw_payload = cls._supabase_request(
            "POST",
            api_path,
            body=json.dumps({"expiresIn": max(1, int(expires_in))}).encode("utf-8"),
            content_type="application/json",
        )
        try:
            data = json.loads(raw_payload.decode("utf-8"))
        except Exception as exc:
            raise StorageError("Phản hồi JSON từ Supabase create_signed_download_url không hợp lệ.") from exc

        signed_raw = data.get("signedURL") or data.get("signedUrl") or data.get("url")
        signed_url = cls._normalize_supabase_signed_url(get_supabase_url(), signed_raw)
        if download_filename:
            clean_name = cls.sanitize_filename(download_filename)
            sep = "&" if "?" in signed_url else "?"
            signed_url = f"{signed_url}{sep}download={urllib.parse.quote(clean_name)}"
        return signed_url

    @classmethod
    def delete_object(cls, storage_uri: str) -> bool:
        """Best-effort delete of an object in Supabase Storage (used to purge unverified/corrupt uploads)."""
        try:
            bucket, object_path = cls.parse_supabase_uri(storage_uri)
            api_path = f"/object/{urllib.parse.quote(bucket, safe='')}"
            cls._supabase_request(
                "DELETE",
                api_path,
                body=json.dumps({"prefixes": [object_path]}).encode("utf-8"),
                content_type="application/json",
            )
            return True
        except Exception:
            return False

    @classmethod
    def save_file(cls, workspace_id: str, filename: str, file_bytes: bytes) -> Tuple[str, str, str, bool]:
        """
        Saves file to active CAS backend (Supabase Storage when configured, otherwise local CAS).
        Returns: (storage_path_or_uri, sha256_hash, ext, is_duplicate)
        """
        ws = _validate_safe_segment(workspace_id, "workspace_id")
        clean_filename = cls.sanitize_filename(filename)
        ext = cls.validate_file(clean_filename, file_bytes)
        sha256 = cls.compute_sha256(file_bytes)

        if is_supabase_storage():
            bucket = get_supabase_bucket()
            object_path = cls.build_object_path(ws, sha256, ext)
            storage_uri = cls.upload_object(
                bucket,
                object_path,
                file_bytes,
                content_type=cls.guess_mime_type(ext),
            )
            return storage_uri, sha256, ext, False

        # Local CAS layout: <storage>/<ws>/<sha256[:2]>/<sha256>.<ext>
        storage_root = _active_storage_dir()
        storage_root.mkdir(parents=True, exist_ok=True)
        prefix = sha256[:2]
        ws_dir = (storage_root / ws / prefix).resolve()

        # Path traversal prevention
        try:
            ws_dir.relative_to(storage_root.resolve())
        except ValueError:
            raise StorageError("Phát hiện lỗi bảo mật: Path traversal attempt.")

        ws_dir.mkdir(parents=True, exist_ok=True)
        target_path = ws_dir / f"{sha256}.{ext}"

        is_duplicate = target_path.exists()
        if not is_duplicate:
            target_path.write_bytes(file_bytes)

        rel_path = str(target_path.relative_to(storage_root.parent))
        return rel_path, sha256, ext, is_duplicate

    @classmethod
    def save_export_file(
        cls,
        workspace_id: str,
        filename: str,
        file_bytes: bytes,
        *,
        local_export_dir: Path,
    ) -> str:
        """Save generated export artifact either to Supabase Storage or local export directory."""
        ws = _validate_safe_segment(workspace_id, "workspace_id")
        clean_filename = cls.sanitize_filename(filename)
        ext = clean_filename.rsplit(".", 1)[-1].lower() if "." in clean_filename else "bin"

        if is_supabase_storage():
            bucket = get_supabase_bucket()
            object_path = cls.build_export_object_path(ws, clean_filename)
            return cls.upload_object(
                bucket,
                object_path,
                file_bytes,
                content_type=cls.guess_mime_type(ext),
            )

        export_root = local_export_dir.resolve()
        ws_export_dir = (export_root / ws).resolve()
        try:
            ws_export_dir.relative_to(export_root)
        except ValueError:
            raise StorageError("Đường dẫn xuất tệp không an toàn.")
        ws_export_dir.mkdir(parents=True, exist_ok=True)
        target_path = (ws_export_dir / clean_filename).resolve()
        try:
            target_path.relative_to(ws_export_dir)
        except ValueError:
            raise StorageError("Tên tệp xuất không an toàn.")
        target_path.write_bytes(file_bytes)
        return str(target_path)

    @classmethod
    def read_bytes(cls, storage_path: str, *, max_bytes: int = MAX_FILE_SIZE_BYTES) -> bytes:
        """Read document bytes transparently from Supabase Storage URI or local CAS."""
        if cls.is_remote_uri(storage_path):
            return cls.download_object(storage_path, max_bytes=max_bytes)

        abs_path = cls.get_absolute_path(storage_path)
        if not abs_path.is_file():
            raise FileNotFoundError(f"Tệp không tồn tại trên ổ cứng: {storage_path}")
        return abs_path.read_bytes()

    @classmethod
    def get_absolute_path(cls, relative_storage_path: str) -> Path:
        """Converts relative local storage path back to an absolute Path securely."""
        if cls.is_remote_uri(relative_storage_path):
            raise StorageError("Đường dẫn tệp từ xa không phải đường dẫn cục bộ.")
        base_parent = _active_storage_dir().parent.resolve()
        abs_path = (base_parent / relative_storage_path).resolve()
        try:
            abs_path.relative_to(base_parent)
        except ValueError:
            raise StorageError("Đường dẫn tệp không an toàn.")
        return abs_path
