# AGENTS.md — VNExtract Agent Guidelines & Context Lock

> **VAI TRÒ**: Bạn là AI Agent làm việc trên **VNExtract** (`v2.0.1` local baseline · `v3.0` Cloud Split: `deployed` trên Vercel + Supabase + HF ZeroGPU Worker FP32 `24e4e1b4`; nghiệm thu live `a07363c3` đạt **GO có điều kiện (`CONDITIONAL GO`)** cho luồng văn phòng phẩm → MISA 13 cột, 4 ảnh tổng hợp còn lại tiếp tục theo dõi tại `docs/workspace/LIVE_ACCEPTANCE_REPORT.md`) — Nền tảng hỗ trợ **công ty dịch vụ kế toán** quản lý đa SME (và kế toán nội bộ SME) xoay quanh Golden Flow: Hóa đơn GTGT XML TT78/PDF/ảnh + sao kê ngân hàng → trích xuất → Rule Pack 2026 → kế toán rà soát/duyệt → đối soát → xuất MISA SME.NET 2024 / bảng kê mua vào; bộ kiểm thử tổng hợp `n=10` tại `data/samples/golden_test_set/` (`scripts/eval_golden_xml.py`, `scripts/eval_golden_e2e.py`). Lộ trình mở rộng P0–P2.3 (`implemented` & `offline/mock verified` theo **ADR-040**, bổ sung **ADR-042** FP32/KIE benchmark và **ADR-043** Read-Only Agentic Audit Copilot) xem tại `docs/workspace/MASTER_PLAN_2026_2027.md#8`; các nhóm tài liệu mở rộng khác là *legacy / ngoài phạm vi MVP v3*.

---

## 1. CONTEXT LOCK & MỤC LỤC TÀI LIỆU (BẮT BUỘC)

1. **Đọc trước khi làm việc**:
   - `docs/INDEX.md` (Mục lục tài liệu và thứ tự đọc chuẩn)
   - `AGENTS.md` (Tài liệu này — Hướng dẫn và cam kết kiến trúc)
   - `PRD.md` (Product Requirements Document — Yêu cầu nghiệp vụ & Functional Requirements)
   - `TECH_ARCHITECTURE.md` (Technical Architecture — Kiến trúc kỹ thuật, 37 bảng Dual-Backend SQLite `0001–0015` + PostgreSQL `migrations_pg/0001–0004`, State Machine)
   - `PHASES.md` (Lộ trình Kỹ thuật & Nghiệm thu từng Phase + v3 Cloud Split)
   - `PLAN.md` (Kế hoạch Triển khai Master với Checkbox & Metrics)
   - `DESIGN_SYSTEM.md` (Hệ thống Thiết kế Apple macOS Bento Glass)
   - `docs/workspace/MASTER_PLAN_2026_2027.md`, `docs/workspace/DATA_MODEL.md`, và `docs/workspace/DECISIONS.md` (ADR-001–ADR-043; MVP 1 Rule Pack theo ADR-030; SP27AI28 theo ADR-031; MVP 3 3-Way Match theo ADR-032; v3 Cloud Split theo ADR-039; Roadmap P0–P2.3 theo ADR-040; FP32/KIE benchmark theo ADR-042; Read-Only Agentic Audit Copilot theo ADR-043).
   - *Ghi chú*: Bản gốc cũ trước ngày 2026-11-20 được lưu trữ tại `docs/archive/2026-11-20/` (bao gồm cả `docs/implementation_plan.md` làm backlog tham khảo).

2. **Quy tắc Bất biến về Tài liệu**:
   - Mọi quyết định kiến trúc mới hoặc thay đổi thiết kế phải được ghi nhận vào `docs/workspace/DECISIONS.md`.
   - Giữ tài liệu đồng bộ tuyệt đối với mã nguồn thực tế.

3. **Phạm vi Refactor**:
   - Không tự ý refactor các module nằm ngoài phạm vi yêu cầu của task.
   - Mọi thay đổi mã nguồn phải nằm trong danh sách file được xác định rõ ràng của từng nhiệm vụ.

---

## 2. QUYẾT ĐỊNH CHỐT VÀ NGUYÊN TẮC BẤT BIẾN

