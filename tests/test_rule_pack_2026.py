# -*- coding: utf-8 -*-
"""
Regression test suite for MVP 1: Regulation-Aware Rule Pack 2026 (ADR-030).
Covers GTGT (TT 219 -> Luật 48/NĐ 181/TT 69 -> NĐ 144), TNDN (NĐ 320/TT 20),
HĐĐT (NĐ 123/70 -> Luật 108/NĐ 254/TT 91), KCT vs 0% vs MISSING_DATA,
same-day same-seller same-buyer workspace aggregation, cash deposit rejection,
manual bank match/unmatch, VAT exports, and RAG router/analytics separation.
"""
import io
import os
import sys
import uuid
from decimal import Decimal
from pathlib import Path
import openpyxl
import pytest

os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT), str(PROJECT_ROOT / "inference" / "web_app")])

from src.database import get_db_cursor
from src.rules.rule_pack import (
    evaluate_vat_input_non_cash,
    evaluate_cit_expense_non_cash,
    evaluate_vat_treatment,
    evaluate_e_invoice_regime,
    evaluate_workspace_same_day_non_cash,
)
from src.reconcile.bank_matcher import BankMatcher
from src.services.vat_report import VATReportGenerator
from src.services.vat_report_exporter import VATReportExporter
from src.services.misa_exporter import MISAExporter
from src.rag.router import IntentRouter
from src.rag.analytics_tools import AnalyticsTools
from src.rag.financial_analyst import generate_financial_audit_report


def _seed_workspace(prefix: str = "ws_rp"):
    ws_id = f"{prefix}_{uuid.uuid4().hex[:8]}"
    user_id = f"usr_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'Tester', 'admin')",
            (user_id, f"{user_id}@test.vn"),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_id, ws_id, ws_id, user_id),
        )
        cur.execute("INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'admin')",
                    (f"mem_{uuid.uuid4().hex[:8]}", ws_id, user_id))
    return ws_id, user_id


def _seed_invoice(
    ws_id: str,
    *,
    invoice_date: str,
    total_amount: float,
    vendor_tax_id: str = "0101234567",
    vendor_name: str = "CÔNG TY TNHH ABC",
    buyer_tax_id: str = "0301112223",
    buyer_name: str = "CÔNG TY MUA HÀNG X",
    invoice_number: str = "",
    payment_method: str = "",
    doc_type: str = "invoice_image",
    invoice_type: str = "HOA_DON_GTGT",
    status: str = "extracted",
    is_tt219_cleared: int = 0,
    reconcile_status: str = None,
):
    doc_id = f"doc_{uuid.uuid4().hex[:8]}"
    ext_id = f"ext_{uuid.uuid4().hex[:8]}"
    inv_no = invoice_number or uuid.uuid4().hex[:6]
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status)
            VALUES (?, ?, ?, 'dummy.pdf', 100, 'application/pdf', ?, ?, ?)
            """,
            (doc_id, ws_id, f"{inv_no}.pdf", f"hash_{doc_id}", doc_type, status),
        )
        cur.execute(
            """
            INSERT INTO extractions (
                id, document_id, version, is_current, engine, invoice_type,
                invoice_number, invoice_date, vendor_name, vendor_tax_id,
                buyer_name, buyer_tax_id, total_amount, payment_method, raw_json
            ) VALUES (?, ?, 1, 1, 'test', ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}')
            """,
            (
                ext_id, doc_id, invoice_type, inv_no, invoice_date,
                vendor_name, vendor_tax_id, buyer_name, buyer_tax_id,
                total_amount, payment_method,
            ),
        )
        cur.execute(
            """
            INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message)
            VALUES (?, ?, 'RULE_NON_CASH_VOUCHER', 'Kiem_Tra_Thanh_Toan_Khong_Dung_Tien_Mat', 'Semantic', 'WARNING', 'Initial warning')
            """,
            (f"val_{uuid.uuid4().hex[:8]}", ext_id),
        )
        if reconcile_status:
            cur.execute(
                """
                INSERT INTO reconciliations (id, workspace_id, document_id, extraction_id, reconcile_status, is_tt219_cleared)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (f"rec_{uuid.uuid4().hex[:8]}", ws_id, doc_id, ext_id, reconcile_status, is_tt219_cleared),
            )
    return doc_id, ext_id


