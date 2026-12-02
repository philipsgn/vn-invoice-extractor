# Hướng dẫn Lộ trình VNExtract v3 Cloud Split ($0/tháng — ADR-039)

> **Trạng thái trên nhánh `main` (`v3.0-dev`)**: Mới hoàn tất **Stage 1 (Dual-Backend DB Adapter & 29-Table Postgres Schema)**; các chặng **Stage 2–4 chưa triển khai**. Mốc phát hành ổn định hiện tại vẫn là **`v2.0.1` (`4480779`)** chạy Local-First SQLite WAL hoặc VPS Linux (`deploy/VPS_DEPLOY_GUIDE.md`) + Demo ZeroGPU (`deploy/HF_DEPLOY_GUIDE.md`).

> [!WARNING]
> **Chưa triển khai lên Vercel ở Stage 1**: Không push/deploy bản `main` hiện tại lên Vercel Serverless vì tệp tải lên vẫn đang ghi vào local CAS (`storage.py`) và pipeline OCR/LayoutLMv3 vẫn chạy trong cùng tiến trình Flask (`Stages 2–4` sẽ tách phần này).

---

## 1. Tổng quan Kiến trúc 3 Tầng Miễn phí ($0/tháng)

| Tầng | Nền tảng mục tiêu (Free Tier) | Trách nhiệm | Trạng thái |
| :--- | :--- | :--- | :---: |
| **Control Plane & Web UI** | **Vercel Python Serverless** | Flask Blueprints gọn nhẹ + Jinja2/JS (không đóng gói PyTorch/Paddle/LayoutLMv3) | ⏳ Stage 4 |
| **Database Bền vững** | **Supabase Free PostgreSQL (500MB)** | Toàn bộ **29 bảng** nghiệp vụ, Full-Text Search `search_tsv` GIN, Trigger 3-Way Match | ✅ **Stage 1 (Xong)** |
| **File Storage (`>4.5MB` safe)** | **Supabase Free Storage (1GB)** | Trình duyệt upload trực tiếp qua **Direct Signed Upload URL** để né giới hạn 4.5MB của Vercel | ⏳ Stage 2 |
| **Stateless AI Worker** | **Hugging Face Space ZeroGPU** | Chỉ nhận job OCR + LayoutLMv3 + E5 bất đồng bộ (`202 Accepted`) và callback HMAC về Web App | ⏳ Stage 3 |

---

## 2. Lộ trình Chi tiết 4 Chặng trên `main`

- ✅ **Stage 1 — Dual-Backend DB Adapter & 29-Table PostgreSQL Schema** (đã có trên `main`, chờ Codex GO):
  - `src/database.py`: tự động chọn SQLite WAL (local mặc định) hoặc PostgreSQL/Supabase (`DATABASE_URL=postgres://...` / `postgresql://...`), kèm `_HybridRow`, `translate_sql_for_postgres()`, `begin_write_lock()`, `table_exists()`, và bỏ qua tạo `DB_DIR` khi chạy Postgres.
  - `migrations_pg/0001_v3_postgres_full.sql`: 28 bảng domain + `schema_migrations` (= **29 bảng**), GIN `search_tsv`, PL/pgSQL triggers (`fn_check_bank_tx_workspace`, `fn_detach_match_run_links`).
  - Đã port các truy vấn đặc thù SQLite trong `rule_pack.py`, `evidence_store.py` (`pg_tsvector`, `jsonb_array_elements`), `workslop_service.py`, `three_way_matcher.py`, `document_service.py`, `dashboard_service.py`, `vector_store.py`, và chuẩn hóa `TIMESTAMPTZ` tại `auth_service.py`.
  - *Giới hạn đã biết ở Stage 1*: Hai cache cục bộ phụ độc lập (`src/services/duplicate_detector.py`, `src/services/mst_lookup.py`), cùng `scripts/backup.py` và `scripts/healthcheck.py` (công cụ riêng cho SQLite WAL) chưa chuyển sang Postgres trong chặng này và được khoanh vùng tách ở Stage 4.
- ⏳ **Stage 2 — Supabase Storage + Direct Signed Upload API**: Abstraction cho CAS local vs Supabase Storage bucket, cấp Signed Upload URL có kiểm tra tenant + RBAC, xác nhận SHA-256 trước khi xếp hàng job.
- ⏳ **Stage 3 — Stateless HF AI Worker & Async Callback**: Tách endpoint worker chạy OCR/LayoutLMv3/E5 trên ZeroGPU, Web App trả `202 Accepted` và nhận kết quả qua webhook có chữ ký HMAC-SHA256.
- ⏳ **Stage 4 — Vercel Lightweight Entrypoint & Cloud E2E**: Thêm `api/index.py`, `vercel.json`, `requirements-vercel.txt`, cô lập helper SQLite phụ, và nghiệm thu end-to-end.

---

## 3. Hướng dẫn Tự Kiểm thử Live Supabase PostgreSQL (Chạy tay trên Stage 1)

Khi bạn muốn tự kiểm tra `migrations_pg/0001_v3_postgres_full.sql` và `src/database.py` chạy thật trên Supabase Free:

### Cách A — Kiểm tra DDL trực tiếp trong Supabase SQL Editor
1. Tạo dự án mới trên Supabase (gói Free 500MB PostgreSQL), mở **SQL Editor**.
2. Dán toàn bộ nội dung tệp [`migrations_pg/0001_v3_postgres_full.sql`](../migrations_pg/0001_v3_postgres_full.sql) và chạy (**Run**).
3. Kiểm tra 28 bảng domain và index `GIN` đã được tạo:
   ```sql
   SELECT COUNT(*) AS domain_tables
   FROM information_schema.tables
   WHERE table_schema = 'public' AND table_type = 'BASE TABLE';
   -- Kỳ vọng: 28 (sẽ thành 29 sau khi app/run_migrations tạo thêm schema_migrations)
   ```

### Cách B — Chạy `run_migrations()` từ Python trỏ vào Supabase Pooler / Direct URI
1. Cài driver PostgreSQL (khuyến nghị `psycopg[binary]>=3.1` trong virtualenv test):
   ```powershell
   pip install "psycopg[binary]>=3.1"
   ```
2. Đặt biến môi trường `DATABASE_URL` bằng Connection String từ Supabase (**Project Settings → Database**; giữ mật khẩu bí mật, **không** commit vào repo):
   ```powershell
   $env:DATABASE_URL = "postgresql://postgres:<PASSWORD>@<HOST>:5432/postgres"
   $env:PYTHONPATH = "inference/web_app;."
   python -m src.database
   ```
3. Kết quả kỳ vọng in ra: `Database initialized at postgresql://...`, đồng thời kiểm tra trong SQL Editor:
   ```sql
   SELECT version, name, applied_at FROM schema_migrations ORDER BY version;
   -- Kỳ vọng: 1 | 0001_v3_postgres_full.sql
   ```
   Và chạy kiểm tra truy vấn FTS tiếng Việt đơn giản:
   ```sql
   SELECT indexname FROM pg_indexes WHERE tablename = 'evidence_units';
   -- Phải thấy idx_evidence_units_tsv dùng gin (search_tsv)
   ```