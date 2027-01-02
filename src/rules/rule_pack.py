# -*- coding: utf-8 -*-
"""
Regulation-Aware Rule Pack 2026 (ADR-030)
=========================================
Single source of truth for temporal Vietnamese tax & e-invoice regulations.

Key effective boundaries (half-open intervals [effective_from, effective_to)):
1. VAT Input Non-Cash Payment (VAT_INPUT_NON_CASH):
   - [2014-01-01, 2025-07-01): >= 20,000,000 VND (TT 219/2013/TT-BTC Điều 15, TT 26/2015, TT 173/2016)
   - [2025-07-01, 2026-06-20): >= 5,000,000 VND incl. VAT + same-day aggregation, excludes cash deposits
     into seller bank account (Điểm b Khoản 2 Điều 14 Luật 48/2024/QH15, Điều 26 NĐ 181/2025/NĐ-CP, TT 69/2025/TT-BTC)
   - [2026-06-20, None): >= 5,000,000 VND + NĐ 144/2026/NĐ-CP Điều 4 (deferred/installment due-date tracking)

2. CIT Deductible Expense Non-Cash Payment (CIT_EXPENSE_NON_CASH):
   - [2014-08-02, 2025-12-15): >= 20,000,000 VND (TT 78/2014/TT-BTC, TT 96/2015/TT-BTC)
   - [2025-12-15, None): >= 5,000,000 VND incl. VAT + same-day aggregation
     (Luật 67/2025/QH15, Điểm c Khoản 1 Điều 9 NĐ 320/2025/NĐ-CP, TT 20/2026/TT-BTC)

3. VAT Treatment Separation KCT vs 0% (VAT_TREATMENT):
   - [2014-01-01, 2025-07-01): Education KCT per Khoản 13 Điều 4 TT 219/2013; 0% export per Điều 9 TT 219/2013
   - [2025-07-01, None): Education KCT per Khoản 13 Điều 5 Luật 48/2024/QH15; 0% export per Điều 9 Luật 48/2024 & TT 69/2025

4. E-Invoice Regime (E_INVOICE_REGIME):
   - [2020-10-19, 2026-07-01): NĐ 123/2020/NĐ-CP (amended by NĐ 70/2025/NĐ-CP) & TT 78/2021/TT-BTC
   - [2026-07-01, None): Luật Quản lý thuế 108/2025/QH15, NĐ 254/2026/NĐ-CP & TT 91/2026/TT-BTC
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from src.database import table_exists


EDUCATION_KEYWORDS = (
    "giáo dục", "đào tạo", "học phí", "đại học", "cao đẳng", "trường",
    "học viện", "viện", "fpt", "education", "training", "university",
    "academy", "school", "khóa học", "chứng chỉ", "tiểu học", "trung học",
    "dạy học", "dạy nghề", "ngoại ngữ", "tin học",
)

EXPORT_KEYWORDS = (
    "xuất khẩu", "export", "khu chế xuất", "khu phi thuế quan", "epz",
    "tờ khai hải quan", "customs", "fob", "cif", "vận tải quốc tế",
)

CASH_DEPOSIT_PATTERNS = (
    "nộp tiền mặt",
    "nop tien mat",
    "nộp tm vào tk",
    "nop tm vao tk",
    "cash deposit",
    "gui tien mat vao tk",
    "gửi tiền mặt vào tài khoản",
    "nộp tiền trực tiếp vào tài khoản",
    "nop tien truc tiep vao tai khoan",
    "nộp trực tiếp vào tk",
)

EXCLUDED_DOC_TYPES = frozenset({
    "docx_knowledge", "pdf_knowledge", "bank_statement", "internal_doc",
})

EXCLUDED_INVOICE_TYPES = frozenset({
    "TAI_LIEU_NOI_BO", "BAO_CAO_TAI_CHINH", "HOP_DONG_BAO_GIA", "BANG_KE_EXCEL",
})


def parse_business_date(raw_date: Any) -> Optional[date]:
    """
    Strictly parses Vietnamese/ISO invoice or payment dates into a `date`.
    NEVER substitutes today's date when missing or invalid.
    """
    if raw_date is None:
        return None
    if isinstance(raw_date, datetime):
        return raw_date.date()
    if isinstance(raw_date, date):
        return raw_date

    s = str(raw_date).strip()
    if not s or s.lower() in ("none", "null", "nan", "---", "n/a", "chưa có"):
        return None

    # Handle ISO timestamp prefixes cleanly (e.g. 2025-07-01T14:30:00)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?", s):
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
        except ValueError:
            return None

    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass

    # Vietnamese text date: "Ngày 01 tháng 07 năm 2025"
    m = re.fullmatch(
        r"(?:ngày\s*)?(\d{1,2})[\s/\-]+(?:tháng\s*)?(\d{1,2})[\s/\-]+(?:năm\s*)?(\d{4})",
        s,
        re.IGNORECASE,
    )
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def normalize_seller_mst(raw_mst: Any) -> str:
    """Normalizes seller tax ID while keeping leading zeros and branch digits (10 or 13 digits)."""
    if raw_mst is None:
        return ""
    s = str(raw_mst).strip()
    cleaned = re.sub(r"[\s\-\.]", "", s)
    return cleaned if re.fullmatch(r"(?:[0-9]{10}|[0-9]{13})", cleaned) else ""


def normalize_buyer_identity(buyer_name: Any = "", buyer_tax_id: Any = "") -> str:
    """Produces a deterministic buyer key (MST preferred, else normalized uppercase name)."""
    mst = normalize_seller_mst(buyer_tax_id)
    if mst:
        return f"mst:{mst}"
    name = re.sub(r"\s+", " ", str(buyer_name or "").strip().lower())
    return f"name:{name}" if name else ""


def safe_vnd_decimal(val: Any) -> Decimal:
    """Safely casts Vietnamese/Western numeric inputs to integer VND Decimal."""
    if val is None:
        return Decimal("0")
    if isinstance(val, Decimal):
        return val.quantize(Decimal("1")) if val.is_finite() else Decimal("0")
    if isinstance(val, int):
        return Decimal(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return Decimal("0")
        return Decimal(str(int(round(val))))

    clean = str(val).strip()
    for token in ("đ", "₫", "VND", "vnd", "VNĐ"):
        clean = clean.replace(token, "")
    clean = clean.strip()
    if not clean or clean.lower() in ("nan", "none", "null", "inf", "-inf"):
        return Decimal("0")

    if "." in clean and "," in clean:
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
        elif len(parts) == 2 and len(parts[1]) != 3:
            clean = clean.replace(",", ".")

    clean = re.sub(r"[^\d.\-]", "", clean)
    if not clean or clean in ("-", "."):
        return Decimal("0")
    try:
        return Decimal(clean).quantize(Decimal("1"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def is_cash_deposit_to_seller_account(description: Any = "", payment_method: Any = "") -> bool:
    """
    Returns True when transaction text indicates the buyer deposited cash directly into
    the seller's bank account — explicitly excluded from non-cash proof under Điều 26 NĐ 181/2025.
    """
    combined = f"{description or ''} {payment_method or ''}".lower()
    return any(pat in combined for pat in CASH_DEPOSIT_PATTERNS)


@dataclass(frozen=True)
class RuleVersion:
    rule_id: str
    version: str
    scope: str
    date_basis: str
    effective_from: date
    effective_to: Optional[date]  # Half-open: [effective_from, effective_to)
    legal_basis: str
    threshold_vnd: Optional[int] = None
    required_evidence: Tuple[str, ...] = field(default_factory=tuple)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def matches(self, target_date: date) -> bool:
        if target_date < self.effective_from:
            return False
        if self.effective_to is not None and target_date >= self.effective_to:
            return False
        return True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "version": self.version,
            "scope": self.scope,
            "date_basis": self.date_basis,
            "effective_from": self.effective_from.isoformat(),
            "effective_to": self.effective_to.isoformat() if self.effective_to else None,
            "legal_basis": self.legal_basis,
            "threshold_vnd": self.threshold_vnd,
            "required_evidence": list(self.required_evidence),
            "metadata": dict(self.metadata),
        }


RULE_REGISTRY: Dict[str, Tuple[RuleVersion, ...]] = {
    "VAT_INPUT_NON_CASH": (
        RuleVersion(
            rule_id="VAT_INPUT_NON_CASH",
            version="v2013_tt219",
            scope="GTGT",
            date_basis="invoice_date",
            effective_from=date(2014, 1, 1),
            effective_to=date(2025, 7, 1),
            legal_basis="Điều 15 Thông tư 219/2013/TT-BTC (sửa đổi bởi TT 26/2015/TT-BTC, TT 173/2016/TT-BTC)",
            threshold_vnd=20_000_000,
            required_evidence=("bank_transfer_voucher",),
            metadata={"same_day_aggregation": True, "deferred_tracking": False},
        ),
        RuleVersion(
            rule_id="VAT_INPUT_NON_CASH",
            version="v2025_nd181",
            scope="GTGT",
            date_basis="invoice_date",
            effective_from=date(2025, 7, 1),
            effective_to=date(2026, 6, 20),
            legal_basis="Điểm b Khoản 2 Điều 14 Luật Thuế GTGT 48/2024/QH15, Điều 26 Nghị định 181/2025/NĐ-CP & Thông tư 69/2025/TT-BTC",
            threshold_vnd=5_000_000,
            required_evidence=("non_cash_payment_voucher",),
            metadata={"same_day_aggregation": True, "exclude_cash_deposit": True, "deferred_tracking": False},
        ),
        RuleVersion(
            rule_id="VAT_INPUT_NON_CASH",
            version="v2026_nd144",
            scope="GTGT",
            date_basis="invoice_date",
            effective_from=date(2026, 6, 20),
            effective_to=None,
            legal_basis="Điểm b Khoản 2 Điều 14 Luật Thuế GTGT 48/2024/QH15, Điều 26 Nghị định 181/2025/NĐ-CP (sửa đổi bởi Điều 4 Nghị định 144/2026/NĐ-CP) & Thông tư 69/2025/TT-BTC",
            threshold_vnd=5_000_000,
            required_evidence=("non_cash_payment_voucher",),
            metadata={"same_day_aggregation": True, "exclude_cash_deposit": True, "deferred_tracking": True},
        ),
    ),
    "CIT_EXPENSE_NON_CASH": (
        RuleVersion(
            rule_id="CIT_EXPENSE_NON_CASH",
            version="v2014_tt78",
            scope="TNDN",
            date_basis="expense_or_invoice_date",
            effective_from=date(2014, 8, 2),
            effective_to=date(2025, 12, 15),
            legal_basis="Thông tư 78/2014/TT-BTC & Thông tư 96/2015/TT-BTC",
            threshold_vnd=20_000_000,
            required_evidence=("non_cash_payment_voucher",),
            metadata={"same_day_aggregation": False},
        ),
        RuleVersion(
            rule_id="CIT_EXPENSE_NON_CASH",
            version="v2025_nd320",
            scope="TNDN",
            date_basis="expense_or_invoice_date",
            effective_from=date(2025, 12, 15),
            effective_to=None,
            legal_basis="Luật Thuế TNDN 67/2025/QH15, Điểm c Khoản 1 Điều 9 Nghị định 320/2025/NĐ-CP (hiệu lực 15/12/2025) & Thông tư 20/2026/TT-BTC",
            threshold_vnd=5_000_000,
            required_evidence=("non_cash_payment_voucher",),
            metadata={"same_day_aggregation": True, "exclude_cash_deposit": True},
        ),
    ),
    "VAT_TREATMENT": (
        RuleVersion(
            rule_id="VAT_TREATMENT",
            version="v2013_tt219",
            scope="GTGT",
            date_basis="invoice_date",
            effective_from=date(2014, 1, 1),
            effective_to=date(2025, 7, 1),
            legal_basis="Khoản 13 Điều 4 & Điều 9 Thông tư 219/2013/TT-BTC",
            threshold_vnd=None,
            required_evidence=("kct_education_or_export_docs",),
            metadata={
                "education_kct_clause": "Khoản 13 Điều 4 Thông tư 219/2013/TT-BTC",
                "zero_rate_clause": "Điều 9 Thông tư 219/2013/TT-BTC",
            },
        ),
        RuleVersion(
            rule_id="VAT_TREATMENT",
            version="v2025_luat48",
            scope="GTGT",
            date_basis="invoice_date",
            effective_from=date(2025, 7, 1),
            effective_to=None,
            legal_basis="Khoản 13 Điều 5 & Điều 9 Luật Thuế GTGT 48/2024/QH15, Thông tư 69/2025/TT-BTC",
            threshold_vnd=None,
            required_evidence=("kct_education_or_export_docs",),
            metadata={
                "education_kct_clause": "Khoản 13 Điều 5 Luật Thuế GTGT 48/2024/QH15",
                "zero_rate_clause": "Điều 9 Luật Thuế GTGT 48/2024/QH15 & Thông tư 69/2025/TT-BTC",
            },
        ),
    ),
    "E_INVOICE_REGIME": (
        RuleVersion(
            rule_id="E_INVOICE_REGIME",
            version="v2020_nd123",
            scope="HDDT",
            date_basis="invoice_date",
            effective_from=date(2020, 10, 19),
            effective_to=date(2026, 7, 1),
            legal_basis="Nghị định 123/2020/NĐ-CP (sửa đổi bởi NĐ 70/2025/NĐ-CP) & Thông tư 78/2021/TT-BTC",
            threshold_vnd=None,
            required_evidence=("xml_schema_tt78",),
        ),
        RuleVersion(
            rule_id="E_INVOICE_REGIME",
            version="v2026_nd254",
            scope="HDDT",
            date_basis="invoice_date",
            effective_from=date(2026, 7, 1),
            effective_to=None,
            legal_basis="Luật Quản lý thuế 108/2025/QH15, Nghị định 254/2026/NĐ-CP & Thông tư 91/2026/TT-BTC (hiệu lực 01/07/2026)",
            threshold_vnd=None,
            required_evidence=("xml_schema_nd254",),
        ),
    ),
}


def _validate_registry_no_overlaps() -> None:
    """Ensures no two rule versions in the same rule_id overlap in effective date intervals."""
    for rule_id, versions in RULE_REGISTRY.items():
        ordered = sorted(versions, key=lambda v: v.effective_from)
        for idx in range(len(ordered) - 1):
            curr = ordered[idx]
            nxt = ordered[idx + 1]
            if curr.effective_to is None:
                raise ValueError(f"Rule {rule_id} version {curr.version} has open effective_to before {nxt.version}")
            if curr.effective_to > nxt.effective_from:
                raise ValueError(
                    f"Overlapping intervals in {rule_id}: {curr.version} ends {curr.effective_to}, "
                    f"{nxt.version} starts {nxt.effective_from}"
                )


_validate_registry_no_overlaps()


def resolve_rule(rule_id: str, relevant_date: Any, facts: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """
    Resolves the applicable rule version for `rule_id` on `relevant_date`.
    Returns None if `rule_id` is unknown or `relevant_date` is missing/invalid.
    """
    versions = RULE_REGISTRY.get(rule_id)
    if not versions:
        return None
    d = parse_business_date(relevant_date)
    if d is None:
        return None
    for v in versions:
        if v.matches(d):
            res = v.to_dict()
            res["resolved_date"] = d.isoformat()
            return res
    return None


def _evaluate_non_cash_common(
    *,
    rule_id: str,
    total_amount: Any,
    relevant_date: Any,
    date_basis_label: str,
    same_day_total_vnd: Optional[Any] = None,
    group_document_ids: Optional[List[str]] = None,
    has_valid_non_cash_proof: bool = False,
    is_cash_deposit_excluded: bool = False,
    is_deferred_payment: bool = False,
    payment_due_date: Any = None,
    evaluation_date: Any = None,
    evidence_ids: Optional[List[str]] = None,
    missing_identity_facts: Optional[List[str]] = None,
) -> Dict[str, Any]:
    total_dec = safe_vnd_decimal(total_amount)
    group_dec = safe_vnd_decimal(same_day_total_vnd) if same_day_total_vnd is not None else total_dec
    effective_total = max(total_dec, group_dec)
    doc_ids = list(group_document_ids or [])
    ev_ids = list(evidence_ids or [])
    parsed_date = parse_business_date(relevant_date)

    if parsed_date is None:
        return {
            "rule_id": rule_id,
            "version": None,
            "legal_basis": (
                "Cần xác định ngày chứng từ để chọn đúng phiên bản pháp lý "
                "(TT 219/2013 trước 01/07/2025 vs Luật 48/2024 & NĐ 181/2025 từ 01/07/2025; "
                "NĐ 320/2025 hiệu lực 15/12/2025 cho TNDN)."
            ),
            "date_basis": date_basis_label,
            "effective_from": None,
            "effective_to": None,
            "threshold_vnd": None,
            "trigger": "MISSING_DATE",
            "status": "NEEDS_REVIEW",
            "severity": "warning",
            "requires_non_cash": True,
            "non_cash_verified": False,
            "evidence_ids": ev_ids,
            "missing_facts": ["invoice_date"] + list(missing_identity_facts or []),
            "message": "Thiếu hoặc sai định dạng ngày hóa đơn/nghiệp vụ: Chuyển rà soát thủ công, không tự suy đoán bằng ngày hệ thống.",
            "snapshot": {
                "single_amount_vnd": int(total_dec),
                "group_total_vnd": int(effective_total),
                "document_ids": doc_ids,
            },
        }

    resolved = resolve_rule(rule_id, parsed_date)
    if resolved is None:
        return {
            "rule_id": rule_id,
            "version": None,
            "legal_basis": f"Ngày chứng từ {parsed_date.isoformat()} nằm ngoài dải quy tắc hiện hữu.",
            "date_basis": date_basis_label,
            "effective_from": None,
            "effective_to": None,
            "threshold_vnd": None,
            "trigger": "OUT_OF_EFFECTIVE_RANGE",
            "status": "NEEDS_REVIEW",
            "severity": "warning",
            "requires_non_cash": False,
            "non_cash_verified": False,
            "evidence_ids": ev_ids,
            "missing_facts": [date_basis_label],
            "message": f"Ngày chứng từ {parsed_date.strftime('%d/%m/%Y')} nằm trước phạm vi hiệu lực bộ quy tắc; cần kế toán rà soát.",
            "snapshot": {
                "single_amount_vnd": int(total_dec),
                "group_total_vnd": int(effective_total),
                "document_ids": doc_ids,
            },
        }

    threshold = int(resolved["threshold_vnd"] or 0)
    threshold_dec = Decimal(threshold)
    threshold_million = threshold // 1_000_000

    single_hits = total_dec >= threshold_dec
    aggregate_hits = (not single_hits) and (effective_total >= threshold_dec)
    requires_non_cash = single_hits or aggregate_hits
    trigger = "SINGLE_INVOICE" if single_hits else ("SAME_DAY_AGGREGATE" if aggregate_hits else "BELOW_THRESHOLD")

    missing_facts = list(missing_identity_facts or [])
    if not requires_non_cash:
        if missing_facts:
            return {
                "rule_id": rule_id,
                "version": resolved["version"],
                "legal_basis": resolved["legal_basis"],
                "date_basis": date_basis_label,
                "effective_from": resolved["effective_from"],
                "effective_to": resolved["effective_to"],
                "threshold_vnd": threshold,
                "trigger": "INCOMPLETE_GROUPING_FACTS",
                "status": "NEEDS_REVIEW",
                "severity": "warning",
                "requires_non_cash": False,
                "non_cash_verified": False,
                "evidence_ids": ev_ids,
                "missing_facts": missing_facts,
                "message": (
                    f"Hóa đơn ({int(total_dec):,}đ < {threshold_million} triệu VNĐ) nhưng thiếu {', '.join(missing_facts)} "
                    f"để kiểm tra cộng dồn cùng ngày cùng người bán theo {resolved['legal_basis']}."
                ).replace(",", "."),
                "snapshot": {
                    "single_amount_vnd": int(total_dec),
                    "group_total_vnd": int(effective_total),
                    "document_ids": doc_ids,
                },
            }

        return {
            "rule_id": rule_id,
            "version": resolved["version"],
            "legal_basis": resolved["legal_basis"],
            "date_basis": date_basis_label,
            "effective_from": resolved["effective_from"],
            "effective_to": resolved["effective_to"],
            "threshold_vnd": threshold,
            "trigger": trigger,
            "status": "PASS",
            "severity": "info",
            "requires_non_cash": False,
            "non_cash_verified": False,
            "evidence_ids": ev_ids,
            "missing_facts": [],
            "message": (
                f"Giá trị {int(total_dec):,} VNĐ dưới ngưỡng {threshold_million} triệu VNĐ "
                f"theo {resolved['legal_basis']}."
            ).replace(",", "."),
            "snapshot": {
                "single_amount_vnd": int(total_dec),
                "group_total_vnd": int(effective_total),
                "document_ids": doc_ids,
            },
        }

    # Requires non-cash proof
    if is_cash_deposit_excluded:
        return {
            "rule_id": rule_id,
            "version": resolved["version"],
            "legal_basis": resolved["legal_basis"],
            "date_basis": date_basis_label,
            "effective_from": resolved["effective_from"],
            "effective_to": resolved["effective_to"],
            "threshold_vnd": threshold,
            "trigger": "EXCLUDED_CASH_DEPOSIT",
            "status": "WARNING",
            "severity": "warning",
            "requires_non_cash": True,
            "non_cash_verified": False,
            "evidence_ids": ev_ids,
            "missing_facts": ["valid_non_cash_transfer"],
            "message": (
                f"Chứng từ nộp tiền mặt trực tiếp vào tài khoản bên bán KHÔNG được công nhận là thanh toán không dùng tiền mặt "
                f"đối với giao dịch đạt ngưỡng {threshold_million} triệu VNĐ theo {resolved['legal_basis']}."
            ),
            "snapshot": {
                "single_amount_vnd": int(total_dec),
                "group_total_vnd": int(effective_total),
                "document_ids": doc_ids,
            },
        }

    if has_valid_non_cash_proof:
        scope_desc = (
            f"nhóm cộng dồn trong ngày ({int(effective_total):,} VNĐ)".replace(",", ".")
            if aggregate_hits
            else f"hóa đơn ({int(total_dec):,} VNĐ)".replace(",", ".")
        )
        return {
            "rule_id": rule_id,
            "version": resolved["version"],
            "legal_basis": resolved["legal_basis"],
            "date_basis": date_basis_label,
            "effective_from": resolved["effective_from"],
            "effective_to": resolved["effective_to"],
            "threshold_vnd": threshold,
            "trigger": trigger,
            "status": "PASS",
            "severity": "info",
            "requires_non_cash": True,
            "non_cash_verified": True,
            "evidence_ids": ev_ids,
            "missing_facts": [],
            "message": (
                f"Đã xác minh chứng từ thanh toán không dùng tiền mặt hợp lệ cho {scope_desc} "
                f"theo {resolved['legal_basis']}."
            ),
            "snapshot": {
                "single_amount_vnd": int(total_dec),
                "group_total_vnd": int(effective_total),
                "document_ids": doc_ids,
            },
        }

    if is_deferred_payment:
        due = parse_business_date(payment_due_date)
        eval_d = parse_business_date(evaluation_date) or date.today()
        if due is None:
            return {
                "rule_id": rule_id,
                "version": resolved["version"],
                "legal_basis": resolved["legal_basis"],
                "date_basis": date_basis_label,
                "effective_from": resolved["effective_from"],
                "effective_to": resolved["effective_to"],
                "threshold_vnd": threshold,
                "trigger": "DEFERRED_MISSING_DUE_DATE",
                "status": "NEEDS_REVIEW",
                "severity": "warning",
                "requires_non_cash": True,
                "non_cash_verified": False,
                "evidence_ids": ev_ids,
                "missing_facts": ["payment_due_date"],
                "message": (
                    f"Giao dịch mua trả chậm/trả góp từ {threshold_million} triệu VNĐ chưa ghi rõ hạn thanh toán theo hợp đồng; "
                    f"cần theo dõi bổ sung chứng từ không dùng tiền mặt theo {resolved['legal_basis']}."
                ),
                "snapshot": {
                    "single_amount_vnd": int(total_dec),
                    "group_total_vnd": int(effective_total),
                    "document_ids": doc_ids,
                },
            }
        if eval_d < due:
            return {
                "rule_id": rule_id,
                "version": resolved["version"],
                "legal_basis": resolved["legal_basis"],
                "date_basis": date_basis_label,
                "effective_from": resolved["effective_from"],
                "effective_to": resolved["effective_to"],
                "threshold_vnd": threshold,
                "trigger": "DEFERRED_PENDING_DUE_DATE",
                "status": "NEEDS_REVIEW",
                "severity": "warning",
                "requires_non_cash": True,
                "non_cash_verified": False,
                "evidence_ids": ev_ids,
                "missing_facts": ["non_cash_payment_voucher_at_due_date"],
                "message": (
                    f"Mua trả chậm/trả góp đến hạn {due.strftime('%d/%m/%Y')} (từ {threshold_million} triệu VNĐ): "
                    f"Được tạm kê khai theo hợp đồng, cần bổ sung chứng từ không dùng tiền mặt đúng hạn theo {resolved['legal_basis']}."
                ),
                "snapshot": {
                    "single_amount_vnd": int(total_dec),
                    "group_total_vnd": int(effective_total),
                    "document_ids": doc_ids,
                    "payment_due_date": due.isoformat(),
                },
            }
        return {
            "rule_id": rule_id,
            "version": resolved["version"],
            "legal_basis": resolved["legal_basis"],
            "date_basis": date_basis_label,
            "effective_from": resolved["effective_from"],
            "effective_to": resolved["effective_to"],
            "threshold_vnd": threshold,
            "trigger": "DEFERRED_OVERDUE_ADJUSTMENT",
            "status": "WARNING",
            "severity": "warning",
            "requires_non_cash": True,
            "non_cash_verified": False,
            "evidence_ids": ev_ids,
            "missing_facts": ["non_cash_payment_voucher"],
            "message": (
                f"Đã quá hạn thanh toán ({due.strftime('%d/%m/%Y')}) đối với giao dịch trả chậm từ {threshold_million} triệu VNĐ "
                f"nhưng chưa có chứng từ không dùng tiền mặt: Phải kê khai điều chỉnh giảm khấu trừ theo {resolved['legal_basis']}."
            ),
            "snapshot": {
                "single_amount_vnd": int(total_dec),
                "group_total_vnd": int(effective_total),
                "document_ids": doc_ids,
                "payment_due_date": due.isoformat(),
            },
        }

    # Missing non-cash proof
    if aggregate_hits:
        msg = (
            f"Mua nhiều lần cùng ngày từ cùng người bán đạt tổng {int(effective_total):,} VNĐ "
            f"(>= {threshold_million} triệu VNĐ; hóa đơn đơn lẻ {int(total_dec):,} VNĐ): "
            f"Bắt buộc có chứng từ thanh toán không dùng tiền mặt theo {resolved['legal_basis']}."
        ).replace(",", ".")
    else:
        msg = (
            f"Hóa đơn từ {threshold_million}.000.000 VNĐ trở lên ({int(total_dec):,}đ): "
            f"Bắt buộc phải có chứng từ thanh toán không dùng tiền mặt (UNC/chuyển khoản) theo {resolved['legal_basis']}."
        ).replace(",", ".")

    return {
        "rule_id": rule_id,
        "version": resolved["version"],
        "legal_basis": resolved["legal_basis"],
        "date_basis": date_basis_label,
        "effective_from": resolved["effective_from"],
        "effective_to": resolved["effective_to"],
        "threshold_vnd": threshold,
        "trigger": trigger,
        "status": "WARNING",
        "severity": "warning",
        "requires_non_cash": True,
        "non_cash_verified": False,
        "evidence_ids": ev_ids,
        "missing_facts": ["non_cash_payment_voucher"],
        "message": msg,
        "snapshot": {
            "single_amount_vnd": int(total_dec),
            "group_total_vnd": int(effective_total),
            "document_ids": doc_ids,
        },
    }


def evaluate_vat_input_non_cash(
    total_amount: Any,
    invoice_date: Any,
    *,
    same_day_total_vnd: Optional[Any] = None,
    group_document_ids: Optional[List[str]] = None,
    has_valid_non_cash_proof: bool = False,
    is_cash_deposit_excluded: bool = False,
    is_deferred_payment: bool = False,
    payment_due_date: Any = None,
    evaluation_date: Any = None,
    evidence_ids: Optional[List[str]] = None,
    missing_identity_facts: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Evaluates VAT input non-cash requirement according to `invoice_date`."""
    return _evaluate_non_cash_common(
        rule_id="VAT_INPUT_NON_CASH",
        total_amount=total_amount,
        relevant_date=invoice_date,
        date_basis_label="invoice_date",
        same_day_total_vnd=same_day_total_vnd,
        group_document_ids=group_document_ids,
        has_valid_non_cash_proof=has_valid_non_cash_proof,
        is_cash_deposit_excluded=is_cash_deposit_excluded,
        is_deferred_payment=is_deferred_payment,
        payment_due_date=payment_due_date,
        evaluation_date=evaluation_date,
        evidence_ids=evidence_ids,
        missing_identity_facts=missing_identity_facts,
    )


