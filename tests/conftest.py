# -*- coding: utf-8 -*-
"""
Pytest Session Fixtures - Enforces isolated test SQLite database so pytest runs
never pollute the production workspace database (data/app.db).
"""
import os
import tempfile
from pathlib import Path
import pytest
import src.database as db_mod


@pytest.fixture(scope="session", autouse=True)
def isolate_test_database():
    """Redirects all test DB operations to an isolated temporary SQLite file."""
    tmp_dir = tempfile.mkdtemp(prefix="vn_invoice_test_")
    test_db_path = Path(tmp_dir) / "test_app.db"

    orig_db_path = db_mod.DB_PATH
    db_mod.reset_connection()
    db_mod.DB_PATH = test_db_path
    os.environ["VN_INVOICE_DB_PATH"] = str(test_db_path)

    # Run all schema migrations on the isolated test DB
    db_mod.run_migrations()

    # Header-based test identities exist only on a Flask app explicitly in test mode.
    from app import app
    previous_testing = app.testing
    app.testing = True
    try:
        yield test_db_path
    finally:
        app.testing = previous_testing

    # Teardown
    db_mod.reset_connection()
    db_mod.DB_PATH = orig_db_path
    os.environ.pop("VN_INVOICE_DB_PATH", None)

    for suffix in ("", "-wal", "-shm"):
        p = Path(str(test_db_path) + suffix)
        if p.exists():
            try:
                p.unlink()
            except Exception:
                pass
    try:
        Path(tmp_dir).rmdir()
    except Exception:
        pass
