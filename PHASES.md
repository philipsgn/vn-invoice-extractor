# PHASES.md — Lộ trình Kỹ thuật 8 Giai đoạn Sản xuất & Trạng thái Thực tế

> **Phạm vi v3 MVP**: Trọng tâm là **Golden Flow** (*Hóa đơn GTGT XML TT78/PDF/ảnh + sao kê ngân hàng → Rule Pack 2026 → rà soát/duyệt → đối soát → xuất MISA/bảng kê*, thuộc Phase 1–7). Phase 8 (RAG Copilot) và các nhóm chứng từ ngoài hóa đơn/sao kê được giữ như *capability mở rộng / legacy ngoài MVP*.

Tài liệu này định nghĩa cấu trúc 8 Phase của quy trình kỹ thuật từ tiếp nhận tệp hóa đơn đến trích xuất, kiểm toán, đối soát, xuất khẩu và hiển thị giao diện.

---

```mermaid
graph TD
    P1["Phase 1: Validation & Ingestion (Workspace/Folders/Upload)"] --> P2["Phase 2: Job Queue & Classifier (SQLite WAL, 1 Worker Lock)"]
    P2 --> P3["Phase 3: Extraction Pipeline (BaseExtractor, All-in-One, Excel, Docx)"]
    P3 --> P4["Phase 4: Normalizer & Safe Cast (_safe_cast_to_numeric)"]
    P4 --> P5["Phase 5: Inspector Split-View & Optimistic Locking Review"]
    P5 --> P6["Phase 6: 3-Layer Tax Reconciliation (Internal, Hash, Bank)"]
    P6 --> P7["Phase 7: Export Center (MISA 13 Cột, VAT Report, CSV)"]
    P7 --> P8["Phase 8: RAG Dual-Path Copilot & Executive Dashboard"]
```

---

### Phase 1: Quản lý Không gian Làm việc & Thu nhận Tệp Đa định dạng (Ingestion Layer)
- **Trạng thái**: Hoàn thành 100% (`[x] Implemented & Verified`)
- **Phạm vi mã nguồn**: `src/services/workspace_service.py`, `folder_service.py`, `document_service.py`, `storage.py`, `blueprints/workspaces.py`, `folders.py`, `documents.py`.
- **Nghiệp vụ**:
  - Hỗ trợ đa định dạng: PDF scan, PDF digital, PNG, JPG, XML TT78, XLSX, XLS, CSV, DOCX (kích thước tối đa 20MB).
  - Cây thư mục phân cấp hợp nhất kiểu Google Drive (`Tất cả tài liệu` + thư mục con, bộ đếm đệ quy đồng bộ live, chống vòng lặp, xóa mềm khôi phục được, phân quyền từ vai trò `accountant` theo `AGENTS.md`).
  - Content-Addressable Storage: lưu trữ theo `data/storage/<ws_id>/<sha256[:2]>/<sha256>.<ext>`.
  - Khử trùng lặp tệp bằng SHA256: tạo bản ghi tham chiếu khi tệp trùng trong cùng workspace.

---

### Phase 2: Hàng đợi Tác vụ SQLite WAL & Phân loại Tự động (Job Queue & Classifier)
- **Trạng thái**: Hoàn thành 100% (`[x] Implemented & Verified`)
- **Phạm vi mã nguồn**: `src/jobs/queue.py`, `src/pipeline/classifier.py`, `blueprints/jobs.py`.
- **Nghiệp vụ**:
  - Hàng đợi tác vụ bất đồng bộ thuần SQLite (không cần Redis/Celery), sống sót và tự phục hồi khi crash (`processing` $\rightarrow$ `pending` khi restart).
  - Cơ chế kiểm soát luồng CPU: `torch.set_num_threads(2)`, duy nhất 1 worker suy luận đồng thời qua `inference_lock`.
  - Phân loại tài liệu bằng PyMuPDF: dưới 30 từ/trang $\rightarrow$ scan, cao $\rightarrow$ digital PDF, nhận diện bảng tính và tri thức DOCX.

---

