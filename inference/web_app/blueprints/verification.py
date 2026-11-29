# -*- coding: utf-8 -*-
"""
Verification Blueprint — SP27AI28 Workslop Guard REST API (MVP 2A / ADR-031).
Endpoints:
- POST /api/v1/workspaces/<ws_id>/verification/runs
- GET  /api/v1/workspaces/<ws_id>/verification/runs
- GET  /api/v1/workspaces/<ws_id>/verification/runs/<run_id>
- POST /api/v1/workspaces/<ws_id>/verification/claims/<claim_id>/review
- POST /api/v1/workspaces/<ws_id>/verification/documents/<doc_id>/index
"""
import uuid
from flask import Blueprint, current_app, request, jsonify, g

from src.services.workspace_service import WorkspaceService, WorkspaceError
from src.verification.evidence_store import EvidenceStore
from src.verification.workslop_service import WorkslopVerificationService

verification_bp = Blueprint("verification_bp", __name__)


def _req_id() -> str:
    return getattr(g, "request_id", None) or f"req_{uuid.uuid4().hex[:10]}"


def _current_user_id() -> str:
    uid = getattr(g, "user_id", None)
    if not uid:
        raise PermissionError("Chưa xác thực phiên đăng nhập.")
    return uid


def _json_object(*, optional=False):
    if optional and not request.get_data(cache=True):
        return {}
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ValueError("Nội dung yêu cầu phải là đối tượng JSON.")
    return payload


def _bool_flag(payload, name, default=False):
    value = payload.get(name, default)
    if type(value) is not bool:
        raise ValueError(f"{name} phải là true hoặc false.")
    return value


def _internal_error():
    request_id = _req_id()
    current_app.logger.exception("Workslop Guard request failed (request_id=%s)", request_id)
    return jsonify({"success": False, "data": None, "error": "Không thể xử lý yêu cầu kiểm chứng.", "request_id": request_id}), 500


@verification_bp.route("/api/v1/workspaces/<workspace_id>/verification/runs", methods=["POST"])
def create_verification_run(workspace_id: str):
    """Creates (or replays idempotently) a Workslop Guard verification run."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        payload = _json_object()
        draft_doc_id = payload.get("draft_document_id")
        ref_doc_ids = payload.get("reference_document_ids")
        top_k = payload.get("top_k", 8)
        override = payload.get("draft_text_override")
        if not isinstance(draft_doc_id, str) or not draft_doc_id.strip() or len(draft_doc_id) > 128:
            return jsonify({"success": False, "data": None, "error": "Thiếu draft_document_id.", "request_id": _req_id()}), 400
        if (not isinstance(ref_doc_ids, list) or not 1 <= len(ref_doc_ids) <= 32
                or any(not isinstance(ref, str) or not ref.strip() or len(ref) > 128 for ref in ref_doc_ids)):
            raise ValueError("reference_document_ids phải chứa từ 1 đến 32 mã tài liệu hợp lệ.")
        if type(top_k) is not int or not 1 <= top_k <= 32:
            raise ValueError("top_k phải là số nguyên từ 1 đến 32.")
        if override is not None and (not isinstance(override, str) or len(override) > 100_000):
            raise ValueError("draft_text_override phải là văn bản tối đa 100.000 ký tự.")

        run_data = WorkslopVerificationService.run_verification(
            workspace_id=workspace_id,
            draft_document_id=draft_doc_id.strip(),
            reference_document_ids=[ref.strip() for ref in ref_doc_ids],
            created_by=user_id,
            draft_text_override=override,
            use_embedding_rrf=_bool_flag(payload, "use_embedding_rrf"),
            use_selective_nli=_bool_flag(payload, "use_selective_nli"),
            force_rerun=_bool_flag(payload, "force_rerun"),
            top_k=top_k,
        )
        status_code = 200 if run_data.get("idempotent_replay") else 201
        return jsonify({"success": True, "data": run_data, "error": None, "request_id": _req_id()}), status_code
    except PermissionError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 401
    except WorkspaceError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 403
    except LookupError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 404
    except ValueError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 400
    except Exception:
        return _internal_error()


@verification_bp.route("/api/v1/workspaces/<workspace_id>/verification/runs", methods=["GET"])
def list_verification_runs(workspace_id: str):
    """Lists verification runs in the workspace (tenant-locked)."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        draft_doc_id = request.args.get("draft_document_id")
        items = WorkslopVerificationService.list_runs(workspace_id, draft_document_id=draft_doc_id)
        return jsonify({"success": True, "data": {"items": items, "count": len(items)}, "error": None, "request_id": _req_id()}), 200
    except PermissionError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 401
    except WorkspaceError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 403
    except Exception:
        return _internal_error()


