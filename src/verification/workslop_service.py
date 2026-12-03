# -*- coding: utf-8 -*-
"""
Workslop Verification Service (MVP 2 — SP27AI28 / ADR-031).
===========================================================
Orchestrates reference-grounded verification runs with:
- strict `workspace_id = ?` tenant isolation
- locked `reference_manifest_json` (document_id + source_version)
- deterministic idempotency_key
- Fast Offline default (`fts5_bm25` + `NumericTableChecker`)
- optional `use_embedding_rrf` & `use_selective_nli` behind feature flags + RAM Guard
"""
import copy
import hashlib
import json
import logging
import math
import re
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from src.database import begin_write_lock, get_db_cursor
from src.verification.claim_extractor import AtomicClaimExtractor
from src.verification.evidence_store import EvidenceStore, parse_vn_numeric_with_unit
from src.verification.numeric_table_checker import NumericTableChecker
from src.verification.source_snapshot import lock_source_snapshot, read_source_snapshot

logger = logging.getLogger("invoice_api.workslop_service")

PIPELINE_VERSION = "workslop_v2a_verified"
NLI_MIN_FREE_RAM_MB = 1200.0
_MAX_SIGNED_INT64 = (1 << 63) - 1


def _parse_safe_positive_int(val: Any) -> Optional[int]:
    """Parses a bounded positive 64-bit signed integer (1..2^63-1) without float OverflowError."""
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val if 1 <= val <= _MAX_SIGNED_INT64 else None
    if isinstance(val, float):
        if not math.isfinite(val) or val < 1.0 or val >= float(1 << 63):
            return None
        try:
            int_val = int(val)
        except (TypeError, ValueError, OverflowError):
            return None
        return int_val if 1 <= int_val <= _MAX_SIGNED_INT64 else None
    return None


def _safe_finite_float(val: Any) -> Optional[float]:
    """Converts int/float (excluding bool) to finite float, returning None on OverflowError/non-finite."""
    if isinstance(val, bool) or val is None or not isinstance(val, (int, float)):
        return None
    try:
        fval = float(val)
    except (TypeError, ValueError, OverflowError):
        return None
    return fval if math.isfinite(fval) else None


def safe_json_loads(raw: Any, default: Any, expected_type: Optional[type] = None) -> Any:
    """Safely parses JSON strings or validates already-decoded objects against `expected_type`."""
    if raw is None:
        return copy.deepcopy(default)
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return copy.deepcopy(default)
        try:
            val = json.loads(s)
        except (TypeError, ValueError):
            return copy.deepcopy(default)
    else:
        val = raw
    if expected_type is not None and not isinstance(val, expected_type):
        return copy.deepcopy(default)
    return val


def compute_document_page_count(doc_row: Dict[str, Any], raw_obj: Optional[Dict[str, Any]] = None) -> int:
    """Computes accurate page count for a document from PDF on disk or stored metadata."""
    filename = str(doc_row.get("filename") or "")
    mime_type = str(doc_row.get("mime_type") or "").lower()
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    file_path = doc_row.get("file_path")

    if (ext == "pdf" or "pdf" in mime_type) and isinstance(file_path, str) and file_path.strip():
        try:
            from src.services.storage import StorageService
            import fitz

            fp = file_path.strip()
            pdf_doc = None
            if StorageService.is_remote_uri(fp):
                pdf_bytes = StorageService.read_bytes(fp)
                pdf_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            else:
                abs_path = StorageService.get_absolute_path(fp)
                if abs_path.is_file():
                    pdf_doc = fitz.open(str(abs_path))
            if pdf_doc is not None:
                try:
                    if len(pdf_doc) > 0:
                        return len(pdf_doc)
                finally:
                    pdf_doc.close()
        except Exception:
            pass

    candidates = [1]
    parsed_db_pc = _parse_safe_positive_int(doc_row.get("page_count"))
    if parsed_db_pc is not None:
        candidates.append(parsed_db_pc)

    if isinstance(raw_obj, dict):
        parsed_raw_pc = _parse_safe_positive_int(raw_obj.get("page_count"))
        if parsed_raw_pc is not None:
            candidates.append(parsed_raw_pc)
        pages = raw_obj.get("pages")
        if isinstance(pages, list) and pages:
            candidates.append(len(pages))
            for p in pages:
                if isinstance(p, dict):
                    parsed_pg = _parse_safe_positive_int(p.get("page"))
                    if parsed_pg is not None:
                        candidates.append(parsed_pg)
    return max(candidates)


def _get_process_ram_mb() -> float:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / (1024 * 1024), 2)
    except Exception:
        return 0.0


