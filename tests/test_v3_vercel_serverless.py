# -*- coding: utf-8 -*-
"""
VNExtract v3 Stage 4 — Offline Vercel Lightweight Serverless & Cache Isolation Tests.
Runs completely offline using %TEMP% DBs and import blockers (never touches data/app.db or cloud network).
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_auxiliary_caches_serverless_tmp_and_readonly_fallback(monkeypatch, tmp_path):
    """DuplicateDetector & MSTLookupService redirect to temp dir on VERCEL=1 and fall back in-memory on read-only FS."""
    from src.services.duplicate_detector import DuplicateDetector
    from src.services.mst_lookup import MSTLookupResult, MSTLookupService, MSTStatus

    cache_root = tmp_path / "vercel_tmp"
    cache_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("VNEXTRACT_SERVERLESS", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(cache_root))

    det = DuplicateDetector(tenant_id="ws_stage4_tmp")
    assert Path(det._db_path).resolve().is_relative_to(cache_root.resolve())
    assert det._memory_only is False

    sample_inv = {
        "seller_mst": "0101234567",
        "invoice_number": "0000123",
        "invoice_date": "2026-12-01",
        "total_amount": 5500000,
        "seller_name": "Cong ty TNHH Demo",
    }
    first_res, first_hash = det.check_and_register(sample_inv, invoice_id="inv_1")
    assert first_res.is_duplicate is False
    assert first_hash

    second_res = det.check(sample_inv, invoice_id="inv_2")
    assert second_res.is_duplicate is True
    assert second_res.duplicate_type.value == "EXACT"

    mst_svc = MSTLookupService()
    assert Path(mst_svc._cache_dir).resolve().is_relative_to(cache_root.resolve())
    assert mst_svc._cache is not None

    # Simulate read-only filesystem where mkdir / SQLite fails
    def _ro_connect(*args, **kwargs):
        raise sqlite3.OperationalError("attempt to write a readonly database")

    monkeypatch.setattr(sqlite3, "connect", _ro_connect)

    mem_det = DuplicateDetector(db_path=tmp_path / "ro_dir" / "invoices.db", tenant_id="ws_ro")
    assert mem_det._memory_only is True
    r1, _ = mem_det.check_and_register(sample_inv, invoice_id="mem_1")
    assert r1.is_duplicate is False
    r2 = mem_det.check(sample_inv, invoice_id="mem_2")
    assert r2.is_duplicate is True
    assert mem_det.get_stats()["total_invoices"] == 1

    mem_mst = MSTLookupService(cache_dir=tmp_path / "ro_cache")
    assert mem_mst._cache is None
    mem_mst._hot_cache["0101234567"] = MSTLookupResult(
        mst="0101234567",
        status=MSTStatus.ACTIVE,
        company_name="Cong ty TNHH Demo",
        source="manual_hot",
    )
    hit = mem_mst.lookup("0101234567")
    assert hit.is_valid is True
    assert hit.cached is True
    miss = mem_mst.lookup("0109999999")
    assert miss.source == "offline_local"


def test_vercel_entrypoint_boots_without_heavy_ai_packages(tmp_path):
    """Isolated subprocess blocks torch/cv2/transformers/paddle/vietocr/numpy and boots api.index cleanly."""
    iso_db = tmp_path / "vercel_boot.db"
    env = os.environ.copy()
    for key in (
        "DATABASE_URL",
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "AI_WORKER_URL",
        "AI_WORKER_SECRET",
        "APP_PUBLIC_URL",
    ):
        env.pop(key, None)
    env["VERCEL"] = "1"
    env["VNEXTRACT_AUTO_SEED"] = "0"
    env["VNEXTRACT_REQUIRE_PERSISTENT_STORAGE"] = "0"
    env["VN_INVOICE_DB_PATH"] = str(iso_db)
    env["TMP"] = str(tmp_path)
    env["TEMP"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(PROJECT_ROOT)

    script = """
import importlib.abc
import sys
import tempfile
from pathlib import Path

BLOCKED_ROOTS = {
    "torch", "torchvision", "cv2", "transformers",
    "paddle", "paddlepaddle", "paddleocr", "vietocr",
    "numpy", "sentencepiece", "datasets",
}

class _Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.split(".")[0] in BLOCKED_ROOTS:
            raise ModuleNotFoundError(f"Blocked heavy package in Vercel test: {fullname}")
        return None

sys.meta_path.insert(0, _Blocker())

import api.index as vercel_entry
import inference.web_app.app as web_app

assert vercel_entry.app is web_app.app
assert vercel_entry.application is web_app.app
assert web_app.LOCAL_AI_AVAILABLE is False