- **Local-first, 100% offline**:
  - Hệ thống vận hành độc lập hoàn toàn trên CPU cục bộ.
  - Các kết nối Cloud/Gemini chỉ là Feature Flag bổ trợ, **mặc định TẮT**, chỉ bật theo từng workspace khi có sự đồng ý (consent) tường minh của người dùng.
- **Lưu trữ & Dữ liệu (Dual-Backend DB + Storage + Local-First Baseline)**:
  - Mặc định khi không đặt `DATABASE_URL` / `SUPABASE_URL`: vận hành bằng **SQLite (chế độ WAL - Write-Ahead Logging)** (`migrations/0001–0012`) kết hợp hệ thống tệp cục bộ (`filesystem` CAS).
  - Khi đặt `DATABASE_URL` (`postgres://` / `postgresql://`): chuyển sang **Supabase PostgreSQL** (`migrations_pg/0001_v3_postgres_full.sql`) thông qua Dual-Backend DB Adapter (`src/database.py`, ADR-039 Stage 1).
  - Khi đặt `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`: `StorageService` (`src/services/storage.py`, ADR-039 Stage 2) tự chuyển sang **Supabase Storage REST** (Direct Signed Upload từ trình duyệt qua `direct_upload.js`, lưu URI `supabase://<bucket>/...` ngay trên cột `file_path`, kiểm tra SHA-256/magic bytes/XXE/zip-bomb phía server và `302` signed download).
  - Khi đặt `AI_WORKER_URL` + `AI_WORKER_SECRET`: `PersistentJobQueue` (`src/jobs/queue.py` & `src/jobs/remote_worker.py`, ADR-039 Stage 3) tắt worker loop cục bộ, đẩy job (`202`) kèm Signed URL sang **Stateless Zero-DB HF AI Worker** (`deploy/hf_space_app.py`) và nhận kết quả qua `/api/v1/jobs/<id>/callback` ký HMAC-SHA256 chống replay `±300s`.
  - **TUYỆT ĐỐI KHÔNG** đưa vào các dependency dịch vụ nền nặng như: Redis, Celery, hoặc Elasticsearch (chế độ local nội bộ cũng không bắt buộc Docker).
  - **Quy tắc SQL di động bắt buộc trong `src/`**: Mọi thay đổi schema phải tạo migration song song cho cả `migrations/` và `migrations_pg/`. Cấm viết trực tiếp `BEGIN IMMEDIATE`, `INSERT OR`, `sqlite_master`, `json_each` / `json_extract`, hoặc `strftime(...)` trên truy vấn DB dùng chung — bắt buộc dùng `begin_write_lock()`, `table_exists()`, `ON CONFLICT ... DO ...`, hoặc nhánh tường minh `if is_postgres():`; mọi cột `TIMESTAMPTZ` đọc vào Python phải chuẩn hóa múi giờ an toàn. *(Hai helper cache phụ độc lập `duplicate_detector.py` và `mst_lookup.py` đã được cô lập ở Stage 4 để tự chuyển sang `/tmp` hoặc bộ nhớ RAM khi bật `VERCEL=1`/`VNEXTRACT_SERVERLESS=1`/`DATABASE_URL` hoặc filesystem chỉ đọc).*
- **Regulation-Aware Rule Pack 2026 (ADR-030 — đã tích hợp, kiểm toán độc lập CONDITIONAL GO tại `src/rules/rule_pack.py`)**:
  - Chọn phiên bản theo ngày nghiệp vụ và kỳ áp dụng của từng quy tắc (`evaluate_vat_input_non_cash`, `evaluate_cit_expense_non_cash`, `evaluate_vat_treatment`, `evaluate_e_invoice_regime`, `evaluate_workspace_same_day_non_cash`). Dùng `invoice_date` cho GTGT thông thường, giữ căn cứ, khoảng hiệu lực và bằng chứng. Ngày hoặc hồ sơ không đủ thì chuyển rà soát (`NEEDS_REVIEW`).
  - GTGT dùng ngưỡng lịch sử 20 triệu và ngưỡng 5 triệu từ 01/07/2025 (cùng NĐ 144 trả chậm từ 20/06/2026), xét cộng dồn cùng người mua, MST người bán và ngày mua trong workspace; loại trừ nộp tiền mặt trực tiếp vào tài khoản bên bán. TNDN dùng mốc áp dụng riêng theo NĐ 320 (hiệu lực 15/12/2025) và TT 20. Tách KCT khỏi 0% và `MISSING_DATA`. HĐĐT phân kỳ NĐ 123/70 (`< 01/07/2026`) và Luật 108/NĐ 254/TT 91 (`>= 01/07/2026`).
  - Cấm sao chép điều kiện số tiền sang tầng báo cáo. Toàn bộ pipeline, semantic verifier, internal checks, bank matcher, VAT/MISA exporters, RAG router/analytics/analyst và giao diện đã đọc kết quả chuẩn từ Rule Pack 2026; nhãn xuất sử dụng Bảng kê hóa đơn, chứng từ mua vào nội bộ (không dùng 01-2/GTGT). Xem [Master Plan](docs/workspace/MASTER_PLAN_2026_2027.md) để theo dõi trạng thái MVP 2 (SP27AI28) và MVP 3 (3-Way Match).
