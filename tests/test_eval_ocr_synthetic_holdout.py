# -*- coding: utf-8 -*-
"""Regression test for P0 Synthetic PDF OCR Holdout Evaluator."""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.eval_ocr_synthetic_holdout import run_synthetic_ocr_eval


def test_synthetic_pdf_ocr_holdout_all_passed():
    report = run_synthetic_ocr_eval()
    assert report["scope"] == "synthetic_digital_pdf_refinement_smoke_test"
    assert report["sample_count"] == 30
    assert report["overall_field_exact_match"] >= 0.85
    assert report["risk_coverage"]["false_green_rate"] <= 0.01
    assert report["peak_rss_mb"] <= 2048.0
    assert report["all_passed"] is True