tmp_root = Path(tempfile.gettempdir()).resolve()
assert web_app.Config.UPLOAD_DIR.resolve().is_relative_to(tmp_root)
assert web_app.PREVIEW_FOLDER.resolve().is_relative_to(tmp_root)

client = vercel_entry.app.test_client()
h_resp = client.get("/api/v1/health")
assert h_resp.status_code == 200, f"Unexpected health status {h_resp.status_code}: {h_resp.get_data(as_text=True)}"
h_json = h_resp.get_json()
assert h_json["components"]["cloud_split"]["serverless"] is True
assert h_json["components"]["cloud_split"]["db_backend"] == "sqlite"

vercel_entry.app.testing = True
e_resp = client.post("/api/v1/extract")
assert e_resp.status_code == 503
e_json = e_resp.get_json()
assert e_json["error_code"] == "LOCAL_AI_UNAVAILABLE"

from src.rag.embedder import LocalCPUEmbedder
emb = LocalCPUEmbedder()
assert emb.embed_texts([]) == []
qvec = emb.embed_query("hoa don GTGT 20 trieu")
assert len(qvec) == 384
assert len(qvec.tobytes()) == 384 * 4
dvecs = emb.embed_texts(["hoa don GTGT", "sao ke ngan hang"])
assert len(dvecs) == 2 and len(dvecs[0]) == 384
print("VERCEL_SUBPROCESS_OK")
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"Subprocess failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "VERCEL_SUBPROCESS_OK" in proc.stdout


def test_legacy_local_ocr_routes_return_503_when_local_ai_unavailable(monkeypatch, tmp_path):
    """When LOCAL_AI_AVAILABLE is False, all 5 local OCR routes return structured 503 JSON instead of HTTP 500."""
    import app as web_app

    monkeypatch.setattr(web_app, "LOCAL_AI_AVAILABLE", False)
    monkeypatch.setitem(web_app.app.config, "TESTING", True)

    client = web_app.app.test_client()
    for route in (
        "/api/v1/extract",
        "/api/v1/extract/async",
        "/extract-multi",
        "/api/v1/extract-ajax",
        "/upload-zip",
    ):
        resp = client.post(route)
        assert resp.status_code == 503, f"Route {route} returned {resp.status_code}"
        data = resp.get_json()
        assert data["error_code"] == "LOCAL_AI_UNAVAILABLE"

    health_resp = client.get("/api/v1/health")
    assert health_resp.status_code in (200, 207)
    health_json = health_resp.get_json()
    assert "cloud_split" in health_json["components"]


def test_vercel_packaging_manifest_and_ignore_contract():
    """requirements-vercel.txt, vercel.json, .vercelignore & api/index.py match lightweight serverless limits."""
    req_path = PROJECT_ROOT / "requirements-vercel.txt"
    vercel_json_path = PROJECT_ROOT / "vercel.json"
    ignore_path = PROJECT_ROOT / ".vercelignore"
    entry_path = PROJECT_ROOT / "api" / "index.py"

    for p in (req_path, vercel_json_path, ignore_path, entry_path):
        assert p.is_file(), f"Missing required Vercel artifact: {p}"

    req_lines = [
        ln.strip().lower()
        for ln in req_path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    req_joined = "\n".join(req_lines)
    for required_pkg in ("flask", "werkzeug", "psycopg", "pymupdf", "pillow"):
        assert required_pkg in req_joined, f"Missing {required_pkg} in requirements-vercel.txt"

    for forbidden_pkg in (
        "torch",
        "torchvision",
        "paddle",
        "transformers",
        "vietocr",
        "opencv",
        "pyqt5",
        "sentencepiece",
        "datasets",
        "numpy",
    ):
        assert not any(forbidden_pkg in ln for ln in req_lines), (
            f"Heavy package {forbidden_pkg!r} must NOT be in requirements-vercel.txt"
        )

    vc = json.loads(vercel_json_path.read_text(encoding="utf-8"))
    assert vc["rewrites"][0]["destination"] == "/api/index"
    assert "api/index.py" in vc["functions"]

    ignore_text = ignore_path.read_text(encoding="utf-8")
    for pattern in ("models/", "data/", "tests/", "notebooks/", "requirements-local.txt", "requirements-prod.txt"):
        assert pattern in ignore_text, f"Missing ignore rule {pattern!r} in .vercelignore"

    entry_text = entry_path.read_text(encoding="utf-8")
    assert "VNEXTRACT_SERVERLESS" in entry_text
    assert "inference.web_app.app" in entry_text
