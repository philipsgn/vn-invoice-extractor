# -*- coding: utf-8 -*-
"""
Extractions Blueprint - Fetch extraction details, update fields with optimistic locking,
re-run rule engine realtime, and approve/reject reviews with RBAC.
"""
import json
import uuid
from flask import Blueprint, current_app, request, jsonify, g
from src.database import get_db_cursor
from src.services.workspace_service import WorkspaceService, WorkspaceError
from src.services.review_service import ReviewService, ReviewError
from src.verification.workslop_service import compute_document_page_count, safe_json_loads
from src.verification.source_snapshot import read_source_snapshot

extractions_bp = Blueprint("extractions_bp", __name__)


def _req_id() -> str:
    return getattr(g, "request_id", None) or f"req_{uuid.uuid4().hex[:10]}"


def _current_user_id() -> str:
    uid = getattr(g, "user_id", None)
    if not uid:
        raise PermissionError("Chưa xác thực phiên đăng nhập.")
    return uid


@extractions_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>/extraction", methods=["GET"])
def get_extraction(workspace_id, document_id):
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")

        requested_version = None
        if "version" in request.args:
            raw_ver = (request.args.get("version") or "").strip()
            if not raw_ver or not raw_ver.isascii() or not raw_ver.isdigit():
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_VERSION", "message": "Tham số version phải là số nguyên dương (>= 1)."},
                    "request_id": _req_id(),
                }), 400
            trimmed_ver = raw_ver.lstrip("0") or "0"
            if len(trimmed_ver) > 19:
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_VERSION", "message": "Tham số version phải là số nguyên dương hợp lệ (1..9223372036854775807)."},
                    "request_id": _req_id(),
                }), 400
            try:
                requested_version = int(trimmed_ver)
            except ValueError:
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_VERSION", "message": "Tham số version phải là số nguyên dương hợp lệ (1..9223372036854775807)."},
                    "request_id": _req_id(),
                }), 400
            if requested_version < 1 or requested_version > (1 << 63) - 1:
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_VERSION", "message": "Tham số version phải là số nguyên dương hợp lệ (1..9223372036854775807)."},
                    "request_id": _req_id(),
                }), 400
        is_locked_version = requested_version is not None

        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT id, workspace_id, filename, file_path, mime_type, doc_type, page_count, status
                FROM documents
                WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL
                LIMIT 1
            """, (document_id, workspace_id))
            doc_row = cur.fetchone()
            if not doc_row:
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "NOT_FOUND", "message": "Không tìm thấy tài liệu."},
                    "request_id": _req_id(),
                }), 404
            doc_dict = dict(doc_row)

            cur.execute("""
                SELECT COALESCE(MAX(CASE WHEN is_current = 1 THEN version END), MAX(version), 0) AS current_version
                FROM extractions
                WHERE document_id = ?
            """, (document_id,))
            cv_row = cur.fetchone()
            current_version = int((cv_row["current_version"] if cv_row else 0) or 0)

            frozen = None
            if requested_version is not None:
                frozen = read_source_snapshot(cur, workspace_id, document_id, requested_version)
                if frozen is not None:
                    ext_row = frozen["extraction"]
                else:
                    cur.execute("""
                        SELECT e.* FROM extractions e
                        WHERE e.document_id = ? AND e.version = ?
                        LIMIT 1
                    """, (document_id, requested_version))
                    ext_row = cur.fetchone()
                if not ext_row:
                    return jsonify({
                        "success": False,
                        "data": None,
                        "error": {
                            "code": "VERSION_NOT_FOUND",
                            "message": f"Không tìm thấy dữ liệu trích xuất ở phiên bản {requested_version}.",
                        },
                        "request_id": _req_id(),
                    }), 404
            else:
                cur.execute("""
                    SELECT e.* FROM extractions e
                    WHERE e.document_id = ? AND e.is_current = 1
                    LIMIT 1
                """, (document_id,))
                ext_row = cur.fetchone()
                if not ext_row:
                    return jsonify({
                        "success": False,
                        "data": None,
                        "error": {"code": "NOT_FOUND", "message": "Chưa có dữ liệu trích xuất."},
                        "request_id": _req_id(),
                    }), 404

            ext = dict(ext_row)
            ext["semantic_audit"] = safe_json_loads(ext.get("semantic_audit"), {}, dict)
            ext["confidence_summary"] = safe_json_loads(ext.get("confidence_summary"), {}, dict)

            parsed_raw_obj = safe_json_loads(ext.get("raw_json"), {}, dict)
            raw_eb = parsed_raw_obj.get("entities_bbox")
            ext["entities_bbox"] = raw_eb if isinstance(raw_eb, dict) else {}

            # Get line items
            if frozen is not None:
                items = frozen["line_items"]
            else:
                cur.execute("SELECT * FROM line_items WHERE extraction_id = ? ORDER BY line_no ASC", (ext["id"],))
                items = [dict(r) for r in cur.fetchall()]

            # Align entities_bbox.items strictly 1:1 with line_items count
            eb = ext.get("entities_bbox")
            if isinstance(eb, dict) and isinstance(eb.get("items"), list):
                raw_item_boxes = eb["items"]
                if len(raw_item_boxes) != len(items):
                    aligned_boxes = [raw_item_boxes[i] if i < len(raw_item_boxes) else None for i in range(len(items))]
                    eb["items"] = aligned_boxes
                for idx, it in enumerate(items):
                    if idx < len(eb["items"]):
                        it["bbox"] = eb["items"][idx]

            # Get validations
            if frozen is not None:
                validations = frozen["validations"]
            else:
                cur.execute("SELECT * FROM validations WHERE extraction_id = ?", (ext["id"],))
                validations = [dict(r) for r in cur.fetchall()]

            # Populate buyer_name, doc_category & 1-line Data Analyst summary
            sem = ext.get("semantic_audit") if isinstance(ext.get("semantic_audit"), dict) else {}
            buyer_obj = parsed_raw_obj.get("buyer") if isinstance(parsed_raw_obj.get("buyer"), dict) else {}
            buyer_raw = buyer_obj.get("name")
            buyer_name = buyer_raw.get("value", "") if isinstance(buyer_raw, dict) else (buyer_raw if isinstance(buyer_raw, str) else "")
            ext["buyer_name"] = sem.get("buyer_name") or buyer_name or ""
            ext["doc_category"] = sem.get("doc_category") or parsed_raw_obj.get("doc_category") or ext.get("invoice_type") or ""
            analyst_summary = sem.get("analyst_summary") or parsed_raw_obj.get("analyst_summary") or ""
            analyst_report = sem.get("analyst_report") or parsed_raw_obj.get("analyst_report")
            if not analyst_summary:
                try:
                    from src.rag.financial_analyst import generate_financial_audit_report
                    analyst_report = generate_financial_audit_report({
                        "invoice_type": ext.get("invoice_type") or "HOA_DON_BAN_HANG",
                        "invoice_number": ext.get("invoice_number") or "",
                        "invoice_date": ext.get("invoice_date") or "",
                        "vendor_name": ext.get("vendor_name") or "",
                        "vendor_tax_id": ext.get("vendor_tax_id") or "",
                        "buyer_name": ext["buyer_name"],
                        "net_amount": ext.get("net_amount") or 0,
                        "vat_amount": ext.get("vat_amount") or 0,
                        "total_amount": ext.get("total_amount") or 0,
                        "line_items": items,
                    })
                    analyst_summary = analyst_report.get("executive_summary", "")
                except Exception:
                    analyst_summary = ""
            ext["analyst_summary"] = analyst_summary

            page_count = compute_document_page_count(doc_dict, parsed_raw_obj)
            document_meta = {
                "id": doc_dict["id"],
                "filename": doc_dict.get("filename") or "",
                "mime_type": doc_dict.get("mime_type") or "",
                "doc_type": doc_dict.get("doc_type") or "",
                "page_count": page_count,
                "current_version": current_version if current_version > 0 else int(ext.get("version") or 1),
            }

            return jsonify({
                "success": True,
                "data": {
                    "extraction": ext,
                    "entities_bbox": ext.get("entities_bbox", {}),
                    "line_items": items,
                    "validations": validations,
                    "analyst_summary": analyst_summary,
                    "analyst_report": analyst_report or {},
                    "is_locked_version": is_locked_version,
                    "requested_version": requested_version,
                    "document": document_meta,
                },
                "error": None,
                "request_id": _req_id(),
            })
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": _req_id()}), 403
    except Exception:
        req_id = _req_id()
        current_app.logger.exception("Failed to load extraction (request_id=%s)", req_id)
        return jsonify({
            "success": False,
            "data": None,
            "error": {"code": "INTERNAL_ERROR", "message": "Không thể tải dữ liệu trích xuất."},
            "request_id": req_id,
        }), 500

@extractions_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>/extraction/field", methods=["PATCH"])
def update_field(workspace_id, document_id):
    """Updates field with Optimistic Locking version check."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    expected_version = data.get("version")
    field_name = data.get("field")
    new_value = data.get("value")
    correction_type = data.get("correction_type", "header")

    if expected_version is None or not field_name:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Thiếu version hoặc field name."}}), 400

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        res = ReviewService.update_field_optimistic(
            workspace_id=workspace_id,
            document_id=document_id,
            expected_version=int(expected_version),
            field_name=field_name,
            new_value=new_value,
            user_id=user_id,
            correction_type=correction_type
        )
        return jsonify({"success": True, "data": res, "error": None})
    except ReviewError as re:
        return jsonify({"success": False, "data": None, "error": {"code": "VERSION_MISMATCH" if re.status_code == 409 else "BAD_REQUEST", "message": str(re)}}), re.status_code
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@extractions_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>/review", methods=["POST"])
def review_document(workspace_id, document_id):
    """Approves or Rejects document. Requires 'chief' or 'admin' for approval."""
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    action = data.get("action", "").lower()
    comment = data.get("comment", "")
    raw_expected_ver = data.get("expected_version")
    expected_version = None
    if raw_expected_ver is not None and raw_expected_ver != "":
        try:
            expected_version = int(raw_expected_ver)
        except (TypeError, ValueError):
            return jsonify({"success": False, "data": None, "error": {"code": "INVALID_VERSION", "message": "expected_version không hợp lệ."}}), 400

    if action not in ("approve", "reject"):
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_ACTION", "message": "Action phải là 'approve' hoặc 'reject'."}}), 400

    try:
        ws = WorkspaceService.enforce_access(workspace_id, user_id, "auditor")
        user_role = ws["role"]
        res = ReviewService.review_document(
            workspace_id, document_id, action, comment, user_id, user_role, expected_version=expected_version
        )
        return jsonify({"success": True, "data": res, "error": None})
    except ReviewError as re:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN" if re.status_code == 403 else "BAD_REQUEST", "message": str(re)}}), re.status_code
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@extractions_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>/accounting-suggestion", methods=["GET"])
def get_accounting_suggestion(workspace_id, document_id):
    """Returns latest persisted Workspace CoA suggestion (viewer+ within same workspace)."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        from src.accounting.coa_suggester import WorkspaceCoASuggester
        suggestion = WorkspaceCoASuggester.get_latest_suggestion(workspace_id, document_id)
        return jsonify({
            "success": True,
            "data": {"suggestion": suggestion},
            "error": None,
            "request_id": _req_id(),
        })
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": _req_id()}), 403


@extractions_bp.route("/api/v1/workspaces/<workspace_id>/accounting-rules/approve", methods=["POST"])
def approve_accounting_rule(workspace_id):
    """Records a governed workspace CoA rule; authorization enforced server-side (`chief+`)."""
    try:
        user_id = _current_user_id()
        data = request.get_json() or {}
        from src.accounting.feedback_aggregator import FeedbackAggregator, FeedbackPermissionError
        res = FeedbackAggregator.record_approved_correction(
            workspace_id=workspace_id,
            vendor_tax_id=str(data.get("vendor_tax_id") or ""),
            item_keyword=str(data.get("item_keyword") or ""),
            debit_account=str(data.get("debit_account") or ""),
            credit_account=str(data.get("credit_account") or ""),
            approver_id=user_id,
        )
        return jsonify({"success": True, "data": res, "error": None, "request_id": _req_id()})
    except FeedbackPermissionError as fpe:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(fpe)}, "request_id": _req_id()}), 403
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except ValueError as ve:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": str(ve)}, "request_id": _req_id()}), 400