class TestTemporalThresholds:
    def test_gtgt_boundary_2025_06_30_vs_2025_07_01(self):
        # 2025-06-30 -> TT 219/2013 (20M threshold)
        r_pre_19m = evaluate_vat_input_non_cash(total_amount="19.999.999", invoice_date="2025-06-30")
        assert r_pre_19m["threshold_vnd"] == 20_000_000
        assert r_pre_19m["requires_non_cash"] is False
        assert r_pre_19m["status"] == "PASS"

        r_pre_20m = evaluate_vat_input_non_cash(total_amount="20.000.000đ", invoice_date="2025-06-30")
        assert r_pre_20m["threshold_vnd"] == 20_000_000
        assert r_pre_20m["requires_non_cash"] is True
        assert r_pre_20m["status"] == "WARNING"

        # 2025-07-01 -> Luật 48/2024 & NĐ 181/2025 & TT 69/2025 (5M threshold)
        r_post_4m = evaluate_vat_input_non_cash(total_amount="4.999.999", invoice_date="2025-07-01")
        assert r_post_4m["threshold_vnd"] == 5_000_000
        assert r_post_4m["requires_non_cash"] is False
        assert r_post_4m["status"] == "PASS"

        r_post_5m = evaluate_vat_input_non_cash(total_amount="5.000.000", invoice_date="01/07/2025")
        assert r_post_5m["threshold_vnd"] == 5_000_000
        assert r_post_5m["requires_non_cash"] is True
        assert r_post_5m["status"] == "WARNING"
        assert "181/2025" in r_post_5m["legal_basis"]

        r_post_5m_ok = evaluate_vat_input_non_cash(
            total_amount=5_000_000, invoice_date="2025-07-01", has_valid_non_cash_proof=True
        )
        assert r_post_5m_ok["status"] == "PASS"
        assert r_post_5m_ok["non_cash_verified"] is True

    def test_cit_threshold_2025_12_15_nd320(self):
        # Between 01/07/2025 and 14/12/2025: VAT uses 5M while CIT still uses 20M
        vat_aug = evaluate_vat_input_non_cash(total_amount=6_000_000, invoice_date="2025-08-01")
        cit_aug = evaluate_cit_expense_non_cash(total_amount=6_000_000, expense_date="2025-08-01")
        assert vat_aug["threshold_vnd"] == 5_000_000 and vat_aug["requires_non_cash"] is True
        assert cit_aug["threshold_vnd"] == 20_000_000 and cit_aug["requires_non_cash"] is False
        assert cit_aug["status"] == "PASS"

        # 2025-12-14 vs 2025-12-15 boundary (NĐ 320/2025 & TT 20/2026)
        cit_dec14 = evaluate_cit_expense_non_cash(total_amount=5_000_000, expense_date="2025-12-14")
        cit_dec15 = evaluate_cit_expense_non_cash(total_amount=5_000_000, expense_date="2025-12-15")
        assert cit_dec14["threshold_vnd"] == 20_000_000 and cit_dec14["status"] == "PASS"
        assert cit_dec15["threshold_vnd"] == 5_000_000
        assert cit_dec15["requires_non_cash"] is True
        assert cit_dec15["status"] == "WARNING"
        assert "320/2025" in cit_dec15["legal_basis"]

    def test_deferred_payment_nd144_2026(self):
        # NĐ 144/2026 effective 2026-06-20
        r_not_due = evaluate_vat_input_non_cash(
            total_amount=12_000_000,
            invoice_date="2026-06-20",
            is_deferred_payment=True,
            payment_due_date="2026-09-30",
            evaluation_date="2026-08-01",
        )
        assert r_not_due["trigger"] == "DEFERRED_PENDING_DUE_DATE"
        assert r_not_due["status"] == "NEEDS_REVIEW"
        assert "144/2026" in r_not_due["legal_basis"]

        r_overdue = evaluate_vat_input_non_cash(
            total_amount=12_000_000,
            invoice_date="2026-06-20",
            is_deferred_payment=True,
            payment_due_date="2026-09-30",
            evaluation_date="2026-10-05",
            has_valid_non_cash_proof=False,
        )
        assert r_overdue["trigger"] == "DEFERRED_OVERDUE_ADJUSTMENT"
        assert r_overdue["status"] == "WARNING"

    def test_einvoice_regime_2026_07_01(self):
        r_pre = evaluate_e_invoice_regime("2026-06-30")
        r_post = evaluate_e_invoice_regime("2026-07-01")
        assert r_pre["status"] == "PASS" and "123/2020" in r_pre["legal_basis"]
        assert r_post["status"] == "PASS" and "254/2026" in r_post["legal_basis"] and "91/2026" in r_post["legal_basis"]

    def test_missing_or_invalid_date_never_uses_system_today(self):
        for bad_date in (None, "", "invalid-date", "99/99/2025"):
            res = evaluate_vat_input_non_cash(total_amount=1_000_000, invoice_date=bad_date)
            assert res["status"] == "NEEDS_REVIEW"
            assert res["trigger"] == "MISSING_DATE"
            assert res["version"] is None
            assert "invoice_date" in res["missing_facts"]

        cit_missing = evaluate_cit_expense_non_cash(total_amount=1_000_000, expense_date=None)
        assert cit_missing["status"] == "NEEDS_REVIEW"
        inv_missing = evaluate_e_invoice_regime("")
        assert inv_missing["status"] == "NEEDS_REVIEW"

    def test_vat_treatment_separates_kct_zero_and_missing(self):
        edu_kct = evaluate_vat_treatment(0, "KCT", vendor_name="Đại học FPT", items_desc="Học phí", invoice_date="2026-01-10")
        assert edu_kct["vat_treatment"] == "KCT" and edu_kct["status"] == "PASS"

        edu_zero = evaluate_vat_treatment(0, "0%", vendor_name="Đại học FPT", items_desc="Học phí", invoice_date="2026-01-10")
        assert edu_zero["vat_treatment"] == "KCT" and edu_zero["status"] == "WARNING"

        exp_zero = evaluate_vat_treatment(0, "0%", vendor_name="Logistics VN", items_desc="Vận tải quốc tế xuất khẩu", invoice_date="2026-01-10")
        assert exp_zero["vat_treatment"] == "ZERO_RATE" and exp_zero["status"] == "PASS"

        missing = evaluate_vat_treatment(0, "", vendor_name="Công ty Thương mại XYZ", items_desc="Dịch vụ tư vấn", invoice_date="2026-01-10")
        assert missing["vat_treatment"] == "MISSING_DATA" and missing["status"] == "NEEDS_REVIEW"


