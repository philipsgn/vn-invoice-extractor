# -*- coding: utf-8 -*-
"""
Period-Close Service (P2.1 — Roadmap 2027)
==========================================
Automates period-end close checklist generation from document approval state,
validations, and Rule Pack 2026 same-day/non-cash checks; provides atomic,
idempotent period closing inside a serialized write-lock transaction with
fail-closed error handling, immutable snapshot hashing, server-side RBAC,
audit trail, and rollback safety.
"""

from datetime import datetime
import hashlib
import json
import re
from typing import Any, Dict, List, Tuple
import uuid

from src.database import begin_write_lock, get_db_cursor
from src.rules.rule_pack import (
    evaluate_workspace_same_day_non_cash,
    load_workspace_non_cash_rows,
)
from src.services.workspace_service import WorkspaceError, WorkspaceService
from src.utils.telemetry import emit_structured_event

_PERIOD_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


class PeriodCloseError(Exception):
    def __init__(self, message: str, code: str = "PERIOD_CLOSE_ERROR", status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class PeriodCloseService:
    @staticmethod
    def _validate_period_key(period_key: str) -> str:
        pk = str(period_key or "").strip()
        if not _PERIOD_RE.match(pk):
            raise PeriodCloseError(
                "Kỳ kế toán phải có định dạng YYYY-MM (ví dụ 2026-11).",
                code="INVALID_PERIOD",
                status_code=400,
            )
        return pk

    @staticmethod
    def _period_bounds(period_key: str) -> Tuple[str, str]:
        year_str, month_str = period_key.split("-")
        year = int(year_str)
        month = int(month_str)
        next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
        return (
            f"{year:04d}-{month:02d}-01 00:00:00",
            f"{next_year:04d}-{next_month:02d}-01 00:00:00",
        )

    @classmethod
    def _build_checklist_with_cursor(cls, cur: Any, workspace_id: str, pk: str) -> Dict[str, Any]:
        start_ts, end_ts = cls._period_bounds(pk)
        cur.execute(
            "SELECT id, status FROM accounting_periods WHERE workspace_id = ? AND period_key = ?",
            (workspace_id, pk),
        )
        period_row = cur.fetchone()
        period_status = period_row["status"] if period_row else "open"

        cur.execute(
            """
            SELECT d.id, d.filename, d.status, d.doc_type,
                   e.id as extraction_id, e.invoice_date, e.total_amount
            FROM documents d
            LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
            WHERE d.workspace_id = ? AND d.deleted_at IS NULL
              AND d.doc_type != 'bank_statement'
              AND (
                  e.invoice_date LIKE ?
                  OR e.invoice_date LIKE ?
                  OR (e.invoice_date IS NULL AND d.created_at >= ? AND d.created_at < ?)
              )
            ORDER BY d.created_at ASC, d.id ASC
            """,
            # invoice_date is TEXT on both backends. Keep legacy OCR dates
            # visible without casting malformed values or rewriting evidence.
            (workspace_id, f"{pk}%", f"%/{pk[5:7]}/{pk[:4]}", start_ts, end_ts),
        )
        docs = [dict(r) for r in cur.fetchall()]

        ext_ids = [d["extraction_id"] for d in docs if d.get("extraction_id")]
        failed_vals_by_ext: Dict[str, List[Dict[str, Any]]] = {}
        if ext_ids:
            ph = ",".join(["?"] * len(ext_ids))
            cur.execute(
                f"""
                SELECT extraction_id, rule_id, rule_name, message
                FROM validations
                WHERE extraction_id IN ({ph}) AND status = 'FAIL'
                """,
                tuple(ext_ids),
            )
            for v in cur.fetchall():
                failed_vals_by_ext.setdefault(v["extraction_id"], []).append(dict(v))

        ws_rows = load_workspace_non_cash_rows(cur, workspace_id)

        items: List[Dict[str, Any]] = []
        for doc in docs:
            doc_id = doc["id"]
            if doc["status"] not in ("approved", "exported"):
                items.append({
                    "document_id": doc_id,
                    "filename": doc["filename"],
                    "item_type": "UNAPPROVED_DOCUMENT",
                    "severity": "blocking",
                    "status": "open",
                    "message": f"Chứng từ '{doc['filename']}' ở trạng thái '{doc['status']}', chưa được duyệt.",
                })

            eid = doc.get("extraction_id")
            for fv in failed_vals_by_ext.get(eid, []):
                items.append({
                    "document_id": doc_id,
                    "filename": doc["filename"],
                    "item_type": "FAILED_VALIDATION",
                    "severity": "blocking",
                    "status": "open",
                    "message": f"{fv['rule_id']}: {fv['message']}",
                })

            if doc.get("invoice_date"):
                try:
                    rp_res = evaluate_workspace_same_day_non_cash(workspace_id, doc_id, _rows=ws_rows)
                    if rp_res.get("status") in ("WARNING", "NEEDS_REVIEW"):
                        items.append({
                            "document_id": doc_id,
                            "filename": doc["filename"],
                            "item_type": f"RULE_PACK_{rp_res.get('status')}",
                            "severity": "warning",
                            "status": "open",
                            "message": str(rp_res.get("message") or ""),
                        })
                except Exception as exc:
                    # Fail-closed: Rule Pack evaluation errors must block period closing
                    items.append({
                        "document_id": doc_id,
                        "filename": doc["filename"],
                        "item_type": "RULE_PACK_ERROR",
                        "severity": "blocking",
                        "status": "open",
                        "message": f"Lỗi đánh giá Rule Pack 2026 cho '{doc['filename']}': {exc}",
                    })

        blocking_count = sum(1 for it in items if it["severity"] == "blocking")
        warning_count = sum(1 for it in items if it["severity"] == "warning")

        return {
            "workspace_id": workspace_id,
            "period_key": pk,
            "period_status": period_status,
            "total_documents": len(docs),
            "blocking_count": blocking_count,
            "warning_count": warning_count,
            "can_close": blocking_count == 0,
            "items": items,
        }

    @classmethod
    def build_checklist(cls, workspace_id: str, period_key: str) -> Dict[str, Any]:
        """Builds a period-close checklist strictly scoped to `workspace_id` and `period_key`."""
        pk = cls._validate_period_key(period_key)
        with get_db_cursor(commit=False) as cur:
            return cls._build_checklist_with_cursor(cur, workspace_id, pk)

    @classmethod
    def close_period(
        cls,
        *,
        workspace_id: str,
        period_key: str,
        user_id: str,
        idempotency_key: str,
        request_id: str = "",
    ) -> Dict[str, Any]:
        """Atomically and idempotently closes an accounting period (`chief+` required)."""
        pk = cls._validate_period_key(period_key)
        idem = str(idempotency_key or "").strip()
        if not idem:
            raise PeriodCloseError("Thiếu idempotency_key cho thao tác khóa kỳ.", code="INVALID_PARAMS", status_code=400)

        try:
            ws = WorkspaceService.enforce_access(workspace_id, user_id, "chief")
        except WorkspaceError as we:
            raise PeriodCloseError(str(we), code="FORBIDDEN", status_code=403) from we

        now_ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"period:{workspace_id}:{pk}")

            # 1. Check idempotency inside write lock and return honest current_period_status
            cur.execute(
                """
                SELECT s.id, s.period_id, s.snapshot_hash, s.summary_json,
                       p.status AS current_period_status
                FROM period_close_snapshots s
                JOIN accounting_periods p ON p.id = s.period_id
                WHERE s.workspace_id = ? AND p.period_key = ? AND s.idempotency_key = ?
                """,
                (workspace_id, pk, idem),
            )
            dup_snap = cur.fetchone()
            if dup_snap:
                curr_status = dup_snap["current_period_status"]
                return {
                    "period_id": dup_snap["period_id"],
                    "period_key": pk,
                    "status": curr_status,
                    "current_period_status": curr_status,
                    "snapshot_status": "closed",
                    "snapshot_id": dup_snap["id"],
                    "snapshot_hash": dup_snap["snapshot_hash"],
                    "summary": json.loads(dup_snap["summary_json"]),
                    "idempotent_replay": True,
                }

            # 2. Evaluate checklist inside the SAME serialized write-lock transaction (prevents TOCTOU)
            checklist = cls._build_checklist_with_cursor(cur, workspace_id, pk)
            if not checklist["can_close"]:
                raise PeriodCloseError(
                    f"Không thể khóa kỳ {pk}: còn {checklist['blocking_count']} mục chặn (chưa duyệt, FAIL hoặc lỗi Rule Pack).",
                    code="PERIOD_BLOCKED",
                    status_code=400,
                )

            summary_payload = {
                "workspace_id": workspace_id,
                "period_key": pk,
                "total_documents": checklist["total_documents"],
                "blocking_count": checklist["blocking_count"],
                "warning_count": checklist["warning_count"],
                "closed_by": user_id,
            }
            summary_json = json.dumps(summary_payload, sort_keys=True, ensure_ascii=False)
            snapshot_hash = hashlib.sha256(summary_json.encode("utf-8")).hexdigest()

            cur.execute(
                "SELECT id FROM accounting_periods WHERE workspace_id = ? AND period_key = ?",
                (workspace_id, pk),
            )
            prow = cur.fetchone()
            period_id = prow["id"] if prow else f"per_{uuid.uuid4().hex[:12]}"

            cur.execute(
                """
                INSERT INTO accounting_periods (
                    id, workspace_id, period_key, status, closed_by, closed_at, updated_at
                ) VALUES (?, ?, ?, 'closed', ?, ?, ?)
                ON CONFLICT (workspace_id, period_key) DO UPDATE SET
                    status = 'closed',
                    closed_by = excluded.closed_by,
                    closed_at = excluded.closed_at,
                    updated_at = excluded.updated_at
                """,
                (period_id, workspace_id, pk, user_id, now_ts, now_ts),
            )

            snap_id = f"psnap_{uuid.uuid4().hex[:12]}"
            cls._insert_snapshot_record(
                cur,
                snap_id=snap_id,
                workspace_id=workspace_id,
                period_id=period_id,
                idempotency_key=idem,
                snapshot_hash=snapshot_hash,
                summary_json=summary_json,
                user_id=user_id,
                now_ts=now_ts,
            )

            cur.execute(
                "DELETE FROM period_close_items WHERE workspace_id = ? AND period_id = ?",
                (workspace_id, period_id),
            )
            for item in checklist["items"]:
                cur.execute(
                    """
                    INSERT INTO period_close_items (
                        id, workspace_id, period_id, document_id, item_type, severity, status, message
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"pci_{uuid.uuid4().hex[:12]}",
                        workspace_id,
                        period_id,
                        item["document_id"],
                        item["item_type"],
                        item["severity"],
                        item["status"],
                        item["message"],
                    ),
                )

            cur.execute(
                """
                INSERT INTO audit_log (
                    id, workspace_id, user_id, action, entity_type, entity_id, change_diff_json, ip_address
                ) VALUES (?, ?, ?, 'PERIOD_CLOSED', 'accounting_period', ?, ?, '')
                """,
                (
                    f"aud_{uuid.uuid4().hex[:12]}",
                    workspace_id,
                    user_id,
                    period_id,
                    json.dumps({
                        "period_key": pk,
                        "snapshot_id": snap_id,
                        "snapshot_hash": snapshot_hash,
                        "role": ws.get("role"),
                    }, ensure_ascii=False),
                ),
            )

        emit_structured_event(
            "period_closed",
            request_id=request_id or "internal",
            workspace_id=workspace_id,
            payload={"period_key": pk, "snapshot_id": snap_id, "warning_count": checklist["warning_count"]},
        )
        return {
            "period_id": period_id,
            "period_key": pk,
            "status": "closed",
            "current_period_status": "closed",
            "snapshot_status": "closed",
            "snapshot_id": snap_id,
            "snapshot_hash": snapshot_hash,
            "summary": summary_payload,
            "idempotent_replay": False,
        }

    @staticmethod
    def _insert_snapshot_record(
        cur,
        *,
        snap_id: str,
        workspace_id: str,
        period_id: str,
        idempotency_key: str,
        snapshot_hash: str,
        summary_json: str,
        user_id: str,
        now_ts: str,
    ) -> None:
        cur.execute(
            """
            INSERT INTO period_close_snapshots (
                id, workspace_id, period_id, idempotency_key, snapshot_hash, summary_json, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (snap_id, workspace_id, period_id, idempotency_key, snapshot_hash, summary_json, user_id, now_ts),
        )

    @classmethod
    def reopen_period(
        cls,
        *,
        workspace_id: str,
        period_key: str,
        user_id: str,
        reason: str,
        request_id: str = "",
    ) -> Dict[str, Any]:
        """Reopens a closed period (`chief+` required, mandatory reason + audit log)."""
        pk = cls._validate_period_key(period_key)
        clean_reason = str(reason or "").strip()
        if not clean_reason:
            raise PeriodCloseError("Bắt buộc nhập lý do khi mở lại kỳ kế toán.", code="INVALID_PARAMS", status_code=400)

        try:
            ws = WorkspaceService.enforce_access(workspace_id, user_id, "chief")
        except WorkspaceError as we:
            raise PeriodCloseError(str(we), code="FORBIDDEN", status_code=403) from we

        now_ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"period:{workspace_id}:{pk}")
            cur.execute(
                "SELECT id, status FROM accounting_periods WHERE workspace_id = ? AND period_key = ?",
                (workspace_id, pk),
            )
            prow = cur.fetchone()
            if not prow:
                raise PeriodCloseError(f"Chưa có bản ghi kỳ {pk} trong workspace.", code="NOT_FOUND", status_code=404)
            period_id = prow["id"]

            cur.execute(
                """
                UPDATE accounting_periods
                SET status = 'open', reopened_by = ?, reopened_at = ?, reopen_reason = ?, updated_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (user_id, now_ts, clean_reason, now_ts, period_id, workspace_id),
            )
            cur.execute(
                """
                INSERT INTO audit_log (
                    id, workspace_id, user_id, action, entity_type, entity_id, change_diff_json, ip_address
                ) VALUES (?, ?, ?, 'PERIOD_REOPENED', 'accounting_period', ?, ?, '')
                """,
                (
                    f"aud_{uuid.uuid4().hex[:12]}",
                    workspace_id,
                    user_id,
                    period_id,
                    json.dumps({
                        "period_key": pk,
                        "reason": clean_reason,
                        "role": ws.get("role"),
                    }, ensure_ascii=False),
                ),
            )

        emit_structured_event(
            "period_reopened",
            request_id=request_id or "internal",
            workspace_id=workspace_id,
            payload={"period_key": pk},
        )
        return {
            "period_id": period_id,
            "period_key": pk,
            "status": "open",
            "reopened_by": user_id,
            "reopen_reason": clean_reason,
        }
