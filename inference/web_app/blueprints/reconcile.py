# -*- coding: utf-8 -*-
"""
Reconciliation Blueprint - 3-Layer Reconciliation REST API:
- Layer 1: Internal invoice rule checks (Math, MST, VAT 0%, TT219 threshold)
- Layer 2: Exact & near-duplicate detection
- Layer 3: Bank statement matching, manual matching, accounting journal suggestions
"""
import json
import uuid
from flask import Blueprint, request, jsonify, g
from src.database import get_db_cursor
from src.services.workspace_service import WorkspaceService, WorkspaceError
from src.reconcile.bank_matcher import BankMatcher
from src.reconcile.quote_comparator import QuoteComparator, QuoteError
from src.reconcile.three_way_matcher import ThreeWayMatcher
from src.rules.rule_pack import evaluate_workspace_same_day_non_cash_batch

reconcile_bp = Blueprint("reconcile_bp", __name__)

@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile", methods=["GET"])
def list_reconciliations(workspace_id):
    """Lists all invoices in workspace with their 3-layer reconciliation details."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    filter_status = request.args.get("status")
    
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        
        query = """
            SELECT d.id as document_id, d.filename, d.status as doc_status, d.created_at as uploaded_at,
                   e.id as extraction_id, e.invoice_number, e.invoice_date, e.vendor_name,
                   e.vendor_tax_id, e.net_amount, e.vat_amount, e.total_amount, e.vat_rate,
                   r.id as rec_id, r.reconcile_status, r.match_score, r.bank_transaction_id,
                   r.bank_ref, r.bank_date, r.bank_amount, r.accounting_debit, r.accounting_credit,
                   r.accounting_note, r.is_tt219_cleared, r.notes as rec_notes
            FROM documents d
            JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
            LEFT JOIN reconciliations r ON d.id = r.document_id
            WHERE d.workspace_id = ? AND d.deleted_at IS NULL AND d.doc_type != 'bank_statement'
        """
        params = [workspace_id]
        
        if filter_status:
            if filter_status == "unmatched":
                query += " AND (r.reconcile_status = 'unmatched' OR r.reconcile_status IS NULL)"
            else:
                query += " AND r.reconcile_status = ?"
                params.append(filter_status)
                
        query += " ORDER BY d.created_at DESC"
        
        with get_db_cursor(commit=False) as cur:
            cur.execute(query, tuple(params))
            rows = [dict(r) for r in cur.fetchall()]
            extraction_ids = [item["extraction_id"] for item in rows if item.get("extraction_id")]
            validations_by_extraction = {eid: [] for eid in extraction_ids}
            if extraction_ids:
                placeholders = ",".join(["?"] * len(extraction_ids))
                cur.execute(f"""
                    SELECT v.extraction_id, v.rule_id, v.rule_name, v.category, v.status, v.message
                    FROM validations v
                    JOIN extractions e ON e.id = v.extraction_id
                    JOIN documents d ON d.id = e.document_id
                    WHERE d.workspace_id = ? AND v.extraction_id IN ({placeholders})
                """, tuple([workspace_id] + extraction_ids))
                for validation in cur.fetchall():
                    validations_by_extraction.setdefault(validation["extraction_id"], []).append({
                        key: validation[key] for key in ("rule_id", "rule_name", "category", "status", "message")
                    })

        rule_results = evaluate_workspace_same_day_non_cash_batch(
            workspace_id, [item["document_id"] for item in rows]
        )
        for item in rows:
            if not item.get("reconcile_status"):
                item["reconcile_status"] = "unmatched"
            if not item.get("accounting_debit"):
                item["accounting_debit"] = "642"
            rp_eval = rule_results.get(item["document_id"], {})
            item["rule_evaluation"] = rp_eval
            item["requires_non_cash"] = bool(rp_eval.get("requires_non_cash", False))
            item["non_cash_verified"] = bool(rp_eval.get("non_cash_verified", False))
            item["rule_threshold_vnd"] = rp_eval.get("threshold_vnd")
            item["rule_legal_basis"] = rp_eval.get("legal_basis", "")
            item["rule_status"] = rp_eval.get("status", "NEEDS_REVIEW")
            item["rule_trigger"] = rp_eval.get("trigger", "")
            if not item.get("accounting_credit"):
                item["accounting_credit"] = "112" if (item["requires_non_cash"] or item["reconcile_status"] in ("matched", "manual_matched")) else "111"
                
            item["validations"] = validations_by_extraction.get(item.get("extraction_id"), [])

        return jsonify({"success": True, "data": {"items": rows, "count": len(rows)}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/run", methods=["POST"])
def run_reconciliation(workspace_id):
    """Triggers 3-layer reconciliation for invoices in the workspace."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    target_doc_ids = data.get("document_ids")
    
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        
        with get_db_cursor(commit=False) as cur:
            if target_doc_ids and isinstance(target_doc_ids, list):
                placeholders = ",".join(["?"] * len(target_doc_ids))
                cur.execute(f"""
                    SELECT d.id FROM documents d
                    JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                    WHERE d.workspace_id = ? AND d.id IN ({placeholders}) AND d.deleted_at IS NULL AND d.doc_type != 'bank_statement'
                """, tuple([workspace_id] + target_doc_ids))
            else:
                cur.execute("""
                    SELECT d.id FROM documents d
                    JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                    WHERE d.workspace_id = ? AND d.deleted_at IS NULL AND d.doc_type != 'bank_statement'
                """, (workspace_id,))
            doc_rows = cur.fetchall()

        results = []
        for r in doc_rows:
            doc_id = r["id"]
            rec_res = BankMatcher.reconcile_invoice(workspace_id, doc_id, auto_commit=True)
            results.append(rec_res)
            
        return jsonify({
            "success": True,
            "data": {
                "processed_count": len(results),
                "results": results
            },
            "error": None
        })
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/import-bank-statement", methods=["POST"])
def import_bank_statement(workspace_id):
    """Uploads and ingests a bank statement Excel/CSV file with column mapping."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    if "file" not in request.files:
        return jsonify({"success": False, "data": None, "error": {"code": "NO_FILE", "message": "Chưa chọn tệp sao kê ngân hàng."}}), 400
        
    f = request.files["file"]
    mapping_str = request.form.get("column_mapping")
    column_mapping = json.loads(mapping_str) if mapping_str else None
    
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        file_bytes = f.read()
        res = BankMatcher.import_bank_statement(workspace_id, f.filename, file_bytes, column_mapping)
        
        # Automatically run matching for all pending invoices after new statement is imported
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT d.id FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.deleted_at IS NULL AND d.doc_type != 'bank_statement'
            """, (workspace_id,))
            invoices = cur.fetchall()
            
        for inv in invoices:
            BankMatcher.reconcile_invoice(workspace_id, inv["id"], auto_commit=True)
            
        return jsonify({"success": True, "data": res, "error": None}), 201
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/manual", methods=["POST"])
@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/match-manual", methods=["POST"])
def match_manual(workspace_id):
    """Manually links an invoice with a specific bank statement transaction."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    doc_id = data.get("document_id")
    tx_id = data.get("bank_transaction_id")
    notes = data.get("notes", "")
    
    if not doc_id or not tx_id:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Thiếu document_id hoặc bank_transaction_id."}}), 400
        
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        res = BankMatcher.match_manual(workspace_id, doc_id, tx_id, notes)
        return jsonify({"success": True, "data": res, "error": None})
    except ValueError as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_MATCH", "message": str(e)}}), 400
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/unmatch", methods=["POST"])
def unmatch(workspace_id):
    """Unlinks bank transaction association."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    doc_id = data.get("document_id")
    
    if not doc_id:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Thiếu document_id."}}), 400
        
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        ok = BankMatcher.unmatch(workspace_id, doc_id)
        return jsonify({"success": True, "data": {"unmatched": ok}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/<document_id>/accounting", methods=["PATCH"])
def update_accounting(workspace_id, document_id):
    """Updates double-entry accounting accounts (Debit / Credit / Note)."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    debit = data.get("debit", "642")
    credit = data.get("credit", "112")
    note = data.get("note", "")
    
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        ok = BankMatcher.update_accounting(workspace_id, document_id, debit, credit, note)
        return jsonify({"success": True, "data": {"updated": ok, "debit": debit, "credit": credit}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/bank-transactions", methods=["GET"])
def list_bank_transactions(workspace_id):
    """Lists bank statement transactions available in the workspace."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT * FROM bank_transactions
                WHERE workspace_id = ?
                ORDER BY transaction_date DESC, id DESC
            """, (workspace_id,))
            rows = [dict(r) for r in cur.fetchall()]
        return jsonify({"success": True, "data": {"items": rows, "count": len(rows)}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


def _req_id() -> str:
    return str(getattr(g, "request_id", None) or uuid.uuid4().hex[:12])


def _current_user_id() -> str:
    uid = getattr(g, "user_id", None)
    if not uid:
        raise PermissionError("Chưa xác thực phiên đăng nhập.")
    return uid


def _parse_json_body(required: bool = False):
    raw = request.get_data(as_text=True) or ""
    if not raw.strip():
        if required:
            raise ValueError("Payload JSON không được để trống.")
        return {}
    parsed = request.get_json(silent=True)
    if not isinstance(parsed, dict):
        raise ValueError("Dữ liệu gửi lên phải là JSON object hợp lệ.")
    return parsed


def _text_field(body, field, *, required=False):
    value = body.get(field)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f"{field} phải là chuỗi hợp lệ.")
    return value.strip()


@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/three-way", methods=["GET"])
def get_three_way_view(workspace_id):
    """Lists workspace invoices with 3-Way Match graph (PO <-> Invoice <-> Payments & Allocations)."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        data = ThreeWayMatcher.get_workspace_three_way_view(workspace_id)
        return jsonify({"success": True, "data": data, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHORIZED", "message": str(pe), "request_id": req_id}}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we), "request_id": req_id}}), 403
    except Exception:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể tải dữ liệu đối soát 3 bên.", "request_id": req_id}}), 500


@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/three-way/runs", methods=["POST"])
def run_three_way_match(workspace_id):
    """Triggers automated candidate discovery for 3-Way Match within workspace."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        body = _parse_json_body(required=False)
        target_ids = body.get("document_ids")
        if target_ids is not None:
            if not isinstance(target_ids, list) or not target_ids or not all(isinstance(x, str) and x.strip() for x in target_ids):
                raise ValueError("document_ids phải là danh sách chuỗi ID hợp lệ.")
            target_ids = [entry.strip() for entry in target_ids]
        res = ThreeWayMatcher.run_three_way_match(
            workspace_id,
            created_by=user_id,
            target_invoice_ids=target_ids,
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id}), 201
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHORIZED", "message": str(pe), "request_id": req_id}}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we), "request_id": req_id}}), 403
    except LookupError as le:
        return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": str(le), "request_id": req_id}}), 404
    except ValueError as ve:
        return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": str(ve), "request_id": req_id}}), 400
    except Exception:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể chạy đối soát 3 bên.", "request_id": req_id}}), 500


@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/three-way/links", methods=["POST"])
def create_three_way_link(workspace_id):
    """Creates manual PO<->Invoice link or Payment<->Invoice allocation."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        body = _parse_json_body(required=True)
        link_type = _text_field(body, "link_type", required=True)
        invoice_doc_id = _text_field(body, "invoice_document_id", required=True)

        confirm = body.get("confirm", True)
        if not isinstance(confirm, bool):
            raise ValueError("Trường confirm phải là boolean.")
        note = _text_field(body, "note")

        if link_type == "po_invoice":
            po_doc_id = _text_field(body, "po_document_id", required=True)
            res = ThreeWayMatcher.create_manual_po_link(
                workspace_id, invoice_doc_id, po_doc_id,
                user_id=user_id, confirm=confirm, note=note,
            )
            return jsonify({"success": True, "data": res, "error": None, "request_id": req_id}), 201

        if link_type == "invoice_payment":
            payment_kind = _text_field(body, "payment_kind", required=True)
            res = ThreeWayMatcher.create_manual_allocation(
                workspace_id,
                invoice_doc_id,
                payment_kind=payment_kind,
                bank_transaction_id=_text_field(body, "bank_transaction_id") or None,
                payment_document_id=_text_field(body, "payment_document_id") or None,
                allocated_amount_vnd=body.get("allocated_amount_vnd"),
                user_id=user_id,
                confirm=confirm,
                note=note,
            )
            return jsonify({"success": True, "data": res, "error": None, "request_id": req_id}), 201

        raise ValueError("link_type phải là 'po_invoice' hoặc 'invoice_payment'.")
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHORIZED", "message": str(pe), "request_id": req_id}}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we), "request_id": req_id}}), 403
    except LookupError as le:
        return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": str(le), "request_id": req_id}}), 404
    except ValueError as ve:
        return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": str(ve), "request_id": req_id}}), 400
    except Exception:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể tạo liên kết 3 bên.", "request_id": req_id}}), 500


@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/three-way/links/<link_id>/confirm", methods=["POST"])
def confirm_three_way_link(workspace_id, link_id):
    """Confirms (`reviewed`) a 3-Way Match link/allocation and recalculates Rule Pack 2026."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        body = _parse_json_body(required=False)
        res = ThreeWayMatcher.confirm_match_link(
            workspace_id,
            link_id,
            user_id=user_id,
            allocated_amount_vnd=body.get("allocated_amount_vnd"),
            note=_text_field(body, "note"),
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHORIZED", "message": str(pe), "request_id": req_id}}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we), "request_id": req_id}}), 403
    except LookupError as le:
        return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": str(le), "request_id": req_id}}), 404
    except ValueError as ve:
        return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": str(ve), "request_id": req_id}}), 400
    except Exception:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể xác nhận liên kết 3 bên.", "request_id": req_id}}), 500


@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/reconcile/three-way/links/<link_id>/void", methods=["POST"])
def void_three_way_link(workspace_id, link_id):
    """Reverses/voids a 3-Way Match link + frees allocated funds and recalculates Rule Pack 2026."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        body = _parse_json_body(required=False)
        res = ThreeWayMatcher.void_match_link(
            workspace_id,
            link_id,
            user_id=user_id,
            reason=_text_field(body, "reason"),
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHORIZED", "message": str(pe), "request_id": req_id}}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we), "request_id": req_id}}), 403
    except LookupError as le:
        return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": str(le), "request_id": req_id}}), 404
    except ValueError as ve:
        return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": str(ve), "request_id": req_id}}), 400
    except Exception:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể hủy liên kết 3 bên.", "request_id": req_id}}), 500


@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/quotes", methods=["POST"])
def create_purchase_quote(workspace_id):
    """Records a purchase quote (RFQ) within the workspace (requires accountant+)."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        body = _parse_json_body(required=True)
        res = QuoteComparator.add_quote(
            workspace_id,
            user_id,
            rfq_code=_text_field(body, "rfq_code", required=True),
            vendor_name=_text_field(body, "vendor_name", required=True),
            item_name=_text_field(body, "item_name", required=True),
            quantity=body.get("quantity", 1),
            unit_price_vnd=body.get("unit_price_vnd"),
            total_amount_vnd=body.get("total_amount_vnd"),
            vendor_tax_id=_text_field(body, "vendor_tax_id"),
            unit=_text_field(body, "unit"),
            quote_date=_text_field(body, "quote_date"),
            source_document_id=_text_field(body, "source_document_id") or None,
            notes=_text_field(body, "notes"),
            request_id=req_id,
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id}), 201
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHORIZED", "message": str(pe), "request_id": req_id}}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we), "request_id": req_id}}), 403
    except QuoteError as qe:
        return jsonify({"success": False, "data": None, "error": {"code": qe.code, "message": str(qe), "request_id": req_id}}), qe.status_code
    except ValueError as ve:
        return jsonify({"success": False, "data": None, "error": {"code": "BAD_REQUEST", "message": str(ve), "request_id": req_id}}), 400
    except Exception:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể lưu báo giá.", "request_id": req_id}}), 500


@reconcile_bp.route("/api/v1/workspaces/<workspace_id>/quotes/compare", methods=["GET"])
def compare_purchase_quotes(workspace_id):
    """Compares quotes for an RFQ and optionally flags invoice price variance (viewer+)."""
    req_id = _req_id()
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        rfq_code = str(request.args.get("rfq_code") or "").strip()
        invoice_doc_id = str(request.args.get("invoice_document_id") or "").strip() or None
        tol_raw = request.args.get("variance_tolerance_pct", "5.0")
        res = QuoteComparator.compare_rfq(
            workspace_id,
            rfq_code,
            invoice_document_id=invoice_doc_id,
            variance_tolerance_pct=tol_raw,
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": req_id})
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHORIZED", "message": str(pe), "request_id": req_id}}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we), "request_id": req_id}}), 403
    except QuoteError as qe:
        return jsonify({"success": False, "data": None, "error": {"code": qe.code, "message": str(qe), "request_id": req_id}}), qe.status_code
    except Exception:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể so sánh báo giá.", "request_id": req_id}}), 500
