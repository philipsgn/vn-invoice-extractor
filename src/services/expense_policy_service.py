# -*- coding: utf-8 -*-
"""
Expense Policy Service (P2.2a — Roadmap 2027)
=============================================
Manages internal workspace-scoped expense policies (spending caps, disallowed
categories, and chief-approval escalation rules).

Strictly separated from statutory Regulation-Aware Rule Pack 2026 (`src/rules/rule_pack.py`):
internal company policies NEVER override or suppress statutory VAT/CIT/e-invoice rules.
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import math
import re
from typing import Any, Dict, List, Optional
import uuid

from src.database import begin_write_lock, get_db_cursor
from src.rules.rule_pack import safe_vnd_decimal
from src.services.workspace_service import WorkspaceError, WorkspaceService
from src.utils.telemetry import emit_structured_event


class ExpensePolicyError(Exception):
    def __init__(self, message: str, code: str = "EXPENSE_POLICY_ERROR", status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


MAX_SAFE_VND = Decimal(2**53 - 1)


def _parse_non_negative_vnd(raw: Any, field_name: str = "max_amount_vnd") -> Optional[float]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ExpensePolicyError(f"Trường {field_name} không hợp lệ (boolean).", code="INVALID_AMOUNT", status_code=400)

    try:
        if isinstance(raw, float):
            if not math.isfinite(raw):
                raise ExpensePolicyError(f"Trường {field_name} phải là số hữu hạn.", code="INVALID_AMOUNT", status_code=400)
            dec = Decimal(str(raw))
        elif isinstance(raw, int):
            dec = Decimal(raw)
        elif isinstance(raw, Decimal):
            if not raw.is_finite():
                raise ExpensePolicyError(f"Trường {field_name} phải là số hữu hạn.", code="INVALID_AMOUNT", status_code=400)
            dec = raw
        elif isinstance(raw, str):
            cleaned = raw.strip()
            for token in ("đ", "₫", "VND", "vnd", "VNĐ"):
                cleaned = cleaned.replace(token, "")
            cleaned = cleaned.strip()
            if not cleaned or not re.search(r"\d", cleaned):
                raise ExpensePolicyError(f"Trường {field_name} không phải số hợp lệ.", code="INVALID_AMOUNT", status_code=400)
            if not re.fullmatch(r"[0-9.,\s]+", cleaned):
                raise ExpensePolicyError(f"Trường {field_name} không hợp lệ hoặc âm.", code="INVALID_AMOUNT", status_code=400)
            digits_only = re.sub(r"\D", "", cleaned)
            if len(digits_only) > 20:
                raise ExpensePolicyError(f"Trường {field_name} vượt quá giới hạn tối đa cho phép.", code="INVALID_AMOUNT", status_code=400)
            dec = safe_vnd_decimal(cleaned.replace(" ", ""))
        else:
            raise ExpensePolicyError(f"Trường {field_name} không phải kiểu số hợp lệ.", code="INVALID_AMOUNT", status_code=400)

        if not dec.is_finite() or dec < 0:
            raise ExpensePolicyError(f"Trường {field_name} không được âm.", code="INVALID_AMOUNT", status_code=400)
        if dec > MAX_SAFE_VND:
            raise ExpensePolicyError(f"Trường {field_name} vượt quá giới hạn tối đa cho phép.", code="INVALID_AMOUNT", status_code=400)

        out = float(dec.quantize(Decimal("1")))
        if not math.isfinite(out):
            raise ExpensePolicyError(f"Trường {field_name} vượt quá giới hạn số hữu hạn.", code="INVALID_AMOUNT", status_code=400)
        return out
    except ExpensePolicyError:
        raise
    except (InvalidOperation, OverflowError, ValueError) as exc:
        raise ExpensePolicyError(f"Trường {field_name} không hợp lệ.", code="INVALID_AMOUNT", status_code=400) from exc


class ExpensePolicyService:
    ALLOWED_ACTIONS = {"warn", "require_chief_approval", "disallow"}

    @staticmethod
    def _enforce_role(workspace_id: str, actor_user_id: str, min_role: str) -> None:
        try:
            WorkspaceService.enforce_access(workspace_id, actor_user_id, min_role)
        except WorkspaceError as we:
            raise ExpensePolicyError(str(we), code="FORBIDDEN", status_code=403) from we

    @classmethod
    def upsert_policy(
        cls,
        workspace_id: str,
        actor_user_id: str,
        *,
        policy_code: str,
        policy_name: str,
        category_keyword: str = "",
        max_amount_vnd: Any = None,
        action_on_exceed: str = "require_chief_approval",
        is_active: bool = True,
        request_id: str = "",
    ) -> Dict[str, Any]:
        """Creates or updates a workspace-scoped internal expense policy (chief+ RBAC required)."""
        cls._enforce_role(workspace_id, actor_user_id, "chief")

        code = str(policy_code or "").strip().upper()
        name = str(policy_name or "").strip()
        keyword = str(category_keyword or "").strip()
        action = str(action_on_exceed or "require_chief_approval").strip().lower()

        if not code or not re.fullmatch(r"[A-Z0-9_\-]{2,64}", code):
            raise ExpensePolicyError(
                "Mã quy định (policy_code) chỉ gồm A-Z, 0-9, '_' hoặc '-', dài 2-64 ký tự.",
                code="INVALID_POLICY_CODE",
                status_code=400,
            )
        if not name:
            raise ExpensePolicyError("Tên quy định (policy_name) không được để trống.", code="INVALID_POLICY_NAME", status_code=400)
        if action not in cls.ALLOWED_ACTIONS:
            raise ExpensePolicyError(
                f"action_on_exceed phải là một trong {sorted(cls.ALLOWED_ACTIONS)}.",
                code="INVALID_ACTION",
                status_code=400,
            )
        if not isinstance(is_active, bool):
            raise ExpensePolicyError("is_active phải là boolean.", code="INVALID_ACTIVE_FLAG", status_code=400)

        cap_val = _parse_non_negative_vnd(max_amount_vnd, "max_amount_vnd")
        if action != "disallow" and cap_val is None:
            raise ExpensePolicyError(
                "Quy định warn / require_chief_approval bắt buộc có hạn mức max_amount_vnd.",
                code="MISSING_MAX_AMOUNT",
                status_code=400,
            )

        now_ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        active_int = 1 if is_active else 0

        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"policy:{workspace_id}")
            cur.execute(
                """
                SELECT id, policy_name, category_keyword, max_amount_vnd, action_on_exceed, is_active
                FROM workspace_expense_policies
                WHERE workspace_id = ? AND policy_code = ?
                """,
                (workspace_id, code),
            )
            existing = cur.fetchone()
            created = existing is None
            policy_id = existing["id"] if existing else f"pol_{uuid.uuid4().hex[:12]}"

            cur.execute(
                """
                INSERT INTO workspace_expense_policies (
                    id, workspace_id, policy_code, policy_name, category_keyword,
                    max_amount_vnd, action_on_exceed, is_active, updated_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_id, policy_code) DO UPDATE SET
                    policy_name = excluded.policy_name,
                    category_keyword = excluded.category_keyword,
                    max_amount_vnd = excluded.max_amount_vnd,
                    action_on_exceed = excluded.action_on_exceed,
                    is_active = excluded.is_active,
                    updated_by = excluded.updated_by,
                    updated_at = excluded.updated_at
                """,
                (
                    policy_id,
                    workspace_id,
                    code,
                    name,
                    keyword,
                    cap_val,
                    action,
                    active_int,
                    actor_user_id,
                    now_ts,
                ),
            )

            audit_diff = {
                "policy_code": code,
                "policy_name": name,
                "category_keyword": keyword,
                "max_amount_vnd": cap_val,
                "action_on_exceed": action,
                "is_active": bool(is_active),
                "created": created,
                "before": dict(existing) if existing else None,
            }
            cur.execute(
                """
                INSERT INTO audit_log (
                    id, workspace_id, user_id, action, entity_type, entity_id, change_diff_json, ip_address
                ) VALUES (?, ?, ?, 'EXPENSE_POLICY_UPSERTED', 'workspace_expense_policy', ?, ?, '')
                """,
                (
                    f"aud_{uuid.uuid4().hex[:12]}",
                    workspace_id,
                    actor_user_id,
                    policy_id,
                    json.dumps(audit_diff, ensure_ascii=False),
                ),
            )

        emit_structured_event(
            "expense_policy.upserted",
            request_id=request_id,
            workspace_id=workspace_id,
            payload={
                "policy_id": policy_id,
                "policy_code": code,
                "action_on_exceed": action,
                "max_amount_vnd": cap_val,
                "is_active": bool(is_active),
            },
        )

        return {
            "id": policy_id,
            "workspace_id": workspace_id,
            "policy_code": code,
            "policy_name": name,
            "category_keyword": keyword,
            "max_amount_vnd": cap_val,
            "action_on_exceed": action,
            "is_active": bool(is_active),
            "updated_by": actor_user_id,
            "updated_at": now_ts,
            "created": created,
            "policy_layer": "internal_expense_policy",
            "statutory_override_allowed": False,
        }

    @classmethod
    def list_policies(cls, workspace_id: str, active_only: bool = True) -> List[Dict[str, Any]]:
        """Lists expense policies strictly within a single workspace."""
        sql = """
            SELECT id, workspace_id, policy_code, policy_name, category_keyword,
                   max_amount_vnd, action_on_exceed, is_active, updated_by, updated_at
            FROM workspace_expense_policies
            WHERE workspace_id = ?
        """
        params: List[Any] = [workspace_id]
        if active_only:
            sql += " AND is_active = 1"
        sql += " ORDER BY policy_code ASC"

        with get_db_cursor(commit=False) as cur:
            cur.execute(sql, tuple(params))
            rows = []
            for r in cur.fetchall():
                item = dict(r)
                item["is_active"] = bool(item["is_active"])
                item["updated_at"] = str(item["updated_at"])
                rows.append(item)
            return rows

    @classmethod
    def evaluate_document(cls, workspace_id: str, document_id: str) -> Dict[str, Any]:
        """
        Evaluates an invoice/document against workspace internal expense policies.
        Does NOT touch or override statutory Rule Pack 2026 evaluations.
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                """
                SELECT d.id as document_id, d.workspace_id, d.filename, d.status as doc_status,
                       e.id as extraction_id, e.invoice_number, e.vendor_name, e.total_amount
                FROM documents d
                LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.id = ? AND d.deleted_at IS NULL
                """,
                (workspace_id, document_id),
            )
            doc_row = cur.fetchone()
            if not doc_row:
                raise ExpensePolicyError(
                    "Không tìm thấy chứng từ trong workspace.",
                    code="NOT_FOUND",
                    status_code=404,
                )
            doc = dict(doc_row)

            ext_id = doc.get("extraction_id")
            item_descriptions: List[str] = []
            if ext_id:
                cur.execute(
                    "SELECT description FROM line_items WHERE extraction_id = ? ORDER BY line_no ASC",
                    (ext_id,),
                )
                item_descriptions = [str(r["description"] or "") for r in cur.fetchall()]

            cur.execute(
                """
                SELECT id, policy_code, policy_name, category_keyword, max_amount_vnd, action_on_exceed
                FROM workspace_expense_policies
                WHERE workspace_id = ? AND is_active = 1
                ORDER BY policy_code ASC
                """,
                (workspace_id,),
            )
            policies = [dict(r) for r in cur.fetchall()]

        if not ext_id:
            return {
                "workspace_id": workspace_id,
                "document_id": document_id,
                "status": "NEEDS_EXTRACTION",
                "policy_layer": "internal_expense_policy",
                "statutory_override_allowed": False,
                "observed_amount_vnd": 0.0,
                "checked_policy_count": len(policies),
                "violation_count": 0,
                "violations": [],
            }

        observed_dec = safe_vnd_decimal(doc.get("total_amount"))
        searchable_text = " ".join([str(doc.get("vendor_name") or "")] + item_descriptions).lower()

        if not policies:
            return {
                "workspace_id": workspace_id,
                "document_id": document_id,
                "status": "NO_ACTIVE_POLICY",
                "policy_layer": "internal_expense_policy",
                "statutory_override_allowed": False,
                "observed_amount_vnd": float(observed_dec),
                "checked_policy_count": 0,
                "violation_count": 0,
                "violations": [],
            }

        violations: List[Dict[str, Any]] = []
        for pol in policies:
            keyword = str(pol.get("category_keyword") or "").strip().lower()
            if keyword and keyword not in searchable_text:
                continue

            action = str(pol.get("action_on_exceed") or "require_chief_approval").strip().lower()
            cap_raw = pol.get("max_amount_vnd")
            cap_dec = safe_vnd_decimal(cap_raw) if cap_raw is not None else None

            triggered = False
            if action == "disallow":
                if cap_dec is None or observed_dec > cap_dec:
                    triggered = True
            elif cap_dec is not None and observed_dec > cap_dec:
                triggered = True

            if triggered:
                cap_str = f"{int(cap_dec):,} VND" if cap_dec is not None else "0 VND"
                obs_str = f"{int(observed_dec):,} VND"
                if action == "disallow" and cap_dec is None:
                    reason = f"Hạng mục chi phí thuộc nhóm không được phép chi nội bộ ({pol['policy_name']})."
                else:
                    reason = f"Giá trị {obs_str} vượt hạn mức nội bộ {cap_str} ({pol['policy_name']})."
                violations.append({
                    "policy_id": pol["id"],
                    "policy_code": pol["policy_code"],
                    "policy_name": pol["policy_name"],
                    "category_keyword": pol.get("category_keyword") or "",
                    "max_amount_vnd": float(cap_dec) if cap_dec is not None else None,
                    "observed_amount_vnd": float(observed_dec),
                    "action_on_exceed": action,
                    "reason": reason,
                })

        actions_hit = {v["action_on_exceed"] for v in violations}
        if "disallow" in actions_hit:
            overall_status = "POLICY_DISALLOWED"
        elif "require_chief_approval" in actions_hit:
            overall_status = "REQUIRES_CHIEF_APPROVAL"
        elif "warn" in actions_hit:
            overall_status = "WARNING"
        else:
            overall_status = "PASS"

        return {
            "workspace_id": workspace_id,
            "document_id": document_id,
            "status": overall_status,
            "policy_layer": "internal_expense_policy",
            "statutory_override_allowed": False,
            "observed_amount_vnd": float(observed_dec),
            "checked_policy_count": len(policies),
            "violation_count": len(violations),
            "violations": violations,
        }
