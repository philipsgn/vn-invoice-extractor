# -*- coding: utf-8 -*-
"""
End-to-End Golden Flow Evaluator (Offline Isolated DB).

Verifies the complete Golden Flow on synthetic TT78 XML fixtures without
touching production data/app.db or data/exports/:
  1. Parse n=10 golden XML fixtures via HDDTXMLParser
  2. Workspace same-day aggregation via Rule Pack 2026 (invoices 01 + 10 -> 6.6M >= 5M)
  3. Hard-block precheck on unapproved drafts (PRECHECK_FAILED, 0 export batches)
  4. Chief approval via ReviewService -> REVIEW_APPROVE recorded in audit_log
  5. MISA SME.NET 2024 Excel export -> 13-column schema & row count verification

Usage:
    python scripts/eval_golden_e2e.py
"""

import io
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "inference" / "web_app") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "inference" / "web_app"))

import openpyxl

import src.database as db_mod
from src.rules.rule_pack import evaluate_workspace_same_day_non_cash, load_workspace_non_cash_rows
from src.services import export_service as export_service_mod
from src.services.export_service import ExportError, ExportService
from src.services.hddt_xml_parser import HDDTXMLParser
from src.services.misa_exporter import MISA_COLUMNS_13
from src.services.review_service import ReviewService

GOLDEN_DIR = PROJECT_ROOT / "data" / "samples" / "golden_test_set"
MANIFEST_PATH = GOLDEN_DIR / "expected_golden.json"


