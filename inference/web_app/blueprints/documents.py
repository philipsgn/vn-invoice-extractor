# -*- coding: utf-8 -*-
"""
Documents Blueprint - Multipart upload, CAS storage, document listing, moving, soft deleting.
"""
import uuid
from flask import Blueprint, current_app, request, jsonify, g, Response, send_file
from src.services.document_service import DocumentService, DocumentError
from src.services.workspace_service import WorkspaceService, WorkspaceError
from src.services.storage import StorageError, StorageService
from src.jobs.queue import PersistentJobQueue

documents_bp = Blueprint("documents_bp", __name__)


def _req_id() -> str:
    return getattr(g, "request_id", None) or f"req_{uuid.uuid4().hex[:10]}"


def _current_user_id() -> str:
    uid = getattr(g, "user_id", None)
    if not uid:
        raise PermissionError("Chưa xác thực phiên đăng nhập.")
    return uid

@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents", methods=["GET"])
def list_documents(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    folder_id = request.args.get("folder_id")
    filter_type = request.args.get("filter_type")
    search_query = request.args.get("search")
    cursor = request.args.get("cursor")
    limit = int(request.args.get("limit", 25))
    include_deleted = request.args.get("include_deleted", "false").lower() == "true"
    
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        data = DocumentService.list_documents(
            workspace_id=workspace_id,
            folder_id=folder_id,
            filter_type=filter_type,
            search_query=search_query,
            cursor=cursor,
            limit=limit,
            include_deleted=include_deleted
        )
        return jsonify({"success": True, "data": data, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/upload", methods=["POST"])
def upload_documents(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    folder_id = request.form.get("folder_id") or None
    if folder_id in ("all", "gtgt", "excel", "review"):
        folder_id = None
        
    files = request.files.getlist("files")
    if not files and "file" in request.files:
        files = [request.files["file"]]

    if not files or not files[0].filename:
        return jsonify({"success": False, "data": None, "error": {"code": "NO_FILES", "message": "Chưa chọn tệp tải lên."}}), 400

    if len(files) > 50:
        return jsonify({
            "success": False,
            "data": None,
            "error": {"code": "BATCH_LIMIT_EXCEEDED", "message": "Vượt quá giới hạn: Tối đa 50 tệp trong một lần tải."}
        }), 400

    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        uploaded_docs = []
        job_queue = PersistentJobQueue()
        auto_extract = request.form.get("auto_extract", "true").lower() in ("true", "1", "yes")
        category_hint = (request.form.get("category_hint") or "auto").strip().lower()

        for f in files:
            if not f or not f.filename:
                continue
            filename = f.filename
            file_bytes = f.read()

            hint_doc_type = "invoice_image"
            if category_hint in DocumentService.CATEGORY_TYPE_MAP:
                hint_doc_type = DocumentService.CATEGORY_TYPE_MAP[category_hint][0]

            doc_row, is_dup = DocumentService.create_or_reference_document(
                workspace_id=workspace_id,
                filename=filename,
                file_bytes=file_bytes,
                folder_id=folder_id,
                doc_type=hint_doc_type,
            )

            # Enqueue extraction job in persistent SQLite queue if auto_extract is enabled
            if auto_extract:
                job_id = job_queue.submit_job(workspace_id, doc_row["id"])
                doc_row["job_id"] = job_id
            else:
                doc_row["job_id"] = None

            doc_row["is_duplicate"] = is_dup
            uploaded_docs.append(doc_row)

        return jsonify({
            "success": True,
            "data": {
                "uploaded_count": len(uploaded_docs),
                "documents": uploaded_docs
            },
            "error": None
        }), 201

    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except (StorageError, DocumentError) as err:
        return jsonify({"success": False, "data": None, "error": {"code": "UPLOAD_FAILED", "message": str(err)}}), 400
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>/preview", methods=["GET"])
@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>/file", methods=["GET"])
def get_document_file(workspace_id, document_id):
    is_preview = request.path.endswith("/preview")
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")

        page_num = 0
        if is_preview and "page" in request.args:
            raw_page = (request.args.get("page") or "").strip()
            if not raw_page or not raw_page.isascii() or not raw_page.isdigit():
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_PAGE", "message": "Tham số page phải là số nguyên không âm (>= 0)."},
                    "request_id": _req_id(),
                }), 400
            trimmed_page = raw_page.lstrip("0") or "0"
            if len(trimmed_page) > 19:
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_PAGE", "message": "Tham số page phải là số nguyên không âm hợp lệ (0..9223372036854775807)."},
                    "request_id": _req_id(),
                }), 400
            try:
                page_num = int(trimmed_page)
            except ValueError:
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_PAGE", "message": "Tham số page phải là số nguyên không âm hợp lệ (0..9223372036854775807)."},
                    "request_id": _req_id(),
                }), 400
            if page_num > (1 << 63) - 1:
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_PAGE", "message": "Tham số page phải là số nguyên không âm hợp lệ (0..9223372036854775807)."},
                    "request_id": _req_id(),
                }), 400

        doc = DocumentService.get_document(workspace_id, document_id)
        if not doc or doc.get("deleted_at"):
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "NOT_FOUND", "message": "Không tìm thấy tài liệu."},
                "request_id": _req_id(),
            }), 404

        rel_file_path = doc.get("file_path")
        if not rel_file_path or not isinstance(rel_file_path, str):
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "FILE_NOT_FOUND", "message": "Tệp vật lý không tồn tại."},
                "request_id": _req_id(),
            }), 404

        if "\0" in rel_file_path:
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "INVALID_FILE_PATH", "message": "Đường dẫn tệp không hợp lệ."},
                "request_id": _req_id(),
            }), 400

        try:
            abs_path = StorageService.get_absolute_path(rel_file_path)
        except (StorageError, ValueError) as se:
            return jsonify({
                "success": False,
                "data": None,
                "error": {
                    "code": "INVALID_FILE_PATH",
                    "message": str(se) if isinstance(se, StorageError) else "Đường dẫn tệp không hợp lệ.",
                },
                "request_id": _req_id(),
            }), 400

        if not abs_path.is_file():
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "FILE_NOT_FOUND", "message": "Tệp vật lý không tồn tại."},
                "request_id": _req_id(),
            }), 404

        filename = doc.get("filename") or ""
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        mime_type = (doc.get("mime_type") or "").lower()

        if (ext == "pdf" or "pdf" in mime_type) and is_preview:
            import fitz
            pdf_doc = fitz.open(str(abs_path))
            try:
                total_pages = len(pdf_doc)
                if not (0 <= page_num < total_pages):
                    return jsonify({
                        "success": False,
                        "data": None,
                        "error": {
                            "code": "PAGE_OUT_OF_RANGE",
                            "message": f"Trang {page_num} vượt quá phạm vi tài liệu (tổng {total_pages} trang).",
                        },
                        "request_id": _req_id(),
                    }), 404
                page = pdf_doc.load_page(page_num)
                pix = page.get_pixmap(dpi=150)
                img_bytes = pix.tobytes("png")
            finally:
                pdf_doc.close()

            resp = Response(img_bytes, mimetype="image/png")
            resp.headers["X-Total-Pages"] = str(total_pages)
            resp.headers["X-Current-Page"] = str(page_num + 1)
            return resp

        mimetype = doc.get("mime_type") or "application/octet-stream"
        is_image_preview = is_preview and (
            ext in ("png", "jpg", "jpeg", "bmp", "webp", "gif", "tiff", "tif")
            or mime_type.startswith("image/")
        )
        if is_image_preview and page_num != 0:
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "PAGE_OUT_OF_RANGE", "message": "Ảnh chỉ có trang 0."},
                "request_id": _req_id(),
            }), 404
        resp = send_file(str(abs_path), mimetype=mimetype)
        if is_image_preview:
            resp.headers["X-Total-Pages"] = "1"
            resp.headers["X-Current-Page"] = "1"
        return resp
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": _req_id()}), 403
    except Exception:
        req_id = _req_id()
        current_app.logger.exception("Failed to serve document preview/file (request_id=%s)", req_id)
        return jsonify({
            "success": False,
            "data": None,
            "error": {"code": "INTERNAL_ERROR", "message": "Không thể tải hoặc xem trước tài liệu."},
            "request_id": req_id,
        }), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>/move", methods=["POST"])
