"""
Test Suite for Semantic Verifier and Statutory Transition Framework
Validates:
1. Statutory transition between Thông tư 219/2013/TT-BTC (< 2025-07-01)
   and Luật Thuế GTGT 48/2024/QH15 & Thông tư 69/2025/TT-BTC (>= 2025-07-01).
2. Non-cash payment threshold warnings (>= 20M VND).
3. Soft Rule 002: Sensitive personal expenses detection.
4. Business mismatch detection between seller industry and line items.
5. Qwen GGUF verifier RAM guard and safe rule-based fallback.
"""

import pytest
from src.services.semantic_verifier import (
    RuleBasedSemanticVerifier,
    QwenGGUFSemanticVerifier,
    get_semantic_verifier,
    ENABLE_LOCAL_LLM
)


class TestStatutoryTransition:
    """Verifies temporal validity of VAT regulations according to official tax reform."""

    def test_pre_2025_statutory_framework(self):
        """Invoices before July 1, 2025 must cite Thông tư 219/2013/TT-BTC."""
        verifier = RuleBasedSemanticVerifier()
        invoice_data = {
            "invoice_date": "15/12/2024",
            "total_amount": 25000000.0,
            "seller_name": "Công ty TNHH Thiết bị Văn phòng ABC",
            "line_items": [
                {"description": "Máy in Canon 2900", "total_amount": 25000000.0}
            ]
        }
        res = verifier.verify(invoice_data)
        assert "Thông tư 219/2013/TT-BTC" in res["statutory_framework"]
        assert any("Thông tư 219/2013/TT-BTC" in note for note in res["advisory_notes"])
        assert any("20" in note and "tiền mặt" in note for note in res["advisory_notes"])

    def test_post_2025_statutory_framework(self):
        """Invoices on or after July 1, 2025 must cite Luật 48/2024/QH15 & TT 69/2025/TT-BTC."""
        verifier = RuleBasedSemanticVerifier()
        invoice_data = {
            "invoice_date": "2025-08-15",
            "total_amount": 35000000.0,
            "seller_name": "Công ty TNHH Công nghệ Tin học XYZ",
            "line_items": [
                {"description": "Máy chủ Dell PowerEdge", "total_amount": 35000000.0}
            ]
        }
        res = verifier.verify(invoice_data)
        assert "Luật Thuế GTGT số 48/2024/QH15" in res["statutory_framework"]
        assert "Thông tư 69/2025/TT-BTC" in res["statutory_framework"]
        assert any("48/2024/QH15" in note for note in res["advisory_notes"])
        assert any("69/2025/TT-BTC" in note for note in res["advisory_notes"])

    def test_sub_20m_invoice_respects_effective_date_thresholds(self):
        """Pre-2025-07-01 8.5M invoice is below 20M threshold; post-2025-07-01 8.5M requires non-cash (>= 5M)."""
        verifier = RuleBasedSemanticVerifier()

        pre_july_invoice = {
            "invoice_date": "2025-06-15",
            "total_amount": 8500000.0,
            "seller_name": "Công ty Cổ phần Văn phòng phẩm Hồng Hà",
            "line_items": [
                {"description": "Giấy in A4 Double A", "total_amount": 8500000.0}
            ]
        }
        res_pre = verifier.verify(pre_july_invoice)
        assert not any("không dùng tiền mặt" in note for note in res_pre["advisory_notes"])

        post_july_invoice = {
            "invoice_date": "2025-09-01",
            "total_amount": 8500000.0,
            "seller_name": "Công ty Cổ phần Văn phòng phẩm Hồng Hà",
            "line_items": [
                {"description": "Giấy in A4 Double A", "total_amount": 8500000.0}
            ]
        }
        res_post = verifier.verify(post_july_invoice)
        assert any("không dùng tiền mặt" in note for note in res_post["advisory_notes"])
        assert "NĐ 181/2025" in res_post["statutory_framework"] or "Luật" in res_post["statutory_framework"]


