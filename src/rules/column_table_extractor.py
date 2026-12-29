# -*- coding: utf-8 -*-
"""
Column-Aware Table Extractor - Geometric Column & Row Engine for Vietnamese Invoices.
Handles arbitrary column layouts (with/without STT, Mã hàng, Chiết khấu, Thuế suất),
numbering sub-headers ('1 2 3 4 5 6=4x5'), multiline item descriptions, and
produces coupled (item_fields, row_bbox) records.
"""
import re
from typing import Any, Dict, List, Optional, Tuple
from .heuristic_anchor_refiner import HeuristicAnchorRefiner, OCRLine
from ..engine.table_row_rebuilder import TableRowRebuilder, _union_bbox


COLUMN_PATTERNS: List[Tuple[str, str]] = [
    ("stt",        r"^(?:STT|Stt|TT|No\.?)$"),
    ("item_code",  r"(?:Mã\s*hàng|Mã\s*HH|Code)"),
    ("name",       r"(?:Tên\s*hàng|Hàng\s*hóa|Diễn\s*giải|Mặt\s*hàng|Description)"),
    ("unit",       r"^(?:ĐVT|Đơn\s*vị(?:\s*tính)?|Unit)(?:\s*\([^)]*\))?$"),
    ("quantity",   r"(?:Số\s*lượng|^lượng$|^SL$|Qty|Quantity)"),
    ("unit_price", r"(?:Đơn\s*giá|Unit\s*price)"),
    ("discount",   r"(?:Chiết\s*khấu|^CK$|Discount)"),
    ("vat_rate",   r"(?:Thuế\s*suất|^TS$|VAT\s*rate)"),
    ("line_tax",   r"(?:Tiền\s*thuế)"),
    ("row_total",  r"(?:Tổng\s*cộng|Tổng\s*thanh\s*toán|Total\s*payment)"),
    ("total",      r"(?:Thành\s*tiền|Tổng\s*tiền|Amount)"),
]


