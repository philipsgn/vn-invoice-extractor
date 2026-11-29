# -*- coding: utf-8 -*-
"""
Pytest fixtures for VNExtract MVP 2B E2E tests.
Isolates CAS storage and batch exports into per-test tmp_path directories.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_TESTS_DIR = str(Path(__file__).resolve().parent.parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from e2e_mvp2b.helpers import get_app  # noqa: E402


@pytest.fixture(autouse=True)
def isolate_e2e_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Redirects CAS storage and export directories into per-test tmp_path."""
    import src.services.export_service as export_service_mod
    import src.services.storage as storage_mod

    storage_dir = tmp_path / "storage"
    export_dir = tmp_path / "exports"
    storage_dir.mkdir(parents=True, exist_ok=True)
    export_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(storage_mod, "BASE_STORAGE_DIR", storage_dir)
    monkeypatch.setattr(export_service_mod, "EXPORT_DIR", export_dir)
    yield {"storage_dir": storage_dir, "export_dir": export_dir}


@pytest.fixture()
def client():
    """Returns a Flask test client bound to the isolated app."""
    return get_app().test_client()
