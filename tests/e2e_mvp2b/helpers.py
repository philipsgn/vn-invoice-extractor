# -*- coding: utf-8 -*-
"""
Opaque-box helpers, real-file builders, and seeders for VNExtract MVP 2B E2E tests.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

import fitz
import openpyxl
from bs4 import BeautifulSoup
from docx import Document as DocxDocument
from PIL import Image, ImageDraw

os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
WEB_APP_DIR = PROJECT_ROOT / "inference" / "web_app"
for _p in (str(PROJECT_ROOT), str(WEB_APP_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from src.database import get_db_cursor  # noqa: E402

FACTBENCH_DIR = PROJECT_ROOT / "data" / "benchmarks" / "workplace_factbench_vn_mini"
EVAL_SCRIPT = PROJECT_ROOT / "scripts" / "eval_workplace_factbench.py"
HEALTHCHECK_SCRIPT = PROJECT_ROOT / "scripts" / "healthcheck.py"
BACKUP_SCRIPT = PROJECT_ROOT / "scripts" / "backup.py"
REPORT_MD = PROJECT_ROOT / "docs" / "workspace" / "WORKPLACE_FACTBENCH_MINI_REPORT.md"
PROD_DB_PATH = PROJECT_ROOT / "data" / "app.db"
JS_E2E_TEST_FILE = Path(__file__).resolve().parent / "js_e2e_nav.test.mjs"


def get_app():
    """Lazy-import Flask app so pytest collection never touches prod DBs."""
    for _p in (str(PROJECT_ROOT), str(WEB_APP_DIR)):
        if _p not in sys.path:
            sys.path.insert(0, _p)
    from app import app

    return app


def auth_headers(user_id: str) -> Dict[str, str]:
    """Explicit X-User-ID header required when app.testing is True."""
    return {"X-User-ID": user_id}


def snapshot_prod_db_state() -> Dict[str, Dict[str, Any]]:
    """Captures existence, mtime, size, and SHA-256 of data/app.db (+ -wal/-shm)."""
    state: Dict[str, Dict[str, Any]] = {}
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(PROD_DB_PATH) + suffix)
        if p.exists():
            raw = p.read_bytes()
            st = p.stat()
            state[suffix or "db"] = {
                "exists": True,
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        else:
            state[suffix or "db"] = {"exists": False}
    return state


def seed_workspace(
    prefix: str = "ws_e2e",
    roles: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Seeds a workspace and users for each requested role (default: accountant + viewer).
    Roles obey migrations/0006 CHECK constraint:
      ('admin', 'chief', 'director', 'auditor', 'accountant', 'viewer')
    """
    requested_roles = list(roles or ["accountant", "viewer"])
    ws_id = f"{prefix}_{uuid.uuid4().hex[:8]}"
    users: Dict[str, str] = {}

    with get_db_cursor(commit=True) as cur:
        for role in requested_roles:
            uid = f"usr_{role}_{uuid.uuid4().hex[:6]}"
            users[role] = uid
            cur.execute(
                """
                INSERT INTO users (id, email, password_hash, full_name, role)
                VALUES (?, ?, 'test_hash', ?, ?)
                """,
                (uid, f"{uid}@vnextract.test.vn", f"Test {role.title()}", role),
            )

        owner_id = next(
            (users[r] for r in ("admin", "director", "chief", "accountant", "auditor") if r in users),
            users[requested_roles[0]],
        )
        cur.execute(
            """
            INSERT INTO workspaces (id, name, slug, owner_id)
            VALUES (?, ?, ?, ?)
            """,
            (ws_id, f"Workspace {ws_id}", ws_id, owner_id),
        )
        for role, uid in users.items():
            cur.execute(
                """
                INSERT INTO memberships (id, workspace_id, user_id, role)
                VALUES (?, ?, ?, ?)
                """,
                (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid, role),
            )

    return {"ws_id": ws_id, "users": users}


