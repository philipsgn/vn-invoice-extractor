# -*- coding: utf-8 -*-
"""
Demo Database Seeder & Hygiene Script
=====================================
1. Cleans up leftover test workspaces, test users, and stale queue jobs from data/app.db.
2. Seeds a clean, realistic Vietnamese financial audit workspace ('ws_default') with:
   - 3 hierarchical folders
   - 5 diverse Vietnamese invoices (approved, needs_review, versioned payment checks,
     RULE_SOFT_002 sensitive expense flag, and RED math/MST validation fail)
   - Authentic 3-tier confidence_summary & semantic_audit payloads
   - Bank statement transactions & 3-layer reconciliation matches
   - Indexed Knowledge Base chunks for Dual-Path RAG Copilot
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
from src.services.semantic_verifier import RuleBasedSemanticVerifier
from src.pipeline.orchestrator import PipelineOrchestrator
from src.rag.kb_service import KBService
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
        INSERT OR IGNORE INTO workspaces (id, name, slug, description, owner_id)
        VALUES ('ws_default', 'Q4 Financial Audits', 'q4-financial-audits',
                'Không gian kiểm toán hóa đơn GTGT chuẩn hóa Phase 2', 'usr_admin_default')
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

    sample_img = PROJECT_ROOT / "inference" / "web_app" / "static" / "mau_hoa_don.png"
    demo_storage_dir = Path(os.environ.get("VNEXTRACT_DEMO_STORAGE_DIR", str(PROJECT_ROOT / "data" / "storage"))) / "ws_default" / "demo"
    demo_storage_dir.mkdir(parents=True, exist_ok=True)

    demo_img_path = demo_storage_dir / "mau_hoa_don_demo.png"
    if sample_img.exists():
        shutil.copy2(sample_img, demo_img_path)
        file_bytes = demo_img_path.read_bytes()
        file_size = len(file_bytes)
        base_hash = hashlib.sha256(file_bytes).hexdigest()
    else:
        demo_img_path.write_bytes(b"DEMO_PNG_PLACEHOLDER")
        file_size = 20
        base_hash = hashlib.sha256(b"DEMO_PNG_PLACEHOLDER").hexdigest()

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
        folders = [
            ("fld_demo_q4", "Hóa đơn GTGT Q3-Q4/2025", None),
            ("fld_demo_hist", "Hóa đơn Lịch sử (Trước 07/2025)", None),
            ("fld_demo_audit", "Hồ sơ Cần Kiểm toán Bổ sung", None),
        ]
        for fid, fname, parent_id in folders:
            cur.execute("""
                INSERT INTO folders (id, workspace_id, name, path, type, parent_id)
                VALUES (?, 'ws_default', ?, ?, 'custom', ?)
            """, (fid, fname, f"/{fname}", parent_id))

        # 3. Demo invoices specification
        demo_invoices = [
            {
                "doc_id": "doc_demo_01",
                "folder_id": "fld_demo_q4",
                "filename": "HD_Dell_VN_35M_2025_08.png",
                "status": "approved",
                "invoice_number": "0008812",
                "invoice_series": "1C25TDL",
                "invoice_date": "2025-08-18",
                "vendor_name": "CÔNG TY TNHH CÔNG NGHỆ DELL VIỆT NAM",
                "vendor_tax_id": "0309876543",
                "vendor_address": "Tầng 12, Tòa nhà Saigon Centre, Quận 1, TP.HCM",
                "buyer_name": "CÔNG TY CỔ PHẦN CÔNG NGHỆ DEMO VIỆT NAM",
                "buyer_tax_id": "0315556667",
                "net_amount": 31818182.0,
                "vat_amount": 3181818.0,
                "vat_rate": "10%",
                "total_amount": 35000000.0,
                "confidence": 0.99,
                "items": [
                    ("Máy trạm Dell Precision 3680 Tower", "Bộ", 1, 31818182.0, 31818182.0)
                ],
                "math_pass": True,
                "mst_pass": True,
            },
            {
                "doc_id": "doc_demo_02",
                "folder_id": "fld_demo_hist",
                "filename": "HD_HongHa_VP_25M_2025_02.png",
                "status": "needs_review",
                "invoice_number": "0001024",
                "invoice_series": "1C25THH",
                "invoice_date": "2025-02-10",
                "vendor_name": "CÔNG TY CỔ PHẦN VĂN PHÒNG PHẨM HỒNG HÀ",
                "vendor_tax_id": "0101234567",
                "vendor_address": "Số 25 Lý Thường Kiệt, Hoàn Kiếm, Hà Nội",
                "buyer_name": "CÔNG TY CỔ PHẦN CÔNG NGHỆ DEMO VIỆT NAM",
                "buyer_tax_id": "0315556667",
                "net_amount": 22727273.0,
                "vat_amount": 2272727.0,
                "vat_rate": "10%",
                "total_amount": 25000000.0,
                "confidence": 0.94,
                "items": [
                    ("Máy in đa năng Canon MF453dw", "Chiếc", 2, 11363636.5, 22727273.0)
                ],
                "math_pass": True,
                "mst_pass": True,
            },
            {
                "doc_id": "doc_demo_03",
                "folder_id": "fld_demo_audit",
                "filename": "HD_Spa_SenVang_Sensitive_2025_09.png",
                "status": "needs_review",
                "invoice_number": "0004519",
                "invoice_series": "1C25TSV",
                "invoice_date": "2025-09-05",
                "vendor_name": "KHU NGHỈ DƯỠNG & SPA SEN VÀNG",
                "vendor_tax_id": "0312345678",
                "vendor_address": "Phường Thảo Điền, TP. Thủ Đức, TP.HCM",
                "buyer_name": "CÔNG TY CỔ PHẦN CÔNG NGHỆ DEMO VIỆT NAM",
                "buyer_tax_id": "0315556667",
                "net_amount": 14000000.0,
                "vat_amount": 1400000.0,
                "vat_rate": "10%",
                "total_amount": 15400000.0,
                "confidence": 0.91,
                "items": [
                    ("Dịch vụ massage trị liệu & nghỉ dưỡng VIP", "Gói", 2, 7000000.0, 14000000.0)
                ],
                "math_pass": True,
                "mst_pass": True,
            },
            {
                "doc_id": "doc_demo_04",
                "folder_id": "fld_demo_q4",
                "filename": "HD_PhongVu_8_8M_2025_09.png",
                "status": "approved",
                "invoice_number": "0007721",
                "invoice_series": "1C25TPV",
                "invoice_date": "2025-09-12",
                "vendor_name": "CÔNG TY CỔ PHẦN THƯƠNG MẠI DỊCH VỤ PHONG VŨ",
                "vendor_tax_id": "0304567890",
                "vendor_address": "264A Nguyễn Thị Minh Khai, Quận 3, TP.HCM",
                "buyer_name": "CÔNG TY CỔ PHẦN CÔNG NGHỆ DEMO VIỆT NAM",
                "buyer_tax_id": "0315556667",
                "net_amount": 8000000.0,
                "vat_amount": 800000.0,
                "vat_rate": "10%",
                "total_amount": 8800000.0,
                "confidence": 0.99,
                "items": [
                    ("Màn hình Dell UltraSharp 27 inch U2724D", "Cái", 1, 8000000.0, 8000000.0)
                ],
                "math_pass": True,
                "mst_pass": True,
            },
            {
                "doc_id": "doc_demo_05",
                "folder_id": "fld_demo_audit",
                "filename": "HD_Loi_ToanHoc_MST_2025_09.png",
                "status": "needs_review",
                "invoice_number": "0009901",
                "invoice_series": "1C25TMP",
                "invoice_date": "2025-09-20",
                "vendor_name": "CÔNG TY TNHH XÂY DỰNG MINH PHÁT",
                "vendor_tax_id": "030999",  # Invalid 6-digit MST
                "vendor_address": "Quận Bình Thạnh, TP.HCM",
                "buyer_name": "CÔNG TY CỔ PHẦN CÔNG NGHỆ DEMO VIỆT NAM",
                "buyer_tax_id": "0315556667",
                "net_amount": 10000000.0,
                "vat_amount": 1000000.0,
                "vat_rate": "10%",
                "total_amount": 12500000.0,  # Math discrepancy: 10M + 1M != 12.5M
                "confidence": 0.78,
                "items": [
                    ("Vật tư sửa chữa văn phòng", "Lô", 1, 10000000.0, 10000000.0)
                ],
                "math_pass": False,
                "mst_pass": False,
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

        # 4. Seed Bank Transactions & 3-Layer Reconciliation
        cur.execute("""
            INSERT INTO bank_transactions (
                id, workspace_id, transaction_date, amount, description,
                reference_no, counterpart_name, is_reconciled
            ) VALUES (
                'btx_demo_01', 'ws_default', '2025-08-19', 35000000,
                'TT HD 0008812 CONG TY TNHH CONG NGHE DELL VIET NAM',
                'FT252310008812', 'CÔNG TY TNHH CÔNG NGHỆ DELL VIỆT NAM', 1
            )
        """)
        cur.execute("""
            INSERT INTO reconciliations (
                id, workspace_id, document_id, extraction_id, reconcile_status,
                match_score, bank_transaction_id, bank_ref, bank_date, bank_amount,
                accounting_debit, accounting_credit, accounting_note, is_tt219_cleared, notes
            ) VALUES (
                'rec_demo_01', 'ws_default', 'doc_demo_01', 'ext_doc_demo_01', 'matched',
                0.98, 'btx_demo_01', 'FT252310008812', '2025-08-19', 35000000,
                '211', '112', 'Khớp ủy nhiệm chi 35.000.000đ theo Luật 48/2024 & TT 69/2025', 1,
                'Đã đối soát sao kê ngân hàng thành công.'
            )
        """)
        cur.execute("""
            INSERT INTO reconciliations (
                id, workspace_id, document_id, extraction_id, reconcile_status,
                match_score, accounting_debit, accounting_credit, accounting_note, is_tt219_cleared, notes
            ) VALUES (
                'rec_demo_02', 'ws_default', 'doc_demo_02', 'ext_doc_demo_02', 'unmatched',
                0.0, '642', '112', 'Chờ đối chiếu chứng từ thanh toán theo ngày lập hóa đơn', 0,
                'Chưa tìm thấy giao dịch ngân hàng tương ứng.'
            )
        """)

    # 5. Index approved documents into Knowledge Base for RAG Copilot
    for doc_id in ("doc_demo_01", "doc_demo_04"):
        try:
            KBService.index_document(doc_id, workspace_id="ws_default")
        except Exception as e:
            print(f"[WARN] KB index {doc_id}: {e}")

    print("[OK] Demo database seeded cleanly with 5 realistic Vietnamese invoices in 'ws_default'.")


if __name__ == "__main__":
    seed_demo()
