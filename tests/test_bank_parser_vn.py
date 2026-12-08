# -*- coding: utf-8 -*-
"""Tests for P1.1 Vietnamese Bank Statement Parser (VCB, TCB, BIDV, MB) & FactEvidenceContract wiring."""
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

import app  # noqa: F401
from src.database import get_db_cursor
from src.reconcile.bank_matcher import BankMatcher


def test_golden_statement_preserves_reference_numbers():
    sample = PROJECT_ROOT / "data/samples/golden_test_set/04_sao_ke_ngan_hang_mau.csv"
    transactions = BankMatcher._parse_statement_bytes(sample.name, sample.read_bytes())
    assert [tx["reference_no"] for tx in transactions] == [
        "FT2631600102", "FT2631800999", "FT2632200005"
    ]
    assert [tx["amount"] for tx in transactions] == [11_000_000, 4_500_000, 55_000]
    assert [tx["source_row"] for tx in transactions] == [2, 3, 4]


def test_parse_four_vietnamese_bank_csv_templates():
    vcb_csv = (
        "Ngày GD,Số CT,Phát sinh nợ,Diễn giải,Tài khoản đối ứng\n"
        "12/11/2026,VCB9901,11.000.000,TT HD 0000102 MST 0313456789,19034567890011\n"
    ).encode("utf-8")
    tcb_csv = (
        "Transaction Date,Reference,Debit,Description,Counterpart Account\n"
        "2026-11-12,FT26316001,11000000,Chuyen khoan HD 0000102,19034567890011\n"
    ).encode("utf-8")
    bidv_csv = (
        "Ngày giao dịch,Số bút toán,Số tiền ghi nợ,Nội dung giao dịch,STK đối ứng\n"
        "12-11-2026,BIDV7721,11000000,Thanh toan cloud server,19034567890011\n"
    ).encode("utf-8")
    mb_csv = (
        "Ngày hiệu lực,Mã giao dịch,Ghi nợ,Nội dung,TK đối ứng\n"
        "12/11/2026,MB8812,11000000,CK HD 0000102,19034567890011\n"
    ).encode("utf-8")

    for name, payload, expected_tpl, expected_ref in (
        ("vcb.csv", vcb_csv, "vcb", "VCB9901"),
        ("tcb.csv", tcb_csv, "tcb", "FT26316001"),
        ("bidv.csv", bidv_csv, "bidv", "BIDV7721"),
        ("mb.csv", mb_csv, "mb", "MB8812"),
    ):
        txs = BankMatcher._parse_statement_bytes(name, payload)
        assert len(txs) == 1
        assert txs[0]["bank_template"] == expected_tpl
        assert txs[0]["reference_no"] == expected_ref
        assert txs[0]["amount"] == 11_000_000
        assert txs[0]["date"] == "2026-11-12"
        assert txs[0]["counterpart_account"] == "19034567890011"
        assert txs[0]["source_row"] == 2


def test_bank_matcher_reconcile_wires_fact_evidence_contract_cash_deposit():
    ws_id = f"ws_bank_{uuid.uuid4().hex[:8]}"
    user_id = f"usr_bank_{uuid.uuid4().hex[:8]}"
    doc_inv = f"doc_inv_{uuid.uuid4().hex[:8]}"
    ext_id = f"ext_{uuid.uuid4().hex[:8]}"

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Chief', 'chief')",
            (user_id, f"{user_id}@test.vn"),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, "Bank Contract WS", ws_id, user_id),
        )
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'inv08.xml', '/tmp/inv08.xml', 100, 'text/xml', ?, 'gtgt', 'needs_review')",
            (doc_inv, ws_id, uuid.uuid4().hex),
        )
        cur.execute(
            "INSERT INTO extractions (id, document_id, version, is_current, invoice_number, invoice_date, "
            "vendor_name, vendor_tax_id, buyer_name, buyer_tax_id, net_amount, vat_amount, total_amount, payment_method) "
            "VALUES (?, ?, 1, 1, '0000108', '2026-11-22', 'CONG TY BINH MINH', '0317890123', 'CONG TY MINH ANH', '0318889991', 8000000, 800000, 8800000, 'CK')",
            (ext_id, doc_inv),
        )

    stmt_csv = (
        "Ngày GD,Số CT,Phát sinh nợ,Diễn giải,Tài khoản đối ứng\n"
        "22/11/2026,VCB5501,8800000,Nộp tiền mặt vào tài khoản bên bán HD 0000108 MST 0317890123,0071001234567\n"
    ).encode("utf-8")
    BankMatcher.import_bank_statement(ws_id, "vcb_cash_dep.csv", stmt_csv)

    rec = BankMatcher.reconcile_invoice(ws_id, doc_inv, auto_commit=True)
    contracts = rec["payment_fact_contracts"]
    assert contracts["is_cash_deposit_excluded"]["status"] == "VERIFIED"
    assert contracts["is_cash_deposit_excluded"]["value"] is True
    assert contracts["is_cash_deposit_excluded"]["locator"]["bank_transaction_id"]
    assert rec["is_tt219_cleared"] == 0
    assert rec["rule_evaluation"]["status"] == "WARNING"
    assert rec["rule_evaluation"]["trigger"] == "EXCLUDED_CASH_DEPOSIT"
