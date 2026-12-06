# DATA_MODEL.md — Thiết Kế Cơ Sở Dữ Liệu Dual-Backend (29 Bảng SQLite WAL & PostgreSQL/Supabase)

Tài liệu này mô tả mô hình dữ liệu chuẩn **29 bảng** của **VNExtract** (`v2.0.1` local baseline + `v3.0` Stage 1 Dual-Backend DB theo ADR-039: `implemented` & `offline/mock verified`), vận hành song song trên **SQLite (WAL Mode)** (`migrations/0001`–`0012`) và **Supabase PostgreSQL** (`migrations_pg/0001_v3_postgres_full.sql`).

---

## 1. CẤU HÌNH DUAL-BACKEND ENGINE (`src/database.py`)

`src/database.py` tự động định tuyến kết nối qua biến môi trường `DATABASE_URL`:

| Thành phần | Chế độ Mặc định (`DATABASE_URL` trống) | Chế độ Cloud (`postgres://` / `postgresql://`) |
| :--- | :--- | :--- |
| **Engine** | SQLite 3 (WAL Mode) | PostgreSQL 15+ / Supabase (`psycopg[binary]` + `row_factory=dict_row`) |
| **Migrations** | `migrations/0001`–`0012` | `migrations_pg/0001_v3_postgres_full.sql` |
| **Row Access** | `sqlite3.Row` | `_HybridRow(dict)` — hỗ trợ cả `row['col']` và `row[idx]` |
| **Dịch SQL** | Chạy nguyên bản SQLite `?` | `translate_sql_for_postgres()`: chuyển `?` → `%s`, thoát `%` → `%%`, bỏ qua chuỗi literal nháy đơn/nháy kép và SQL comments `--` / `/* ... */` |
| **Khóa ghi giao dịch** | `begin_write_lock()` → `BEGIN IMMEDIATE` | `begin_write_lock()` → `SELECT pg_advisory_xact_lock(hashtext(?))` |
| **Filesystem Guard** | Tạo `DB_DIR` (`data/`) & kiểm tra durable mount khi `VNEXTRACT_REQUIRE_PERSISTENT_STORAGE=1` | Bỏ qua `DB_DIR.mkdir` để tương thích filesystem chỉ đọc (Vercel Serverless) |

