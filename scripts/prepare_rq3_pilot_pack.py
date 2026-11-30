# -*- coding: utf-8 -*-
"""
RQ3 Real-Human Pilot Pack Generator & Isolated Treatment Seeder (SP27AI28).
===========================================================================
Builds the end-to-end hybrid RQ3 pilot bundle from Blind Held-Out v2.2:
1. Generates balanced AB/BA Latin-square schedule (`N=8`, `8 scenarios/set` across
   all 7 domains, verdict-balanced `Set_X`/`Set_Y`, explicit 25% IAA subset).
2. Writes `pilot_manifest_organizer.json` (blind packet codes <-> gold truth).
3. Renders standalone offline Control A review packets (`control_packets/P01..P08`)
   with stopwatch, standardized source-navigation click tracking (never counting
   verdict radio selections), 3-class judgment radios, NASA-TLX (1-7), and JSON export.
4. Renders Treatment B Inspector companion guides (`treatment_packets/P01..P08`)
   with live VNExtract deep-links, read-only localStorage navigation counter synced
   from `inspector.js`, timer, NASA-TLX, and JSON timing export.
5. Optionally seeds an isolated pilot SQLite database (`--seed-db`) with real
   PyMuPDF PDFs in an isolated `--storage-dir` (never touching `data/app.db`,
   production `data/storage/`, or silently overwriting existing DBs).
"""
import argparse
import hashlib
import html
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import eval_rq3_user_study as rq3_eval  # noqa: E402

DEFAULT_HELDOUT_DATASET = (
    PROJECT_ROOT / "data" / "benchmarks" / "workplace_factbench_vn_heldout" / "scenarios.jsonl"
)
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "pilot" / "rq3_heldout_v22"

_SCALAR_META_KEYS = {"paragraphs", "tables", "entities_bbox", "bboxes", "page_count", "pages"}


def _load_scenarios_by_id(dataset_path: Path) -> Dict[str, Dict[str, Any]]:
    by_id: Dict[str, Dict[str, Any]] = {}
    for line in dataset_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            sc = json.loads(line)
            by_id[sc["scenario_id"]] = sc
    return by_id


def _load_manifest_meta(dataset_path: Path) -> Dict[str, Any]:
    manifest_file = dataset_path.parent / "manifest.json"
    dataset_hash = hashlib.sha256(dataset_path.read_bytes()).hexdigest()
    meta = {"dataset_version": "unknown", "dataset_hash": dataset_hash}
    if manifest_file.is_file():
        m = json.loads(manifest_file.read_text(encoding="utf-8"))
        meta["dataset_version"] = m.get("dataset_version", meta["dataset_version"])
        meta["dataset_hash"] = m.get("dataset_hash", dataset_hash)
    return meta


def _build_reference_pdf_bytes(ref: Dict[str, Any]) -> Tuple[bytes, int]:
    """Builds a genuine renderable PyMuPDF PDF matching reference fields, entities_bbox, and items."""
    import fitz

    content = dict(ref.get("content") or {})
    entities_bbox = dict(content.get("entities_bbox") or {})
    max_page = max(1, int(content.get("page_count") or ref.get("page_count") or 1))
    for entry in entities_bbox.values():
        items = entry if isinstance(entry, list) else [entry]
        for box in items:
            if isinstance(box, dict) and box.get("page"):
                max_page = max(max_page, int(box["page"]))

    pdf_doc = fitz.open()
    page_w, page_h = 595.0, 842.0
    pages = [pdf_doc.new_page(width=page_w, height=page_h) for _ in range(max_page)]

    def _to_pt(box_1000: List[float]) -> Tuple[float, float]:
        if len(box_1000) >= 2:
            return (float(box_1000[0]) / 1000.0 * page_w, max(24.0, float(box_1000[1]) / 1000.0 * page_h + 12.0))
        return (50.0, 120.0)

    p0 = pages[0]
    title = str(ref.get("filename") or ref.get("doc_id") or "Tài liệu PDF")
    p0.insert_text((45, 48), f"{title} (v{ref.get('source_version', 1)})", fontsize=13)
    p0.insert_text(
        (45, 68),
        f"Loai: {ref.get('invoice_type') or ref.get('doc_type') or ''} | Ngay: {ref.get('invoice_date') or ''}",
        fontsize=10,
    )

    for key in ("net_amount", "vat_amount", "total_amount"):
        val = ref.get(key)
        if val is None:
            continue
        box_meta = entities_bbox.get(key)
        if isinstance(box_meta, dict) and isinstance(box_meta.get("bbox"), list):
            pg_idx = max(0, min(max_page - 1, int(box_meta.get("page", 1)) - 1))
            x, y = _to_pt(box_meta["bbox"])
            pages[pg_idx].insert_text((x, y), f"{key}: {val:,.0f} VND" if isinstance(val, (int, float)) else f"{key}: {val}", fontsize=10)
        else:
            p0.insert_text((45, 95 + 16 * ("net_amount", "vat_amount", "total_amount").index(key)), f"{key}: {val}", fontsize=10)

    item_boxes = entities_bbox.get("items") if isinstance(entities_bbox.get("items"), list) else []
    for idx, item in enumerate(ref.get("line_items") or []):
        if idx < len(item_boxes) and isinstance(item_boxes[idx], dict) and isinstance(item_boxes[idx].get("bbox"), list):
            pg_idx = max(0, min(max_page - 1, int(item_boxes[idx].get("page", 1)) - 1))
            x, y = _to_pt(item_boxes[idx]["bbox"])
            target_pg = pages[pg_idx]
        else:
            x, y = (45.0, 160.0 + idx * 18.0)
            target_pg = p0
        line_str = f"{item.get('line_no', idx + 1)}. {item.get('description', '')} | SL: {item.get('quantity', '')} | Thanh tien: {item.get('total_amount', '')}"
        target_pg.insert_text((x, y), line_str[:95], fontsize=9)

    y_cursor = 520.0
    for para in content.get("paragraphs") or []:
        p0.insert_text((45, min(page_h - 40.0, y_cursor)), str(para)[:105], fontsize=9)
        y_cursor += 18.0

    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()
    return pdf_bytes, max_page


