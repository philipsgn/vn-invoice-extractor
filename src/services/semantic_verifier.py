# -*- coding: utf-8 -*-
"""
Semantic Verifier Service.
Provides legal & business semantics advisory according to Vietnamese Tax Laws:
- Luật Thuế GTGT số 48/2024/QH15 & Thông tư 69/2025/TT-BTC (Hiệu lực từ 01/07/2025)
- Thông tư 219/2013/TT-BTC (Áp dụng lịch sử cho hóa đơn trước 01/07/2025)

Principles:
1. 100% Offline & Local-first: 0 external API dependencies.
2. RAM-Safe on Intel Core i3: Rule-based engine is default (0 MB RAM overhead, <5ms latency).
3. Non-definitive Advisory: Provides audit notes & statutory citations, does NOT make legal conclusions.
4. Temporal Transition: Selects statutory framework based on invoice date.
"""
import os
import re
import logging
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from datetime import datetime

from src.rules.rule_pack import (
    evaluate_cit_expense_non_cash,
    evaluate_e_invoice_regime,
    evaluate_vat_input_non_cash,
    evaluate_vat_treatment,
    evaluate_workspace_same_day_non_cash,
    parse_business_date,
    safe_vnd_decimal,
)

logger = logging.getLogger("invoice_api.semantic_verifier")

# Default: Local LLM disabled to protect RAM on target Intel Core i3 (8GB RAM)
ENABLE_LOCAL_LLM = os.environ.get("ENABLE_LOCAL_LLM", "0").lower() in ("1", "true", "yes")

# Statutory transition cutoff: July 1, 2025
STATUTORY_TRANSITION_DATE = datetime(2025, 7, 1)

# Sensitive personal expense keywords (RULE_SOFT_002)
SENSITIVE_KEYWORDS = [
    "trang sức", "vàng bạc", "kim cương", "đá quý",
    "mỹ phẩm", "massage", "spa", "thẩm mỹ",
    "chơi golf", "sân golf", "du lịch cá nhân", "nghỉ dưỡng",
    "vé xem phim", "quà biếu cá nhân", "rượu ngoại", "xì gà",
]

# Business-mismatch heuristic pairs (vendor keyword vs forbidden item keyword)
MISMATCH_PATTERNS = [
    (r"(xây dựng|bê tông|cơ khí|kỹ thuật|thiết bị)", [r"(hải sản|thực phẩm tươi|thịt bò|rau củ)"]),
    (r"(phần mềm|tin học|công nghệ)", [r"(vật liệu xây dựng|xi măng|cát đá)"]),
    (r"(dược phẩm|y tế|phòng khám|nhà thuốc)", [r"(linh kiện xe máy|phụ tùng ô tô|xi măng|vật liệu xây dựng)"]),
]


class BaseSemanticVerifier(ABC):
    """Abstract interface for invoice semantic verifiers."""

    @abstractmethod
    def verify(self, invoice_data: Dict[str, Any]) -> Dict[str, Any]:
        """Runs semantic audit on invoice data and returns advisory findings."""
        pass


