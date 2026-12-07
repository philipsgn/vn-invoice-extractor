# -*- coding: utf-8 -*-
"""Tests for P1.3 Workspace CoA Suggester, Server-Side Governed Feedback & Cross-Tenant Isolation."""
import sys
import uuid
from pathlib import Path
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

import app  # noqa: F401
from src.accounting.coa_suggester import WorkspaceCoASuggester
from src.accounting.feedback_aggregator import FeedbackAggregator, FeedbackPermissionError
from src.database import get_db_cursor


def _create_workspace_with_members() -> tuple:
    ws_id = f"ws_coa_{uuid.uuid4().hex[:8]}"
    chief_id = f"usr_chief_{uuid.uuid4().hex[:8]}"
    acct_id = f"usr_acct_{uuid.uuid4().hex[:8]}"
    viewer_id = f"usr_view_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        for uid, role in ((chief_id, "chief"), (acct_id, "accountant"), (viewer_id, "viewer")):
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
                (uid, f"{uid}@test.vn", role.title(), role),
            )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, "CoA Test WS", ws_id, chief_id),
        )
        for uid, role in ((chief_id, "chief"), (acct_id, "accountant"), (viewer_id, "viewer")):
            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid, role),
            )
    return ws_id, chief_id, acct_id, viewer_id


def test_governed_feedback_verifies_db_role_and_isolates_tenant():
    ws_a, chief_a, acct_a, viewer_a = _create_workspace_with_members()
    ws_b, _, _, _ = _create_workspace_with_members()

    # Negative RBAC & spoofing test: accountant passing approver_role='chief' MUST STILL BE REJECTED
    for low_uid in (acct_a, viewer_a, "usr_non_member"):
        with pytest.raises(FeedbackPermissionError):
            FeedbackAggregator.record_approved_correction(
                workspace_id=ws_a,
                vendor_tax_id="0312345678",
                item_keyword="bàn làm việc",
                debit_account="211",
                credit_account="331",
                approver_id=low_uid,
                approver_role="chief",
            )

    # Authorized DB chief approves mapping for workspace A
    res = FeedbackAggregator.record_approved_correction(
        workspace_id=ws_a,
        vendor_tax_id="0312345678",
        item_keyword="bàn làm việc",
        debit_account="242",
        credit_account="331",
        approver_id=chief_a,
    )
    assert res["accepted"] is True
    assert res["approved_role"] == "chief"

    # Workspace A receives the learned governed rule
    sug_a = WorkspaceCoASuggester.suggest_accounts(
        workspace_id=ws_a,
        vendor_tax_id="0312345678",
        item_description="Bàn làm việc gỗ công nghiệp",
    )
    assert sug_a["status"] == "SUGGESTED"
    assert sug_a["debit_account"] == "242"
    assert sug_a["credit_account"] == "331"
    assert sug_a["reason_code"] == "WORKSPACE_APPROVED_VENDOR_RULE"
    assert sug_a["confidence"] >= 0.9

    # Cross-tenant negative test: Workspace B does NOT inherit Workspace A's rule -> ABSTAIN
    sug_b = WorkspaceCoASuggester.suggest_accounts(
        workspace_id=ws_b,
        vendor_tax_id="0312345678",
        item_description="Bàn làm việc gỗ công nghiệp",
    )
    assert sug_b["status"] == "ABSTAIN"
    assert sug_b["debit_account"] is None
    assert sug_b["reason_code"] == "INSUFFICIENT_EVIDENCE"


def test_coa_suggester_abstains_on_ambiguous_item():
    ws_id, _, _, _ = _create_workspace_with_members()
    sug = WorkspaceCoASuggester.suggest_accounts(
        workspace_id=ws_id,
        vendor_tax_id="0399998888",
        item_description="Dịch vụ khác theo thỏa thuận",
    )
    assert sug["status"] == "ABSTAIN"
    assert sug["debit_account"] is None
    assert sug["credit_account"] is None
    assert sug["confidence"] == 0.0