def _run_e2e_checks(manifest_path: Path, export_dir: Path) -> Dict[str, Any]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    samples = data.get("samples", [])
    parser = HDDTXMLParser()

    ws_id = f"ws_e2e_{uuid.uuid4().hex[:8]}"
    user_id = f"usr_e2e_{uuid.uuid4().hex[:8]}"

    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Chief E2E', 'chief')",
            (user_id, f"{user_id}@test.vn"),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, "Golden E2E Workspace", ws_id, user_id),
        )
        cur.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'chief')",
            (f"mem_{uuid.uuid4().hex[:8]}", ws_id, user_id),
        )

    doc_map: Dict[str, str] = {}
    for item in samples:
        xml_path = manifest_path.parent / item["file"]
        inv = parser.parse_file(str(xml_path))
        doc_id = f"doc_e2e_{uuid.uuid4().hex[:8]}"
        ext_id = f"ext_e2e_{uuid.uuid4().hex[:8]}"
        doc_map[item["file"]] = doc_id

        with db_mod.get_db_cursor(commit=True) as cur:
            cur.execute(
                "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
                "VALUES (?, ?, ?, ?, ?, 'text/xml', ?, 'gtgt', 'needs_review')",
                (doc_id, ws_id, item["file"], str(xml_path), xml_path.stat().st_size, uuid.uuid4().hex),
            )
            cur.execute(
                "INSERT INTO extractions (id, document_id, version, is_current, invoice_number, invoice_series, "
                "invoice_date, vendor_name, vendor_tax_id, vendor_address, buyer_name, buyer_tax_id, "
                "net_amount, vat_amount, total_amount, currency, payment_method, raw_json) "
                "VALUES (?, ?, 1, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ext_id,
                    doc_id,
                    inv.invoice_number,
                    inv.invoice_serial,
                    inv.invoice_date,
                    inv.seller_name,
                    inv.seller_mst,
                    inv.seller_address,
                    inv.buyer_name,
                    inv.buyer_mst,
                    inv.total_amount_before_tax,
                    inv.vat_amount,
                    inv.total_amount,
                    inv.currency,
                    "CK" if item.get("has_valid_non_cash_proof") else "TM",
                    json.dumps(inv.to_invoice_json(), ensure_ascii=False),
                ),
            )
            for idx, li in enumerate(inv.line_items, start=1):
                cur.execute(
                    "INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, "
                    "total_amount, vat_rate, vat_amount) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        f"li_{uuid.uuid4().hex[:10]}",
                        ext_id,
                        idx,
                        li.name,
                        li.unit or "",
                        li.quantity or 1.0,
                        li.unit_price or 0.0,
                        li.total_before_tax or 0.0,
                        li.vat_rate if li.vat_rate is not None else 0.0,
                        li.vat_amount or 0.0,
                    ),
                )

    # 1. Verify workspace same-day aggregation across invoices 01 and 10 (3.3M + 3.3M = 6.6M >= 5M)
    with db_mod.get_db_cursor(commit=False) as cur:
        ws_rows = load_workspace_non_cash_rows(cur, ws_id)

    doc_01 = doc_map["01_hd_gtgt_hop_le_duoi_5tr.xml"]
    doc_10 = doc_map["10_hd_gtgt_cong_don_cung_ngay_lan2.xml"]
    agg_res = evaluate_workspace_same_day_non_cash(ws_id, doc_01, _rows=ws_rows)
    same_day_agg_ok = (
        agg_res.get("trigger") == "SAME_DAY_AGGREGATE"
        and agg_res.get("status") == "WARNING"
        and int(agg_res.get("snapshot", {}).get("group_total_vnd", 0)) == 6_600_000
        and doc_01 in agg_res.get("snapshot", {}).get("document_ids", [])
        and doc_10 in agg_res.get("snapshot", {}).get("document_ids", [])
    )

    # 2. Verify hard-block precheck on unapproved documents
    precheck = ExportService.validate_and_precheck(ws_id)
    hard_block_triggered = False
    try:
        ExportService.create_export_batch(
            workspace_id=ws_id,
            user_id=user_id,
            batch_type="misa_sme_2024",
            document_ids=list(doc_map.values()),
        )
    except ExportError as exc:
        hard_block_triggered = exc.code == "PRECHECK_FAILED"

    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) as cnt FROM export_batches WHERE workspace_id = ?", (ws_id,))
        batches_before_approval = int(cur.fetchone()["cnt"])

    hard_block_ok = (precheck["can_export"] is False) and hard_block_triggered and (batches_before_approval == 0)

    # 3. Approve clean invoices as chief and verify REVIEW_APPROVE audit trail
    approve_files = [
        "02_hd_gtgt_tren_5tr_khop_sao_ke.xml",
        "04_hd_gtgt_truoc_01072025_duoi_20tr.xml",
        "05_hd_gtgt_kct_khong_chiu_thue.xml",
        "06_hd_gtgt_thue_suat_0_phan_tram.xml",
        "09_hd_gtgt_tra_cham_nd144.xml",
    ]
    approved_doc_ids: List[str] = [doc_map[f] for f in approve_files if f in doc_map]
    for d_id in approved_doc_ids:
        ReviewService.review_document(
            workspace_id=ws_id,
            document_id=d_id,
            action="approve",
            comment="Golden E2E chief approval",
            user_id=user_id,
            user_role="chief",
        )

    with db_mod.get_db_cursor(commit=False) as cur:
        cur.execute(
            "SELECT COUNT(*) as cnt FROM audit_log WHERE workspace_id = ? AND action = 'REVIEW_APPROVE'",
            (ws_id,),
        )
        approve_audit_count = int(cur.fetchone()["cnt"])

    review_audit_ok = approve_audit_count == len(approved_doc_ids)

    # 4. Export MISA SME.NET 2024 Excel and verify 13-column layout and row count
    batch = ExportService.create_export_batch(
        workspace_id=ws_id,
        user_id=user_id,
        batch_type="misa_sme_2024",
        document_ids=approved_doc_ids,
    )
    export_path, _, _ = ExportService.get_batch_file_path(ws_id, batch["batch_id"])
    wb = openpyxl.load_workbook(io.BytesIO(export_path.read_bytes()))
    ws_sheet = wb.active
    headers = [cell.value for cell in next(ws_sheet.iter_rows(min_row=1, max_row=1))]
    expected_headers = [col[0] for col in MISA_COLUMNS_13]
    data_row_count = max(0, ws_sheet.max_row - 1)
    misa_export_ok = (headers == expected_headers) and (data_row_count >= len(approved_doc_ids))

    all_passed = same_day_agg_ok and hard_block_ok and review_audit_ok and misa_export_ok
    return {
        "scope": "golden_e2e_flow_isolated_sqlite",
        "sample_count": len(samples),
        "approved_export_count": len(approved_doc_ids),
        "checks": {
            "same_day_aggregation_6_6m_warning": same_day_agg_ok,
            "hard_block_unapproved_precheck": hard_block_ok,
            "review_approve_audit_trail": review_audit_ok,
            "misa_sme_2024_13col_export": misa_export_ok,
        },
        "misa_columns_count": len(headers),
        "misa_data_rows": data_row_count,
        "all_passed": all_passed,
    }


def run_e2e_eval(manifest_path: Path = MANIFEST_PATH) -> Dict[str, Any]:
    """Runs the Golden E2E flow against an isolated temporary SQLite DB and export dir."""
    orig_db_path = db_mod.DB_PATH
    orig_env_db = os.environ.get("VN_INVOICE_DB_PATH")
    orig_export_dir = export_service_mod.EXPORT_DIR

    with tempfile.TemporaryDirectory(prefix="vnextract_e2e_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        tmp_db = tmp_path / "e2e_app.db"
        tmp_exports = tmp_path / "exports"
        tmp_exports.mkdir(parents=True, exist_ok=True)

        db_mod.reset_connection()
        db_mod.DB_PATH = tmp_db
        os.environ["VN_INVOICE_DB_PATH"] = str(tmp_db)
        export_service_mod.EXPORT_DIR = tmp_exports
        db_mod.run_migrations()

        try:
            return _run_e2e_checks(manifest_path, tmp_exports)
        finally:
            db_mod.reset_connection()
            db_mod.DB_PATH = orig_db_path
            if orig_env_db is None:
                os.environ.pop("VN_INVOICE_DB_PATH", None)
            else:
                os.environ["VN_INVOICE_DB_PATH"] = orig_env_db
            export_service_mod.EXPORT_DIR = orig_export_dir


if __name__ == "__main__":
    report = run_e2e_eval()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["all_passed"] else 1)