class RuleBasedSemanticVerifier(BaseSemanticVerifier):
    """
    Deterministic rule-based semantic advisor implementing RULE_SOFT_002.
    Zero RAM overhead, safe for Intel Core i3 with 1GB available RAM.
    """

    def _parse_invoice_date(self, date_str: Optional[str]) -> Optional[datetime]:
        if not date_str:
            return None
        date_str = str(date_str).strip()
        # Common Vietnamese and ISO formats: YYYY-MM-DD, DD/MM/YYYY, DD-MM-YYYY
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(date_str, fmt)
            except ValueError:
                continue
        # Fallback regex for "Ngày ... tháng ... năm ..."
        m = re.search(r"(\d{1,2})[\s/-]+(?:tháng\s+)?(\d{1,2})[\s/-]+(?:năm\s+)?(\d{4})", date_str, re.IGNORECASE)
        if m:
            try:
                return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            except ValueError:
                pass
        return None

    def _determine_legal_framework(self, inv_date: Optional[datetime]) -> Dict[str, Any]:
        if inv_date is None:
            return {
                "name": "Cần xác định ngày hóa đơn (TT 219/2013 trước 01/07/2025 vs Luật 48/2024 & NĐ 181/2025 từ 01/07/2025)",
                "period": "UNKNOWN_DATE",
                "non_cash_rule": "Điều 14 Luật 48/2024/QH15 & Điều 26 NĐ 181/2025/NĐ-CP (hoặc Điều 15 TT 219/2013/TT-BTC trước 01/07/2025)",
                "zero_vat_rule": "Điều 9 Luật 48/2024/QH15 & TT 69/2025/TT-BTC (KCT: Khoản 13 Điều 5 Luật 48)",
                "effective_date": "Cần xác định ngày hóa đơn để áp dụng chính xác",
            }
        vat_rule = evaluate_vat_input_non_cash(0, inv_date)
        einv_rule = evaluate_e_invoice_regime(inv_date)
        cit_rule = evaluate_cit_expense_non_cash(0, inv_date)
        d_only = inv_date.date() if isinstance(inv_date, datetime) else inv_date
        if d_only >= STATUTORY_TRANSITION_DATE.date():
            name_parts = ["Luật Thuế GTGT số 48/2024/QH15", "Nghị định 181/2025/NĐ-CP", "Thông tư 69/2025/TT-BTC"]
            if vat_rule.get("version") == "v2026_nd144":
                name_parts.append("Nghị định 144/2026/NĐ-CP")
            if einv_rule.get("version") == "v2026_nd254":
                name_parts.append("Nghị định 254/2026/NĐ-CP & Thông tư 91/2026/TT-BTC")
            return {
                "name": ", ".join(name_parts),
                "period": vat_rule.get("version") or "POST_2025_07_01",
                "non_cash_rule": vat_rule["legal_basis"],
                "cit_rule": cit_rule["legal_basis"],
                "e_invoice_rule": einv_rule["legal_basis"],
                "zero_vat_rule": "Điều 9 Luật 48/2024/QH15 & Thông tư 69/2025/TT-BTC",
                "kct_rule": "Khoản 13 Điều 5 Luật Thuế GTGT 48/2024/QH15",
                "effective_date": vat_rule.get("effective_from") or "2025-07-01",
            }
        return {
            "name": "Thông tư 219/2013/TT-BTC (Quy định lịch sử trước 01/07/2025)",
            "period": "PRE_2025_07_01",
            "non_cash_rule": vat_rule["legal_basis"],
            "cit_rule": cit_rule["legal_basis"],
            "e_invoice_rule": einv_rule["legal_basis"],
            "zero_vat_rule": "Điều 9 Thông tư 219/2013/TT-BTC",
            "kct_rule": "Khoản 13 Điều 4 Thông tư 219/2013/TT-BTC",
            "effective_date": "Hiệu lực đến hết 30/06/2025",
        }

    def verify(self, invoice_data: Dict[str, Any]) -> Dict[str, Any]:
        advisory_notes: List[str] = []
        flags: List[str] = []
        citations: List[Dict[str, str]] = []

        date_val = invoice_data.get("invoice_date") or invoice_data.get("date")
        parsed_d = parse_business_date(date_val)
        inv_date = datetime.combine(parsed_d, datetime.min.time()) if parsed_d else None
        framework = self._determine_legal_framework(inv_date)

        total_amount = float(safe_vnd_decimal(invoice_data.get("total_amount")))
        vendor_name = str(invoice_data.get("vendor_name") or invoice_data.get("seller_name") or "").lower()

        # Extract line items
        line_items = invoice_data.get("line_items") or invoice_data.get("items") or []
        item_names = []
        if isinstance(line_items, list):
            for it in line_items:
                if isinstance(it, dict):
                    name = it.get("item_name") or it.get("name") or it.get("description") or ""
                    if name:
                        item_names.append(str(name))
                elif isinstance(it, str):
                    item_names.append(it)

        # 1. Check non-cash payment threshold via Regulation-Aware Rule Pack 2026
        ws_id = invoice_data.get("workspace_id")
        doc_id = invoice_data.get("document_id")
        if ws_id and doc_id:
            vat_eval = evaluate_workspace_same_day_non_cash(
                workspace_id=ws_id,
                document_id=doc_id,
                candidate_facts=invoice_data,
            )
        else:
            vat_eval = evaluate_vat_input_non_cash(
                total_amount=total_amount,
                invoice_date=parsed_d,
            )
        cit_eval = evaluate_cit_expense_non_cash(total_amount=total_amount, expense_date=parsed_d)
        einv_eval = evaluate_e_invoice_regime(parsed_d)

        if vat_eval.get("trigger") == "MISSING_DATE":
            advisory_notes.append(vat_eval["message"])
            flags.append("MISSING_INVOICE_DATE_NEEDS_REVIEW")
        elif vat_eval.get("requires_non_cash") and not vat_eval.get("non_cash_verified"):
            advisory_notes.append(vat_eval["message"])
            flags.append("NON_CASH_PAYMENT_REQUIRED")
            flags.append("TT219_TT69_NON_CASH_REQUIRED")
            citations.append({
                "statute": framework["name"],
                "article": vat_eval["legal_basis"],
                "version": str(vat_eval.get("version") or ""),
                "effective_from": str(vat_eval.get("effective_from") or ""),
                "topic": "Thanh toán không dùng tiền mặt",
            })

        # 2. Check sensitive / personal consumption expenses (RULE_SOFT_002)
        flagged_sensitive = []
        for name in item_names:
            lower_name = name.lower()
            for kw in SENSITIVE_KEYWORDS:
                if kw in lower_name:
                    flagged_sensitive.append((name, kw))
                    break

        if flagged_sensitive:
            flagged_str = ", ".join([f"'{it[0]}'" for it in flagged_sensitive[:3]])
            note = (
                f"Phát hiện mặt hàng nhạy cảm hoặc có nguy cơ là chi tiêu cá nhân ({flagged_str}): "
                f"Khuyến nghị kế toán viên rà soát quy chế tài chính và hồ sơ chứng minh phục vụ sản xuất kinh doanh."
            )
            advisory_notes.append(note)
            flags.append("SENSITIVE_EXPENSE_DETECTED")
            citations.append({
                "statute": "Luật Quản lý Thuế & Luật Thuế TNDN",
                "article": "Chi phí hợp lý phục vụ sản xuất kinh doanh",
                "topic": "Chi phí nhạy cảm / cá nhân"
            })

        # 3. Check vendor vs item description coherence
        if vendor_name and item_names:
            for v_pattern, forbidden_patterns in MISMATCH_PATTERNS:
                if re.search(v_pattern, vendor_name, re.IGNORECASE):
                    for f_pat in forbidden_patterns:
                        mismatched_items = [it for it in item_names if re.search(f_pat, it, re.IGNORECASE)]
                        if mismatched_items:
                            note = (
                                f"Phát hiện khả năng không tương thích rõ nét giữa tên đơn vị bán ({vendor_name[:40]}) "
                                f"và mặt hàng xuất bán ({mismatched_items[0]}): Khuyến nghị đối chiếu đăng ký kinh doanh/hợp đồng."
                            )
                            advisory_notes.append(note)
                            flags.append("VENDOR_ITEM_COHERENCE_WARNING")
                            break

        # 4. Check explicit 0% vs KCT VAT treatment advisory (never conflate KCT with 0%)
        raw_vat_rate = str(invoice_data.get("vat_rate") or "").strip()
        raw_vat_treat = str(invoice_data.get("vat_treatment") or "").strip()
        explicit_zero_or_kct = raw_vat_rate.lower().replace("%", "") in ("0", "0.0", "kct", "không chịu thuế", "khong chiu thue") or raw_vat_treat.upper() in ("KCT", "ZERO_RATE")
        for it in line_items:
            if isinstance(it, dict):
                r = str(it.get("vat_rate") or "").strip().lower().replace("%", "")
                if r in ("0", "0.0", "kct", "không chịu thuế", "khong chiu thue"):
                    explicit_zero_or_kct = True
                    if not raw_vat_rate:
                        raw_vat_rate = str(it.get("vat_rate") or "")
                    break

        if explicit_zero_or_kct:
            vt_res = evaluate_vat_treatment(
                vat_amount=invoice_data.get("vat_amount", 0),
                vat_rate=raw_vat_rate,
                vendor_name=vendor_name,
                items_desc=" ".join(item_names),
                invoice_date=parsed_d,
                vat_treatment=raw_vat_treat or None,
            )
            if vt_res.get("vat_treatment") == "KCT":
                advisory_notes.append(vt_res["message"])
                if vt_res.get("status") != "PASS":
                    flags.append("VAT_KCT_VERIFICATION_REQUIRED")
                citations.append({
                    "statute": framework["name"],
                    "article": vt_res["legal_basis"],
                    "topic": "Đối tượng không chịu thuế GTGT (KCT)"
                })
            elif vt_res.get("vat_treatment") == "ZERO_RATE":
                advisory_notes.append(vt_res["message"])
                flags.append("ZERO_VAT_DOCUMENTATION_CHECK")
                citations.append({
                    "statute": framework["name"],
                    "article": vt_res["legal_basis"],
                    "topic": "Hồ sơ chứng từ thuế suất 0%"
                })

        # Return standardized advisory payload
        return {
            "is_advisory": True,
            "engine": "rule_based",
            "is_valid": len(flags) == 0,
            "advisory_notes": advisory_notes,
            "flags": flags,
            "statutory_framework": framework["name"],
            "legal_framework": framework["name"],
            "statutory_citations": citations,
            "inspected_items_count": len(item_names),
            "rule_pack": vat_eval,
            "cit_rule_pack": cit_eval,
            "e_invoice_regime": einv_eval,
        }