def _get_available_ram_mb() -> float:
    try:
        import psutil
        return round(psutil.virtual_memory().available / (1024 * 1024), 2)
    except Exception:
        return 2048.0


class WorkslopVerificationService:
    """
    Core orchestrator for SP27AI28 Workslop Guard verification runs.
    """

    @classmethod
    def run_verification(
        cls,
        workspace_id: str,
        draft_document_id: str,
        reference_document_ids: List[str],
        *,
        created_by: Optional[str] = None,
        draft_text_override: Optional[str] = None,
        use_embedding_rrf: bool = False,
        use_selective_nli: bool = False,
        force_rerun: bool = False,
        top_k: int = 8,
    ) -> Dict[str, Any]:
        """
        Executes (or returns idempotent cached) verification run for `draft_document_id`
        strictly grounded against `reference_document_ids` inside `workspace_id`.
        """
        t0 = time.perf_counter()
        ref_ids = sorted({str(r).strip() for r in (reference_document_ids or []) if str(r).strip()})
        if not ref_ids:
            raise ValueError("Cần chỉ định ít nhất 1 tài liệu tham chiếu (reference_document_ids).")

        # 1. Verify strict tenant ownership of draft & all reference documents
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT id FROM documents WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL",
                (draft_document_id, workspace_id),
            )
            if not cur.fetchone():
                raise LookupError("Tài liệu nháp không khả dụng trong workspace này.")

            placeholders = ",".join("?" for _ in ref_ids)
            cur.execute(
                f"SELECT id FROM documents WHERE workspace_id = ? AND deleted_at IS NULL AND id IN ({placeholders})",
                (workspace_id, *ref_ids),
            )
            found_refs = {r["id"] for r in cur.fetchall()}
            if len(found_refs) != len(ref_ids):
                raise LookupError("Tài liệu tham chiếu không khả dụng trong workspace này.")

        if draft_document_id in ref_ids:
            raise ValueError("Tài liệu nháp phải tách biệt với tài liệu tham chiếu.")

        fts_ok = EvidenceStore.ensure_fts5()
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"workslop:{workspace_id}")
            # 2. Index reference documents & lock (document_id, source_version) manifest
            manifest = []
            for rid in ref_ids:
                idx_res = EvidenceStore.index_document_in_transaction(cur, workspace_id, rid, fts_ok, force=True)
                manifest.append({
                    "document_id": rid,
                    "source_version": idx_res["source_version"],
                    "indexed_units": idx_res["indexed_units"],
                })

            draft_version, extracted_claims = AtomicClaimExtractor.extract_from_draft_document(
                workspace_id,
                draft_document_id,
                draft_text_override=draft_text_override,
            )

            # 3. Compute config_hash and deterministic idempotency_key
            config_obj = {
                "pipeline_version": PIPELINE_VERSION,
                "use_embedding_rrf": bool(use_embedding_rrf),
                "use_selective_nli": bool(use_selective_nli),
                "top_k": int(top_k),
                "override_hash": hashlib.sha256((draft_text_override or "").encode("utf-8")).hexdigest()[:16],
            }
            config_hash = hashlib.sha256(json.dumps(config_obj, sort_keys=True).encode("utf-8")).hexdigest()[:16]
            manifest_sig = json.dumps(
                [{"document_id": m["document_id"], "source_version": m["source_version"]} for m in manifest],
                sort_keys=True,
            )
            idempotency_key = hashlib.sha256(
                f"{workspace_id}|{draft_document_id}|v{draft_version}|{manifest_sig}|{config_hash}".encode("utf-8")
            ).hexdigest()[:32]

            run_id = f"vrun_{uuid.uuid4().hex[:12]}"
            effective_idem = idempotency_key if not force_rerun else f"{idempotency_key}_{uuid.uuid4().hex[:6]}"
            now_iso = datetime.utcnow().isoformat()
            cur.execute(
                """
                INSERT INTO verification_runs (
                    id, workspace_id, draft_document_id, draft_version,
                    reference_manifest_json, idempotency_key, pipeline_version,
                    config_hash, retrieval_mode, created_by, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'fts5_bm25', ?, 'running', ?)
                ON CONFLICT(workspace_id, idempotency_key) DO NOTHING
                """,
                (
                    run_id, workspace_id, draft_document_id, draft_version,
                    json.dumps(manifest, ensure_ascii=False), effective_idem,
                    PIPELINE_VERSION, config_hash, created_by, now_iso,
                ),
            )
            replay_id = None
            if cur.rowcount == 0:
                cur.execute(
                    "SELECT id FROM verification_runs WHERE workspace_id = ? AND idempotency_key = ?",
                    (workspace_id, effective_idem),
                )
                replay_id = cur.fetchone()["id"]
            else:
                lock_source_snapshot(cur, workspace_id, draft_document_id, draft_version)
                for source in manifest:
                    lock_source_snapshot(cur, workspace_id, source["document_id"], source["source_version"])
        if replay_id:
            cached = cls.get_run(workspace_id, replay_id)
            cached["idempotent_replay"] = True
            return cached

        # 4. Verify each atomic claim against locked manifest
        observed_modes = set()
        nli_skipped_reason = None
        allow_embedding = use_embedding_rrf and _get_available_ram_mb() >= NLI_MIN_FREE_RAM_MB
        if use_selective_nli:
            avail_mb = _get_available_ram_mb()
            if avail_mb < NLI_MIN_FREE_RAM_MB:
                nli_skipped_reason = f"RAM_GUARD_TRIGGERED (avail={avail_mb}MB < {NLI_MIN_FREE_RAM_MB}MB)"
                logger.warning("[WorkslopGuard] Selective NLI skipped: %s", nli_skipped_reason)
            else:
                nli_skipped_reason = "NLI_NOT_IMPLEMENTED"

        counts = {"Supported": 0, "Contradicted": 0, "Unverified": 0}
        sev_counts = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}

        try:
            evaluated = []
            for claim in extracted_claims:
                query_str = " ".join(claim.get(key, "") for key in ("subject", "attribute", "period", "claim_text"))
                hits, mode = EvidenceStore.search(
                    workspace_id, manifest, query_str, top_k=top_k,
                    use_embedding_rrf=allow_embedding, claim=claim,
                )
                observed_modes.add(mode)
                evaluated.append((claim, NumericTableChecker.verify_claim(claim, hits), mode))
            with get_db_cursor(commit=True) as cur:
                for claim, result, mode in evaluated:
                    verdict = result["verdict"]
                    severity = result["severity"]
                    counts[verdict] = counts.get(verdict, 0) + 1
                    sev_counts[severity] = sev_counts.get(severity, 0) + 1

                    claim_id = f"clm_{uuid.uuid4().hex[:12]}"
                    cur.execute(
                        """
                        INSERT INTO document_claims (
                            id, workspace_id, run_id, ordinal, claim_text, claim_type,
                            subject, attribute, anchor_json, normalized_value, unit,
                            period, qualifier, verdict, severity, severity_score,
                            reason_code, explanation
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            claim_id, workspace_id, run_id, claim["ordinal"],
                            claim["claim_text"], claim["claim_type"],
                            claim.get("subject", ""), claim.get("attribute", ""),
                            claim.get("anchor_json", "{}"), claim.get("normalized_value"),
                            claim.get("unit", ""), claim.get("period", ""),
                            claim.get("qualifier", ""), verdict, severity,
                            result["severity_score"], result["reason_code"],
                            result["explanation"],
                        ),
                    )

                    for ev in result["evidences"]:
                        cur.execute(
                            """
                            INSERT INTO claim_evidences (
                                id, workspace_id, claim_id, evidence_unit_id,
                                source_document_id, source_version, locator_json,
                                excerpt, normalized_value, unit, retrieval_method,
                                rank, score, relation
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                f"cev_{uuid.uuid4().hex[:12]}", workspace_id, claim_id,
                                ev.get("id"), ev["document_id"], int(ev.get("source_version") or 1),
                                ev.get("locator_json", "{}"), str(ev.get("text_content") or "")[:500],
                                ev.get("normalized_value"), ev.get("unit", ""),
                                ev.get("retrieval_method", mode), int(ev.get("rank") or 1),
                                float(ev.get("score") or 0.0), ev.get("relation", "context"),
                            ),
                        )

                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                retrieval_mode_final = ",".join(sorted(observed_modes)) if observed_modes else "fts5_bm25"
                summary = {
                    "total_claims": len(extracted_claims),
                    "supported_count": counts["Supported"],
                    "contradicted_count": counts["Contradicted"],
                    "unverified_count": counts["Unverified"],
                    "severity_breakdown": sev_counts,
                    "retrieval_mode": retrieval_mode_final,
                    "use_embedding_rrf": bool(use_embedding_rrf),
                    "embedding_skipped_reason": (
                        "RAM_GUARD_TRIGGERED" if use_embedding_rrf and not allow_embedding
                        else "LOCAL_E5_UNAVAILABLE_OR_NO_CANDIDATES"
                        if allow_embedding and not any("e5_rrf" in mode for mode in observed_modes)
                        else None
                    ),
                    "use_selective_nli": bool(use_selective_nli),
                    "nli_skipped_reason": nli_skipped_reason,
                    "elapsed_ms": elapsed_ms,
                    "process_ram_mb": _get_process_ram_mb(),
                }
                cur.execute(
                    """
                    UPDATE verification_runs
                    SET status = 'completed', retrieval_mode = ?, summary_json = ?, finished_at = ?
                    WHERE id = ? AND workspace_id = ?
                    """,
                    (
                        retrieval_mode_final,
                        json.dumps(summary, ensure_ascii=False),
                        datetime.utcnow().isoformat(),
                        run_id,
                        workspace_id,
                    ),
                )
        except Exception:
            logger.exception("Workslop verification failed (run_id=%s)", run_id)
            with get_db_cursor(commit=True) as cur:
                cur.execute(
                    """
                    UPDATE verification_runs
                    SET status = 'failed', error_message = ?, finished_at = ?, idempotency_key = ?
                    WHERE id = ? AND workspace_id = ?
                    """,
                    ("Không thể hoàn tất đợt kiểm chứng.", datetime.utcnow().isoformat(),
                     f"{effective_idem}_{run_id}", run_id, workspace_id),
                )
            raise

        out = cls.get_run(workspace_id, run_id)
        out["idempotent_replay"] = False
        return out

    @classmethod
    def get_run(cls, workspace_id: str, run_id: str) -> Optional[Dict[str, Any]]:
        """Fetches a verification run with all claims and grounded evidences (tenant-locked)."""
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT * FROM verification_runs WHERE id = ? AND workspace_id = ? LIMIT 1",
                (run_id, workspace_id),
            )
            run_row = cur.fetchone()
            if not run_row:
                return None
            run = dict(run_row)
            if run.get("error_message"):
                run["error_message"] = "Không thể hoàn tất đợt kiểm chứng."
            run["reference_manifest"] = safe_json_loads(run.get("reference_manifest_json"), [], list)
            run["summary"] = safe_json_loads(run.get("summary_json"), {}, dict)

            cur.execute(
                """
                SELECT * FROM document_claims
                WHERE workspace_id = ? AND run_id = ?
                ORDER BY ordinal ASC
                """,
                (workspace_id, run_id),
            )
            claims = []
            for crow in cur.fetchall():
                c = dict(crow)
                c["anchor"] = safe_json_loads(c.get("anchor_json"), {}, dict)
                cur.execute(
                    """
                    SELECT * FROM claim_evidences
                    WHERE workspace_id = ? AND claim_id = ?
                    ORDER BY rank ASC
                    """,
                    (workspace_id, c["id"]),
                )
                ev_list = []
                for erow in cur.fetchall():
                    e = dict(erow)
                    e["locator"] = safe_json_loads(e.get("locator_json"), {}, dict)
                    ev_list.append(e)
                c["evidences"] = ev_list
                claims.append(c)

            run["claims"] = claims
            return run

    @classmethod
    def list_runs(cls, workspace_id: str, draft_document_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists verification runs in a workspace (optionally filtered by draft_document_id)."""
        with get_db_cursor(commit=False) as cur:
            if draft_document_id:
                cur.execute(
                    """
                    SELECT * FROM verification_runs
                    WHERE workspace_id = ? AND draft_document_id = ?
                    ORDER BY created_at DESC
                    """,
                    (workspace_id, draft_document_id),
                )
            else:
                cur.execute(
                    """
                    SELECT * FROM verification_runs
                    WHERE workspace_id = ?
                    ORDER BY created_at DESC
                    """,
                    (workspace_id,),
                )
            items = []
            for r in cur.fetchall():
                d = dict(r)
                if d.get("error_message"):
                    d["error_message"] = "Không thể hoàn tất đợt kiểm chứng."
                d["reference_manifest"] = safe_json_loads(d.get("reference_manifest_json"), [], list)
                d["summary"] = safe_json_loads(d.get("summary_json"), {}, dict)
                items.append(d)
            return items

    @staticmethod
    def _reconstruct_text_with_offsets(spans: List[Tuple[int, int, str]]) -> str:
        """Reconstructs text from `(start, end, text)` Unicode code-point spans preserving indices."""
        if not spans:
            return ""
        sorted_spans = sorted(spans, key=lambda x: (x[0], x[1]))
        parts: List[str] = []
        cursor = 0
        for start, _end, txt in sorted_spans:
            if start > cursor:
                gap = start - cursor
                if cursor == 0:
                    parts.append(" " * gap)
                else:
                    parts.append("\n" + " " * (gap - 1))
                cursor = start
            elif start < cursor:
                continue
            parts.append(txt)
            cursor = start + len(txt)
        return "".join(parts)

    @classmethod
    def _reconstruct_snapshot_from_evidence_units(
        cls,
        doc_row: Dict[str, Any],
        source_version: int,
        parsed_evidence_units: List[Dict[str, Any]],
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
        """
        Reconstructs locked extraction, line_items, and raw_obj (entities_bbox, tables,
        offset-preserving pages/full_text) from immutable `evidence_units` when the
        `extractions` row was mutated in-place (e.g. via optimistic field edit).
        """
        str_fields = {
            "vendor_name", "vendor_tax_id", "buyer_name", "buyer_tax_id",
            "invoice_number", "invoice_date", "vat_rate",
        }
        num_fields = {"net_amount", "vat_amount", "total_amount"}
        bctc_fields = {"total_assets", "revenue", "net_profit", "equity"}

        extraction_dict: Dict[str, Any] = {
            "id": None,
            "document_id": doc_row["id"],
            "version": source_version,
            "is_current": 0,
            "reconstructed_from_evidence": True,
            "invoice_type": doc_row.get("doc_type") or "",
            "invoice_number": "",
            "invoice_series": "",
            "invoice_date": "",
            "vendor_name": "",
            "vendor_tax_id": "",
            "buyer_name": "",
            "buyer_tax_id": "",
            "net_amount": None,
            "vat_rate": "",
            "vat_amount": None,
            "total_amount": None,
            "currency": "VND",
            "semantic_audit": {},
            "confidence_summary": {},
        }
        entities_bbox: Dict[str, Any] = {}
        raw_obj: Dict[str, Any] = {}

        line_items_map: Dict[int, Dict[str, Any]] = {}
        line_item_bboxes: Dict[int, Any] = {}
        tables_map: Dict[int, Dict[str, Any]] = {}
        page_spans: Dict[int, List[Tuple[int, int, str]]] = {}
        page_fallback_lines: Dict[int, List[str]] = {}
        doc_spans: List[Tuple[int, int, str]] = []
        doc_fallback_lines: List[str] = []

        for unit in parsed_evidence_units:
            utype = unit.get("unit_type")
            locator = unit.get("locator") if isinstance(unit.get("locator"), dict) else {}
            text_content = str(unit.get("text_content") or "")
            header_path = str(unit.get("header_path") or "")
            norm_val = unit.get("normalized_value")
            unit_str = str(unit.get("unit") or "")

            if utype == "field":
                fkey = locator.get("field")
                if not fkey:
                    continue
                prefix = f"{header_path}: " if header_path else ""
                if prefix and text_content.startswith(prefix):
                    raw_val = text_content[len(prefix):].strip()
                elif ":" in text_content:
                    raw_val = text_content.split(":", 1)[1].strip()
                else:
                    raw_val = text_content.strip()

                if fkey in str_fields:
                    extraction_dict[fkey] = raw_val or (str(unit.get("period") or "") if fkey == "invoice_date" else "")
                elif fkey in num_fields:
                    norm_f = _safe_finite_float(norm_val)
                    if norm_f is not None:
                        extraction_dict[fkey] = norm_f
                    else:
                        parsed_num, _ = parse_vn_numeric_with_unit(raw_val)
                        extraction_dict[fkey] = parsed_num
                    if unit_str:
                        extraction_dict["currency"] = unit_str
                elif fkey in bctc_fields:
                    norm_f = _safe_finite_float(norm_val)
                    if norm_f is not None:
                        raw_obj[fkey] = norm_f
                    else:
                        raw_obj[fkey] = raw_val

                if locator.get("kind") == "bbox" and isinstance(locator.get("bbox_0_1000"), list):
                    page_no = _parse_safe_positive_int(locator.get("page")) or 1
                    entities_bbox[fkey] = {"page": page_no, "bbox": locator["bbox_0_1000"]}

            elif utype in ("table_row", "table_cell"):
                table_id = str(locator.get("table_id") or "")
                row_no = _parse_safe_positive_int(locator.get("row")) or 1

                if table_id == "line_items":
                    entry = line_items_map.setdefault(row_no, {
                        "line_no": row_no,
                        "description": "",
                        "unit": "",
                        "quantity": None,
                        "unit_price": None,
                        "total_amount": None,
                        "vat_amount": None,
                    })
                    loc_hp = locator.get("header_path") if isinstance(locator.get("header_path"), list) else []
                    if utype == "table_row":
                        if len(loc_hp) >= 2 and loc_hp[1] and not entry["description"]:
                            entry["description"] = str(loc_hp[1])
                        elif not entry["description"] and text_content:
                            m_desc = re.match(r"^Dòng\s+\d+:\s*(.*?)\s*\|", text_content)
                            if m_desc:
                                entry["description"] = m_desc.group(1).strip()
                    else:
                        if len(loc_hp) >= 1 and loc_hp[0] and not entry["description"]:
                            entry["description"] = str(loc_hp[0])
                        col_key = str(locator.get("column") or "")
                        if col_key in ("quantity", "unit_price", "total_amount", "vat_amount"):
                            norm_f = _safe_finite_float(norm_val)
                            if norm_f is not None:
                                entry[col_key] = norm_f
                            else:
                                after_colon = text_content.split(":", 1)[1].strip() if ":" in text_content else text_content
                                parsed_num, _ = parse_vn_numeric_with_unit(after_colon)
                                entry[col_key] = parsed_num

                    if isinstance(locator.get("bbox_0_1000"), list) and row_no not in line_item_bboxes:
                        page_no = _parse_safe_positive_int(locator.get("page")) or 1
                        line_item_bboxes[row_no] = (
                            {"page": page_no, "bbox": locator["bbox_0_1000"]}
                            if page_no > 1
                            else locator["bbox_0_1000"]
                        )
                else:
                    m_tbl = re.match(r"^table_(\d+)$", table_id)
                    if m_tbl:
                        t_idx = int(m_tbl.group(1))
                        tbl_page = _parse_safe_positive_int(locator.get("page"))
                        tbl_bucket = tables_map.setdefault(t_idx, {
                            "page": tbl_page,
                            "headers": {},
                            "rows": {},
                        })
                        if tbl_bucket["page"] is None and tbl_page is not None:
                            tbl_bucket["page"] = tbl_page
                        row_cells = tbl_bucket["rows"].setdefault(row_no, {})
                        loc_hp = locator.get("header_path") if isinstance(locator.get("header_path"), list) else []
                        if utype == "table_row":
                            if len(loc_hp) >= 2 and loc_hp[1]:
                                row_cells.setdefault(0, str(loc_hp[1]))
                        else:
                            col_idx = locator.get("column")
                            if isinstance(col_idx, int) and not isinstance(col_idx, bool) and col_idx >= 1:
                                row_lbl = str(loc_hp[0]) if len(loc_hp) >= 1 else f"Hàng {row_no}"
                                col_hdr = str(loc_hp[1]) if len(loc_hp) >= 2 else f"Cột {col_idx + 1}"
                                row_cells.setdefault(0, row_lbl)
                                tbl_bucket["headers"].setdefault(col_idx, col_hdr)
                                cell_prefix = f"{row_lbl} — {col_hdr}: "
                                if text_content.startswith(cell_prefix):
                                    cell_val = text_content[len(cell_prefix):].strip()
                                elif ":" in text_content:
                                    cell_val = text_content.split(":", 1)[1].strip()
                                else:
                                    cell_val = text_content.strip()
                                row_cells[col_idx] = cell_val

            elif utype == "paragraph":
                page_no = _parse_safe_positive_int(locator.get("page")) or 1
                start_pos = locator.get("start")
                end_pos = locator.get("end")
                has_offsets = (
                    isinstance(start_pos, int) and not isinstance(start_pos, bool) and start_pos >= 0
                    and isinstance(end_pos, int) and not isinstance(end_pos, bool) and end_pos >= start_pos
                )
                if locator.get("text_scope") == "page_text":
                    if has_offsets:
                        page_spans.setdefault(page_no, []).append((start_pos, end_pos, text_content))
                    else:
                        page_fallback_lines.setdefault(page_no, []).append(text_content)
                else:
                    if has_offsets:
                        doc_spans.append((start_pos, end_pos, text_content))
                    else:
                        doc_fallback_lines.append(text_content)

        # Finalize line_items + entities_bbox["items"]
        line_items_list: List[Dict[str, Any]] = []
        item_bboxes_list: List[Any] = []
        for r_no in sorted(line_items_map.keys()):
            it = line_items_map[r_no]
            bbox_entry = line_item_bboxes.get(r_no)
            if bbox_entry is not None:
                it["bbox"] = bbox_entry
            item_bboxes_list.append(bbox_entry)
            line_items_list.append(it)
        if any(b is not None for b in item_bboxes_list):
            entities_bbox["items"] = item_bboxes_list

        # Finalize tables
        reconstructed_tables: List[Dict[str, Any]] = []
        for t_idx in sorted(tables_map.keys()):
            tb = tables_map[t_idx]
            max_col = max([0, *tb["headers"].keys(), *(c for r in tb["rows"].values() for c in r.keys())])
            header_row = ["Chỉ tiêu"] + [tb["headers"].get(c, f"Cột {c + 1}") for c in range(1, max_col + 1)]
            table_rows = [header_row]
            for r_idx in sorted(tb["rows"].keys()):
                rc = tb["rows"][r_idx]
                table_rows.append([rc.get(c, "") for c in range(0, max_col + 1)])
            t_obj: Dict[str, Any] = {"rows": table_rows}
            if tb["page"] is not None:
                t_obj["page"] = tb["page"]
            reconstructed_tables.append(t_obj)
        if reconstructed_tables:
            raw_obj["tables"] = reconstructed_tables

        # Finalize pages / paragraphs / full_text preserving offsets
        if page_spans or page_fallback_lines:
            all_page_nos = sorted(set(page_spans.keys()) | set(page_fallback_lines.keys()))
            pages_out: List[Dict[str, Any]] = []
            for p_no in all_page_nos:
                if page_spans.get(p_no):
                    p_txt = cls._reconstruct_text_with_offsets(page_spans[p_no])
                else:
                    p_txt = "\n".join(page_fallback_lines.get(p_no, []))
                pages_out.append({"page": p_no, "text": p_txt})
            raw_obj["pages"] = pages_out
            raw_obj["page_count"] = max(all_page_nos)
            if not doc_spans and not doc_fallback_lines:
                raw_obj["full_text"] = "\n".join(p["text"] for p in pages_out)

        if doc_spans or doc_fallback_lines:
            if doc_spans:
                raw_obj["full_text"] = cls._reconstruct_text_with_offsets(doc_spans)
                raw_obj["paragraphs"] = [t for _, _, t in sorted(doc_spans, key=lambda x: (x[0], x[1]))]
            else:
                raw_obj["paragraphs"] = doc_fallback_lines
                raw_obj["full_text"] = "\n".join(doc_fallback_lines)

        if entities_bbox:
            raw_obj["entities_bbox"] = entities_bbox

        extraction_dict["entities_bbox"] = entities_bbox
        extraction_dict["raw_json"] = json.dumps(raw_obj, ensure_ascii=False)
        return extraction_dict, line_items_list, raw_obj

    @classmethod
    def get_run_source_snapshot(cls, workspace_id: str, run_id: str, document_id: str) -> Dict[str, Any]:
        """
        Fetches a locked-version source snapshot (`draft` or `reference`) for a verification run.
        Enforces strict workspace isolation and membership in the run's draft/reference manifest.
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT * FROM verification_runs WHERE id = ? AND workspace_id = ? LIMIT 1",
                (run_id, workspace_id),
            )
            run_row = cur.fetchone()
            if not run_row:
                raise LookupError("Không tìm thấy đợt kiểm chứng trong workspace này.")

            run_dict = dict(run_row)
            manifest = safe_json_loads(run_dict.get("reference_manifest_json"), [], list)

            role: Optional[str] = None
            source_version: Optional[int] = None
            if document_id == run_dict.get("draft_document_id"):
                role = "draft"
                source_version = int(run_dict.get("draft_version") or 1)
            else:
                for entry in manifest:
                    if isinstance(entry, dict) and entry.get("document_id") == document_id:
                        role = "reference"
                        source_version = int(entry.get("source_version") or 1)
                        break

            if role is None or source_version is None:
                raise LookupError("Tài liệu không thuộc phạm vi đợt kiểm chứng này.")

            cur.execute(
                """
                SELECT id, workspace_id, filename, file_path, mime_type, doc_type, page_count, status
                FROM documents
                WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL
                LIMIT 1
                """,
                (document_id, workspace_id),
            )
            doc_row = cur.fetchone()
            if not doc_row:
                raise LookupError("Không tìm thấy tài liệu nguồn trong workspace này.")
            doc_dict = dict(doc_row)

            cur.execute(
                """
                SELECT COALESCE(MAX(CASE WHEN is_current = 1 THEN version END), MAX(version), 0) AS current_version
                FROM extractions
                WHERE document_id = ?
                """,
                (document_id,),
            )
            cv_row = cur.fetchone()
            current_version = int((cv_row["current_version"] if cv_row else 0) or 0)

            cur.execute(
                """
                SELECT id, workspace_id, document_id, source_version, unit_type,
                       locator_json, header_path, text_content, normalized_value,
                       unit, period, content_hash, created_at
                FROM evidence_units
                WHERE workspace_id = ? AND document_id = ? AND source_version = ?
                ORDER BY rowid ASC
                """,
                (workspace_id, document_id, source_version),
            )
            parsed_evidence_units: List[Dict[str, Any]] = []
            for urow in cur.fetchall():
                u = dict(urow)
                u["locator"] = safe_json_loads(u.get("locator_json"), {}, dict)
                parsed_evidence_units.append(u)

            frozen = read_source_snapshot(cur, workspace_id, document_id, source_version)
            if frozen is not None:
                ext_row = frozen["extraction"]
            else:
                cur.execute(
                    "SELECT * FROM extractions WHERE document_id = ? AND version = ? LIMIT 1",
                    (document_id, source_version),
                )
                ext_row = cur.fetchone()

            extraction_dict: Optional[Dict[str, Any]] = None
            line_items_list: List[Dict[str, Any]] = []
            raw_obj: Dict[str, Any] = {}

            if ext_row:
                ext = dict(ext_row)
                ext["semantic_audit"] = safe_json_loads(ext.get("semantic_audit"), {}, dict)
                ext["confidence_summary"] = safe_json_loads(ext.get("confidence_summary"), {}, dict)
                raw_obj = safe_json_loads(ext.get("raw_json"), {}, dict)
                raw_eb = raw_obj.get("entities_bbox")
                ext["entities_bbox"] = raw_eb if isinstance(raw_eb, dict) else {}

                if frozen is not None:
                    line_items_list = frozen["line_items"]
                else:
                    cur.execute(
                        "SELECT * FROM line_items WHERE extraction_id = ? ORDER BY line_no ASC",
                        (ext["id"],),
                    )
                    line_items_list = [dict(r) for r in cur.fetchall()]
                eb = ext["entities_bbox"]
                if isinstance(eb, dict) and isinstance(eb.get("items"), list):
                    raw_item_boxes = eb["items"]
                    if len(raw_item_boxes) != len(line_items_list):
                        eb["items"] = [
                            raw_item_boxes[i] if i < len(raw_item_boxes) else None
                            for i in range(len(line_items_list))
                        ]
                    for idx, it in enumerate(line_items_list):
                        if idx < len(eb["items"]):
                            it["bbox"] = eb["items"][idx]

                sem = ext["semantic_audit"] if isinstance(ext.get("semantic_audit"), dict) else {}
                buyer_obj = raw_obj.get("buyer") if isinstance(raw_obj.get("buyer"), dict) else {}
                buyer_raw = buyer_obj.get("name")
                buyer_name = buyer_raw.get("value", "") if isinstance(buyer_raw, dict) else (buyer_raw if isinstance(buyer_raw, str) else "")
                if not ext.get("buyer_name"):
                    ext["buyer_name"] = sem.get("buyer_name") or buyer_name or ""
                ext["reconstructed_from_evidence"] = False
                extraction_dict = ext
            elif parsed_evidence_units:
                extraction_dict, line_items_list, raw_obj = cls._reconstruct_snapshot_from_evidence_units(
                    doc_dict, source_version, parsed_evidence_units
                )

            return {
                "run_id": run_id,
                "document_id": document_id,
                "source_version": source_version,
                "snapshot_origin": "frozen_extraction" if frozen is not None else (
                    "versioned_extraction" if ext_row else "evidence_units" if parsed_evidence_units else "unavailable"
                ),
                "role": role,
                "is_locked_version": True,
                "document": {
                    "id": doc_dict["id"],
                    "filename": doc_dict.get("filename") or "",
                    "mime_type": doc_dict.get("mime_type") or "",
                    "doc_type": doc_dict.get("doc_type") or "",
                    "page_count": compute_document_page_count(doc_dict, raw_obj),
                    "current_version": current_version if current_version > 0 else source_version,
                },
                "extraction": extraction_dict,
                "line_items": line_items_list,
                "evidence_units": parsed_evidence_units,
            }

    @classmethod
    def submit_claim_review(
        cls,
        workspace_id: str,
        claim_id: str,
        *,
        review_status: str,
        review_note: str = "",
        reviewed_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Records reviewer feedback on a claim (tenant-locked) and writes audit trail."""
        allowed = ("pending", "confirmed", "dismissed", "needs_edit")
        if review_status not in allowed:
            raise ValueError(f"Trạng thái rà soát không hợp lệ: {review_status}")

        now_iso = datetime.utcnow().isoformat()
        with get_db_cursor(commit=True) as cur:
            cur.execute(
                """
                UPDATE document_claims
                SET review_status = ?, review_note = ?, reviewed_by = ?, reviewed_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (review_status, (review_note or "").strip(), reviewed_by, now_iso, claim_id, workspace_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Không tìm thấy claim {claim_id} trong workspace {workspace_id}.")

            cur.execute(
                """
                INSERT INTO audit_log (id, workspace_id, user_id, action, entity_type, entity_id, change_diff_json)
                VALUES (?, ?, ?, 'CLAIM_REVIEW', 'document_claim', ?, ?)
                """,
                (
                    f"aud_{uuid.uuid4().hex[:12]}",
                    workspace_id,
                    reviewed_by,
                    claim_id,
                    json.dumps({"review_status": review_status, "review_note": review_note}, ensure_ascii=False),
                ),
            )

            cur.execute(
                "SELECT * FROM document_claims WHERE id = ? AND workspace_id = ? LIMIT 1",
                (claim_id, workspace_id),
            )
            return dict(cur.fetchone())
