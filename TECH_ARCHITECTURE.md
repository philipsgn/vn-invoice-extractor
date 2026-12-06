# Technical Architecture — VNExtract

> **Trạng thái**: `v2.0.1` local baseline (`4480779`, ADR-038) · `v3.0` Cloud Split Stages 1–4 theo ADR-039 (`implemented` & `offline/mock verified`; `deployed` lên Vercel + Supabase + HF Worker; `live accepted` đang theo dõi tách biệt).
> **Phạm vi kiến trúc v3**: Trọng tâm là **Golden Flow kế toán SME** (Hóa đơn GTGT XML TT78/PDF/ảnh + sao kê ngân hàng → Rule Pack 2026 → rà soát/duyệt → đối soát → xuất MISA SME.NET 2024 / bảng kê mua vào); 7 nhóm chứng từ v2, Workslop Guard, 3-Way Match PO và RAG là *capability lịch sử / workflow mở rộng ngoài MVP*.
> **Kiến trúc lõi**: Local-first Modular Monolith (mặc định SQLite WAL + Local CAS) & Cloud Split (`DATABASE_URL` → Supabase PostgreSQL; `SUPABASE_URL` → Supabase Storage REST; `AI_WORKER_URL` → Stateless HF AI Worker `202` + HMAC callback; `api/index.py` / `VNEXTRACT_SERVERLESS=1` → Lightweight Control Plane).
> **Cấu hình máy đích cục bộ**: Intel Core i3 (2 Cores, 4 Threads), 8GB RAM (trống khả dụng ~1GB).

---

## 1. QUYẾT ĐỊNH KIẾN TRÚC & NGUYÊN TẮC BẤT BIẾN

1. **Local-first, 100% Offline**:
   - Vận hành khép kín trên máy tính trạm hoặc máy chủ nội bộ.
   - Không phụ thuộc Internet, không bắt buộc dịch vụ điện toán đám mây.
   - Các API Cloud/Gemini là Feature Flag thứ cấp, **mặc định TẮT**, chỉ kích hoạt khi có sự đồng ý tường minh của từng Workspace.
2. **Lưu trữ Dual-Backend (SQLite WAL + Local CAS Mặc định | Supabase PostgreSQL + Storage Tùy chọn)**:
   - **Mặc định cục bộ**: Sử dụng SQLite ở chế độ Write-Ahead Logging (WAL) qua `migrations/0001–0012` và Content-Addressable Storage (`data/storage/<ws_id>/<sha256[:2]>/<sha256>.<ext>`).
   - **Chế độ Cloud PostgreSQL (Stage 1, ADR-039)**: Khi đặt biến `DATABASE_URL` (`postgres://` / `postgresql://`), `src/database.py` tự động chuyển kết nối sang PostgreSQL (`psycopg3` + `row_factory=dict_row`) dùng schema tương đương 29 bảng tại `migrations_pg/0001_v3_postgres_full.sql`, khóa ghi di động `begin_write_lock()`, và bỏ qua tạo thư mục `DB_DIR` cục bộ trên filesystem chỉ đọc.
   - **Chế độ Cloud Storage (Stage 2, ADR-039)**: Khi đặt `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`, `StorageService` (`src/services/storage.py`) tự chuyển sang Supabase Storage REST (không dùng SDK nặng): trình duyệt tải trực tiếp qua `upload-url` + `PUT` signed URL + `upload-complete` (`direct_upload.js`), lưu URI `supabase://<bucket>/...` trong `documents.file_path` / `export_batches.file_path`, kiểm tra SHA-256/magic bytes/XXE/zip-bomb phía server và trả `302` signed download cho `/file` & `/exports/*/download` (`Cache-Control: no-store`).
   - **Không sử dụng** Redis, Celery hay Elasticsearch; vận hành nội bộ không bắt buộc Docker (`Dockerfile` và `docker-compose.prod.yml` phục vụ deploy VPS Linux `x86_64` bền vững theo ADR-038 hoặc Space Demo).