def move_document(workspace_id, document_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    target_folder_id = data.get("target_folder_id") or None
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        ok = DocumentService.move_document(workspace_id, document_id, target_folder_id)
        if not ok:
            return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": "Không tìm thấy tài liệu."}}), 404
        return jsonify({"success": True, "data": {"moved": True}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>", methods=["DELETE"])
def delete_document(workspace_id, document_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        ok = DocumentService.soft_delete_document(workspace_id, document_id, user_id=user_id)
        if not ok:
            return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": "Không tìm thấy tài liệu."}}), 404
        return jsonify({"success": True, "data": {"deleted": True}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/batch-extract", methods=["POST"])
def batch_extract(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    document_ids = data.get("document_ids", [])
    if not document_ids or not isinstance(document_ids, list):
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Danh sách document_ids không hợp lệ."}}), 400
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        job_queue = PersistentJobQueue()
        job_ids = []
        for doc_id in document_ids:
            job_id = job_queue.submit_job(workspace_id, doc_id)
            job_ids.append({"document_id": doc_id, "job_id": job_id})
        return jsonify({
            "success": True,
            "data": {
                "enqueued_count": len(job_ids),
                "jobs": job_ids
            },
            "error": None
        })
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/batch-delete", methods=["POST"])
def batch_delete(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    document_ids = data.get("document_ids", [])
    if not document_ids or not isinstance(document_ids, list):
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Danh sách document_ids không hợp lệ."}}), 400
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        deleted_count = 0
        for doc_id in document_ids:
            if DocumentService.soft_delete_document(workspace_id, doc_id, user_id=user_id):
                deleted_count += 1
        return jsonify({"success": True, "data": {"deleted_count": deleted_count}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/batch-move", methods=["POST"])
def batch_move(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    document_ids = data.get("document_ids", [])
    target_folder_id = data.get("target_folder_id") or None
    if not document_ids or not isinstance(document_ids, list):
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Danh sách document_ids không hợp lệ."}}), 400
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        moved_count = 0
        for doc_id in document_ids:
            if DocumentService.move_document(workspace_id, doc_id, target_folder_id):
                moved_count += 1
        return jsonify({"success": True, "data": {"moved_count": moved_count}, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>/audit", methods=["GET"])
def get_document_audit(workspace_id, document_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        from src.services.audit_service import AuditService
        trail = AuditService.get_document_audit_trail(document_id)
        for row in trail:
            if isinstance(row.get("change_diff_json"), str):
                try:
                    row["diff"] = json.loads(row["change_diff_json"])
                except Exception:
                    row["diff"] = {}
            else:
                row["diff"] = row.get("change_diff_json") or {}
        return jsonify({"success": True, "data": trail, "error": None})
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/<document_id>/category", methods=["PATCH"])
def update_document_category(workspace_id, document_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    data = request.get_json() or {}
    category = (data.get("category") or "").strip()
    if not category:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Thiếu Tag phân loại (category)."}}), 400
    try:
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        updated = DocumentService.update_document_category(workspace_id, document_id, category)
        if not updated:
            return jsonify({"success": False, "data": None, "error": {"code": "NOT_FOUND", "message": "Không tìm thấy tài liệu."}}), 404
        return jsonify({"success": True, "data": updated, "error": None})
    except DocumentError as de:
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_CATEGORY", "message": str(de)}}), 400
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}}), 403
    except Exception as e:
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}), 500