- **Trừu tượng hóa Trích xuất (BaseExtractor)**:
  - Luôn duy trì giao diện `BaseExtractor` làm lớp trừu tượng chuẩn cho pipeline.
  - Hỗ trợ kiến trúc All-in-One Model adapter (49 BIO tags), rule-based parser và Qwen 2.5 LoRA CPU phục vụ hỏi đáp nghiệp vụ.

---

## 3. RÀNG BUỘC PHẦN CỨNG (HARDWARE CONSTRAINTS)

- **Cấu hình máy đích**: Intel Core i3 (2 Cores, 4 Threads), 8GB RAM (dung lượng RAM khả dụng thường chỉ ~1GB).
- **Quy tắc huấn luyện**: **TUYỆT ĐỐI KHÔNG** train hoặc fine-tune mô hình cục bộ trên máy này. Mọi tác vụ huấn luyện nặng (LayoutLMv3, Qwen 2.5 LoRA) phải được đóng gói qua Notebook để chạy trên Kaggle/Colab GPU.
- **Kiểm soát luồng CPU (Thread Clamping)**:
  - Luôn duy trì nghiêm ngặt trong mã nguồn Python:
    ```python
    import torch
    torch.set_num_threads(2)
    try:
        if torch.get_num_interop_threads() != 2:
            torch.set_num_interop_threads(2)
    except Exception:
        pass
    ```
  - Và các biến môi trường:
    `OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=2`, `NUMEXPR_NUM_THREADS=2`.
- **Worker suy luận**: Duy trì duy nhất **1 worker** suy luận tại một thời điểm bằng cơ chế `inference_lock` (`threading.Lock()`) để bảo toàn RAM.

---

## 4. NGUYÊN TẮC DỮ LIỆU ZERO TRUST & BẢO MẬT

- **Tenant Isolation (Bắt buộc)**:
  - Mọi truy vấn đọc/ghi dữ liệu nghiệp vụ (documents, folders, jobs, reconcile, exports, kb) bắt buộc phải lọc theo `workspace_id = ?`.
  - Bản chạy thường xác thực bằng phiên hoặc bearer token. Header nhận diện người dùng chỉ dành cho Flask `TESTING`.
  - Không bao giờ cho phép người dùng từ workspace A truy cập dữ liệu của workspace B.
- **Chuẩn hóa số liệu tài chính**:
  - Mọi giá trị số tài chính, tiền tệ, thuế suất bắt buộc phải đi qua hàm `_safe_cast_to_numeric` ở tầng Backend (`src/pipeline/orchestrator.py`).
  - Xử lý dấu phân cách hàng nghìn kiểu Việt Nam (`80.000` $\rightarrow$ `80000.0`).
  - Ở tầng giao diện (Jinja/Templates), bắt buộc dùng filter `| safe_currency` hoặc format có bọc try/catch.
  - **Tuyệt đối không** sử dụng `sum()`, format chuỗi hoặc ép kiểu `float()` / `int()` trực tiếp trên dữ liệu thô chưa qua làm sạch.
- **Xử lý ngoại lệ**:
  - Không để phát sinh lỗi `HTTP 500` không được bắt (unhandled exceptions). Mọi lỗi đều phải có mã lỗi và thông báo thân thiện dạng JSON/HTML kèm `request_id`.
  - Các endpoint kiểm tra trạng thái / polling job: Nếu job còn tồn tại hoặc đang chạy, **không được phép trả về 404**.