class TestSemanticSoftRules:
    """Verifies RULE_SOFT_002: personal expenses and business mismatch."""

    def test_sensitive_personal_expense_detected(self):
        verifier = RuleBasedSemanticVerifier()
        invoice_data = {
            "invoice_date": "2025-01-10",
            "total_amount": 15000000.0,
            "seller_name": "Khu Nghỉ Dưỡng & Spa Sen Vàng",
            "line_items": [
                {"description": "Dịch vụ massage trị liệu và xông hơi vip", "total_amount": 15000000.0}
            ]
        }
        res = verifier.verify(invoice_data)
        assert res["is_valid"] is False
        assert "SENSITIVE_EXPENSE_DETECTED" in res["flags"]
        assert any("nhạy cảm" in note.lower() for note in res["advisory_notes"])

    def test_business_mismatch_detected(self):
        verifier = RuleBasedSemanticVerifier()
        invoice_data = {
            "invoice_date": "2025-02-15",
            "total_amount": 5000000.0,
            "seller_name": "Nhà thuốc An Khang Dược phẩm",
            "line_items": [
                {"description": "Xi măng Vicem Hà Tiên PCB40", "total_amount": 5000000.0}
            ]
        }
        res = verifier.verify(invoice_data)
        assert res["is_valid"] is False
        assert "VENDOR_ITEM_COHERENCE_WARNING" in res["flags"]
        assert any("tương thích" in note.lower() or "đăng ký kinh doanh" in note.lower() for note in res["advisory_notes"])

    def test_clean_business_expense_passes(self):
        verifier = RuleBasedSemanticVerifier()
        invoice_data = {
            "invoice_date": "2025-03-20",
            "total_amount": 12000000.0,
            "seller_name": "Công ty TNHH Máy tính và Thiết bị VP Phong Vũ",
            "line_items": [
                {"description": "Màn hình Dell 24 inch P2419H", "total_amount": 12000000.0}
            ]
        }
        res = verifier.verify(invoice_data)
        assert res["is_valid"] is True
        assert len(res["flags"]) == 0


class TestQwenVerifierRAMGuardAndFallback:
    """Verifies Qwen GGUF verifier safety on constrained 8GB/CPU target machine."""

    def test_disabled_by_default(self):
        """ENABLE_LOCAL_LLM must be False by default on i3 8GB hardware."""
        assert ENABLE_LOCAL_LLM is False

    def test_factory_returns_rule_based_by_default(self):
        verifier = get_semantic_verifier()
        assert isinstance(verifier, RuleBasedSemanticVerifier)

    def test_qwen_verifier_safe_fallback(self):
        """Even if instantiated, Qwen verifier safely falls back to rule-based when inactive."""
        qwen_verifier = QwenGGUFSemanticVerifier()
        invoice_data = {
            "invoice_date": "2025-10-01",
            "total_amount": 30000000.0,
            "seller_name": "Công ty TNHH Cung cấp Dịch vụ Tin học",
            "line_items": [
                {"description": "Dịch vụ bảo trì hệ thống máy chủ", "total_amount": 30000000.0}
            ]
        }
        res = qwen_verifier.verify(invoice_data)
        assert res["engine"] == "rule_based"
        assert "Luật Thuế GTGT số 48/2024/QH15" in res["statutory_framework"]

    def test_qwen_ram_guard_triggers_fallback_even_when_enabled(self, monkeypatch):
        """When ENABLE_LOCAL_LLM=1 but available RAM < 1.2 GB, must safely fall back to rule-based."""
        import psutil
        from types import SimpleNamespace

        monkeypatch.setenv("ENABLE_LOCAL_LLM", "1")
        monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=900_000_000))

        qwen_verifier = QwenGGUFSemanticVerifier(model_path="models/qwen_gguf/dummy.gguf")
        invoice_data = {
            "invoice_date": "2025-11-01",
            "total_amount": 28000000.0,
            "seller_name": "Công ty TNHH Dịch vụ Kỹ thuật",
            "line_items": [
                {"description": "Bảo trì hệ thống mạng nội bộ", "total_amount": 28000000.0}
            ]
        }
        res = qwen_verifier.verify(invoice_data)
        assert res["engine"] == "rule_based"
        assert "Luật Thuế GTGT số 48/2024/QH15" in res["statutory_framework"]
