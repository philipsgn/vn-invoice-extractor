# -*- coding: utf-8 -*-
"""
Demo Database Seeder & Hygiene Script
=====================================
1. Cleans up leftover test workspaces, test users, and stale queue jobs from data/app.db.
2. Seeds a clean demo workspace ('ws_default') with the labeled sample invoice and
   its matching bank transaction, so the visible document and extracted values agree.
"""

import hashlib
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "inference" / "web_app"))
sys.path.insert(0, str(PROJECT_ROOT))

from src.database import get_db_cursor, run_migrations
from src.data_paths import STORAGE_DIR
from src.services.semantic_verifier import RuleBasedSemanticVerifier
from src.pipeline.orchestrator import PipelineOrchestrator
from src.services.auth_service import AuthService


def _upsert_demo_accounts(cur):
    demo_users = (
        ("usr_admin_default", "admin@vnextract.vn", "Admin@2026!", "Quản trị viên", "admin"),
        ("usr_demo_chief", "chief@vnextract.vn", "Chief@2026!", "Kế toán trưởng", "chief"),
        ("usr_demo_accountant", "accountant@vnextract.vn", "Accountant@2026!", "Kế toán viên", "accountant"),
    )
    for user_id, email, password, full_name, role in demo_users:
        valid, reason = AuthService.validate_password_strength(password)
        if not valid:
            raise ValueError(f"Invalid configured demo password for {email}: {reason}")
        cur.execute("""
            INSERT INTO users (id, email, password_hash, full_name, avatar_url, role)
            VALUES (?, ?, ?, ?, '', ?)
            ON CONFLICT(id) DO UPDATE SET email=excluded.email,
                password_hash=excluded.password_hash, full_name=excluded.full_name, role=excluded.role
        """, (user_id, email, AuthService.hash_password(password), full_name, role))

    cur.execute("""
        INSERT INTO workspaces (id, name, slug, description, owner_id)
        VALUES ('ws_default', 'Q4 Financial Audits', 'q4-financial-audits',
                'Không gian kiểm toán hóa đơn GTGT chuẩn hóa Phase 2', 'usr_admin_default')
        ON CONFLICT(id) DO NOTHING
    """)
    for member_id, user_id, role in (
        ("mem_default", "usr_admin_default", "admin"),
        ("mem_demo_chief", "usr_demo_chief", "chief"),
        ("mem_demo_accountant", "usr_demo_accountant", "accountant"),
    ):
        cur.execute("""
            INSERT INTO memberships (id, workspace_id, user_id, role)
            VALUES (?, 'ws_default', ?, ?)
            ON CONFLICT(workspace_id, user_id) DO UPDATE SET role=excluded.role
        """, (member_id, user_id, role))


def ensure_demo_accounts():
    """Repair demo credentials and workspace membership without resetting sample data."""
    run_migrations()
    with get_db_cursor(commit=True) as cur:
        _upsert_demo_accounts(cur)


