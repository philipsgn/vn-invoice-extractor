# -*- coding: utf-8 -*-
"""
Atomic Claim Extractor (ADR-031 — SP27AI28 Workslop Guard).
===========================================================
Decomposes Vietnamese enterprise drafts (reports, memos, AI summaries) into
atomic verifiable claims preserving exact half-open Unicode spans [start, end),
subjects/attributes, normalized numeric values, units, periods, and qualifiers.
"""
import json
import re
from typing import Any, Dict, List, Optional

from src.database import get_db_cursor
from src.verification.source_snapshot import read_source_snapshot
from src.verification.evidence_store import _PERIOD_RE, parse_vn_numeric_with_unit

# Sentence boundary regex that avoids splitting Vietnamese numbers like 12.500.000
_SENT_SPLIT_RE = re.compile(r"\.(?=\s|$)|[!?\n]+")

_QUALIFIER_PATTERNS = [
    ("approximate", ("xấp xỉ", "khoảng", "ước tính", "làm tròn", "gần", "tầm")),
    ("increase", ("tăng", "vượt", "cao hơn")),
    ("decrease", ("giảm", "thấp hơn", "hụt")),
    ("tax_inclusive", ("đã bao gồm vat", "gồm thuế", "đã gồm thuế")),
    ("tax_exclusive", ("chưa bao gồm vat", "trước thuế", "chưa thuế")),
]

_KNOWN_ATTRIBUTES = [
    "doanh thu thuần", "doanh thu", "lợi nhuận sau thuế", "lợi nhuận trước thuế", "lợi nhuận",
    "tổng tài sản", "vốn chủ sở hữu", "tổng thanh toán", "tổng tiền", "tổng cộng",
    "tiền thuế gtgt", "thuế gtgt", "thuế suất", "tiền hàng trước thuế", "chi phí",
    "biên lợi nhuận", "tỷ suất", "số lượng", "đơn giá", "thành tiền", "mã số thuế", "số hóa đơn",
]

_CLAUSE_SPLIT_RE = re.compile(
    r";\s*|\s*,?\s*\b(?:trong khi|còn|riêng|tuy nhiên|nhưng|và)\s+(?=(?:"
    + "|".join(map(re.escape, _KNOWN_ATTRIBUTES)) + r")\b)",
    re.IGNORECASE,
)


def _detect_qualifiers(text: str) -> str:
    lower = text.lower()
    found = []
    for label, kws in _QUALIFIER_PATTERNS:
        if any(k in lower for k in kws):
            found.append(label)
    return ",".join(found)


def _extract_subject_attribute(text: str) -> tuple:
    lower = text.lower()
    attr = ""
    for candidate in _KNOWN_ATTRIBUTES:
        if candidate in lower:
            attr = candidate
            break
    # Extract subject phrase preceding the first numeric token or verb ("là", "đạt", "bằng", ":")
    m_sep = re.search(r"\b(?:đạt|là|bằng|gồm|tăng|giảm|ghi nhận)\b|:", text, re.IGNORECASE)
    if m_sep and m_sep.start() > 2:
        subj = text[: m_sep.start()].strip(" -•*:,;")
    else:
        subj = text[:60].strip(" -•*:,;")
    if not attr and subj:
        attr = subj.lower()[:50]
    return subj[:120], attr[:80]