class TestWorkspaceAggregationAndBankMatching:
    def test_same_day_aggregation_boundaries_and_isolation(self):
        ws1, _ = _seed_workspace("ws_agg1")
        ws2, _ = _seed_workspace("ws_agg2")

        # Two invoices on 2025-07-15, same seller MST, same buyer, summing 2M + 3M = 5M
        doc1, _ = _seed_invoice(ws1, invoice_date="2025-07-15", total_amount=2_000_000, invoice_number="HD001")
        doc2, _ = _seed_invoice(ws1, invoice_date="2025-07-15", total_amount=3_000_000, invoice_number="HD002")

        res_doc1 = evaluate_workspace_same_day_non_cash(ws1, doc1)
        assert res_doc1["requires_non_cash"] is True
        assert res_doc1["trigger"] == "SAME_DAY_AGGREGATE"
        assert res_doc1["status"] == "WARNING"
        assert res_doc1["snapshot"]["group_total_vnd"] == 5_000_000

        # Non-matching axes: different day, different seller MST, different buyer, different workspace
        ws_iso, _ = _seed_workspace("ws_iso")
        d_a, _ = _seed_invoice(ws_iso, invoice_date="2025-07-20", total_amount=2_000_000, vendor_tax_id="0101111111", buyer_tax_id="0301111111", invoice_number="A1")
        _seed_invoice(ws_iso, invoice_date="2025-07-21", total_amount=3_000_000, vendor_tax_id="0101111111", buyer_tax_id="0301111111", invoice_number="A2")  # diff day
        _seed_invoice(ws_iso, invoice_date="2025-07-20", total_amount=3_000_000, vendor_tax_id="0102222222", buyer_tax_id="0301111111", invoice_number="A3")  # diff seller
        _seed_invoice(ws_iso, invoice_date="2025-07-20", total_amount=3_000_000, vendor_tax_id="0101111111", buyer_tax_id="0309999999", invoice_number="A4")  # diff buyer
        _seed_invoice(ws2, invoice_date="2025-07-20", total_amount=3_000_000, vendor_tax_id="0101111111", buyer_tax_id="0301111111", invoice_number="A5")  # diff ws

        res_iso = evaluate_workspace_same_day_non_cash(ws_iso, d_a)
        assert res_iso["requires_non_cash"] is False
        assert res_iso["status"] == "PASS"
        assert res_iso["snapshot"]["group_total_vnd"] == 2_000_000

        # Duplicate invoice number regardless of insertion order must NOT double-count (3M + 3M -> 3M < 5M)
        ws_dup, _ = _seed_workspace("ws_dup")
        _seed_invoice(ws_dup, invoice_date="2025-08-01", total_amount=3_000_000, invoice_number="000777")
        d_dup_second, _ = _seed_invoice(ws_dup, invoice_date="2025-08-01", total_amount=3_000_000, invoice_number="777")
        res_dup = evaluate_workspace_same_day_non_cash(ws_dup, d_dup_second)
        assert res_dup["status"] == "PASS"
        assert res_dup["snapshot"]["group_total_vnd"] == 3_000_000

        # Missing vendor_tax_id on sub-threshold invoice -> INCOMPLETE_GROUPING_FACTS (NEEDS_REVIEW)
        d_nomst, _ = _seed_invoice(ws_iso, invoice_date="2025-08-05", total_amount=2_500_000, vendor_tax_id="", invoice_number="NM1")
        res_nomst = evaluate_workspace_same_day_non_cash(ws_iso, d_nomst)
        assert res_nomst["status"] == "NEEDS_REVIEW"
        assert res_nomst["trigger"] == "INCOMPLETE_GROUPING_FACTS"

    def test_cash_deposit_rejection_and_manual_match_unmatch_cycle(self):
        r_cash = evaluate_vat_input_non_cash(
            total_amount=6_000_000,
            invoice_date="2025-07-10",
            has_valid_non_cash_proof=True,
            is_cash_deposit_excluded=True,
        )
        assert r_cash["status"] == "WARNING"
        assert r_cash["trigger"] == "EXCLUDED_CASH_DEPOSIT"
        assert r_cash["non_cash_verified"] is False

        ws_id, _ = _seed_workspace("ws_bm")
        doc_id, ext_id = _seed_invoice(ws_id, invoice_date="2025-08-10", total_amount=6_000_000, invoice_number="BM01")

        tx_cash = f"tx_cash_{uuid.uuid4().hex[:6]}"
        tx_small = f"tx_small_{uuid.uuid4().hex[:6]}"
        tx_valid = f"tx_ok_{uuid.uuid4().hex[:6]}"
        with get_db_cursor(commit=True) as cur:
            for tid, amt, desc in [
                (tx_cash, 6_000_000, "Nop tien mat truc tiep vao tai khoan CONG TY TNHH ABC"),
                (tx_small, 2_000_000, "UNC thanh toan mot phan HD BM01"),
                (tx_valid, 6_000_000, "Chuyen khoan UNC thanh toan HD BM01"),
            ]:
                cur.execute(
                    """
                    INSERT INTO bank_transactions (id, workspace_id, transaction_date, amount, description, reference_no)
                    VALUES (?, ?, '2025-08-11', ?, ?, ?)
                    """,
                    (tid, ws_id, amt, desc, tid.upper()),
                )

        # 1. Manual match with cash deposit must NOT clear
        res_cash = BankMatcher.match_manual(ws_id, doc_id, tx_cash)
        assert res_cash["cash_deposit_excluded"] is True
        assert res_cash["is_tt219_cleared"] == 0
        assert res_cash["non_cash_verified"] is False

        # 2. Manual match with insufficient amount must NOT clear
        res_small = BankMatcher.match_manual(ws_id, doc_id, tx_small)
        assert res_small["amount_sufficient"] is False
        assert res_small["is_tt219_cleared"] == 0

        # 3. Manual match with valid transfer clears non-cash and updates validations to PASS
        res_ok = BankMatcher.match_manual(ws_id, doc_id, tx_valid)
        assert res_ok["is_tt219_cleared"] == 1
        assert res_ok["non_cash_verified"] is True
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT status FROM validations WHERE extraction_id = ? AND rule_id = 'RULE_NON_CASH_VOUCHER'", (ext_id,))
            assert cur.fetchone()["status"] == "PASS"

        # 4. Unmatch reverts is_tt219_cleared to 0 and validations back to WARNING
        assert BankMatcher.unmatch(ws_id, doc_id) is True
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT reconcile_status, is_tt219_cleared FROM reconciliations WHERE document_id = ?", (doc_id,))
            rec_row = cur.fetchone()
            assert rec_row["reconcile_status"] == "unmatched"
            assert rec_row["is_tt219_cleared"] == 0
            cur.execute("SELECT status FROM validations WHERE extraction_id = ? AND rule_id = 'RULE_NON_CASH_VOUCHER'", (ext_id,))
            assert cur.fetchone()["status"] == "WARNING"