- **Chống tấn công & Kiểm soát tệp**:
  - Chống Path Traversal bằng hàm chuẩn hóa `secure_filename`.
  - Chặn Zip-bomb, kiểm tra Magic Bytes thực tế thay vì chỉ tin cậy phần mở rộng tệp.

---

## 5. PHÂN VAI VÀ TRÁCH NHIỆM CÁC CHUYÊN TRÁCH (SPECIALIZED AGENTS)

| Agent Name | Trách nhiệm chính | Các file sở hữu & quản lý |
| :--- | :--- | :--- |
| **WorkspaceAgent** | Quản lý Workspace, Cây thư mục, Upload đa tệp & Direct Signed Upload (`Supabase Storage` / `local CAS`), Tenant Isolation, Hash-based Deduplication. | `src/services/workspace_service.py`, `folder_service.py`, `document_service.py`, `storage.py`, `blueprints/workspaces.py`, `folders.py`, `documents.py`, `templates/workspaces/explorer.html`, `static/js/explorer.js`, `static/js/direct_upload.js` |
| **JobPipelineAgent** | Quản lý Hàng đợi Job (`local SQLite` hoặc `AI_WORKER_URL` dispatch `202` + HMAC callback Zero-DB `hf_space_app.py`), Classifier PyMuPDF, Orchestrator `extract_stateless_bytes`, Rule Engine. | `src/jobs/queue.py`, `src/jobs/remote_worker.py`, `src/pipeline/orchestrator.py`, `classifier.py`, `src/ingestion/docx_handler.py`, `blueprints/jobs.py`, `deploy/hf_space_app.py` |
| **ReviewAuditAgent** | Màn hình Split-View Inspector, Optimistic Locking (versioning), Focus Pulse BBox, Audit Logging. | `src/services/review_service.py`, `audit_service.py`, `blueprints/extractions.py`, `templates/workspaces/inspector.html`, `static/js/inspector.js`, `static/js/evidence_navigation.js` |
| **ReconciliationAgent** | Đối soát 3 lớp và Đối soát 3 bên (3-Way Match: PO/Hợp đồng ↔ Hóa đơn ↔ Phân bổ thanh toán sao kê/UNC nối Rule Pack 2026). | `src/reconcile/internal_checks.py`, `duplicates.py`, `bank_matcher.py`, `three_way_matcher.py`, `blueprints/reconcile.py`, `templates/reconcile.html` |
| **VerificationGuardAgent** | Rule Pack và SP27AI28 Workslop Guard: phiên bản pháp lý, bằng chứng, claim và nghiệm thu benchmark. | `src/rules/rule_pack.py`, `src/verification/*`, `blueprints/verification.py`, `scripts/eval_workplace_factbench.py`, `data/benchmarks/workplace_factbench_vn_mini/`. Phối hợp với ReviewAuditAgent và RAGCopilotAgent. |
| **ExportAgent** | Trung tâm xuất dữ liệu MISA SME.NET 2024 (13 cột chuẩn), Bảng kê thuế GTGT, CSV, Quản lý Batch xuất. | `src/services/misa_exporter.py`, `vat_report_exporter.py`, `csv_exporter.py`, `export_service.py`, `blueprints/exports.py`, `templates/exports.html` |
| **RAGCopilotAgent** | Knowledge Base đa workspace, Chunker phân đoạn ngữ cảnh, Embedder CPU, Vector Store SQLite, SQL Analytics Router và Read-Only Agentic Audit Copilot (`StateGraph` 5 bước + HITL, ADR-043). | `src/rag/chunker.py`, `embedder.py`, `kb_service.py`, `router.py`, `analytics_tools.py`, `copilot_engine.py`, `audit_agent.py`, `blueprints/rag.py`, `templates/rag.html` |
| **DashboardAndQAAgent**| Executive Dashboard tài chính, Biểu đồ Chart.js, Dual-Backend DB Adapter (`src/database.py`, `migrations/`, `migrations_pg/`), Vercel Serverless Entrypoint (`api/index.py`, `vercel.json`, `requirements-vercel.txt`, `.vercelignore`), Sao lưu/Khôi phục (`backup.py`), Healthcheck (`healthcheck.py`), Hardening & Performance. | `src/database.py`, `migrations/`, `migrations_pg/`, `api/index.py`, `vercel.json`, `requirements-vercel.txt`, `.vercelignore`, `blueprints/dashboard.py`, `templates/dashboard_workspace.html`, `static/js/charts.js`, `scripts/backup.py`, `scripts/healthcheck.py`, `tests/` |

