# -*- coding: utf-8 -*-
"""
Evidence Store & Normalized Provenance Locator (ADR-031).
=========================================================
Normalizes Image/Invoice BBoxes, PDF pages/paragraphs, DOCX paragraphs/tables,
and Excel/line_items rows into canonical `evidence_units` rows with:
- strict `workspace_id = ?` tenant isolation
- locked `(document_id, source_version)` manifest filtering
- SQLite FTS5 BM25 retrieval with automatic Python lexical fallback
- optional Hybrid RRF with local `multilingual-e5-small` (disabled by default)
"""
import hashlib
import json
import logging
import math
import re
import sqlite3
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from src.database import begin_write_lock, get_db_cursor, is_postgres
from src.verification.source_snapshot import read_source_snapshot

logger = logging.getLogger("invoice_api.evidence_store")

_TOKEN_RE = re.compile(r"[0-9a-zA-ZÀ-ỹ]+", re.UNICODE)
_PERIOD_RE = re.compile(
    r"\b(?:quý\s*[1-4](?:\s*(?:/|năm)\s*20\d{2})?|Q[1-4](?:\s*[-/]\s*20\d{2})?|"
    r"tháng\s*\d{1,2}(?:\s*(?:/|năm)\s*20\d{2})?|năm\s*20\d{2}|"
    r"\d{1,2}[./-]\d{1,2}[./-]20\d{2}|20\d{2}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_NON_METRIC_SPAN_RE = re.compile(
    r"\b(?:dòng|cột|bảng|trang|phụ\s*lục|điều|khoản)\s*\d+\b",
    re.IGNORECASE,
)
_QUALIFIED_ID_RE = re.compile(
    r"\b(khu\s*vực|chi\s*nhánh|dự\s*án|nhóm|phòng|kho|đơn\s*vị|sản\s*phẩm|vận\s*hành|gói|lô)\s*(\d+)\b"
    r"(?![.,]\d|\s*(?:%|pp\b|tỷ\b|ty\b|triệu\b|trieu\b|nghìn\b|nghin\b|ngàn\b|ngan\b|vnđ\b|vnd\b|đồng\b|dong\b|usd\b|[₫$]))",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(
    r"(?<!\w)(?P<sign>[-−]?)\s*(?P<num>\d+(?:[.,]\d+)*)\s*"
    r"(?P<scale>(?:tỷ|ty|triệu|trieu|nghìn|nghin|ngàn|ngan)\b)?\s*"
    r"(?P<unit>điểm phần trăm\b|diem phan tram\b|pp\b|%|(?:vnđ|vnd|đồng|dong|đ|usd)\b|[\$₫])?",
    re.IGNORECASE,
)


def _hash_text(prefix: str, text: str) -> str:
    return hashlib.sha256(f"{prefix}::{text}".encode("utf-8", errors="ignore")).hexdigest()[:24]


def parse_vn_numeric_with_unit(text: Any, *, normalize_units: bool = True) -> Tuple[Optional[float], str]:
    """
    Parses Vietnamese financial/metric numbers with exact Decimal scaling and unit awareness.
    Strips calendar/period/index tokens (e.g. 'Q1/2026', 'năm 2026', 'Dòng 1') before matching,
    and distinguishes '%' vs 'điểm phần trăm', 'nghìn'/'triệu'/'tỷ', 'VND'/'USD'.
    """
    if text is None:
        return None, ""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        try:
            value = float(text)
        except (TypeError, ValueError, OverflowError):
            return None, ""
        return (value, "") if math.isfinite(value) else (None, "")
    s = str(text).strip()
    if not s:
        return None, ""

    scrubbed = _NON_METRIC_SPAN_RE.sub(" ", _PERIOD_RE.sub(" ", s))
    scrubbed = _QUALIFIED_ID_RE.sub(" ", scrubbed)
    matches = list(_NUMBER_RE.finditer(scrubbed))
    if not matches:
        return None, ""

    # Prefer matches that explicitly carry a financial/metric unit; otherwise take the last metric number
    with_unit = [m for m in matches if m.group("unit") or m.group("scale")]
    # An unresolved multi-number clause cannot certify any of its numbers.
    if len(with_unit) > 1 or (not with_unit and len(matches) != 1):
        return None, ""
    m = with_unit[0] if with_unit else matches[0]

    loss = re.search(r"\blỗ\s*(?:ròng\s*|đạt\s*|là\s*)?$", scrubbed[:m.start()].rstrip(), re.IGNORECASE)
    sign = Decimal("-1") if m.group("sign") or loss else Decimal("1")
    raw_num = m.group("num")
    raw_unit = (m.group("unit") or "").strip().lower()
    scale = (m.group("scale") or "").lower()

    # Determine decimal vs thousand separator cleanly
    if "." in raw_num and "," in raw_num:
        if raw_num.rfind(",") > raw_num.rfind("."):
            cleaned = raw_num.replace(".", "").replace(",", ".")
        else:
            cleaned = raw_num.replace(",", "")
    elif "." in raw_num:
        parts = raw_num.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3):
            cleaned = raw_num.replace(".", "")
        else:
            cleaned = raw_num
    elif "," in raw_num:
        parts = raw_num.split(",")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3):
            cleaned = raw_num.replace(",", "")
        else:
            cleaned = raw_num.replace(",", ".")
    else:
        cleaned = raw_num

    try:
        dec_val = sign * Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None, ""

    powers = {"tỷ": 9, "ty": 9, "triệu": 6, "trieu": 6, "nghìn": 3, "nghin": 3, "ngàn": 3, "ngan": 3}
    if not normalize_units:
        value = float(dec_val)
        return (value, "") if math.isfinite(value) else (None, "")
    value = float(dec_val.scaleb(powers.get(scale, 0)))
    if not math.isfinite(value):
        return None, ""
    if raw_unit in ("điểm phần trăm", "diem phan tram", "pp"):
        return value, "pp"
    if raw_unit == "%":
        return value, "%"
    if raw_unit in ("usd", "$"):
        return value, "USD"
    return value, "VND" if raw_unit or scale else ""


