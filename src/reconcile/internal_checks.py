# -*- coding: utf-8 -*-
"""
Layer 1: Internal Invoice Rule Checks (Deterministic & Temporal Rule Pack 2026)
Strict Zero Trust financial rules using Decimal:
- Math check: Net + VAT = Total (configurable tolerance, default 1 VND)
- Tax ID: 10 or 13 numeric digits
- VAT treatment policy: Strictly separates KCT (Khoản 13 Điều 5 Luật 48/2024/QH15 / Khoản 13 Điều 4 TT 219)
  from 0% export (Điều 9) and MISSING_DATA
- Non-cash payment threshold: Delegates to src.rules.rule_pack (20M pre-2025-07-01,
  5M incl. VAT + same-day aggregation post-2025-07-01 under Luật 48/2024, NĐ 181/2025 & NĐ 144/2026)
"""
import re
from decimal import Decimal, InvalidOperation
from typing import Dict, Any, List, Optional

from src.rules.rule_pack import (
    evaluate_vat_input_non_cash,
    evaluate_vat_treatment,
    evaluate_workspace_same_day_non_cash,
)

EDUCATION_KEYWORDS = [
    "giáo dục", "đào tạo", "học phí", "đại học", "cao đẳng", "trường",
    "học viện", "viện", "fpt", "education", "training", "university",
    "academy", "school", "khóa học", "chứng chỉ", "tiểu học", "trung học"
]

# Historical pre-2025-07-01 constant retained for backwards-compatible imports (deprecated; use RulePack)
NON_CASH_THRESHOLD_VND = Decimal("20000000")
NON_CASH_THRESHOLD_2026_VND = Decimal("5000000")

def to_decimal_vnd(val: Any) -> Decimal:
    """
    Safely converts financial values to Decimal without using floating-point math.
    Strips currency symbols and dots/commas safely.
    """
    if val is None:
        return Decimal("0")
    if isinstance(val, Decimal):
        return val
    if isinstance(val, int):
        return Decimal(val)
    if isinstance(val, float):
        # Convert via integer/string representation to avoid float precision artifacts
        return Decimal(str(int(round(val))))
    
    clean = str(val).strip().replace("đ", "").replace("₫", "").replace("VND", "").replace("vnd", "").strip()
    if not clean or clean.lower() in ("nan", "none", "null"):
        return Decimal("0")
    
    # Handle Vietnamese format like '1.500.000' or Western format '1,500,000'
    if "." in clean and "," in clean:
        # e.g., '1.500.000,00' or '1,500,000.00'
        if clean.rfind(",") > clean.rfind("."):
            clean = clean.replace(".", "").replace(",", ".")
        else:
            clean = clean.replace(",", "")
    elif "." in clean:
        parts = clean.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            clean = clean.replace(".", "")
    elif "," in clean:
        parts = clean.split(",")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            clean = clean.replace(",", "")
            
    clean = re.sub(r"[^\d.-]", "", clean)
    try:
        dec = Decimal(clean)
        return dec.quantize(Decimal("1"))
    except (InvalidOperation, ValueError):
        return Decimal("0")

