# -*- coding: utf-8 -*-
"""Regression test for the End-to-End Golden Flow Evaluator."""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from scripts.eval_golden_e2e import run_e2e_eval


def test_golden_e2e_flow_all_passed():
    report = run_e2e_eval()
    assert report["sample_count"] == 10
    assert report["checks"]["same_day_aggregation_6_6m_warning"] is True
    assert report["checks"]["hard_block_unapproved_precheck"] is True
    assert report["checks"]["review_approve_audit_trail"] is True
    assert report["checks"]["misa_sme_2024_13col_export"] is True
    assert report["misa_columns_count"] == 13
    assert report["all_passed"] is True
