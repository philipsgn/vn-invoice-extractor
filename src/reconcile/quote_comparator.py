# -*- coding: utf-8 -*-
"""
Purchase Quote Comparison Tool (P2.2b — Roadmap 2027)
=====================================================
Stores vendor purchase quotes (RFQ) strictly scoped by `workspace_id`,
ranks quotes by total/unit price, calculates vendor spread %, and compares
invoices against the lowest approved quote with explicit abstain/warning flags.
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import math
import re
from typing import Any, Dict, List, Optional
import uuid

from src.database import begin_write_lock, get_db_cursor
from src.rules.rule_pack import normalize_seller_mst, safe_vnd_decimal
from src.services.workspace_service import WorkspaceError, WorkspaceService
from src.utils.telemetry import emit_structured_event


class QuoteError(Exception):
    def __init__(self, message: str, code: str = "QUOTE_ERROR", status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


MAX_SAFE_VND = Decimal(2**53 - 1)
MAX_SAFE_QUANTITY = Decimal("1000000000")


def _parse_positive_decimal(raw: Any, field_name: str, *, quantize_vnd: bool = False) -> Decimal:
    if raw is None or raw == "" or isinstance(raw, bool):
        raise QuoteError(f"Trường {field_name} phải là số dương hợp lệ.", code="INVALID_NUMBER", status_code=400)
    upper = MAX_SAFE_VND if quantize_vnd else MAX_SAFE_QUANTITY
    try:
        if isinstance(raw, float):
            if not math.isfinite(raw) or raw <= 0:
                raise QuoteError(f"Trường {field_name} phải là số dương hữu hạn.", code="INVALID_NUMBER", status_code=400)
            dec = Decimal(str(raw))
        elif isinstance(raw, int):
            dec = Decimal(raw)
        elif isinstance(raw, Decimal):
            if not raw.is_finite() or raw <= 0:
                raise QuoteError(f"Trường {field_name} phải là số dương hữu hạn.", code="INVALID_NUMBER", status_code=400)
            dec = raw
        elif isinstance(raw, str):
            cleaned = raw.strip()
            if quantize_vnd:
                for token in ("đ", "₫", "VND", "vnd", "VNĐ"):
                    cleaned = cleaned.replace(token, "")
                cleaned = cleaned.strip()
            if not cleaned or not re.search(r"\d", cleaned) or not re.fullmatch(r"[0-9.,\s]+", cleaned):
                raise QuoteError(f"Trường {field_name} phải là số dương hợp lệ.", code="INVALID_NUMBER", status_code=400)
            digits_only = re.sub(r"\D", "", cleaned)
            if len(digits_only) > 20:
                raise QuoteError(f"Trường {field_name} vượt quá giới hạn tối đa cho phép.", code="INVALID_NUMBER", status_code=400)
            compact = cleaned.replace(" ", "")
            if quantize_vnd:
                dec = safe_vnd_decimal(compact)
            else:
                norm = compact.replace(",", ".") if "," in compact and "." not in compact else compact.replace(",", "")
                dec = Decimal(norm)
        else:
            raise QuoteError(f"Trường {field_name} phải là số dương hợp lệ.", code="INVALID_NUMBER", status_code=400)

        if not dec.is_finite() or dec <= 0:
            raise QuoteError(f"Trường {field_name} phải lớn hơn 0.", code="INVALID_NUMBER", status_code=400)
        if dec > upper:
            raise QuoteError(f"Trường {field_name} vượt quá giới hạn tối đa cho phép.", code="INVALID_NUMBER", status_code=400)
        if quantize_vnd:
            dec = dec.quantize(Decimal("1"))
        if not math.isfinite(float(dec)):
            raise QuoteError(f"Trường {field_name} vượt quá giới hạn số hữu hạn.", code="INVALID_NUMBER", status_code=400)
        return dec
    except QuoteError:
        raise
    except (InvalidOperation, OverflowError, ValueError) as exc:
        raise QuoteError(f"Trường {field_name} không phải số hợp lệ.", code="INVALID_NUMBER", status_code=400) from exc


def _parse_tolerance_pct(raw: Any) -> float:
    if isinstance(raw, bool):
        raise QuoteError("variance_tolerance_pct không hợp lệ.", code="INVALID_TOLERANCE", status_code=400)
    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise QuoteError("variance_tolerance_pct phải là số không âm.", code="INVALID_TOLERANCE", status_code=400) from exc
    if not math.isfinite(val) or val < 0 or val > 10000.0:
        raise QuoteError("variance_tolerance_pct phải nằm trong khoảng 0 - 10000.", code="INVALID_TOLERANCE", status_code=400)
    return val


class QuoteComparator:
    @staticmethod
    def _enforce_role(workspace_id: str, actor_user_id: str, min_role: str) -> None:
        try:
            WorkspaceService.enforce_access(workspace_id, actor_user_id, min_role)
        except WorkspaceError as we:
            raise QuoteError(str(we), code="FORBIDDEN", status_code=403) from we

    @classmethod
    def add_quote(
        cls,
        workspace_id: str,
        actor_user_id: str,
        *,
        rfq_code: str,
        vendor_name: str,
        item_name: str,
        quantity: Any = 1,
        unit_price_vnd: Any,
        total_amount_vnd: Any = None,
        vendor_tax_id: str = "",
        unit: str = "",
        quote_date: str = "",
        source_document_id: Optional[str] = None,
        notes: str = "",
        request_id: str = "",
    ) -> Dict[str, Any]:
        """Records a vendor quote for an RFQ within a workspace (requires accountant+ RBAC)."""
        cls._enforce_role(workspace_id, actor_user_id, "accountant")

        rfq = str(rfq_code or "").strip().upper()
        vendor = str(vendor_name or "").strip()
        item = str(item_name or "").strip()
        mst_raw = str(vendor_tax_id or "").strip()
        unit_str = str(unit or "").strip()
        qdate_str = str(quote_date or "").strip()
        notes_str = str(notes or "").strip()
        src_doc_id = str(source_document_id).strip() if source_document_id else None

        if not rfq:
            raise QuoteError("rfq_code không được để trống.", code="INVALID_RFQ", status_code=400)
        if not vendor:
            raise QuoteError("vendor_name không được để trống.", code="INVALID_VENDOR", status_code=400)
        if not item:
            raise QuoteError("item_name không được để trống.", code="INVALID_ITEM", status_code=400)

        qty_dec = _parse_positive_decimal(quantity, "quantity", quantize_vnd=False)
        unit_price_dec = _parse_positive_decimal(unit_price_vnd, "unit_price_vnd", quantize_vnd=True)
        # Validate the derived amount even when the caller supplies a total.
        raw_total = qty_dec * unit_price_dec
        if not raw_total.is_finite() or raw_total > MAX_SAFE_VND:
            raise QuoteError("total_amount_vnd vượt quá giới hạn tối đa cho phép.", code="INVALID_AMOUNT", status_code=400)
        if total_amount_vnd is None or total_amount_vnd == "":
            total_dec = raw_total.quantize(Decimal("1"))
        else:
            total_dec = _parse_positive_decimal(total_amount_vnd, "total_amount_vnd", quantize_vnd=True)

        if total_dec <= 0 or total_dec > MAX_SAFE_VND:
            raise QuoteError("total_amount_vnd không hợp lệ.", code="INVALID_AMOUNT", status_code=400)

        quote_id = f"pq_{uuid.uuid4().hex[:12]}"
        now_ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"quote:{workspace_id}")
            if src_doc_id:
                cur.execute(
                    "SELECT 1 FROM documents WHERE workspace_id = ? AND id = ? AND deleted_at IS NULL",
                    (workspace_id, src_doc_id),
                )
                if cur.fetchone() is None:
                    raise QuoteError(
                        "Không tìm thấy chứng từ báo giá nguồn trong workspace.",
                        code="NOT_FOUND",
                        status_code=404,
                    )

            cur.execute(
                """
                INSERT INTO purchase_quotes (
                    id, workspace_id, rfq_code, vendor_name, vendor_tax_id, item_name,
                    unit, quantity, unit_price_vnd, total_amount_vnd, quote_date,
                    source_document_id, notes, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    quote_id,
                    workspace_id,
                    rfq,
                    vendor,
                    mst_raw,
                    item,
                    unit_str,
                    float(qty_dec),
                    float(unit_price_dec),
                    float(total_dec),
                    qdate_str,
                    src_doc_id,
                    notes_str,
                    actor_user_id,
                    now_ts,
                ),
            )

            cur.execute(
                """
                INSERT INTO audit_log (
                    id, workspace_id, user_id, action, entity_type, entity_id, change_diff_json, ip_address
                ) VALUES (?, ?, ?, 'PURCHASE_QUOTE_CREATED', 'purchase_quote', ?, ?, '')
                """,
                (
                    f"aud_{uuid.uuid4().hex[:12]}",
                    workspace_id,
                    actor_user_id,
                    quote_id,
                    json.dumps(
                        {
                            "rfq_code": rfq,
                            "vendor_name": vendor,
                            "item_name": item,
                            "quantity": float(qty_dec),
                            "unit_price_vnd": float(unit_price_dec),
                            "total_amount_vnd": float(total_dec),
                        },
                        ensure_ascii=False,
                    ),
                ),
            )

        emit_structured_event(
            "purchase_quote.created",
            request_id=request_id,
            workspace_id=workspace_id,
            payload={
                "quote_id": quote_id,
                "rfq_code": rfq,
                "vendor_name": vendor,
                "vendor_tax_id": mst_raw,
                "total_amount_vnd": float(total_dec),
            },
        )

        return {
            "id": quote_id,
            "workspace_id": workspace_id,
            "rfq_code": rfq,
            "vendor_name": vendor,
            "vendor_tax_id": mst_raw,
            "item_name": item,
            "unit": unit_str,
            "quantity": float(qty_dec),
            "unit_price_vnd": float(unit_price_dec),
            "total_amount_vnd": float(total_dec),
            "quote_date": qdate_str,
            "source_document_id": src_doc_id,
            "notes": notes_str,
            "created_by": actor_user_id,
            "created_at": now_ts,
        }

    @classmethod
    def compare_rfq(
        cls,
        workspace_id: str,
        rfq_code: str,
        *,
        invoice_document_id: Optional[str] = None,
        variance_tolerance_pct: Any = 5.0,
    ) -> Dict[str, Any]:
        """Compares vendor quotes for an RFQ and optionally checks an invoice for price variance."""
        rfq = str(rfq_code or "").strip().upper()
        if not rfq:
            raise QuoteError("rfq_code không được để trống.", code="INVALID_RFQ", status_code=400)
        tolerance = _parse_tolerance_pct(variance_tolerance_pct)
        inv_doc_id = str(invoice_document_id).strip() if invoice_document_id else None

        with get_db_cursor(commit=False) as cur:
            inv_row: Optional[Dict[str, Any]] = None
            if inv_doc_id:
                cur.execute(
                    """
                    SELECT d.id, d.filename, e.id as extraction_id,
                           e.invoice_number, e.vendor_name, e.vendor_tax_id, e.total_amount
                    FROM documents d
                    LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                    WHERE d.workspace_id = ? AND d.id = ? AND d.deleted_at IS NULL
                    """,
                    (workspace_id, inv_doc_id),
                )
                fetched_inv = cur.fetchone()
                if not fetched_inv:
                    raise QuoteError(
                        "Không tìm thấy hóa đơn đối chiếu trong workspace.",
                        code="NOT_FOUND",
                        status_code=404,
                    )
                inv_row = dict(fetched_inv)

            cur.execute(
                """
                SELECT id, workspace_id, rfq_code, vendor_name, vendor_tax_id, item_name,
                       unit, quantity, unit_price_vnd, total_amount_vnd, quote_date,
                       source_document_id, notes, created_by, created_at
                FROM purchase_quotes
                WHERE workspace_id = ? AND rfq_code = ?
                ORDER BY total_amount_vnd ASC, unit_price_vnd ASC, id ASC
                """,
                (workspace_id, rfq),
            )
            quotes = [dict(r) for r in cur.fetchall()]

        if not quotes:
            return {
                "workspace_id": workspace_id,
                "rfq_code": rfq,
                "status": "ABSTAIN_NO_QUOTES",
                "quote_count": 0,
                "quotes": [],
                "lowest_quote": None,
                "spread_pct": 0.0,
                "invoice_comparison": None,
            }

        for idx, q in enumerate(quotes, start=1):
            q["rank"] = idx
            q["quantity"] = float(q["quantity"])
            q["unit_price_vnd"] = float(q["unit_price_vnd"])
            q["total_amount_vnd"] = float(q["total_amount_vnd"])
            q["created_at"] = str(q["created_at"])

        lowest_quote = quotes[0]
        lowest_total = Decimal(str(lowest_quote["total_amount_vnd"]))
        highest_total = max(Decimal(str(q["total_amount_vnd"])) for q in quotes)
        spread_pct = (
            round(float(((highest_total - lowest_total) / lowest_total) * Decimal("100")), 2)
            if lowest_total > 0
            else 0.0
        )

        invoice_comparison: Optional[Dict[str, Any]] = None
        overall_status = "COMPARED"
        if inv_row is not None:
            if inv_row.get("extraction_id") is None or inv_row.get("total_amount") is None:
                invoice_comparison = {
                    "document_id": inv_doc_id,
                    "invoice_number": inv_row.get("invoice_number"),
                    "variance_status": "ABSTAIN_MISSING_INVOICE_AMOUNT",
                    "flag": None,
                    "baseline_quote_id": lowest_quote["id"],
                    "baseline_amount_vnd": float(lowest_total),
                    "invoice_total_vnd": None,
                    "variance_vnd": None,
                    "variance_pct": None,
                    "tolerance_pct": tolerance,
                }
            else:
                inv_total_dec = safe_vnd_decimal(inv_row["total_amount"])
                inv_mst = normalize_seller_mst(inv_row.get("vendor_tax_id"))
                vendor_matched = next(
                    (
                        q
                        for q in quotes
                        if inv_mst and normalize_seller_mst(q.get("vendor_tax_id")) == inv_mst
                    ),
                    None,
                )

                variance_dec = inv_total_dec - lowest_total
                variance_pct = (
                    round(float((variance_dec / lowest_total) * Decimal("100")), 2)
                    if lowest_total > 0
                    else 0.0
                )
                exceeded = variance_pct > tolerance
                variance_status = "WARNING" if exceeded else "PASS"
                flag = "QUOTE_PRICE_VARIANCE" if exceeded else None
                if exceeded:
                    overall_status = "WARNING"

                invoice_comparison = {
                    "document_id": inv_doc_id,
                    "invoice_number": inv_row.get("invoice_number"),
                    "vendor_name": inv_row.get("vendor_name"),
                    "baseline_quote_id": lowest_quote["id"],
                    "baseline_vendor_name": lowest_quote["vendor_name"],
                    "baseline_amount_vnd": float(lowest_total),
                    "vendor_matched_quote_id": vendor_matched["id"] if vendor_matched else None,
                    "vendor_matched_amount_vnd": float(vendor_matched["total_amount_vnd"]) if vendor_matched else None,
                    "invoice_total_vnd": float(inv_total_dec),
                    "variance_vnd": float(variance_dec),
                    "variance_pct": variance_pct,
                    "tolerance_pct": tolerance,
                    "variance_status": variance_status,
                    "flag": flag,
                }

        return {
            "workspace_id": workspace_id,
            "rfq_code": rfq,
            "status": overall_status,
            "quote_count": len(quotes),
            "quotes": quotes,
            "lowest_quote": lowest_quote,
            "spread_pct": spread_pct,
            "invoice_comparison": invoice_comparison,
        }
