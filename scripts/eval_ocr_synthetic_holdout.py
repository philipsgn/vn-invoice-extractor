# -*- coding: utf-8 -*-
"""
Synthetic Multi-Layout Digital-PDF Refinement Smoke Test (P0 — Roadmap 2027).

Explicitly scoped to synthetic digital-PDF rendering + PyMuPDF text extraction +
HeuristicAnchorRefiner. Does NOT test rasterized/scanned image OCR and does NOT
replace real de-identified PDF/image evaluation
(`REQUIRES_30_REAL_DEIDENTIFIED_DOCS_BEFORE_CLAIMING_REAL_OCR_QUALITY`).

Usage:
    python scripts/eval_ocr_synthetic_holdout.py
"""

import json
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any, Dict, List, Optional

import fitz  # PyMuPDF

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.pipeline.pdf_fastpath import extract_digital_pdf_pages
from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner
from src.rules.rule_pack import parse_business_date
from src.services.hddt_xml_parser import HDDTXMLParser

GOLDEN_DIR = PROJECT_ROOT / "data" / "samples" / "golden_test_set"
MANIFEST_PATH = GOLDEN_DIR / "expected_golden.json"
TRACKED_FIELDS = (
    "invoice_number",
    "seller_mst",
    "invoice_date",
    "total_amount_before_tax",
    "vat_amount",
    "total_amount",
)
LAYOUTS = ("layout_a_standard", "layout_b_compact", "layout_c_bilingual")


def _fmt_vn_int(val: Optional[float]) -> str:
    if val is None:
        return "0"
    return f"{int(round(float(val))):,}".replace(",", ".")


