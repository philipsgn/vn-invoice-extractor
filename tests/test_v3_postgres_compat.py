# -*- coding: utf-8 -*-
"""Stage 1 unit & static-contract tests for VNExtract v3 PostgreSQL portability."""
from contextlib import contextmanager
from pathlib import Path
import re
import sys
import threading
import types
from unittest.mock import Mock

import pytest

import src.database as db
from src.verification.evidence_store import EvidenceStore


def test_postgres_connection_disables_prepared_statements(monkeypatch):
    connect = Mock()
    row_factory = object()
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=connect))
    monkeypatch.setitem(sys.modules, "psycopg.rows", types.SimpleNamespace(dict_row=row_factory))
    monkeypatch.setattr(db, "_local", threading.local())
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/audit_test")

    db.get_connection()

    connect.assert_called_once_with(
        "postgresql://localhost/audit_test", row_factory=row_factory,
        autocommit=False, prepare_threshold=None,
    )


MIGRATION_PG_PATH = Path(__file__).resolve().parent.parent / "migrations_pg" / "0001_v3_postgres_full.sql"

EXPECTED_DOMAIN_TABLES = {
    "users",
    "workspaces",
    "memberships",
    "folders",
    "documents",
    "jobs",
    "extractions",
    "line_items",
    "validations",
    "corrections",
    "audit_log",
    "bank_transactions",
    "reconciliations",
    "export_batches",
    "knowledge_bases",
    "rag_chunks",
    "copilot_sessions",
    "copilot_messages",
    "user_sessions",
    "auth_lockouts",
    "evidence_units",
    "verification_runs",
    "document_claims",
    "claim_evidences",
    "verification_source_snapshots",
    "match_runs",
    "match_links",
    "payment_allocations",
}


class _RecordingFakeCursor:
    def __init__(self, rows=None):
        self.calls = []
        self._rows = list(rows or [])

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return self

    def executemany(self, sql, seq_of_params):
        self.calls.append((sql, list(seq_of_params)))
        return self

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, size=None):
        return self._rows[:size] if size is not None else list(self._rows)


@pytest.mark.parametrize("replacement", [None, "new", "old"])
def test_bank_reservation_release_is_portable_and_workspace_scoped(replacement):
    import sqlite3
    from src.reconcile.bank_matcher import BankMatcher

    # Execute the actual SQL on a minimal isolated schema. Trace the release
    # statement through the PG adapter as well to catch SQLite-only IS NOT ?.
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript("""
            CREATE TABLE bank_transactions (id TEXT PRIMARY KEY, workspace_id TEXT, is_reconciled INTEGER);
            CREATE TABLE reconciliations (workspace_id TEXT, document_id TEXT, bank_transaction_id TEXT, reconcile_status TEXT);
            CREATE TABLE payment_allocations (workspace_id TEXT, bank_transaction_id TEXT, allocation_status TEXT);
            INSERT INTO bank_transactions VALUES ('old', 'ws-a', 1), ('new', 'ws-a', 0), ('foreign', 'ws-b', 1);
            INSERT INTO reconciliations VALUES ('ws-a', 'doc-a', 'old', 'matched'), ('ws-b', 'doc-a', 'foreign', 'matched');
        """)
        class TracedCursor:
            def __init__(self):
                self.cursor = conn.cursor()
                self.calls = []

            def execute(self, sql, params):
                self.calls.append((sql, params))
                self.cursor.execute(sql, params)

            @property
            def rowcount(self):
                return self.cursor.rowcount

        cur = TracedCursor()
        BankMatcher._reserve_transaction(cur, "ws-a", "doc-a", replacement)
        states = dict(conn.execute("SELECT id, is_reconciled FROM bank_transactions"))
        assert states == {"old": int(replacement == "old"), "new": int(replacement == "new"), "foreign": 1}
        recorder = _RecordingFakeCursor()
        pg_cur = db._PgCursorWrapper(recorder)
        for sql, params in cur.calls:
            pg_cur.execute(sql, params)
        assert all(not re.search(r"\bIS\s+NOT\s+%s", sql, re.I) for sql, _ in recorder.calls)
    finally:
        conn.close()