class ColumnTableExtractor:
    """Extracts structured line items + exact row bboxes using detected column X-bounds."""

    NUMERIC_COLS = ("quantity", "unit_price", "discount", "line_tax", "total", "row_total")
    _NUM_LEXEME_RE = re.compile(r"-?\d+(?:[.,]\d+)*")

    @classmethod
    def _extract_numeric_tokens(cls, raw: str) -> List[str]:
        if not raw:
            return []
        # Strip percentage expressions including detached percent signs ("10%", "10 %")
        cleaned_raw = re.sub(r"-?\d+(?:[.,]\d+)*\s*%", " ", str(raw))
        found: List[str] = []
        for part in cleaned_raw.strip().split():
            cleaned = part.strip("()[]{}|:;,")
            if not cleaned:
                continue
            for m in cls._NUM_LEXEME_RE.findall(cleaned):
                found.append(m)
        return found

    @classmethod
    def _parse_single_num(cls, lexeme: str, col_key: Optional[str] = None) -> float:
        if not lexeme:
            return 0.0
        s = str(lexeme).strip()
        neg = s.startswith("-")
        if neg:
            s = s[1:]
        s = re.sub(r"[^\d.,]", "", s)
        if not s:
            return 0.0
        # Leading zero followed by dot/comma & digits (e.g. "0.500") is ALWAYS fractional decimal,
        # NEVER Vietnamese thousands (bypass _safe_cast_to_numeric which strips dot before 3 digits).
        if re.fullmatch(r"0\.\d+", s):
            try:
                val = float(s)
            except ValueError:
                val = 0.0
            return -val if neg else val
        if re.fullmatch(r"0,\d+", s):
            try:
                val = float(s.replace(",", "."))
            except ValueError:
                val = 0.0
            return -val if neg else val
        if col_key == "quantity" and re.fullmatch(r"\d+\.\d{1,3}", s) and not re.fullmatch(r"[1-9]\d{0,2}\.\d{3}", s):
            pass
        # Exact thousands separators (VN dot or EN comma)
        elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
            s = s.replace(".", "")
        elif re.fullmatch(r"\d{1,3}(?:,\d{3})+", s):
            s = s.replace(",", "")
        elif "," in s and "." in s:
            # Whichever separator appears last is the decimal separator
            if s.rfind(",") > s.rfind("."):
                s = s.replace(".", "").replace(",", ".")
            else:
                s = s.replace(",", "")
        elif "," in s:
            parts = s.split(",")
            if len(parts) == 2 and 1 <= len(parts[1]) <= 2:
                s = f"{parts[0]}.{parts[1]}"
            else:
                s = s.replace(",", "")
        elif "." in s:
            parts = s.split(".")
            if len(parts) == 2 and 1 <= len(parts[1]) <= 2:
                pass
            else:
                s = s.replace(".", "")
        try:
            from src.pipeline.orchestrator import _safe_cast_to_numeric
            val = _safe_cast_to_numeric(s, 0.0)
        except Exception:
            try:
                val = float(s)
            except ValueError:
                val = 0.0
        val = float(val or 0.0)
        return -val if neg else val

    @classmethod
    def _parse_num(cls, raw: str) -> float:
        tokens = cls._extract_numeric_tokens(raw)
        if not tokens:
            return 0.0
        # Never concatenate multiple numeric tokens into one number
        return cls._parse_single_num(tokens[0])

    @classmethod
    def _detect_columns(cls, header_tokens: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Maps table header tokens into ordered column definitions with X-bounds."""
        if not header_tokens:
            return []

        # Stack vertically overlapping label fragments, without joining adjacent
        # columns merely because their horizontal gap is small.
        sorted_toks = sorted(header_tokens, key=lambda t: (t["bbox"][1], t["bbox"][0]))
        col_groups: List[Dict[str, Any]] = []
        for t in sorted_toks:
            txt = t["text"].strip()
            if not txt:
                continue
            matching = []
            for grp in col_groups:
                a, b = grp["bbox"], t["bbox"]
                overlap = max(0, min(a[2], b[2]) - max(a[0], b[0]))
                ratio = overlap / max(1, min(a[2] - a[0], b[2] - b[0]))
                if ratio >= 0.5:
                    matching.append((ratio, grp))
            if matching:
                grp = max(matching, key=lambda pair: pair[0])[1]
                grp["text"] += " " + txt
                grp["bbox"] = _union_bbox(grp["bbox"], t["bbox"])
            else:
                col_groups.append({"text": txt, "bbox": list(t["bbox"])})

        detected: List[Dict[str, Any]] = []
        seen_cols = set()
        for grp in col_groups:
            lbl = grp["text"]
            for col_key, pat in COLUMN_PATTERNS:
                if col_key not in seen_cols and re.search(pat, lbl, re.IGNORECASE):
                    seen_cols.add(col_key)
                    detected.append({
                        "key": col_key,
                        "x_center": (grp["bbox"][0] + grp["bbox"][2]) / 2.0,
                        "bbox": grp["bbox"],
                    })
                    break

        if len(detected) < 2:
            return []

        detected.sort(key=lambda c: c["x_center"])
        # Compute Voronoi midpoint bounds
        for i, col in enumerate(detected):
            col["x_min"] = 0.0 if i == 0 else (detected[i - 1]["x_center"] + col["x_center"]) / 2.0
            col["x_max"] = 1000.0 if i == len(detected) - 1 else (col["x_center"] + detected[i + 1]["x_center"]) / 2.0

        return detected

    @staticmethod
    def _is_column_number_guide(row_tokens: List[Dict[str, Any]]) -> bool:
        """Detects sub-header guide rows like '1  2  3  4  5  6=4x5' or '(1) (2) (3)...'."""
        joined = " ".join(t["text"].strip() for t in row_tokens)
        if re.search(r"=\s*\d+\s*[x×*]\s*\d+|\b\d+\s*[x×*]\s*\d+\b", joined, re.IGNORECASE):
            return True
        if re.search(r"\(\s*Description\s*\)|\(\s*Unit\s*price\s*\)|\(\s*Amount\s*\)", joined, re.IGNORECASE):
            return True
        digit_toks = sum(1 for t in row_tokens if re.match(r"^\(?\d{1,2}\)?$", t["text"].strip()))
        if len(row_tokens) >= 3 and digit_toks >= len(row_tokens) - 1:
            return True
        return False

    @classmethod
    def extract_items(
        cls,
        tokens: List[str],
        bboxes: List[List[int]],
        confs: Optional[List[float]] = None,
        y_table_top: Optional[float] = None,
        y_table_bottom: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """
        Extracts table line items + coupled row bboxes from OCR tokens.
        """
        lines = HeuristicAnchorRefiner.assemble_lines(tokens, bboxes, confs)
        if not lines:
            return []

        if y_table_top is None or y_table_bottom is None:
            y_table_top, y_table_bottom = HeuristicAnchorRefiner.detect_structural_zones(lines)

        # Collect header tokens strictly on the table header row (including bilingual sub-header line)
        header_tokens: List[Dict[str, Any]] = []
        header_end_y = y_table_top
        for line in lines:
            if y_table_top - 6.0 <= line.y_center <= y_table_top + 80.0:
                txt_l = line.text.strip()
                if cls._is_column_number_guide(line.tokens):
                    break
                is_bilingual_subhdr = bool(re.search(r"\((?:No|Description|Unit|Quantity|Unit\s*price|Amount)", txt_l, re.IGNORECASE))
                if header_tokens and not is_bilingual_subhdr and re.match(r"^\d{1,2}\s+", txt_l):
                    break
                has_label = any(re.search(pat, txt_l, re.IGNORECASE) for _, pat in COLUMN_PATTERNS)
                is_label_fragment = all(re.fullmatch(r"(?:GTGT|tính|lượng|suất|thanh\s*toán|\(?đồng\)?|\(?VND\)?)", t["text"], re.IGNORECASE) for t in line.tokens)
                if header_tokens and not (has_label or is_bilingual_subhdr or is_label_fragment):
                    break
                header_tokens.extend(line.tokens)
                header_end_y = max(header_end_y, float(line.bbox[3]))

        columns = cls._detect_columns(header_tokens)
        if not columns:
            return []

        # Collect body tokens strictly inside (header_end_y, y_table_bottom)
        body_tokens: List[Dict[str, Any]] = []
        for line in lines:
            if line.y_center <= header_end_y + 2.0:
                continue
            if line.y_center >= y_table_bottom - 2.0:
                break
            body_tokens.extend(line.tokens)

        if not body_tokens:
            return []

        rebuilder = TableRowRebuilder(proximity_threshold_ratio=0.75)
        raw_token_rows = rebuilder.rebuild_rows(body_tokens)

        parsed_rows: List[Dict[str, Any]] = []
        for r_toks in raw_token_rows:
            if cls._is_column_number_guide(r_toks):
                continue

            row_dict: Dict[str, Any] = {
                "stt": "", "name": "", "unit": "",
                "quantity": "", "unit_price": "", "discount": "",
                "vat_rate": "", "line_tax": "", "total": "", "row_total": "",
                "bbox": None,
                "numeric_conflict": False,
                "_num_candidates": {k: [] for k in cls.NUMERIC_COLS},
            }

            col_centers = {c["key"]: (c["x_min"] + c["x_max"]) / 2.0 for c in columns}
            for t in r_toks:
                row_dict["bbox"] = _union_bbox(row_dict["bbox"], t["bbox"])
                tx_mid = (t["bbox"][0] + t["bbox"][2]) / 2.0
                matched_col = columns[0]["key"]
                for col in columns:
                    if col["x_min"] <= tx_mid <= col["x_max"]:
                        matched_col = col["key"]
                        break
                # Guard: alphabetic descriptions never belong in STT column
                if matched_col == "stt" and len(re.findall(r"[A-Za-zÀ-ỹ]", t["text"])) >= 2:
                    matched_col = "name"
                if matched_col in cls.NUMERIC_COLS:
                    lexemes = cls._extract_numeric_tokens(t["text"])
                    for lx in lexemes:
                        row_dict["_num_candidates"][matched_col].append((abs(tx_mid - col_centers.get(matched_col, tx_mid)), lx))
                elif matched_col in row_dict:
                    row_dict[matched_col] = f"{row_dict[matched_col]} {t['text']}".strip()

            # Resolve numeric columns WITHOUT ever concatenating separate tokens
            for num_col in cls.NUMERIC_COLS:
                cands = row_dict["_num_candidates"][num_col]
                if not cands:
                    continue
                # Compare NORMALIZED numeric values so '1.636.363' and '1636363' do NOT trigger false conflict
                unique_vals = {round(cls._parse_single_num(lx, col_key=num_col), 6) for _, lx in cands}
                if len(unique_vals) > 1:
                    row_dict["numeric_conflict"] = True
                # Pick the single numeric lexeme closest to the column X-center
                cands.sort(key=lambda pair: pair[0])
                row_dict[num_col] = cands[0][1]

            # Check if this row is a continuation of previous description
            has_stt = bool(re.match(r"^\d{1,3}$", row_dict["stt"].strip()))
            has_num = any(cls._parse_num(row_dict[k]) > 0 for k in ("quantity", "unit_price", "total"))

            if not has_stt and not has_num and row_dict["name"] and parsed_rows:
                parsed_rows[-1]["name"] = f"{parsed_rows[-1]['name']} {row_dict['name']}".strip()
                parsed_rows[-1]["bbox"] = _union_bbox(parsed_rows[-1]["bbox"], row_dict["bbox"])
                continue

            if not row_dict["name"] and not has_num:
                continue

            # A wrapped description may begin above its numeric/STT row.
            if has_num and parsed_rows:
                prev = parsed_rows[-1]
                prev_has_num = any(cls._parse_num(prev[k]) > 0 for k in ("quantity", "unit_price", "total"))
                if not prev_has_num and not prev["stt"] and prev["name"]:
                    a, b = prev["bbox"], row_dict["bbox"]
                    if a and b and b[1] - a[3] <= 1.5 * max(a[3] - a[1], b[3] - b[1]):
                        parsed_rows.pop()
                        row_dict["name"] = f"{prev['name']} {row_dict['name']}".strip()
                        row_dict["bbox"] = _union_bbox(a, b)

            parsed_rows.append(row_dict)

        # Convert to pipeline item format (distinguish missing values as None from explicit zero)
        final_items: List[Dict[str, Any]] = []
        for r in parsed_rows:
            qty_raw_s = str(r.get("quantity") or "").strip()
            tot_raw_s = str(r.get("total") or "").strip()
            tax_raw_s = str(r.get("line_tax") or "").strip()
            rt_raw_s = str(r.get("row_total") or "").strip()

            if qty_raw_s:
                qty: Optional[float] = cls._parse_single_num(qty_raw_s, col_key="quantity")
            else:
                qty = 1.0 if (tot_raw_s and cls._parse_num(tot_raw_s) > 0) else None
            price = cls._parse_num(r["unit_price"])
            disc = cls._parse_num(r["discount"])
            tot: Optional[float] = cls._parse_num(tot_raw_s) if tot_raw_s else None
            if tot is None and qty is not None and qty > 0 and price > 0:
                tot = max(0.0, qty * price - disc)
            line_tax_val: Optional[float] = cls._parse_num(tax_raw_s) if tax_raw_s else None
            row_total_val: Optional[float] = cls._parse_num(rt_raw_s) if rt_raw_s else None

            name_clean = re.sub(r"^\d{1,2}\s+(?=[A-Za-zÀ-ỹ])", "", r["name"]).strip()
            if not name_clean:
                continue

            final_items.append({
                "name":       {"value": name_clean, "confidence": 0.94},
                "unit":       {"value": r["unit"].strip(), "confidence": 0.90},
                "quantity":   {"value": qty, "confidence": 0.95 if qty is not None else 0.0},
                "unit_price": {"value": price, "confidence": 0.95},
                "total":      {"value": tot, "confidence": 0.95 if tot is not None else 0.0},
                "discount":   {"value": disc, "confidence": 0.90},
                "line_tax":   {"value": line_tax_val, "confidence": 0.90 if line_tax_val is not None else 0.0},
                "row_total":  {"value": row_total_val, "confidence": 0.95 if row_total_val is not None else 0.0},
                "vat_rate":   {"value": r["vat_rate"].strip(), "confidence": 0.90},
                "bbox":       r["bbox"],
                "numeric_conflict": bool(r.get("numeric_conflict", False)),
            })

        return final_items
