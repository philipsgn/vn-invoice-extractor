import pytest

import src.data_paths as data_paths


def test_healthcheck_detects_configured_supabase_storage(monkeypatch):
    import scripts.healthcheck as healthcheck

    # Check configuration detection without making any Storage or database request.
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "synthetic-test-key")
    assert healthcheck.is_supabase_storage_enabled() is True
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY")
    assert healthcheck.is_supabase_storage_enabled() is False


def _set_paths(monkeypatch, tmp_path):
    root = tmp_path / "mounted-data"
    monkeypatch.setattr(data_paths, "DATA_DIR", root)
    monkeypatch.setattr(data_paths, "DB_PATH", root / "app.db")
    monkeypatch.setattr(data_paths, "STORAGE_DIR", root / "storage")
    return root


def test_required_storage_rejects_ephemeral_directory(monkeypatch, tmp_path):
    root = _set_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(data_paths, "persistent_mount_point", lambda _path: None)

    with pytest.raises(RuntimeError, match="not on a mounted volume"):
        data_paths.validate_persistent_storage()

    assert root.is_dir()


def test_required_storage_checks_mount_writability(monkeypatch, tmp_path):
    root = _set_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(data_paths, "persistent_mount_point", lambda _path: root)
    monkeypatch.setattr(data_paths, "filesystem_type", lambda _path: "ext4")

    assert data_paths.validate_persistent_storage() == root
    assert (root / "storage").is_dir()
    assert list(root.glob(".vnextract-write-check-*")) == []


def test_required_storage_rejects_network_mount_for_sqlite_wal(monkeypatch, tmp_path):
    root = _set_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(data_paths, "persistent_mount_point", lambda _path: root)
    monkeypatch.setattr(data_paths, "filesystem_type", lambda _path: "nfs4")

    with pytest.raises(RuntimeError, match="SQLite WAL requires a supported local filesystem"):
        data_paths.validate_persistent_storage()


def test_required_storage_rejects_database_outside_data_directory(monkeypatch, tmp_path):
    root = _set_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(data_paths, "DB_PATH", tmp_path / "ephemeral.db")

    with pytest.raises(RuntimeError, match="VN_INVOICE_DB_PATH must be inside"):
        data_paths.validate_persistent_storage()


def test_healthcheck_marks_readonly_mount_not_ok(monkeypatch, tmp_path):
    import scripts.healthcheck as healthcheck

    root = tmp_path / "mounted-data"
    root.mkdir()
    db_file = root / "app.db"
    storage_dir = root / "storage"

    monkeypatch.setattr(healthcheck, "DATA_DIR", root)
    monkeypatch.setattr(healthcheck, "DB_PATH", db_file)
    monkeypatch.setattr(healthcheck, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(healthcheck, "persistent_mount_point", lambda _p: root)
    monkeypatch.setattr(healthcheck, "filesystem_type", lambda _p: "ext4")
    monkeypatch.setattr(healthcheck, "require_persistent_storage", lambda: True)
    monkeypatch.setattr(healthcheck.os, "access", lambda _p, _m: False)

    res = healthcheck.check_system_health()
    assert res["components"]["persistent_storage"]["writable"] is False
    assert res["components"]["persistent_storage"]["status"] == "error"
    assert res["status"] == "degraded"