### Phase 3: Pipeline Trích xuất Đa phương thức 7 Nhóm Chứng từ (Extraction Pipeline)
- **Trạng thái**: Hoàn thành 100% (`[x] Implemented & Verified`)
- **Phạm vi mã nguồn**: `src/pipeline/orchestrator.py`, `src/pipeline/enterprise_doc_extractor.py`, `src/extractors/base.py`, `src/extractors/layoutlmv3_extractor.py`, `src/extraction/xml_parser.py`, `src/ingestion/excel_parser.py`, `src/ingestion/docx_handler.py`, `src/rag/financial_analyst.py`.
- **Nghiệp vụ**:
  - Trừu tượng hóa `BaseExtractor` linh hoạt hoán đổi engine (All-in-One Model adapter 49 BIO tags, Hybrid OCR, `HDDTXMLParser` chuẩn TT78 chống XXE, `EnterpriseDocExtractor` cho 5 nhóm chứng từ doanh nghiệp, `openpyxl`, `python-docx`).
  - Hỗ trợ 7 nhóm Tag màu có chế độ tự động nhận diện (Auto-Scan) + tùy chọn `category_hint` + API ghi đè Tag `PATCH /category`, kèm báo cáo Data Analyst bằng văn xuôi tiếng Việt và cách ly văn bản tri thức (`docx_knowledge`) khỏi kiểm toán hóa đơn.

---

### Phase 4: Chuẩn hóa Dữ liệu Zero Trust & Động cơ Quy tắc (Normalizer & Rule Engine)
- **Trạng thái**: Hoàn thành 100% (`[x] Implemented & Verified`)
- **Phạm vi mã nguồn**: `src/pipeline/orchestrator.py`, `src/rules/engine.py`.
- **Nghiệp vụ**:
  - Hàm an toàn `_safe_cast_to_numeric`: xử lý dấu chấm phân cách hàng nghìn kiểu Việt Nam (`80.000` $\rightarrow$ `80000.0`), xử lý dấu phẩy thập phân.
  - Bộ quy tắc Deterministic:
    - `RULE_MATH_001`: Tiền hàng + VAT = Tổng thanh toán (dung sai 1đ).
    - `RULE_MST_001`: Kiểm tra MST doanh nghiệp 10 hoặc 13 số.
    - Baseline có cảnh báo ngưỡng cố định. Gate Rule Pack 2026 kiểm thử ngưỡng GTGT lịch sử 20 triệu và 5 triệu từ 01/07/2025, cộng dồn, TNDN riêng và từ chối nộp tiền mặt vào tài khoản bên bán.
  - Bộ quy tắc Semantic: Đánh giá tính hợp lý nội dung chi phí qua LLM.

---

### Phase 5: Soát xét Split-View & Phê duyệt Có kiểm soát (Inspector & Review)
- **Trạng thái**: Hoàn thành 100% (`[x] Implemented & Verified`)
- **Phạm vi mã nguồn**: `blueprints/extractions.py`, `templates/inspector.html`, `static/js/inspector.js`, `src/services/review_service.py`, `audit_service.py`.
- **Nghiệp vụ**:
  - Split-view Canvas chuẩn Apple: xem tài liệu, zoom, xoay 90°, phân trang song song với form cấu trúc.
  - Hiệu ứng Focus Pulse liên kết trường dữ liệu với bounding box trực quan.
  - Khóa lạc quan (Optimistic Locking): `version` mismatch trả về HTTP 409 ngăn ngừa ghi đè mất mát dữ liệu.
  - Nhật ký thay đổi chi tiết: `{field, old_value, new_value, user_id, timestamp}` vào bảng `review_history`.
  - Phân quyền duyệt: chỉ vai trò `chief` hoặc `director` có quyền Approve hóa đơn.

---

### Phase 6: Động cơ Đối soát 3 Lớp Tuân thủ Thuế (Reconciliation Engine)
- **Trạng thái**: Hoàn thành 100% (`[x] Implemented & Verified`)
- **Phạm vi mã nguồn**: `src/reconcile/internal_checks.py`, `duplicates.py`, `bank_matcher.py`, `blueprints/reconcile.py`, `templates/reconcile.html`.
- **Nghiệp vụ**:
  - Lớp 1: Kiểm tra toán học nội tại và thuế suất hợp lệ.
  - Lớp 2: Kiểm tra trùng lặp bằng SHA256 (`seller_mst + invoice_no + date + total`) và Near-duplicate ($\pm 5\%$).
  - Lớp 3: Đối chiếu sao kê ngân hàng tự động theo 3 cấp độ (Số tiền $\rightarrow$ Ngày $\rightarrow$ Nội dung mờ/MST).
  - Ghép sao kê đã hỗ trợ. Gate 2026 yêu cầu bằng chứng thanh toán hợp lệ được xác minh trước khi gỡ cảnh báo.