3. **Quản lý tài nguyên phần cứng nghiêm ngặt**:
   - Khống chế CPU 2 luồng: `torch.set_num_threads(2)` và biến môi trường `OMP_NUM_THREADS=2`.
   - Hàng đợi Job SQLite nội tại với duy nhất **1 worker suy luận đồng thời** thông qua `inference_lock` (`threading.Lock()`).
4. **Zero Trust Data**:
   - Mọi số liệu tài chính đi qua hàm `_safe_cast_to_numeric` và filter giao diện `| safe_currency`.
   - Tenant isolation bắt buộc với mệnh đề `workspace_id = ?` trên mọi truy vấn nghiệp vụ.

---

## 2. KIẾN TRÚC TỔNG THỂ (SYSTEM TOPOLOGY)

```mermaid
flowchart TB
    subgraph UI["Giao diện Người dùng (Apple macOS Bento UI)"]
        EXP["File Explorer & Tree View"]
        SPLIT["Inspector & Split-View Review"]
        REC["Reconciliation 3-Layer Matrix"]
        EXPORT["Export Center (MISA / VAT)"]
        DASH["Executive Dashboard (Chart.js)"]
        COPILOT["RAG Drawer Copilot"]
    end

    subgraph APP["Ứng dụng Flask Modular Monolith (Inference App)"]
        ROUTER["Flask Blueprints & RBAC Guard"]
        QUEUE["SQLite Job Queue (1 Worker Lock)"]
        PIPE["Pipeline Orchestrator"]
        NORM["Normalizer & Safe Numeric Cast"]
        RULE["Rule Engine (Deterministic + Semantic)"]
        RECON["Reconcile Engine (3 Lớp)"]
        EXP_SVC["Export Service (MISA 13 Cột)"]
        RAG_SVC["Dual-Path RAG (SQL Analytics + Vector)"]
    end

    subgraph ENGINES["Extracted & AI Engines (CPU Only)"]
        M_ALL["All-in-One Model (49 BIO Tags)"]
        M_EXCEL["Excel Parser (openpyxl)"]
        M_DOCX["Docx Handler (python-docx)"]
        M_PDF["PyMuPDF Digital Text Handler"]
        M_LLM["Qwen 2.5 LoRA CPU (Hỏi đáp thuế)"]
        M_EMBED["multilingual-e5-small (Embedder)"]
    end

    subgraph STORAGE["Tầng Dữ liệu Cục bộ (Local Persistence)"]
        DB[("SQLite WAL: data/app.db (29 bảng schema qua migration 0012)")]
        FS[("Filesystem: data/storage/<ws>/<sha>/")]
        EXP_DIR[("Exports: data/exports/<ws>/")]
        BAK_DIR[("Backups: data/backups/")]
    end

    UI --> ROUTER
    ROUTER --> QUEUE
    QUEUE --> PIPE
    PIPE --> M_ALL
    PIPE --> M_EXCEL
    PIPE --> M_DOCX
    PIPE --> M_PDF
    PIPE --> NORM
    NORM --> RULE
    ROUTER --> RECON
    ROUTER --> EXP_SVC
    ROUTER --> RAG_SVC
    RAG_SVC --> M_LLM
    RAG_SVC --> M_EMBED

    ROUTER --> DB
    QUEUE --> DB
    PIPE --> DB
    PIPE --> FS
    RECON --> DB
    EXP_SVC --> DB
    EXP_SVC --> EXP_DIR
    RAG_SVC --> DB
```

### 2.1. Kiến trúc Dual-Backend & v3 Cloud Split (Stages 1–4 — Đã hoàn tất mã nguồn & test offline trên `main`, ADR-039)

