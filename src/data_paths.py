# -*- coding: utf-8 -*-
"""Shared data paths and durable-volume checks for local and hosted runs."""
from __future__ import annotations

import os
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("VNEXTRACT_DATA_DIR", str(PROJECT_ROOT / "data"))).expanduser()
DB_PATH = Path(os.environ.get("VN_INVOICE_DB_PATH", str(DATA_DIR / "app.db"))).expanduser()
STORAGE_DIR = Path(os.environ.get("VN_STORAGE_DIR", str(DATA_DIR / "storage"))).expanduser()
_LOCAL_DURABLE_FILESYSTEMS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "zfs"}


def persistent_mount_point(data_dir: Path = DATA_DIR) -> Path | None:
    """Return the non-root mount containing data_dir, if there is one."""
    candidate = data_dir.resolve()
    while candidate != candidate.parent:
        if candidate != Path(candidate.anchor):
            try:
                if candidate.is_mount():
                    return candidate
            except NotImplementedError:
                return None
        candidate = candidate.parent
    return None


def filesystem_type(mount_point: Path) -> str | None:
    """Read the Linux mount type for a mount point without shelling out."""
    mounts_file = Path("/proc/mounts")
    if not mounts_file.is_file():
        return None
    target = str(mount_point.resolve())
    try:
        for line in mounts_file.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[1].replace("\\040", " ") == target:
                return parts[2].lower()
    except OSError:
        return None
    return None


def validate_persistent_storage() -> Path:
    """Fail closed if persistence is required but the configured volume is unsafe."""
    if not DB_PATH.resolve().is_relative_to(DATA_DIR.resolve()):
        raise RuntimeError("VN_INVOICE_DB_PATH must be inside VNEXTRACT_DATA_DIR when persistence is required.")
    if not STORAGE_DIR.resolve().is_relative_to(DATA_DIR.resolve()):
        raise RuntimeError("VN_STORAGE_DIR must be inside VNEXTRACT_DATA_DIR when persistence is required.")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    mount = persistent_mount_point(DATA_DIR)
    if mount is None:
        raise RuntimeError(
            "Persistent storage is required, but VNEXTRACT_DATA_DIR is not on a mounted volume. "
            "Attach a persistent local volume before starting the application."
        )
    fs_type = filesystem_type(mount)
    if fs_type not in _LOCAL_DURABLE_FILESYSTEMS:
        raise RuntimeError(
            f"SQLite WAL requires a supported local filesystem; mounted volume type "
            f"{fs_type or 'unknown'} at {mount} is not approved. Do not put the WAL database "
            "on a network or object-storage mount."
        )

    probe = DATA_DIR / f".vnextract-write-check-{uuid.uuid4().hex}"
    try:
        with probe.open("xb") as handle:
            handle.write(b"vnextract-storage-check")
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        try:
            probe.unlink()
        except FileNotFoundError:
            pass
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    return mount


def require_persistent_storage() -> bool:
    return os.environ.get("VNEXTRACT_REQUIRE_PERSISTENT_STORAGE", "0").strip() == "1"
