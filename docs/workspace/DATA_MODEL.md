# DATA_MODEL.md — Thiết Kế Cơ Sở Dữ Liệu SQLite (Relational Schema & Migrations)

Tài liệu này xác định chi tiết cấu trúc bảng (Schema), ràng buộc khóa ngoại (Foreign Keys), chỉ mục (Indexes) và chiến lược quản lý phiên bản (Migration Strategy) trên nền tảng **SQLite (WAL Mode)** của dự án **VN-Invoice-Extractor**.

---

## 1. CẤU HÌNH HỆ THỐNG CƠ SỞ DỮ LIỆU SQLITE

Để đạt hiệu năng cao tương đương server-grade database mà không tốn RAM và không cần cài đặt thêm dịch vụ nền:

```sql
-- Cấu hình bắt buộc khi khởi tạo kết nối (Connection Pragma)
PRAGMA journal_mode = WAL;          -- Ghi nhật ký Write-Ahead Logging (đọc và ghi đồng thời không bị lock)
PRAGMA synchronous = NORMAL;         -- Cân bằng hoàn hảo giữa tốc độ ghi và an toàn đĩa
PRAGMA foreign_keys = ON;            -- Kích hoạt toàn vẹn tham chiếu khóa ngoại
PRAGMA busy_timeout = 5000;          -- Chờ 5000ms khi có tranh chấp ghi trước khi raise error
PRAGMA cache_size = -32000;          -- Cấp phát 32MB cache RAM cho SQLite
PRAGMA temp_store = MEMORY;          -- Lưu bảng tạm thời trên RAM
```

---

## 2. SƠ ĐỒ THỰC THỂ QUAN HỆ (ENTITY-RELATIONSHIP DIAGRAM)

```mermaid
erDiagram
    users ||--o{ workspaces : owns
    workspaces ||--o{ memberships : has
    users ||--o{ memberships : joins
    workspaces ||--o{ folders : contains
    workspaces ||--o{ documents : owns
    folders ||--o{ documents : groups
    documents ||--o{ jobs : triggers
    documents ||--o{ extractions : produces
    extractions ||--o{ line_items : details
    extractions ||--o{ validations : evaluates
    extractions ||--o{ reconciliations : audits
    workspaces ||--o{ export_batches : generates
    workspaces ||--o{ knowledge_bases : stores
    knowledge_bases ||--o{ chunks : embeds
    workspaces ||--o{ chat_sessions : hosts
    chat_sessions ||--o{ chat_messages : contains
    workspaces ||--o{ audit_log : tracks
```

---

## 3. CHI TIẾT 16 BẢNG DỮ LIỆU (RELATIONAL SCHEMA)

### 3.1. Nhóm Quản trị & Không gian làm việc

#### Bảng `users`
Lưu trữ thông tin người dùng và quyền hạn cục bộ:
```sql
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,                       -- e.g. 'usr_admin_01'
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL,
    avatar_url TEXT,
    role TEXT NOT NULL CHECK(role IN ('admin', 'auditor', 'viewer')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
```

#### Bảng `workspaces`
Môi trường làm việc độc lập của từng phòng ban / quý kế toán:
```sql
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,                       -- e.g. 'ws_q4_financial'
    name TEXT NOT NULL,                        -- e.g. 'Q4 Financial Audits'
    slug TEXT UNIQUE NOT NULL,
    description TEXT,
    owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    settings_json TEXT DEFAULT '{}',           -- Cấu hình riêng: Auto-export MISA, thresholds
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_workspaces_owner ON workspaces(owner_id);
```

#### Bảng `memberships`
Phân quyền người dùng theo từng Workspace:
```sql
CREATE TABLE IF NOT EXISTS memberships (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('admin', 'auditor', 'viewer')),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, user_id)
);
```