def _render_reference_html(pkt_code: str, ref_idx: int, ref: Dict[str, Any]) -> str:
    """Renders neutral raw reference evidence inside collapsible/tracked source container."""
    content = dict(ref.get("content") or {})
    blocks: List[str] = []

    meta_parts = []
    if ref.get("source_version") is not None:
        meta_parts.append(f"Phiên bản nguồn: v{html.escape(str(ref['source_version']))}")
    if ref.get("invoice_date"):
        meta_parts.append(f"Ngày chứng từ: {html.escape(str(ref['invoice_date']))}")
    if ref.get("doc_type"):
        meta_parts.append(f"Loại: {html.escape(str(ref['doc_type']))}")
    meta_html = f"<div class='ref-meta'>{' · '.join(meta_parts)}</div>" if meta_parts else ""

    scalar_rows = []
    for k in ("vendor_name", "vendor_tax_id", "invoice_type", "net_amount", "vat_amount", "total_amount"):
        if ref.get(k) is not None and ref.get(k) != "":
            scalar_rows.append(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(ref[k]))}</td></tr>")
    for k, v in content.items():
        if k in _SCALAR_META_KEYS or isinstance(v, (dict, list)):
            continue
        scalar_rows.append(f"<tr><th>{html.escape(str(k))}</th><td>{html.escape(str(v))}</td></tr>")
    if scalar_rows:
        blocks.append(f"<table class='ref-table'><tbody>{''.join(scalar_rows)}</tbody></table>")

    paragraphs = content.get("paragraphs") or []
    if paragraphs:
        p_html = "".join(f"<p class='ref-para'>{html.escape(str(p))}</p>" for p in paragraphs)
        blocks.append(f"<div class='ref-paras'>{p_html}</div>")

    for tbl in content.get("tables") or []:
        rows = tbl.get("rows") or []
        tr_html = []
        for r_idx, row in enumerate(rows):
            tag = "th" if r_idx == 0 else "td"
            cells = "".join(f"<{tag}>{html.escape(str(c))}</{tag}>" for c in row)
            tr_html.append(f"<tr>{cells}</tr>")
        if tr_html:
            blocks.append(f"<table class='ref-table'>{''.join(tr_html)}</table>")

    line_items = ref.get("line_items") or []
    if line_items:
        cols = ["line_no", "description", "unit", "quantity", "unit_price", "total_amount", "vat_amount"]
        th = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
        trs = []
        for it in line_items:
            tds = "".join(f"<td>{html.escape(str(it.get(c, '')))}</td>" for c in cols)
            trs.append(f"<tr>{tds}</tr>")
        blocks.append(f"<table class='ref-table'><thead><tr>{th}</tr></thead><tbody>{''.join(trs)}</tbody></table>")

    body_id = f"refbody_{pkt_code}_{ref_idx}"
    return (
        f"<div class='ref-doc'>"
        f"<div class='actions'>"
        f"<div class='ref-title'>{html.escape(str(ref.get('filename') or ref.get('doc_id') or 'Tài liệu'))}</div>"
        f"<button type='button' class='btn btn-sec' onclick='toggleSourceDoc(\"{pkt_code}\", \"{body_id}\")'>Mở / Đóng nguồn</button>"
        f"</div>"
        f"{meta_html}<div id='{body_id}' class='ref-body' style='display:none' onclick='recordSourceInspect(\"{pkt_code}\")'>{''.join(blocks)}</div>"
        f"</div>"
    )


def _render_nasa_tlx_section(prefix: str) -> str:
    dims = [
        ("mental", "Áp lực tư duy (Mental Demand)", "1 = Rất nhẹ · 7 = Rất cao"),
        ("physical", "Mệt mỏi thao tác mắt/chuột (Physical Demand)", "1 = Rất nhẹ · 7 = Rất cao"),
        ("temporal", "Áp lực thời gian (Temporal Demand)", "1 = Thoải mái · 7 = Rất gấp"),
        ("performance", "Mức độ chưa hài lòng kết quả (Performance Reverse)", "1 = Rất tốt · 7 = Rất kém"),
        ("effort", "Mức độ gắng sức (Effort)", "1 = Rất ít · 7 = Rất nhiều"),
        ("frustration", "Mức độ căng thẳng/khó chịu (Frustration)", "1 = Rất bình tĩnh · 7 = Rất căng thẳng"),
    ]
    rows = []
    for key, label, hint in dims:
        opts = "".join(
            f"<label class='tlx-opt'><input type='radio' name='{prefix}_tlx_{key}' value='{n}' {'checked' if n == 4 else ''}> {n}</label>"
            for n in range(1, 8)
        )
        rows.append(
            f"<div class='tlx-row'><div class='tlx-label'><strong>{html.escape(label)}</strong>"
            f"<span class='tlx-hint'>{html.escape(hint)}</span></div><div class='tlx-scale'>{opts}</div></div>"
        )
    return (
        "<section class='card tlx-card'>"
        "<h2>Phiếu Tải Nhận Thức NASA-TLX Rút Gọn (1–7)</h2>"
        f"{''.join(rows)}"
        "</section>"
    )


_COMMON_CSS = """
:root { --bg:#f5f5f7; --card:#ffffff; --text:#1d1d1f; --muted:#6e6e73; --line:#d2d2d7; --accent:#0071e3; --ok:#1d8348; }
* { box-sizing:border-box; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; }
body { margin:0; padding:24px; background:var(--bg); color:var(--text); line-height:1.5; }
.wrap { max-width:1160px; margin:0 auto; }
.card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; margin-bottom:18px; box-shadow:0 2px 8px rgba(0,0,0,.04); }
.badge { display:inline-block; padding:3px 10px; border-radius:999px; font-size:12px; font-weight:600; background:#eef4ff; color:var(--accent); }
.grid-2 { display:grid; grid-template-columns:1fr 1.15fr; gap:18px; align-items:start; }
@media (max-width: 900px) { .grid-2 { grid-template-columns:1fr; } }
.ref-doc { border:1px solid var(--line); border-radius:10px; padding:12px; margin-bottom:12px; background:#fbfbfd; }
.ref-title { font-weight:700; margin-bottom:4px; }
.ref-meta { font-size:12px; color:var(--muted); margin-bottom:8px; }
.ref-para { margin:6px 0; font-size:14px; }
.ref-table { width:100%; border-collapse:collapse; margin:8px 0; font-size:13px; }
.ref-table th,.ref-table td { border:1px solid var(--line); padding:6px 8px; text-align:left; vertical-align:top; }
.ref-table th { background:#f2f2f7; }
.claim-box { border:1px solid var(--line); border-radius:10px; padding:12px; margin-bottom:10px; background:#fff; }
.radios { display:flex; gap:14px; flex-wrap:wrap; margin:8px 0; font-size:14px; }
.note-in { width:100%; padding:7px 10px; border:1px solid var(--line); border-radius:8px; font-size:13px; }
.btn { border:0; border-radius:10px; padding:9px 14px; font-weight:600; cursor:pointer; font-size:13px; }
.btn-primary { background:var(--accent); color:#fff; }
.btn-sec { background:#e8e8ed; color:var(--text); }
.timer-bar { display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin-bottom:10px; }
.timer-val { font-variant-numeric:tabular-nums; font-weight:700; font-size:16px; min-width:74px; }
.tlx-row { padding:8px 0; border-bottom:1px solid #f0f0f3; display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; }
.tlx-hint { display:block; font-size:12px; color:var(--muted); font-weight:400; }
.tlx-scale { display:flex; gap:10px; }
.actions { display:flex; gap:12px; align-items:center; justify-content:space-between; flex-wrap:wrap; }
"""


