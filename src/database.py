# -*- coding: utf-8 -*-
"""
Database Manager - SQLite WAL mode with Connection Context and Migrations.
Guarantees thread-safe access, WAL pragma setup, and clean transactions.
"""
import os
import sqlite3
import threading
from pathlib import Path
from contextlib import contextmanager
from typing import Generator, Optional

from src.data_paths import DB_PATH, DATA_DIR, require_persistent_storage, validate_persistent_storage

DB_DIR = DATA_DIR
DB_DIR.mkdir(parents=True, exist_ok=True)

_local = threading.local()

def reset_connection():
    """Close and reset thread-local SQLite connection."""
    conn = getattr(_local, "connection", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
        _local.connection = None

def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """Get or create a thread-local SQLite connection configured with WAL."""
    path = str(db_path or DB_PATH)
    if not hasattr(_local, "connection") or _local.connection is None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        if require_persistent_storage():
            validate_persistent_storage()
        conn = sqlite3.connect(path, timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        
        # Enforce SQLite WAL & performance pragmas
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA cache_size = -32000;")  # 32MB cache
        conn.execute("PRAGMA temp_store = MEMORY;")
        
        _local.connection = conn
    return _local.connection

@contextmanager
def get_db_cursor(commit: bool = True) -> Generator[sqlite3.Cursor, None, None]:
    """Context manager for safe database transactions."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        yield cursor
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise

def run_migrations(migrations_dir: Optional[Path] = None):
    """Executes all pending migration SQL files in chronological order."""
    mig_dir = migrations_dir or (Path(__file__).resolve().parent.parent / "migrations")
    mig_dir.mkdir(parents=True, exist_ok=True)
    
    conn = get_connection()
    with conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
        """)
        
        applied_rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
        applied_versions = {row["version"] for row in applied_rows}
        
        sql_files = sorted(mig_dir.glob("*.sql"), key=lambda p: p.name)
        for sql_file in sql_files:
            try:
                version = int(sql_file.name.split("_")[0])
            except (ValueError, IndexError):
                continue
                
            if version not in applied_versions:
                sql_content = sql_file.read_text(encoding="utf-8")
                conn.executescript(sql_content)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
                    (version, sql_file.name)
                )

if __name__ == "__main__":
    run_migrations()
    print(f"Database initialized at {DB_PATH}")