#### Bảng `folders`
Quản lý thư mục thông minh (Smart Folders) và thư mục tùy biến:
```sql
CREATE TABLE IF NOT EXISTS folders (
    id TEXT PRIMARY KEY,                       -- e.g. 'fld_gtgt', 'fld_review'
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,                        -- e.g. 'Invoices (GTGT)', 'Needs Review'
    type TEXT NOT NULL CHECK(type IN ('smart', 'custom')),
    icon TEXT NOT NULL DEFAULT '📁',
    filter_rules_json TEXT DEFAULT '{}',       -- Điều kiện lọc tự động: {"invoice_type": "GTGT"}
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_folders_workspace ON folders(workspace_id);
```

---

### 3.2. Nhóm Tài liệu & Hàng đợi Tác vụ

#### Bảng `documents`
Quản lý siêu dữ liệu tệp tin hóa đơn vật lý:
```sql
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,                       -- e.g. 'doc_inv_8941'
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    folder_id TEXT REFERENCES folders(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    file_path TEXT NOT NULL,                   -- Đường dẫn lưu trữ cục bộ: storage/invoices/...
    file_size INTEGER NOT NULL,                -- Dung lượng tính bằng Bytes
    mime_type TEXT NOT NULL,                   -- image/png, application/pdf
    file_hash TEXT NOT NULL,                   -- SHA-256 tránh trùng lặp
    page_count INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK(status IN ('uploaded', 'queued', 'processing', 'extracted', 'error')),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_documents_workspace ON documents(workspace_id);
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(file_hash);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
```

#### Bảng `jobs`
Hàng đợi xử lý tác vụ bất đồng bộ bền vững (thay thế In-Memory JobQueue):
```sql
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,                       -- e.g. 'job_9a8b7c'
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('PENDING', 'PROCESSING', 'DONE', 'FAILED', 'CANCELLED')),
    progress_step INTEGER NOT NULL DEFAULT 0,  -- 1 (OCR) -> 2 (LayoutLMv3) -> 3 (TT 219)
    total_steps INTEGER NOT NULL DEFAULT 3,
    step_description TEXT,
    error_message TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    worker_id TEXT DEFAULT 'local_worker_1',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at DATETIME,
    completed_at DATETIME
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_workspace ON jobs(workspace_id);
```

---

### 3.3. Nhóm Dữ liệu Bóc tách & Chi tiết Mặt hàng

#### Bảng `extractions`
Dữ liệu chuẩn hóa cấp hóa đơn (Header, Footer, Tổng số):
```sql
CREATE TABLE IF NOT EXISTS extractions (
    id TEXT PRIMARY KEY,                       -- e.g. 'ext_doc_8941'
    document_id TEXT UNIQUE NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    invoice_type TEXT NOT NULL DEFAULT 'HOA_DON_GTGT',
    invoice_number TEXT,                       -- Số hóa đơn: '00093585'
    invoice_series TEXT,                       -- Ký hiệu mẫu số: '1K25TAA'
    invoice_date TEXT,                         -- DD/MM/YYYY: '20/09/2024'
    
    vendor_name TEXT,                          -- Tên đơn vị bán
    vendor_tax_id TEXT,                        -- MST bán (10 hoặc 13 số): '0102100740-011'
    vendor_address TEXT,
    
    buyer_name TEXT,                           -- Tên người mua / đơn vị mua
    buyer_tax_id TEXT,                         -- MST người mua (hoặc mã sinh viên)
    buyer_student_id TEXT,                     -- Tách biệt rõ nếu là trường học: 'SE193390'
    buyer_address TEXT,
    
    net_amount REAL DEFAULT 0,                 -- Tiền trước thuế
    vat_rate TEXT,                             -- '0%', '8%', '10%', 'KCT' (Không chịu thuế)
    vat_amount REAL DEFAULT 0,                 -- Tiền thuế GTGT
    total_amount REAL NOT NULL DEFAULT 0,      -- Tổng tiền thanh toán: 28,700,000
    total_in_words TEXT,                       -- Bằng chữ
    currency TEXT NOT NULL DEFAULT 'VND',
    payment_method TEXT,                       -- 'Chuyển khoản', 'Tiền mặt'
    
    confidence_score REAL NOT NULL DEFAULT 0,  -- 0.00 -> 1.00 (e.g. 0.994)
    raw_json TEXT NOT NULL DEFAULT '{}',       -- JSON gốc lưu kèm bounding boxes
    is_verified INTEGER NOT NULL DEFAULT 0,    -- Đã được kiểm toán viên duyệt?
    verified_by TEXT REFERENCES users(id),
    verified_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_extractions_doc ON extractions(document_id);
CREATE INDEX IF NOT EXISTS idx_extractions_vendor_mst ON extractions(vendor_tax_id);
CREATE INDEX IF NOT EXISTS idx_extractions_inv_num ON extractions(invoice_number);
```

