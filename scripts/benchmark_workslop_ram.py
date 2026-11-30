# -*- coding: utf-8 -*-
"""
RAM & Latency Benchmark for SP27AI28 Workslop Guard (MVP 2A) on Target CPU.
Runs on an isolated temporary SQLite database (never touches production data/app.db).
Measures:
1. Fast Offline mode (SQLite FTS5/BM25 + Deterministic Numeric/Table Checker)
2. Optional Hybrid E5-RRF mode (--with-e5 flag)
"""
import argparse
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
os.environ["OMP_NUM_THREADS"] = "2"
os.environ["MKL_NUM_THREADS"] = "2"
os.environ["OPENBLAS_NUM_THREADS"] = "2"
os.environ["NUMEXPR_NUM_THREADS"] = "2"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT), str(PROJECT_ROOT / "inference" / "web_app")])

import psutil
import src.database as db_mod
from src.verification.workslop_service import WorkslopVerificationService


def _rss_mb() -> float:
    return psutil.Process().memory_info().rss / (1024 * 1024)


EXPECTED_VERDICTS = (
    "Supported", "Contradicted", "Supported", "Contradicted", "Supported",
    "Supported", "Supported", "Supported", "Unverified", "Supported",
)


def _measure_run(ws_id, draft_id, ref_ids, uid, *, request_e5):
    start_rss = _rss_mb()
    peak_rss = start_rss
    stop = threading.Event()

    def sample():
        nonlocal peak_rss
        while not stop.wait(0.005):
            peak_rss = max(peak_rss, _rss_mb())

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    t0 = time.perf_counter()
    try:
        res = WorkslopVerificationService.run_verification(
            ws_id, draft_id, ref_ids, created_by=uid, use_embedding_rrf=request_e5, force_rerun=True,
        )
    finally:
        elapsed_ms = (time.perf_counter() - t0) * 1000
        stop.set()
        sampler.join()
        peak_rss = max(peak_rss, _rss_mb())

    summary = res["summary"]
    label = "Hybrid requested (warm index)" if request_e5 else "Fast Offline (cold index)"
    print(f"[{label}] wall={elapsed_ms:.2f} ms | elapsed_ms={summary['elapsed_ms']:.2f}"
          f" | sampled Peak RSS={peak_rss:.2f} MiB (start={start_rss:.2f} MiB)")
    print(f"  Summary: {summary}")
    for claim, expected in zip(res["claims"], EXPECTED_VERDICTS):
        print(f"  #{claim['ordinal']:02} {claim['verdict']} (expected {expected}) "
              f"{claim['reason_code']} | {claim['claim_text']}")
    actual = tuple(claim["verdict"] for claim in res["claims"])
    if actual != EXPECTED_VERDICTS:
        raise RuntimeError(f"Benchmark verdicts differ: actual={actual}, expected={EXPECTED_VERDICTS}")
    for i, expected in ((1, "NUMERIC_MISMATCH"), (3, "PERCENT_VS_PP_MISMATCH")):
        if res["claims"][i]["reason_code"] != expected:
            raise RuntimeError(f"Claim #{i + 1} has incorrect contradiction reason.")


def run_benchmark(with_e5: bool = False):
    original_path = db_mod.DB_PATH
    original_env = os.environ.get("VN_INVOICE_DB_PATH")
    with tempfile.TemporaryDirectory(prefix="vn_workslop_bench_") as tmp_dir:
        try:
            _run_isolated(Path(tmp_dir) / "bench.db", with_e5)
        finally:
            db_mod.reset_connection()
            db_mod.DB_PATH = original_path
            if original_env is None:
                os.environ.pop("VN_INVOICE_DB_PATH", None)
            else:
                os.environ["VN_INVOICE_DB_PATH"] = original_env