class TestExportersAndRAGSeparation:
    def test_all_three_vat_exporters_purge_01_2_and_apply_5m_deduction_gate(self):
        invoices = [
            {
                "seller_name": "NCC A",
                "seller_mst": "0101234567",
                "invoice_number": "000101",
                "invoice_series": "1C25TAA",
                "invoice_date": "2025-06-30",
                "total_amount_before_tax": 5_454_545,
                "vat_rate": 0.1,
                "vat_amount": 545_455,
                "total_amount": 6_000_000,
                "is_tt219_cleared": 0,
            },
            {
                "seller_name": "NCC B",
                "seller_mst": "0309876543",
                "invoice_number": "000102",
                "invoice_series": "1C25TBB",
                "invoice_date": "2025-07-02",
                "total_amount_before_tax": 5_454_545,
                "vat_rate": 0.1,
                "vat_amount": 545_455,
                "total_amount": 6_000_000,
                "is_tt219_cleared": 0,
            },
        ]

        # Path 1: VATReportGenerator
        xls1 = VATReportGenerator().generate_xlsx(invoices)
        wb1 = openpyxl.load_workbook(io.BytesIO(xls1))
        ws1 = wb1.active
        assert "01-2" not in ws1.title
        text1 = "\n".join(str(c.value or "") for row in ws1.iter_rows() for c in row)
        assert "01-2/GTGT" not in text1
        assert "MUA VÀO" in text1.upper()
        stats1 = VATReportGenerator().get_summary_stats(invoices)
        assert stats1["cash_limit_violations"] == 1
        assert stats1["total_deductible_vat"] == 545_455.0

        # Path 2: VATReportExporter
        xls2 = VATReportExporter().export_vat_report(invoices)
        wb2 = openpyxl.load_workbook(io.BytesIO(xls2))
        ws2 = wb2.active
        assert "01-2" not in ws2.title
        text2 = "\n".join(str(c.value or "") for row in ws2.iter_rows() for c in row)
        assert "01-2/GTGT" not in text2
        assert "BẢNG KÊ HÓA ĐƠN" in text2.upper()

        # Path 3: MISAExporter.export_vat_summary
        xls3 = MISAExporter().export_vat_summary(invoices)
        wb3 = openpyxl.load_workbook(io.BytesIO(xls3))
        ws3 = wb3.active
        assert "01-2" not in ws3.title
        text3 = "\n".join(str(c.value or "") for row in ws3.iter_rows() for c in row)
        assert "01-2/GTGT" not in text3
        assert "BẢNG KÊ HÓA ĐƠN" in text3.upper()
        # Col 11: Row 6 (2025-06-30, 6M < 20M) deductible == 545455; Row 7 (2025-07-02, 6M >= 5M unverified) == 0
        assert ws3.cell(row=6, column=11).value == 545_455
        assert ws3.cell(row=7, column=11).value == 0

    def test_rag_router_analytics_and_analyst_separation(self):
        r_amt = IntentRouter.route_query("Danh sách các hóa đơn trên 20 triệu?")
        assert r_amt["primary_intent"] == "ANALYTICS_SQL"
        assert r_amt["sub_type"] == "LARGE_INVOICES_BY_AMOUNT"
        assert r_amt["params"]["threshold"] == 20_000_000

        r_comp = IntentRouter.route_query("Danh sách các hóa đơn cần chứng từ thanh toán không dùng tiền mặt?")
        assert r_comp["primary_intent"] == "ANALYTICS_SQL"
        assert r_comp["sub_type"] == "NON_CASH_REQUIRED_INVOICES"

        r_law = IntentRouter.route_query("Quy định ngưỡng 5 triệu từ 01/07/2025 (NĐ 181 & NĐ 320) là gì?")
        assert r_law["primary_intent"] == "LEGAL_COMPLIANCE"
        assert r_law["sub_type"] == "STATUTORY_LAW"

        ws_id, _ = _seed_workspace("ws_rag")
        _seed_invoice(ws_id, invoice_date="2025-06-15", total_amount=10_000_000, invoice_number="PRE10")
        _seed_invoice(ws_id, invoice_date="2025-08-15", total_amount=6_000_000, invoice_number="POST6")

        over_20 = AnalyticsTools.get_large_invoices_tt219(ws_id, threshold=20_000_000)
        assert over_20["query_type"] == "LARGE_INVOICES_BY_AMOUNT"
        assert over_20["count"] == 0

        non_cash = AnalyticsTools.get_non_cash_required_invoices(ws_id)
        assert non_cash["query_type"] == "NON_CASH_REQUIRED_INVOICES"
        assert non_cash["count"] == 1
        assert non_cash["items"][0]["invoice_number"] == "POST6"
        assert non_cash["items"][0]["rule_threshold_vnd"] == 5_000_000

        rep_pre = generate_financial_audit_report({
            "invoice_number": "A1", "invoice_date": "2025-06-15", "total_amount": 8_500_000, "vendor_name": "NCC", "vendor_tax_id": "0101234567"
        })
        rep_post = generate_financial_audit_report({
            "invoice_number": "A2", "invoice_date": "2025-08-15", "total_amount": 8_500_000, "vendor_name": "NCC", "vendor_tax_id": "0101234567"
        })
        assert rep_pre["requires_non_cash"] is False
        assert rep_post["requires_non_cash"] is True
        assert rep_post["threshold_vnd"] == 5_000_000



