# -*- coding: utf-8 -*-
"""
Unit Test Suite for VN-Invoice-Extractor.
Tests:
- Numeric safe cast functions
- Internal Financial Rules Engine (TT 219, TT 78, MST 10/13 digits, Math Tolerance)
- Document Chunker for RAG
- Storage Hardening (Anti-Spoofing, Path Traversal, Zip-bomb Protection)
"""
import io
import zipfile
import pytest
from decimal import Decimal
from src.pipeline.orchestrator import _safe_cast_to_numeric
from src.reconcile.internal_checks import to_decimal_vnd, InternalChecks
from src.rag.chunker import DocumentChunker
from src.services.storage import StorageService, StorageError

class TestSafeCast:
    def test_safe_cast_basic_and_complex_strings(self):
        assert _safe_cast_to_numeric(12345) == 12345.0
        assert _safe_cast_to_numeric("12,345") == 12345.0
        assert _safe_cast_to_numeric("1.500.000 đ") == 1500000.0
        assert _safe_cast_to_numeric("12.500.000,50 VND") == 12500000.5
        assert _safe_cast_to_numeric(None, default=0.0) == 0.0
        assert _safe_cast_to_numeric("chữ không phải số", default=-1.0) == -1.0

    def test_to_decimal_vnd_zero_trust(self):
        assert to_decimal_vnd("20.000.000 đ") == Decimal("20000000")
        assert to_decimal_vnd("1.500.000 VND") == Decimal("1500000")
        assert to_decimal_vnd(None) == Decimal("0")
        assert to_decimal_vnd("invalid") == Decimal("0")
        assert to_decimal_vnd(1500000) == Decimal("1500000")

class TestRuleEngine:
    def test_math_check_valid(self):
        invoice = {
            "net_amount": 1000000,
            "vat_amount": 100000,
            "total_amount": 1100000,
            "vendor_tax_id": "0102030405",
            "vendor_name": "Công ty TNHH Phần mềm"
        }
        issues = InternalChecks.run_all_checks(invoice)
        math_issues = [i for i in issues if i["rule_id"] == "RULE_MATH_001"]
        assert len(math_issues) == 1
        assert math_issues[0]["status"] == "PASS"

    def test_math_check_discrepancy_fail(self):
        invoice = {
            "net_amount": 1000000,
            "vat_amount": 100000,
            "total_amount": 1500000,  # Sai lệch 400.000đ
            "vendor_tax_id": "0102030405",
            "vendor_name": "Công ty TNHH Phần mềm"
        }
        issues = InternalChecks.run_all_checks(invoice)
        math_issues = [i for i in issues if i["rule_id"] == "RULE_MATH_001"]
        assert len(math_issues) == 1
        assert math_issues[0]["status"] == "FAIL"

    def test_tax_id_valid_and_invalid(self):
        # 10 digits -> PASS
        issues_10 = InternalChecks.check_tax_id("0101234567")
        assert issues_10["status"] == "PASS"

        # 13 digits (branch) -> PASS
        issues_13 = InternalChecks.check_tax_id("0101234567-001")
        assert issues_13["status"] == "PASS"

        # 8 digits -> FAIL
        issues_8 = InternalChecks.check_tax_id("12345678")
        assert issues_8["status"] == "FAIL"

    def test_tt219_non_cash_payment_threshold(self):
        # Pre-2025-07-01 (TT 219/2013): 20M threshold
        issue_pre_large = InternalChecks.check_non_cash_threshold(
            Decimal("25000000"), invoice_date="2025-06-30"
        )
        assert issue_pre_large["status"] == "WARNING"

        issue_pre_small = InternalChecks.check_non_cash_threshold(
            Decimal("15000000"), invoice_date="2025-06-30"
        )
        assert issue_pre_small["status"] == "PASS"

        # Post-2025-07-01 (Luat 48/2024 & ND 181/2025): 5M threshold
        issue_post_medium = InternalChecks.check_non_cash_threshold(
            Decimal("6000000"), invoice_date="2025-07-01"
        )
        assert issue_post_medium["status"] == "WARNING"

        # Missing invoice_date -> cannot assume threshold -> WARNING (NEEDS_REVIEW)
        issue_no_date = InternalChecks.check_non_cash_threshold(Decimal("3000000"))
        assert issue_no_date["status"] == "WARNING"

    def test_education_zero_vat_policy(self):
        # Educational institute with KCT (Không chịu thuế) -> PASS
        issue_edu_kct = InternalChecks.check_vat_education_policy(
            vat=Decimal("0"), vat_rate="KCT", vendor_name="Đại học FPT",
            items_desc="Học phí kỳ 1", invoice_date="2025-09-01"
        )
        assert issue_edu_kct["status"] == "PASS"

        # Educational institute mistakenly marked 0% instead of KCT -> WARNING (separation rule)
        issue_edu_zero = InternalChecks.check_vat_education_policy(
            vat=Decimal("0"), vat_rate="0%", vendor_name="Đại học FPT",
            items_desc="Học phí kỳ 1", invoice_date="2025-09-01"
        )
        assert issue_edu_zero["status"] == "WARNING"

        # VAT 0% on commercial restaurant (no export docs) -> WARNING
        issue_non_edu = InternalChecks.check_vat_education_policy(
            vat=Decimal("0"), vat_rate="0%", vendor_name="Nhà hàng Hải sản Biển Đông",
            items_desc="Tiệc liên hoan", invoice_date="2025-09-01"
        )
        assert issue_non_edu["status"] == "WARNING"

