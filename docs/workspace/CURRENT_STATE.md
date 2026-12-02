# CURRENT_STATE.md — Hiện Trạng Kiến Trúc & Phân Tích Kỹ Thuật

> [!NOTE]
> **HISTORICAL SNAPSHOT (Tài liệu Chụp Lịch Sử trước Refactor Modular Monolith)**: Tài liệu này lưu lại bức tranh giải phẫu ban đầu của `VN-Invoice-Extractor` (khi `app.py` còn monolithic 4,600+ dòng và dùng `AsyncJobQueue` trên RAM). Kiến trúc thực tế hiện tại (**mốc ổn định `v2.0.1` + `v3.0-dev` Stage 1 Dual-Backend DB**, 29 bảng SQLite WAL qua `migrations/0012` và PostgreSQL/Supabase qua `migrations_pg/0001_v3_postgres_full.sql`, 9 Blueprints, Rule Pack 2026, Workslop Guard, 3-Way Match, ADR-038, ADR-039) được mô tả đầy đủ tại [`TECH_ARCHITECTURE.md`](../../TECH_ARCHITECTURE.md), [`DATA_MODEL.md`](DATA_MODEL.md) và [`MASTER_PLAN_2026_2027.md`](MASTER_PLAN_2026_2027.md).

> **Mục tiêu tài liệu**: Bức tranh giải phẫu hiện trạng ban đầu của hệ thống **VN-Invoice-Extractor** (mã nguồn, luồng dữ liệu thật, cấu trúc bộ nhớ, nợ kỹ thuật) trước khi xây dựng các tầng tính năng doanh nghiệp mới.

---

## 1. BẢN ĐỒ MODULE HỆ THỐNG (MODULE MAP)

```text
c:\Users\TanPhat\Documents\DEEPLEARNING\invoice_ocr/
├── inference/
│   ├── web_app/
│   │   ├── app.py                      # Flask REST API + Monolithic Pipeline Handler (4,600+ dòng)
│   │   ├── static/                     # Tệp tĩnh: previews tạm, css, logo
│   │   │   └── temp_previews/          # Ảnh PNG/JPG render tạm thời từ hóa đơn / PDF
│   │   └── templates/
│   │       ├── index.html              # Apple 3-Pane Workspace UI (Zero-State & Active-State)
│   │       └── results_multi.html      # Batch Extraction Results View
│   └── results/                        # Ảnh chụp mẫu và dashboard exports
├── src/
│   ├── preprocessing.py                # Stage 1: Deskew, chuẩn hóa kích thước (W=1588px)
│   ├── run_ocr.py                      # Stage 2: OCR kép (PaddleOCR phát hiện + VietOCR nhận diện)
│   ├── prepare_layoutlmv3.py           # Tiền xử lý dữ liệu chuẩn BIO cho LayoutLMv3
│   ├── layoutlmv3_adapter.py           # Adapter kết nối input OCR với tensor LayoutLMv3
│   ├── auto_label_tokens.py            # Gán nhãn tự động cho tập huấn luyện
│   ├── invoice_schema.py               # Pydantic schema trích xuất
│   ├── engine/
│   │   ├── conflict_resolver.py        # Giải quyết xung đột nhãn giữa các vùng đè lấn
│   │   ├── table_row_rebuilder.py      # Gom nhóm các token cùng dòng Y-axis thành line item
│   │   └── validator.py                # Thẩm định logic trường dữ liệu
│   ├── normalizers/
│   │   ├── vietnamese_spelling_corrector.py # Sửa lỗi chính tả OCR (THÓA ĐƠN -> HÓA ĐƠN) & tách MST/Mã SV
│   │   ├── money_normalizer.py         # Làm sạch tiền tệ -> int/float chuẩn
│   │   ├── date_normalizer.py          # Chuẩn hóa định dạng ngày DD/MM/YYYY
│   │   ├── tax_normalizer.py           # Làm sạch thuế suất (%)
│   │   └── ocr_normalizer.py           # Làm sạch ký tự lạ, khoảng trắng thừa
│   ├── rag/
│   │   └── financial_analyst.py        # Động cơ kiểm toán thuế Thông tư 219/2013 & TT 78/2021
│   ├── services/
│   │   ├── duplicate_detector.py       # Phát hiện hóa đơn trùng lặp (SHA-256 + Số HĐ + Ký hiệu)
│   │   ├── mst_lookup.py               # Tra cứu thông tin MST doanh nghiệp (In-memory mock/cache)
│   │   ├── hddt_xml_parser.py          # Bóc tách file XML chuẩn hóa đơn điện tử Tổng cục Thuế
│   │   ├── misa_exporter.py            # Xuất dữ liệu chứng từ sang Excel chuẩn MISA SME
│   │   └── vat_report.py               # Lập bảng kê thuế GTGT mua vào / bán ra
│   ├── validators/
│   │   └── invoice_validator.py        # Kiểm tra tính toàn vẹn nghiệp vụ hóa đơn
│   └── utils/
│       └── field_helpers.py            # Trích xuất giá trị trường an toàn
├── kaggle/
│   ├── kaggle-train-all-in-one-layoutlmv3.ipynb # Notebook huấn luyện LayoutLMv3 49 nhãn trên GPU
│   └── kaggle-finetune-qwen-invoice.ipynb       # Notebook fine-tune Qwen 2.5 QLoRA trên GPU
└── docs/workspace/
    ├── DECISIONS.md                    # Hồ sơ các quyết định kiến trúc đã chốt
    └── CURRENT_STATE.md                # Tài liệu hiện trạng này
```