def seed_document(
    ws_id: str,
    *,
    filename: str,
    file_bytes: Optional[bytes] = None,
    doc_type: str = "pdf_knowledge",
    mime_type: str = "application/pdf",
    page_count: int = 1,
    status: str = "extracted",
    invoice_type: str = "TAI_LIEU_NOI_BO",
    invoice_date: str = "2026-03-31",
    vendor_name: str = "",
    vendor_tax_id: str = "",
    net_amount: float = 0.0,
    vat_amount: float = 0.0,
    total_amount: float = 0.0,
    raw_json: Optional[Dict[str, Any]] = None,
    line_items: Optional[List[Dict[str, Any]]] = None,
    version: int = 1,
    is_current: int = 1,
) -> Dict[str, str]:
    """
    Seeds a document + extraction (+ optional line_items).
    When `file_bytes` is provided, writes genuine bytes via StorageService into isolated CAS storage.
    """
    doc_id = f"doc_{uuid.uuid4().hex[:8]}"
    ext_id = f"ext_{uuid.uuid4().hex[:8]}"

    if file_bytes is not None:
        from src.services.storage import StorageService

        rel_path, file_hash, _, _ = StorageService.save_file(ws_id, filename, file_bytes)
        file_size = len(file_bytes)
    else:
        rel_path = f"dummy/{ws_id}/{doc_id}/{filename}"
        file_hash = hashlib.sha256(f"{ws_id}:{doc_id}:{filename}".encode("utf-8")).hexdigest()
        file_size = 128

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO documents (
                id, workspace_id, filename, file_path, file_size,
                mime_type, file_hash, doc_type, page_count, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (doc_id, ws_id, filename, rel_path, file_size, mime_type, file_hash, doc_type, page_count, status),
        )
        cur.execute(
            """
            INSERT INTO extractions (
                id, document_id, version, is_current, engine, invoice_type,
                invoice_date, vendor_name, vendor_tax_id,
                net_amount, vat_amount, total_amount, raw_json
            )
            VALUES (?, ?, ?, ?, 'test_e2e', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ext_id,
                doc_id,
                version,
                is_current,
                invoice_type,
                invoice_date,
                vendor_name,
                vendor_tax_id,
                net_amount,
                vat_amount,
                total_amount,
                json.dumps(raw_json or {}, ensure_ascii=False),
            ),
        )
        for idx, it in enumerate(line_items or [], start=1):
            cur.execute(
                """
                INSERT INTO line_items (
                    id, extraction_id, line_no, description, unit,
                    quantity, unit_price, total_amount, vat_amount
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"li_{uuid.uuid4().hex[:8]}",
                    ext_id,
                    it.get("line_no", idx),
                    it["description"],
                    it.get("unit", "Goi"),
                    it.get("quantity", 1.0),
                    it.get("unit_price", it["total_amount"]),
                    it["total_amount"],
                    it.get("vat_amount", 0.0),
                ),
            )

    return {"doc_id": doc_id, "ext_id": ext_id, "file_path": rel_path}