class TestChunker:
    def test_chunk_invoice(self):
        invoice_doc = {
            "doc_id": "doc_test_100",
            "invoice_number": "HD-001",
            "invoice_date": "2024-10-15",
            "seller_name": "Công ty ABC",
            "seller_tax_id": "0109999999",
            "buyer_name": "Công ty XYZ",
            "buyer_tax_id": "0308888888",
            "total_amount": 15000000,
            "vat_amount": 1500000,
            "line_items": [
                {"description": "Dịch vụ phần mềm", "quantity": 1, "unit_price": 10000000, "total_amount": 10000000},
                {"description": "Phí bảo trì server", "quantity": 1, "unit_price": 5000000, "total_amount": 5000000}
            ]
        }
        chunks = DocumentChunker.chunk_invoice(invoice_doc, workspace_id="ws_test", kb_id="kb_test")
        assert len(chunks) == 4  # 1 header + 2 line items + 1 footer
        assert chunks[0]["chunk_type"] == "header"
        assert chunks[1]["chunk_type"] == "line_item"
        assert chunks[2]["chunk_type"] == "line_item"
        assert chunks[3]["chunk_type"] == "footer"

    def test_chunk_text_document(self):
        text = "Đoạn văn thứ nhất nói về chính sách thuế. " * 30 + "\n\n" + "Đoạn văn thứ hai nói về đối soát ngân hàng. " * 30
        chunks = DocumentChunker.chunk_text_document(text, "doc_txt_1", "Tài liệu kiểm toán", "ws_test", "kb_test")
        assert len(chunks) >= 2
        for c in chunks:
            assert c["workspace_id"] == "ws_test"
            assert "chính sách" in c["content"] or "đối soát" in c["content"]

    def test_statutory_legal_chunks(self):
        statutory = DocumentChunker.get_statutory_legal_chunks("ws_test", "kb_test")
        assert len(statutory) >= 3
        titles = [s["title"] for s in statutory]
        assert any("Thông tư 219" in t for t in titles)
        assert any("Thông tư 78" in t for t in titles)

class TestStorageHardening:
    def test_sanitize_filename_prevents_traversal_and_null(self):
        with pytest.raises(StorageError, match="Path Traversal"):
            StorageService.sanitize_filename("../../etc/passwd")

        with pytest.raises(StorageError, match="Path Traversal"):
            StorageService.sanitize_filename("invoice\0malicious.pdf")

        with pytest.raises(StorageError, match="Path Traversal"):
            StorageService.sanitize_filename("C:\\Windows\\System32\\calc.exe")

        clean = StorageService.sanitize_filename("Hóa đơn GTGT tháng 11.pdf")
        assert "Hóa đơn GTGT tháng 11.pdf" in clean

    def test_anti_spoofing_magic_bytes(self):
        # Fake PDF: named .pdf but containing plain text
        fake_pdf = b"Hello world, I am not a real PDF"
        with pytest.raises(StorageError, match="giả mạo phần mở rộng"):
            StorageService.validate_file("fake.pdf", fake_pdf)

        # Real PDF header
        real_pdf = b"%PDF-1.4\n%real content"
        ext = StorageService.validate_file("real.pdf", real_pdf)
        assert ext == "pdf"

        # Fake PNG
        fake_png = b"Not a PNG"
        with pytest.raises(StorageError, match="giả mạo phần mở rộng"):
            StorageService.validate_file("fake.png", fake_png)

        # Real PNG header
        real_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        assert StorageService.validate_file("real.png", real_png) == "png"

    def test_zip_bomb_prevention(self):
        # Construct a synthetic zip-bomb with path traversal or extreme decompression
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            # Traversal inside zip entry
            zf.writestr("../../escape.txt", b"escaped content")
        
        with pytest.raises(StorageError, match="Path Traversal"):
            StorageService.validate_file("bomb.xlsx", buf.getvalue())
