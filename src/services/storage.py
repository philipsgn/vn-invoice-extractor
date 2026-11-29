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
import os
import re
import hashlib
import zipfile
import unicodedata
from pathlib import Path
from typing import Tuple

ALLOWED_EXTENSIONS = {
    "pdf", "png", "jpg", "jpeg", "xlsx", "xls", "csv", "docx", "xml"
}
MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024       # 25 MB max upload
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024   # 100 MB max uncompressed for zip

_DEFAULT_STORAGE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "storage"
BASE_STORAGE_DIR = Path(os.environ.get("VN_STORAGE_DIR", str(_DEFAULT_STORAGE_DIR)))
BASE_STORAGE_DIR.mkdir(parents=True, exist_ok=True)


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
            if b"<!ENTITY" in file_bytes[:4096].upper() or b"<!DOCTYPE" in file_bytes[:4096].upper():
                raise StorageError("Từ chối tệp XML chứa khai báo DTD/ENTITY không an toàn (XXE defense).")
        elif ext == "xls":
            if not (file_bytes.startswith(b"\xd0\xcf\x11\xe0") or file_bytes.startswith(b"\x09\x08\x00\x00")):
                raise StorageError("Tệp giả mạo phần mở rộng: nội dung không phải định dạng Excel XLS chuẩn.")
        elif ext == "csv":
            # Reject dangerous binary headers
            if file_bytes.startswith((b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe", b"<!DOCTYPE", b"<html")):
                raise StorageError("Tệp giả mạo phần mở rộng: nội dung tệp CSV chứa dữ liệu thực thi hoặc mã web.")

        return ext

    @classmethod
    def save_file(cls, workspace_id: str, filename: str, file_bytes: bytes) -> Tuple[str, str, str, bool]:
        """
        Saves file to Content-Addressed storage.
        Returns: (relative_file_path, sha256_hash, ext, is_duplicate)
        """
        clean_filename = cls.sanitize_filename(filename)
        ext = cls.validate_file(clean_filename, file_bytes)
        sha256 = cls.compute_sha256(file_bytes)

        # Folder layout: <storage>/<ws>/<sha256[:2]>/<sha256>.<ext>
        storage_root = _active_storage_dir()
        storage_root.mkdir(parents=True, exist_ok=True)
        prefix = sha256[:2]
        ws_dir = (storage_root / workspace_id / prefix).resolve()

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
    def get_absolute_path(cls, relative_storage_path: str) -> Path:
        """Converts relative storage path back to an absolute Path securely."""
        base_parent = _active_storage_dir().parent.resolve()
        abs_path = (base_parent / relative_storage_path).resolve()
        try:
            abs_path.relative_to(base_parent)
        except ValueError:
            raise StorageError("Đường dẫn tệp không an toàn.")
        return abs_path
