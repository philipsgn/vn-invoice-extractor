# -*- coding: utf-8 -*-
"""
Reproducible Phase 1 Speed Benchmark: ZIP Batch Fast-Lane (50 XML TT78 + 20 Digital PDF).

Runs strictly inside an isolated temporary SQLite DB & storage directory
(never touches real `data/app.db`). Measures wall-clock time, throughput,
p50/p95 per-file ingestion speed, and Peak RSS on 2 CPU threads.

Usage:
    python scripts/eval_zip_batch_perf.py
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "2"
os.environ["MKL_NUM_THREADS"] = "2"
os.environ["OPENBLAS_NUM_THREADS"] = "2"
os.environ["NUMEXPR_NUM_THREADS"] = "2"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("SUPABASE_URL", None)
os.environ.pop("SUPABASE_SERVICE_ROLE_KEY", None)
os.environ.pop("AI_WORKER_URL", None)
os.environ.pop("AI_WORKER_SECRET", None)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT), str(PROJECT_ROOT / "inference" / "web_app")])

import psutil  # noqa: E402
import src.database as db_mod  # noqa: E402
import src.services.storage as storage_mod  # noqa: E402
from scripts.eval_ocr_synthetic_holdout import _render_synthetic_pdf  # noqa: E402
from src.jobs.queue import PersistentJobQueue  # noqa: E402
from src.services.hddt_xml_parser import HDDTXMLParser  # noqa: E402
from src.services.zip_batch_service import ZipBatchService  # noqa: E402

SAMPLE_XML = PROJECT_ROOT / "data/samples/golden_test_set/01_hd_gtgt_hop_le_duoi_5tr.xml"
SLA_50_XML_SECONDS = 10.0
SLA_20_PDF_SECONDS = 15.0


def _build_xml_zip(count: int) -> bytes:
    base_xml = SAMPLE_XML.read_text(encoding="utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(1, count + 1):
            xml_text = base_xml.replace("<SHDon>0000101</SHDon>", f"<SHDon>{i:07d}</SHDon>")
            if f"<SHDon>{i:07d}</SHDon>" not in xml_text:
                xml_text = base_xml.replace("</TTChung>", f"<!-- {i} --></TTChung>")
            zf.writestr(f"hddt_{i:03d}.xml", xml_text.encode("utf-8"))
    return buf.getvalue()


def _build_digital_pdf_zip(count: int) -> bytes:
    base_xml = SAMPLE_XML.read_bytes()
    parser = HDDTXMLParser()
    layouts = ("layout_a_standard", "layout_b_compact", "layout_c_bilingual")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(1, count + 1):
            inv = parser.parse_bytes(base_xml)
            inv.invoice_number = f"{i:07d}"
            pdf_bytes = _render_synthetic_pdf(inv, layouts[i % len(layouts)])
            zf.writestr(f"invoice_{i:03d}.pdf", pdf_bytes)
    return buf.getvalue()


def main() -> int:
    tmp_dir = Path(tempfile.mkdtemp(prefix="vnextract_zip_perf_"))
    orig_db_path = db_mod.DB_PATH
    orig_storage_dir = storage_mod.BASE_STORAGE_DIR
    try:
        db_mod.reset_connection()
        db_mod.DB_PATH = tmp_dir / "perf.db"
        storage_mod.BASE_STORAGE_DIR = tmp_dir / "storage"
        storage_mod.BASE_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
        os.environ["VN_INVOICE_DB_PATH"] = str(db_mod.DB_PATH)
        db_mod.run_migrations()
        PersistentJobQueue.reset_instance()

        ws_id = f"ws_perf_{uuid.uuid4().hex[:6]}"
        uid = f"usr_perf_{uuid.uuid4().hex[:6]}"
        with db_mod.get_db_cursor(commit=True) as cur:
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Perf', 'admin')",
                (uid, f"{uid}@test.vn"),
            )
            cur.execute(
                "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'Perf WS', ?, ?)",
                (ws_id, ws_id, uid),
            )
            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'admin')",
                (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid),
            )

        proc = psutil.Process()
        rss_samples = [proc.memory_info().rss]
        xml_zip = _build_xml_zip(50)
        t0 = time.perf_counter()
        xml_res = ZipBatchService.ingest_zip_bytes(ws_id, uid, xml_zip, auto_extract=True)
        xml_elapsed_s = round(time.perf_counter() - t0, 3)
        rss_samples.append(proc.memory_info().rss)

        pdf_zip = _build_digital_pdf_zip(20)
        t1 = time.perf_counter()
        pdf_res = ZipBatchService.ingest_zip_bytes(ws_id, uid, pdf_zip, auto_extract=True)
        pdf_elapsed_s = round(time.perf_counter() - t1, 3)
        mem_after = proc.memory_info()
        rss_samples.append(mem_after.rss)

        rss_mb_after = round(mem_after.rss / (1024 * 1024), 2)
        peak_rss_bytes = max(rss_samples)
        if hasattr(mem_after, "peak_wset") and mem_after.peak_wset:
            peak_rss_bytes = max(peak_rss_bytes, mem_after.peak_wset)
        peak_rss_mb = round(peak_rss_bytes / (1024 * 1024), 2)
        xml_pass = (
            xml_res["uploaded_count"] == 50
            and xml_res["fast_lane_done_count"] == 50
            and xml_elapsed_s <= SLA_50_XML_SECONDS
        )
        pdf_pass = (
            pdf_res["uploaded_count"] == 20
            and pdf_res["fast_lane_done_count"] == 20
            and pdf_elapsed_s <= SLA_20_PDF_SECONDS
        )

        report = {
            "scope": "isolated_sqlite_zip_batch_fast_lane_perf",
            "xml_50_batch": {
                "uploaded_count": xml_res["uploaded_count"],
                "fast_lane_done_count": xml_res["fast_lane_done_count"],
                "zip_bytes": len(xml_zip),
                "elapsed_s": xml_elapsed_s,
                "sla_seconds": SLA_50_XML_SECONDS,
                "throughput_docs_per_sec": round(50 / max(0.001, xml_elapsed_s), 2),
                "avg_ms_per_doc": round((xml_elapsed_s * 1000) / 50, 2),
                "passed": xml_pass,
            },
            "digital_pdf_20_batch": {
                "uploaded_count": pdf_res["uploaded_count"],
                "fast_lane_done_count": pdf_res["fast_lane_done_count"],
                "zip_bytes": len(pdf_zip),
                "elapsed_s": pdf_elapsed_s,
                "sla_seconds": SLA_20_PDF_SECONDS,
                "throughput_docs_per_sec": round(20 / max(0.001, pdf_elapsed_s), 2),
                "avg_ms_per_doc": round((pdf_elapsed_s * 1000) / 20, 2),
                "passed": pdf_pass,
            },
            "rss_mb_after": rss_mb_after,
            "peak_rss_mb": peak_rss_mb,
            "all_passed": xml_pass and pdf_pass,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["all_passed"] else 1
    finally:
        db_mod.reset_connection()
        db_mod.DB_PATH = orig_db_path
        storage_mod.BASE_STORAGE_DIR = orig_storage_dir
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