---

## 6. MA TRẬN PHÂN QUYỀN RBAC (KHỚP THỰC TẾ BACKEND & UI)

- **UI dropdown hiện hành (4 lựa chọn)**: `admin`, `chief`, `accountant`, `viewer` (khi gặp bản ghi cũ, UI hiển thị label rút gọn).
- **`AuthService` chấp nhận gán (5 vai trò)**: `admin`, `chief`, `auditor`, `accountant`, `viewer` (`update_member_role` cho phép `admin` & `chief` thao tác).
- **Schema DB & `WorkspaceService.role_ranks` (6 cấp)**: `viewer` (1) < `accountant` (2) < `auditor` (3) < `chief` (4) = `director` (4) < `admin` (5).

| Quyền hạn | `director` (DB/Rank) | `admin` | `chief` | `auditor` | `accountant` | `viewer` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Xem Dashboard tổng quan | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| Quản lý Member & Phân quyền (`AuthService`) | ❌ | ✅ | ✅ | ❌ | ❌ | ❌ |
| Tạo / Quản lý Workspace | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ |
| Upload tài liệu / Quản lý Folder | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| Chỉnh sửa dữ liệu trích xuất | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| Phê duyệt / Từ chối (`ReviewService`) | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ |
| Chạy Đối soát (Reconciliation) | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| Xuất dữ liệu (`ExportService`: min `chief`) | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ |
| Hỏi đáp RAG Copilot *(workflow mở rộng)* | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Xem tài liệu (Read-only) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

---

## 7. QUY TRÌNH THỰC HIỆN MỖI TASK (TASK WORKFLOW)

Mỗi khi nhận một nhiệm vụ mới, AI Agent bắt buộc phải thực hiện tuần tự 5 bước:

1. **Pre-flight**:
   - Đọc kỹ tài liệu dự án, đối chiếu mục tiêu với `docs/INDEX.md`, `PHASES.md` và `docs/workspace/DECISIONS.md`.
2. **Kế hoạch ngắn**:
   - Xác định phạm vi các file cần thay đổi, giả định kỹ thuật, và rủi ro tiềm ẩn.
3. **Thực thi**:
   - Chỉ chỉnh sửa đúng các file trong phạm vi nhiệm vụ, áp dụng nguyên tắc Zero Trust Data và Tenant Isolation.
4. **Kiểm tra tính toàn vẹn (Integrity Check)**:
   - Chạy lệnh kiểm tra bắt buộc (Python 3.10, giới hạn 2 luồng CPU):
     ```bash
     python -c "import sys; sys.path.extend(['inference/web_app', '.']); import app; print('App integrity verified!')"
     python scripts/eval_golden_xml.py
     python scripts/eval_golden_e2e.py
     python scripts/eval_ocr_synthetic_holdout.py
     python -m pytest tests/ --ignore=tests/test_all_in_one_sliding_window.py -q
     node --test tests/e2e_mvp2b/js_e2e_nav.test.mjs tests/e2e_mvp2b/js_direct_upload.test.mjs
     git diff --check
     ```
   - Đảm bảo app import thành công, `eval_golden_xml.py` (`n=10`), `eval_golden_e2e.py` (`4/4`) & `eval_ocr_synthetic_holdout.py` (`n=30`) trả `all_passed: true`, **330** pytest chính xanh (`329` chạy trong sandbox + `1` test `asyncio.run` trong `test_hf_worker_runtime.py` chạy trực tiếp trên host Windows ngoài sandbox; riêng `tests/test_all_in_one_sliding_window.py` skip trên CI khi thiếu `models/` và đạt **2/2 passed** cục bộ với checkpoint FP32 `e2234d46`), **23 Node DOM E2E** xanh, và không có lỗi whitespace (`git diff --check`).
5. **Báo cáo nghiệm thu**:
   - Báo cáo rõ ràng: Danh sách file đã đổi, Các quyết định kỹ thuật đã đưa ra, Rủi ro tiềm ẩn (nếu có), và Hướng dẫn kiểm thử cụ thể cho người dùng.