def _render_control_html(
    participant_id: str,
    block_name: str,
    packet_items: List[Dict[str, Any]],
) -> str:
    """
    Renders standalone blinded Control A HTML packet.
    Standardized telemetry: `nav_clicks` ONLY counts source inspection / document toggle
    interactions — never verdict selection radio clicks.
    """
    scenario_cards = []
    packet_codes = []
    for idx, item in enumerate(packet_items, start=1):
        pkt_code = item["packet_code"]
        packet_codes.append(pkt_code)
        sc = item["scenario"]
        refs_html = "".join(
            _render_reference_html(pkt_code, r_idx, r)
            for r_idx, r in enumerate(sc.get("reference_documents", []), start=1)
        )
        claim_rows = []
        for c_ord, c in enumerate(sc.get("gold_claims", [])):
            name = f"v_{pkt_code}_{c_ord}"
            claim_rows.append(
                f"<div class='claim-box'>"
                f"<div><strong>Phát biểu {c_ord + 1}:</strong> {html.escape(c['claim_text'])}</div>"
                f"<div class='radios'>"
                f"<label><input type='radio' name='{name}' value='Supported'> Supported (Đúng)</label>"
                f"<label><input type='radio' name='{name}' value='Contradicted'> Contradicted (Sai / Mâu thuẫn)</label>"
                f"<label><input type='radio' name='{name}' value='Unverified'> Unverified (Thiếu căn cứ / Xung đột)</label>"
                f"</div>"
                f"<input class='note-in' id='note_{pkt_code}_{c_ord}' placeholder='Ghi chú ngắn (tuỳ chọn)...'>"
                f"</div>"
            )
        scenario_cards.append(
            f"<section class='card' id='card_{pkt_code}' data-claims='{len(sc.get('gold_claims', []))}'>"
            f"<div class='actions'><div><span class='badge'>Hồ sơ {idx}/{len(packet_items)} · {html.escape(pkt_code)}</span>"
            f" <span style='color:#6e6e73;font-size:13px'>Lĩnh vực: {html.escape(sc['domain'])} · Tra cứu nguồn: <strong id='nav_{pkt_code}'>0</strong> lượt</span></div>"
            f"<div class='timer-bar'><span class='timer-val' id='t_{pkt_code}'>0.0s</span>"
            f"<button type='button' class='btn btn-sec' onclick='toggleTimer(\"{pkt_code}\")' id='btn_{pkt_code}'>Bắt đầu bấm giờ</button>"
            f"</div></div>"
            f"<div class='grid-2'>"
            f"<div><h3>Bản nháp cần kiểm tra</h3><div class='ref-doc'>{html.escape(sc['draft_document']['text'])}</div>"
            f"<h3>Từng phát biểu</h3>{''.join(claim_rows)}</div>"
            f"<div><h3>Tài liệu tham chiếu gốc (Đọc thủ công)</h3>{refs_html}</div>"
            f"</div></section>"
        )

    js = f"""
<script>
const PARTICIPANT_ID = {json.dumps(participant_id)};
const CONDITION = "control_manual";
const PACKET_CODES = {json.dumps(packet_codes)};
const timers = {{}};
const navClicks = {{}};
PACKET_CODES.forEach(c => {{ timers[c] = {{elapsed: 0, start: null, iv: null}}; navClicks[c] = 0; }});
function bumpNavClick(code) {{
  navClicks[code] = (navClicks[code] || 0) + 1;
  const el = document.getElementById('nav_' + code);
  if (el) el.textContent = String(navClicks[code]);
}}
function toggleSourceDoc(code, bodyId) {{
  const el = document.getElementById(bodyId);
  if (!el) return;
  el.style.display = (el.style.display === 'none') ? 'block' : 'none';
  bumpNavClick(code);
}}
function recordSourceInspect(code) {{ bumpNavClick(code); }}
function toggleTimer(code) {{
  const t = timers[code]; const btn = document.getElementById('btn_' + code);
  if (t.start === null) {{
    t.start = performance.now();
    btn.textContent = 'Tạm dừng / Chốt giờ';
    t.iv = setInterval(() => {{
      const cur = t.elapsed + (performance.now() - t.start) / 1000;
      document.getElementById('t_' + code).textContent = cur.toFixed(1) + 's';
    }}, 200);
  }} else {{
    t.elapsed += (performance.now() - t.start) / 1000;
    t.start = null; clearInterval(t.iv);
    btn.textContent = 'Tiếp tục bấm giờ';
    document.getElementById('t_' + code).textContent = t.elapsed.toFixed(1) + 's';
  }}
}}
function exportSubmission() {{
  const reviews = [];
  for (const code of PACKET_CODES) {{
    if (timers[code].start !== null) toggleTimer(code);
    const card = document.getElementById('card_' + code);
    const nClaims = Number(card.dataset.claims || '0');
    const claims = [];
    for (let i = 0; i < nClaims; i++) {{
      const sel = document.querySelector(`input[name="v_${{code}}_${{i}}"]:checked`);
      if (!sel) {{ alert(`Vui lòng chọn kết luận cho tất cả phát biểu tại ${{code}} (Phát biểu ${{i+1}}).`); return; }}
      claims.push({{
        ordinal: i,
        human_verdict: sel.value,
        note: (document.getElementById(`note_${{code}}_${{i}}`)?.value || '').trim()
      }});
    }}
    reviews.push({{
      scenario_id: code,
      triage_time_sec: Number(timers[code].elapsed.toFixed(2)),
      nav_clicks: navClicks[code] || 0,
      claims
    }});
  }}
  const tlx = {{}};
  for (const k of ['mental','physical','temporal','performance','effort','frustration']) {{
    const el = document.querySelector(`input[name="ctrl_tlx_${{k}}"]:checked`);
    tlx[k] = el ? Number(el.value) : 4;
  }}
  const payload = {{ participant_id: PARTICIPANT_ID, condition: CONDITION, scenario_reviews: reviews, nasa_tlx_scores: tlx }};
  const blob = new Blob([JSON.stringify(payload, null, 2)], {{type: 'application/json'}});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `${{PARTICIPANT_ID}}_control.json`;
  a.click();
}}
</script>
"""
    return (
        "<!doctype html><html lang='vi'><head><meta charset='utf-8'>"
        f"<title>RQ3 Control A — {html.escape(participant_id)}</title>"
        f"<style>{_COMMON_CSS}</style></head><body><div class='wrap'>"
        "<div class='card'><div class='actions'><div>"
        f"<h1>VNExtract RQ3 Pilot · Điều kiện Control A (Thủ công)</h1>"
        f"<p style='margin:4px 0;color:#6e6e73'>Mã người duyệt: <strong>{html.escape(participant_id)}</strong> · "
        f"Thứ tự Block: <strong>{html.escape(block_name)}</strong> · Tổng số hồ sơ: {len(packet_items)}</p>"
        "</div><button type='button' class='btn btn-primary' onclick='exportSubmission()'>Tải JSON Nộp Bài Control</button>"
        "</div></div>"
        f"{''.join(scenario_cards)}{_render_nasa_tlx_section('ctrl')}"
        "<div class='card actions'><span>Kiểm tra đủ tất cả phát biểu trước khi tải file JSON gửi điều phối viên.</span>"
        "<button type='button' class='btn btn-primary' onclick='exportSubmission()'>Tải JSON Nộp Bài Control</button></div>"
        f"</div>{js}</body></html>"
    )