def _tokenize(text: str) -> List[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text or "") if len(t) >= 2 or t.isdigit()]


_MAX_SIGNED_INT64 = (1 << 63) - 1


def _safe_finite_float(val: Any) -> Optional[float]:
    if isinstance(val, bool) or val is None or not isinstance(val, (int, float)):
        return None
    try:
        fval = float(val)
    except (TypeError, ValueError, OverflowError):
        return None
    return fval if math.isfinite(fval) else None


def _parse_positive_page(raw_page: Any, default_page: int = 1) -> int:
    safe_default = default_page if type(default_page) is int and 1 <= default_page <= _MAX_SIGNED_INT64 else 1
    if isinstance(raw_page, bool) or raw_page is None:
        return safe_default
    if isinstance(raw_page, int):
        return raw_page if 1 <= raw_page <= _MAX_SIGNED_INT64 else safe_default
    if isinstance(raw_page, float):
        if math.isfinite(raw_page) and 1.0 <= raw_page < float(1 << 63):
            try:
                int_val = int(raw_page)
            except (ValueError, OverflowError):
                return safe_default
            if 1 <= int_val <= _MAX_SIGNED_INT64 and raw_page == int_val:
                return int_val
        return safe_default
    if isinstance(raw_page, str):
        s_page = raw_page.strip()
        if s_page.isascii() and s_page.isdigit():
            trimmed_page = s_page.lstrip("0") or "0"
            if len(trimmed_page) <= 19:
                try:
                    val = int(trimmed_page)
                    if 1 <= val <= _MAX_SIGNED_INT64:
                        return val
                except ValueError:
                    return safe_default
    return safe_default


def _normalize_bbox_entry(entry: Any, default_page: int = 1) -> Optional[Tuple[int, List[int]]]:
    """
    Normalizes either `{"page": int, "bbox"|"bbox_0_1000": [x1,y1,x2,y2]}` dicts
    or flat `[x1, y1, x2, y2]` lists into `(page, [x1, y1, x2, y2])` in 0..1000 space.
    Rejects bools, non-finite values, `[0,0,0,0]` sentinel, out-of-range coords, and zero/negative area.
    """
    safe_default = _parse_positive_page(default_page, default_page=1)
    if isinstance(entry, dict):
        raw_box = entry.get("bbox") if entry.get("bbox") is not None else entry.get("bbox_0_1000")
        page = _parse_positive_page(entry.get("page", safe_default), default_page=safe_default)
    elif isinstance(entry, (list, tuple)):
        raw_box = entry
        page = safe_default
    else:
        return None

    if not isinstance(raw_box, (list, tuple)) or len(raw_box) != 4:
        return None

    coords: List[int] = []
    for val in raw_box:
        if isinstance(val, bool) or val is None:
            return None
        try:
            fval = float(val)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(fval) or fval < 0.0 or fval > 1000.0:
            return None
        coords.append(int(round(fval)))

    if not any(coords):
        return None
    if coords[2] <= coords[0] or coords[3] <= coords[1]:
        return None
    return page, coords