class InternalChecks:
    @classmethod
    def run_all_checks(
        cls,
        invoice_data: Dict[str, Any],
        math_tolerance: Decimal = Decimal("1"),
        workspace_id: Optional[str] = None,
        document_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Executes Layer 1 internal invoice compliance checks.
        Returns a list of structured rule results with Vietnamese explanations.
        """
        results: List[Dict[str, Any]] = []

        # 1. Tax Code Format (MST: 10 or 13 digits)
        results.append(cls.check_tax_id(invoice_data.get("vendor_tax_id") or invoice_data.get("seller_mst")))

        # 2. Mathematical Consistency (Net + VAT = Total)
        net = to_decimal_vnd(invoice_data.get("net_amount") or invoice_data.get("total_amount_before_tax"))
        vat = to_decimal_vnd(invoice_data.get("vat_amount"))
        total = to_decimal_vnd(invoice_data.get("total_amount"))
        results.append(cls.check_math(net, vat, total, math_tolerance))

        # 3. VAT Treatment Policy (KCT vs 0% vs MISSING_DATA)
        vendor_name = str(invoice_data.get("vendor_name") or invoice_data.get("seller_name") or "")
        items_desc = " ".join([str(it.get("description", "")) for it in invoice_data.get("line_items", [])])
        vat_rate = str(invoice_data.get("vat_rate") or "")
        invoice_date = invoice_data.get("invoice_date") or invoice_data.get("date")
        vat_treatment = invoice_data.get("vat_treatment")
        results.append(
            cls.check_vat_education_policy(
                vat, vat_rate, vendor_name, items_desc, invoice_date=invoice_date, vat_treatment=vat_treatment
            )
        )

        # 4. Non-cash payment threshold via Regulation-Aware Rule Pack 2026
        results.append(
            cls.check_non_cash_threshold(
                total,
                invoice_date=invoice_date,
                workspace_id=workspace_id,
                document_id=document_id,
                candidate_facts=invoice_data,
            )
        )

        return results

    @staticmethod
    def check_tax_id(tax_id_raw: Any) -> Dict[str, Any]:
        """Validates seller Tax ID length (10 digits for enterprise or 13 digits for branch)."""
        raw_str = str(tax_id_raw or "").strip()
        cleaned = raw_str.replace("-", "").replace(" ", "")
        
        is_numeric = cleaned.isdigit()
        valid_length = len(cleaned) in (10, 13)
        
        if is_numeric and valid_length:
            branch_info = "Chi nhánh 13 số" if len(cleaned) == 13 else "Doanh nghiệp 10 số"
            return {
                "rule_id": "RULE_MST_001",
                "rule_name": "Kiem_Tra_Dinh_Dang_MST",
                "category": "Deterministic",
                "status": "PASS",
                "severity": "info",
                "message": f"Mã số thuế bên bán hợp lệ ({raw_str} - {branch_info}).",
                "details": {"tax_id": raw_str, "cleaned": cleaned, "length": len(cleaned)}
            }
        else:
            return {
                "rule_id": "RULE_MST_001",
                "rule_name": "Kiem_Tra_Dinh_Dang_MST",
                "category": "Deterministic",
                "status": "FAIL",
                "severity": "error",
                "message": f"Mã số thuế '{raw_str}' sai định dạng (phải gồm 10 hoặc 13 chữ số hợp lệ).",
                "details": {"tax_id": raw_str, "cleaned": cleaned, "length": len(cleaned)}
            }

    @staticmethod
    def check_math(net: Decimal, vat: Decimal, total: Decimal, tolerance: Decimal = Decimal("1")) -> Dict[str, Any]:
        """Checks if Net + VAT = Total within configurable tolerance."""
        calculated = net + vat
        diff = abs(calculated - total)
        
        if diff <= tolerance:
            return {
                "rule_id": "RULE_MATH_001",
                "rule_name": "Kiem_Tra_Toan_Hoc_Hoa_Don",
                "category": "Deterministic",
                "status": "PASS",
                "severity": "info",
                "message": f"Toán học chính xác: Tiền hàng ({net:,.0f}đ) + VAT ({vat:,.0f}đ) = Tổng thanh toán ({total:,.0f}đ). Lệch {diff}đ (nằm trong dung sai {tolerance}đ).",
                "details": {"net": int(net), "vat": int(vat), "total": int(total), "diff": int(diff), "tolerance": int(tolerance)}
            }
        else:
            return {
                "rule_id": "RULE_MATH_001",
                "rule_name": "Kiem_Tra_Toan_Hoc_Hoa_Don",
                "category": "Deterministic",
                "status": "FAIL",
                "severity": "error",
                "message": f"Sai lệch toán học: Tiền hàng ({net:,.0f}đ) + VAT ({vat:,.0f}đ) ≠ Tổng ({total:,.0f}đ). Lệch {diff:,.0f}đ vượt quá dung sai cho phép {tolerance}đ.",
                "details": {"net": int(net), "vat": int(vat), "total": int(total), "diff": int(diff), "tolerance": int(tolerance)}
            }

    @staticmethod
    def check_vat_education_policy(
        vat: Decimal,
        vat_rate: str,
        vendor_name: str,
        items_desc: str,
        invoice_date: Any = None,
        vat_treatment: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Validates VAT treatment policy, separating KCT (education/non-taxable)
        from 0% (exports) and MISSING_DATA using Regulation-Aware Rule Pack.
        """
        rp = evaluate_vat_treatment(
            vat_amount=vat,
            vat_rate=vat_rate,
            vendor_name=vendor_name,
            items_desc=items_desc,
            invoice_date=invoice_date,
            vat_treatment=vat_treatment,
        )
        db_status = rp["status"] if rp["status"] in ("PASS", "WARNING", "FAIL") else "WARNING"
        return {
            "rule_id": "RULE_VAT_001",
            "rule_name": "Kiem_Tra_Thue_Suat_GTGT",
            "category": "Deterministic" if rp["vat_treatment"] == "TAXABLE" else "Semantic",
            "status": db_status,
            "severity": rp.get("severity", "warning"),
            "message": rp["message"],
            "details": {
                "vat": int(vat),
                "vat_rate": vat_rate,
                "vat_treatment": rp.get("vat_treatment"),
                "is_education": bool(rp.get("is_education", False)),
                "clause": rp.get("legal_basis"),
                "rule_version": rp.get("version"),
                "missing_facts": rp.get("missing_facts", []),
            },
        }

    @staticmethod
    def check_non_cash_threshold(
        total: Decimal,
        invoice_date: Any = None,
        same_day_total: Optional[Decimal] = None,
        has_valid_non_cash_proof: bool = False,
        is_cash_deposit_excluded: bool = False,
        is_deferred_payment: bool = False,
        payment_due_date: Any = None,
        workspace_id: Optional[str] = None,
        document_id: Optional[str] = None,
        candidate_facts: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Validates Non-Cash Payment requirement using Regulation-Aware Rule Pack 2026:
        - < 2025-07-01: >= 20,000,000 VND (TT 219/2013/TT-BTC)
        - >= 2025-07-01: >= 5,000,000 VND incl. VAT + same-day aggregation (Luật 48/2024, NĐ 181/2025, NĐ 144/2026)
        - Missing/invalid date: NEEDS_REVIEW (mapped to WARNING for validations table compatibility)
        """
        if workspace_id and document_id:
            rp = evaluate_workspace_same_day_non_cash(
                workspace_id=workspace_id,
                document_id=document_id,
                has_valid_non_cash_proof=has_valid_non_cash_proof,
                is_cash_deposit_excluded=is_cash_deposit_excluded,
                is_deferred_payment=is_deferred_payment,
                payment_due_date=payment_due_date,
                candidate_facts=candidate_facts,
            )
        else:
            rp = evaluate_vat_input_non_cash(
                total_amount=total,
                invoice_date=invoice_date,
                same_day_total_vnd=same_day_total,
                has_valid_non_cash_proof=has_valid_non_cash_proof,
                is_cash_deposit_excluded=is_cash_deposit_excluded,
                is_deferred_payment=is_deferred_payment,
                payment_due_date=payment_due_date,
            )

        db_status = rp["status"] if rp["status"] in ("PASS", "WARNING", "FAIL") else "WARNING"
        return {
            "rule_id": "RULE_NON_CASH_PAYMENT",
            "rule_name": "Thanh_Toan_Khong_Dung_Tien_Mat_RulePack_2026",
            "category": "Deterministic",
            "status": db_status,
            "severity": rp.get("severity", "warning"),
            "message": rp["message"],
            "details": {
                "total": int(to_decimal_vnd(total)),
                "threshold": rp.get("threshold_vnd"),
                "requires_bank_proof": bool(rp.get("requires_non_cash")),
                "non_cash_verified": bool(rp.get("non_cash_verified")),
                "rule_version": rp.get("version"),
                "legal_basis": rp.get("legal_basis"),
                "trigger": rp.get("trigger"),
                "rule_status": rp.get("status"),
                "missing_facts": rp.get("missing_facts", []),
                "snapshot": rp.get("snapshot", {}),
            },
        }