- **Đã triển khai trên `main` (`v3.0-dev` Stages 1–4)**:
  - **Stage 1 (DB)**: `src/database.py` đóng vai trò lớp trừu tượng Dual-Backend (`SQLite WAL` ↔ `Supabase PostgreSQL` qua `DATABASE_URL`), cung cấp `_HybridRow(dict)`, trình dịch SQL an toàn quote/comment (`translate_sql_for_postgres`), khóa giao dịch di động (`begin_write_lock` → `BEGIN IMMEDIATE` / `pg_advisory_xact_lock(hashtext(?))`), và `table_exists()`. Toàn bộ truy vấn đặc thù SQLite trong `rule_pack.py`, `evidence_store.py` (`pg_tsvector` + `jsonb_array_elements`), `workslop_service.py`, `three_way_matcher.py`, `document_service.py`, `dashboard_service.py`, `vector_store.py`, và xử lý `TIMESTAMPTZ` trong `auth_service.py` đã hỗ trợ chạy song song hai backend mà không thay đổi logic/ngưỡng Rule Pack 2026 hay Workslop Guard.
  - **Stage 2 (Storage)**: `src/services/storage.py` (REST nhẹ qua `urllib.request`), `document_service.py` (`register_preuploaded_document`, `find_existing_by_hash`, `count_references_to_path`), `export_service.py` (`save_export_file`, `resolve_batch_download`), `orchestrator.py` (`StorageService.read_bytes`), `workslop_service.py` (`compute_document_page_count` từ PDF bytes), `blueprints/documents.py` (`upload-config`, `upload-url`, `upload-complete`, `302` signed URL `/file` + render trang PDF/ảnh `/preview?page=N`), `blueprints/exports.py`, và frontend `static/js/direct_upload.js` (`explorer.html` / `explorer.js`).
  - **Stage 3 (Stateless Remote AI Worker)**: `src/jobs/remote_worker.py` (ký/xác thực HMAC-SHA256 replay window `±300s`, HTTP `202` dispatch client, runner Zero-DB), `PipelineOrchestrator.extract_stateless_bytes` & `apply_remote_extraction_result`, `PersistentJobQueue` tự tắt local thread khi đặt `AI_WORKER_URL` + `AI_WORKER_SECRET` (fail-safe không chạy OCR nặng trên Web App), `/api/v1/jobs/<job_id>/callback` (HMAC + idempotent), và 2 route FastAPI `/api/v1/worker/health` + `/api/v1/worker/extract` (`202 Accepted`) trên `deploy/hf_space_app.py`.
  - **Stage 4 (Vercel Lightweight Serverless & Cache Isolation)**: `api/index.py` (`VNEXTRACT_SERVERLESS=1`), `vercel.json`, `.vercelignore`, `requirements-vercel.txt` (loại bỏ PyTorch/Paddle/Transformers/OpenCV/NumPy/PyQt5), cô lập `DuplicateDetector` & `MSTLookupService` sang `/tmp` + in-memory fallback khi `VERCEL=1`/`DATABASE_URL`/read-only FS, guard `inference/__init__.py` & `inference/web_app/app.py` (`LOCAL_AI_AVAILABLE`, trả `503 LOCAL_AI_UNAVAILABLE` tại 5 route OCR cục bộ cũ, chuyển `Config.init_dirs()` & `PREVIEW_FOLDER` sang `/tmp`), pure-Python fallback cho `embedder.py` & `vector_store.py`, cloud-aware `scripts/healthcheck.py`, `tests/test_v3_vercel_serverless.py` và checklist nghiệm thu live 3 tầng tại [`deploy/V3_CLOUD_SPLIT_GUIDE.md`](deploy/V3_CLOUD_SPLIT_GUIDE.md).

---

## 3. MÔ HÌNH DỮ LIỆU (29 BẢNG — DUAL-BACKEND SQLITE WAL & POSTGRESQL)

Danh mục sau `migrations/0001`–`0012` (SQLite) và `migrations_pg/0001_v3_postgres_full.sql` (PostgreSQL/Supabase) gồm 28 bảng nghiệp vụ và `schema_migrations` (= 29 bảng). Chi tiết cột, ánh xạ kiểu dữ liệu và trigger xem tại [`docs/workspace/DATA_MODEL.md`](docs/workspace/DATA_MODEL.md).

