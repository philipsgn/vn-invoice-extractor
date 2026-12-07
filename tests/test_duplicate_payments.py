# -*- coding: utf-8 -*-
"""Tests for P1.2 Duplicate Payment Detector & Cross-Workspace Isolation."""
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

import app  # noqa: F401
from src.database import get_db_cursor
from src.reconcile.duplicates import DuplicateDetector


def _seed_ws_with_tx(ref_no: str, amount: int, tx_date: str, cp_acct: str, desc: str) -> tuple:
    ws_id = f"ws_dp_{uuid.uuid4().hex[:8]}"
    user_id = f"usr_dp_{uuid.uuid4().hex[:8]}"
    doc_id = f"doc_dp_{uuid.uuid4().hex[:8]}"
    tx_id = f"btx_dp_{uuid.uuid4().hex[:8]}"

    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Chief', 'chief')",
            (user_id, f"{user_id}@test.vn"),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, "Dup Pay WS", ws_id, user_id),
        )
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'stmt.csv', '/tmp/s.csv', 100, 'text/csv', ?, 'bank_statement', 'extracted')",
            (doc_id, ws_id, uuid.uuid4().hex),
        )
        cur.execute(
            "INSERT INTO bank_transactions (id, workspace_id, document_id, transaction_date, amount, description, reference_no, counterpart_account) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (tx_id, ws_id, doc_id, tx_date, amount, desc, ref_no, cp_acct),
        )
    return ws_id, tx_id


def test_exact_duplicate_payment_fails():
    ws_id, tx_id = _seed_ws_with_tx("FT26316001", 11_000_000, "2026-11-12", "19034567890011", "TT HD 0000102")
    res = DuplicateDetector.check_duplicate_payments(
        ws_id,
        reference_no="FT26316001",
        amount=11_000_000,
        transaction_date="2026-11-12",
    )
    assert res["status"] == "FAIL"
    assert res["match_type"] == "EXACT_REFERENCE_AMOUNT"
    assert res["matched_transactions"][0]["id"] == tx_id

    # Same tx_id excluded from self-match
    self_res = DuplicateDetector.check_duplicate_payments(
        ws_id,
        bank_transaction_id=tx_id,
        reference_no="FT26316001",
        amount=11_000_000,
        transaction_date="2026-11-12",
    )
    assert self_res["status"] == "PASS"


def test_near_duplicate_payment_within_3_days_warns():
    ws_id, _ = _seed_ws_with_tx("FT26316002", 8_800_000, "2026-11-15", "0071001234567", "TT NOI THAT")
    res = DuplicateDetector.check_duplicate_payments(
        ws_id,
        reference_no="FT26318999",
        amount=8_800_000,
        transaction_date="2026-11-17",
        counterpart_account="0071001234567",
    )
    assert res["status"] == "WARNING"
    assert res["match_type"] == "NEAR_DUPLICATE_PAYMENT"


def test_duplicate_payment_isolated_across_workspaces():
    ws_a, _ = _seed_ws_with_tx("FT26316003", 5_500_000, "2026-11-12", "11223344", "TT CLOUD")
    ws_b, _ = _seed_ws_with_tx("FT99999999", 1_000_000, "2026-11-12", "99887766", "KHAC")
    res = DuplicateDetector.check_duplicate_payments(
        ws_b,
        reference_no="FT26316003",
        amount=5_500_000,
        transaction_date="2026-11-12",
        counterpart_account="11223344",
    )
    assert res["status"] == "PASS"
    assert ws_a != ws_b