@pytest.mark.parametrize("invalid", ["2025-07-01 garbage", "31/02/2026", "prefix 01/07/2025"])
def test_invalid_date_prefix_does_not_select_a_rule(invalid):
    result = evaluate_vat_input_non_cash("5.000.000đ", invalid)
    assert (result["status"], result["trigger"]) == ("NEEDS_REVIEW", "MISSING_DATE")


def test_unknown_buyer_and_ineligible_peers_do_not_trigger_daily_group():
    ws, _ = _seed_workspace()
    facts = dict(invoice_date="2025-07-01", vendor_tax_id="0123456789-123")
    doc, _ = _seed_invoice(ws, total_amount=3_000_000, **facts)
    for extra in (
        {"buyer_tax_id": "", "buyer_name": ""},
        {"buyer_tax_id": "0302223334"},
        {"reconcile_status": "duplicate_flagged"},
        {"status": "rejected"},
        {"invoice_type": "HOP_DONG_BAO_GIA"},
        {"invoice_type": "BAO_CAO_TAI_CHINH"},
        {"doc_type": "pdf_knowledge"},
        {"doc_type": "docx_knowledge"},
        {"doc_type": "bank_statement"},
        {"vendor_tax_id": "0123456789-124"},
        {"invoice_date": "2025-07-02"},
    ):
        _seed_invoice(ws, total_amount=2_000_000, **(facts | extra))
    cancelled, ext = _seed_invoice(ws, total_amount=2_000_000, **facts)
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE extractions SET raw_json = ? WHERE id = ?", ('{"status_note":"cancelled"}', ext))
    result = evaluate_workspace_same_day_non_cash(ws, doc)
    assert result["status"] == "PASS"
    assert result["snapshot"]["document_ids"] == [doc]