- **Đồng bộ 2 backend (ADR-039)**:
  - `evidence_units`: SQLite dùng bảng ảo `FTS5` (fallback lexical khi thiếu FTS5); PostgreSQL dùng cột sinh `search_tsv tsvector GENERATED ALWAYS AS (...) STORED` kèm index `USING GIN (search_tsv)` (`plainto_tsquery('simple', ?)` + `ts_rank_cd`), và truy vấn manifest khóa dùng `jsonb_array_elements`.
  - Khóa ghi giao dịch qua `begin_write_lock()`: `BEGIN IMMEDIATE` (SQLite) ↔ `pg_advisory_xact_lock(hashtext(?))` (PostgreSQL).
  - Toàn vẹn 3-Way Match: PL/pgSQL triggers `fn_check_bank_tx_workspace()` và `fn_detach_match_run_links()` kèm khóa ngoại `match_links(workspace_id, run_id)` `ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED`; partial unique indexes `idx_pay_alloc_unique_btx` / `idx_pay_alloc_unique_vch`.
  - Thời gian xác thực: `auth_service.py` chuẩn hóa `TIMESTAMPTZ` có múi giờ về UTC trước khi so sánh lockout và trả ISO-8601.

| Nhóm | Bảng |
| --- | --- |
| Định danh | `users`, `memberships`, `user_sessions`, `auth_lockouts` |
| Workspace | `workspaces`, `folders`, `documents` |
| Trích xuất và soát xét | `jobs`, `extractions`, `line_items`, `validations`, `corrections`, `audit_log` |
| Đối soát và xuất | `bank_transactions`, `reconciliations`, `match_runs`, `match_links`, `payment_allocations`, `export_batches` |
| RAG | `knowledge_bases`, `rag_chunks`, `copilot_sessions`, `copilot_messages` |
| Workslop Guard | `evidence_units`, `verification_runs`, `document_claims`, `claim_evidences`, `verification_source_snapshots` |
| Vận hành | `schema_migrations` |

```mermaid
erDiagram
    users ||--o{ memberships : joins
    workspaces ||--o{ memberships : has
    workspaces ||--o{ folders : contains
    workspaces ||--o{ documents : owns
    documents ||--o{ jobs : processes
    documents ||--o{ extractions : produces
    extractions ||--o{ line_items : lists
    extractions ||--o{ validations : flags
    extractions ||--o{ corrections : tracks
    workspaces ||--o{ bank_transactions : owns
    documents ||--o{ reconciliations : matches
    workspaces ||--o{ match_runs : runs
    documents ||--o{ match_links : links
    match_links ||--o{ payment_allocations : allocates
    workspaces ||--o{ export_batches : generates
    knowledge_bases ||--o{ rag_chunks : indexes
    copilot_sessions ||--o{ copilot_messages : contains
    documents ||--o{ evidence_units : supplies
    documents ||--o{ verification_runs : has_draft
    documents ||--o{ verification_source_snapshots : freezes
    verification_runs ||--o{ document_claims : evaluates
    document_claims ||--o{ claim_evidences : cites
```