def add_extraction_version(
    doc_id: str,
    *,
    version: int,
    is_current: int = 1,
    raw_json: Optional[Dict[str, Any]] = None,
    invoice_type: str = "TAI_LIEU_NOI_BO",
    invoice_date: str = "2026-03-31",
    vendor_name: str = "",
    vendor_tax_id: str = "",
    net_amount: float = 0.0,
    vat_amount: float = 0.0,
    total_amount: float = 0.0,
    line_items: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Adds a new extraction version for an existing document."""
    ext_id = f"ext_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        if is_current:
            cur.execute("UPDATE extractions SET is_current = 0 WHERE document_id = ?", (doc_id,))
        cur.execute(
            """
            INSERT INTO extractions (
                id, document_id, version, is_current, engine, invoice_type,
                invoice_date, vendor_name, vendor_tax_id,
                net_amount, vat_amount, total_amount, raw_json
            )
            VALUES (?, ?, ?, ?, 'test_e2e', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ext_id,
                doc_id,
                version,
                is_current,
                invoice_type,
                invoice_date,
                vendor_name,
                vendor_tax_id,
                net_amount,
                vat_amount,
                total_amount,
                json.dumps(raw_json or {}, ensure_ascii=False),
            ),
        )
        for idx, it in enumerate(line_items or [], start=1):
            cur.execute(
                """
                INSERT INTO line_items (
                    id, extraction_id, line_no, description, unit,
                    quantity, unit_price, total_amount, vat_amount
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"li_{uuid.uuid4().hex[:8]}",
                    ext_id,
                    it.get("line_no", idx),
                    it["description"],
                    it.get("unit", "Goi"),
                    it.get("quantity", 1.0),
                    it.get("unit_price", it["total_amount"]),
                    it["total_amount"],
                    it.get("vat_amount", 0.0),
                ),
            )
    return ext_id


def make_pdf_bytes(pages_text: List[str]) -> bytes:
    """Creates a genuine multi-page PDF via PyMuPDF (fitz)."""
    doc = fitz.open()
    for txt in pages_text:
        page = doc.new_page(width=595, height=842)
        safe_txt = txt.encode("ascii", "replace").decode("ascii")
        page.insert_text((72, 72), safe_txt, fontsize=11)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def make_png_bytes(width: int = 800, height: int = 1000, label: str = "HD GTGT") -> bytes:
    """Creates a genuine PNG image via Pillow."""
    img = Image.new("RGB", (width, height), color=(250, 251, 252))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(40, 40), (width - 40, height - 40)], outline=(30, 64, 175), width=3)
    draw.text((70, 70), label.encode("ascii", "replace").decode("ascii"), fill=(15, 23, 42))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_docx_bytes(
    paragraphs: List[str],
    tables: Optional[List[List[List[str]]]] = None,
) -> bytes:
    """Creates a genuine DOCX file via python-docx."""
    doc = DocxDocument()
    for p in paragraphs:
        doc.add_paragraph(p)
    for tbl in tables or []:
        if not tbl:
            continue
        rows = len(tbl)
        cols = max(len(r) for r in tbl)
        table = doc.add_table(rows=rows, cols=cols)
        for r_idx, row in enumerate(tbl):
            for c_idx, val in enumerate(row):
                table.cell(r_idx, c_idx).text = str(val)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def make_xlsx_bytes(headers: List[str], rows: List[List[Any]]) -> bytes:
    """Creates a genuine XLSX workbook via openpyxl."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "LineItems"
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def parse_html(html_content: bytes | str) -> BeautifulSoup:
    """Parses HTML response with BeautifulSoup + lxml (or html.parser)."""
    text = html_content.decode("utf-8", errors="replace") if isinstance(html_content, bytes) else html_content
    try:
        return BeautifulSoup(text, "lxml")
    except Exception:
        return BeautifulSoup(text, "html.parser")


def run_node_junit(
    test_file: Path = JS_E2E_TEST_FILE,
    *,
    name_pattern: Optional[str] = None,
    timeout: int = 45,
) -> List[Dict[str, str]]:
    """
    Runs `node --test --test-reporter=junit --test-reporter-destination=stdout`
    and parses testcase results cleanly.
    """
    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js binary is required for JS E2E tests"

    cmd = [
        node_bin,
        "--test",
        "--test-reporter=junit",
        "--test-reporter-destination=stdout",
    ]
    if name_pattern:
        cmd.extend(["--test-name-pattern", name_pattern])
    cmd.append(str(test_file))

    proc = subprocess.run(
        cmd,
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )

    xml_text = (proc.stdout or "").strip()
    if not xml_text.startswith("<"):
        raise AssertionError(
            f"Node JUnit output missing (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

    root = ET.fromstring(xml_text)
    cases: List[Dict[str, str]] = []
    failures: List[str] = []

    for tc in root.iter("testcase"):
        name = tc.attrib.get("name", "<unnamed>")
        classname = tc.attrib.get("classname", "")
        failure_el = tc.find("failure")
        error_el = tc.find("error")
        skip_el = tc.find("skipped")
        if failure_el is not None or error_el is not None:
            el = failure_el if failure_el is not None else error_el
            msg = (el.attrib.get("message", "") + "\n" + (el.text or "")).strip()
            failures.append(f"[{name}] {msg}")
            cases.append({"name": name, "classname": classname, "status": "fail"})
        elif skip_el is not None:
            cases.append({"name": name, "classname": classname, "status": "skip"})
        else:
            cases.append({"name": name, "classname": classname, "status": "pass"})

    assert proc.returncode == 0 and not failures, (
        f"Node test failures (rc={proc.returncode}):\n" + "\n---\n".join(failures)
        + (f"\nSTDERR:\n{proc.stderr}" if proc.stderr else "")
    )
    passed = [case for case in cases if case["status"] == "pass"]
    if name_pattern:
        passed = [case for case in passed if re.search(name_pattern, case["name"])]
    assert passed, f"Expected a passing named Node testcase for pattern={name_pattern!r}, got {cases}"
    return cases


def load_factbench_corpus() -> Dict[str, Any]:
    """Opaque-box loader for WorkplaceFactBench-VN mini dataset artifacts."""
    assert FACTBENCH_DIR.exists(), f"Missing WorkplaceFactBench-VN mini directory: {FACTBENCH_DIR}"
    manifest_path = None
    for candidate in ("manifest.json", "dataset.json"):
        p = FACTBENCH_DIR / candidate
        if p.exists():
            manifest_path = p
            break
    assert manifest_path is not None, f"Missing manifest.json or dataset.json in {FACTBENCH_DIR}"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    scenarios: Optional[List[Dict[str, Any]]] = None
    scenarios_raw_bytes: Optional[bytes] = None
    if isinstance(manifest.get("scenarios"), list):
        scenarios = manifest["scenarios"]
    else:
        rel_sc = manifest.get("scenarios_file") or "scenarios.jsonl"
        sc_path = FACTBENCH_DIR / rel_sc
        assert sc_path.exists(), f"Missing scenarios file referenced by manifest: {sc_path}"
        scenarios_raw_bytes = sc_path.read_bytes()
        if sc_path.suffix == ".jsonl":
            scenarios = [
                json.loads(line)
                for line in scenarios_raw_bytes.decode("utf-8").splitlines()
                if line.strip()
            ]
        else:
            loaded = json.loads(scenarios_raw_bytes.decode("utf-8"))
            scenarios = loaded if isinstance(loaded, list) else loaded.get("scenarios", [])

    assert isinstance(scenarios, list) and len(scenarios) > 0, "FactBench scenarios list must be non-empty"
    return {
        "manifest": manifest,
        "manifest_path": manifest_path,
        "scenarios": scenarios,
        "scenarios_raw_bytes": scenarios_raw_bytes,
    }
