# -*- coding: utf-8 -*-
"""
Documents Blueprint - Multipart upload, CAS storage, document listing, moving, soft deleting.
"""
import io
import uuid
from flask import Blueprint, current_app, request, jsonify, g, Response, send_file, redirect
from src.database import get_db_cursor
from src.services.document_service import DocumentService, DocumentError
from src.services.workspace_service import WorkspaceService, WorkspaceError
from src.services.storage import (
    ALLOWED_EXTENSIONS,
    MAX_FILE_SIZE_BYTES,
    StorageError,
    StorageService,
    get_supabase_bucket,
)
from src.services.zip_batch_service import ZipBatchError, ZipBatchService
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
    status_filter = request.args.get("status")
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
            include_deleted=include_deleted,
            status_filter=status_filter,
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


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/upload-config", methods=["GET"])
def get_upload_config(workspace_id):
    """Return active upload mode (`direct_signed` when Supabase Storage enabled, else `multipart`)."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "viewer")
        mode = "direct_signed" if StorageService.is_supabase_storage() else "multipart"
        return jsonify({
            "success": True,
            "data": {
                "mode": mode,
                "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
                "max_batch_files": 50,
                "allowed_extensions": sorted(ALLOWED_EXTENSIONS),
            },
            "error": None,
        }), 200
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": _req_id()}), 403
    except Exception:
        req_id = _req_id()
        current_app.logger.exception("Failed to resolve upload-config (request_id=%s)", req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể đọc cấu hình tải lên."}, "request_id": req_id}), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/upload-url", methods=["POST"])
def create_direct_upload_url(workspace_id):
    """Issue a short-lived signed PUT URL to upload a file directly to Supabase Storage."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        if not StorageService.is_supabase_storage():
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "DIRECT_UPLOAD_NOT_ENABLED", "message": "Chế độ tải thẳng Supabase Storage chưa được bật."},
                "request_id": _req_id(),
            }), 400

        payload = request.get_json(silent=True) or {}
        filename = payload.get("filename") or ""
        size_bytes = payload.get("size_bytes")
        sha256 = payload.get("sha256") or ""
        purpose = str(payload.get("purpose") or "").strip().lower()
        allow_zip = purpose == "zip_batch"

        clean_filename = StorageService.sanitize_filename(filename)
        if "." not in clean_filename:
            raise StorageError("Tên tệp thiếu phần mở rộng hợp lệ.")
        ext = clean_filename.rsplit(".", 1)[-1].lower().strip()
        allowed_exts = ALLOWED_EXTENSIONS | ({"zip"} if allow_zip else set())
        if ext not in allowed_exts:
            raise StorageError(f"Định dạng tệp '.{ext}' không được hỗ trợ.")
        clean_sha = StorageService.validate_sha256_hex(sha256)
        if size_bytes is None or isinstance(size_bytes, bool):
            raise StorageError("Thiếu dung lượng tệp hợp lệ.")

        expected_object_path = StorageService.build_object_path(workspace_id, clean_sha, ext, allow_zip=allow_zip)
        expected_uri = StorageService.build_supabase_uri(get_supabase_bucket(), expected_object_path)

        if not allow_zip:
            existing = DocumentService.find_existing_by_hash(workspace_id, clean_sha)
            if existing and existing.get("file_path") == expected_uri:
                return jsonify({
                    "success": True,
                    "data": {
                        "mode": "dedup_hit",
                        "already_uploaded": True,
                        "storage_uri": expected_uri,
                        "object_path": expected_object_path,
                        "sha256": clean_sha,
                        "ext": ext,
                        "clean_filename": clean_filename,
                    },
                    "error": None,
                }), 200

        signed = StorageService.create_signed_upload_url(
            workspace_id,
            clean_filename,
            clean_sha,
            int(size_bytes),
            allow_zip=allow_zip,
        )
        return jsonify({
            "success": True,
            "data": {
                "mode": "direct_signed",
                "already_uploaded": False,
                **signed,
            },
            "error": None,
        }), 200
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": _req_id()}), 403
    except StorageError as se:
        return jsonify({"success": False, "data": None, "error": {"code": "UPLOAD_URL_FAILED", "message": str(se)}, "request_id": _req_id()}), 400
    except Exception:
        req_id = _req_id()
        current_app.logger.exception("Failed to issue signed upload URL (request_id=%s)", req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể tạo đường dẫn tải lên."}, "request_id": req_id}), 500


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/upload-complete", methods=["POST"])
def complete_direct_upload(workspace_id):
    """Verify server-side SHA-256 + magic bytes + zip-bomb on Supabase object, register doc & queue extraction."""
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        if not StorageService.is_supabase_storage():
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "DIRECT_UPLOAD_NOT_ENABLED", "message": "Chế độ tải thẳng Supabase Storage chưa được bật."},
                "request_id": _req_id(),
            }), 400

        payload = request.get_json(silent=True) or {}
        filename = payload.get("filename") or ""
        sha256 = payload.get("sha256") or ""
        provided_uri = payload.get("storage_uri")
        folder_id = payload.get("folder_id") or None
        if folder_id in ("all", "gtgt", "excel", "review"):
            folder_id = None

        raw_auto = payload.get("auto_extract", True)
        if isinstance(raw_auto, str):
            auto_extract = raw_auto.strip().lower() in ("true", "1", "yes")
        else:
            auto_extract = bool(raw_auto)
        category_hint = str(payload.get("category_hint") or "auto").strip().lower()

        clean_filename = StorageService.sanitize_filename(filename)
        if "." not in clean_filename:
            raise StorageError("Tên tệp thiếu phần mở rộng hợp lệ.")
        ext = clean_filename.rsplit(".", 1)[-1].lower().strip()
        if ext not in ALLOWED_EXTENSIONS:
            raise StorageError(f"Định dạng tệp '.{ext}' không được hỗ trợ.")
        clean_sha = StorageService.validate_sha256_hex(sha256)

        expected_object_path = StorageService.build_object_path(workspace_id, clean_sha, ext)
        expected_uri = StorageService.build_supabase_uri(get_supabase_bucket(), expected_object_path)

        if provided_uri is not None and str(provided_uri).strip() != expected_uri:
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "INVALID_STORAGE_URI", "message": "storage_uri không khớp với tài nguyên của workspace hiện tại."},
                "request_id": _req_id(),
            }), 400

        try:
            file_bytes = StorageService.download_object(expected_uri, max_bytes=MAX_FILE_SIZE_BYTES)
        except FileNotFoundError:
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "OBJECT_NOT_FOUND", "message": "Không tìm thấy tệp đã tải lên trên Supabase Storage."},
                "request_id": _req_id(),
            }), 404

        actual_sha = StorageService.compute_sha256(file_bytes)
        if actual_sha != clean_sha:
            if DocumentService.count_references_to_path(workspace_id, expected_uri) == 0:
                StorageService.delete_object(expected_uri)
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "HASH_MISMATCH", "message": "Mã băm SHA-256 của tệp thực tế không khớp với yêu cầu."},
                "request_id": _req_id(),
            }), 400

        try:
            StorageService.validate_file(clean_filename, file_bytes)
        except StorageError as se:
            if DocumentService.count_references_to_path(workspace_id, expected_uri) == 0:
                StorageService.delete_object(expected_uri)
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "UPLOAD_FAILED", "message": str(se)},
                "request_id": _req_id(),
            }), 400

        hint_doc_type = "invoice_image"
        if category_hint in DocumentService.CATEGORY_TYPE_MAP:
            hint_doc_type = DocumentService.CATEGORY_TYPE_MAP[category_hint][0]

        doc_row, is_dup = DocumentService.register_preuploaded_document(
            workspace_id=workspace_id,
            filename=clean_filename,
            storage_uri=expected_uri,
            sha256=clean_sha,
            file_size=len(file_bytes),
            ext=ext,
            folder_id=folder_id,
            doc_type=hint_doc_type,
        )

        if auto_extract:
            doc_row["job_id"] = PersistentJobQueue().submit_job(workspace_id, doc_row["id"])
        else:
            doc_row["job_id"] = None
        doc_row["is_duplicate"] = is_dup

        return jsonify({
            "success": True,
            "data": {
                "uploaded_count": 1,
                "document": doc_row,
                "documents": [doc_row],
                "is_duplicate": is_dup,
            },
            "error": None,
        }), 201
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": _req_id()}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": _req_id()}), 403
    except (StorageError, DocumentError) as err:
        return jsonify({"success": False, "data": None, "error": {"code": "UPLOAD_FAILED", "message": str(err)}, "request_id": _req_id()}), 400
    except Exception:
        req_id = _req_id()
        current_app.logger.exception("Failed to complete direct upload (request_id=%s)", req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Không thể xác thực tệp đã tải lên."}, "request_id": req_id}), 500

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

        if StorageService.is_remote_uri(rel_file_path):
            try:
                _, obj_path = StorageService.parse_supabase_uri(rel_file_path)
            except StorageError as se:
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "INVALID_FILE_PATH", "message": str(se)},
                    "request_id": _req_id(),
                }), 400

            if not obj_path.startswith(f"{workspace_id}/"):
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "FORBIDDEN", "message": "Tệp lưu trữ không thuộc workspace hiện tại."},
                    "request_id": _req_id(),
                }), 403

            filename = doc.get("filename") or ""
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            mime_type = (doc.get("mime_type") or "").lower()
            is_pdf = ext == "pdf" or "pdf" in mime_type
            is_image = (
                ext in ("png", "jpg", "jpeg", "bmp", "webp", "gif", "tiff", "tif")
                or mime_type.startswith("image/")
            )
            is_xml = (ext == "xml" or "xml" in mime_type) and not is_pdf and not is_image
            if is_preview and is_xml:
                return jsonify({
                    "success": False,
                    "data": None,
                    "error": {"code": "PREVIEW_NOT_SUPPORTED", "message": "Không hỗ trợ xem trước tệp XML. Vui lòng tải tệp xuống."},
                    "request_id": _req_id(),
                }), 415

            if is_pdf and is_preview:
                try:
                    pdf_bytes = StorageService.download_object(rel_file_path, max_bytes=MAX_FILE_SIZE_BYTES)
                except FileNotFoundError:
                    return jsonify({
                        "success": False,
                        "data": None,
                        "error": {"code": "FILE_NOT_FOUND", "message": "Tệp vật lý không tồn tại."},
                        "request_id": _req_id(),
                    }), 404
                import fitz
                pdf_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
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

            if is_image and is_preview and "page" in request.args:
                if page_num != 0:
                    return jsonify({
                        "success": False,
                        "data": None,
                        "error": {"code": "PAGE_OUT_OF_RANGE", "message": "Ảnh chỉ có trang 0."},
                        "request_id": _req_id(),
                    }), 404
                try:
                    img_bytes = StorageService.download_object(rel_file_path, max_bytes=MAX_FILE_SIZE_BYTES)
                except FileNotFoundError:
                    return jsonify({
                        "success": False,
                        "data": None,
                        "error": {"code": "FILE_NOT_FOUND", "message": "Tệp vật lý không tồn tại."},
                        "request_id": _req_id(),
                    }), 404
                resolved_mime = mime_type if mime_type.startswith("image/") else StorageService.guess_mime_type(ext)
                if len(img_bytes) > 4 * 1024 * 1024:
                    from PIL import Image
                    with Image.open(io.BytesIO(img_bytes)) as im:
                        rgb_im = im.convert("RGB")
                        rgb_im.thumbnail((2048, 2048))
                        buf = io.BytesIO()
                        rgb_im.save(buf, format="JPEG", quality=85)
                        img_bytes = buf.getvalue()
                        resolved_mime = "image/jpeg"
                resp = Response(img_bytes, mimetype=resolved_mime)
                resp.headers["X-Total-Pages"] = "1"
                resp.headers["X-Current-Page"] = "1"
                return resp

            dl_name = None if is_preview else (filename or None)
            signed_url = StorageService.create_signed_download_url(
                rel_file_path,
                expires_in=120,
                download_filename=dl_name,
            )
            resp = redirect(signed_url, code=302)
            resp.headers["Cache-Control"] = "no-store"
            return resp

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


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/upload-zip", methods=["POST"])
def upload_zip_batch(workspace_id):
    """Safely unpack a ZIP archive (multipart or direct_signed storage_uri) into workspace documents."""
    req_id = _req_id()
    temp_storage_uri = None
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")

        if request.content_type and "multipart/form-data" in request.content_type.lower():
            if request.content_length is not None and request.content_length > MAX_FILE_SIZE_BYTES + 1024 * 1024:
                max_mb = MAX_FILE_SIZE_BYTES // (1024 * 1024)
                raise ZipBatchError(
                    f"Tệp ZIP vượt quá giới hạn cho phép ({max_mb} MB).",
                    code="ZIP_TOO_LARGE",
                    status_code=400,
                )
            if "file" not in request.files:
                return jsonify({"success": False, "data": None, "error": {"code": "MISSING_FILE", "message": "Thiếu tệp ZIP tải lên."}, "request_id": req_id}), 400
            zip_file = request.files["file"]
            zip_bytes = zip_file.stream.read(MAX_FILE_SIZE_BYTES + 1)
            if len(zip_bytes) > MAX_FILE_SIZE_BYTES:
                max_mb = MAX_FILE_SIZE_BYTES // (1024 * 1024)
                raise ZipBatchError(
                    f"Tệp ZIP vượt quá giới hạn cho phép ({max_mb} MB).",
                    code="ZIP_TOO_LARGE",
                    status_code=400,
                )
            folder_id = request.form.get("folder_id") or None
            if folder_id in ("", "all", "gtgt", "excel", "review"):
                folder_id = None
            if folder_id:
                with get_db_cursor(commit=False) as cur:
                    cur.execute(
                        "SELECT 1 FROM folders WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL",
                        (folder_id, workspace_id),
                    )
                    if not cur.fetchone():
                        raise ZipBatchError(
                            "Thư mục đích không tồn tại hoặc không thuộc workspace hiện tại.",
                            code="FORBIDDEN_FOLDER",
                            status_code=403,
                        )
            category_hint = request.form.get("category_hint") or "auto"
            auto_extract = str(request.form.get("auto_extract", "true")).strip().lower() not in ("0", "false", "no")
        else:
            payload = request.get_json(silent=True) or {}
            storage_uri = str(payload.get("storage_uri") or "").strip()
            expected_sha = str(payload.get("sha256") or "").strip()
            folder_id = payload.get("folder_id") or None
            if folder_id in ("", "all", "gtgt", "excel", "review"):
                folder_id = None
            if folder_id:
                with get_db_cursor(commit=False) as cur:
                    cur.execute(
                        "SELECT 1 FROM folders WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL",
                        (folder_id, workspace_id),
                    )
                    if not cur.fetchone():
                        raise ZipBatchError(
                            "Thư mục đích không tồn tại hoặc không thuộc workspace hiện tại.",
                            code="FORBIDDEN_FOLDER",
                            status_code=403,
                        )
            category_hint = str(payload.get("category_hint") or "auto")
            auto_extract = bool(payload.get("auto_extract", True))

            if not storage_uri or not StorageService.is_remote_uri(storage_uri):
                return jsonify({"success": False, "data": None, "error": {"code": "INVALID_STORAGE_URI", "message": "Thiếu storage_uri ZIP hợp lệ."}, "request_id": req_id}), 400
            if not expected_sha:
                return jsonify({"success": False, "data": None, "error": {"code": "MISSING_SHA256", "message": "Thiếu mã kiểm tra sha256 cho tệp ZIP."}, "request_id": req_id}), 400

            clean_sha = StorageService.validate_sha256_hex(expected_sha)
            expected_obj_path = StorageService.build_object_path(workspace_id, clean_sha, "zip", allow_zip=True)
            expected_uri = StorageService.build_supabase_uri(get_supabase_bucket(), expected_obj_path)
            if storage_uri != expected_uri:
                return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": "Đường dẫn ZIP không khớp đối tượng tải lên tạm của workspace hiện tại."}, "request_id": req_id}), 403

            temp_storage_uri = expected_uri
            zip_bytes = StorageService.read_bytes(expected_uri, max_bytes=MAX_FILE_SIZE_BYTES)
            actual_sha = StorageService.compute_sha256(zip_bytes)
            if actual_sha != clean_sha:
                raise ZipBatchError("Mã kiểm tra SHA-256 của tệp ZIP không khớp.", code="SHA256_MISMATCH", status_code=400)

        result = ZipBatchService.ingest_zip_bytes(
            workspace_id=workspace_id,
            user_id=user_id,
            zip_bytes=zip_bytes,
            folder_id=folder_id,
            category_hint=category_hint,
            auto_extract=auto_extract,
        )
        return jsonify({"success": True, "data": result, "error": None, "request_id": req_id}), 201
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except (ZipBatchError, StorageError) as exc:
        code = getattr(exc, "code", "ZIP_BATCH_ERROR")
        status = int(getattr(exc, "status_code", 400))
        return jsonify({"success": False, "data": None, "error": {"code": code, "message": str(exc)}, "request_id": req_id}), status
    except Exception:
        current_app.logger.exception("upload-zip failed (request_id=%s)", req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": "Lỗi hệ thống khi xử lý tệp ZIP."}, "request_id": req_id}), 500
    finally:
        if temp_storage_uri:
            deleted = StorageService.delete_object(temp_storage_uri)
            if not deleted:
                current_app.logger.warning("Failed to delete temporary ZIP object %s (request_id=%s)", temp_storage_uri, req_id)


@documents_bp.route("/api/v1/workspaces/<workspace_id>/documents/batch-extract", methods=["POST"])
def batch_extract(workspace_id):
    req_id = _req_id()
    data = request.get_json(silent=True) or {}
    raw_doc_ids = data.get("document_ids", [])
    if not raw_doc_ids or not isinstance(raw_doc_ids, list):
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Danh sách document_ids không hợp lệ."}, "request_id": req_id}), 400
    document_ids = []
    seen_ids = set()
    for item in raw_doc_ids:
        if not isinstance(item, str) or not item.strip():
            return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": "Danh sách document_ids chứa phần tử không hợp lệ."}, "request_id": req_id}), 400
        clean_id = item.strip()
        if clean_id not in seen_ids:
            seen_ids.add(clean_id)
            document_ids.append(clean_id)
    try:
        user_id = _current_user_id()
        WorkspaceService.enforce_access(workspace_id, user_id, "accountant")
        placeholders = ",".join(["?"] * len(document_ids))
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                f"SELECT id, status FROM documents WHERE workspace_id = ? AND deleted_at IS NULL AND id IN ({placeholders})",
                (workspace_id, *document_ids),
            )
            owned_rows = [dict(row) for row in cur.fetchall()]
        if len(owned_rows) != len(document_ids):
            return jsonify({
                "success": False,
                "data": None,
                "error": {"code": "FORBIDDEN", "message": "Một hoặc nhiều tài liệu không thuộc workspace hiện tại."},
                "request_id": req_id,
            }), 403
        locked_ids = [r["id"] for r in owned_rows if r.get("status") in ("approved", "exported")]
        if locked_ids:
            return jsonify({
                "success": False,
                "data": None,
                "error": {
                    "code": "DOCUMENT_LOCKED",
                    "message": "Không thể trích xuất lại chứng từ đã được phê duyệt hoặc đã xuất dữ liệu.",
                },
                "request_id": req_id,
            }), 409

        job_queue = PersistentJobQueue()
        batch_res = job_queue.submit_batch_jobs(workspace_id, document_ids)
        return jsonify({
            "success": True,
            "data": batch_res,
            "error": None,
            "request_id": req_id,
        })
    except PermissionError as pe:
        return jsonify({"success": False, "data": None, "error": {"code": "UNAUTHENTICATED", "message": str(pe)}, "request_id": req_id}), 401
    except WorkspaceError as we:
        return jsonify({"success": False, "data": None, "error": {"code": "FORBIDDEN", "message": str(we)}, "request_id": req_id}), 403
    except ValueError as ve:
        if "DOCUMENT_LOCKED" in str(ve):
            return jsonify({"success": False, "data": None, "error": {"code": "DOCUMENT_LOCKED", "message": str(ve)}, "request_id": req_id}), 409
        return jsonify({"success": False, "data": None, "error": {"code": "INVALID_PARAMS", "message": str(ve)}, "request_id": req_id}), 400
    except Exception as e:
        current_app.logger.exception("batch-extract failed (request_id=%s)", req_id)
        return jsonify({"success": False, "data": None, "error": {"code": "INTERNAL_ERROR", "message": str(e)}, "request_id": req_id}), 500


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
        trail = AuditService.get_document_audit_trail(document_id, workspace_id=workspace_id)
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