#### Bảng `line_items`
Chi tiết từng mặt hàng / dịch vụ trên hóa đơn:
```sql
CREATE TABLE IF NOT EXISTS line_items (
    id TEXT PRIMARY KEY,
    extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    line_no INTEGER NOT NULL DEFAULT 1,        -- Số thứ tự dòng
    description TEXT NOT NULL,                 -- Diễn giải: 'Học phí học kỳ Fall 2024'
    unit TEXT,                                 -- ĐVT: 'Kỳ', 'Cái'
    quantity REAL NOT NULL DEFAULT 1.0,
    unit_price REAL NOT NULL DEFAULT 0.0,
    total_amount REAL NOT NULL DEFAULT 0.0,    -- Thành tiền
    vat_rate TEXT,
    vat_amount REAL DEFAULT 0.0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_line_items_extraction ON line_items(extraction_id);
```

---

### 3.4. Nhóm Kiểm toán Tuân thủ Thuế & Khấu trừ

#### Bảng `validations`
Kết quả chạy các rule kiểm toán logic và toán học:
```sql
CREATE TABLE IF NOT EXISTS validations (
    id TEXT PRIMARY KEY,
    extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    rule_id TEXT NOT NULL,                     -- e.g. 'RULE_HARD_001_MATH_CHECK'
    rule_name TEXT NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('Deterministic', 'Semantic')),
    status TEXT NOT NULL CHECK(status IN ('PASS', 'WARNING', 'FAIL')),
    message TEXT NOT NULL,
    details_json TEXT DEFAULT '{}',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_validations_extraction ON validations(extraction_id);
```

#### Bảng `reconciliations`
Đối chiếu pháp luật thuế và chứng từ kèm theo:
```sql
CREATE TABLE IF NOT EXISTS reconciliations (
    id TEXT PRIMARY KEY,
    extraction_id TEXT UNIQUE NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    
    -- Thẩm định Thông tư 219/2013/TT-BTC
    is_vat_exemption_valid INTEGER NOT NULL DEFAULT 0, -- Khoản 13 Điều 4 TT 219
    is_unc_required INTEGER NOT NULL DEFAULT 0,        -- Hóa đơn >= 20M (Điều 15 TT 219)
    has_unc_voucher INTEGER NOT NULL DEFAULT 0,        -- Đã đính kèm Ủy nhiệm chi?
    is_tax_deductible INTEGER NOT NULL DEFAULT 0,      -- Đủ điều kiện tính chi phí hợp lý?
    
    math_diff_amount REAL NOT NULL DEFAULT 0.0,        -- Sai số toán học
    audit_notes TEXT,
    status TEXT NOT NULL CHECK(status IN ('pending', 'approved', 'rejected')),
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_reconciliations_workspace ON reconciliations(workspace_id);
```

---

### 3.5. Nhóm Báo cáo & Xuất phần mềm Kế toán

