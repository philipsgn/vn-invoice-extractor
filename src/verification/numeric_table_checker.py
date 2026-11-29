# -*- coding: utf-8 -*-
"""
Deterministic Numeric & Table Checker + Severity Scorer (ADR-031).
==================================================================
Verifies atomic claims against retrieved reference evidence units strictly
distinguishing:
- '%' vs 'pp' (điểm phần trăm)
- VND vs USD currencies
- scale (nghìn / triệu / tỷ)
- sign mismatch (+ vs -)
- period alignment (Q1/2026 vs Q2/2026, years, dates)
- entity/attribute/table-cell alignment
- conflicting direct evidence -> Unverified (CONFLICTING_EVIDENCE)
"""
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from src.verification.evidence_store import _PERIOD_RE, _QUALIFIED_ID_RE, parse_vn_numeric_with_unit

_TOKEN_RE = re.compile(r"[0-9a-zA-ZÀ-ỹ]+", re.UNICODE)
_NAMED_ID_RE = re.compile(r"\b(công ty|đối tác|sản phẩm)\s+([a-z])\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_QUARTER_RE = re.compile(r"(?:quý\s*([1-4])|Q([1-4]))", re.IGNORECASE)
_NON_ASSERTION_RE = re.compile(
    r"\b(?:không\s+(?:đạt|phải|bằng|có|ghi nhận)|(?:ít|nhiều|cao|thấp)\s+hơn|tối\s+(?:đa|thiểu)|dự\s+kiến)\b",
    re.IGNORECASE,
)
_DIRECTION_RE = re.compile(r"\b(tăng|giảm)\b(?!\s+trưởng)", re.IGNORECASE)
_STOPWORDS = {
    "của", "và", "là", "đạt", "bằng", "trong", "cho", "với", "các", "một", "này",
    "đã", "được", "tại", "từ", "đến", "theo", "có", "không", "trên", "dưới", "vnd",
    "vnđ", "đồng", "triệu", "tỷ", "nghìn", "ngàn", "năm", "tháng", "quý", "khoảng",
    "q1", "q2", "q3", "q4", "chỉ", "tiêu", "bảng", "dòng", "cột", "tăng", "giảm",
    "ngày", "ghi", "nhận", "xấp", "xỉ", "làm", "tròn", "usd", "pp", "điểm", "phần", "trăm",
}

_HIGH_IMPACT_ATTRS = (
    "doanh thu", "lợi nhuận", "tổng tài sản", "tổng thanh toán", "tổng tiền",
    "thuế gtgt", "tiền thuế", "vốn chủ sở hữu", "chi phí", "giá trị", "thành tiền",
)


def _extract_qualified_ids(text: str) -> set:
    return {
        f"{'_'.join(m.group(1).lower().split())}_{m.group(2).lower()}"
        for pattern in (_QUALIFIED_ID_RE, _NAMED_ID_RE)
        for m in pattern.finditer(text or "")
    }


def _content_tokens(text: str) -> set:
    base = {
        t.lower()
        for t in _TOKEN_RE.findall(_PERIOD_RE.sub(" ", text or ""))
        if len(t) >= 2 and not t.isdigit() and t.lower() not in _STOPWORDS
    }
    return base | _extract_qualified_ids(text)


def _period_signature(text: str) -> tuple:
    year_hit = _YEAR_RE.search(text)
    year = int(year_hit.group(1)) if year_hit else None
    quarter = _QUARTER_RE.search(text)
    if quarter:
        return "quarter", year, int(quarter.group(1) or quarter.group(2))
    month = re.search(r"tháng\s*(\d{1,2})\b", text, re.IGNORECASE)
    if month:
        return "month", year, int(month.group(1))
    parts = re.fullmatch(r"(\d{1,4})[./-](\d{1,2})[./-](\d{1,4})", text)
    if parts:
        a, b, c = map(int, parts.groups())
        return ("day", a, b, c) if len(parts[1]) == 4 else ("day", c, b, a)
    return ("year", year) if year else ()


def _periods_conflict(claim_period: str, ev_period: str, ev_text: str) -> bool:
    if not claim_period:
        return False
    claim_key = _period_signature(claim_period)
    explicit = {_period_signature(m.group()) for m in _PERIOD_RE.finditer(ev_text or "")}
    explicit.discard(())
    if not explicit and ev_period:
        explicit.add(_period_signature(ev_period))
    return bool(claim_key) and explicit != {claim_key}


def numeric_alignment(claim: Dict[str, Any], evidence: Dict[str, Any]) -> bool:
    """Match the entity, metric, and period before considering the claimed value."""
    if evidence.get("unit_type") == "table_row":
        return False
    claim_text = str(claim.get("claim_text") or "")
    ev_text = f"{evidence.get('header_path') or ''} {evidence.get('text_content') or ''}"
    if _NON_ASSERTION_RE.search(claim_text) or _NON_ASSERTION_RE.search(ev_text):
        return False
    if set(_DIRECTION_RE.findall(claim_text.lower())) != set(_DIRECTION_RE.findall(ev_text.lower())):
        return False
    if len({_period_signature(m.group()) for m in _PERIOD_RE.finditer(claim_text)}) > 1:
        return False
    claim_ids = _extract_qualified_ids(claim_text)
    ev_ids = _extract_qualified_ids(ev_text)
    if claim_ids != ev_ids:
        return False
    metric = _content_tokens(str(claim.get("attribute") or ""))
    subject = _content_tokens(str(claim.get("subject") or ""))
    expected = metric | subject
    # A verb-free custom subject can include the value itself; unit words are ignored above.
    if not expected or not expected.issubset(_content_tokens(ev_text)):
        return False
    return not _periods_conflict(str(claim.get("period") or ""), str(evidence.get("period") or ""), ev_text)


def _units_compatible(c_unit: str, e_unit: str) -> Tuple[bool, str]:
    cu = (c_unit or "").strip()
    eu = (e_unit or "").strip()
    if cu == eu:
        return True, ""
    if (cu == "%" and eu == "pp") or (cu == "pp" and eu == "%"):
        return False, "PERCENT_VS_PP_MISMATCH"
    if (cu == "VND" and eu == "USD") or (cu == "USD" and eu == "VND"):
        return False, "CURRENCY_MISMATCH"
    if cu in ("%", "pp") and eu in ("VND", "USD"):
        return False, "UNIT_MISMATCH"
    if eu in ("%", "pp") and cu in ("VND", "USD"):
        return False, "UNIT_MISMATCH"
    return False, "UNIT_MISMATCH"


def _numbers_match(c_val: float, e_val: float, unit: str, is_approx: bool) -> bool:
    if (c_val < 0 < e_val) or (e_val < 0 < c_val):
        return False
    diff = abs(c_val - e_val)
    if is_approx:
        rel_tol = abs(e_val) * 0.01
        return diff <= rel_tol + 1e-12 * max(abs(e_val), 1)
    return math.isclose(c_val, e_val, rel_tol=1e-12, abs_tol=1e-8)


class SeverityScorer:
    """Separates business impact severity from verification verdict."""

    @classmethod
    def score(
        cls,
        *,
        verdict: str,
        claim_type: str,
        attribute: str,
        reason_code: str,
        relative_diff: float = 0.0,
    ) -> Tuple[str, float]:
        attr_l = (attribute or "").lower()
        is_high_impact = any(k in attr_l for k in _HIGH_IMPACT_ATTRS) or claim_type in ("numeric", "table")

        if verdict == "Supported":
            return "LOW", 0.10

        if verdict == "Contradicted":
            if reason_code in ("SIGN_MISMATCH", "PERCENT_VS_PP_MISMATCH", "CURRENCY_MISMATCH"):
                return "CRITICAL", 0.95
            if is_high_impact and (relative_diff >= 0.05 or relative_diff == 0.0):
                return "CRITICAL", 0.92
            return "HIGH", 0.80

        # Unverified
        if reason_code == "CONFLICTING_EVIDENCE":
            return "HIGH", 0.78
        if is_high_impact:
            return "HIGH", 0.68
        return "MEDIUM", 0.45


class NumericTableChecker:
    """
    Reference-grounded deterministic checker for numeric, table, date, and textual claims.
    """

    @classmethod
    def verify_claim(
        cls,
        claim: Dict[str, Any],
        evidences: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Evaluates `claim` against ranked `evidences`.
        Returns verdict ('Supported' | 'Contradicted' | 'Unverified'), severity,
        reason_code, explanation, and annotated evidence links with `relation`.
        """
        c_text = str(claim.get("claim_text") or "")
        c_type = str(claim.get("claim_type") or "text")
        c_val = claim.get("normalized_value")
        c_unit = str(claim.get("unit") or "")
        c_period = str(claim.get("period") or "")
        c_attr = str(claim.get("attribute") or "")
        c_qual = str(claim.get("qualifier") or "")
        is_approx = "approximate" in c_qual

        annotated: List[Dict[str, Any]] = []
        if not evidences:
            sev, sev_score = SeverityScorer.score(
                verdict="Unverified",
                claim_type=c_type,
                attribute=c_attr,
                reason_code="INSUFFICIENT_EVIDENCE",
            )
            return {
                "verdict": "Unverified",
                "severity": sev,
                "severity_score": sev_score,
                "reason_code": "INSUFFICIENT_EVIDENCE",
                "explanation": "Không tìm thấy đoạn/ô dữ liệu phù hợp trong tập tài liệu tham chiếu đã khóa của đợt kiểm tra.",
                "evidences": [],
            }

        # Numeric & Table claims: strict entity + period + unit + value alignment
        if c_val is not None:
            supports_hits = []
            contradicts_hits = []
            for idx, ev in enumerate(evidences, start=1):
                ev_text = str(ev.get("text_content") or "")

                ev_val = ev.get("normalized_value")
                ev_unit = str(ev.get("unit") or "")
                if ev.get("unit_type") == "table_row":
                    ev_val, ev_unit = None, ""
                elif ev_val is None:
                    ev_val, parsed_u = parse_vn_numeric_with_unit(ev_text)
                    if not ev_unit:
                        ev_unit = parsed_u

                rel = "context"
                reason = ""
                rel_diff = 0.0

                if ev_val is not None and numeric_alignment(claim, ev):
                    unit_ok, unit_reason = _units_compatible(c_unit, ev_unit)
                    if not unit_ok:
                        rel = "contradicts"
                        reason = unit_reason
                        contradicts_hits.append((ev, reason, 1.0))
                    elif (c_val < 0 < ev_val) or (ev_val < 0 < c_val):
                        rel = "contradicts"
                        reason = "SIGN_MISMATCH"
                        contradicts_hits.append((ev, reason, 1.0))
                    elif _numbers_match(float(c_val), float(ev_val), c_unit or ev_unit, is_approx):
                        rel = "supports"
                        reason = "EXACT_OR_TOLERANCE_MATCH"
                        supports_hits.append((ev, reason, 0.0))
                    else:
                        rel = "contradicts"
                        reason = "NUMERIC_MISMATCH"
                        denom = max(abs(float(ev_val)), 1.0)
                        rel_diff = abs(float(c_val) - float(ev_val)) / denom
                        contradicts_hits.append((ev, reason, rel_diff))

                ev_out = dict(ev)
                ev_out["rank"] = idx
                ev_out["relation"] = rel
                ev_out["normalized_value"] = ev_val
                ev_out["unit"] = ev_unit
                annotated.append(ev_out)

            aligned = [ev for ev in annotated if ev["relation"] != "context"]
            if aligned:
                first = aligned[0]
                conflicting = next((ev for ev in aligned[1:] if (
                    ev["unit"] != first["unit"] or not _numbers_match(
                        float(ev["normalized_value"]), float(first["normalized_value"]), ev["unit"], False
                    )
                )), None)
                if conflicting:
                    sev, sev_score = SeverityScorer.score(
                        verdict="Unverified", claim_type=c_type, attribute=c_attr,
                        reason_code="CONFLICTING_EVIDENCE",
                    )
                    return {
                        "verdict": "Unverified",
                        "severity": sev,
                        "severity_score": sev_score,
                        "reason_code": "CONFLICTING_EVIDENCE",
                        "explanation": "Các ô hoặc đoạn nguồn mâu thuẫn trên cùng chỉ tiêu; cần người duyệt đối chiếu bản gốc.",
                        "evidences": [first, conflicting] + [ev for ev in aligned if ev is not first and ev is not conflicting][:3],
                    }

            if supports_hits:
                best_ev = supports_hits[0][0]
                sev, sev_score = SeverityScorer.score(
                    verdict="Supported",
                    claim_type=c_type,
                    attribute=c_attr,
                    reason_code="NUMERIC_VERIFIED",
                )
                return {
                    "verdict": "Supported",
                    "severity": sev,
                    "severity_score": sev_score,
                    "reason_code": "NUMERIC_VERIFIED",
                    "explanation": f"Khớp số liệu với bằng chứng tham chiếu ({best_ev.get('header_path') or best_ev.get('document_id')}).",
                    "evidences": aligned[:5],
                }

            if contradicts_hits:
                best_ev, best_reason, best_diff = contradicts_hits[0]
                sev, sev_score = SeverityScorer.score(
                    verdict="Contradicted",
                    claim_type=c_type,
                    attribute=c_attr,
                    reason_code=best_reason,
                    relative_diff=best_diff,
                )
                return {
                    "verdict": "Contradicted",
                    "severity": sev,
                    "severity_score": sev_score,
                    "reason_code": best_reason,
                    "explanation": (
                        f"Mâu thuẫn ({best_reason}): bản nháp ghi {c_val:g} {c_unit} "
                        f"nhưng tài liệu nguồn ({best_ev.get('header_path') or best_ev.get('document_id')}) "
                        f"ghi {best_ev.get('normalized_value')} {best_ev.get('unit') or ''}."
                    ).strip(),
                    "evidences": aligned[:5],
                }

            sev, sev_score = SeverityScorer.score(
                verdict="Unverified",
                claim_type=c_type,
                attribute=c_attr,
                reason_code="NO_ALIGNED_NUMERIC_EVIDENCE",
            )
            return {
                "verdict": "Unverified",
                "severity": sev,
                "severity_score": sev_score,
                "reason_code": "NO_ALIGNED_NUMERIC_EVIDENCE",
                "explanation": "Chưa tìm thấy bằng chứng cùng thực thể và kỳ báo cáo để xác nhận hoặc bác bỏ số liệu này.",
                "evidences": annotated[:5],
            }

        # Lexical similarity retrieves context; only an exact excerpt can support text.
        normalized_claim = " ".join(c_text.casefold().strip(" .!?").split())
        exact_hits = []
        for idx, ev in enumerate(evidences, start=1):
            ev_text = str(ev.get("text_content") or "")
            normalized_text = " ".join(ev_text.casefold().strip(" .!?").split())
            supports = bool(normalized_claim) and normalized_claim == normalized_text
            ev_out = dict(ev)
            ev_out["rank"] = idx
            ev_out["relation"] = "supports" if supports else "context"
            annotated.append(ev_out)
            if supports:
                exact_hits.append(ev_out)

        if exact_hits:
            best_ev = exact_hits[0]
            sev, sev_score = SeverityScorer.score(
                verdict="Supported",
                claim_type=c_type,
                attribute=c_attr,
                reason_code="TEXT_VERIFIED",
            )
            return {
                "verdict": "Supported",
                "severity": sev,
                "severity_score": sev_score,
                "reason_code": "TEXT_VERIFIED",
                "explanation": f"Nội dung khớp trực tiếp với nguồn ({best_ev.get('header_path') or best_ev.get('document_id')}).",
                "evidences": exact_hits[:5],
            }

        sev, sev_score = SeverityScorer.score(
            verdict="Unverified",
            claim_type=c_type,
            attribute=c_attr,
            reason_code="INSUFFICIENT_TEXT_EVIDENCE",
        )
        return {
            "verdict": "Unverified",
            "severity": sev,
            "severity_score": sev_score,
            "reason_code": "INSUFFICIENT_TEXT_EVIDENCE",
            "explanation": "Chưa đủ bằng chứng văn bản khớp trực tiếp trong tập nguồn tham chiếu (Unverified không đồng nghĩa bịa đặt).",
            "evidences": annotated[:5],
        }