def test_inspector_edit_recomputes_both_sides_of_daily_group():
    from src.services.review_service import ReviewService

    ws, user = _seed_workspace()
    first, _ = _seed_invoice(ws, invoice_date="2025-07-02", total_amount=2_000_000)
    second, ext = _seed_invoice(ws, invoice_date="2025-07-02", total_amount=3_000_000)

    def validation(id_):
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT v.status FROM validations v JOIN extractions e ON e.id = v.extraction_id
                WHERE e.document_id = ? AND v.rule_id = 'RULE_NON_CASH_VOUCHER'
            """, (id_,))
            return cur.fetchone()["status"]

    ReviewService.update_field_optimistic(ws, first, 1, "invoice_date", "03/07/2025", user)
    assert [validation(id_) for id_ in (first, second)] == ["PASS", "PASS"]
    ReviewService.update_field_optimistic(ws, first, 2, "invoice_date", "02/07/2025", user)
    assert [validation(id_) for id_ in (first, second)] == ["WARNING", "WARNING"]
    ReviewService.update_field_optimistic(ws, second, 1, "total_amount", "1.000.000đ", user)
    assert [validation(id_) for id_ in (first, second)] == ["PASS", "PASS"]
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT total_amount FROM extractions WHERE id = ?", (ext,))
        assert cur.fetchone()["total_amount"] == 1_000_000


def test_one_bank_transaction_cannot_clear_two_invoices():
    cols = {"date_col": "date", "amount_col": "amount"}
    assert BankMatcher._map_row({"date": "31/02/2026", "amount": 6_000_000}, cols) is None
    assert BankMatcher._map_row({"date": "01/08/2025", "amount": 6_000_000}, cols)["date"] == "2025-08-01"
    ws, user = _seed_workspace()
    second_ws, _ = _seed_workspace()
    first, _ = _seed_invoice(ws, invoice_date="2025-08-01", total_amount=6_000_000, invoice_number="321")
    second, _ = _seed_invoice(ws, invoice_date="2025-08-01", total_amount=6_000_000, invoice_number="654")
    tx_id = f"tx_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO bank_transactions (id, workspace_id, transaction_date, amount, description)
            VALUES (?, ?, '2025-08-01', 6000000, 'UNC thanh toan HD 321')
        """, (tx_id, ws))
    assert BankMatcher.match_manual(ws, first, tx_id)["non_cash_verified"]
    with pytest.raises(ValueError):
        BankMatcher.match_manual(ws, second, tx_id)
    with pytest.raises(ValueError):
        BankMatcher.match_manual(second_ws, first, tx_id)
    assert not BankMatcher.reconcile_invoice(ws, second)["non_cash_verified"]
    assert BankMatcher.unmatch(ws, first)
    assert BankMatcher.match_manual(ws, second, tx_id)["non_cash_verified"]


