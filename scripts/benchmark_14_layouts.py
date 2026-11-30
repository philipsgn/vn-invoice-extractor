# -*- coding: utf-8 -*-
"""
VNExtract 14-Layout Nationwide Benchmark
Evaluates 1 representative real invoice image per distinct layout prefix
across all 14 layout templates in data/training/all_in_one_dataset/images/.
"""
import os
import sys
import json
import time
import logging
from pathlib import Path
from collections import defaultdict

os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "2")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "inference" / "web_app") not in sys.path:
    sys.path.insert(0, str(ROOT / "inference" / "web_app"))

import torch
torch.set_num_threads(2)

import app as web_app


def main():
    img_dir = ROOT / "data" / "training" / "all_in_one_dataset" / "images"
    files_by_layout = defaultdict(list)
    for p in sorted(img_dir.glob("*.png")):
        parts = p.stem.split("_")
        prefix = "_".join(parts[:3]) if len(parts) >= 3 else p.stem
        files_by_layout[prefix].append(p)

    layouts = sorted(files_by_layout.keys())
    print(f"Discovered {len(layouts)} distinct layout groups: {layouts}")

    log = logging.getLogger("benchmark_14")
    results = []

    for layout in layouts:
        sample_path = files_by_layout[layout][0]
        img_bytes = sample_path.read_bytes()
        t0 = time.monotonic()
        try:
            raw_res = web_app.run_full_pipeline(img_bytes, sample_path.name, log, None, enable_cloud_ai=False)
            flat = web_app._flatten_result(raw_res, sample_path.name)
            dt_ms = round((time.monotonic() - t0) * 1000)

            items = flat.get("line_items") or []
            eb = flat.get("entities_bbox") or {}
            item_bboxes = eb.get("items") or []
            valid_item_bboxes = sum(1 for b in item_bboxes if isinstance(b, (list, tuple)) and len(b) == 4)

            net = float(flat.get("net_amount") or 0.0)
            vat = float(flat.get("vat_amount") or 0.0)
            total = float(flat.get("total_amount") or 0.0)
            math_diff = abs((net + vat) - total) if total > 0 else -1.0
            math_ok = (total > 0 and math_diff <= 1000.0)

            mst = str(flat.get("vendor_tax_id") or "").replace("-", "").strip()
            mst_ok = len(mst) in (10, 13) and mst.isdigit()

            rec = {
                "layout": layout,
                "file": sample_path.name,
                "elapsed_ms": dt_ms,
                "status": flat.get("status"),
                "invoice_type": flat.get("invoice_type"),
                "invoice_number": flat.get("invoice_number") or "",
                "invoice_date": flat.get("invoice_date") or "",
                "vendor_name": flat.get("vendor_name") or "",
                "vendor_tax_id": mst,
                "mst_ok": mst_ok,
                "net_amount": net,
                "vat_amount": vat,
                "total_amount": total,
                "math_ok": math_ok,
                "math_diff": math_diff,
                "items_count": len(items),
                "valid_item_bboxes": valid_item_bboxes,
                "analyst_summary": flat.get("analyst_summary") or "",
            }
        except Exception as exc:
            dt_ms = round((time.monotonic() - t0) * 1000)
            rec = {
                "layout": layout,
                "file": sample_path.name,
                "elapsed_ms": dt_ms,
                "status": "error",
                "error": str(exc),
                "math_ok": False,
                "mst_ok": False,
                "items_count": 0,
                "valid_item_bboxes": 0,
            }
        results.append(rec)
        print(
            f"[{rec['layout']}] {rec['file']} | {rec.get('elapsed_ms')}ms | "
            f"inv={rec.get('invoice_number','-')} | mst_ok={rec.get('mst_ok')} | "
            f"math_ok={rec.get('math_ok')} (total={rec.get('total_amount',0):,.0f}) | "
            f"items={rec.get('items_count')} bbox={rec.get('valid_item_bboxes')}"
        )

    out_path = ROOT / "scripts" / "benchmark_14_layouts_result.json"
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "total_layouts": len(results),
        "math_pass": sum(1 for r in results if r.get("math_ok")),
        "mst_pass": sum(1 for r in results if r.get("mst_ok")),
        "with_items": sum(1 for r in results if (r.get("items_count") or 0) > 0),
        "bbox_sync_exact": sum(
            1 for r in results
            if (r.get("items_count") or 0) > 0 and r.get("items_count") == r.get("valid_item_bboxes")
        ),
        "avg_ms": round(sum(r.get("elapsed_ms", 0) for r in results) / max(len(results), 1)),
    }
    print("\n=== SUMMARY ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