class EvidenceStore:
    """
    Normalized Evidence Store supporting SQLite FTS5 BM25 + lexical fallback + optional E5 RRF.
    """

    @classmethod
    def ensure_fts5(cls) -> bool:
        """
        Checks full-text search availability: returns True immediately on PostgreSQL
        (uses generated `search_tsv` GIN index), or ensures SQLite `evidence_units_fts`.
        """
        if is_postgres():
            return True
        try:
            with get_db_cursor(commit=False) as cur:
                cur.execute("SELECT 1 FROM sqlite_master WHERE name = 'evidence_units_fts_delete'")
                if cur.fetchone():
                    return True
            with get_db_cursor(commit=True) as cur:
                begin_write_lock(cur, "fts5_init")
                cur.execute("SELECT 1 FROM sqlite_master WHERE name = 'evidence_units_fts_delete'")
                if cur.fetchone():
                    return True
                cur.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS evidence_units_fts USING fts5(
                        unit_id UNINDEXED,
                        workspace_id UNINDEXED,
                        document_id UNINDEXED,
                        source_version UNINDEXED,
                        header_path,
                        text_content
                    )
                """)
                columns = "unit_id, workspace_id, document_id, source_version, header_path, text_content"
                fields = "id, workspace_id, document_id, source_version, header_path, text_content"
                cur.execute("DELETE FROM evidence_units_fts")
                cur.execute(f"INSERT INTO evidence_units_fts ({columns}) SELECT {fields} FROM evidence_units")
                remove = "DELETE FROM evidence_units_fts WHERE unit_id = OLD.id AND workspace_id = OLD.workspace_id;"
                new_fields = ", ".join(f"NEW.{field}" for field in fields.split(", "))
                insert = f"INSERT INTO evidence_units_fts ({columns}) VALUES ({new_fields});"
                for event, operation in (("INSERT", insert), ("UPDATE", remove + insert), ("DELETE", remove)):
                    cur.execute(f"""
                        CREATE TRIGGER evidence_units_fts_{event.lower()}
                        AFTER {event} ON evidence_units BEGIN {operation} END
                    """)
            return True
        except sqlite3.OperationalError as exc:
            logger.warning("[EvidenceStore] SQLite FTS5 unavailable, using lexical fallback: %s", exc)
            return False

    @classmethod
    def extract_units_from_db(cls, workspace_id: str, document_id: str) -> Tuple[int, List[Dict[str, Any]]]:
        """
        Extracts canonical `evidence_units` from a document's current extraction & line_items.
        Never mutates legacy `extractions.raw_json`.
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT d.id, d.workspace_id, d.filename, d.doc_type,
                       e.id AS extraction_id, e.version, e.invoice_type,
                       e.invoice_number, e.invoice_series, e.invoice_date,
                       e.vendor_name, e.vendor_tax_id, e.buyer_name, e.buyer_tax_id,
                       e.net_amount, e.vat_rate, e.vat_amount, e.total_amount,
                       e.currency, e.raw_json
                FROM documents d
                LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.id = ? AND d.workspace_id = ? AND d.deleted_at IS NULL
                LIMIT 1
            """, (document_id, workspace_id))
            doc = cur.fetchone()
            if not doc:
                raise ValueError(f"Tài liệu {document_id} không tồn tại trong workspace {workspace_id}.")
            doc_dict = dict(doc)

            source_version = int(doc_dict.get("version") or 1)
            frozen = read_source_snapshot(cur, workspace_id, document_id, source_version)
            line_items = frozen["line_items"] if frozen else []
            if frozen:
                doc_dict.update(frozen["extraction"])
            elif doc_dict.get("extraction_id"):
                cur.execute("""
                    SELECT line_no, description, unit, quantity, unit_price, total_amount, vat_rate, vat_amount
                    FROM line_items
                    WHERE extraction_id = ?
                    ORDER BY line_no ASC
                """, (doc_dict["extraction_id"],))
                line_items = [dict(r) for r in cur.fetchall()]

        raw = {}
        if doc_dict.get("raw_json"):
            try:
                parsed_raw = json.loads(doc_dict["raw_json"]) if isinstance(doc_dict["raw_json"], str) else doc_dict["raw_json"]
                if isinstance(parsed_raw, dict):
                    raw = parsed_raw
            except Exception:
                raw = {}

        units: List[Dict[str, Any]] = []
        seen_hashes = set()

        def _add_unit(
            unit_type: str,
            locator: Dict[str, Any],
            text_content: str,
            header_path: str = "",
            normalized_value: Optional[float] = None,
            unit: str = "",
            period: str = "",
        ):
            clean_txt = str(text_content or "").strip()
            if not clean_txt:
                return
            chash = _hash_text(f"{unit_type}|{json.dumps(locator, sort_keys=True, ensure_ascii=False)}", clean_txt)
            if chash in seen_hashes:
                return
            seen_hashes.add(chash)
            if unit_type == "table_row":
                # Rows may contain several periods and metrics. Cells are numeric evidence.
                normalized_value, unit, period = None, "", ""
            elif normalized_value is None:
                parsed_val, parsed_unit = parse_vn_numeric_with_unit(clean_txt)
                normalized_value = parsed_val
                if not unit and parsed_unit:
                    unit = parsed_unit
            units.append({
                "id": f"evu_{uuid.uuid4().hex[:12]}",
                "workspace_id": workspace_id,
                "document_id": document_id,
                "source_version": source_version,
                "unit_type": unit_type,
                "locator_json": json.dumps(locator, ensure_ascii=False),
                "header_path": header_path,
                "text_content": clean_txt,
                "normalized_value": normalized_value,
                "unit": unit,
                "period": period,
                "content_hash": chash,
            })

        # 1. Structured header fields + entities_bbox (Invoices / Financial Reports / Contracts)
        bboxes = raw.get("entities_bbox") if isinstance(raw.get("entities_bbox"), dict) else {}
        inv_date = str(doc_dict.get("invoice_date") or "")
        currency = str(doc_dict.get("currency") or "VND")
        field_specs = [
            ("vendor_name", "Đơn vị bán hàng / Đối tác", doc_dict.get("vendor_name"), None, ""),
            ("vendor_tax_id", "Mã số thuế người bán", doc_dict.get("vendor_tax_id"), None, ""),
            ("buyer_name", "Đơn vị mua hàng", doc_dict.get("buyer_name"), None, ""),
            ("buyer_tax_id", "Mã số thuế người mua", doc_dict.get("buyer_tax_id"), None, ""),
            ("invoice_number", "Số hóa đơn / Chứng từ", doc_dict.get("invoice_number"), None, ""),
            ("invoice_date", "Ngày lập chứng từ", inv_date, None, ""),
            ("net_amount", "Tiền hàng trước thuế", doc_dict.get("net_amount"), doc_dict.get("net_amount"), currency),
            ("vat_rate", "Thuế suất GTGT", doc_dict.get("vat_rate"), None, ""),
            ("vat_amount", "Tiền thuế GTGT", doc_dict.get("vat_amount"), doc_dict.get("vat_amount"), currency),
            ("total_amount", "Tổng tiền thanh toán", doc_dict.get("total_amount"), doc_dict.get("total_amount"), currency),
        ]
        for fkey, flabel, fval, fnum, funit in field_specs:
            if fval is None or str(fval).strip() == "" or (
                isinstance(fnum, (int, float)) and not isinstance(fnum, bool)
                and fnum == 0 and doc_dict.get("doc_type") in ("docx_knowledge", "pdf_knowledge")
            ):
                continue
            parsed_bbox = _normalize_bbox_entry(bboxes.get(fkey), default_page=1)
            if parsed_bbox is None and fkey == "net_amount":
                parsed_bbox = _normalize_bbox_entry(bboxes.get("subtotal"), default_page=1)
            if parsed_bbox:
                page_no, coords = parsed_bbox
                locator = {
                    "kind": "bbox",
                    "page": page_no,
                    "bbox_0_1000": coords,
                    "field": fkey,
                }
            else:
                locator = {"kind": "field", "page": 1, "field": fkey}
            val_str = f"{flabel}: {fval}" + (f" {funit}" if funit and str(funit) not in str(fval) else "")
            norm_fnum = _safe_finite_float(fnum)
            _add_unit(
                unit_type="field",
                locator=locator,
                text_content=val_str,
                header_path=flabel,
                normalized_value=norm_fnum,
                unit=funit,
                period=inv_date,
            )

        # Financial report metrics stored in raw_json (B01/B02/B03-DN)
        for mkey, mlabel in [
            ("total_assets", "Tổng tài sản"),
            ("revenue", "Doanh thu thuần"),
            ("net_profit", "Lợi nhuận sau thuế"),
            ("equity", "Vốn chủ sở hữu"),
        ]:
            if mkey in raw and raw[mkey] not in (None, "", 0) and not isinstance(raw[mkey], bool):
                if isinstance(raw[mkey], (int, float)):
                    val_f = _safe_finite_float(raw[mkey])
                else:
                    val_f = parse_vn_numeric_with_unit(raw[mkey])[0]
                _add_unit(
                    unit_type="field",
                    locator={"kind": "field", "page": 1, "field": mkey},
                    text_content=f"{mlabel}: {raw[mkey]} VND",
                    header_path=mlabel,
                    normalized_value=val_f,
                    unit="VND",
                    period=inv_date,
                )

        # 2. Line items / Excel spreadsheet rows (canonical table_row + numeric table_cell locators)
        raw_item_bboxes = bboxes.get("items") if isinstance(bboxes.get("items"), list) else []
        raw_items_list = raw.get("items") if isinstance(raw.get("items"), list) else []
        for idx, item in enumerate(line_items):
            raw_line_no = item.get("line_no")
            row_no = idx + 1
            if raw_line_no is not None and not isinstance(raw_line_no, bool):
                try:
                    f_line_no = float(raw_line_no)
                    if math.isfinite(f_line_no) and f_line_no >= 1:
                        row_no = int(f_line_no)
                except (TypeError, ValueError, OverflowError):
                    pass
            desc = str(item.get("description") or "").strip()
            qty = item.get("quantity")
            unit_price = item.get("unit_price")
            total_amt = item.get("total_amount")
            vat_amt = item.get("vat_amount")

            candidate_bbox = raw_item_bboxes[idx] if idx < len(raw_item_bboxes) else None
            item_bbox = _normalize_bbox_entry(candidate_bbox, default_page=1)
            if item_bbox is None and idx < len(raw_items_list) and isinstance(raw_items_list[idx], dict):
                item_bbox = _normalize_bbox_entry(raw_items_list[idx].get("bbox"), default_page=1)

            row_locator: Dict[str, Any] = {
                "kind": "table_row",
                "table_id": "line_items",
                "row": row_no,
                "header_path": ["Bảng chi tiết", desc],
            }
            if item_bbox:
                row_locator["page"] = item_bbox[0]
                row_locator["bbox_0_1000"] = item_bbox[1]

            norm_total_amt = _safe_finite_float(total_amt)
            row_summary = f"Dòng {row_no}: {desc} | SL: {qty} | Đơn giá: {unit_price} | Thành tiền: {total_amt} {currency}"
            _add_unit(
                unit_type="table_row",
                locator=row_locator,
                text_content=row_summary,
                header_path=f"Bảng chi tiết > {desc}",
                normalized_value=norm_total_amt,
                unit=currency,
                period=inv_date,
            )
            for col_key, col_label, col_val, col_unit in [
                ("quantity", "Số lượng", qty, ""),
                ("unit_price", "Đơn giá", unit_price, currency),
                ("total_amount", "Thành tiền", total_amt, currency),
                ("vat_amount", "Tiền thuế GTGT", vat_amt, currency),
            ]:
                if col_val is None or (
                    isinstance(col_val, (int, float)) and not isinstance(col_val, bool)
                    and col_val == 0 and col_key == "vat_amount"
                ):
                    continue
                cell_locator: Dict[str, Any] = {
                    "kind": "table_cell",
                    "table_id": "line_items",
                    "row": row_no,
                    "column": col_key,
                    "header_path": [desc, col_label],
                }
                if item_bbox:
                    cell_locator["page"] = item_bbox[0]
                    cell_locator["bbox_0_1000"] = item_bbox[1]
                norm_col_val = _safe_finite_float(col_val)
                _add_unit(
                    unit_type="table_cell",
                    locator=cell_locator,
                    text_content=f"{desc} — {col_label}: {col_val} {col_unit}".strip(),
                    header_path=f"{desc} > {col_label}",
                    normalized_value=norm_col_val,
                    unit=col_unit,
                    period=inv_date,
                )

        # 3. DOCX / PDF structured tables in raw_json["tables"]
        raw_tables = raw.get("tables") if isinstance(raw.get("tables"), list) else []
        for t_idx, table in enumerate(raw_tables, start=1):
            rows = table if isinstance(table, list) else (table.get("rows") if isinstance(table, dict) else [])
            if not rows or not isinstance(rows, list):
                continue
            raw_tbl_page = table.get("page") if isinstance(table, dict) else None
            table_location: Dict[str, Any] = {"table_id": f"table_{t_idx}"}
            if raw_tbl_page is not None:
                table_location["page"] = _parse_positive_page(raw_tbl_page, default_page=1)
            headers = [str(c or "").strip() for c in rows[0]] if isinstance(rows[0], list) else []
            for r_idx, row in enumerate(rows[1:], start=1):
                if not isinstance(row, list):
                    continue
                row_cells = [str(c).strip() if c is not None else "" for c in row]
                row_label = row_cells[0] if row_cells else f"Hàng {r_idx}"
                _add_unit(
                    unit_type="table_row",
                    locator={
                        "kind": "table_row",
                        **table_location,
                        "row": r_idx,
                        "header_path": [f"Bảng {t_idx}", row_label],
                    },
                    text_content=" | ".join(f"{headers[i] if i < len(headers) and headers[i] else f'Cột {i+1}'}: {val}" for i, val in enumerate(row_cells) if val),
                    header_path=f"Bảng {t_idx} > {row_label}",
                    period=inv_date,
                )
                for c_idx, cell_val in enumerate(row_cells):
                    if c_idx == 0 or not cell_val:
                        continue
                    col_hdr = headers[c_idx] if c_idx < len(headers) and headers[c_idx] else f"Cột {c_idx + 1}"
                    p_val, p_unit = parse_vn_numeric_with_unit(cell_val)
                    _add_unit(
                        unit_type="table_cell",
                        locator={
                            "kind": "table_cell",
                            **table_location,
                            "row": r_idx,
                            "column": c_idx,
                            "header_path": [row_label, col_hdr],
                        },
                        text_content=f"{row_label} — {col_hdr}: {cell_val}",
                        header_path=f"{row_label} > {col_hdr}",
                        normalized_value=p_val,
                        unit=p_unit,
                        period=col_hdr if re.search(r"(20\d{2}|Q[1-4]|quý|tháng)", col_hdr, re.IGNORECASE) else inv_date,
                    )

        # 4. Digital PDF pages or DOCX paragraphs with half-open Unicode offsets [start, end)
        raw_pages = raw.get("pages") if isinstance(raw.get("pages"), list) else []
        if raw_pages:
            for p_item in raw_pages:
                if not isinstance(p_item, dict):
                    continue
                page_no = _parse_positive_page(p_item.get("page"), default_page=1)
                page_txt = str(p_item.get("text") or "")
                cursor = 0
                for p_idx, line in enumerate(page_txt.splitlines(keepends=True), start=1):
                    clean_line = line.strip()
                    line_start = cursor
                    cursor += len(line)
                    if not clean_line:
                        continue
                    start_pos = line_start + line.index(clean_line)
                    end_pos = start_pos + len(clean_line)
                    _add_unit(
                        unit_type="paragraph",
                        locator={
                            "kind": "paragraph",
                            "page": page_no,
                            "paragraph_id": f"p{page_no}_{p_idx}",
                            "text_scope": "page_text",
                            "start": start_pos,
                            "end": end_pos,
                        },
                        text_content=clean_line,
                        header_path=f"Trang {page_no}",
                        period=inv_date,
                    )
        else:
            raw_paragraphs = raw.get("paragraphs") if isinstance(raw.get("paragraphs"), list) else []
            full_text = str(raw.get("full_text") or "\n".join(str(p) for p in raw_paragraphs))
            cursor = 0
            for p_idx, para in enumerate(raw_paragraphs or full_text.splitlines(), start=1):
                clean_p = str(para or "").strip()
                if not clean_p:
                    continue
                start_pos = full_text.find(clean_p, cursor)
                if start_pos < 0:
                    continue
                end_pos = start_pos + len(clean_p)
                cursor = end_pos
                _add_unit(
                    unit_type="paragraph",
                    locator={
                        "kind": "paragraph",
                        "page": 1,
                        "paragraph_id": f"p_{p_idx}",
                        "start": start_pos,
                        "end": end_pos,
                    },
                    text_content=clean_p,
                    header_path=f"Đoạn {p_idx}",
                    period=inv_date,
                )

        return source_version, units

    @classmethod
    def index_document(cls, workspace_id: str, document_id: str, force: bool = False) -> Dict[str, Any]:
        """
        Extracts and persists normalized `evidence_units` + updates FTS5 index for one document.
        """
        fts_ok = cls.ensure_fts5()
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"evidence:{workspace_id}")
            return cls.index_document_in_transaction(cur, workspace_id, document_id, fts_ok, force=force)

    @classmethod
    def index_document_in_transaction(cls, cur, workspace_id, document_id, fts_ok, *, force=False):
        """Index the current version within the caller's write transaction."""
        source_version, units = cls.extract_units_from_db(workspace_id, document_id)
        key = (workspace_id, document_id, source_version)
        cur.execute("""
            SELECT COUNT(*) AS cnt FROM evidence_units
            WHERE workspace_id = ? AND document_id = ? AND source_version = ?
        """, key)
        existing = cur.fetchone()["cnt"]
        locked = False
        if existing and force:
            if is_postgres():
                cur.execute("""
                    SELECT 1
                    FROM verification_runs vr
                    CROSS JOIN LATERAL jsonb_array_elements(vr.reference_manifest_json::jsonb) AS ref(value)
                    WHERE vr.workspace_id = ?
                      AND (ref.value->>'document_id') = ?
                      AND CAST(ref.value->>'source_version' AS INTEGER) = ?
                    LIMIT 1
                """, key)
            else:
                cur.execute("""
                    SELECT 1 FROM verification_runs vr, json_each(vr.reference_manifest_json) ref
                    WHERE vr.workspace_id = ?
                      AND json_extract(ref.value, '$.document_id') = ?
                      AND json_extract(ref.value, '$.source_version') = ?
                    LIMIT 1
                """, key)
            locked = cur.fetchone() is not None
        if existing and (not force or locked):
            return {
                "document_id": document_id,
                "source_version": source_version,
                "indexed_units": existing,
                "reindexed": False,
                "snapshot_locked": locked,
                "fts5_enabled": fts_ok,
            }

        cur.execute("""
            DELETE FROM evidence_units
            WHERE workspace_id = ? AND document_id = ? AND source_version = ?
        """, (workspace_id, document_id, source_version))

        for u in units:
            cur.execute("""
                INSERT INTO evidence_units (
                    id, workspace_id, document_id, source_version, unit_type,
                    locator_json, header_path, text_content, normalized_value,
                    unit, period, content_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                u["id"], u["workspace_id"], u["document_id"], u["source_version"],
                u["unit_type"], u["locator_json"], u["header_path"], u["text_content"],
                u["normalized_value"], u["unit"], u["period"], u["content_hash"],
            ))

        return {
            "document_id": document_id,
            "source_version": source_version,
            "indexed_units": len(units),
            "reindexed": True,
            "fts5_enabled": fts_ok,
        }

    @classmethod
    def _fts_query_string(cls, query: str) -> str:
        tokens = _tokenize(query)
        unique_tokens = []
        for tok in tokens:
            if tok not in unique_tokens:
                unique_tokens.append(tok)
            if len(unique_tokens) >= 12:
                break
        if not unique_tokens:
            return ""
        return " OR ".join(f'"{t}"' for t in unique_tokens)

    @classmethod
    def search(
        cls,
        workspace_id: str,
        allowed_manifest: List[Dict[str, Any]],
        query: str,
        *,
        top_k: int = 8,
        use_embedding_rrf: bool = False,
        claim: Optional[Dict[str, Any]] = None,
    ) -> Tuple[List[Dict[str, Any]], str]:
        """
        Searches ONLY within `(document_id, source_version)` locked in `allowed_manifest`
        and belonging to `workspace_id`. Never leaks documents outside the run manifest.
        """
        if not allowed_manifest:
            return [], "empty_manifest"

        allowed_pairs = {
            (str(m["document_id"]), int(m.get("source_version") or 1))
            for m in allowed_manifest
            if m.get("document_id")
        }
        if not allowed_pairs:
            return [], "empty_manifest"

        pairs = sorted(allowed_pairs)
        placeholders = ",".join("(?, ?)" for _ in pairs)
        params = tuple(value for pair in pairs for value in pair)
        scoped = f"""
            JOIN (VALUES {placeholders}) locked
              ON locked.column1 = eu.document_id AND locked.column2 = eu.source_version
            JOIN documents d ON d.id = eu.document_id AND d.workspace_id = eu.workspace_id
            WHERE eu.workspace_id = ? AND d.deleted_at IS NULL
        """

        fts_ok = cls.ensure_fts5()
        fts_query = cls._fts_query_string(query)
        ranked_bm25: List[Dict[str, Any]] = []
        retrieval_mode = "lexical_fallback"

        with get_db_cursor(commit=False) as cur:
            if is_postgres() and query.strip():
                pg_q = query.strip()
                try:
                    cur.execute(
                        f"""
                        SELECT eu.id, eu.document_id, eu.source_version, eu.unit_type,
                               eu.locator_json, eu.header_path, eu.text_content,
                               eu.normalized_value, eu.unit, eu.period,
                               ts_rank_cd(eu.search_tsv, plainto_tsquery('simple', ?)) AS raw_rank
                        FROM evidence_units eu
                        {scoped}
                          AND eu.search_tsv @@ plainto_tsquery('simple', ?)
                        ORDER BY raw_rank DESC, eu.id
                        """,
                        (*params, pg_q, workspace_id, pg_q),
                    )
                    for row in cur.fetchall():
                        r = dict(row)
                        raw_rank = float(r.pop("raw_rank", 0.0) or 0.0)
                        r["score"] = round(raw_rank / (1.0 + raw_rank), 4)
                        r["retrieval_method"] = "pg_tsvector"
                        ranked_bm25.append(r)
                    retrieval_mode = "pg_tsvector"
                except Exception as exc:
                    logger.warning("[EvidenceStore] Postgres tsvector query fallback: %s", exc)
            elif fts_ok and fts_query:
                try:
                    cur.execute(
                        f"""
                        SELECT eu.id, eu.document_id, eu.source_version, eu.unit_type,
                               eu.locator_json, eu.header_path, eu.text_content,
                               eu.normalized_value, eu.unit, eu.period,
                               bm25(evidence_units_fts) AS raw_bm25
                        FROM evidence_units_fts fts
                        JOIN evidence_units eu ON eu.id = fts.unit_id
                          AND eu.workspace_id = fts.workspace_id
                          AND eu.source_version = fts.source_version
                        {scoped}
                          AND evidence_units_fts MATCH ?
                        ORDER BY raw_bm25 ASC, eu.id
                        """,
                        (*params, workspace_id, fts_query),
                    )
                    for row in cur.fetchall():
                        r = dict(row)
                        # SQLite bm25() returns more negative = more relevant
                        r["score"] = round(1.0 / (1.0 + math.exp(float(r.pop("raw_bm25", 0.0)))), 4)
                        r["retrieval_method"] = "fts5_bm25"
                        ranked_bm25.append(r)
                    retrieval_mode = "fts5_bm25"
                except sqlite3.OperationalError as exc:
                    logger.warning("[EvidenceStore] FTS5 query fallback: %s", exc)

            # Fallback or supplement with lexical scoring if FTS5 returned nothing
            if not ranked_bm25:
                cur.execute(
                    f"""
                    SELECT eu.id, eu.document_id, eu.source_version, eu.unit_type,
                           eu.locator_json, eu.header_path, eu.text_content,
                           eu.normalized_value, eu.unit, eu.period
                    FROM evidence_units eu
                    {scoped}
                    """,
                    (*params, workspace_id),
                )
                q_tokens = set(_tokenize(query))
                scored = []
                for row in cur.fetchall():
                    r = dict(row)
                    t_tokens = set(_tokenize(f"{r['header_path']} {r['text_content']}"))
                    overlap = len(q_tokens & t_tokens)
                    if overlap == 0 and q_tokens:
                        continue
                    score = overlap / max(len(q_tokens), 1)
                    r["score"] = round(float(score), 4)
                    r["retrieval_method"] = "lexical_fallback"
                    scored.append(r)
                scored.sort(key=lambda x: (-x["score"], x["id"]))
                ranked_bm25 = scored
                retrieval_mode = "lexical_fallback"

        if claim and claim.get("normalized_value") is not None:
            from src.verification.numeric_table_checker import numeric_alignment

            aligned = [
                item for item in ranked_bm25
                if item["normalized_value"] is not None and numeric_alignment(claim, item)
            ]
            if aligned:
                # Retain one locator per distinct fact so top_k cannot hide a conflict.
                by_fact = {}
                for item in aligned:
                    by_fact.setdefault((item["normalized_value"], item["unit"]), item)
                ranked_bm25 = list(by_fact.values())
                top_k = max(top_k, len(ranked_bm25))
        ranked_bm25 = ranked_bm25[:top_k * 3]
        if not use_embedding_rrf or not ranked_bm25:
            return cls._ranked(ranked_bm25, top_k), retrieval_mode

        # Optional Hybrid RRF with local cached multilingual-e5-small (off by default)
        try:
            from huggingface_hub import try_to_load_from_cache

            model_name = "intfloat/multilingual-e5-small"
            if not any(isinstance(try_to_load_from_cache(model_name, filename), str)
                       for filename in ("model.safetensors", "pytorch_model.bin")):
                return cls._ranked(ranked_bm25, top_k), retrieval_mode

            from src.jobs.queue import inference_lock
            from src.rag.embedder import LocalCPUEmbedder
            import numpy as np
            import torch

            with inference_lock:
                embedder = LocalCPUEmbedder.get_instance()
                embedder.load()
                model, tokenizer = embedder._hf_model, embedder._hf_tokenizer
                if model is None or tokenizer is None or embedder.model_name != model_name:
                    return cls._ranked(ranked_bm25, top_k), retrieval_mode
                with torch.inference_mode():
                    def encode(texts):
                        encoded = tokenizer(texts, padding=True, truncation=True, max_length=512, return_tensors="pt")
                        states = model(**encoded).last_hidden_state
                        mask = encoded["attention_mask"].unsqueeze(-1)
                        pooled = (states * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
                        return torch.nn.functional.normalize(pooled, dim=1)

                    q_vec = encode([f"query: {query}"])[0]
                    passages = [f"passage: {item['header_path']} {item['text_content']}" for item in ranked_bm25]
                    scores = torch.cat([encode(passages[i:i + 4]) @ q_vec for i in range(0, len(passages), 4)]).numpy()
                if not np.isfinite(scores).all():
                    return cls._ranked(ranked_bm25, top_k), retrieval_mode
            emb_scored = [(item["id"], float(sim)) for item, sim in zip(ranked_bm25, scores)]
            emb_scored.sort(key=lambda x: x[1], reverse=True)
            emb_rank = {uid: idx for idx, (uid, _) in enumerate(emb_scored, start=1)}

            rrf_k = 60.0
            merged = []
            for b_rank, item in enumerate(ranked_bm25, start=1):
                e_rank = emb_rank.get(item["id"], len(ranked_bm25) + 1)
                rrf_score = (1.0 / (rrf_k + b_rank)) + (1.0 / (rrf_k + e_rank))
                item_copy = dict(item)
                item_copy["score"] = round(rrf_score, 6)
                item_copy["retrieval_method"] = f"{retrieval_mode}+e5_rrf"
                merged.append(item_copy)
            merged.sort(key=lambda x: x["score"], reverse=True)
            return cls._ranked(merged, top_k), f"{retrieval_mode}+e5_rrf"
        except Exception as exc:
            logger.warning("[EvidenceStore] Hybrid E5 RRF fallback to %s: %s", retrieval_mode, exc)
            return cls._ranked(ranked_bm25, top_k), retrieval_mode

    @staticmethod
    def _ranked(items: List[Dict[str, Any]], top_k: int) -> List[Dict[str, Any]]:
        return [dict(item, rank=rank) for rank, item in enumerate(items[:top_k], start=1)]