def _run_isolated(tmp_db, with_e5):
    db_mod.reset_connection()
    db_mod.DB_PATH = tmp_db
    os.environ["VN_INVOICE_DB_PATH"] = str(tmp_db)
    db_mod.run_migrations()

    ws_id = f"ws_bench_{uuid.uuid4().hex[:6]}"
    uid = "usr_bench"

    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, 'b@t.vn', 'h', 'Bench', 'admin')", (uid,))
        cur.execute("INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, 'Bench', ?, ?)", (ws_id, ws_id, uid))

        ref_ids = []
        for i in range(1, 11):
            did = f"ref_{i}"
            eid = f"ext_{i}"
            cur.execute(
                "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) VALUES (?, ?, ?, 'd', 100, 'application/pdf', ?, 'docx_knowledge', 'extracted')",
                (did, ws_id, f"bctc_{i}.docx", f"h_{i}"),
            )
            cur.execute(
                "INSERT INTO extractions (id, document_id, version, is_current, engine, invoice_type, invoice_date, raw_json) VALUES (?, ?, 1, 1, 'bench', 'TAI_LIEU_NOI_BO', '2026-03-31', ?)",
                (eid, did, json.dumps({
                    "tables": [[
                        ["Chỉ tiêu", "Q1/2026", "Q2/2026"],
                        [f"Doanh thu khu vực {i}", f"{i}.200.000.000 VND", f"{i}.500.000.000 VND"],
                        [f"Chi phí vận hành {i}", f"{i * 100} triệu VND", f"{i * 120} triệu VND"],
                    ]],
                    "paragraphs": [f"Biên lợi nhuận gộp khu vực {i} Q1/2026 đạt {10 + i}%."],
                }, ensure_ascii=False)),
            )
            ref_ids.append(did)

        draft_id = "draft_memo"
        draft_text = "\n".join([
            "Doanh thu khu vực 1 Q1/2026 đạt 1,2 tỷ VND.",
            "Doanh thu khu vực 2 Q1/2026 đạt 2,9 tỷ VND.",
            "Chi phí vận hành 3 Q1/2026 đạt 300 triệu VND.",
            "Biên lợi nhuận gộp khu vực 4 Q1/2026 đạt 14 điểm phần trăm.",
            "Doanh thu khu vực 5 Q1/2026 đạt 5,2 tỷ VND.",
            "Chi phí vận hành 6 Q1/2026 đạt 600 triệu VND.",
            "Doanh thu khu vực 7 Q1/2026 đạt 7,2 tỷ VND.",
            "Chi phí vận hành 8 Q2/2026 đạt 960 triệu VND.",
            "Chi phí marketing toàn cầu Q1/2026 đạt 450 triệu VND.",
            "Biên lợi nhuận gộp khu vực 10 Q1/2026 đạt 20%.",
        ])
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) VALUES (?, ?, 'draft.docx', 'd', 100, 'application/pdf', 'hdraft', 'docx_knowledge', 'extracted')",
            (draft_id, ws_id),
        )
        cur.execute(
            "INSERT INTO extractions (id, document_id, version, is_current, engine, invoice_type, invoice_date, raw_json) VALUES ('ext_draft', ?, 1, 1, 'bench', 'TAI_LIEU_NOI_BO', '2026-04-01', ?)",
            (draft_id, json.dumps({"full_text": draft_text}, ensure_ascii=False)),
        )

    print("SP27AI28 WORKSLOP GUARD — CPU / RAM BENCHMARK (ISOLATED DB)")
    memory = psutil.virtual_memory()
    print(f"{psutil.cpu_count(logical=False)} physical cores / {psutil.cpu_count()} logical CPUs"
          f" | RAM total={memory.total / 2**30:.2f} GiB | available={memory.available / 2**20:.2f} MiB")
    _measure_run(ws_id, draft_id, ref_ids, uid, request_e5=False)
    if with_e5:
        _measure_run(ws_id, draft_id, ref_ids, uid, request_e5=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-e5", action="store_true", help="Also benchmark optional Hybrid E5-RRF mode")
    args = parser.parse_args()
    run_benchmark(with_e5=args.with_e5)