class AtomicClaimExtractor:
    """
    Deterministic Vietnamese atomic claim extractor prioritizing numeric, table, and date claims.
    """

    @classmethod
    def extract_from_text(
        cls,
        text: str,
        *,
        page: int = 1,
        paragraph_id: str = "p_1",
        text_scope: str = "document_text",
        max_claims: int = 100,
    ) -> List[Dict[str, Any]]:
        """
        Splits `text` into atomic claims with exact half-open Unicode spans [start, end).
        """
        raw_text = str(text or "")
        if not raw_text.strip():
            return []

        claims: List[Dict[str, Any]] = []

        # Split into coarse sentences while preserving offsets
        sent_spans = []
        last_end = 0
        for m in _SENT_SPLIT_RE.finditer(raw_text):
            seg = raw_text[last_end : m.start()]
            if seg.strip():
                sent_spans.append((last_end, m.start()))
            last_end = m.end()
        if last_end < len(raw_text) and raw_text[last_end:].strip():
            sent_spans.append((last_end, len(raw_text)))

        for s_start, s_end in sent_spans:
            sent_raw = raw_text[s_start:s_end]
            # Further decompose compound clauses when multiple independent numeric facts appear
            sub_spans = []
            c_last = 0
            for cm in _CLAUSE_SPLIT_RE.finditer(sent_raw):
                part = sent_raw[c_last : cm.start()]
                if part.strip():
                    sub_spans.append((s_start + c_last, s_start + cm.start()))
                c_last = cm.end()
            if c_last < len(sent_raw) and sent_raw[c_last:].strip():
                sub_spans.append((s_start + c_last, s_end))

            for sub_start, sub_end in sub_spans:
                clause = raw_text[sub_start:sub_end]
                clean = re.sub(r"^[-•*]\s+", "", clause.strip())
                if len(clean) < 6:
                    continue

                # Compute exact half-open Unicode offset inside raw_text
                lead_trim = clause.find(clean)
                abs_start = sub_start + max(lead_trim, 0)
                abs_end = abs_start + len(clean)

                period_match = _PERIOD_RE.search(clean)
                period_str = period_match.group(0).strip() if period_match else ""
                num_val, unit = parse_vn_numeric_with_unit(clean)
                subject, attribute = _extract_subject_attribute(clean)
                qualifier = _detect_qualifiers(clean)

                if num_val is not None:
                    claim_type = "table" if ("|" in clean or "dòng" in clean.lower() or "cột" in clean.lower()) else "numeric"
                elif period_str:
                    claim_type = "date"
                else:
                    claim_type = "text"

                claims.append({
                    "ordinal": len(claims) + 1,
                    "claim_text": clean,
                    "claim_type": claim_type,
                    "subject": subject,
                    "attribute": attribute,
                    "anchor_json": json.dumps({
                        "kind": "paragraph",
                        "page": page,
                        "paragraph_id": paragraph_id,
                        "text_scope": text_scope,
                        "start": abs_start,
                        "end": abs_end,
                    }, ensure_ascii=False),
                    "normalized_value": num_val,
                    "unit": unit,
                    "period": period_str,
                    "qualifier": qualifier,
                })
                if len(claims) >= max_claims:
                    return claims

        return claims

    @classmethod
    def extract_from_draft_document(
        cls,
        workspace_id: str,
        draft_document_id: str,
        *,
        draft_text_override: Optional[str] = None,
    ) -> tuple:
        """
        Extracts atomic claims from a draft document stored in SQLite (locked to `workspace_id`).
        Returns `(draft_version, claims_list)`.
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT d.id, d.filename, d.doc_type,
                       e.version, e.invoice_number, e.invoice_date,
                       e.vendor_name, e.vendor_tax_id, e.net_amount,
                       e.vat_amount, e.total_amount, e.raw_json
                FROM documents d
                LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.id = ? AND d.workspace_id = ? AND d.deleted_at IS NULL
                LIMIT 1
            """, (draft_document_id, workspace_id))
            row = cur.fetchone()
            if not row:
                raise LookupError("Tài liệu nháp không khả dụng trong workspace này.")
            doc = dict(row)
            draft_version = int(doc.get("version") or 1)
            frozen = read_source_snapshot(cur, workspace_id, draft_document_id, draft_version)
            if frozen:
                doc.update(frozen["extraction"])

        if draft_text_override is not None and str(draft_text_override).strip():
            return draft_version, cls.extract_from_text(
                draft_text_override, paragraph_id="draft_override", text_scope="draft_override",
            )

        raw = {}
        if doc.get("raw_json"):
            try:
                parsed = json.loads(doc["raw_json"]) if isinstance(doc["raw_json"], str) else doc["raw_json"]
                if isinstance(parsed, dict):
                    raw = parsed
            except Exception:
                raw = {}

        all_claims: List[Dict[str, Any]] = []
        pages = raw.get("pages") if isinstance(raw.get("pages"), list) else []
        if pages:
            for p_item in pages:
                if not isinstance(p_item, dict):
                    continue
                p_no = int(p_item.get("page") or 1)
                sub = cls.extract_from_text(
                    str(p_item.get("text") or ""), page=p_no, paragraph_id=f"p_{p_no}", text_scope="page_text",
                )
                all_claims.extend(sub)
        elif raw.get("full_text"):
            all_claims.extend(cls.extract_from_text(str(raw["full_text"]), page=1, paragraph_id="p_1"))
        elif isinstance(raw.get("paragraphs"), list) and raw["paragraphs"]:
            for idx, para in enumerate(raw["paragraphs"], start=1):
                all_claims.extend(cls.extract_from_text(str(para), paragraph_id=f"p_{idx}", text_scope="paragraph_text"))
        else:
            # Fallback for structured draft records (synthesizes verifiable claims from extracted fields)
            synth_lines = []
            if doc.get("vendor_name"):
                synth_lines.append(f"Đơn vị phát hành là {doc['vendor_name']}.")
            if doc.get("total_amount"):
                synth_lines.append(f"Tổng tiền thanh toán đạt {doc['total_amount']} VND.")
            if doc.get("vat_amount"):
                synth_lines.append(f"Tiền thuế GTGT là {doc['vat_amount']} VND.")
            if synth_lines:
                all_claims.extend(cls.extract_from_text(
                    "\n".join(synth_lines), paragraph_id="fields_1", text_scope="synthetic_fields",
                ))

        # Re-number ordinals sequentially 1..N
        for i, c in enumerate(all_claims, start=1):
            c["ordinal"] = i

        return draft_version, all_claims