def evaluate_cit_expense_non_cash(
    total_amount: Any,
    expense_date: Any,
    *,
    same_day_total_vnd: Optional[Any] = None,
    group_document_ids: Optional[List[str]] = None,
    has_valid_non_cash_proof: bool = False,
    is_cash_deposit_excluded: bool = False,
    evidence_ids: Optional[List[str]] = None,
    missing_identity_facts: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Evaluates CIT (TNDN) deductible expense non-cash requirement (NĐ 320/2025 from 15/12/2025 & TT 20/2026)."""
    return _evaluate_non_cash_common(
        rule_id="CIT_EXPENSE_NON_CASH",
        total_amount=total_amount,
        relevant_date=expense_date,
        date_basis_label="expense_or_invoice_date",
        same_day_total_vnd=same_day_total_vnd,
        group_document_ids=group_document_ids,
        has_valid_non_cash_proof=has_valid_non_cash_proof,
        is_cash_deposit_excluded=is_cash_deposit_excluded,
        evidence_ids=evidence_ids,
        missing_identity_facts=missing_identity_facts,
    )


def evaluate_vat_treatment(
    vat_amount: Any,
    vat_rate: Any,
    vendor_name: Any = "",
    items_desc: Any = "",
    invoice_date: Any = None,
    vat_treatment: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Strictly distinguishes TAXABLE vs KCT (Không chịu thuế - Điều 5 Luật 48/2024)
    vs ZERO_RATE (0% xuất khẩu - Điều 9 Luật 48/2024 & TT 69/2025) vs MISSING_DATA.
    Never conflates KCT with 0%.
    """
    vat_dec = safe_vnd_decimal(vat_amount)
    rate_str = str(vat_rate or "").strip().lower()
    explicit_treat = str(vat_treatment or "").strip().upper()
    combined_text = f"{vendor_name or ''} {items_desc or ''}".lower()

    resolved = resolve_rule("VAT_TREATMENT", invoice_date)
    if resolved is None:
        resolved = RULE_REGISTRY["VAT_TREATMENT"][-1].to_dict()
        date_missing = parse_business_date(invoice_date) is None
    else:
        date_missing = False

    meta = resolved.get("metadata") or {}
    edu_clause = meta.get("education_kct_clause", "Khoản 13 Điều 5 Luật Thuế GTGT 48/2024/QH15")
    zero_clause = meta.get("zero_rate_clause", "Điều 9 Luật Thuế GTGT 48/2024/QH15 & Thông tư 69/2025/TT-BTC")

    is_explicit_kct = (
        explicit_treat == "KCT"
        or "kct" in rate_str
        or "không chịu" in rate_str
        or "khong chiu" in rate_str
        or "không kê khai" in rate_str
        or rate_str in ("-", "/")
    )
    is_explicit_zero = (
        explicit_treat in ("ZERO_RATE", "0%")
        or rate_str in ("0%", "0", "0.0", "0.0%")
    )
    is_education = any(kw in combined_text for kw in EDUCATION_KEYWORDS)
    is_export = any(kw in combined_text for kw in EXPORT_KEYWORDS)

    if vat_dec > Decimal("0") and not is_explicit_kct and not is_explicit_zero:
        return {
            "rule_id": "VAT_TREATMENT",
            "version": resolved["version"],
            "legal_basis": resolved["legal_basis"],
            "vat_treatment": "TAXABLE",
            "status": "PASS",
            "severity": "info",
            "missing_facts": ["invoice_date"] if date_missing else [],
            "message": f"Thuế suất GTGT chịu thuế hợp lệ ({vat_rate or 'có thuế'} - {int(vat_dec):,}đ).".replace(",", "."),
        }

    # Explicit KCT or Education domain (Khoản 13 Điều 5 Luật 48 / Khoản 13 Điều 4 TT 219)
    if is_explicit_kct or (is_education and vat_dec == Decimal("0") and not is_explicit_zero):
        if is_education:
            return {
                "rule_id": "VAT_TREATMENT",
                "version": resolved["version"],
                "legal_basis": edu_clause,
                "vat_treatment": "KCT",
                "is_education": True,
                "status": "PASS",
                "severity": "info",
                "missing_facts": ["invoice_date"] if date_missing else [],
                "message": (
                    f"Đối tượng KHÔNG chịu thuế GTGT (KCT — không phải thuế suất 0%) áp dụng hợp lệ "
                    f"cho hoạt động giáo dục/đào tạo theo {edu_clause}."
                ),
            }
        return {
            "rule_id": "VAT_TREATMENT",
            "version": resolved["version"],
            "legal_basis": resolved["legal_basis"],
            "vat_treatment": "KCT",
            "is_education": False,
            "status": "WARNING",
            "severity": "warning",
            "missing_facts": ["kct_exemption_basis"] + (["invoice_date"] if date_missing else []),
            "message": (
                f"Hóa đơn ghi Không chịu thuế GTGT (KCT) nhưng chưa rõ căn cứ ngành nghề thuộc Điều 5 Luật 48/2024 "
                f"(hoặc TT 219 trước 01/07/2025). Cần kế toán kiểm tra hồ sơ KCT (khác với thuế suất 0% xuất khẩu)."
            ),
        }

    # Explicit 0% rate -> only export/international scope under Điều 9! Never conflate with KCT.
    if is_explicit_zero:
        if is_export:
            return {
                "rule_id": "VAT_TREATMENT",
                "version": resolved["version"],
                "legal_basis": zero_clause,
                "vat_treatment": "ZERO_RATE",
                "is_export": True,
                "status": "PASS",
                "severity": "info",
                "missing_facts": ["invoice_date"] if date_missing else [],
                "message": (
                    f"Thuế suất 0% áp dụng cho hàng hóa/dịch vụ xuất khẩu theo {zero_clause} "
                    f"(cần lưu hợp đồng, tờ khai hải quan & chứng từ thanh toán ngân hàng)."
                ),
            }
        if is_education:
            return {
                "rule_id": "VAT_TREATMENT",
                "version": resolved["version"],
                "legal_basis": edu_clause,
                "vat_treatment": "KCT",
                "is_education": True,
                "status": "WARNING",
                "severity": "warning",
                "missing_facts": ["clarify_kct_vs_0pct"],
                "message": (
                    f"Lưu ý phân loại KCT vs 0%: Dịch vụ giáo dục/đào tạo thuộc nhóm KHÔNG chịu thuế GTGT (KCT) "
                    f"theo {edu_clause}, không phải thuế suất 0% ({zero_clause})."
                ),
            }
        return {
            "rule_id": "VAT_TREATMENT",
            "version": resolved["version"],
            "legal_basis": zero_clause,
            "vat_treatment": "ZERO_RATE",
            "is_export": False,
            "status": "WARNING",
            "severity": "warning",
            "missing_facts": ["export_supporting_docs"],
            "message": (
                f"Cảnh báo thuế suất 0%: Hóa đơn ghi 0% nhưng chưa thấy chứng từ xuất khẩu/phi thuế quan theo {zero_clause} "
                f"(hoặc có thể đang ghi nhầm từ đối tượng KCT). Cần rà soát hồ sơ gốc."
            ),
        }

    # vat_amount == 0 and no explicit rate or KCT token -> MISSING_DATA
    if is_education:
        return {
            "rule_id": "VAT_TREATMENT",
            "version": resolved["version"],
            "legal_basis": edu_clause,
            "vat_treatment": "KCT",
            "is_education": True,
            "status": "PASS",
            "severity": "info",
            "missing_facts": ["invoice_date"] if date_missing else [],
            "message": f"Nhóm giáo dục/đào tạo không chịu thuế GTGT (KCT) theo {edu_clause}.",
        }

    return {
        "rule_id": "VAT_TREATMENT",
        "version": resolved["version"],
        "legal_basis": resolved["legal_basis"],
        "vat_treatment": "MISSING_DATA",
        "is_education": False,
        "status": "NEEDS_REVIEW",
        "severity": "warning",
        "missing_facts": ["vat_rate_or_treatment"],
        "message": "Tiền thuế GTGT bằng 0đ nhưng thiếu ký hiệu KCT hay thuế suất 0%; cần kiểm tra hóa đơn gốc.",
    }


def evaluate_e_invoice_regime(invoice_date: Any) -> Dict[str, Any]:
    """Resolves the governing e-invoice legal regime by `invoice_date`."""
    parsed = parse_business_date(invoice_date)
    if parsed is None:
        return {
            "rule_id": "E_INVOICE_REGIME",
            "version": None,
            "legal_basis": "Cần ngày lập hóa đơn để xác định NĐ 123/2020 (trước 01/07/2026) hay NĐ 254/2026 & TT 91/2026 (từ 01/07/2026).",
            "status": "NEEDS_REVIEW",
            "missing_facts": ["invoice_date"],
        }
    resolved = resolve_rule("E_INVOICE_REGIME", parsed)
    if resolved is None:
        return {
            "rule_id": "E_INVOICE_REGIME",
            "version": None,
            "legal_basis": f"Ngày {parsed.isoformat()} nằm ngoài dải hiệu lực HĐĐT mặc định.",
            "status": "NEEDS_REVIEW",
            "missing_facts": ["invoice_date"],
        }
    resolved["status"] = "PASS"
    resolved["missing_facts"] = []
    return resolved


def _extract_buyer_from_row(row: Dict[str, Any]) -> Tuple[str, str]:
    """Reads buyer name and tax ID from columns or nested raw_json fallback."""
    b_name = str(row.get("buyer_name") or "").strip()
    b_mst = str(row.get("buyer_tax_id") or "").strip()
    if (not b_name or not b_mst) and row.get("raw_json"):
        try:
            raw_obj = json.loads(row["raw_json"]) if isinstance(row["raw_json"], str) else row["raw_json"]
            if isinstance(raw_obj, dict):
                buyer_obj = raw_obj.get("buyer")
                if isinstance(buyer_obj, dict):
                    if not b_name:
                        raw_n = buyer_obj.get("name")
                        b_name = str(raw_n.get("value", "") if isinstance(raw_n, dict) else (raw_n or "")).strip()
                    if not b_mst:
                        raw_m = buyer_obj.get("tax_code") or buyer_obj.get("mst")
                        b_mst = str(raw_m.get("value", "") if isinstance(raw_m, dict) else (raw_m or "")).strip()
        except Exception:
            pass
    return b_name, b_mst


def evaluate_workspace_same_day_non_cash(
    workspace_id: str,
    document_id: str,
    *,
    has_valid_non_cash_proof: Optional[bool] = None,
    is_cash_deposit_excluded: bool = False,
    is_deferred_payment: bool = False,
    payment_due_date: Any = None,
    evaluation_date: Any = None,
    candidate_facts: Optional[Dict[str, Any]] = None,
    _rows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Evaluates VAT input non-cash compliance across all active invoices in the same workspace
    matching `(normalized_seller_mst, local_invoice_date, normalized_buyer_identity)` while:
    - enforcing `workspace_id = ?` tenant isolation
    - deduplicating repeated invoice numbers / skipping `duplicate_flagged` or non-invoice docs
    - flagging incomplete facts (`invoice_date` or `vendor_tax_id`) as NEEDS_REVIEW
    """
    if _rows is None:
        from src.database import get_db_cursor
        with get_db_cursor(commit=False) as cur:
            all_rows = load_workspace_non_cash_rows(cur, workspace_id)
    else:
        all_rows = _rows

    target = next((dict(r) for r in all_rows if r["id"] == document_id and r["workspace_id"] == workspace_id), None)
    if not target:
        raise ValueError(f"Tài liệu {document_id} không thuộc workspace {workspace_id} hoặc đã bị xóa.")

    if candidate_facts:
        for k in ("invoice_type", "invoice_number", "invoice_date", "vendor_tax_id", "vendor_name",
                  "buyer_tax_id", "buyer_name", "total_amount", "payment_method", "raw_json"):
            if k in candidate_facts and candidate_facts[k] is not None:
                target[k] = candidate_facts[k]

    target_total = safe_vnd_decimal(target.get("total_amount"))
    if target.get("reviewed_deferred_terms"):
        is_deferred_payment = True
        if payment_due_date is None:
            payment_due_date = target.get("reviewed_payment_due_date")
    target_date = parse_business_date(target.get("invoice_date"))
    target_mst = normalize_seller_mst(target.get("vendor_tax_id"))
    t_b_name, t_b_mst = _extract_buyer_from_row(target)
    target_buyer = normalize_buyer_identity(t_b_name, t_b_mst)

    stored_description = target.get("bank_tx_description") if has_valid_non_cash_proof is None else ""
    cash_dep_detected = is_cash_deposit_excluded or is_cash_deposit_to_seller_account(
        stored_description, target.get("payment_method")
    )

    if target_date is None:
        return evaluate_vat_input_non_cash(
            total_amount=target_total,
            invoice_date=None,
            group_document_ids=[document_id],
            has_valid_non_cash_proof=has_valid_non_cash_proof,
            is_cash_deposit_excluded=cash_dep_detected,
            is_deferred_payment=is_deferred_payment,
            payment_due_date=payment_due_date,
            evaluation_date=evaluation_date,
        )

    missing_identity: List[str] = []
    if not target_mst:
        missing_identity.append("vendor_tax_id")
    if not target_buyer:
        missing_identity.append("buyer_identity")

    group_docs: List[Dict[str, Any]] = []
    seen_invoice_keys = set()
    ordered_rows = [target] + [r for r in all_rows if r["id"] != document_id]

    for row in ordered_rows:
        if row["id"] != document_id:
            if row["workspace_id"] != workspace_id or row.get("status") == "rejected":
                continue
            if row.get("doc_type") in EXCLUDED_DOC_TYPES:
                continue
            if str(row.get("invoice_type") or "").upper() in EXCLUDED_INVOICE_TYPES:
                continue
            if row.get("reconcile_status") == "duplicate_flagged":
                continue

        row_date = parse_business_date(row.get("invoice_date"))
        if row_date != target_date:
            continue

        row_mst = normalize_seller_mst(row.get("vendor_tax_id"))
        if not target_mst:
            if row["id"] != document_id:
                continue
        elif row_mst != target_mst:
            continue

        # Check buyer compatibility: never merge distinct legal buyers
        r_b_name, r_b_mst = _extract_buyer_from_row(row)
        row_buyer = normalize_buyer_identity(r_b_name, r_b_mst)
        if row["id"] != document_id and (not target_buyer or row_buyer != target_buyer):
            continue

        # Skip adjustments/cancelled docs if explicitly marked in raw_json
        raw_str = row.get("raw_json") or ""
        if isinstance(raw_str, str) and raw_str and row["id"] != document_id:
            try:
                raw_obj = json.loads(raw_str)
                if isinstance(raw_obj, dict) and str(raw_obj.get("status_note", "")).lower() in ("cancelled", "hủy", "bị thay thế"):
                    continue
            except Exception:
                pass

        # Deduplicate exact invoice number on same seller + date (keep target_id first)
        inv_no = re.sub(r"\s+", "", str(row.get("invoice_number") or "").strip()).lstrip("0").upper()
        dedup_key = (row_mst, row_date.isoformat(), inv_no) if inv_no else None
        if dedup_key and dedup_key in seen_invoice_keys and row["id"] != document_id:
            continue
        if dedup_key:
            seen_invoice_keys.add(dedup_key)

        group_docs.append(row)

    if not group_docs:
        group_docs = [target]

    group_total = sum((safe_vnd_decimal(r.get("total_amount")) for r in group_docs), Decimal("0"))
    group_ids = [r["id"] for r in group_docs]

    # Inherit existing verified reconciliation flag if caller didn't override (and not excluded cash deposit)
    stored_proof_1to1 = (
        target.get("is_tt219_cleared") == 1
        and target.get("reconcile_status") in ("matched", "manual_matched")
        and target.get("bank_tx_amount") is not None
        and abs(safe_vnd_decimal(target["bank_tx_amount"]) - target_total) <= Decimal("1000")
        and safe_vnd_decimal(target["bank_tx_amount"]) > 0
    )
    alloc_count = int(target.get("confirmed_alloc_count") or 0)
    alloc_total = safe_vnd_decimal(target.get("confirmed_alloc_total_vnd"))
    alloc_cash_dep_count = int(target.get("confirmed_alloc_cash_dep_count") or 0)
    stored_proof_3way = (
        alloc_count > 0
        and target_total > Decimal("0")
        and alloc_total == target_total
    )
    if alloc_cash_dep_count > 0 and not stored_proof_3way:
        cash_dep_detected = True

    stored_proof = stored_proof_1to1 or stored_proof_3way
    proof_ok = (stored_proof if has_valid_non_cash_proof is None else has_valid_non_cash_proof) and not cash_dep_detected

    evidence_ids: List[str] = []
    if target.get("bank_transaction_id"):
        evidence_ids.append(target["bank_transaction_id"])
    for eid in target.get("confirmed_alloc_evidence_ids") or []:
        if eid and eid not in evidence_ids:
            evidence_ids.append(eid)

    res = evaluate_vat_input_non_cash(
        total_amount=target_total,
        invoice_date=target_date,
        same_day_total_vnd=group_total,
        group_document_ids=group_ids,
        has_valid_non_cash_proof=proof_ok,
        is_cash_deposit_excluded=cash_dep_detected,
        is_deferred_payment=is_deferred_payment,
        payment_due_date=payment_due_date,
        evaluation_date=evaluation_date,
        evidence_ids=evidence_ids,
        missing_identity_facts=missing_identity,
    )
    if alloc_count > 0:
        res["payment_allocated_vnd"] = float(alloc_total)
    return res


def evaluate_workspace_same_day_non_cash_batch(workspace_id: str, document_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Evaluate workspace invoices with one shared same-day context read."""
    from src.database import get_db_cursor
    with get_db_cursor(commit=False) as cur:
        rows = load_workspace_non_cash_rows(cur, workspace_id)
    results = {}
    for document_id in document_ids:
        try:
            results[document_id] = evaluate_workspace_same_day_non_cash(
                workspace_id, document_id, _rows=rows
            )
        except Exception:
            results[document_id] = {}
    return results


def load_workspace_non_cash_rows(cur, workspace_id: str) -> List[Dict[str, Any]]:
    cur.execute("""
        SELECT d.id, d.workspace_id, d.doc_type, d.status,
               e.id AS extraction_id, e.invoice_type, e.invoice_number,
               e.invoice_date, e.vendor_tax_id, e.vendor_name,
               e.buyer_tax_id, e.buyer_name, e.total_amount, e.payment_method, e.raw_json,
               r.reconcile_status, r.is_tt219_cleared, r.bank_transaction_id,
               bt.description AS bank_tx_description, bt.amount AS bank_tx_amount
        FROM documents d
        LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
        LEFT JOIN reconciliations r ON d.id = r.document_id AND r.workspace_id = d.workspace_id
            AND r.extraction_id = e.id
        LEFT JOIN bank_transactions bt ON r.bank_transaction_id = bt.id AND bt.workspace_id = d.workspace_id
            AND (bt.document_id IS NULL OR EXISTS (
                SELECT 1 FROM documents bd WHERE bd.id = bt.document_id
                AND bd.workspace_id = d.workspace_id AND bd.deleted_at IS NULL))
        WHERE d.workspace_id = ? AND d.deleted_at IS NULL
        ORDER BY d.created_at, d.id
    """, (workspace_id,))
    rows = [dict(row) for row in cur.fetchall()]

    # Aggregate confirmed (reviewed) 3-Way Match allocations when migration 0011 is applied
    alloc_by_inv: Dict[str, Dict[str, Any]] = {}
    has_allocations = table_exists(cur, "payment_allocations")
    deferred_by_invoice = {}
    if has_allocations:
        cur.execute("""
            SELECT a.invoice_document_id, a.bank_transaction_id, a.payment_document_id,
                   a.allocated_amount_vnd, a.is_cash_deposit_excluded
            FROM payment_allocations a
            JOIN match_links l ON l.workspace_id = a.workspace_id AND l.id = a.match_link_id
                AND l.status = 'reviewed'
            JOIN documents invoice ON invoice.workspace_id = a.workspace_id
                AND invoice.id = a.invoice_document_id AND invoice.deleted_at IS NULL
            JOIN extractions ie ON ie.document_id = invoice.id AND ie.is_current = 1
                AND ie.version = a.invoice_source_version
            LEFT JOIN bank_transactions b ON b.workspace_id = a.workspace_id AND b.id = a.bank_transaction_id
            LEFT JOIN documents source ON source.workspace_id = a.workspace_id
                AND source.id = CASE WHEN a.payment_kind = 'bank_tx' THEN b.document_id ELSE a.payment_document_id END
                AND source.deleted_at IS NULL
            LEFT JOIN extractions se ON se.document_id = source.id AND se.is_current = 1
            WHERE a.workspace_id = ? AND a.allocation_status = 'active' AND a.is_reviewed = 1
              AND (
                  (a.payment_kind = 'bank_tx' AND b.id IS NOT NULL AND (b.document_id IS NULL OR source.id IS NOT NULL))
                  OR (a.payment_kind = 'bank_voucher' AND se.version = a.payment_source_version)
              )
        """, (workspace_id,))
        for arow in cur.fetchall():
            inv_id = arow["invoice_document_id"]
            bucket = alloc_by_inv.setdefault(
                inv_id,
                {"total": Decimal("0"), "count": 0, "cash_dep_count": 0, "evidence_ids": []},
            )
            if int(arow["is_cash_deposit_excluded"] or 0) == 1:
                bucket["cash_dep_count"] += 1
                continue
            bucket["total"] += safe_vnd_decimal(arow["allocated_amount_vnd"])
            bucket["count"] += 1
            ev_ref = arow["bank_transaction_id"] or arow["payment_document_id"]
            if ev_ref and ev_ref not in bucket["evidence_ids"]:
                bucket["evidence_ids"].append(ev_ref)
        cur.execute("""
            SELECT ml.invoice_document_id, pe.raw_json
            FROM match_links ml
            JOIN documents d ON d.workspace_id = ml.workspace_id AND d.id = ml.po_document_id
                AND d.deleted_at IS NULL
            JOIN extractions pe ON pe.document_id = d.id AND pe.is_current = 1 AND pe.version = ml.po_source_version
            JOIN extractions ie ON ie.document_id = ml.invoice_document_id AND ie.is_current = 1
                AND ie.version = ml.invoice_source_version
            WHERE ml.workspace_id = ? AND ml.link_type = 'po_invoice' AND ml.status = 'reviewed'
        """, (workspace_id,))
        for po in cur.fetchall():
            try:
                raw = json.loads(po["raw_json"] or "{}")
            except (ValueError, TypeError):
                continue
            if not isinstance(raw, dict):
                continue
            terms = str(raw.get("payment_terms") or "")
            if raw.get("is_deferred_payment") is True or re.search(
                r"trả\s*chậm|trả\s*góp|công\s*nợ|sau\s*\d+\s*ngày", terms, re.IGNORECASE
            ):
                entry = deferred_by_invoice.setdefault(po["invoice_document_id"], [])
                entry.append(parse_business_date(raw.get("payment_due_date")))

    for row in rows:
        due_dates = deferred_by_invoice.get(row["id"])
        if due_dates:
            row["reviewed_deferred_terms"] = True
            row["reviewed_payment_due_date"] = due_dates[0] if len(set(due_dates)) == 1 else None
        ab = alloc_by_inv.get(row["id"])
        if ab:
            row["confirmed_alloc_total_vnd"] = float(ab["total"])
            row["confirmed_alloc_count"] = ab["count"]
            row["confirmed_alloc_cash_dep_count"] = ab["cash_dep_count"]
            row["confirmed_alloc_evidence_ids"] = ab["evidence_ids"]
        else:
            row["confirmed_alloc_total_vnd"] = 0.0
            row["confirmed_alloc_count"] = 0
            row["confirmed_alloc_cash_dep_count"] = 0
            row["confirmed_alloc_evidence_ids"] = []
    return rows


def refresh_non_cash_validations(cur, workspace_id: str, document_id: str, previous=None) -> None:
    """Refresh the changed invoice and peers in its old and new seller/day groups."""
    rows = load_workspace_non_cash_rows(cur, workspace_id)
    current = next((row for row in rows if row["id"] == document_id), None)
    if current is None and previous is None:
        return

    def group_key(row):
        return normalize_seller_mst(row.get("vendor_tax_id")), parse_business_date(row.get("invoice_date"))

    keys = {group_key(row) for row in (current, previous) if row is not None}
    keys = {key for key in keys if all(key)}
    for row in rows:
        if row["doc_type"] in EXCLUDED_DOC_TYPES or row["invoice_type"] in EXCLUDED_INVOICE_TYPES:
            continue
        ext_id = row["extraction_id"]
        if not ext_id or (row["id"] != document_id and group_key(row) not in keys):
            continue
        result = evaluate_workspace_same_day_non_cash(workspace_id, row["id"], _rows=rows)
        status = "PASS" if result["status"] == "PASS" else "WARNING"
        details = json.dumps({**result, "rule_status": result["status"]}, ensure_ascii=False)
        cur.execute("""
            UPDATE validations SET status = ?, message = ?, details_json = ?
            WHERE extraction_id = ?
              AND rule_id IN ('RULE_NON_CASH_VOUCHER', 'RULE_NON_CASH_PAYMENT', 'RULE_TT219_NONCASH')
        """, (status, result["message"], details, ext_id))
        if cur.rowcount == 0 and status == "WARNING":
            import uuid
            cur.execute("""
                INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message, details_json)
                VALUES (?, ?, 'RULE_NON_CASH_VOUCHER', 'Chứng từ thanh toán không dùng tiền mặt',
                        'Deterministic', ?, ?, ?)
            """, (f"val_{uuid.uuid4().hex[:12]}", ext_id, status, result["message"], details))