def _render_treatment_html(
    participant_id: str,
    block_name: str,
    ws_id: str,
    reviewer_email: str,
    treatment_rows: List[Dict[str, Any]],
) -> str:
    """Renders Treatment B guide page (without embedding credentials) with cross-tab Inspector telemetry."""
    items_html = []
    packet_meta = []
    for idx, row in enumerate(treatment_rows, start=1):
        code = row["packet_code"]
        draft_id = row.get("draft_id") or row["scenario_id"]
        packet_meta.append({"code": code, "draft_id": draft_id})
        rel_url = row["inspector_path"]
        items_html.append(
            f"<tr id='row_{code}'>"
            f"<td><strong>{idx}</strong></td>"
            f"<td><span class='badge'>{html.escape(code)}</span></td>"
            f"<td>{html.escape(row['domain'])}</td>"
            f"<td><a href='{html.escape(rel_url)}' target='_blank' rel='noopener' onclick='recordLaunch(\"{code}\")'>Mở Split-View Inspector</a></td>"
            f"<td><span class='timer-val' id='t_{code}'>0.0s</span> "
            f"<button type='button' class='btn btn-sec' id='btn_{code}' onclick='toggleTimer(\"{code}\")'>Bắt đầu</button></td>"
            f"<td><input type='number' min='0' value='0' readonly id='clk_{code}' style='width:72px;padding:4px;background:#f5f5f7' title='Tự động đếm từ Inspector Focus Pulse'></td>"
            f"</tr>"
        )
    js = f"""
<script>
const PARTICIPANT_ID = {json.dumps(participant_id)};
const CONDITION = "treatment_workslop_guard";
const PACKET_META = {json.dumps(packet_meta)};
const timers = {{}};
const launchClicks = {{}};
PACKET_META.forEach(m => {{ timers[m.code] = {{elapsed: 0, start: null, iv: null}}; launchClicks[m.code] = 0; }});
if (window.location.protocol === 'file:') {{
  const warn = document.getElementById('origin-warning');
  if (warn) warn.style.display = 'block';
}}
function syncNavCounts() {{
  PACKET_META.forEach(m => {{
    let insp = 0;
    try {{ insp = Number(window.localStorage.getItem(`rq3_nav_clicks_${{m.draft_id}}`) || '0'); }} catch (_e) {{}}
    const total = (launchClicks[m.code] || 0) + insp;
    const el = document.getElementById('clk_' + m.code);
    if (el) el.value = String(total);
  }});
}}
window.addEventListener('storage', syncNavCounts);
setInterval(syncNavCounts, 1000);
function recordLaunch(code) {{
  launchClicks[code] = (launchClicks[code] || 0) + 1;
  syncNavCounts();
}}
function toggleTimer(code) {{
  const t = timers[code]; const btn = document.getElementById('btn_' + code);
  if (t.start === null) {{
    t.start = performance.now(); btn.textContent = 'Chốt giờ';
    t.iv = setInterval(() => {{
      const cur = t.elapsed + (performance.now() - t.start) / 1000;
      document.getElementById('t_' + code).textContent = cur.toFixed(1) + 's';
    }}, 200);
  }} else {{
    t.elapsed += (performance.now() - t.start) / 1000; t.start = null; clearInterval(t.iv);
    btn.textContent = 'Tiếp tục'; document.getElementById('t_' + code).textContent = t.elapsed.toFixed(1) + 's';
  }}
}}
function exportTreatmentTiming() {{
  syncNavCounts();
  const reviews = PACKET_META.map(m => {{
    const code = m.code;
    if (timers[code].start !== null) toggleTimer(code);
    let savedClaims = [];
    try {{
      const vMap = JSON.parse(window.localStorage.getItem(`rq3_claim_verdicts_${{m.draft_id}}`) || '{{}}');
      savedClaims = Object.keys(vMap).sort((a, b) => Number(a) - Number(b)).map(k => vMap[k]);
    }} catch (_e) {{}}
    return {{
      scenario_id: code,
      triage_time_sec: Number(timers[code].elapsed.toFixed(2)),
      nav_clicks: Number(document.getElementById('clk_' + code)?.value || 0),
      claims: savedClaims
    }};
  }});
  const tlx = {{}};
  for (const k of ['mental','physical','temporal','performance','effort','frustration']) {{
    const el = document.querySelector(`input[name="trt_tlx_${{k}}"]:checked`);
    tlx[k] = el ? Number(el.value) : 4;
  }}
  const payload = {{ participant_id: PARTICIPANT_ID, condition: CONDITION, workspace_id: {json.dumps(ws_id)}, scenario_reviews: reviews, nasa_tlx_scores: tlx }};
  const blob = new Blob([JSON.stringify(payload, null, 2)], {{type: 'application/json'}});
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `${{PARTICIPANT_ID}}_treatment.json`; a.click();
}}
</script>
"""
    return (
        "<!doctype html><html lang='vi'><head><meta charset='utf-8'>"
        f"<title>RQ3 Treatment B — {html.escape(participant_id)}</title>"
        f"<style>{_COMMON_CSS}</style></head><body><div class='wrap'>"
        "<div id='origin-warning' class='card' style='display:none;background:#fff4e5;border-color:#f59e0b;color:#92400e;'>"
        "<strong>Cảnh báo origin:</strong> Trang đang mở qua <code>file://</code> nên bộ đếm Focus Pulse và phán quyết 3 lớp từ Inspector sẽ không đồng bộ được. "
        f"Hãy mở qua HTTP server VNExtract cùng origin: <code>/pilot/rq3/treatment/{html.escape(participant_id)}</code>."
        "</div>"
        "<div class='card'><div class='actions'><div>"
        "<h1>VNExtract RQ3 Pilot · Điều kiện Treatment B (Workslop Guard Inspector)</h1>"
        f"<p style='margin:4px 0;color:#6e6e73'>Người duyệt: <strong>{html.escape(participant_id)}</strong> · Block: <strong>{html.escape(block_name)}</strong> · Workspace: <code>{html.escape(ws_id)}</code></p>"
        f"<p style='margin:4px 0;font-size:13px'>Tài khoản VNExtract: <code>{html.escape(reviewer_email)}</code> (mật khẩu do điều phối viên phát riêng — không nhúng trong HTML)</p>"
        "</div><button type='button' class='btn btn-primary' onclick='exportTreatmentTiming()'>Tải JSON Timing &amp; NASA-TLX</button>"
        "</div></div>"
        "<div class='card'><h2>Danh sách 8 hồ sơ trong VNExtract Inspector</h2>"
        "<p style='font-size:13px;color:#6e6e73'>Mở trang này tại <code>/pilot/rq3/treatment/"
        f"{html.escape(participant_id)}</code> trên cùng server VNExtract. Bấm <em>Bắt đầu</em>, mở Inspector, chọn cả <strong>Phán quyết 3 lớp (Supported / Contradicted / Unverified)</strong> và trạng thái rà soát trước khi bấm <em>Lưu rà soát</em>, rồi bấm <em>Chốt giờ</em>.</p>"
        f"<table class='ref-table'><thead><tr><th>#</th><th>Mã hồ sơ</th><th>Lĩnh vực</th><th>Link Split-View Inspector (cùng origin)</th><th>Bấm giờ</th><th>Lượt điều hướng nguồn (tự động)</th></tr></thead>"
        f"<tbody>{''.join(items_html)}</tbody></table></div>"
        f"{_render_nasa_tlx_section('trt')}"
        "</div>"
        f"{js}</body></html>"
    )