MVP 2A/2B SP27AI28 đặt lõi tại `src/verification/`, giao diện điều hướng tại `inference/web_app/templates/workspaces/inspector.html` + `inference/web_app/static/js/evidence_navigation.js` (`WorkslopNav`), và bộ đo offline tại `scripts/eval_workplace_factbench.py` (`data/benchmarks/workplace_factbench_vn_mini/`). Manifest khóa tài liệu nguồn theo workspace và phiên bản extraction. Trên SQLite, trigger của Evidence Store đồng bộ FTS5 với evidence khi thêm, cập nhật hoặc xóa (fallback lexical khi thiếu FTS5); trên PostgreSQL/Supabase, cột `search_tsv` cập nhật tự động qua generated `tsvector` + GIN index. Chi tiết ở [Master Plan](docs/workspace/MASTER_PLAN_2026_2027.md#3-mvp-2--sp27ai28-workslop-guard).

Giao dịch tạo run dùng `begin_write_lock` (`BEGIN IMMEDIATE` trên SQLite / `pg_advisory_xact_lock` trên PostgreSQL) để lập chỉ mục, tách claim, ghi manifest và lưu snapshot trên các phiên bản nhất quán. Bước truy hồi và so bằng chứng chạy sau khi giao dịch này commit.

---

## 4. CHU TRÌNH TRẠNG THÁI CHỨNG TỪ (DOCUMENT STATE MACHINE)

```mermaid
stateDiagram-v2
    [*] --> UPLOADED: Upload thành công
    UPLOADED --> PROCESSING: Worker nhận job
    PROCESSING --> NEEDS_REVIEW: Trích xuất chứng từ tài chính hoàn tất
    PROCESSING --> EXTRACTED: Phân tích văn bản tri thức hoàn tất
    PROCESSING --> FAILED: Lỗi xử lý cuối cùng
    FAILED --> PROCESSING: Retry job
    NEEDS_REVIEW --> APPROVED: Chief / Director duyệt
    NEEDS_REVIEW --> REJECTED: Người có quyền từ chối
    APPROVED --> RECONCILED: Đối soát hoàn tất
    APPROVED --> EXPORTED: Xuất MISA / Bảng kê VAT
    RECONCILED --> EXPORTED: Xuất dữ liệu hoàn chỉnh
```

**Quy tắc phân loại và chuyển trạng thái**:
- Chứng từ tài chính sau khi trích xuất luôn ở `needs_review`; không có auto-approve.
- `docx_knowledge` / `TAI_LIEU_NOI_BO` là văn bản tri thức, sau khi lưu nội dung ở trạng thái `extracted`; không chạy luật thiếu MST/ngày/tổng tiền, không vào luồng phê duyệt hoặc xuất MISA.
- `jobs.status` mô tả vòng đời tác vụ riêng với `documents.status`. Khi job thành công, Worker chỉ được hoàn tất bản ghi job; không được ghi đè trạng thái nghiệp vụ do Orchestrator đã đặt. Các trạng thái cuối `approved`, `rejected`, `exported` không được Worker làm lùi.

---

## 5. PIPELINE TRÍCH XUẤT ĐA TÀI LIỆU 7 NHÓM (HYBRID AUTO-SCAN + OVERRIDE)

1. **Classifier & Hybrid Auto-Scan (7 Nhóm Chứng từ Doanh nghiệp)**:
   - Mặc định tự động nhận diện theo định dạng tệp, mật độ văn bản PyMuPDF và từ khóa pháp lý/nghiệp vụ; hỗ trợ tùy chọn `category_hint` khi upload và API ghi đè Tag `PATCH /api/v1/workspaces/<ws>/documents/<doc>/category` (RBAC `accountant` + đồng bộ lại `analyst_summary` & RAG).
   - 7 nhóm chuẩn:
     1. **Hóa đơn GTGT / Bán hàng / HĐĐT XML** (`invoice_image`, `invoice_pdf_scan`, `invoice_pdf_digital`, `invoice_xml` qua `HDDTXMLParser` chuẩn TT78 có chống XXE).
     2. **Hợp đồng & Báo giá** (`contract_quote`).
     3. **Báo cáo Tài chính B01/B02/B03-DN** (`financial_report`).
     4. **Ngân hàng & Ủy nhiệm chi** (`bank_voucher`).
     5. **Kho & Thu Chi** (`warehouse_cash_voucher`).
     6. **Thuế TNCN & Lương** (`tax_payroll`).
     7. **Tài liệu nội bộ / Tri thức & Bảng kê Excel** (`docx_knowledge`, `spreadsheet`).
2. **Orchestration & Data Analyst**:
   - Tuyến Hóa đơn: Tiền xử lý $\rightarrow$ `BaseExtractor` (All-in-One LayoutLMv3 49 nhãn BIO / Hybrid OCR / `HDDTXMLParser`) $\rightarrow$ Normalizer `_safe_cast_to_numeric` $\rightarrow$ Rule Engine $\rightarrow$ Data Analyst prose (`src/rag/financial_analyst.py`).
   - Tuyến Chứng từ Doanh nghiệp ngoài Hóa đơn: `EnterpriseDocExtractor` bóc tách thực thể/giá trị/số chứng từ và tạo câu phân tích nghiệp vụ riêng (không áp sai luật VAT hóa đơn cho BCTC/Hợp đồng).
   - Tuyến Bảng tính: `openpyxl` / `csv` $\rightarrow$ chuẩn hóa dữ liệu $\rightarrow$ Rule Engine.
   - Tuyến Tri thức (`docx_knowledge` / `TAI_LIEU_NOI_BO`): `python-docx` / PyMuPDF $\rightarrow$ lưu đoạn/bảng thật trong `raw_json` $\rightarrow$ `chunk_text_document()` $\rightarrow$ tạo embedding; không ép vào schema hóa đơn.
3. **Thư mục Google Drive & Triển khai Production**:
   - Cây thư mục phân cấp sử dụng bộ đếm đệ quy (`FolderService.list_folders` + `get_workspace_folder_summary`) đồng bộ live với Explorer; không tạo sẵn thư mục mặc định trống trùng tên Tag.
   - Hỗ trợ chạy cục bộ thuần Python/SQLite (mặc định) và đóng gói Production cho Hugging Face Spaces (`Dockerfile`, `requirements-prod.txt`, `ProxyFix`, `VNEXTRACT_ENV=production`, Gunicorn 1 worker + 4 threads, port `7860`).
4. **Rule Engine**:
   - **Deterministic Rules**: Toán học và MST. Kiểm tra chứng từ thanh toán đang còn điều kiện cũ. Rule Pack theo thời điểm là cổng phát hành mới, xem mục 9.
   - **Semantic Rules** (Kiểm tra mềm): Qwen 2.5 1.5B GGUF (có RAM Guard fallback sang `RuleBasedSemanticVerifier`).

---

## 6. ĐỐI SOÁT 3 LỚP (3-LAYER RECONCILIATION)

- **Lớp 1 (Internal Consistency)**:
  - Kiểm tra toán học dòng hàng so với tổng bill (dung sai cấu hình: mặc định 1đ).
  - Kiểm tra tính hợp lệ của MST doanh nghiệp.
  - Runtime hiện còn cảnh báo cố định. Thiết kế mới dùng ngưỡng GTGT 20 triệu lịch sử hoặc 5 triệu từ 01/07/2025, cộng dồn cùng ngày theo danh tính người mua và người bán, với quy tắc TNDN độc lập.
- **Lớp 2 (Cross-Invoice Duplicate Check)**:
  - Exact Duplicate: So trùng mã hash SHA256 (`seller_mst + invoice_no + date + total`).
  - Near-Duplicate: Cùng MST bán, số tiền xấp xỉ ±5%, phát hành trong khoảng thời gian sát nhau ($\le 3$ ngày).
- **Lớp 3 (Bank Statement Matcher)**:
  - Nhập sao kê ngân hàng dạng XLSX/CSV.
  - So khớp theo 3 bậc: Số tiền chính xác $\rightarrow$ Khoảng thời gian phát sinh $\rightarrow$ So khớp mờ (Fuzzy matching) nội dung chuyển khoản với Mã hóa đơn hoặc MST.
  - Runtime hiện có luồng gỡ cảnh báo khi ghép sao kê. Thiết kế mới coi ghép là đề xuất; chứng từ và phân bổ phải được xác minh trước khi thay đổi kết quả điều kiện thuế.

---

## 7. RAG COPILOT 2 ĐƯỜNG (DUAL-PATH ARCHITECTURE)

Hệ thống tích hợp RAG giải quyết triệt để vấn đề ảo giác (hallucination) trong số liệu tài chính:

```mermaid
flowchart TD
    Q["Câu hỏi của Người dùng"] --> ROUTER{"Intent Router"}
    
    ROUTER -- "Truy vấn Thống kê, Tổng chi, Đếm số lượng" --> SQL["SQL Analytics Tool (Tính toán chính xác 100%)"]
    SQL --> DB[("SQLite WAL Database")]
    DB --> AGG["Tổng hợp & Định dạng safe_currency"]
    AGG --> RESP1["Câu trả lời kèm Bảng số liệu"]
    
    ROUTER -- "Hỏi đáp Điều khoản, Chính sách, Nội dung" --> VEC["Vector Search Engine"]
    VEC --> EMBED["multilingual-e5-small CPU"]
    EMBED --> STORE[("LocalInvoiceVectorStore (NumPy + SQLite)")]
    STORE --> CHUNKS["Top-K Chunks có Trích dẫn (Doc ID, Page, BBox)"]
    CHUNKS --> LLM["Qwen 2.5 LoRA CPU / Template Copilot"]
    LLM --> RESP2["Câu trả lời có Focus Pulse Citation"]
```

---

## 8. QUẢN LÝ TIẾN TRÌNH & PHỤC HỒI SAU SỰ CỐ (RESILIENCE)

- **Khởi động an toàn**: Khi ứng dụng khởi động lại, mọi tác vụ đang ở trạng thái `processing` dở dang được tự động hoàn nguyên về `pending` để tránh mất dữ liệu hoặc nghẽn hàng đợi.
- **Phục hồi cơ sở dữ liệu**: Hỗ trợ kịch bản kiểm tra toàn vẹn định kỳ `PRAGMA integrity_check` và sao lưu trực tuyến không gián đoạn qua `sqlite3.backup` (`scripts/backup.py`).
- **Giám sát sức khỏe**: Endpoint `/health` và CLI `scripts/healthcheck.py` kiểm tra liên tục 5 thành phần cốt lõi: Database, Storage, Inference Lock, Queue, Embedder.

## 9. LỚP KIỂM CHỨNG BẰNG CHỨNG (THIẾT KẾ ĐÍCH)

`Extractor → Evidence Store → Verifier → Severity Scorer → Split-View Inspector`.

- **Rule Pack** cung cấp phiên bản theo `effective_from` / `effective_to`, ngày nghiệp vụ và phạm vi thuế. Trả căn cứ, dữ kiện, lý do và trạng thái; workspace giữ ranh giới truy vấn và cộng dồn.
- **Workslop Guard** chụp phiên bản nguồn, tách claim, truy hồi BM25 và kiểm tra số hoặc ô bảng. Locator hỗ trợ BBox `[0..1000]`, ô bảng và đoạn văn. SQLite WAL, 2 luồng và một `inference_lock` là ràng buộc runtime. Hybrid E5-RRF và NLI chọn lọc cần nghiệm thu riêng theo giới hạn RAM.
- **3-Way Match** liên kết hóa đơn, hợp đồng/PO và chứng từ thanh toán. Giao dịch `begin_write_lock` (`BEGIN IMMEDIATE` trên SQLite / `pg_advisory_xact_lock` trên PostgreSQL) kiểm tra số dư chính xác và ghi audit log cùng phân bổ. Giao dịch sao kê có một đường giữ chỗ giữa BankMatcher và 3-Way Match. Rule Pack đọc bằng chứng đã xác nhận, có nguồn còn hiệu lực và đủ số tiền. Xóa mềm nguồn thu hồi cạnh và tính lại trạng thái liên quan.
- Nguồn pháp lý, hợp đồng hàm, schema MVP và lịch giao ở [Master Plan](docs/workspace/MASTER_PLAN_2026_2027.md). Trạng thái thiết kế được ghi trong ADR-030/031/032.
