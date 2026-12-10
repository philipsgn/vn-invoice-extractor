# -*- coding: utf-8 -*-
"""
Database Manager - Dual-Backend (Local SQLite WAL + Cloud PostgreSQL/Supabase).
Guarantees thread-safe access, WAL pragma setup on SQLite, advisory write locks,
and chronological migrations across both SQLite (`migrations/`) and Postgres (`migrations_pg/`).
"""
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator, Iterable, Optional

from src.data_paths import DB_PATH, DATA_DIR, require_persistent_storage, validate_persistent_storage


def get_database_url() -> str:
    """Return configured DATABASE_URL (empty string when running local SQLite)."""
    return os.environ.get("DATABASE_URL", "").strip()


def is_postgres() -> bool:
    """Return True when DATABASE_URL targets PostgreSQL / Supabase."""
    return get_database_url().lower().startswith(("postgres://", "postgresql://"))


DB_DIR = DATA_DIR
if not is_postgres():
    try:
        DB_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

_local = threading.local()


class _HybridRow(dict):
    """Dict row supporting both key lookup (`row['col']`) and index lookup (`row[0]`)."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, (int, slice)):
            return list(self.values())[key]
        return super().__getitem__(key)


def translate_sql_for_postgres(sql: str) -> str:
    """
    Convert SQLite `?` placeholders to PostgreSQL `%s` and escape literal `%` as `%%`
    without altering `?` inside quoted literals, quoted identifiers, or SQL comments.
    """
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # Single-quoted string literal (handles '' escapes)
        if ch == "'":
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                if c == "%":
                    out.append("%%")
                else:
                    out.append(c)
                i += 1
                if c == "'":
                    if i < n and sql[i] == "'":
                        out.append("'")
                        i += 1
                    else:
                        break
            continue

        # Double-quoted identifier (handles "" escapes)
        if ch == '"':
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                out.append("%%" if c == "%" else c)
                i += 1
                if c == '"':
                    if i < n and sql[i] == '"':
                        out.append('"')
                        i += 1
                    else:
                        break
            continue

        # Single-line comment --
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            out.append("--")
            i += 2
            while i < n:
                c = sql[i]
                out.append("%%" if c == "%" else c)
                i += 1
                if c == "\n":
                    break
            continue

        # Block comment /* ... */
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            out.append("/*")
            i += 2
            while i < n:
                if sql[i] == "*" and i + 1 < n and sql[i + 1] == "/":
                    out.append("*/")
                    i += 2
                    break
                c = sql[i]
                out.append("%%" if c == "%" else c)
                i += 1
            continue

        if ch == "?":
            out.append("%s")
            i += 1
            continue

        if ch == "%":
            out.append("%%")
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


class _PgCursorWrapper:
    """Thin sqlite3.Cursor-compatible wrapper around a psycopg cursor."""

    def __init__(self, pg_cursor: Any):
        self._cur = pg_cursor

    def execute(self, sql: str, params: Any = None) -> "_PgCursorWrapper":
        if params is None:
            self._cur.execute(sql)
        else:
            pg_sql = translate_sql_for_postgres(sql)
            self._cur.execute(pg_sql, tuple(params) if not isinstance(params, (tuple, dict)) else params)
        return self

    def executemany(self, sql: str, seq_of_params: Iterable[Any]) -> "_PgCursorWrapper":
        pg_sql = translate_sql_for_postgres(sql)
        self._cur.executemany(pg_sql, seq_of_params)
        return self

    def fetchone(self) -> Optional[_HybridRow]:
        row = self._cur.fetchone()
        if row is None:
            return None
        return row if isinstance(row, _HybridRow) else _HybridRow(row)

    def fetchall(self) -> list[_HybridRow]:
        return [r if isinstance(r, _HybridRow) else _HybridRow(r) for r in self._cur.fetchall()]

    def fetchmany(self, size: Optional[int] = None) -> list[_HybridRow]:
        rows = self._cur.fetchmany(size) if size is not None else self._cur.fetchmany()
        return [r if isinstance(r, _HybridRow) else _HybridRow(r) for r in rows]

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    @property
    def description(self) -> Any:
        return self._cur.description

    def close(self) -> None:
        self._cur.close()

    def __iter__(self):
        for r in self._cur:
            yield r if isinstance(r, _HybridRow) else _HybridRow(r)


class _PgConnectionWrapper:
    """Thin sqlite3.Connection-compatible wrapper around a psycopg connection."""

    def __init__(self, pg_conn: Any):
        self._conn = pg_conn

    def cursor(self) -> _PgCursorWrapper:
        return _PgCursorWrapper(self._conn.cursor())

    def execute(self, sql: str, params: Any = None) -> _PgCursorWrapper:
        cur = self.cursor()
        return cur.execute(sql, params)

    def executescript(self, sql_script: str) -> None:
        with self._conn.cursor() as cur:
            cur.execute(sql_script)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "_PgConnectionWrapper":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()


def begin_write_lock(cur: Any, lock_key: str = "global") -> None:
    """Acquire serialized transaction write lock (BEGIN IMMEDIATE on SQLite, advisory xact lock on Postgres)."""
    if is_postgres():
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (lock_key,))
    else:
        cur.execute("BEGIN IMMEDIATE")


def table_exists(cur: Any, table_name: str) -> bool:
    """Check table existence portably across SQLite and PostgreSQL."""
    if is_postgres():
        cur.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?",
            (table_name,),
        )
    else:
        cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        )
    return bool(cur.fetchone())


def reset_connection():
    """Close and reset thread-local database connection."""
    conn = getattr(_local, "connection", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
        _local.connection = None


def get_connection(db_path: Optional[Path] = None) -> Any:
    """Get or create a thread-local connection (SQLite WAL locally, PostgreSQL when DATABASE_URL is set)."""
    if is_postgres():
        if not hasattr(_local, "connection") or _local.connection is None:
            import psycopg
            from psycopg.rows import dict_row

            pg_conn = psycopg.connect(
                get_database_url(), row_factory=dict_row, autocommit=False,
                prepare_threshold=None,
            )
            _local.connection = _PgConnectionWrapper(pg_conn)
        return _local.connection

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
def get_db_cursor(commit: bool = True) -> Generator[Any, None, None]:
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
    pg = is_postgres()
    default_subdir = "migrations_pg" if pg else "migrations"
    mig_dir = migrations_dir or (Path(__file__).resolve().parent.parent / default_subdir)
    if not pg:
        mig_dir.mkdir(parents=True, exist_ok=True)

    conn = get_connection()
    with conn:
        if pg:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
        else:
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
                    (version, sql_file.name),
                )


if __name__ == "__main__":
    run_migrations()
    target = get_database_url() if is_postgres() else DB_PATH
    print(f"Database initialized at {target}")
