# -*- coding: utf-8 -*-
"""Unit & negative tests for P0 FactEvidenceContract."""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.rules.rule_pack import evaluate_vat_input_non_cash
from src.verification.fact_contract import (
    contracts_to_rule_pack_kwargs,
    extract_payment_facts_from_evidence,
)


def test_cash_deposit_with_valid_provenance_triggers_excluded_warning():
    contracts = extract_payment_facts_from_evidence(
        "Giấy nộp tiền mặt trực tiếp vào TK bên bán Vietcombank 8.800.000 VND",
        source_doc_id="doc_unc_01",
        locator={"page": 1, "row": 3, "excerpt": "Nộp tiền mặt trực tiếp vào TK"},
    )
    cash_c = contracts["is_cash_deposit_excluded"]
    assert cash_c.status == "VERIFIED"
    assert cash_c.value is True
    assert cash_c.source_doc_id == "doc_unc_01"

    kwargs = contracts_to_rule_pack_kwargs(contracts)
    assert kwargs["requires_manual_review"] is False
    rule_res = evaluate_vat_input_non_cash(
        8_800_000,
        "2026-11-22",
        is_cash_deposit_excluded=kwargs["is_cash_deposit_excluded"],
    )
    assert rule_res["status"] == "WARNING"
    assert rule_res["trigger"] == "EXCLUDED_CASH_DEPOSIT"


def test_deferred_payment_with_explicit_due_date_passes_contract():
    contracts = extract_payment_facts_from_evidence(
        "Hợp đồng mua bán trả chậm theo điều khoản 3. Hạn thanh toán: 10/08/2026.",
        source_doc_id="doc_po_09",
        locator={"page": 2, "paragraph_id": "p_4"},
    )
    assert contracts["is_deferred_payment"].status == "VERIFIED"
    assert contracts["is_deferred_payment"].value is True
    assert contracts["payment_due_date"].status == "VERIFIED"
    assert contracts["payment_due_date"].value == "2026-08-10"

    kwargs = contracts_to_rule_pack_kwargs(contracts)
    rule_res = evaluate_vat_input_non_cash(
        13_200_000,
        "2026-07-10",
        is_deferred_payment=kwargs["is_deferred_payment"],
        payment_due_date=kwargs["payment_due_date"],
        evaluation_date="2026-07-15",
    )
    assert rule_res["status"] == "NEEDS_REVIEW"
    assert rule_res["trigger"] == "DEFERRED_PENDING_DUE_DATE"
    assert rule_res["version"] == "v2026_nd144"


def test_deferred_payment_without_due_date_abstains():
    contracts = extract_payment_facts_from_evidence(
        "Mua hàng trả chậm công nợ cuối tháng theo thỏa thuận miệng.",
        source_doc_id="doc_po_10",
        locator={"page": 1, "excerpt": "trả chậm công nợ"},
    )
    assert contracts["is_deferred_payment"].value is True
    assert contracts["payment_due_date"].status == "NEEDS_REVIEW"
    assert contracts["payment_due_date"].abstain_reason == "MISSING_OR_AMBIGUOUS_DUE_DATE"
    assert contracts_to_rule_pack_kwargs(contracts)["requires_manual_review"] is True


def test_ambiguous_multiple_due_dates_abstains():
    contracts = extract_payment_facts_from_evidence(
        "Trả chậm đợt 1 Hạn thanh toán: 10/08/2026, đợt 2 Hạn thanh toán: 20/09/2026",
        source_doc_id="doc_po_11",
        locator={"page": 1, "line": 12},
    )
    assert contracts["payment_due_date"].status == "NEEDS_REVIEW"
    assert contracts["payment_due_date"].abstain_reason == "MISSING_OR_AMBIGUOUS_DUE_DATE"


def test_missing_provenance_abstains_all_facts():
    contracts_no_doc = extract_payment_facts_from_evidence(
        "Nộp tiền mặt vào tài khoản",
        source_doc_id="",
        locator={"page": 1},
    )
    assert all(c.status == "NEEDS_REVIEW" and c.abstain_reason == "MISSING_PROVENANCE" for c in contracts_no_doc.values())

    contracts_no_loc = extract_payment_facts_from_evidence(
        "Hạn thanh toán: 10/08/2026",
        source_doc_id="doc_12",
        locator={},
    )
    assert all(c.status == "NEEDS_REVIEW" and c.abstain_reason == "MISSING_PROVENANCE" for c in contracts_no_loc.values())