---

### Phase 7: Trung tâm Xuất khẩu Dữ liệu Kế toán (Export Center)
- **Trạng thái**: Hoàn thành 100% (`[x] Implemented & Verified`)
- **Phạm vi mã nguồn**: `src/services/misa_exporter.py`, `vat_report_exporter.py`, `csv_exporter.py`, `export_service.py`, `blueprints/exports.py`, `templates/exports.html`.
- **Nghiệp vụ**:
  - Xuất MISA SME.NET 2024: đúng chuẩn 13 cột bắt buộc bằng `openpyxl` (giữ nguyên kiểu số thực tế).
  - Xuất bảng kê mua vào và CSV. Gate 2026 đồng bộ định danh bảng kê mua vào nội bộ trên mọi đường xuất.
  - Cơ chế kiểm soát: Chặn cứng hoặc cảnh báo khi hóa đơn chưa được duyệt hoặc có trạng thái FAIL.
  - Lưu trữ lịch sử lô xuất `export_batches`, tải lại tệp cũ, ngăn chặn xuất trùng lặp không chủ ý.

---

### Phase 8: RAG Copilot 2 Đường, Read-Only Agentic Audit & Executive Dashboard (Intelligence & Operations)
- **Trạng thái**: Hoàn thành 100% (`[x] Implemented & Verified`)
- **Phạm vi mã nguồn**: `src/rag/chunker.py`, `embedder.py`, `kb_service.py`, `router.py`, `analytics_tools.py`, `copilot_engine.py`, `audit_agent.py`, `blueprints/rag.py`, `templates/rag.html`, `blueprints/dashboard.py`, `templates/dashboard_workspace.html`, `scripts/backup.py`, `scripts/healthcheck.py`.
- **Nghiệp vụ**:
  - RAG 2 đường (Dual-Path Router): Tuyến tính toán số liệu bằng SQL Analytics Tool (cam kết chính xác 100%, không bịa số); Tuyến tra cứu quy định bằng Vector Store SQLite / PostgreSQL + `multilingual-e5-small`.
  - **Read-Only Agentic Audit Copilot (`src/rag/audit_agent.py`, ADR-043)**: Đồ thị trạng thái 5 bước (`plan -> gather_evidence -> critic_verify -> propose_actions -> synthesize_brief`) với adapter `langgraph.graph.StateGraph` tùy chọn và bộ chạy thuần Python `"deterministic_state_graph"`, gom chi tiêu + Rule Pack 2026 + sao kê chưa khớp + policy nội bộ + checklist khóa kỳ + KB qua `/api/v1/workspaces/<workspace_id>/copilot/audit-investigate` kèm `action_items` HITL và `tool_trace`.
  - Dashboard tài chính: Biểu đồ Chart.js tổng chi phí theo tháng, top 10 nhà cung cấp, tỷ lệ tuân thủ thuế PASS/WARN/FAIL.
  - Vận hành tin cậy: Kịch bản backup trực tuyến `backup.py`, kịch bản giám sát 5 thành phần `healthcheck.py`, 100% test cases xanh.

## Lộ trình mở rộng 12/2026–04/2027 (MVP 1/2/3, v3 Cloud Split, P0–P2.3 & ADR-043)

