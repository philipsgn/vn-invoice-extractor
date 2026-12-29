# -*- coding: utf-8 -*-
"""
Pipeline Orchestrator - Directs extraction flow based on document classification.
Branch routing:
- invoice_image / invoice_pdf_scan: Full OCR + LayoutLMv3 + Rule Engine
- invoice_pdf_digital: PyMuPDF digital text extraction + LayoutLMv3 / Fast parse
- spreadsheet: Excel / CSV parsing
- docx_knowledge: DocxHandler paragraph & table extraction (Knowledge branch)

Features:
- Enforces single inference worker via inference_lock
- Safe numeric casting & Vietnamese spelling corrector
- Clean garbage collection (gc.collect()) and temp cleanup in finally block
- Logs RAM usage before and after extraction
- Stores extractions, line_items, and validations in SQLite
"""
import gc
import json
import uuid
import logging
from pathlib import Path
from typing import Dict, Any, Callable, List, Optional

from src.database import begin_write_lock, get_db_cursor
from src.utils.invoice_dates import normalize_extraction_date
from src.services.storage import StorageService
from src.pipeline.classifier import DocumentClassifier
from src.ingestion.docx_handler import DocxHandler
from src.services.semantic_verifier import get_semantic_verifier
from src.services.hddt_xml_parser import HDDTXMLParser
from src.extractors.enterprise_doc_extractor import EnterpriseDocExtractor
from src.rag.financial_analyst import generate_financial_audit_report
from src.rules.rule_pack import (
    evaluate_vat_input_non_cash,
    evaluate_workspace_same_day_non_cash,
    refresh_non_cash_validations,
)

logger = logging.getLogger(__name__)

def _get_ram_usage_mb() -> float:
    """Returns current process RAM usage in MB."""
    try:
        import psutil
        import os
        process = psutil.Process(os.getpid())
        return process.memory_info().rss / (1024 * 1024)
    except Exception:
        return 0.0

def _safe_cast_to_numeric(val: Any, default: float = 0.0) -> float:
    """Safe numeric parser adhering to Zero Trust Data rule."""
    import math
    from decimal import Decimal
    if val is None:
        return default
    if isinstance(val, (int, float, Decimal)):
        try:
            numeric = float(val)
            return numeric if math.isfinite(numeric) else default
        except (ValueError, TypeError, OverflowError):
            return default
    try:
        clean = str(val).strip().replace("đ", "").replace("₫", "").replace("VND", "").replace("vnd", "").strip()
        if not clean or clean.lower() in ("nan", "none", "null", "inf", "-inf"):
            return default
        # If both '.' and ',' exist, determine which is decimal
        if "." in clean and "," in clean:
            if clean.rfind(",") > clean.rfind("."):
                clean = clean.replace(".", "").replace(",", ".")
            else:
                clean = clean.replace(",", "")
        elif clean.count(".") > 1:
            clean = clean.replace(".", "")
        elif "." in clean:
            parts = clean.split(".")
            if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
                clean = clean.replace(".", "")
        elif clean.count(",") > 1:
            clean = clean.replace(",", "")
        elif "," in clean:
            parts = clean.split(",")
            if len(parts) == 2 and len(parts[1]) != 3:
                clean = clean.replace(",", ".")
            else:
                clean = clean.replace(",", "")
        res = float(clean)
        if math.isnan(res) or math.isinf(res):
            return default
        return res
    except (ValueError, TypeError):
        return default