#### Bảng `export_batches`
Lịch sử kết xuất dữ liệu sang MISA SME hoặc Bảng kê Thuế:
```sql
CREATE TABLE IF NOT EXISTS export_batches (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    target_system TEXT NOT NULL CHECK(target_system IN ('MISA_SME', 'FAST_ACCOUNTING', 'VAT_REPORT_01_2')),
    file_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    total_invoices INTEGER NOT NULL,
    total_amount REAL NOT NULL,
    exported_by TEXT NOT NULL REFERENCES users(id),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

---

### 3.6. Nhóm RAG Vector Store & Trợ lý Copilot

#### Bảng `knowledge_bases`
Các bộ sưu tập tri thức pháp lý:
```sql
CREATE TABLE IF NOT EXISTS knowledge_bases (
    id TEXT PRIMARY KEY,                       -- e.g. 'kb_tt219_vat'
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,                        -- e.g. 'Thuế TT 219 & 78'
    description TEXT,
    category TEXT NOT NULL CHECK(category IN ('tax_law', 'internal_policy', 'vendor_contract')),
    doc_count INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

#### Bảng `chunks`
Lưu trữ đoạn văn bản và Vector Embeddings nhúng:
```sql
CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    document_title TEXT NOT NULL,              -- e.g. 'Thông tư 219/2013/TT-BTC'
    section_reference TEXT,                    -- e.g. 'Khoản 13 Điều 4'
    content_text TEXT NOT NULL,
    token_count INTEGER NOT NULL,
    embedding_blob BLOB,                       -- Mảng float32 binary (512 hoặc 768 chiều)
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_chunks_kb ON chunks(knowledge_base_id);
```

#### Bảng `chat_sessions`
Phiên đối thoại kiểm toán giữa Người dùng và Trợ lý AI:
```sql
CREATE TABLE IF NOT EXISTS chat_sessions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    title TEXT NOT NULL,                       -- e.g. 'Thẩm định thuế #INV-00093585'
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

#### Bảng `chat_messages`
Lịch sử tin nhắn kèm liên kết trích dẫn neo nguồn (`citations`):
```sql
CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    sender TEXT NOT NULL CHECK(sender IN ('user', 'assistant')),
    message_text TEXT NOT NULL,
    citations_json TEXT DEFAULT '[]',          -- [{"label": "Khoản 13 Điều 4 TT 219", "field_target": "vat_rate"}]
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages(session_id);
```

#### Bảng `audit_log`
Nhật ký hành động tuân thủ an toàn bảo mật (Audit Trail):
```sql
CREATE TABLE IF NOT EXISTS audit_log (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,                      -- 'EXTRACT_INVOICE', 'MANUAL_EDIT_FIELD', 'EXPORT_MISA'
    entity_type TEXT NOT NULL,                 -- 'document', 'extraction', 'reconciliation'
    entity_id TEXT NOT NULL,
    change_diff_json TEXT DEFAULT '{}',        -- Lưu giá trị trước và sau khi sửa
    ip_address TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_audit_log_workspace ON audit_log(workspace_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_created ON audit_log(created_at);
```

---

## 4. CHIẾN LƯỢC QUẢN LÝ MIGRATIONS ĐÁNH SỐ (VERSIONING)

Để đảm bảo nâng cấp cấu trúc cơ sở dữ liệu trên môi trường Offline mà không làm mất dữ liệu người dùng, toàn bộ DDL được quản lý tuần tự qua thư mục `migrations/`:

```text
migrations/
├── 0001_initial_core_schema.sql     # Khởi tạo bảng users, workspaces, folders, documents, jobs
├── 0002_extractions_and_tables.sql  # Khởi tạo bảng extractions, line_items, validations, reconciliations
├── 0003_knowledge_and_chat.sql      # Khởi tạo bảng knowledge_bases, chunks, chat_sessions, chat_messages
└── 0004_fts5_fulltext_search.sql    # Khởi tạo bảng ảo FTS5 cho tìm kiếm toàn văn Spotlight
```

Bảng quản lý phiên bản migration tự động:
```sql
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```
Mỗi khi ứng dụng khởi động, `DatabaseManager` đọc danh sách tệp `migrations/*.sql`, so sánh với `schema_migrations` và chỉ thực thi các migration chưa được áp dụng bên trong một Database Transaction duy nhất (`BEGIN IMMEDIATE ... COMMIT`).