def _assert_safe_seed_db_path(db_path: Path, *, overwrite_db: bool) -> None:
    """Prevents ever clobbering production `data/app.db` or silently wiping an existing DB."""
    resolved = db_path.resolve()
    prod_db = (PROJECT_ROOT / "data" / "app.db").resolve()
    if resolved == prod_db or resolved.name.lower() == "app.db":
        raise ValueError(f"Refusing to seed/overwrite production database path: {resolved}")
    companions = [db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")]
    if any(p.exists() for p in companions) and not overwrite_db:
        raise FileExistsError(
            f"Target pilot DB already exists ({db_path}). Pass --overwrite-db explicitly or use a fresh path."
        )


def _default_storage_dir_for_db(db_path: Path) -> Path:
    resolved_parent = db_path.resolve().parent
    data_dir = (PROJECT_ROOT / "data").resolve()
    if resolved_parent == data_dir:
        return PROJECT_ROOT / "data" / "pilot_rq3_storage"
    return db_path.parent / f"{db_path.stem}_storage"


def _seed_isolated_pilot_db(
    db_path: Path,
    assignments: List[Dict[str, Any]],
    scenarios_by_id: Dict[str, Dict[str, Any]],
    packet_map: Dict[str, str],
    *,
    storage_dir: Optional[Path] = None,
    overwrite_db: bool = False,
) -> Tuple[Dict[str, Dict[str, Any]], Path]:
    """
    Seeds isolated SQLite database (`db_path`) and isolated CAS storage (`storage_dir`)
    with completed Fast Offline BM25 runs and genuine PyMuPDF PDFs.
    Never modifies `data/app.db` or production `data/storage/`.
    """
    _assert_safe_seed_db_path(db_path, overwrite_db=overwrite_db)

    os.environ["VN_INVOICE_DB_PATH"] = str(db_path)
    import src.database as db_mod
    import src.services.storage as storage_mod
    from src.services.auth_service import AuthService
    from src.services.storage import StorageService
    from src.verification.evidence_store import EvidenceStore
    from src.verification.workslop_service import WorkslopVerificationService

    active_storage = (storage_dir or _default_storage_dir_for_db(db_path)).resolve()
    prod_storage = (PROJECT_ROOT / "data" / "storage").resolve()
    if active_storage == prod_storage:
        raise ValueError(f"Refusing to write pilot files into production data/storage: {active_storage}")

    db_path.parent.mkdir(parents=True, exist_ok=True)
    active_storage.mkdir(parents=True, exist_ok=True)

    for p in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
        if p.exists():
            p.unlink()

    orig_db_path = db_mod.DB_PATH
    orig_storage_dir = storage_mod.BASE_STORAGE_DIR
    db_mod.reset_connection()
    db_mod.DB_PATH = db_path
    storage_mod.BASE_STORAGE_DIR = active_storage
    os.environ["VN_STORAGE_DIR"] = str(active_storage)

    try:
        db_mod.run_migrations()

        admin_id = "usr_rq3_admin"
        admin_pw = AuthService.hash_password("PilotAdmin@2026!")
        treatment_links: Dict[str, Dict[str, Any]] = {}

        with db_mod.get_db_cursor(commit=True) as cur:
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, ?, ?, ?)",
                (admin_id, "admin@vnextract.pilot.vn", admin_pw, "RQ3 Facilitator", "admin"),
            )

        for assign in assignments:
            pid = assign["participant_id"]
            trt_block = assign["block_1"] if assign["block_1"]["condition"] == "treatment_workslop_guard" else assign["block_2"]
            ws_id = f"ws_rq3_{pid.lower()}_treatment"
            uid = pid
            pw_plain = f"Pilot{pid}@2026!"
            pw_hash = AuthService.hash_password(pw_plain)
            email = f"{pid.lower()}@vnextract.pilot.vn"

            with db_mod.get_db_cursor(commit=True) as cur:
                cur.execute(
                    "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, ?, ?, ?)",
                    (uid, email, pw_hash, f"Pilot Reviewer {pid}", "accountant"),
                )
                cur.execute(
                    "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
                    (ws_id, f"RQ3 Pilot {pid} (Workslop Guard)", ws_id, uid),
                )
                cur.execute(
                    "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                    (f"mem_{uuid.uuid4().hex[:8]}", ws_id, uid, "accountant"),
                )

            rows_for_guide: List[Dict[str, Any]] = []
            for sid in trt_block["scenario_ids"]:
                sc = scenarios_by_id[sid]
                pkt_code = packet_map[sid]
                ref_doc_ids: List[str] = []
                for r_idx, ref in enumerate(sc.get("reference_documents", []), start=1):
                    rdoc_id = f"doc_{pid.lower()}_{sid}_r{r_idx}"
                    content = dict(ref.get("content") or {})
                    ver = int(ref.get("source_version") or 1)
                    is_pdf = str(ref.get("doc_type", "")).lower().startswith("pdf") or str(ref.get("filename", "")).lower().endswith(".pdf")
                    mime_type = "application/pdf" if is_pdf else "application/json"
                    filename = str(ref.get("filename") or f"{ref['doc_id']}.json")

                    if is_pdf:
                        pdf_bytes, page_count = _build_reference_pdf_bytes(ref)
                        rel_path, file_hash, _, _ = StorageService.save_file(ws_id, filename, pdf_bytes)
                        file_size = len(pdf_bytes)
                    else:
                        page_count = max(1, int(content.get("page_count") or 1))
                        rel_path = f"pilot_virtual/{ws_id}/{rdoc_id}/{filename}"
                        file_hash = hashlib.sha256(f"{ws_id}:{rdoc_id}:{ver}".encode("utf-8")).hexdigest()
                        file_size = len(json.dumps(content, ensure_ascii=False).encode("utf-8"))

                    with db_mod.get_db_cursor(commit=True) as cur:
                        cur.execute(
                            """
                            INSERT INTO documents (
                                id, workspace_id, filename, file_path, file_size,
                                mime_type, file_hash, doc_type, page_count, status
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'extracted')
                            """,
                            (
                                rdoc_id,
                                ws_id,
                                filename,
                                rel_path,
                                file_size,
                                mime_type,
                                file_hash,
                                ref.get("doc_type", "docx_knowledge"),
                                page_count,
                            ),
                        )
                        rext_id = f"ext_{uuid.uuid4().hex[:8]}"
                        cur.execute(
                            """
                            INSERT INTO extractions (
                                id, document_id, version, is_current, engine, invoice_type,
                                invoice_date, net_amount, vat_amount, total_amount, raw_json
                            ) VALUES (?, ?, ?, 1, 'rq3_pilot_seeder', ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                rext_id,
                                rdoc_id,
                                ver,
                                ref.get("invoice_type", "TAI_LIEU_NOI_BO"),
                                ref.get("invoice_date", "2026-03-31"),
                                ref.get("net_amount", 0.0),
                                ref.get("vat_amount", 0.0),
                                ref.get("total_amount", 0.0),
                                json.dumps(content, ensure_ascii=False),
                            ),
                        )
                        for li in ref.get("line_items") or []:
                            cur.execute(
                                """
                                INSERT INTO line_items (
                                    id, extraction_id, line_no, description, unit,
                                    quantity, unit_price, total_amount, vat_amount
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    f"li_{uuid.uuid4().hex[:8]}",
                                    rext_id,
                                    li.get("line_no", 1),
                                    li.get("description", ""),
                                    li.get("unit", ""),
                                    li.get("quantity", 1),
                                    li.get("unit_price", 0.0),
                                    li.get("total_amount", 0.0),
                                    li.get("vat_amount", 0.0),
                                ),
                            )
                    EvidenceStore.index_document(ws_id, rdoc_id, force=True)
                    ref_doc_ids.append(rdoc_id)

                draft_id = f"doc_{pid.lower()}_{sid}_draft"
                draft_text = sc["draft_document"]["text"]
                with db_mod.get_db_cursor(commit=True) as cur:
                    cur.execute(
                        """
                        INSERT INTO documents (
                            id, workspace_id, filename, file_path, file_size,
                            mime_type, file_hash, doc_type, page_count, status
                        ) VALUES (?, ?, ?, ?, ?, 'application/json', ?, 'docx_knowledge', 1, 'extracted')
                        """,
                        (
                            draft_id,
                            ws_id,
                            f"{sid}.txt",
                            f"pilot_virtual/{ws_id}/{draft_id}/{sid}.txt",
                            len(draft_text.encode("utf-8")),
                            hashlib.sha256(f"{ws_id}:{draft_id}".encode("utf-8")).hexdigest(),
                        ),
                    )
                    cur.execute(
                        """
                        INSERT INTO extractions (
                            id, document_id, version, is_current, engine, invoice_type, raw_json
                        ) VALUES (?, ?, 1, 1, 'rq3_pilot_seeder', 'TAI_LIEU_NOI_BO', ?)
                        """,
                        (
                            f"ext_{uuid.uuid4().hex[:8]}",
                            draft_id,
                            json.dumps({"paragraphs": [draft_text], "full_text": draft_text}, ensure_ascii=False),
                        ),
                    )

                run_data = WorkslopVerificationService.run_verification(
                    workspace_id=ws_id,
                    draft_document_id=draft_id,
                    reference_document_ids=ref_doc_ids,
                    created_by=uid,
                    draft_text_override=draft_text,
                    use_embedding_rrf=False,
                    use_selective_nli=False,
                )
                rows_for_guide.append(
                    {
                        "packet_code": pkt_code,
                        "scenario_id": sid,
                        "draft_id": draft_id,
                        "domain": sc["domain"],
                        "inspector_path": f"/workspaces/{ws_id}/documents/{draft_id}/inspector?run_id={run_data['id']}",
                    }
                )
            treatment_links[pid] = {
                "workspace_id": ws_id,
                "email": email,
                "password": pw_plain,
                "rows": rows_for_guide,
            }
        return treatment_links, active_storage
    finally:
        db_mod.reset_connection()
        db_mod.DB_PATH = orig_db_path
        storage_mod.BASE_STORAGE_DIR = orig_storage_dir