def test_db_export_uses_daily_group_even_if_only_one_invoice_selected():
    from src.services.export_service import ExportService

    ws, _ = _seed_workspace()
    doc, ext = _seed_invoice(ws, invoice_date="2025-07-02", total_amount=2_000_000, status="approved")
    _seed_invoice(ws, invoice_date="2025-07-02", total_amount=3_000_000, status="approved")
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE extractions SET net_amount = 1800000, vat_amount = 200000, vat_rate = '10%' WHERE id = ?", (ext,))
    invoices = ExportService._load_invoices_for_export(ws, [doc])
    assert len(invoices) == 1
    assert invoices[0]["rule_evaluation"]["trigger"] == "SAME_DAY_AGGREGATE"
    assert VATReportGenerator()._process_invoice(invoices[0])["deductible_vat_amount"] == 0
    wb = openpyxl.load_workbook(io.BytesIO(MISAExporter().export_vat_summary(invoices)))
    assert wb.active.cell(6, 11).value == 0


def test_copilot_amount_operator_and_legal_backfill():
    from src.rag.copilot_engine import CopilotEngine
    from src.rag.chunker import DocumentChunker

    ws, _ = _seed_workspace()
    _seed_invoice(ws, invoice_date="2025-07-02", total_amount=20_000_000, invoice_number="BOUNDARY")
    assert "BOUNDARY" not in CopilotEngine().query(ws, "Danh sách hóa đơn trên 20 triệu?")["answer"]
    assert "BOUNDARY" in CopilotEngine().query(ws, "Hóa đơn từ 5 triệu trở lên?")["answer"]
    assert IntentRouter.route_query("Quy định ngưỡng 5 triệu theo NĐ 181 và NĐ 320?")["sub_type"] == "STATUTORY_LAW"
    reply = CopilotEngine().query(ws, "Quy định ngưỡng 5 triệu theo NĐ 181 và NĐ 320?")
    assert "theo thời kỳ" in reply["answer"]
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) FROM rag_chunks WHERE workspace_id = ? AND chunk_type = 'legal_clause'", (ws,))
        assert cur.fetchone()[0] == len(DocumentChunker.get_statutory_legal_chunks(ws))