---

## 2. SƠ ĐỒ LUỒNG DỮ LIỆU THẬT (ACTUAL INFERENCE PIPELINE)

Hệ thống xử lý từng hóa đơn qua 6 công đoạn tuần tự khép kín:

```mermaid
flowchart TD
    A["HTTP Request (File Upload)"] --> B["Stage 0: Validation<br/>(Kiểm tra ext, mime, size <= 10MB)"]
    B --> C["Stage 1: Preprocessing<br/>(Deskew xoay góc + Scale Width 1588px + PyMuPDF fitz)"]
    C --> D["Stage 2: Dual OCR<br/>(PaddleOCR detect boxes + VietOCR vgg_transformer nhận diện chữ)"]
    D --> E["Stage 3: Token Classification<br/>(Header, Table, Footer Model Inference LayoutLMv3)"]
    E --> F["Stage 4: BIO Repair & Engine<br/>(Spelling Corrector, Tách MST/Mã SV, Gom dòng bảng)"]
    F --> G["Stage 5: Senior Financial Auditor<br/>(Kiểm toán TT 219: Miễn thuế 0% học phí, UNC >= 20M, Sai số toán học)"]
    G --> H["Flatten & Export Output<br/>(Lưu preview PNG + Trả JSON / SPA Dashboard)"]
```

---

## 3. DANH SÁCH TOÀN BỘ ROUTES HIỆN CÓ TRONG `app.py`