def test_translate_sql_for_postgres_placeholders_and_escaping():
    sql = (
        "SELECT * FROM docs WHERE workspace_id = ? "
        "AND title LIKE '%abc%' "
        "AND literal = 'literal?text' "
        "AND escaped = 'it''s ? ok' "
        "AND \"col?\" = ? -- comment ? 50%\n"
        "/* block ? 100% comment */"
    )
    translated = db.translate_sql_for_postgres(sql)

    assert "workspace_id = %s" in translated
    assert "LIKE '%%abc%%'" in translated
    assert "'literal?text'" in translated
    assert "'it''s ? ok'" in translated
    assert '"col?" = %s' in translated
    assert "-- comment ? 50%%" in translated
    assert "/* block ? 100%% comment */" in translated


def test_hybrid_row_supports_key_and_index_lookup():
    row = db._HybridRow({"id": "doc-1", "workspace_id": "ws-1", "count": 42})

    assert row["id"] == "doc-1"
    assert row["workspace_id"] == "ws-1"
    assert row[0] == "doc-1"
    assert row[1] == "ws-1"
    assert row[2] == 42
    assert row[:2] == ["doc-1", "ws-1"]


def test_pg_cursor_wrapper_translates_params_and_wraps_rows():
    fake = _RecordingFakeCursor(rows=[{"id": "x1", "total": 100}])
    wrapper = db._PgCursorWrapper(fake)

    wrapper.execute("SELECT id, total FROM documents WHERE workspace_id = ? AND name LIKE '%inv%'", ["ws-1"])
    sql, params = fake.calls[0]
    assert sql == "SELECT id, total FROM documents WHERE workspace_id = %s AND name LIKE '%%inv%%'"
    assert params == ("ws-1",)

    fetched = wrapper.fetchone()
    assert isinstance(fetched, db._HybridRow)
    assert fetched["id"] == "x1"
    assert fetched[1] == 100

    # Raw DDL/query without params leaves SQL intact
    wrapper.execute("SELECT 1")
    assert fake.calls[1] == ("SELECT 1", None)


def test_begin_write_lock_and_table_exists_dispatch(monkeypatch):
    # SQLite mode
    monkeypatch.delenv("DATABASE_URL", raising=False)
    sqlite_cur = _RecordingFakeCursor(rows=[(1,)])
    db.begin_write_lock(sqlite_cur, "doc:ws-1")
    assert sqlite_cur.calls[0] == ("BEGIN IMMEDIATE", None)
    assert db.table_exists(sqlite_cur, "payment_allocations") is True
    assert "sqlite_master" in sqlite_cur.calls[1][0]
    assert sqlite_cur.calls[1][1] == ("payment_allocations",)

    # PostgreSQL mode
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/postgres")
    pg_cur = _RecordingFakeCursor(rows=[])
    db.begin_write_lock(pg_cur, "doc:ws-1")
    assert pg_cur.calls[0] == ("SELECT pg_advisory_xact_lock(hashtext(?))", ("doc:ws-1",))
    assert db.table_exists(pg_cur, "payment_allocations") is False
    assert "information_schema.tables" in pg_cur.calls[1][0]
    assert pg_cur.calls[1][1] == ("payment_allocations",)


