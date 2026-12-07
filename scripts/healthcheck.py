#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Comprehensive Health Check for VN-Invoice-Extractor.
Inspects Database, Job Queue, Extraction & Embedding Models, Vector Store, and Storage Disk.
Can be executed as CLI script or imported into Flask endpoint.
"""
import os
import sys
import shutil
import sqlite3
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from src.data_paths import (
    DATA_DIR, DB_PATH, STORAGE_DIR, filesystem_type,
    persistent_mount_point, require_persistent_storage,
)

try:
    from src.database import is_postgres, get_db_cursor
except Exception:
    def is_postgres() -> bool:
        return False

    get_db_cursor = None  # type: ignore[assignment]

try:
    from src.services.storage import is_supabase_storage as is_supabase_storage_enabled
except Exception:
    def is_supabase_storage_enabled() -> bool:
        return False

try:
    from src.jobs.remote_worker import is_remote_worker_enabled
except Exception:
    def is_remote_worker_enabled() -> bool:
        return False


def check_system_health() -> Dict[str, Any]:
    """Inspects all core components and aggregates status."""
    health: Dict[str, Any] = {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "components": {}
    }
    is_degraded = False

    pg_active = bool(is_postgres())
    supa_active = bool(is_supabase_storage_enabled())
    worker_active = bool(is_remote_worker_enabled())
    serverless_mode = (
        os.getenv("VERCEL") == "1"
        or os.getenv("VNEXTRACT_SERVERLESS") == "1"
    )

    if pg_active:
        health["components"]["persistent_storage"] = {
            "status": "ok",
            "required": False,
            "backend": "cloud_split",
            "storage_backend": "supabase" if supa_active else "local",
            "mounted": True,
            "filesystem": "cloud",
            "writable": True,
            "database_on_data_dir": False,
            "files_on_data_dir": False,
        }
    else:
        mount_point = persistent_mount_point(DATA_DIR)
        persistence_required = require_persistent_storage()
        db_on_data_dir = DB_PATH.resolve().is_relative_to(DATA_DIR.resolve())
        files_on_data_dir = STORAGE_DIR.resolve().is_relative_to(DATA_DIR.resolve())
        mounted_fs = filesystem_type(mount_point) if mount_point else None
        data_dir_writable = os.access(DATA_DIR, os.W_OK) if DATA_DIR.exists() else False
        persistence_ready = bool(
            mount_point and mounted_fs in {"ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "zfs"}
            and data_dir_writable
            and db_on_data_dir and files_on_data_dir
        )
        persistence_status = "ok" if persistence_ready else "warning"
        if persistence_required and not persistence_ready:
            persistence_status = "error"
            is_degraded = True
        health["components"]["persistent_storage"] = {
            "status": persistence_status,
            "required": persistence_required,
            "mounted": bool(mount_point),
            "filesystem": mounted_fs,
            "writable": data_dir_writable,
            "database_on_data_dir": db_on_data_dir,
            "files_on_data_dir": files_on_data_dir,
        }

    # 1. Database Check
    if pg_active and get_db_cursor is not None:
        db_status: Dict[str, Any] = {"status": "ok", "backend": "postgresql", "tables": 0}
        try:
            with get_db_cursor(commit=False) as cur:
                cur.execute(
                    "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
                )
                row = cur.fetchone()
                db_status["tables"] = int(row[0]) if row else 0
        except Exception as e:
            db_status["status"] = "error"
            db_status["error"] = str(e)
            is_degraded = True
    else:
        db_status = {"status": "ok", "wal": False, "integrity": "unknown", "tables": 0}
        try:
            if not DB_PATH.exists():
                db_status["status"] = "error"
                db_status["error"] = "Database file missing"
                is_degraded = True
            else:
                conn = sqlite3.connect(str(DB_PATH), timeout=3.0)
                try:
                    cur = conn.cursor()
                    cur.execute("PRAGMA journal_mode;")
                    jm = cur.fetchone()[0]
                    db_status["wal"] = (jm.lower() == "wal")

                    cur.execute("PRAGMA integrity_check;")
                    ic = cur.fetchone()[0]
                    db_status["integrity"] = ic

                    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table';")
                    db_status["tables"] = cur.fetchone()[0]

                    if ic.lower() != "ok":
                        db_status["status"] = "error"
                        is_degraded = True
                finally:
                    conn.close()
        except Exception as e:
            db_status["status"] = "error"
            db_status["error"] = str(e)
            is_degraded = True
    health["components"]["database"] = db_status

    # 2. Queue Check
    queue_status = {"status": "ok", "pending": 0, "processing": 0, "failed": 0, "done": 0}
    try:
        if pg_active and get_db_cursor is not None:
            with get_db_cursor(commit=False) as cur:
                cur.execute("SELECT status, count(*) FROM jobs GROUP BY status")
                for st, cnt in cur.fetchall():
                    if st in queue_status:
                        queue_status[st] = cnt
        elif DB_PATH.exists():
            conn = sqlite3.connect(str(DB_PATH), timeout=3.0)
            try:
                cur = conn.cursor()
                cur.execute("SELECT status, count(*) FROM jobs GROUP BY status;")
                for st, cnt in cur.fetchall():
                    if st in queue_status:
                        queue_status[st] = cnt
            finally:
                conn.close()
    except Exception as e:
        queue_status["status"] = "warning"
        queue_status["error"] = str(e)
    health["components"]["queue"] = queue_status

    # 3. Models Check
    all_in_one_env = os.environ.get("MODEL_PATH_ALL_IN_ONE", "").strip()
    all_in_one_dir = Path(all_in_one_env) if all_in_one_env else (PROJECT_ROOT / "models" / "layoutlmv3_all_in_one")
    model_dir = PROJECT_ROOT / "model_final_layoutlmv3"
    weight_files = ("model.safetensors", "pytorch_model.bin")
    has_weights = any(
        d.is_dir() and any((d / w).is_file() for w in weight_files)
        for d in (all_in_one_dir, model_dir)
    )
    models_status = {
        "status": "ok",
        "layoutlmv3_present": has_weights,
        "remote_worker_enabled": worker_active,
        "cpu_threads": 2,
        "embedder": "intfloat/multilingual-e5-small (CPU lazy / 384D)",
        "copilot": "Qwen 2.5 1.5B GGUF with Structured Template Fallback"
    }
    health["components"]["models"] = models_status

    # 4. Vector Store Check
    vector_status = {"status": "ok", "total_chunks": 0, "embedding_dim": 384}
    try:
        if pg_active and get_db_cursor is not None:
            with get_db_cursor(commit=False) as cur:
                cur.execute("SELECT count(*) FROM rag_chunks")
                row = cur.fetchone()
                vector_status["total_chunks"] = int(row[0]) if row else 0
        elif DB_PATH.exists():
            conn = sqlite3.connect(str(DB_PATH), timeout=3.0)
            try:
                cur = conn.cursor()
                cur.execute("SELECT count(*) FROM rag_chunks;")
                vector_status["total_chunks"] = cur.fetchone()[0]
            finally:
                conn.close()
    except Exception as e:
        vector_status["status"] = "warning"
        vector_status["error"] = str(e)
    health["components"]["vector_store"] = vector_status

    # 5. Disk Space Check
    disk_target = DATA_DIR if DATA_DIR.exists() else (Path(tempfile.gettempdir()) if serverless_mode else PROJECT_ROOT)
    try:
        total, used, free = shutil.disk_usage(str(disk_target))
        free_gb = round(free / (1024 ** 3), 2)
        total_gb = round(total / (1024 ** 3), 2)
        free_pct = round((free / total) * 100, 1)

        disk_status = {
            "status": "ok" if free_gb >= 1.0 else "warning",
            "free_gb": free_gb,
            "total_gb": total_gb,
            "free_percent": free_pct
        }
        if free_gb < 0.5:
            disk_status["status"] = "critical"
            is_degraded = True
    except Exception as e:
        disk_status = {"status": "warning", "error": str(e)}
    health["components"]["disk"] = disk_status

    health["components"]["cloud_split"] = {
        "serverless": serverless_mode,
        "db_backend": "postgresql" if pg_active else "sqlite",
        "storage_backend": "supabase" if supa_active else "local",
        "remote_worker_enabled": worker_active,
    }

    health["status"] = "degraded" if is_degraded else "healthy"
    return health

def print_health_report(health: Dict[str, Any]):
    print("=" * 60)
    print(f"VN-Invoice-Extractor Health Check — {health['status'].upper()}")
    print(f"Timestamp: {health['timestamp']}")
    print("=" * 60)
    for comp, details in health["components"].items():
        st = details.get("status", "unknown").upper()
        print(f"[{st:<7}] {comp.capitalize()}: {details}")
    print("=" * 60)

if __name__ == "__main__":
    report = check_system_health()
    print_health_report(report)
    sys.exit(0 if report["status"] == "healthy" else 1)