| STT | HTTP Method | Route Path | Hàm xử lý | Dữ liệu trả về (Response) | Mô tả nghiệp vụ |
| :---: | :---: | :--- | :--- | :--- | :--- |
| 1 | `GET` | `/` | `index()` | `text/html` (render `index.html`) | Giao diện chính Studio Workspace 3-Pane (Zero-State & Active-State). |
| 2 | `POST` | `/api/v1/extract` | `api_extract()` | `application/json` `{success, request_id, latency_ms, data}` | Trích xuất đồng bộ (Synchronous extraction) cho 1 file hóa đơn. |
| 3 | `POST` | `/api/v1/extract-ajax` | `extract_ajax()` | `application/json` `{success, count, documents, errors}` | Endpoint bất đồng bộ phục vụ SPA Workspace: lưu preview ảnh và trả kết quả trích xuất thật. |
| 4 | `POST` | `/extract-multi` | `extract_multi()` | `text/html` (render `results_multi.html`) | Trích xuất hàng loạt (tối đa 20 file) và render giao diện multi-invoice. |
| 5 | `POST` | `/api/v1/extract/async` | `extract_async()` | `application/json` `{status, job_id, poll_url}` | Đưa job trích xuất vào hàng đợi bất đồng bộ `AsyncJobQueue`. |
| 6 | `GET` | `/api/v1/jobs/<job_id>` | `get_job(job_id)` | `application/json` `{job_id, status, result, error, ...}` | Polling kết quả job theo ID. |
| 7 | `GET` | `/api/v1/jobs/status/<job_id>` | `get_job_status(job_id)` | `application/json` `{job_id, status, ...}` | Kiểm tra trạng thái rút gọn của job (`PENDING`, `PROCESSING`, `DONE`). |
| 8 | `POST` | `/api/v1/update-result` | `update_result()` | `application/json` `{success: True}` | Cập nhật thủ công các trường dữ liệu do người dùng chỉnh sửa trên UI. |
| 9 | `GET` | `/api/v1/jobs/<job_id>/export/<format>` | `export_job_data()` | `application/octet-stream` (CSV / JSON / XLSX) | Tải xuống dữ liệu hóa đơn theo định dạng được chỉ định. |
| 10 | `POST` | `/upload-zip` | `upload_zip()` | `application/json` `{job_id, redirect_url}` | Giải nén file zip chứa nhiều hóa đơn và xếp hàng xử lý hàng loạt. |
| 11 | `GET` | `/dashboard/<job_id>` | `view_dashboard(job_id)` | `text/html` | Xem màn hình Dashboard thống kê cho phiên xử lý batch zip. |
| 12 | `GET` | `/api/v1/mst-lookup` | `api_mst_lookup()` | `application/json` `{status, data: {name, address, status}}` | Tra cứu trạng thái pháp lý của Mã số thuế doanh nghiệp. |
| 13 | `POST` | `/api/v1/check-duplicate` | `api_check_duplicate()` | `application/json` `{is_duplicate: bool, original_invoice_id}` | Kiểm tra hóa đơn đã tồn tại trong hệ thống hay chưa. |
| 14 | `POST` | `/api/v1/parse-hddt-xml` | `api_parse_hddt_xml()` | `application/json` `{success, data: parsed_xml_dict}` | Bóc tách trực tiếp hóa đơn điện tử định dạng XML gốc của TCT. |
| 15 | `POST` | `/api/v1/export/misa` | `api_export_misa()` | `application/vnd.openxmlformats` (.xlsx) | Tạo file bảng tính Excel tích hợp trực tiếp vào phần mềm MISA SME. |
| 16 | `POST` | `/api/v1/export/vat-report` | `api_export_vat_report()` | `application/vnd.openxmlformats` (.xlsx) | Tạo bảng kê khai thuế GTGT mua vào theo mẫu Thông tư 119/2014. |
| 17 | `POST` | `/api/v1/copilot/chat` | `copilot_chat()` | `application/json` `{reply, citations}` | Endpoint hỏi đáp trợ lý RAG tài chính dựa trên ngữ cảnh hóa đơn. |
| 18 | `GET` | `/api/v1/health` | `health()` | `application/json` `{status: "ok", timestamp}` | Kiểm tra trạng thái sống còn của dịch vụ (Liveness probe). |
| 19 | `GET` | `/api/v1/ready` | `ready()` | `application/json` `{ready: bool, models_loaded: bool}` | Kiểm tra tính sẵn sàng phục vụ suy luận của model (Readiness probe). |
| 20 | `GET` | `/api/v1/metrics` | `get_metrics()` | `application/json` (Prometheus-like metrics) | Báo cáo các chỉ số vận hành nội bộ (RAM, Latency, Request count). |
| 21 | `GET` | `/docs` | `swagger_ui()` | `text/html` | Giao diện tài liệu tương tác Swagger UI. |

---

## 4. BẢNG ĐỐI CHIẾU: "HARDCODE ➔ NGUỒN DỮ LIỆU THẬT"

Dưới đây là danh sách phân tích chi tiết toàn bộ các thành phần trên giao diện đang bị hardcode hoặc xử lý mock ở phía client, kèm giải pháp kết nối về nguồn dữ liệu chuẩn trong cơ sở dữ liệu:

| Thành phần Giao diện | Trạng thái Hiện tại trên Code | Bản chất Hiện trạng | Nguồn Dữ Liệu Thật Cần Kết Nối (Target DB/API) |
| :--- | :--- | :--- | :--- |
| **Workspace Switcher** (`📁 Q4 Financial Audits ▼`) | Chuỗi text tĩnh cố định trong `index.html` | Hardcoded string | Bảng `workspaces` (`id, name, slug, owner_id`). API: `GET /api/v1/workspaces`. |
| **Smart Folders Badges** (`All Docs: 0`, `GTGT: 0`, `Excel: 0`, `Review: 0`) | Biến JavaScript `appState.documents.length` đếm cục bộ trên RAM trình duyệt | Tạm thời (mất khi F5) | Bảng `folders` & `documents` query `COUNT(*) GROUP BY folder_id`. API: `GET /api/v1/workspaces/{id}/folders`. |
| **Danh sách Thư mục Thông minh** | 4 mục tĩnh viết sẵn trong HTML | Hardcoded UI | Bảng `folders` (`id, workspace_id, name, type, icon, filter_criteria`). |
| **RAG Knowledge Bases** (`FPT Campus 2026`, `Thuế TT 219`, `Vendor Agreements`) | Danh sách thẻ cứng trong Sidebar | Hardcoded mock | Bảng `knowledge_bases` (`id, workspace_id, name, doc_count, vector_status`). API: `GET /api/v1/knowledge-bases`. |
| **User Avatar & Profile** (`TP` - Tấn Phát) | Thẻ div hình tròn tĩnh `class="user-avatar-pill"` | Hardcoded text | Bảng `users` (`id, email, full_name, avatar_url, role`). API: `GET /api/v1/auth/me`. |
| **Engine Status Box** (`Thread Clamped: 2 Cores`, `In-Memory SQLite Vector: 0 Docs`) | Chuỗi tĩnh trong footer sidebar | Hardcoded HTML | Endpoint `GET /api/v1/system/status` đọc thực tế `psutil.cpu_percent()`, số luồng kẹp và số chunks trong bảng `chunks`. |
| **Live Sync Indicator** (`● Live Sync`) | Thẻ span với chấm màu xanh tĩnh | Chỉ là CSS trang trí | Trạng thái đồng bộ qua WebSocket hoặc Polling sync timestamp từ bảng `audit_log`. |
| **Spotlight Command Search** (`⌘K`) | Hàm `triggerSpotlight()` gọi hàm `prompt()` và `alert()` của browser | Mock UI | Full-text search & Semantic Search API `GET /api/v1/search?q=...` truy vấn FTS5 trên SQLite. |
| **Folder Filter Action** (`filterFolder(type)`) | Hàm JS chỉ thêm/xóa class `.active` trên thẻ HTML | Mock action | Lọc danh sách tệp theo API `GET /api/v1/documents?folder={type}&page_cursor=...`. |
| **Line Items "AUTO-CHECK" Pill** | Thẻ span hiển thị nhãn tĩnh `class="auto-check-pill"` | Tĩnh | Bảng `validations` (`rule_id, status: PASS/WARN/FAIL, diff_amount`). |
| **Nút "Lưu vào Sổ Cái"** | Hàm JS `saveToLedger()` chỉ gọi `alert(...)` | Mock JS | API `POST /api/v1/reconcile/ledger` lưu dữ liệu vào bảng `reconciliations`. |

---

## 5. PHÂN TÍCH HỆ THỐNG LƯU TRỮ JOB HIỆN TẠI (`JobStore`)

Trong `app.py`, việc quản lý tác vụ bất đồng bộ đang sử dụng 2 lớp song song:
1. **`AsyncJobQueue`**:
   - Lưu trữ: `self._jobs: Dict[str, Job] = {}` (Dictionary trong bộ nhớ heap của tiến trình Python).
   - Hàng đợi: `self._queue = deque()` được điều phối bằng luồng nền `threading.Thread(target=self._worker, daemon=True)`.
   - Giới hạn: `Config.JOB_QUEUE_MAXSIZE = 100`.
2. **`JobManager`**:
   - Lưu trữ: Singleton instance lưu `self.jobs = {}`.

### Đánh giá Rủi ro Kỹ thuật:
- **Mất dữ liệu 100% khi khởi động lại (Zero Persistence)**: Vì toàn bộ trạng thái job chỉ nằm trên biến RAM Python, khi server tắt, crash hoặc khởi động lại (restart), toàn bộ danh sách job đang chờ, đang chạy hay đã hoàn thành đều biến mất vĩnh viễn.
- **Không có cơ chế TTL (Time-To-Live)**: Các job đã hoàn thành không được dọn dẹp, gây rò rỉ bộ nhớ (Memory Leak) nếu server chạy nhiều ngày với số lượng lớn request.
- **Không có cơ chế Retry & Recovery**: Nếu tiến trình bị kill khi đang trích xuất, job sẽ kẹt mãi mãi ở trạng thái `JobStatus.PROCESSING`.
- **Giải pháp bắt buộc**: Chuyển toàn bộ việc quản lý job sang bảng `jobs` trong cơ sở dữ liệu SQLite (WAL mode).