def prepare_pilot_pack(
    output_dir: Path,
    dataset_path: Path = DEFAULT_HELDOUT_DATASET,
    *,
    num_participants: int = 8,
    scenarios_per_set: int = 8,
    balance_verdicts: bool = True,
    iaa_fraction: float = 0.2,
    seed_db_path: Optional[Path] = None,
    storage_dir: Optional[Path] = None,
    overwrite_db: bool = False,
) -> Dict[str, Any]:
    """Builds full RQ3 pilot artifacts inside `output_dir` and optionally seeds `seed_db_path`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    ctrl_dir = output_dir / "control_packets"
    trt_dir = output_dir / "treatment_packets"
    sub_dir = output_dir / "submissions"
    for d in (ctrl_dir, trt_dir, sub_dir):
        d.mkdir(parents=True, exist_ok=True)

    schedule = rq3_eval.generate_schedule(
        num_participants,
        scenarios_per_set,
        dataset_path,
        balance_verdicts=balance_verdicts,
        iaa_fraction=iaa_fraction,
    )
    scenarios_by_id = _load_scenarios_by_id(dataset_path)
    meta = _load_manifest_meta(dataset_path)

    packet_map: Dict[str, str] = {}
    packet_to_scenario: Dict[str, str] = {}
    first_x = next(b["scenario_ids"] for a in schedule["assignments"] for b in (a["block_1"], a["block_2"]) if b["set"] == "Set_X")
    first_y = next(b["scenario_ids"] for a in schedule["assignments"] for b in (a["block_1"], a["block_2"]) if b["set"] == "Set_Y")
    for idx, sid in enumerate(first_x, start=1):
        code = f"PKT_X{idx:02d}"
        packet_map[sid] = code
        packet_to_scenario[code] = sid
    for idx, sid in enumerate(first_y, start=1):
        code = f"PKT_Y{idx:02d}"
        packet_map[sid] = code
        packet_to_scenario[code] = sid

    selected_truth = {}
    for sid in first_x + first_y:
        sc = scenarios_by_id[sid]
        selected_truth[sid] = {
            "packet_code": packet_map[sid],
            "domain": sc["domain"],
            "source_family": sc["source_family"],
            "gold_claims": sc["gold_claims"],
        }

    expected_assignments = {}
    for assign in schedule["assignments"]:
        pid = assign["participant_id"]
        c_blk = assign["block_1"] if assign["block_1"]["condition"] == "control_manual" else assign["block_2"]
        t_blk = assign["block_1"] if assign["block_1"]["condition"] == "treatment_workslop_guard" else assign["block_2"]
        expected_assignments[pid] = {
            "control": list(c_blk["scenario_ids"]),
            "treatment": list(t_blk["scenario_ids"]),
        }

    manifest_organizer = {
        "protocol": schedule["protocol"],
        "dataset_version": meta["dataset_version"],
        "dataset_hash": meta["dataset_hash"],
        "design_seed": schedule["design_seed"],
        "iaa_scenario_ids": schedule["iaa_scenario_ids"],
        "expected_assignments": expected_assignments,
        "packet_code_to_scenario": packet_to_scenario,
        "scenarios": selected_truth,
    }
    (output_dir / "rq3_schedule.json").write_text(json.dumps(schedule, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output_dir / "pilot_manifest_organizer.json").write_text(
        json.dumps(manifest_organizer, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    trt_links: Dict[str, Dict[str, Any]] = {}
    seeded_storage: Optional[Path] = None
    if seed_db_path is not None:
        trt_links, seeded_storage = _seed_isolated_pilot_db(
            seed_db_path,
            schedule["assignments"],
            scenarios_by_id,
            packet_map,
            storage_dir=storage_dir,
            overwrite_db=overwrite_db,
        )

    for assign in schedule["assignments"]:
        pid = assign["participant_id"]
        ctrl_block = assign["block_1"] if assign["block_1"]["condition"] == "control_manual" else assign["block_2"]
        trt_block = assign["block_1"] if assign["block_1"]["condition"] == "treatment_workslop_guard" else assign["block_2"]
        ctrl_name = "Block 1 (Làm trước)" if assign["block_1"]["condition"] == "control_manual" else "Block 2 (Làm sau)"
        trt_name = "Block 1 (Làm trước)" if assign["block_1"]["condition"] == "treatment_workslop_guard" else "Block 2 (Làm sau)"

        ctrl_items = [
            {"packet_code": packet_map[sid], "scenario": scenarios_by_id[sid]}
            for sid in ctrl_block["scenario_ids"]
        ]
        (ctrl_dir / f"{pid}_control.html").write_text(
            _render_control_html(pid, ctrl_name, ctrl_items),
            encoding="utf-8",
        )

        info = trt_links.get(pid)
        if info is None:
            rows = [
                {
                    "packet_code": packet_map[sid],
                    "scenario_id": sid,
                    "draft_id": f"doc_{pid.lower()}_{sid}_draft",
                    "domain": scenarios_by_id[sid]["domain"],
                    "inspector_path": f"/workspaces/ws_rq3_{pid.lower()}_treatment",
                }
                for sid in trt_block["scenario_ids"]
            ]
            info = {"workspace_id": f"ws_rq3_{pid.lower()}_treatment", "email": f"{pid.lower()}@vnextract.pilot.vn", "password": f"Pilot{pid}@2026!", "rows": rows}
        (trt_dir / f"{pid}_treatment.html").write_text(
            _render_treatment_html(pid, trt_name, info["workspace_id"], info["email"], info["rows"]),
            encoding="utf-8",
        )

    # Store facilitator-only login credentials strictly in organizer JSON (never embedded in HTML)
    creds_organizer = {
        "admin": {"email": "admin@vnextract.pilot.vn", "password": "PilotAdmin@2026!"},
        "participants": {
            assign["participant_id"]: {
                "email": (trt_links.get(assign["participant_id"]) or {}).get("email", f"{assign['participant_id'].lower()}@vnextract.pilot.vn"),
                "password": (trt_links.get(assign["participant_id"]) or {}).get("password", f"Pilot{assign['participant_id']}@2026!"),
                "workspace_id": (trt_links.get(assign["participant_id"]) or {}).get("workspace_id", f"ws_rq3_{assign['participant_id'].lower()}_treatment"),
            }
            for assign in schedule["assignments"]
        },
    }
    (output_dir / "pilot_credentials_organizer.json").write_text(
        json.dumps(creds_organizer, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    storage_hint = str(seeded_storage or "data/pilot_rq3_storage")
    db_hint = str(seed_db_path or "data/pilot_rq3.db")
    guide = (
        "# Hướng dẫn Tổ chức Pilot RQ3 (Blind Held-Out v2.2 Hybrid Pack)\n\n"
        f"- **Dataset**: `{meta['dataset_version']}` (`SHA-256: {meta['dataset_hash']}`)\n"
        f"- **Quy mô**: `{num_participants}` người duyệt (`P01`–`P08`) · `{scenarios_per_set}` kịch bản/bộ · `0` giao nhau mẫu gốc (`family_overlap_count = 0`)\n"
        f"- **Tập con chấm chéo 20% IAA**: `{', '.join(schedule['iaa_scenario_ids'])}` (tính riêng `within_control_iaa` và `within_treatment_iaa`)\n\n"
        "## 3 Bước Vận hành Thực tế\n\n"
        "1. **Chạy VNExtract trên DB & Storage Pilot cô lập** (không đụng `data/app.db` và `data/storage/` thật):\n"
        "   ```powershell\n"
        f"   $env:VN_INVOICE_DB_PATH = \"{db_hint}\"\n"
        f"   $env:VN_STORAGE_DIR = \"{storage_hint}\"\n"
        "   python inference/web_app/app.py\n"
        "   ```\n"
        "2. **Phát bài đúng thứ tự `AB`/`BA` trong `rq3_schedule.json` qua cùng HTTP origin**:\n"
        "   - Điều kiện **Control A**: mở `http://127.0.0.1:5000/pilot/rq3/control/P0X` (hoặc tệp HTML offline), bấm giờ, mở/đọc tài liệu tham chiếu (chỉ đếm lượt tra cứu nguồn) và tải `P0X_control.json`.\n"
        "   - Điều kiện **Treatment B**: bắt buộc mở **`http://127.0.0.1:5000/pilot/rq3/treatment/P0X`** (cùng HTTP origin với Inspector để đồng bộ `localStorage`, KHÔNG mở qua `file://`), đăng nhập VNExtract (`p0x@vnextract.pilot.vn`), rà soát từng claim bằng Focus Pulse, chọn **Phán quyết 3 lớp (`Supported`/`Contradicted`/`Unverified`)** + trạng thái rà soát (`confirmed`/`needs_edit`/`dismissed`), và tải `P0X_treatment.json`.\n"
        "3. **Gom đủ toàn bộ bài nộp (`8/8` người · `128/128` lượt) vào `submissions/` và chấm tự động**:\n"
        "   ```powershell\n"
        f"   python scripts/eval_rq3_user_study.py score-pilot --manifest \"{output_dir / 'pilot_manifest_organizer.json'}\" --submissions-dir \"{sub_dir}\" --pilot-db \"{db_hint}\" --output \"{output_dir / 'rq3_empirical_summary.json'}\"\n"
        "   ```\n"
    )
    (output_dir / "FACILITATOR_GUIDE.md").write_text(guide, encoding="utf-8")

    return {
        "output_dir": str(output_dir),
        "dataset_version": meta["dataset_version"],
        "dataset_hash": meta["dataset_hash"],
        "num_participants": num_participants,
        "scenarios_per_set": scenarios_per_set,
        "set_domains": schedule["set_domains"],
        "set_verdicts": schedule["set_verdicts"],
        "iaa_scenario_ids": schedule["iaa_scenario_ids"],
        "control_packets": num_participants,
        "treatment_guides": num_participants,
        "pilot_db_seeded": str(seed_db_path) if seed_db_path else None,
        "pilot_storage_dir": str(seeded_storage) if seeded_storage else None,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare Hybrid RQ3 Human Pilot Pack from Held-Out v2.2.")
    parser.add_argument("--dataset", default=str(DEFAULT_HELDOUT_DATASET))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--participants", type=int, default=8)
    parser.add_argument("--scenarios-per-set", type=int, default=8)
    parser.add_argument("--no-balance-verdicts", action="store_true")
    parser.add_argument("--iaa-fraction", type=float, default=0.2)
    parser.add_argument("--seed-db", default=None, help="Optional isolated SQLite DB path to seed Treatment B Inspector runs.")
    parser.add_argument("--storage-dir", default=None, help="Optional isolated CAS storage directory for pilot PDF files.")
    parser.add_argument("--overwrite-db", action="store_true", help="Explicitly overwrite an existing pilot DB (never app.db).")
    args = parser.parse_args(argv)

    summary = prepare_pilot_pack(
        Path(args.output_dir),
        Path(args.dataset),
        num_participants=args.participants,
        scenarios_per_set=args.scenarios_per_set,
        balance_verdicts=not args.no_balance_verdicts,
        iaa_fraction=args.iaa_fraction,
        seed_db_path=Path(args.seed_db) if args.seed_db else None,
        storage_dir=Path(args.storage_dir) if args.storage_dir else None,
        overwrite_db=args.overwrite_db,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