class QwenGGUFSemanticVerifier(BaseSemanticVerifier):
    """
    Optional LLM-based Semantic Verifier using local Qwen 2.5 LoRA GGUF.
    Enforces strict RAM guards:
    - Disabled by default (ENABLE_LOCAL_LLM=False).
    - Requires available RAM >= 1.2 GB before loading.
    - Clamped to 2 CPU threads, n_ctx=2048.
    - Falls back safely to RuleBasedSemanticVerifier if constraints not met.
    """

    def __init__(self, model_path: Optional[str] = None):
        self.model_path = model_path
        self._fallback = RuleBasedSemanticVerifier()

    def verify(self, invoice_data: Dict[str, Any]) -> Dict[str, Any]:
        # Always check Feature Flag first
        enable_flag = os.environ.get("ENABLE_LOCAL_LLM", "0").lower() in ("1", "true", "yes")
        if not enable_flag:
            return self._fallback.verify(invoice_data)

        # Check available RAM before allocating
        try:
            import psutil
            avail_ram_bytes = psutil.virtual_memory().available
            min_required_bytes = 1_200_000_000  # 1.2 GB
            if avail_ram_bytes < min_required_bytes:
                logger.warning(
                    f"[RAM GUARD] RAM khả dụng ({avail_ram_bytes / (1024**2):.1f} MB) < 1200 MB. "
                    "Hủy nạp Qwen GGUF và fallback sang Rule-based Semantic Advisor."
                )
                res = self._fallback.verify(invoice_data)
                res["fallback_reason"] = "INSUFFICIENT_AVAILABLE_RAM"
                return res
        except ImportError:
            pass

        # If GGUF path is missing or invalid, fallback
        if not self.model_path or not os.path.exists(self.model_path):
            res = self._fallback.verify(invoice_data)
            res["fallback_reason"] = "GGUF_FILE_NOT_FOUND"
            return res

        # Run safely under fallback guarantee
        # If llama-cpp-python is installed and weights exist, it can run here.
        # Otherwise fallback.
        try:
            from llama_cpp import Llama
            llm = Llama(
                model_path=self.model_path,
                n_threads=2,
                n_ctx=2048,
                n_gpu_layers=0,
                verbose=False
            )
            # Query Qwen for advisory analysis
            prompt = (
                f"<|im_start|>system\n"
                f"Bạn là chuyên gia tư vấn kiểm toán thuế Việt Nam. Phân tích danh sách hàng hóa và đối chiếu với tên bên bán. "
                f"Chỉ đưa ra khuyến nghị kiểm toán tham khảo, không tự ý kết luận quyền khấu trừ thuế.<|im_end|>\n"
                f"<|im_start|>user\n"
                f"Bên bán: {invoice_data.get('vendor_name')}\n"
                f"Hàng hóa: {invoice_data.get('line_items')}\n"
                f"Tổng tiền: {invoice_data.get('total_amount')}\n"
                f"Hãy đưa ra lưu ý kiểm toán nếu có.<|im_end|>\n"
                f"<|im_start|>assistant\n"
            )
            out = llm(prompt, max_tokens=256, temperature=0.1)
            text_out = out["choices"][0]["text"].strip()
            del llm
            import gc
            gc.collect()

            base_res = self._fallback.verify(invoice_data)
            base_res["engine"] = "qwen_gguf"
            base_res["qwen_analysis"] = text_out
            return base_res
        except Exception as e:
            logger.warning(f"[Qwen Verifier] Lỗi suy luận GGUF: {e}. Fallback sang Rule-based.")
            res = self._fallback.verify(invoice_data)
            res["fallback_reason"] = f"GGUF_EXECUTION_ERROR: {str(e)}"
            return res


def get_semantic_verifier(model_path: Optional[str] = None) -> BaseSemanticVerifier:
    """
    Factory function returning the active semantic verifier.
    Defaults to RuleBasedSemanticVerifier for RAM protection on Intel Core i3.
    """
    enable_flag = os.environ.get("ENABLE_LOCAL_LLM", "0").lower() in ("1", "true", "yes")
    if enable_flag and model_path and os.path.exists(model_path):
        return QwenGGUFSemanticVerifier(model_path=model_path)
    return RuleBasedSemanticVerifier()