def test_database_url_detection_and_db_dir_guard(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert db.get_database_url() == ""
    assert db.is_postgres() is False

    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@db.example.supabase.co:5432/postgres")
    assert db.is_postgres() is True

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@db.example.supabase.co:5432/postgres")
    assert db.is_postgres() is True


def test_postgres_full_migration_schema_contract():
    assert MIGRATION_PG_PATH.is_file(), f"Missing {MIGRATION_PG_PATH}"
    sql_text = MIGRATION_PG_PATH.read_text(encoding="utf-8")

    declared_tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-zA-Z0-9_]+)\s*\(", sql_text))
    assert len(EXPECTED_DOMAIN_TABLES) == 28
    assert declared_tables == EXPECTED_DOMAIN_TABLES

    # Ensure no SQLite-only constructs leaked into PostgreSQL DDL
    upper_sql = sql_text.upper()
    assert "AUTOINCREMENT" not in upper_sql
    assert "INSERT OR" not in upper_sql
    assert "SQLITE_MASTER" not in upper_sql
    assert "PRAGMA " not in upper_sql

    # Full-text search and integrity triggers
    assert "search_tsv tsvector GENERATED ALWAYS AS" in sql_text
    assert "USING GIN (search_tsv)" in sql_text
    assert "fn_check_bank_tx_workspace()" in sql_text
    assert "fn_detach_match_run_links()" in sql_text


def test_evidence_store_postgres_tsvector_branch(monkeypatch):
    import src.verification.evidence_store as evidence_mod

    fake_row = db._HybridRow(
        {
            "id": "eu-1",
            "document_id": "doc-1",
            "source_version": 1,
            "unit_type": "paragraph",
            "locator_json": '{"page": 1}',
            "header_path": "HĐGTGT",
            "text_content": "Tổng tiền thanh toán 11.000.000 đồng",
            "normalized_value": 11000000.0,
            "unit": "VND",
            "period": "2026-07",
            "score": 0.95,
        }
    )
    fake_cur = _RecordingFakeCursor(rows=[fake_row])

    @contextmanager
    def _fake_cursor(commit=False):
        yield fake_cur

    monkeypatch.setattr(evidence_mod, "is_postgres", lambda: True)
    monkeypatch.setattr(evidence_mod, "get_db_cursor", _fake_cursor)

    # ensure_fts5 short-circuits cleanly on Postgres without DDL
    assert EvidenceStore.ensure_fts5() is True
    assert fake_cur.calls == []

    results, mode = EvidenceStore.search(
        workspace_id="ws-1",
        allowed_manifest=[{"document_id": "doc-1", "source_version": 1}],
        query="Tổng tiền thanh toán",
        top_k=5,
        use_embedding_rrf=False,
    )

    assert mode == "pg_tsvector"
    assert len(results) == 1
    assert results[0]["retrieval_method"] == "pg_tsvector"
    assert len(fake_cur.calls) == 1
    executed_sql = fake_cur.calls[0][0]
    assert "plainto_tsquery('simple', ?)" in executed_sql
    assert "ts_rank_cd" in executed_sql
    assert "MATCH ?" not in executed_sql


def test_evidence_store_postgres_force_reindex_lock_check(monkeypatch):
    import src.verification.evidence_store as evidence_mod

    class _SeqFakeCursor(_RecordingFakeCursor):
        def __init__(self, fetchone_seq):
            super().__init__()
            self._seq = list(fetchone_seq)

        def fetchone(self):
            return self._seq.pop(0) if self._seq else None

    fake_cur = _SeqFakeCursor([{"cnt": 3}, {"?column?": 1}])

    @contextmanager
    def _fake_cursor(commit=False):
        yield fake_cur

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/postgres")
    monkeypatch.setattr(evidence_mod, "is_postgres", lambda: True)
    monkeypatch.setattr(evidence_mod, "get_db_cursor", _fake_cursor)
    monkeypatch.setattr(
        EvidenceStore,
        "extract_units_from_db",
        classmethod(lambda cls, ws_id, doc_id: (1, [])),
    )

    res = EvidenceStore.index_document("ws-1", "doc-1", force=True)

    assert res["snapshot_locked"] is True
    assert res["reindexed"] is False
    assert res["indexed_units"] == 3

    lock_sqls = [sql for sql, _ in fake_cur.calls if "verification_runs" in sql]
    assert len(lock_sqls) == 1
    assert "jsonb_array_elements" in lock_sqls[0]
    assert "ref.value->>'document_id'" in lock_sqls[0]
    assert "json_each" not in lock_sqls[0]
    assert "json_extract" not in lock_sqls[0]


def test_auth_service_check_lockout_handles_postgres_timestamptz(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from src.services.auth_service import AuthService

    future_utc = datetime.now(timezone.utc) + timedelta(minutes=10)
    fake_cur = _RecordingFakeCursor(
        rows=[db._HybridRow({"failed_attempts": 5, "locked_until": future_utc})]
    )

    @contextmanager
    def _fake_cursor(commit=False):
        yield fake_cur

    monkeypatch.setattr("src.services.auth_service.get_db_cursor", _fake_cursor)

    locked, remaining = AuthService.check_lockout("admin@vnextract.vn")

    assert locked is True
    assert remaining > 0