---

## 6. PHÂN TÍCH `ModelManager` VÀ MỨC TIÊU THỤ BỘ NHỚ RAM

Lớp `ModelManager` quản lý vòng đời của tất cả các mô hình học sâu.

### Cơ chế nạp mô hình:
- **OCR Kép**:
  - `PaddleOCR` (Text Detection): Khởi tạo một lần lúc nạp server.
  - `VietOCR` (`vgg_transformer.pth`): Tải trọng số từ đĩa `models/vietocr/`.
- **Mô hình Trích xuất Thực thể (3 mô hình riêng lẻ)**:
  - Header Model: `LayoutLMv3ForTokenClassification` từ `model_final_header/final_model`.
  - Table Model: `LayoutLMv3ForTokenClassification` từ `model_final_table/final_model`.
  - Footer Model: `LayoutLMv3ForTokenClassification` từ `model_final_footer/final_model`.
  - Cả 3 mô hình được nạp qua cơ chế Property Lazy Loading kèm Pre-warming thread lúc khởi động.

### Ước tính Bộ nhớ RAM tiêu thụ:

| Thành phần Mô hình / Runtime | Loại mô hình / Trọng số | Dung lượng RAM xấp xỉ |
| :--- | :--- | :---: |
| **PaddleOCR Engine** | DBNet Mobile Detection | ~150 MB |
| **VietOCR Engine** | VGG + Seq2Seq Transformer | ~200 MB |
| **LayoutLMv3 Header Model** | Backbone RoBERTa + Token Classifier | ~500 MB |
| **LayoutLMv3 Table Model** | Backbone RoBERTa + Token Classifier | ~500 MB |
| **LayoutLMv3 Footer Model** | Backbone RoBERTa + Token Classifier | ~500 MB |
| **PyTorch Runtime Overhead** | Tensor context & MKL/OpenBLAS runtime | ~300 MB |
| **Python & Flask Heap** | Libraries, web buffers, cache | ~200 MB |
| **TỔNG DUNG LƯỢNG RAM HIỆN TẠI** | **3-Model LayoutLMv3 Architecture** | **~2.35 GB** |

### Đánh giá Nút thắt Cổ chai (Bottleneck):
- Trên máy đích có 8GB RAM (dung lượng RAM khả dụng thường chỉ ~1GB do hệ điều hành Windows và trình duyệt ngốn 6-7GB), mức tiêu thụ **2.35 GB** dễ đẩy hệ thống vào trạng thái tràn bộ nhớ ảo (Paging / Disk Swapping) khiến CPU bị nghẽn I/O.
- **Giải pháp đã thống nhất**: Huấn luyện **LayoutLMv3 All-in-One duy nhất (49 nhãn BIO)** trên Kaggle GPU để gộp Header, Table, Footer thành 1 mô hình duy nhất. Mức tiêu thụ RAM của tầng trích xuất sẽ giảm ngay lập tức **~1.0 GB**, đưa tổng RAM xuống mức an toàn **~1.35 GB**.

---

## 7. DANH SÁCH NỢ KỸ THUẬT (TECHNICAL DEBT)

1. **File `app.py` nguyên khối (Monolithic File - 4,600+ dòng)**: Chứa tất cả từ cấu hình, tiền xử lý ảnh, OCR, LayoutLMv3 inference, audit rules, Jinja filters, REST routes đến HTML rendering. Cần bóc tách thành kiến trúc Layered rõ ràng (Routes ➔ Controllers ➔ Services ➔ Repositories).
2. **Thiếu Tầng Dữ liệu Bền vững (Persistence Layer)**: Chưa có cơ sở dữ liệu SQLite cấu trúc thực tế cho users, workspaces, folders, documents, jobs. Mọi trạng thái lưu tạm bợ trong RAM và thư mục `extracted_json/`.
3. **Mã số thuế & Tra cứu Mock**: `src/services/mst_lookup.py` đang dùng dữ liệu mock trong bộ nhớ, chưa có bảng tra cứu offline thực tế.
4. **Trộn lẫn Synchronous & Asynchronous**: Các endpoint upload xử lý nặng trực tiếp trên luồng HTTP của Flask làm tăng nguy cơ timeout nếu xử lý hóa đơn PDF nhiều trang.