def test_mvp1_api_smoke_and_rbac(monkeypatch, tmp_path):
    import json
    from app import app
    from src.services import export_service
    from src.rag.copilot_engine import CopilotEngine

    ws, owner = _seed_workspace()
    outsider_ws, outsider = _seed_workspace()
    draft, _ = _seed_invoice(ws, invoice_date="2025-07-02", total_amount=3_000_000)
    approved, approved_ext = _seed_invoice(ws, invoice_date="2025-07-02", total_amount=2_000_000, status="approved")
    tx = f"tx_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE extractions SET vat_amount = 200000, net_amount = 1800000 WHERE id = ?", (approved_ext,))
        cur.execute("""
            INSERT INTO bank_transactions (id, workspace_id, transaction_date, amount, description)
            VALUES (?, ?, '2025-07-03', 2000000, 'cash deposit')
        """, (tx, ws))
    monkeypatch.setattr(export_service, "EXPORT_DIR", tmp_path)
    monkeypatch.setattr("src.rag.copilot_engine.time.sleep", lambda _: None)
    client = app.test_client()
    base = f"/api/v1/workspaces/{ws}"
    headers = {"X-User-ID": owner}

    with monkeypatch.context() as config:
        config.setitem(app.config, "TESTING", False)
        assert client.get(f"{base}/reconcile", headers=headers).status_code == 401
    assert client.get(f"{base}/reconcile", headers={"X-User-ID": outsider}).status_code == 403
    payload = client.get(f"{base}/reconcile", headers=headers)
    assert payload.status_code == 200, payload.get_json()
    item = next(row for row in payload.get_json()["data"]["items"] if row["document_id"] == approved)
    assert item["requires_non_cash"] and not item["non_cash_verified"]
    assert item["rule_threshold_vnd"] == 5_000_000
    assert item["rule_legal_basis"] and item["rule_status"] == "WARNING"
    assert item["rule_trigger"] == "SAME_DAY_AGGREGATE"

    match = client.post(f"{base}/reconcile/manual", headers=headers, json={"document_id": approved, "bank_transaction_id": tx})
    assert match.status_code == 200 and match.get_json()["data"]["is_tt219_cleared"] == 0
    unmatch = client.post(f"{base}/reconcile/unmatch", headers=headers, json={"document_id": approved})
    assert unmatch.status_code == 200 and unmatch.get_json()["data"]["unmatched"]

    export = f"{base}/exports"
    assert client.post(export, headers=headers, json={"batch_type": "vat_report", "document_ids": [draft]}).status_code == 400
    exported = client.post(export, headers=headers, json={"batch_type": "vat_report", "document_ids": [approved]})
    assert exported.status_code == 201, exported.get_json()
    assert "01-2" not in exported.get_json()["data"]["filename"]

    foreign_session = CopilotEngine.create_session(outsider_ws, outsider)
    foreign_id = foreign_session["session_id"]
    assert client.get(f"{base}/copilot/sessions/{foreign_id}/messages", headers=headers).status_code == 404
    assert client.post(f"{base}/rag/chat", headers=headers, json={"prompt": "Hóa đơn nào?", "session_id": foreign_id}).status_code == 404

    for prompt, expected in (
        ("Hóa đơn từ 5 triệu trở lên?", "ANALYTICS_SQL"),
        ("Danh sách hóa đơn cần chứng từ thanh toán không dùng tiền mặt?", "ANALYTICS_SQL"),
        ("Quy định ngưỡng 5 triệu theo NĐ 181 và NĐ 320?", "LEGAL_COMPLIANCE"),
    ):
        response = client.post(f"{base}/rag/chat", headers=headers, json={"prompt": prompt}, buffered=True)
        assert response.status_code == 200
        events = [json.loads(line[6:]) for line in response.get_data(as_text=True).splitlines() if line.startswith("data: ")]
        assert events[-1]["done"] and events[-1]["intent"] == expected