def _find_unicode_font() -> Optional[str]:
    for candidate in (
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\tahoma.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def _render_synthetic_pdf(inv, layout_name: str) -> bytes:
    """Renders a deterministic multi-layout synthetic invoice PDF via PyMuPDF."""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    font_path = _find_unicode_font()
    if font_path:
        page.insert_font(fontname="vnfont", fontfile=font_path)
        font_name = "vnfont"
    else:
        font_name = "helv"

    date_str = inv.invoice_date or ""
    if date_str:
        parts = date_str.split("-")
        vn_date = f"{parts[2]}/{parts[1]}/{parts[0]}" if len(parts) == 3 else date_str
    else:
        vn_date = ""

    if layout_name == "layout_a_standard":
        header_lines = [
            (170, 50, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG"),
            (50, 85, f"Đơn vị bán hàng: {inv.seller_name or 'CÔNG TY MẪU'}"),
            (50, 105, f"Mã số thuế: {inv.seller_mst or ''}"),
            (50, 125, f"Địa chỉ: {inv.seller_address or 'TP. Hồ Chí Minh'}"),
            (380, 85, f"Ký hiệu: {inv.invoice_serial or '1C26TAA'}"),
            (380, 105, f"Số: {inv.invoice_number or ''}"),
            (380, 125, f"Ngày lập: {vn_date}" if vn_date else "Ngày lập: (chưa ghi)"),
            (50, 160, f"Đơn vị mua hàng: {inv.buyer_name or 'CÔNG TY MUA'}"),
            (50, 180, f"Mã số thuế: {inv.buyer_mst or '0318889991'}"),
        ]
        table_y = 230
        footer_y = 520
    elif layout_name == "layout_b_compact":
        header_lines = [
            (200, 40, "HÓA ĐƠN GTGT"),
            (40, 70, f"Người bán: {inv.seller_name or 'CÔNG TY MẪU'}"),
            (40, 90, f"MST: {inv.seller_mst or ''}"),
            (340, 70, f"Số HĐ: {inv.invoice_number or ''}"),
            (340, 90, f"Ngày: {vn_date}" if vn_date else "Ngày: N/A"),
            (40, 115, f"Khách hàng: {inv.buyer_name or 'CÔNG TY MUA'}"),
        ]
        table_y = 175
        footer_y = 430
    else:  # layout_c_bilingual
        header_lines = [
            (170, 55, "VAT INVOICE / HÓA ĐƠN GTGT"),
            (50, 95, f"Seller: {inv.seller_name or 'CONG TY MAU'}"),
            (50, 115, f"Tax Code: {inv.seller_mst or ''}"),
            (360, 95, f"Invoice No: {inv.invoice_number or ''}"),
            (360, 115, f"Date: {vn_date}" if vn_date else "Date: N/A"),
            (50, 145, f"Buyer: {inv.buyer_name or 'CONG TY MUA'}"),
        ]
        table_y = 210
        footer_y = 480

    def _draw_line(x: float, y: float, txt: str, fontsize: int = 10) -> None:
        safe_txt = txt if font_path else txt.encode("ascii", "ignore").decode("ascii")
        cur_x = x
        for token in safe_txt.split(" "):
            if not token:
                cur_x += fontsize * 0.35
                continue
            page.insert_text((cur_x, y), token, fontsize=fontsize, fontname=font_name)
            cur_x += max(len(token) * fontsize * 0.55, 8.0) + fontsize * 0.35

    for x, y, txt in header_lines:
        _draw_line(x, y, txt, fontsize=10)

    _draw_line(
        50,
        table_y,
        "STT    Tên hàng hóa / Description    ĐVT    SL    Đơn giá    Thành tiền" if font_path else "STT    Description    Unit    Qty    Unit price    Amount",
        fontsize=9,
    )
    row_y = table_y + 22
    for idx, li in enumerate(inv.line_items or [], start=1):
        name_txt = (li.name or "Hàng hóa") if font_path else ((li.name or "Item").encode("ascii", "ignore").decode("ascii") or "Item")
        _draw_line(
            50,
            row_y,
            f"{idx}    {name_txt[:35]}    Cái    {int(li.quantity or 1)}    {_fmt_vn_int(li.unit_price)}    {_fmt_vn_int(li.total_before_tax)}",
            fontsize=9,
        )
        row_y += 18

    if layout_name == "layout_c_bilingual":
        footer_lines = [
            (300, footer_y, f"Total amount: {_fmt_vn_int(inv.total_amount_before_tax)}"),
            (300, footer_y + 22, f"VAT Amount: {_fmt_vn_int(inv.vat_amount)}"),
            (300, footer_y + 44, f"Grand Total: {_fmt_vn_int(inv.total_amount)}"),
        ]
    else:
        footer_lines = [
            (280, footer_y, f"Cộng tiền hàng: {_fmt_vn_int(inv.total_amount_before_tax)}"),
            (280, footer_y + 22, f"Tiền thuế GTGT: {_fmt_vn_int(inv.vat_amount)}"),
            (280, footer_y + 44, f"Tổng cộng tiền thanh toán: {_fmt_vn_int(inv.total_amount)}"),
        ]

    for x, y, txt in footer_lines:
        _draw_line(x, y, txt, fontsize=10)

    return doc.tobytes()


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def _compute_ece(conf_acc_pairs: List[tuple], n_bins: int = 5) -> float:
    if not conf_acc_pairs:
        return 0.0
    total = len(conf_acc_pairs)
    ece = 0.0
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        bucket = [
            (c, a)
            for c, a in conf_acc_pairs
            if (lo <= c < hi) or (b == n_bins - 1 and c == 1.0)
        ]
        if not bucket:
            continue
        avg_conf = sum(c for c, _ in bucket) / len(bucket)
        avg_acc = sum(a for _, a in bucket) / len(bucket)
        ece += (len(bucket) / total) * abs(avg_conf - avg_acc)
    return round(ece, 4)


def run_synthetic_ocr_eval(manifest_path: Path = MANIFEST_PATH) -> Dict[str, Any]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    samples = data.get("samples", [])
    parser = HDDTXMLParser()

    tracemalloc.start()
    field_hits = {f: 0 for f in TRACKED_FIELDS}
    layout_stats: Dict[str, Dict[str, int]] = {
        lay: {"hits": 0, "total": 0} for lay in LAYOUTS
    }
    conf_acc_pairs: List[tuple] = []
    green_total = 0
    false_green = 0
    latencies_ms: List[float] = []
    sample_count = 0

    for item in samples:
        xml_path = manifest_path.parent / item["file"]
        inv = parser.parse_file(str(xml_path))
        expected = item["expected_fields"]

        for lay in LAYOUTS:
            sample_count += 1
            pdf_bytes = _render_synthetic_pdf(inv, lay)

            t0 = time.perf_counter()
            pages = extract_digital_pdf_pages(pdf_bytes)
            words, bboxes = pages[0] if pages else ([], [])
            confs = [0.95] * len(words)
            refined = HeuristicAnchorRefiner.refine_all(words, bboxes, confs)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            latencies_ms.append(elapsed_ms)

            raw_date = refined.get("invoice_date")
            parsed_d = parse_business_date(raw_date) if raw_date else None
            actual_map = {
                "invoice_number": refined.get("invoice_number"),
                "seller_mst": refined.get("seller_tax_id"),
                "invoice_date": parsed_d.isoformat() if parsed_d else None,
                "total_amount_before_tax": refined.get("subtotal"),
                "vat_amount": refined.get("vat_amount"),
                "total_amount": refined.get("total_amount"),
            }

            for f in TRACKED_FIELDS:
                exp_val = expected.get(f)
                act_val = actual_map.get(f)
                if isinstance(exp_val, float):
                    if exp_val == 0.0 and act_val is None:
                        matched = False
                    else:
                        matched = act_val is not None and abs(float(act_val) - exp_val) < 1e-6
                elif f == "invoice_number":
                    matched = (
                        act_val is not None
                        and exp_val is not None
                        and str(act_val).lstrip("0") == str(exp_val).lstrip("0")
                    )
                else:
                    matched = act_val == exp_val

                layout_stats[lay]["total"] += 1
                if matched:
                    field_hits[f] += 1
                    layout_stats[lay]["hits"] += 1

                # Calibrated gate: high-confidence GREEN only when non-null & extracted
                is_green = act_val is not None
                pred_conf = 0.95 if is_green else 0.0
                conf_acc_pairs.append((pred_conf, 1.0 if matched else 0.0))
                if is_green:
                    green_total += 1
                    if not matched:
                        false_green += 1

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    peak_rss_mb = round(peak_bytes / (1024 * 1024), 2)
    try:
        import psutil
        proc_rss = psutil.Process().memory_info().rss / (1024 * 1024)
        peak_rss_mb = round(max(peak_rss_mb, proc_rss), 2)
    except Exception:
        pass

    total_fields = sample_count * len(TRACKED_FIELDS)
    overall_acc = round(sum(field_hits.values()) / total_fields, 4) if total_fields else 0.0
    field_exact_match = {
        f: round(field_hits[f] / sample_count, 4) if sample_count else 0.0
        for f in TRACKED_FIELDS
    }
    by_layout = {
        lay: round(st["hits"] / st["total"], 4) if st["total"] else 0.0
        for lay, st in layout_stats.items()
    }
    false_green_rate = round(false_green / total_fields, 4) if total_fields else 0.0
    green_coverage = round(green_total / total_fields, 4) if total_fields else 0.0
    ece = _compute_ece(conf_acc_pairs)

    all_passed = (
        sample_count == 30
        and overall_acc >= 0.85
        and false_green_rate <= 0.01
        and peak_rss_mb <= 2048.0
    )

    return {
        "scope": "synthetic_digital_pdf_refinement_smoke_test",
        "real_data_gate": "REQUIRES_30_REAL_DEIDENTIFIED_DOCS_BEFORE_CLAIMING_REAL_OCR_QUALITY",
        "sample_count": sample_count,
        "layouts_tested": list(LAYOUTS),
        "field_exact_match": field_exact_match,
        "overall_field_exact_match": overall_acc,
        "by_layout_exact_match": by_layout,
        "ece": ece,
        "risk_coverage": {
            "green_coverage": green_coverage,
            "false_green_count": false_green,
            "false_green_rate": false_green_rate,
        },
        "latency_ms": {
            "p50": _percentile(latencies_ms, 50),
            "p95": _percentile(latencies_ms, 95),
        },
        "peak_rss_mb": peak_rss_mb,
        "all_passed": all_passed,
    }


if __name__ == "__main__":
    report = run_synthetic_ocr_eval()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["all_passed"] else 1)