class PipelineOrchestrator:
    @classmethod
    def run_pipeline_for_job(
        cls,
        job_id: str,
        document_id: str,
        progress_cb: Optional[Callable[[str, int, str], None]] = None,
        workspace_id: Optional[str] = None,
    ):
        """Executes full pipeline for a given job and document."""
        ram_before = _get_ram_usage_mb()
        logger.info("[RAM PRE] Job %s | RAM: %.1f MB", job_id, ram_before)

        with get_db_cursor(commit=False) as cur:
            resolved_ws_id = workspace_id
            if not resolved_ws_id:
                cur.execute("SELECT workspace_id FROM jobs WHERE id = ?", (job_id,))
                jrow = cur.fetchone()
                resolved_ws_id = jrow["workspace_id"] if jrow and jrow["workspace_id"] else None
            if not resolved_ws_id:
                raise ValueError("Không xác định được workspace của job.")
            cur.execute("SELECT * FROM documents WHERE id = ? AND workspace_id = ?", (document_id, resolved_ws_id))
            doc_row = cur.fetchone()
            if not doc_row:
                raise ValueError("Tài liệu không tồn tại trong cơ sở dữ liệu.")
            doc = dict(doc_row)

            # Read per-workspace opt-in settings (Cloud AI disabled by default per local-first invariant)
            enable_cloud_ai = False
            cur.execute("SELECT settings_json FROM workspaces WHERE id = ?", (doc["workspace_id"],))
            ws_row = cur.fetchone()
            if ws_row and ws_row["settings_json"]:
                try:
                    ws_settings = json.loads(ws_row["settings_json"])
                    if isinstance(ws_settings, dict):
                        enable_cloud_ai = bool(ws_settings.get("enable_cloud_ai", False))
                except Exception:
                    enable_cloud_ai = False

        file_bytes = StorageService.read_bytes(doc["file_path"])
        filename = doc["filename"]
        workspace_id = doc["workspace_id"]

        try:
            extracted = cls.extract_stateless_bytes(
                filename,
                file_bytes,
                enable_cloud_ai=enable_cloud_ai,
                job_id=job_id,
                progress_cb=progress_cb,
            )
            cls._finalize_and_persist_extraction(
                workspace_id=workspace_id,
                document_id=document_id,
                filename=filename,
                doc_type=extracted["doc_type"],
                page_count=extracted["page_count"],
                extraction_result=extracted["extraction"],
                line_items_list=extracted["line_items"],
                job_id=job_id,
                progress_cb=progress_cb,
            )
            if progress_cb:
                progress_cb(job_id, 100, "Hoàn tất trích xuất (Bản nháp sẵn sàng rà soát)!")

        finally:
            # Enforce clean cleanup and RAM monitoring
            gc.collect()
            ram_after = _get_ram_usage_mb()
            logger.info("[RAM POST] Job %s | RAM: %.1f MB (Delta: %+.1f MB)", job_id, ram_after, ram_after - ram_before)

    @classmethod
    def extract_stateless_bytes(
        cls,
        filename: str,
        file_bytes: bytes,
        *,
        enable_cloud_ai: bool = False,
        job_id: Optional[str] = None,
        progress_cb: Optional[Callable[[str, int, str], None]] = None,
        pipeline_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Classify and extract structured fields/items from raw bytes with ZERO database access."""
        cb_id = job_id or "stateless"
        if progress_cb:
            progress_cb(cb_id, 15, "1. Phân loại cấu trúc tài liệu...")
        doc_type, page_count = DocumentClassifier.classify(filename, file_bytes)

        extraction_result: Dict[str, Any] = {}
        line_items_list: List[Dict[str, Any]] = []

        if doc_type == "invoice_xml_hddt":
            if progress_cb:
                progress_cb(cb_id, 50, "2. Đọc chuẩn dữ liệu Hóa đơn điện tử XML Tổng cục Thuế...")
            xml_inv = HDDTXMLParser().parse_bytes(file_bytes)
            xml_json = xml_inv.to_invoice_json()
            line_items_list = [
                {
                    "line_no": idx + 1,
                    "description": it.get("name") or "Hàng hóa/Dịch vụ",
                    "unit": it.get("unit") or "ĐVT",
                    "quantity": _safe_cast_to_numeric(it.get("quantity"), 1.0),
                    "unit_price": _safe_cast_to_numeric(it.get("unit_price"), 0.0),
                    "total_amount": _safe_cast_to_numeric(it.get("total") or it.get("total_before_tax"), 0.0),
                    "vat_rate": it.get("vat_rate"),
                    "vat_amount": _safe_cast_to_numeric(it.get("vat_amount"), 0.0),
                }
                for idx, it in enumerate(xml_json.get("line_items") or [])
            ]
            net_amt = _safe_cast_to_numeric(xml_json.get("total_amount_before_tax"), 0.0)
            vat_amt = _safe_cast_to_numeric(xml_json.get("vat_amount"), 0.0)
            total_amt = _safe_cast_to_numeric(xml_json.get("total_amount"), 0.0)
            extraction_result = {
                "invoice_type": "HOA_DON_XML",
                "extraction_engine": "hddt_xml",
                "doc_category": "invoice_xml_hddt",
                "invoice_number": xml_json.get("invoice_number") or "",
                "invoice_series": xml_json.get("invoice_serial") or "",
                "invoice_date": xml_json.get("invoice_date") or "",
                "vendor_name": xml_json.get("seller_name") or "Đơn vị phát hành HĐĐT XML",
                "vendor_tax_id": xml_json.get("seller_mst") or "",
                "buyer_name": xml_json.get("buyer_name") or "",
                "buyer_tax_id": xml_json.get("buyer_mst") or "",
                "net_amount": net_amt,
                "vat_rate": f"{xml_json.get('vat_rate')}%" if xml_json.get("vat_rate") is not None else "",
                "vat_amount": vat_amt,
                "total_amount": total_amt,
                "confidence": 0.99,
                "raw_json": json.dumps(xml_json, ensure_ascii=False),
            }

        elif doc_type == "docx_knowledge":
            if progress_cb:
                progress_cb(cb_id, 50, "2. Phân tích cấu trúc văn bản DOCX doanh nghiệp...")
            parsed_docx = DocxHandler.parse_docx(file_bytes)
            full_text = parsed_docx.get("full_text", "")
            table_lines = [
                " | ".join(cell for cell in row if cell)
                for tbl in parsed_docx.get("tables", [])
                for row in tbl.get("rows", [])
            ]
            combined_text = "\n".join([full_text] + table_lines).strip()
            ent_cat = EnterpriseDocExtractor.detect_category(combined_text, filename)
            if ent_cat:
                ent_res = EnterpriseDocExtractor().extract(combined_text, filename=filename, category=ent_cat)
                line_items_list = ent_res.get("line_items") or []
                extraction_result = {
                    "invoice_type": ent_res.get("invoice_type", "HOP_DONG_BAO_GIA"),
                    "doc_category": ent_cat,
                    "invoice_number": ent_res.get("invoice_number", ""),
                    "invoice_date": ent_res.get("invoice_date", ""),
                    "vendor_name": ent_res.get("vendor_name", ""),
                    "vendor_tax_id": ent_res.get("vendor_tax_id", ""),
                    "buyer_name": ent_res.get("buyer_name", ""),
                    "net_amount": _safe_cast_to_numeric(ent_res.get("net_amount"), 0.0),
                    "vat_rate": "",
                    "vat_amount": _safe_cast_to_numeric(ent_res.get("vat_amount"), 0.0),
                    "total_amount": _safe_cast_to_numeric(ent_res.get("total_amount"), 0.0),
                    "confidence": 0.92,
                    "raw_json": json.dumps(ent_res, ensure_ascii=False),
                }
            else:
                extraction_result = {
                    "invoice_type": "TAI_LIEU_NOI_BO",
                    "doc_category": "docx_knowledge",
                    "vendor_name": "Tài liệu / Quy chế nội bộ",
                    "raw_json": json.dumps(parsed_docx, ensure_ascii=False),
                }

        elif doc_type in ("pdf_knowledge", "enterprise_pdf"):
            if progress_cb:
                progress_cb(cb_id, 50, "2. Đọc nội dung văn bản PDF chuẩn doanh nghiệp...")
            parsed_pdf = cls._parse_digital_pdf_text(file_bytes)
            combined_text = parsed_pdf.get("full_text", "")
            ent_cat = EnterpriseDocExtractor.detect_category(combined_text, filename)
            if doc_type == "enterprise_pdf" and ent_cat:
                ent_res = EnterpriseDocExtractor().extract(combined_text, filename=filename, category=ent_cat)
                line_items_list = ent_res.get("line_items") or []
                extraction_result = {
                    "invoice_type": ent_res.get("invoice_type", "HOP_DONG_BAO_GIA"),
                    "doc_category": ent_cat,
                    "invoice_number": ent_res.get("invoice_number", ""),
                    "invoice_date": ent_res.get("invoice_date", ""),
                    "vendor_name": ent_res.get("vendor_name", ""),
                    "vendor_tax_id": ent_res.get("vendor_tax_id", ""),
                    "buyer_name": ent_res.get("buyer_name", ""),
                    "net_amount": _safe_cast_to_numeric(ent_res.get("net_amount"), 0.0),
                    "vat_rate": "",
                    "vat_amount": _safe_cast_to_numeric(ent_res.get("vat_amount"), 0.0),
                    "total_amount": _safe_cast_to_numeric(ent_res.get("total_amount"), 0.0),
                    "confidence": 0.92,
                    "raw_json": json.dumps(ent_res, ensure_ascii=False),
                }
            else:
                extraction_result = {
                    "invoice_type": "TAI_LIEU_NOI_BO",
                    "doc_category": "pdf_knowledge",
                    "vendor_name": "Tài liệu / Quy chế nội bộ",
                    "raw_json": json.dumps(parsed_pdf, ensure_ascii=False),
                }

        elif doc_type == "spreadsheet":
            if progress_cb:
                progress_cb(cb_id, 50, "2. Phân tích bảng tính Excel / CSV...")
            extraction_result, line_items_list = cls._parse_spreadsheet(filename, file_bytes)

        else:
            if progress_cb:
                progress_cb(cb_id, 30, "2. Nhận diện văn bản & bảng biểu...")
            if progress_cb:
                progress_cb(cb_id, 65, "3. Phân tích bố cục chứng từ & bóc tách trường dữ liệu...")
            from inference.web_app.app import run_full_pipeline, _flatten_result

            # The pipeline owns its inference lock. Do not carry a held parent
            # lock into the separate process used by the ZeroGPU adapter.
            runner = pipeline_fn or run_full_pipeline
            pipeline_res = runner(file_bytes, filename, logger, None, enable_cloud_ai=enable_cloud_ai)
            flat = _flatten_result(pipeline_res, filename)
            extraction_result = flat
            line_items_list = flat.get("line_items", [])
            if progress_cb:
                progress_cb(cb_id, 80, "4. Kiểm toán đối chiếu Rule Pack 2026 (Luật 48/2024, NĐ 181/2025, NĐ 144/2026)...")

        return {
            "doc_type": doc_type,
            "page_count": page_count,
            "extraction": extraction_result,
            "line_items": line_items_list,
        }

    @classmethod
    def _finalize_and_persist_extraction(
        cls,
        *,
        workspace_id: str,
        document_id: str,
        filename: str,
        doc_type: str,
        page_count: int,
        extraction_result: Dict[str, Any],
        line_items_list: List[Dict[str, Any]],
        job_id: Optional[str] = None,
        progress_cb: Optional[Callable[[str, int, str], None]] = None,
        skip_auto_index: bool = False,
        pre_commit_guard: Optional[Callable[[Any], None]] = None,
        post_persist_in_tx: Optional[Callable[[Any], None]] = None,
    ) -> Dict[str, Any]:
        """Run Rule Pack 2026 validations, Semantic Verifier, Data Analyst & save to DB."""
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT status FROM documents WHERE id = ? AND workspace_id = ?",
                (document_id, workspace_id),
            )
            pre_row = cur.fetchone()
            if pre_row and pre_row["status"] in ("approved", "exported"):
                raise PermissionError(
                    "DOCUMENT_LOCKED: Không thể ghi đè bản trích xuất của chứng từ đã duyệt hoặc đã xuất."
                )

        ext_copy = normalize_extraction_date(extraction_result or {})
        items_copy = list(line_items_list or [])
        is_knowledge_doc = (
            ext_copy.get("doc_category") in ("docx_knowledge", "pdf_knowledge")
            or ext_copy.get("invoice_type") == "TAI_LIEU_NOI_BO"
        )

        validations_list: List[Dict[str, Any]] = []
        if not is_knowledge_doc and doc_type != "spreadsheet":
            audit_res = ext_copy.get("audit_results") or {}
            validations_list = cls._build_validations(
                audit_res, ext_copy, workspace_id=workspace_id, document_id=document_id
            )

        if progress_cb and job_id:
            progress_cb(job_id, 90, "5. Tổng hợp báo cáo Data Analyst & kiểm tra ngữ nghĩa...")

        if is_knowledge_doc:
            semantic_audit = {}
            analyst_report = generate_financial_audit_report({
                **ext_copy,
                "document_type": ext_copy.get("doc_category") or "docx_knowledge",
                "filename": filename,
                "line_items": items_copy,
            })
        else:
            verifier = get_semantic_verifier()
            verifier_input = dict(ext_copy)
            verifier_input["workspace_id"] = workspace_id
            verifier_input["document_id"] = document_id
            semantic_audit = verifier.verify(verifier_input) or {}
            analyst_input = dict(ext_copy)
            analyst_input["workspace_id"] = workspace_id
            analyst_input["document_id"] = document_id
            analyst_input["rule_evaluation"] = semantic_audit.get("rule_pack")
            analyst_input["line_items"] = items_copy
            analyst_report = generate_financial_audit_report(analyst_input)

        semantic_audit["analyst_summary"] = analyst_report.get("executive_summary", "")
        semantic_audit["analyst_report"] = analyst_report
        semantic_audit["doc_category"] = ext_copy.get("doc_category") or ext_copy.get("invoice_type", "")
        semantic_audit["buyer_name"] = ext_copy.get("buyer_name", "")

        try:
            raw_obj = json.loads(ext_copy.get("raw_json") or "{}")
            if isinstance(raw_obj, dict):
                raw_obj["analyst_summary"] = analyst_report.get("executive_summary", "")
                raw_obj["analyst_report"] = analyst_report
                raw_obj["doc_category"] = semantic_audit["doc_category"]
                if ext_copy.get("buyer_name"):
                    raw_obj.setdefault("buyer", {})
                    if isinstance(raw_obj["buyer"], dict) and not raw_obj["buyer"].get("name"):
                        raw_obj["buyer"]["name"] = {"value": ext_copy["buyer_name"], "confidence": 0.9}
                ext_copy["raw_json"] = json.dumps(raw_obj, default=str, ensure_ascii=False)
        except Exception:
            pass

        if is_knowledge_doc:
            confidence_summary = {
                "overall_tier": "NOT_APPLICABLE",
                "red_count": 0,
                "yellow_count": 0,
                "green_count": 0,
                "red_fields": [],
                "yellow_fields": [],
                "green_fields": [],
                "field_tiers": {},
            }
        else:
            confidence_summary = cls._evaluate_3tier_confidences(ext_copy, validations_list, semantic_audit)

        cls._save_extractions_to_db(
            document_id,
            ext_copy,
            items_copy,
            validations_list,
            semantic_audit=semantic_audit,
            confidence_summary=confidence_summary,
            skip_auto_index=skip_auto_index,
            doc_type=doc_type,
            page_count=int(page_count or 1),
            pre_commit_guard=pre_commit_guard,
            post_persist_in_tx=post_persist_in_tx,
        )
        return {
            "doc_type": doc_type,
            "page_count": int(page_count or 1),
            "validations_count": len(validations_list),
            "confidence_tier": confidence_summary.get("overall_tier"),
        }

    @classmethod
    def apply_remote_extraction_result(
        cls,
        workspace_id: str,
        document_id: str,
        *,
        doc_type: str,
        page_count: int,
        extraction_result: Dict[str, Any],
        line_items_list: List[Dict[str, Any]],
        skip_auto_index: bool = False,
    ) -> Dict[str, Any]:
        """Validate & persist an extraction payload returned by the stateless remote AI worker."""
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT id, filename FROM documents WHERE id = ? AND workspace_id = ?",
                (document_id, workspace_id),
            )
            doc_row = cur.fetchone()
            if not doc_row:
                raise ValueError("Tài liệu không tồn tại trong workspace hiện tại.")
            filename = doc_row["filename"]

        return cls._finalize_and_persist_extraction(
            workspace_id=workspace_id,
            document_id=document_id,
            filename=filename,
            doc_type=doc_type,
            page_count=page_count,
            extraction_result=extraction_result,
            line_items_list=line_items_list,
            skip_auto_index=skip_auto_index,
        )

    @classmethod
    def _parse_digital_pdf_text(cls, file_bytes: bytes) -> Dict[str, Any]:
        """Extracts structured paragraphs, headings, and page stats from a digital PDF."""
        import fitz
        doc = fitz.open(stream=file_bytes, filetype="pdf")
        pages_text = []
        paragraphs = []
        headings = []
        for idx, page in enumerate(doc):
            txt = (page.get_text("text") or "").strip()
            if not txt:
                continue
            pages_text.append({"page": idx + 1, "text": txt})
            for line in txt.splitlines():
                clean = line.strip()
                if not clean:
                    continue
                paragraphs.append(clean)
                if len(clean) <= 90 and (clean.isupper() or clean[:2] in ("1.", "2.", "3.", "4.", "5.", "I.", "II")):
                    headings.append(clean)
        page_count = len(doc)
        doc.close()
        full_text = "\n".join(paragraphs)
        return {
            "page_count": page_count,
            "word_count": len(full_text.split()),
            "headings": headings[:20],
            "paragraphs": paragraphs,
            "tables": [],
            "pages": pages_text,
            "full_text": full_text,
        }

    @classmethod
    def _parse_spreadsheet(cls, filename: str, file_bytes: bytes) -> tuple:
        """Parses spreadsheet rows into extraction summary and items."""
        import io
        import pandas as pd
        ext = filename.rsplit(".", 1)[-1].lower()
        if ext == "csv":
            df = pd.read_csv(io.BytesIO(file_bytes))
        else:
            df = pd.read_excel(io.BytesIO(file_bytes))

        total_sum = 0.0
        line_items = []
        for idx, row in df.iterrows():
            desc = str(row.get("Tên hàng hóa", row.get("Diễn giải", row.get("Description", f"Dòng {idx+1}"))))
            qty = _safe_cast_to_numeric(row.get("Số lượng", row.get("Quantity", 1)), 1.0)
            amt = _safe_cast_to_numeric(row.get("Thành tiền", row.get("Amount", 0)), 0.0)
            total_sum += amt
            line_items.append({
                "line_no": idx + 1,
                "description": desc,
                "unit": "Lô",
                "quantity": qty,
                "unit_price": amt / max(qty, 1.0),
                "total_amount": amt
            })

        extraction = {
            "invoice_type": "BANG_KE_EXCEL",
            "invoice_number": f"XLS-{filename[:10]}",
            "invoice_date": "",
            "vendor_name": "Bảng kê dữ liệu Excel",
            "vendor_tax_id": "",
            "total_amount": total_sum,
            "raw_json": json.dumps({"rows_count": len(df)}, ensure_ascii=False)
        }
        return extraction, line_items

    @classmethod
    def _build_validations(
        cls,
        audit_res: dict,
        flat: dict,
        workspace_id: Optional[str] = None,
        document_id: Optional[str] = None,
    ) -> list:
        """Constructs validation records backed by Regulation-Aware Rule Pack 2026."""
        validations = []
        # Rule 1: Math check
        total = _safe_cast_to_numeric(flat.get("total_amount", 0))
        net = _safe_cast_to_numeric(flat.get("net_amount", 0))
        vat = _safe_cast_to_numeric(flat.get("vat_amount", 0))
        diff = abs((net + vat) - total) if (net or vat) else 0.0

        validations.append({
            "rule_id": "RULE_MATH_RECONCILE",
            "rule_name": "Kiểm tra Toán học Tổng tiền",
            "category": "Deterministic",
            "status": "PASS" if diff <= 1000.0 else "FAIL",
            "message": f"Sai số toán học: {diff:,.0f} đ (Dung sai cho phép: 1.000đ).",
            "details": {"net": net, "vat": vat, "total": total, "diff": diff},
        })

        # Rule 2: Temporal Non-Cash Payment Check via Rule Pack 2026 (20M pre-2025-07-01 / 5M post-2025-07-01 + same-day aggregate)
        inv_type = str(flat.get("invoice_type") or "").upper()
        is_invoice_scope = inv_type in ("", "HOA_DON_GTGT", "HOA_DON_BAN_HANG", "HOA_DON_XML", "GTGT", "BAN_HANG")
        if is_invoice_scope:
            if workspace_id and document_id:
                rp_res = evaluate_workspace_same_day_non_cash(
                    workspace_id=workspace_id,
                    document_id=document_id,
                    candidate_facts=flat,
                )
            else:
                rp_res = evaluate_vat_input_non_cash(total, flat.get("invoice_date"))

            if rp_res.get("status") != "PASS":
                validations.append({
                    "rule_id": "RULE_NON_CASH_VOUCHER",
                    "rule_name": "Quy định Thanh toán Không dùng tiền mặt",
                    "category": "Semantic",
                    "status": "WARNING",
                    "message": rp_res["message"],
                    "details": {
                        "rule_version": rp_res.get("version"),
                        "legal_basis": rp_res.get("legal_basis"),
                        "threshold_vnd": rp_res.get("threshold_vnd"),
                        "trigger": rp_res.get("trigger"),
                        "missing_facts": rp_res.get("missing_facts", []),
                        "snapshot": rp_res.get("snapshot", {}),
                    },
                })

        # Rule 3: Seller Tax ID Format Check (10 or 13 digits)
        mst = str(flat.get("vendor_tax_id", "")).replace("-", "").strip()
        mst_valid = len(mst) in (10, 13) and mst.isdigit() if mst else False
        validations.append({
            "rule_id": "RULE_MST_FORMAT",
            "rule_name": "Kiểm tra Định dạng Mã số thuế",
            "category": "Deterministic",
            "status": "PASS" if mst_valid else ("FAIL" if mst else "WARNING"),
            "message": f"MST {mst} đúng định dạng 10 hoặc 13 chữ số." if mst_valid else f"MST '{mst}' không đúng chuẩn (phải là 10 hoặc 13 chữ số).",
            "details": {"vendor_tax_id": mst},
        })

        return validations

    @classmethod
    def _evaluate_3tier_confidences(cls, ext: dict, validations: list, semantic_res: dict) -> dict:
        """
        Evaluates 3-tier field confidence badges adhering to Codex Agent conditions:
        - RED: Hard rule fail (math discrepancy > 1000, invalid MST), missing mandatory field, or schema invalid.
        - YELLOW: Needs review / uncalibrated field (free text fields like names/addresses, semantic flags, or confidence < 0.98).
        - GREEN: Low-risk proposal for fast human review (strictly structured fields like invoice_number, vat_rate, quantity
          where hard rule passes AND entity confidence >= 0.98). NOTE: GREEN NEVER AUTO-APPROVES.
        """
        math_pass = all(v["status"] == "PASS" for v in validations if v["rule_id"] == "RULE_MATH_RECONCILE")
        mst_pass = all(v["status"] == "PASS" for v in validations if v["rule_id"] == "RULE_MST_FORMAT")

        field_tiers = {}

        # 1. Total amount
        total = _safe_cast_to_numeric(ext.get("total_amount", 0))
        if total <= 0 or not math_pass:
            field_tiers["total_amount"] = {"tier": "RED", "reason": "Tổng tiền sai lệch toán học hoặc <= 0đ."}
        else:
            field_tiers["total_amount"] = {"tier": "GREEN", "reason": "Khớp chuẩn toán học (dung sai <= 1.000đ)."}

        # 2. Net amount
        if not math_pass:
            field_tiers["net_amount"] = {"tier": "RED", "reason": "Tiền trước thuế không khớp công thức."}
        else:
            field_tiers["net_amount"] = {"tier": "GREEN", "reason": "Khớp chuẩn toán học."}

        # 3. VAT amount
        if not math_pass:
            field_tiers["vat_amount"] = {"tier": "RED", "reason": "Tiền thuế GTGT không khớp công thức."}
        else:
            field_tiers["vat_amount"] = {"tier": "GREEN", "reason": "Khớp chuẩn toán học."}

        # 4. Vendor tax ID
        if not mst_pass:
            field_tiers["vendor_tax_id"] = {"tier": "RED", "reason": "Mã số thuế bên bán không đúng 10 hoặc 13 số."}
        else:
            field_tiers["vendor_tax_id"] = {"tier": "GREEN", "reason": "Mã số thuế đúng chuẩn 10/13 số."}

        # 5. Free-text fields on unseen layouts (Vendor name, address, buyer name, address)
        for fld in ("vendor_name", "vendor_address", "buyer_name", "buyer_address"):
            val = str(ext.get(fld, "")).strip()
            if not val and fld == "vendor_name":
                field_tiers[fld] = {"tier": "RED", "reason": "Thiếu thông tin đơn vị bán hàng."}
            else:
                field_tiers[fld] = {"tier": "YELLOW", "reason": "Trường văn bản tự do: Cần kế toán viên đối chiếu trực quan."}

        # 6. Invoice number & date
        inv_no = str(ext.get("invoice_number", "")).strip()
        field_tiers["invoice_number"] = {"tier": "GREEN" if inv_no else "RED", "reason": "Có số hóa đơn." if inv_no else "Thiếu số hóa đơn."}

        inv_date = str(ext.get("invoice_date", "")).strip()
        field_tiers["invoice_date"] = {"tier": "GREEN" if inv_date else "RED", "reason": "Định dạng ngày hợp lệ." if inv_date else "Thiếu ngày hóa đơn."}

        # 7. Semantic flags check
        if semantic_res.get("flags"):
            for flag in semantic_res["flags"]:
                if "SENSITIVE" in flag:
                    field_tiers["line_items"] = {"tier": "YELLOW", "reason": "Có mặt hàng nhạy cảm cần giải trình."}

        reds = [k for k, v in field_tiers.items() if v["tier"] == "RED"]
        yellows = [k for k, v in field_tiers.items() if v["tier"] == "YELLOW"]
        greens = [k for k, v in field_tiers.items() if v["tier"] == "GREEN"]

        overall = "RED" if reds else ("YELLOW" if yellows else "GREEN")
        return {
            "overall_tier": overall,
            "red_count": len(reds),
            "yellow_count": len(yellows),
            "green_count": len(greens),
            "red_fields": reds,
            "yellow_fields": yellows,
            "green_fields": greens,
            "field_tiers": field_tiers,
        }

    @classmethod
    def _save_extractions_to_db(
        cls,
        document_id: str,
        ext: dict,
        items: list,
        validations: list,
        semantic_audit: Optional[dict] = None,
        confidence_summary: Optional[dict] = None,
        skip_auto_index: bool = False,
        doc_type: Optional[str] = None,
        page_count: Optional[int] = None,
        *,
        pre_commit_guard: Optional[Callable[[Any], None]] = None,
        post_persist_in_tx: Optional[Callable[[Any], None]] = None,
    ):
        """Saves extraction record, line items, validations, and semantic audit into SQLite."""
        ext = normalize_extraction_date(ext)
        is_knowledge_doc = (
            ext.get("doc_category") in ("docx_knowledge", "pdf_knowledge")
            or ext.get("invoice_type") == "TAI_LIEU_NOI_BO"
        )
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, lock_key=f"doc_lock:{document_id}")
            if pre_commit_guard is not None:
                pre_commit_guard(cur)
            cur.execute("SELECT status FROM documents WHERE id = ?", (document_id,))
            doc_status_row = cur.fetchone()
            if doc_status_row and doc_status_row["status"] in ("approved", "exported"):
                raise PermissionError(
                    "DOCUMENT_LOCKED: Không thể ghi đè bản trích xuất của chứng từ đã duyệt hoặc đã xuất."
                )
            cur.execute("""
                SELECT e.invoice_date, e.vendor_tax_id
                FROM extractions e JOIN documents d ON d.id = e.document_id
                WHERE d.id = ? AND e.is_current = 1
            """, (document_id,))
            previous = cur.fetchone()
            # Check current version
            cur.execute("SELECT COALESCE(MAX(version), 0) + 1 as next_ver FROM extractions WHERE document_id = ?", (document_id,))
            next_ver = cur.fetchone()["next_ver"]

            # Mark old versions as not current
            cur.execute("UPDATE extractions SET is_current = 0 WHERE document_id = ?", (document_id,))

            ext_id = f"ext_{uuid.uuid4().hex[:12]}"
            total_amt = _safe_cast_to_numeric(ext.get("total_amount", 0))
            net_amt = _safe_cast_to_numeric(ext.get("net_amount", 0))
            vat_amt = _safe_cast_to_numeric(ext.get("vat_amount", 0))
            conf = float(ext.get("confidence", 0.95))

            cur.execute("""
                INSERT INTO extractions (
                    id, document_id, version, is_current, engine, invoice_type,
                    invoice_number, invoice_series, invoice_date, vendor_name, vendor_tax_id,
                    buyer_name, buyer_tax_id, payment_method,
                    net_amount, vat_rate, vat_amount, total_amount, currency,
                    confidence_score, raw_json, semantic_audit, confidence_summary
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'VND', ?, ?, ?, ?)
            """, (
                ext_id, document_id, next_ver,
                ext.get("extraction_engine") or "unknown",
                ext.get("invoice_type", "HOA_DON_GTGT"),
                ext.get("invoice_number", ""),
                ext.get("invoice_series", ""),
                ext.get("invoice_date", ""),
                ext.get("vendor_name", ""),
                ext.get("vendor_tax_id", ""),
                ext.get("buyer_name", ""),
                ext.get("buyer_tax_id", ""),
                ext.get("payment_method", ""),
                net_amt, (ext.get("vat_rate") if is_knowledge_doc else ext.get("vat_rate", "10%")), vat_amt, total_amt,
                conf, ext.get("raw_json", "{}"),
                json.dumps(semantic_audit or {}, ensure_ascii=False),
                json.dumps(confidence_summary or {}, ensure_ascii=False)
            ))

            # Knowledge prose is indexed and available without invoice approval.
            # Financial documents remain drafts until a human reviews them.
            document_status = "extracted" if is_knowledge_doc else "needs_review"
            if doc_type is not None and page_count is not None:
                cur.execute("""
                    UPDATE documents
                    SET doc_type = ?, page_count = ?, status = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND status NOT IN ('approved', 'rejected', 'exported')
                """, (doc_type, int(page_count or 1), document_status, document_id))
            else:
                cur.execute("""
                    UPDATE documents
                    SET status = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND status NOT IN ('approved', 'rejected', 'exported')
                """, (document_status, document_id))

            # Insert line items (Key-value synchronized: description/name, total_amount/total/amount)
            for idx, it in enumerate(items):
                desc = str(it.get("description") or it.get("name") or "Hàng hóa/Dịch vụ").replace("~", " ").strip()
                unit = str(it.get("unit") or "ĐVT").replace("~", " ").strip()
                qty = _safe_cast_to_numeric(it.get("quantity", 1))
                unit_price = _safe_cast_to_numeric(it.get("unit_price", 0))
                row_total = _safe_cast_to_numeric(it.get("total_amount", it.get("total", it.get("amount", 0))))
                cur.execute("""
                    INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, total_amount, vat_rate, vat_amount)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    f"item_{uuid.uuid4().hex[:10]}", ext_id,
                    it.get("line_no", idx + 1),
                    desc,
                    unit,
                    qty,
                    unit_price,
                    row_total,
                    str(it["vat_rate"]) if it.get("vat_rate") is not None else None,
                    _safe_cast_to_numeric(it.get("vat_amount"), 0.0),
                ))

            # Insert validations (single clean pass)
            for v in validations:
                cur.execute("""
                    INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message, details_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    f"val_{uuid.uuid4().hex[:10]}", ext_id,
                    v["rule_id"], v["rule_name"], v["category"], v["status"], v["message"],
                    json.dumps(v.get("details") or {}, ensure_ascii=False),
                ))

            cur.execute("SELECT workspace_id FROM documents WHERE id = ?", (document_id,))
            workspace = cur.fetchone()
            if workspace:
                refresh_non_cash_validations(
                    cur, workspace["workspace_id"], document_id,
                    previous=dict(previous) if previous else None,
                )
            if post_persist_in_tx is not None:
                post_persist_in_tx(cur)

        # Auto-index into Knowledge Base upon extraction (deferred for high-speed ZIP Fast-Lane)
        if not skip_auto_index:
            try:
                from src.rag.kb_service import KBService
                KBService.index_document(document_id)
            except Exception:
                pass
