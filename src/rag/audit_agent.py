# -*- coding: utf-8 -*-
"""
Agentic Audit Investigation Graph (Read-Only + Human-in-the-Loop)
=================================================================
Đồ thị kiểm toán nhiều bước (`plan -> gather_evidence -> critic_verify -> propose_actions -> synthesize_brief`):
- Tương thích trực tiếp với `langgraph.graph.StateGraph` khi thư viện được cài đặt,
  và tự động dùng bộ thực thi StateGraph thuần Python (0 dependency nặng) trên môi trường
  nhẹ như Vercel Serverless (< 250 MB) hoặc chạy offline 100%.
- Ranh giới an toàn bắt buộc:
  1. Chỉ đọc (`commit=False`): tuyệt đối không tự duyệt chứng từ, không khóa kỳ hay sửa sổ sách.
  2. Tenant & Document Isolation nghiêm ngặt ở cả bước thu thập công cụ lẫn Critic Verify.
  3. Redaction đệ quy PII/secrets (`telemetry.redact_payload`) và từ chối khi thiếu chứng từ (`INSUFFICIENT_SOURCE_EVIDENCE`).
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple, TypedDict

from src.database import get_db_cursor
from src.rag.analytics_tools import AnalyticsTools, _format_vnd
from src.rag.vector_store import LocalInvoiceVectorStore
from src.rules.rule_pack import evaluate_workspace_same_day_non_cash, parse_business_date
from src.services.expense_policy_service import ExpensePolicyService
from src.services.period_close_service import PeriodCloseService
from src.utils.telemetry import redact_payload, redact_sensitive_text

logger = logging.getLogger("invoice_api.audit_agent")

_PARTIAL_TOOL_FAILURE_WARNING = (
    "CẢNH BÁO: Một số công cụ kiểm tra gặp lỗi; kết quả chưa được xác minh đầy đủ "
    "(evidence_verified=false)."
)


class AuditAgentState(TypedDict, total=False):
    workspace_id: str
    user_prompt: str
    scope_type: str
    scope_id: Optional[str]
    period_key: Optional[str]
    plan_steps: List[str]
    tool_trace: List[Dict[str, Any]]
    findings: Dict[str, Any]
    citations: List[Dict[str, Any]]
    action_items: List[Dict[str, Any]]
    abstained: bool
    abstain_reason: Optional[str]
    evidence_verified: bool
    answer: str
    graph_engine: str
    human_in_the_loop: bool


def _resolve_period_key(
    workspace_id: str,
    user_prompt: str,
    explicit_period_key: Optional[str] = None,
) -> Optional[str]:
    """Resolves a `YYYY-MM` period key from explicit params, Vietnamese text, or active workspace invoices."""
    if explicit_period_key:
        pk = explicit_period_key.strip()
        if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", pk):
            return pk

    q = (user_prompt or "").lower()
    m_iso = re.search(r"\b(20\d{2})-(0[1-9]|1[0-2])\b", q)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}"

    m_vn_full = re.search(r"(?:tháng|kỳ|t)\s*(0?[1-9]|1[0-2])\s*[/\-]\s*(20\d{2})", q)
    if m_vn_full:
        return f"{m_vn_full.group(2)}-{int(m_vn_full.group(1)):02d}"

    m_month_only = re.search(r"(?:tháng|kỳ)\s*(0?[1-9]|1[0-2])\b", q)
    m_year_only = re.search(r"năm\s*(20\d{2})", q)
    if m_month_only and m_year_only:
        return f"{m_year_only.group(1)}-{int(m_month_only.group(1)):02d}"

    # Prefer business invoice_date periods over unextracted created_at timestamps so a newer
    # failed/unextracted upload never hijacks the audit period to an empty month.
    target_month = int(m_month_only.group(1)) if m_month_only else None
    invoice_periods: List[str] = []
    created_periods: List[str] = []
    with get_db_cursor(commit=False) as cur:
        cur.execute(
            """
            SELECT e.invoice_date, d.created_at
            FROM documents d
            LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
            WHERE d.workspace_id = ? AND d.deleted_at IS NULL
              AND COALESCE(d.doc_type, '') NOT IN ('bank_statement', 'docx_knowledge', 'pdf_knowledge')
            ORDER BY d.created_at DESC
            """,
            (workspace_id,),
        )
        for row in cur.fetchall():
            r = dict(row)
            dt = parse_business_date(r.get("invoice_date"))
            if dt is not None:
                invoice_periods.append(f"{dt.year:04d}-{dt.month:02d}")
            else:
                created = str(r.get("created_at") or "")
                m_cr = re.match(r"^(\d{4})-(\d{2})", created)
                if m_cr:
                    created_periods.append(f"{m_cr.group(1)}-{m_cr.group(2)}")

    effective_periods = invoice_periods if invoice_periods else created_periods

    if target_month is not None:
        mm_suffix = f"-{target_month:02d}"
        matching = sorted((p for p in effective_periods if p.endswith(mm_suffix)), reverse=True)
        if matching:
            return matching[0]
        return f"{datetime.utcnow().year:04d}{mm_suffix}"

    if effective_periods:
        return max(effective_periods)
    return datetime.utcnow().strftime("%Y-%m")


def _record_trace(
    trace: List[Dict[str, Any]],
    *,
    node: str,
    tool: str,
    status: str,
    started_at: float,
    summary: str,
) -> None:
    trace.append({
        "node": node,
        "tool": tool,
        "status": status,
        "elapsed_ms": round((time.perf_counter() - started_at) * 1000.0, 2),
        "summary": redact_sensitive_text(summary),
    })


class AuditInvestigationAgent:
    """
    Trợ lý kiểm toán đa bước chỉ đọc (Read-Only + Human-in-the-Loop).
    """

    @staticmethod
    def plan_node(state: AuditAgentState) -> AuditAgentState:
        t0 = time.perf_counter()
        workspace_id = state["workspace_id"]
        prompt = state.get("user_prompt") or ""
        q = prompt.lower()
        scope_type = state.get("scope_type") or "workspace"
        period_key = state.get("period_key")

        resolved_pk = None
        if scope_type != "document":
            resolved_pk = _resolve_period_key(workspace_id, prompt, period_key)

        if scope_type == "document":
            steps = ["document_status", "spending", "expense_policy"]
            if any(k in q for k in ("thuế", "gtgt", "tndn", "tiền mặt", "chuyển khoản", "luật", "quy định")):
                steps.append("legal_kb")
        else:
            broad_markers = (
                "rà soát", "soát rủi ro", "kiểm toán", "tổng thể", "toàn diện",
                "báo cáo kiểm toán", "báo cáo rà soát", "đủ điều kiện",
            )
            is_broad = any(m in q for m in broad_markers)
            steps = ["spending"]
            if is_broad or any(k in q for k in ("thuế", "tiền mặt", "khấu trừ", "ngưỡng", "gtgt", "tndn", "ck")):
                steps.append("non_cash_tax")
            if is_broad or any(k in q for k in ("ngân hàng", "sao kê", "đối soát", "chưa khớp", "unc")):
                steps.append("unmatched_bank")
            if is_broad or any(k in q for k in ("hạn mức", "chính sách", "policy", "chi tiêu nội bộ")):
                steps.append("expense_policy")
            if is_broad or any(k in q for k in ("khóa kỳ", "đóng kỳ", "checklist", "khóa sổ", "kỳ kế toán", "tháng")):
                steps.append("period_close")
            if any(k in q for k in ("thuế", "tiền mặt", "khấu trừ", "luật", "quy định", "tt ", "nđ ")):
                steps.append("legal_kb")

        trace = list(state.get("tool_trace") or [])
        _record_trace(
            trace,
            node="plan",
            tool="audit_planner",
            status="ok",
            started_at=t0,
            summary=f"scope={scope_type}, period={resolved_pk or 'N/A'}, steps={','.join(steps)}",
        )
        return {
            **state,
            "period_key": resolved_pk,
            "plan_steps": steps,
            "tool_trace": trace,
        }

    @staticmethod
    def gather_evidence_node(state: AuditAgentState) -> AuditAgentState:
        workspace_id = state["workspace_id"]
        scope_type = state.get("scope_type") or "workspace"
        scope_id = state.get("scope_id")
        period_key = state.get("period_key")
        steps = list(state.get("plan_steps") or [])
        trace = list(state.get("tool_trace") or [])
        findings: Dict[str, Any] = dict(state.get("findings") or {})
        citations: List[Dict[str, Any]] = list(state.get("citations") or [])

        # Quick read-only inventory count for workspace / strict document scope.
        t_inv = time.perf_counter()
        if scope_type == "document":
            if not scope_id:
                doc_inventory_count = 0
            else:
                with get_db_cursor(commit=False) as cur:
                    cur.execute(
                        """
                        SELECT COUNT(*) as cnt FROM documents
                        WHERE workspace_id = ? AND id = ? AND deleted_at IS NULL
                        """,
                        (workspace_id, scope_id),
                    )
                    doc_inventory_count = int((cur.fetchone() or {"cnt": 0})["cnt"] or 0)
            findings["doc_inventory_count"] = doc_inventory_count
            if doc_inventory_count == 0:
                findings["document_not_found"] = True
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="document_scope_guard",
                    status="abstained",
                    started_at=t_inv,
                    summary="document_not_found_in_workspace",
                )
                return {
                    **state,
                    "findings": findings,
                    "citations": [],
                    "tool_trace": trace,
                }
        else:
            with get_db_cursor(commit=False) as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) as cnt FROM documents
                    WHERE workspace_id = ? AND deleted_at IS NULL
                      AND COALESCE(doc_type, '') NOT IN ('bank_statement', 'docx_knowledge', 'pdf_knowledge')
                    """,
                    (workspace_id,),
                )
                doc_inventory_count = int((cur.fetchone() or {"cnt": 0})["cnt"] or 0)
            findings["doc_inventory_count"] = doc_inventory_count

        if "document_status" in steps and scope_type == "document" and scope_id:
            t0 = time.perf_counter()
            try:
                with get_db_cursor(commit=False) as cur:
                    cur.execute(
                        """
                        SELECT d.id, d.filename, d.status as doc_status, d.doc_type,
                               e.id as extraction_id, e.invoice_number, e.invoice_date,
                               e.vendor_name, e.vendor_tax_id, e.total_amount, e.vat_amount,
                               r.reconcile_status
                        FROM documents d
                        LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                        LEFT JOIN reconciliations r ON d.id = r.document_id AND r.workspace_id = d.workspace_id
                        WHERE d.workspace_id = ? AND d.id = ? AND d.deleted_at IS NULL
                        LIMIT 1
                        """,
                        (workspace_id, scope_id),
                    )
                    doc_row = cur.fetchone()
                    doc_info = dict(doc_row) if doc_row else {}
                    failed_vals: List[Dict[str, Any]] = []
                    if doc_info.get("extraction_id"):
                        cur.execute(
                            """
                            SELECT rule_id, rule_name, status, message
                            FROM validations
                            WHERE extraction_id = ? AND status IN ('FAIL', 'WARNING', 'WARN', 'NEEDS_REVIEW')
                            ORDER BY rule_id ASC
                            """,
                            (doc_info["extraction_id"],),
                        )
                        failed_vals = [dict(v) for v in cur.fetchall()]

                rp_res = evaluate_workspace_same_day_non_cash(workspace_id, scope_id) if doc_info else {}
                findings["document_detail"] = doc_info
                findings["document_validations"] = failed_vals
                findings["document_rule_pack"] = rp_res
                if doc_info:
                    inv_no = doc_info.get("invoice_number") or doc_info.get("filename") or "HĐ"
                    citations.append({
                        "workspace_id": workspace_id,
                        "document_id": scope_id,
                        "invoice_number": inv_no,
                        "page": 1,
                        "field": "status",
                        "label": f"HĐ #{inv_no} ({doc_info.get('doc_status', 'draft')})",
                    })
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="document_status",
                    status="ok",
                    started_at=t0,
                    summary=f"doc={scope_id}, validations={len(failed_vals)}, rule={rp_res.get('status', 'N/A')}",
                )
            except Exception as exc:
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="document_status",
                    status="error",
                    started_at=t0,
                    summary=str(exc),
                )

        if "spending" in steps:
            t0 = time.perf_counter()
            try:
                month_arg = None
                year_arg = None
                if scope_type != "document" and period_key:
                    m_explicit = re.search(r"(?:tháng|kỳ|20\d{2}-)", (state.get("user_prompt") or "").lower())
                    if m_explicit:
                        year_arg = int(period_key[:4])
                        month_arg = int(period_key[5:7])
                sp_res = AnalyticsTools.get_total_expense(
                    workspace_id,
                    month=month_arg,
                    year=year_arg,
                    folder_id=scope_id if scope_type == "folder" else None,
                    document_id=scope_id if scope_type == "document" else None,
                )
                invoice_count = int(sp_res.get("document_count") or sp_res.get("invoice_count") or 0)
                findings["spending"] = {
                    "invoice_count": invoice_count,
                    "total_amount": sp_res.get("total_amount", 0.0),
                    "total_vat": sp_res.get("total_vat", 0.0),
                    "total_net": sp_res.get("total_net", 0.0),
                }
                citations.extend(sp_res.get("citations") or [])
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="AnalyticsTools.get_total_expense",
                    status="ok",
                    started_at=t0,
                    summary=f"invoices={invoice_count}, total={_format_vnd(sp_res.get('total_amount', 0.0))}",
                )
            except Exception as exc:
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="AnalyticsTools.get_total_expense",
                    status="error",
                    started_at=t0,
                    summary=str(exc),
                )

        if "non_cash_tax" in steps and scope_type != "document":
            t0 = time.perf_counter()
            try:
                nc_res = AnalyticsTools.get_non_cash_required_invoices(workspace_id)
                items = nc_res.get("items") or []
                flagged = [
                    it for it in items
                    if it.get("rule_status") != "PASS" or not it.get("non_cash_verified")
                ]
                findings["non_cash_tax"] = {
                    "total_required": len(items),
                    "risk_count": len(flagged),
                    "items": flagged[:15],
                }
                citations.extend((nc_res.get("citations") or [])[:5])
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="AnalyticsTools.get_non_cash_required_invoices",
                    status="ok",
                    started_at=t0,
                    summary=f"required={len(items)}, unverified_or_review={len(flagged)}",
                )
            except Exception as exc:
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="AnalyticsTools.get_non_cash_required_invoices",
                    status="error",
                    started_at=t0,
                    summary=str(exc),
                )

        if "unmatched_bank" in steps and scope_type != "document":
            t0 = time.perf_counter()
            try:
                um_res = AnalyticsTools.get_unmatched_invoices(workspace_id)
                findings["unmatched_bank"] = {
                    "count": um_res.get("count", 0),
                    "total_unmatched_amount": um_res.get("total_unmatched_amount", 0.0),
                }
                citations.extend((um_res.get("citations") or [])[:5])
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="AnalyticsTools.get_unmatched_invoices",
                    status="ok",
                    started_at=t0,
                    summary=f"unmatched={um_res.get('count', 0)}, amount={_format_vnd(um_res.get('total_unmatched_amount', 0.0))}",
                )
            except Exception as exc:
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="AnalyticsTools.get_unmatched_invoices",
                    status="error",
                    started_at=t0,
                    summary=str(exc),
                )

        if "expense_policy" in steps:
            t0 = time.perf_counter()
            try:
                if scope_type == "document" and scope_id:
                    target_docs = [{"id": scope_id}]
                else:
                    with get_db_cursor(commit=False) as cur:
                        cur.execute(
                            """
                            SELECT id, filename FROM documents
                            WHERE workspace_id = ? AND deleted_at IS NULL
                              AND COALESCE(doc_type, '') NOT IN ('bank_statement', 'docx_knowledge', 'pdf_knowledge')
                            ORDER BY created_at DESC
                            LIMIT 50
                            """,
                            (workspace_id,),
                        )
                        target_docs = [dict(r) for r in cur.fetchall()]

                policy_breaches: List[Dict[str, Any]] = []
                checked_docs = 0
                for d in target_docs:
                    ev = ExpensePolicyService.evaluate_document(workspace_id, d["id"])
                    checked_docs += 1
                    if int(ev.get("violation_count") or 0) > 0:
                        policy_breaches.append({
                            "document_id": d["id"],
                            "status": ev.get("status"),
                            "observed_amount_vnd": ev.get("observed_amount_vnd", 0.0),
                            "violations": ev.get("violations") or [],
                        })
                        first_v = (ev.get("violations") or [{}])[0]
                        citations.append({
                            "workspace_id": workspace_id,
                            "document_id": d["id"],
                            "invoice_number": d.get("filename") or d["id"],
                            "page": 1,
                            "field": "total_amount",
                            "label": f"Vi phạm hạn mức: {first_v.get('policy_code', 'POLICY')} ({_format_vnd(ev.get('observed_amount_vnd', 0))})",
                        })

                findings["expense_policy"] = {
                    "checked_documents": checked_docs,
                    "breach_count": len(policy_breaches),
                    "breaches": policy_breaches[:10],
                }
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="ExpensePolicyService.evaluate_document",
                    status="ok",
                    started_at=t0,
                    summary=f"checked={checked_docs}, breaches={len(policy_breaches)}",
                )
            except Exception as exc:
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="ExpensePolicyService.evaluate_document",
                    status="error",
                    started_at=t0,
                    summary=str(exc),
                )

        if "period_close" in steps and scope_type != "document" and period_key:
            t0 = time.perf_counter()
            try:
                pc = PeriodCloseService.build_checklist(workspace_id, period_key)
                findings["period_close"] = pc
                for it in (pc.get("items") or [])[:5]:
                    if it.get("document_id"):
                        citations.append({
                            "workspace_id": workspace_id,
                            "document_id": it["document_id"],
                            "invoice_number": it.get("filename") or it["document_id"],
                            "page": 1,
                            "field": "status",
                            "label": f"[{it.get('item_type')}] {it.get('filename')}",
                        })
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="PeriodCloseService.build_checklist",
                    status="ok",
                    started_at=t0,
                    summary=f"period={period_key}, total={pc.get('total_documents', 0)}, blocking={pc.get('blocking_count', 0)}, can_close={pc.get('can_close')}",
                )
            except Exception as exc:
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="PeriodCloseService.build_checklist",
                    status="error",
                    started_at=t0,
                    summary=str(exc),
                )

        if "legal_kb" in steps and scope_type != "document":
            t0 = time.perf_counter()
            try:
                from src.rag.kb_service import KBService

                store = LocalInvoiceVectorStore()
                KBService.ensure_statutory_chunks(workspace_id, store)
                hits = store.search(
                    workspace_id=workspace_id,
                    query=state.get("user_prompt") or "điều kiện khấu trừ thuế GTGT không dùng tiền mặt",
                    top_k=2,
                    chunk_type="legal_clause",
                )
                findings["legal_refs"] = [
                    {
                        "title": h.get("title"),
                        "law_code": (h.get("metadata") or {}).get("law_code", "Luật thuế"),
                        "effective_from": (h.get("metadata") or {}).get("effective_from", ""),
                    }
                    for h in hits
                ]
                for h in hits:
                    meta = h.get("metadata") or {}
                    citations.append({
                        "workspace_id": workspace_id,
                        "document_id": h["document_id"],
                        "invoice_number": meta.get("law_code", "Luật thuế"),
                        "page": 1,
                        "field": meta.get("field_ref", ""),
                        "label": f"Pháp điển: {h.get('title', 'Quy định thuế')}",
                        "similarity": h.get("score"),
                    })
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="KBService.legal_clause_search",
                    status="ok",
                    started_at=t0,
                    summary=f"legal_hits={len(hits)}",
                )
            except Exception as exc:
                _record_trace(
                    trace,
                    node="gather_evidence",
                    tool="KBService.legal_clause_search",
                    status="error",
                    started_at=t0,
                    summary=str(exc),
                )

        return {
            **state,
            "findings": findings,
            "citations": citations,
            "tool_trace": trace,
        }

    @staticmethod
    def critic_verify_node(state: AuditAgentState) -> AuditAgentState:
        t0 = time.perf_counter()
        workspace_id = state["workspace_id"]
        scope_type = state.get("scope_type") or "workspace"
        scope_id = state.get("scope_id")
        findings = dict(state.get("findings") or {})
        raw_citations = list(state.get("citations") or [])
        trace = list(state.get("tool_trace") or [])

        doc_inventory_count = int(findings.get("doc_inventory_count") or 0)
        period_docs = int(((findings.get("period_close") or {}).get("total_documents")) or 0)

        verified_citations: List[Dict[str, Any]] = []
        seen = set()
        for cit in raw_citations:
            if not isinstance(cit, dict):
                continue
            c_ws = cit.get("workspace_id") or workspace_id
            if c_ws != workspace_id:
                continue
            doc_id = str(cit.get("document_id") or "")
            if scope_type == "document":
                if not doc_id or doc_id != str(scope_id):
                    continue
            cit_copy = {**cit, "workspace_id": workspace_id}
            dedup_key = (doc_id, str(cit_copy.get("field") or ""), str(cit_copy.get("label") or ""))
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            verified_citations.append(redact_payload(cit_copy))

        answer = state.get("answer") or ""
        if scope_type == "document" and (doc_inventory_count == 0 or findings.get("document_not_found")):
            abstained = True
            abstain_reason = "DOCUMENT_NOT_FOUND_IN_WORKSPACE"
            verified_citations = []
            safe_findings = {"doc_inventory_count": 0}
            answer = redact_sensitive_text(
                "Không tìm thấy chứng từ hợp lệ thuộc phạm vi workspace hiện tại. "
                "Hệ thống từ chối suy diễn sang chứng từ khác để bảo toàn cô lập dữ liệu."
            )
        else:
            abstained = doc_inventory_count == 0 and period_docs == 0
            abstain_reason = "INSUFFICIENT_SOURCE_EVIDENCE" if abstained else None
            if abstained:
                verified_citations = []

            safe_findings = redact_payload(findings)
            if abstained:
                answer = redact_sensitive_text(
                    "Không đủ dữ liệu chứng từ hợp lệ trong phạm vi yêu cầu để lập báo cáo rà soát kiểm toán. "
                    "Vui lòng tải lên hóa đơn hoặc chứng từ trước khi chạy trợ lý kiểm toán."
                )

        tool_errors = redact_payload([
            step for step in trace
            if step.get("node") == "gather_evidence" and step.get("status") == "error"
        ])
        if tool_errors:
            safe_findings["tool_errors"] = tool_errors
            has_evidence = any(findings.get(key) for key in (
                "document_detail", "spending", "non_cash_tax", "unmatched_bank",
                "expense_policy", "period_close", "legal_refs",
            ))
            abstained = abstained or not has_evidence
            abstain_reason = "PARTIAL_TOOL_FAILURE"
            if abstained:
                verified_citations = []
                answer = _PARTIAL_TOOL_FAILURE_WARNING + "\n" + answer

        _record_trace(
            trace,
            node="critic_verify",
            tool="evidence_and_scope_guard",
            status="abstained" if abstained else ("degraded" if tool_errors else "ok"),
            started_at=t0,
            summary=f"citations={len(verified_citations)}, abstained={abstained}",
        )
        return {
            **state,
            "findings": safe_findings,
            "citations": verified_citations,
            "tool_trace": redact_payload(trace),
            "abstained": abstained,
            "abstain_reason": abstain_reason,
            "evidence_verified": not abstained and not tool_errors,
            "answer": answer,
        }

    @staticmethod
    def propose_actions_node(state: AuditAgentState) -> AuditAgentState:
        t0 = time.perf_counter()
        workspace_id = state["workspace_id"]
        scope_type = state.get("scope_type") or "workspace"
        scope_id = state.get("scope_id")
        findings = state.get("findings") or {}
        trace = list(state.get("tool_trace") or [])
        actions: List[Dict[str, Any]] = []

        if scope_type == "document" and scope_id:
            doc_detail = findings.get("document_detail") or {}
            doc_vals = findings.get("document_validations") or []
            rp = findings.get("document_rule_pack") or {}
            breaches = (findings.get("expense_policy") or {}).get("breaches") or []
            if doc_vals:
                actions.append({
                    "priority": "high",
                    "category": "VALIDATION",
                    "title": f"Kiểm tra {len(doc_vals)} cảnh báo/lỗi trên chứng từ #{doc_detail.get('invoice_number') or scope_id}",
                    "target_url": f"/workspaces/{workspace_id}/documents/{scope_id}/inspector",
                    "requires_human_approval": True,
                    "auto_executed": False,
                })
            if breaches:
                actions.append({
                    "priority": "high",
                    "category": "EXPENSE_POLICY",
                    "title": "Xử lý vi phạm hạn mức chi tiêu nội bộ (chỉ đạo kế toán trưởng xem xét)",
                    "target_url": f"/workspaces/{workspace_id}/documents/{scope_id}/inspector",
                    "requires_human_approval": True,
                    "auto_executed": False,
                })
            if rp.get("status") in ("WARNING", "NEEDS_REVIEW"):
                actions.append({
                    "priority": "medium",
                    "category": "STATUTORY_TAX",
                    "title": str(rp.get("message") or "Kiểm tra điều kiện thanh toán không dùng tiền mặt"),
                    "target_url": f"/workspaces/{workspace_id}/reconcile",
                    "requires_human_approval": True,
                    "auto_executed": False,
                })
            if doc_detail.get("doc_status") not in ("approved", "exported"):
                actions.append({
                    "priority": "medium",
                    "category": "REVIEW_APPROVAL",
                    "title": f"Kế toán trưởng rà soát và phê duyệt chứng từ (trạng thái hiện tại: {doc_detail.get('doc_status', 'needs_review')})",
                    "target_url": f"/workspaces/{workspace_id}/documents/{scope_id}/inspector",
                    "requires_human_approval": True,
                    "auto_executed": False,
                })
        else:
            pc = findings.get("period_close") or {}
            for it in (pc.get("items") or []):
                if it.get("item_type") == "FAILED_VALIDATION" and it.get("document_id"):
                    actions.append({
                        "priority": "high",
                        "category": "FAILED_VALIDATION",
                        "title": str(it.get("message") or "Sửa lỗi toán học / MST trước khi duyệt"),
                        "target_url": f"/workspaces/{workspace_id}/documents/{it['document_id']}/inspector",
                        "requires_human_approval": True,
                        "auto_executed": False,
                    })

            for br in (findings.get("expense_policy") or {}).get("breaches") or []:
                doc_id = br.get("document_id")
                first_v = (br.get("violations") or [{}])[0]
                actions.append({
                    "priority": "high",
                    "category": "EXPENSE_POLICY",
                    "title": f"Kiểm tra chi phí vượt hạn mức {first_v.get('policy_code', '')} ({_format_vnd(br.get('observed_amount_vnd', 0))})",
                    "target_url": f"/workspaces/{workspace_id}/documents/{doc_id}/inspector" if doc_id else f"/workspaces/{workspace_id}/explorer",
                    "requires_human_approval": True,
                    "auto_executed": False,
                })

            nc = findings.get("non_cash_tax") or {}
            if int(nc.get("risk_count") or 0) > 0:
                actions.append({
                    "priority": "medium",
                    "category": "STATUTORY_NON_CASH",
                    "title": f"Bổ sung/đối chiếu chứng từ không dùng tiền mặt cho {nc['risk_count']} hóa đơn theo Rule Pack 2026",
                    "target_url": f"/workspaces/{workspace_id}/reconcile",
                    "requires_human_approval": True,
                    "auto_executed": False,
                })

            um = findings.get("unmatched_bank") or {}
            if int(um.get("count") or 0) > 0:
                actions.append({
                    "priority": "medium",
                    "category": "BANK_RECONCILE",
                    "title": f"Đối soát sao kê cho {um['count']} hóa đơn chưa khớp ngân hàng ({_format_vnd(um.get('total_unmatched_amount', 0))})",
                    "target_url": f"/workspaces/{workspace_id}/reconcile",
                    "requires_human_approval": True,
                    "auto_executed": False,
                })

            if pc and not pc.get("can_close", True):
                actions.append({
                    "priority": "medium",
                    "category": "PERIOD_CLOSE",
                    "title": f"Hoàn tất {pc.get('blocking_count', 0)} đầu mục chặn trước khi kế toán trưởng khóa kỳ {pc.get('period_key', '')}",
                    "target_url": f"/workspaces/{workspace_id}/dashboard",
                    "requires_human_approval": True,
                    "auto_executed": False,
                })

        _record_trace(
            trace,
            node="propose_actions",
            tool="hitl_action_planner",
            status="ok",
            started_at=t0,
            summary=f"proposed_actions={len(actions)}",
        )
        return {
            **state,
            "action_items": redact_payload(actions[:12]),
            "tool_trace": redact_payload(trace),
        }

    @staticmethod
    def synthesize_brief_node(state: AuditAgentState) -> AuditAgentState:
        t0 = time.perf_counter()
        scope_type = state.get("scope_type") or "workspace"
        period_key = state.get("period_key") or ""
        findings = state.get("findings") or {}
        actions = state.get("action_items") or []
        trace = list(state.get("tool_trace") or [])

        lines: List[str] = []
        if findings.get("tool_errors"):
            lines.append(_PARTIAL_TOOL_FAILURE_WARNING + "\n")
        if scope_type == "document":
            doc = findings.get("document_detail") or {}
            inv_no = doc.get("invoice_number") or doc.get("filename") or state.get("scope_id")
            lines.append(f"### Báo cáo Rà soát Chứng từ #{inv_no}")
            lines.append(f"- **Phạm vi**: **{(findings.get('spending') or {}).get('invoice_count', 0)} chứng từ**.")
            lines.append(
                f"- **Trạng thái**: `{doc.get('doc_status', 'N/A')}` · **Tổng thanh toán**: **{_format_vnd(doc.get('total_amount') or 0)}** "
                f"(VAT: {_format_vnd(doc.get('vat_amount') or 0)}) · **Đối soát**: `{doc.get('reconcile_status') or 'unmatched'}`"
            )
            rp = findings.get("document_rule_pack") or {}
            if rp:
                lines.append(f"- **Rule Pack 2026**: `{rp.get('status', 'N/A')}` — {rp.get('message', '')}")
            breaches = (findings.get("expense_policy") or {}).get("breaches") or []
            if breaches:
                lines.append(f"- **Hạn mức nội bộ**: Phát hiện `{len(breaches)}` cảnh báo vượt hạn mức chi tiêu.")
        else:
            header_period = f" — Kỳ {period_key}" if period_key else ""
            lines.append(f"### Báo cáo Rà soát Kiểm toán Đa bước{header_period}")
            sp = findings.get("spending") or {}
            if sp:
                lines.append(
                    f"- **Tổng quan chi tiêu**: **{sp.get('invoice_count', 0)} chứng từ**, tổng thanh toán **{_format_vnd(sp.get('total_amount', 0))}** "
                    f"(VAT: **{_format_vnd(sp.get('total_vat', 0))}**)."
                )
            nc = findings.get("non_cash_tax") or {}
            if nc:
                lines.append(
                    f"- **Tuân thủ không dùng tiền mặt (Rule Pack 2026)**: {nc.get('total_required', 0)} hóa đơn thuộc diện kiểm tra, "
                    f"**{nc.get('risk_count', 0)} hóa đơn** đang cảnh báo hoặc cần bổ sung chứng từ CK."
                )
            um = findings.get("unmatched_bank") or {}
            if um:
                lines.append(
                    f"- **Đối soát ngân hàng**: **{um.get('count', 0)} hóa đơn** chưa khớp sao kê "
                    f"(tổng giá trị **{_format_vnd(um.get('total_unmatched_amount', 0))}**)."
                )
            ep = findings.get("expense_policy") or {}
            if ep:
                lines.append(
                    f"- **Hạn mức chi tiêu nội bộ**: Đã kiểm tra {ep.get('checked_documents', 0)} chứng từ, "
                    f"phát hiện **{ep.get('breach_count', 0)} trường hợp vượt hạn mức**."
                )
            pc = findings.get("period_close") or {}
            if pc:
                close_lbl = "Đủ điều kiện đóng kỳ" if pc.get("can_close") else f"Đang bị chặn ({pc.get('blocking_count', 0)} lỗi chặn, {pc.get('warning_count', 0)} cảnh báo)"
                lines.append(
                    f"- **Checklist khóa kỳ `{pc.get('period_key', period_key)}`**: {pc.get('total_documents', 0)} chứng từ — **{close_lbl}**."
                )

        if actions:
            lines.append("\n**Danh sách việc cần Kế toán rà soát & phê duyệt (Human-in-the-Loop):**")
            for idx, act in enumerate(actions, start=1):
                lines.append(f"{idx}. [{str(act.get('priority', 'medium')).upper()}] {act.get('title')}")
        else:
            lines.append("\nKhông phát hiện hạng mục rủi ro nổi bật nào trong phạm vi đã kiểm tra.")

        lines.append("\n_Lưu ý kiểm soát: Trợ lý vận hành ở chế độ chỉ đọc (read-only), không tự động phê duyệt chứng từ hay khóa kỳ kế toán._")
        answer_text = redact_sensitive_text("\n".join(lines))

        _record_trace(
            trace,
            node="synthesize_brief",
            tool="grounded_brief_formatter",
            status="ok",
            started_at=t0,
            summary=f"chars={len(answer_text)}, actions={len(actions)}",
        )
        return {
            **state,
            "answer": answer_text,
            "tool_trace": redact_payload(trace),
            "human_in_the_loop": True,
        }

    @classmethod
    def _build_langgraph_runner(cls) -> Optional[Tuple[Any, str]]:
        """Builds a compiled LangGraph StateGraph when `langgraph` is available; returns None otherwise."""
        try:
            from langgraph.graph import END, StateGraph  # type: ignore
        except ImportError:
            return None

        workflow = StateGraph(AuditAgentState)
        workflow.add_node("plan", cls.plan_node)
        workflow.add_node("gather_evidence", cls.gather_evidence_node)
        workflow.add_node("critic_verify", cls.critic_verify_node)
        workflow.add_node("propose_actions", cls.propose_actions_node)
        workflow.add_node("synthesize_brief", cls.synthesize_brief_node)

        workflow.set_entry_point("plan")
        workflow.add_edge("plan", "gather_evidence")
        workflow.add_edge("gather_evidence", "critic_verify")
        workflow.add_conditional_edges(
            "critic_verify",
            lambda st: "end" if st.get("abstained") else "continue",
            {"end": END, "continue": "propose_actions"},
        )
        workflow.add_edge("propose_actions", "synthesize_brief")
        workflow.add_edge("synthesize_brief", END)

        return workflow.compile(), "langgraph"

    @classmethod
    def run(
        cls,
        *,
        workspace_id: str,
        user_prompt: str,
        scope_type: str = "workspace",
        scope_id: Optional[str] = None,
        period_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Executes the 5-node read-only Agentic Audit workflow and returns grounded output + trace."""
        init_state: AuditAgentState = {
            "workspace_id": workspace_id,
            "user_prompt": user_prompt,
            "scope_type": scope_type or "workspace",
            "scope_id": scope_id,
            "period_key": period_key,
            "plan_steps": [],
            "tool_trace": [],
            "findings": {},
            "citations": [],
            "action_items": [],
            "abstained": False,
            "abstain_reason": None,
            "evidence_verified": False,
            "answer": "",
            "human_in_the_loop": True,
        }

        compiled = cls._build_langgraph_runner()
        if compiled is not None:
            runner, engine_name = compiled
            final_state = runner.invoke(init_state)
        else:
            engine_name = "deterministic_state_graph"
            state = cls.plan_node(init_state)
            state = cls.gather_evidence_node(state)
            state = cls.critic_verify_node(state)
            if not state.get("abstained"):
                state = cls.propose_actions_node(state)
                state = cls.synthesize_brief_node(state)
            final_state = state

        answer_text = redact_sensitive_text(str(final_state.get("answer") or ""))
        citations = [redact_payload(c) for c in (final_state.get("citations") or [])]
        action_items = redact_payload(final_state.get("action_items") or [])
        tool_trace = redact_payload(final_state.get("tool_trace") or [])
        findings = redact_payload(final_state.get("findings") or {})

        return {
            "answer": answer_text,
            "citations": citations,
            "citation_count": len(citations),
            "abstained": bool(final_state.get("abstained", False)),
            "abstain_reason": final_state.get("abstain_reason"),
            "evidence_verified": bool(final_state.get("evidence_verified", False)),
            "intent": "AGENTIC_AUDIT",
            "sub_type": "MULTI_STEP_AUDIT_GRAPH",
            "period_key": final_state.get("period_key"),
            "tool_trace": tool_trace,
            "action_items": action_items,
            "findings": findings,
            "graph_engine": engine_name,
            "human_in_the_loop": True,
        }