1. ✅ **MVP 1 — Rule Pack 2026** (`src/rules/rule_pack.py`, ADR-030) và chuẩn hóa **Bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ** trên mọi luồng xuất/UI.
2. ✅ **MVP 2A/2B — SP27AI28 Workslop Guard** (`src/verification/`, ADR-031, **GO** Blind Held-Out v2.2 tại `afb4830`) với ba bảng claim/run/evidence + snapshot (`0009`–`0010`), checker số và ô bảng, Inspector `WorkslopNav` và RQ1–RQ2.
3. ✅ **MVP 3 — Đối soát ba bên 3-Way Match** (`src/reconcile/three_way_matcher.py`, ADR-032, **GO** tại `c9f7f6a`), kiểm tra phân bổ tiền `begin_write_lock` (`BEGIN IMMEDIATE` / `pg_advisory_xact_lock`), nối Rule Pack và xác nhận có audit trail (`0011`–`0015` / PostgreSQL `0001`–`0004`, 37 bảng Dual-Backend).
4. ✅ **Release `v2.0.1` (`4480779`, ADR-038)** — Pilot RQ3 được loại khỏi phạm vi theo ADR-034; giữ các cổng benchmark held-out, Docker/VPS local block storage và QA sản phẩm.
5. ✅ **VNExtract v3 Cloud Split (`v3.0`, ADR-039 & ADR-042)** — Kiến trúc 3 tầng `$0/tháng` đã triển khai trên `main` (`deployed`, luồng ảnh văn phòng phẩm → MISA 13 cột đạt GO tại `a07363c3`, kết luận 5 ảnh tổng thể `CONDITIONAL GO`):
   - ✅ **Stage 1**: Hoàn thành Dual-Backend DB Adapter (`src/database.py`), schema 37 bảng PostgreSQL (`migrations_pg/0001–0004`), port toàn bộ truy vấn SQL & `test_v3_postgres_compat.py`.
   - ✅ **Stage 2**: Hoàn thành Dual-Backend `StorageService` (Supabase Storage REST nhẹ + fallback local CAS), Direct Signed Upload API (`upload-config`, `upload-url`, `upload-complete`), phục vụ `/file`, `/preview` & `ExportService`, cùng frontend `direct_upload.js` + `test_v3_supabase_storage.py` & `js_direct_upload.test.mjs`.
   - ✅ **Stage 3**: Hoàn thành Stateless Zero-DB HF AI Worker (`src/jobs/remote_worker.py`), `PipelineOrchestrator.extract_stateless_bytes` & `apply_remote_extraction_result`, `PersistentJobQueue` async `202` dispatch + HMAC callback `/api/v1/jobs/<id>/callback`, FastAPI routes `/api/v1/worker/*` trên `deploy/hf_space_app.py` (FP32 `e2234d46` tại revision `24e4e1b4`), và `tests/test_v3_remote_worker.py`.
   - ✅ **Stage 4**: Hoàn thành Vercel Lightweight Flask Entrypoint (`api/index.py`, `vercel.json`, `requirements-vercel.txt`, `.vercelignore`), cô lập 2 helper cache SQLite phụ (`duplicate_detector.py`, `mst_lookup.py` → `/tmp` + in-memory fallback), guard `inference/__init__.py` + pure-Python embedder/vector fallback + `LOCAL_AI_AVAILABLE` (`503 LOCAL_AI_UNAVAILABLE`), cloud-aware `scripts/healthcheck.py`, và kiểm thử hiện hành **330 pytest chính + 2 sliding-window (`test_all_in_one_sliding_window.py` với checkpoint FP32) + 23 Node DOM E2E + 3 evaluators PASS** (kèm nghiệm thu live `a07363c3`, GitHub CI PASS).
6. ✅ **Lộ trình P0–P2.3 & Read-Only Agentic Audit Copilot (`ADR-040`, `ADR-042`, `ADR-043`)** — Hoàn tất parser sao kê 4 ngân hàng VN, chống chi trùng, gợi ý định khoản CoA theo workspace, kiểm toán kỳ `DD/MM/YYYY` (`8c91c76a`), kiểm tra policy nội bộ, so sánh báo giá RFQ, thẩm định KIE GCN (`bf7ae0dd`) và Read-Only Agentic Audit Copilot (`src/rag/audit_agent.py`, `tests/test_agentic_audit_copilot.py`).

Lịch theo tuần, lộ trình v3 và cổng nghiệm thu ở [Master Plan](docs/workspace/MASTER_PLAN_2026_2027.md) và [`deploy/V3_CLOUD_SPLIT_GUIDE.md`](deploy/V3_CLOUD_SPLIT_GUIDE.md).