Cấu hình pragma SQLite cục bộ:

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
PRAGMA cache_size = -32000;
PRAGMA temp_store = MEMORY;
```

---

## 2. MA TRẬN TƯƠNG ĐƯƠNG SQLITE WAL ↔ POSTGRESQL (ADR-039)

| Khía cạnh | SQLite WAL (`migrations/0001–0012`) | PostgreSQL / Supabase (`migrations_pg/0001_v3_postgres_full.sql`) |
| :--- | :--- | :--- |
| **Kiểu thời gian** | `DATETIME` (ISO-8601 TEXT) | `TIMESTAMPTZ` (chuẩn hóa múi giờ UTC trong `src/services/auth_service.py`) |
| **Số thực & Nhị phân** | `REAL` / `BLOB` | `DOUBLE PRECISION` / `BYTEA` |
| **Tìm kiếm toàn văn (`evidence_units`)** | Bảng ảo `evidence_units_fts` (`FTS5`, tự fallback lexical khi thiếu FTS5) | Cột sinh `search_tsv tsvector GENERATED ALWAYS AS (...) STORED` + index `USING GIN (search_tsv)` (`plainto_tsquery('simple', ?)` + `ts_rank_cd`) |
| **Truy vấn JSON Manifest** | `json_each` + `json_extract` | `CROSS JOIN LATERAL jsonb_array_elements(...::jsonb)` + `ref.value->>'...'` |
| **Upsert** | `ON CONFLICT(...) DO UPDATE/NOTHING` (hoặc `INSERT OR` ở cache riêng) | `ON CONFLICT (...) DO UPDATE / DO NOTHING` + partial unique indexes (`idx_pay_alloc_unique_btx`, `idx_pay_alloc_unique_vch`) |
| **Kiểm tra bảng** | `sqlite_master` qua `table_exists()` | `information_schema.tables` qua `table_exists()` |
| **Trigger toàn vẹn 3-Way Match** | Trigger kiểm tra chéo tenant `bank_transactions` & tách `match_links.run_id = NULL` (`0012`) | PL/pgSQL `fn_check_bank_tx_workspace()` & `fn_detach_match_run_links()` kèm FK `ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED` |

---

## 3. DANH MỤC 29 BẢNG DỮ LIỆU CHÍNH THỨC

Tổng cộng **28 bảng domain** + **1 bảng vận hành `schema_migrations`** = **29 bảng**:

| Nhóm | Bảng | Nguồn SQLite | Ghi chú Kiến trúc & Multi-Tenant |
| :--- | :--- | :---: | :--- |
| **Định danh & Bảo mật (4)** | `users`, `memberships`, `user_sessions`, `auth_lockouts` | `0001`, `0006`, `0008` | RBAC 6 cấp (`director`, `admin`, `chief`, `auditor`, `accountant`, `viewer`), PBKDF2/SHA256, lockout `TIMESTAMPTZ` |
| **Workspace & Hồ sơ (3)** | `workspaces`, `folders`, `documents` | `0001`, `0007` | Mọi bảng nghiệp vụ khóa ngoại `workspace_id` `ON DELETE CASCADE` + composite `UNIQUE (workspace_id, id)` |
| **Trích xuất & Soát xét (6)** | `jobs`, `extractions`, `line_items`, `validations`, `corrections`, `audit_log` | `0002`, `0007` | Hàng đợi DB `jobs`, phiên bản khóa lạc quan (`version`), append-only `corrections` & `audit_log` |
| **Đối soát & Xuất (6)** | `bank_transactions`, `reconciliations`, `export_batches`, `match_runs`, `match_links`, `payment_allocations` | `0003`, `0004`, `0011`, `0012` | Đối soát 3 lớp + 3-Way Match, partial unique indexes chặn phân bổ trùng sao kê/UNC |
| **RAG Copilot (4)** | `knowledge_bases`, `rag_chunks`, `copilot_sessions`, `copilot_messages` | `0005` | Vector embedding (`BYTEA`/`BLOB` 384D) lọc chặt theo `workspace_id` |
| **Workslop Guard (5)** | `evidence_units`, `verification_runs`, `document_claims`, `claim_evidences`, `verification_source_snapshots` | `0009`, `0010` | FTS5 (SQLite) / `search_tsv` GIN (Postgres), manifest bất biến + snapshot nguồn |
| **Vận hành (1)** | `schema_migrations` | `run_migrations()` | Lưu `version`, `name`, `applied_at` riêng theo backend đang chạy |

---

## 4. SƠ ĐỒ THỰC THỂ QUAN HỆ (ERD — MULTI-TENANT CASCADE)

```mermaid
erDiagram
    users ||--o{ memberships : joins
    users ||--o{ user_sessions : authenticates
    workspaces ||--o{ memberships : has
    workspaces ||--o{ folders : contains
    workspaces ||--o{ documents : owns
    folders ||--o{ documents : groups
    documents ||--o{ jobs : queues
    documents ||--o{ extractions : produces
    extractions ||--o{ line_items : lists
    extractions ||--o{ validations : flags
    extractions ||--o{ corrections : tracks
    workspaces ||--o{ bank_transactions : owns
    documents ||--o{ reconciliations : reconciles
    workspaces ||--o{ match_runs : runs
    documents ||--o{ match_links : links
    match_links ||--o{ payment_allocations : allocates
    workspaces ||--o{ export_batches : generates
    knowledge_bases ||--o{ rag_chunks : embeds
    copilot_sessions ||--o{ copilot_messages : logs
    documents ||--o{ evidence_units : indexes
    documents ||--o{ verification_runs : drafts
    documents ||--o{ verification_source_snapshots : snapshots
    verification_runs ||--o{ document_claims : evaluates
    document_claims ||--o{ claim_evidences : cites
    workspaces ||--o{ audit_log : audits
```

Mọi quan hệ đa tenant (`documents`, `evidence_units`, `verification_runs`, `document_claims`, `claim_evidences`, `match_runs`, `match_links`, `payment_allocations`) bắt buộc dùng khóa ngoại ghép `(workspace_id, id)` với `ON DELETE CASCADE` nhằm loại bỏ rò rỉ dữ liệu chéo workspace ngay ở tầng DBMS.

---

## 5. QUY TẮC NÂNG CẤP SCHEMA (DUAL-MIGRATION)

1. Mọi thay đổi schema mới phải có cặp migration đồng bộ trong cả `migrations/` (SQLite) và `migrations_pg/` (PostgreSQL) theo [`.agents/workflows/add-migration.md`](../../.agents/workflows/add-migration.md).
2. Mọi truy vấn mới trong `src/` phải vượt qua kiểm tra tĩnh không chứa SQLite-only SQL trần và pass bộ kiểm thử `tests/test_v3_postgres_compat.py` + `pytest tests/ -v`.