@verification_bp.route("/api/v1/workspaces/<workspace_id>/verification/runs/<run_id>", methods=["GET"])
def get_verification_run(workspace_id: str, run_id: str):
    """Fetches full details of one verification run (claims + grounded evidences)."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        run_data = WorkslopVerificationService.get_run(workspace_id, run_id)
        if not run_data:
            return jsonify({"success": False, "data": None, "error": "Không tìm thấy đợt kiểm chứng trong workspace này.", "request_id": _req_id()}), 404
        return jsonify({"success": True, "data": run_data, "error": None, "request_id": _req_id()}), 200
    except PermissionError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 401
    except WorkspaceError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 403
    except Exception:
        return _internal_error()


@verification_bp.route("/api/v1/workspaces/<workspace_id>/verification/runs/<run_id>/sources/<document_id>", methods=["GET"])
def get_verification_run_source(workspace_id: str, run_id: str, document_id: str):
    """Fetches a locked-version source snapshot (`draft` or `reference`) for a verification run."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        snapshot = WorkslopVerificationService.get_run_source_snapshot(workspace_id, run_id, document_id)
        return jsonify({"success": True, "data": snapshot, "error": None, "request_id": _req_id()}), 200
    except PermissionError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 401
    except WorkspaceError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 403
    except LookupError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 404
    except Exception:
        return _internal_error()


@verification_bp.route("/api/v1/workspaces/<workspace_id>/verification/claims/<claim_id>/review", methods=["POST"])
def review_verification_claim(workspace_id: str, claim_id: str):
    """Records reviewer feedback on a verified claim with audit trail."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        payload = _json_object()
        review_status = payload.get("review_status")
        review_note = payload.get("review_note", "")
        if not isinstance(review_status, str) or not isinstance(review_note, str):
            raise ValueError("review_status và review_note phải là văn bản.")
        updated = WorkslopVerificationService.submit_claim_review(
            workspace_id,
            claim_id,
            review_status=review_status.strip(),
            review_note=review_note,
            reviewed_by=user_id,
        )
        return jsonify({"success": True, "data": updated, "error": None, "request_id": _req_id()}), 200
    except PermissionError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 401
    except WorkspaceError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 403
    except LookupError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 404
    except ValueError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 400
    except Exception:
        return _internal_error()


@verification_bp.route("/api/v1/workspaces/<workspace_id>/verification/documents/<document_id>/index", methods=["POST"])
def index_document_evidence(workspace_id: str, document_id: str):
    """Indexes or reindexes normalized evidence units for a document in the workspace."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        payload = _json_object(optional=True)
        force = _bool_flag(payload, "force", True)
        try:
            res = EvidenceStore.index_document(workspace_id, document_id, force=force)
        except ValueError:
            return jsonify({"success": False, "data": None, "error": "Tài liệu không khả dụng trong workspace này.", "request_id": _req_id()}), 404
        return jsonify({"success": True, "data": res, "error": None, "request_id": _req_id()}), 200
    except PermissionError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 401
    except WorkspaceError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 403
    except ValueError as exc:
        return jsonify({"success": False, "data": None, "error": str(exc), "request_id": _req_id()}), 400
    except Exception:
        return _internal_error()