def seed_demo():
    run_migrations()

    sample_img = PROJECT_ROOT / "docs" / "assets" / "sample_invoice_demo.png"
    demo_storage_dir = Path(os.environ.get("VNEXTRACT_DEMO_STORAGE_DIR", str(STORAGE_DIR))) / "ws_default" / "demo"
    demo_storage_dir.mkdir(parents=True, exist_ok=True)

    demo_img_path = demo_storage_dir / "mau_hoa_don_demo.png"
    if sample_img.exists():
        shutil.copy2(sample_img, demo_img_path)
        file_bytes = demo_img_path.read_bytes()
        file_size = len(file_bytes)
        base_hash = hashlib.sha256(file_bytes).hexdigest()
    else:
        raise FileNotFoundError(f"Required demo invoice image is missing: {sample_img}")

    with get_db_cursor(commit=True) as cur:
        # 1. Clean up test workspaces, test users, and stale jobs
        cur.execute("DELETE FROM workspaces WHERE id != 'ws_default'")
        cur.execute("DELETE FROM users WHERE id NOT IN ('usr_admin_default', 'usr_demo_chief', 'usr_demo_accountant')")
        cur.execute("DELETE FROM documents WHERE workspace_id = 'ws_default'")
        cur.execute("DELETE FROM folders WHERE workspace_id = 'ws_default'")
        cur.execute("DELETE FROM jobs")
        cur.execute("DELETE FROM bank_transactions WHERE workspace_id = 'ws_default'")
        cur.execute("DELETE FROM reconciliations WHERE workspace_id = 'ws_default'")
        cur.execute("DELETE FROM export_batches WHERE workspace_id = 'ws_default'")
        cur.execute("DELETE FROM rag_chunks WHERE workspace_id = 'ws_default'")
        cur.execute("DELETE FROM audit_log WHERE workspace_id = 'ws_default'")

        # Ensure public demo accounts have valid hashes and workspace memberships.
        _upsert_demo_accounts(cur)

        # 2. Create demo folders
        folders = [("fld_demo_samples", "Bộ chứng từ mẫu", None)]
        for fid, fname, parent_id in folders:
            cur.execute("""
                INSERT INTO folders (id, workspace_id, name, path, type, parent_id)
                VALUES (?, 'ws_default', ?, ?, 'custom', ?)
            """, (fid, fname, f"/{fname}", parent_id))

        # 3. Demo invoice specification. Keep these values in sync with
        # docs/assets/sample_invoice_demo.png and sample_bank_statement_demo.csv.
        demo_invoices = [
            {
                "doc_id": "doc_demo_sample_invoice",
                "folder_id": "fld_demo_samples",
                "filename": "sample_invoice_demo.png",
                "status": "needs_review",
                "invoice_number": "00010001",
                "invoice_series": "MD/26E",
                "invoice_date": "2026-11-15",
                "vendor_name": "CÔNG TY TNHH MINH HỌA DỮ LIỆU",
                "vendor_tax_id": "0000000000",
                "vendor_address": "12 Đường Mẫu, Phường Minh Họa, TP. Hồ Chí Minh",
                "buyer_name": "CÔNG TY TNHH KHÁCH HÀNG MẪU",
                "buyer_tax_id": "0000000001",
                "net_amount": 25000000.0,
                "vat_amount": 2500000.0,
                "vat_rate": "10%",
                "total_amount": 27500000.0,
                "confidence": 0.70,
                "items": [
                    ("Phí dịch vụ xử lý dữ liệu tháng 11/2026", "Gói", 1, 25000000.0, 25000000.0)
                ],
                "math_pass": True,
                "mst_pass": True,
            },
        ]

        verifier = RuleBasedSemanticVerifier()

        for idx, inv in enumerate(demo_invoices):
            doc_id = inv["doc_id"]
            ext_id = f"ext_{doc_id}"
            doc_hash = f"{base_hash[:56]}_{idx:07d}"

            cur.execute("""
                INSERT INTO documents (
                    id, workspace_id, folder_id, filename, file_path,
                    file_size, mime_type, file_hash, doc_type, page_count, status
                ) VALUES (?, 'ws_default', ?, ?, ?, ?, 'image/png', ?, 'image_scan', 1, ?)
            """, (doc_id, inv["folder_id"], inv["filename"], "storage/ws_default/demo/mau_hoa_don_demo.png", file_size, doc_hash, inv["status"]))

            # Job done
            cur.execute("""
                INSERT INTO jobs (id, workspace_id, document_id, status, progress, stage)
                VALUES (?, 'ws_default', ?, 'done', 100, 'completed')
            """, (f"job_{doc_id}", doc_id))

            # Run real RuleBasedSemanticVerifier
            sem_payload = {
                "invoice_date": inv["invoice_date"],
                "total_amount": inv["total_amount"],
                "seller_name": inv["vendor_name"],
                "vat_rate": inv["vat_rate"],
                "line_items": [{"description": it[0], "total_amount": it[4]} for it in inv["items"]],
            }
            semantic_res = verifier.verify(sem_payload)

            validations = [
                {
                    "rule_id": "RULE_MATH_RECONCILE",
                    "rule_name": "Kiem_Tra_Toan_Hoc",
                    "category": "Deterministic",
                    "status": "PASS" if inv["math_pass"] else "FAIL",
                    "message": "Toán học hợp lệ (sai số <= 1.000đ)." if inv["math_pass"] else "Sai lệch tổng thanh toán (10M + 1M != 12.5M).",
                },
                {
                    "rule_id": "RULE_MST_FORMAT",
                    "rule_name": "Kiem_Tra_Dinh_Dang_MST",
                    "category": "Deterministic",
                    "status": "PASS" if inv["mst_pass"] else "FAIL",
                    "message": "MST 10 chữ số hợp lệ." if inv["mst_pass"] else "MST '030999' sai định dạng (phải 10 hoặc 13 số).",
                },
            ]

            ext_dict = {
                "vendor_name": inv["vendor_name"],
                "vendor_tax_id": inv["vendor_tax_id"],
                "buyer_name": inv["buyer_name"],
                "buyer_tax_id": inv["buyer_tax_id"],
                "invoice_number": inv["invoice_number"],
                "invoice_date": inv["invoice_date"],
                "net_amount": inv["net_amount"],
                "vat_amount": inv["vat_amount"],
                "total_amount": inv["total_amount"],
                "confidence_score": inv["confidence"],
            }
            confidence_summary = PipelineOrchestrator._evaluate_3tier_confidences(ext_dict, validations, semantic_res)

            cur.execute("""
                INSERT INTO extractions (
                    id, document_id, version, is_current, engine, invoice_type,
                    invoice_number, invoice_series, invoice_date,
                    vendor_name, vendor_tax_id, vendor_address,
                    buyer_name, buyer_tax_id,
                    net_amount, vat_amount, vat_rate, total_amount,
                    confidence_score, semantic_audit, confidence_summary
                ) VALUES (?, ?, 1, 1, 'layoutlmv3_all_in_one', 'HOA_DON_GTGT',
                          ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                ext_id, doc_id,
                inv["invoice_number"], inv["invoice_series"], inv["invoice_date"],
                inv["vendor_name"], inv["vendor_tax_id"], inv["vendor_address"],
                inv["buyer_name"], inv["buyer_tax_id"],
                inv["net_amount"], inv["vat_amount"], inv["vat_rate"], inv["total_amount"],
                inv["confidence"],
                json.dumps(semantic_res, ensure_ascii=False),
                json.dumps(confidence_summary, ensure_ascii=False),
            ))

            for line_no, (desc, unit, qty, u_price, l_total) in enumerate(inv["items"], start=1):
                cur.execute("""
                    INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, total_amount)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (f"li_{doc_id}_{line_no}", ext_id, line_no, desc, unit, qty, u_price, l_total))

            for v in validations:
                cur.execute("""
                    INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (f"val_{uuid.uuid4().hex[:8]}", ext_id, v["rule_id"], v["rule_name"], v["category"], v["status"], v["message"]))

        # 4. Seed the bank line from the matching CSV as an unreconciled item.
        # The user must run reconciliation in the UI for the match to appear.
        cur.execute("""
            INSERT INTO bank_transactions (
                id, workspace_id, transaction_date, amount, description,
                reference_no, counterpart_name, is_reconciled
            ) VALUES (
                'btx_demo_01', 'ws_default', '2026-11-16', 27500000,
                'Thanh toan hoa don so 00010001 MST 0000000000',
                'DEMO-FT-20261116-001', 'CÔNG TY TNHH MINH HỌA DỮ LIỆU', 0
            )
        """)
    print("[OK] Demo database seeded with sample invoice 00010001 and its matching CSV transaction in 'ws_default'.")


if __name__ == "__main__":
    seed_demo()
