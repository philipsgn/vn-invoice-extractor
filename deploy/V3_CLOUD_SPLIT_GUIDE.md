# Hướng dẫn Lộ trình VNExtract v3 Cloud Split ($0/tháng — ADR-039)

> **Trạng thái trên nhánh `main` (`v3.0-dev`)**: Đã hoàn tất **Stages 1–3** — Dual-Backend DB Adapter & 29-Table Postgres Schema (**Stage 1**), Supabase Storage REST & Direct Signed Upload (**Stage 2**), và Stateless HF ZeroGPU AI Worker + Async `202` Dispatch & HMAC Callback (**Stage 3**); chặng **Stage 4 đã lên kế hoạch, chưa triển khai**. Mốc phát hành ổn định hiện tại vẫn là **`v2.0.1` (`4480779`)** chạy Local-First SQLite WAL hoặc VPS Linux (`deploy/VPS_DEPLOY_GUIDE.md`) + Demo ZeroGPU (`deploy/HF_DEPLOY_GUIDE.md`).

> [!WARNING]
> **Chưa triển khai lên Vercel ở Stage 3**: Không push/deploy bản `main` hiện tại lên Vercel Serverless vì `requirements.txt` vẫn còn PyTorch/OCR và chưa có `api/index.py` / `vercel.json` (**Stage 4** sẽ tách Vercel lightweight entrypoint và cô lập 2 helper cache SQLite phụ).

---

## 1. Tổng quan Kiến trúc 3 Tầng Miễn phí ($0/tháng)

| Tầng | Nền tảng mục tiêu (Free Tier) | Trách nhiệm | Trạng thái |
| :--- | :--- | :--- | :---: |
| **Control Plane & Web UI** | **Vercel Python Serverless** | Flask Blueprints gọn nhẹ + Jinja2/JS (không đóng gói PyTorch/Paddle/LayoutLMv3) | ⏳ Stage 4 (Kế hoạch) |
| **Database Bền vững** | **Supabase Free PostgreSQL (500MB)** | Toàn bộ **29 bảng** nghiệp vụ, Full-Text Search `search_tsv` GIN, Trigger 3-Way Match | ✅ **Stage 1 (Xong)** |
| **File Storage (`>4.5MB` safe)** | **Supabase Free Storage (1GB)** | Trình duyệt upload trực tiếp qua **Direct Signed Upload URL** để né giới hạn 4.5MB của Vercel, tải xuống qua `302` signed URL (`Cache-Control: no-store`) | ✅ **Stage 2 (Xong)** |
| **Stateless AI Worker** | **Hugging Face Space ZeroGPU** | Chạy Zero-DB (`GET /api/v1/worker/health`, `POST /api/v1/worker/extract` trả `202 Accepted`), stream tải file qua Signed URL `600s` và callback HMAC-SHA256 về Web App | ✅ **Stage 3 (Xong)** |

---

## 2. Lộ trình Chi tiết 4 Chặng trên `main`

- ✅ **Stage 1 — Dual-Backend DB Adapter & 29-Table PostgreSQL Schema** (đã hoàn tất trên `main`, kiểm toán Codex `2425d18`):
  - `src/database.py`: tự động chọn SQLite WAL (local mặc định) hoặc PostgreSQL/Supabase (`DATABASE_URL=postgres://...` / `postgresql://...`), kèm `_HybridRow`, `translate_sql_for_postgres()`, `begin_write_lock()`, `table_exists()`, và bỏ qua tạo `DB_DIR` khi chạy Postgres.
  - `migrations_pg/0001_v3_postgres_full.sql`: 28 bảng domain + `schema_migrations` (= **29 bảng**), GIN `search_tsv`, PL/pgSQL triggers (`fn_check_bank_tx_workspace`, `fn_detach_match_run_links`).
  - Đã port các truy vấn đặc thù SQLite trong `rule_pack.py`, `evidence_store.py` (`pg_tsvector`, `jsonb_array_elements`), `workslop_service.py`, `three_way_matcher.py`, `document_service.py`, `dashboard_service.py`, `vector_store.py`, và chuẩn hóa `TIMESTAMPTZ` tại `auth_service.py`.
- ✅ **Stage 2 — Supabase Storage REST & Direct Signed Upload** (đã hoàn tất trên `main`, kiểm toán Codex **`GO`** tại `97fd235`):
  - `src/services/storage.py`: tự bật Supabase Storage REST bằng stdlib `urllib.request` (không thêm SDK nặng) khi đặt `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY` (`SUPABASE_STORAGE_BUCKET`, mặc định `vnextract-docs`), lưu URI `supabase://<bucket>/<ws_id>/<sha256[:2]>/<sha256>.<ext>` (hoặc `<ws_id>/exports/<filename>` cho batch xuất) trên cột `file_path` hiện có, bỏ qua `mkdir` khi chạy cloud storage và giới hạn byte khi đọc (`max_bytes`).
  - Backend API & Services: `upload-config`, `upload-url` (hỗ trợ `dedup_hit`), `upload-complete` (tải lại kiểm tra SHA-256 + magic bytes/XXE/zip-bomb phía server và xóa rác an toàn nếu lỗi mà vẫn bảo toàn object đang được tham chiếu), cập nhật `DocumentOrchestrator`, `WorkslopService`, `ExportService`, trả `302` signed download (`Cache-Control: no-store`) cho `/file` & `/exports/<batch_id>/download`, render PDF từng trang `/preview?page=N` từ bytes (`X-Total-Pages`).
  - Frontend: `inference/web_app/static/js/direct_upload.js` tính SHA-256 trên trình duyệt qua Web Crypto và nối vào `base.html`, `explorer.html`, `explorer.js` (tự động fallback multipart khi chạy local).
- ✅ **Stage 3 — Stateless HF ZeroGPU AI Worker & Async Dispatch/Callback** (đã hoàn tất trên `main`, chờ Codex GO):
  - `src/jobs/remote_worker.py`: helper thuần stdlib `urllib.request` xử lý cấu hình (`AI_WORKER_URL`, `AI_WORKER_SECRET`, `APP_PUBLIC_URL`, `is_remote_worker_enabled()`), ký & xác thực HMAC-SHA256 kèm chống replay `±300s`, tải stream `download_signed_file()` giới hạn `max_bytes`, chạy `extract_document_stateless()` Zero-DB, làm sạch lỗi (`sanitize_worker_error()`) và gửi callback bất đồng bộ.
  - `src/jobs/queue.py` & `src/pipeline/orchestrator.py`: khi bật remote worker, Web App tắt luồng worker cục bộ, tạo signed download URL `600s` qua `StorageService`, đẩy job sang HF Worker (`dispatch_failed` nếu lỗi mạng mà không chạy OCR nặng trên Web App), đồng thời tách `extract_stateless_bytes()` (Zero-DB) và `apply_remote_extraction_result()` (áp dụng Rule Pack 2026, Semantic Verifier, Data Analyst & KB index tại Web App).
  - `deploy/hf_space_app.py`, `inference/web_app/blueprints/jobs.py`, `inference/web_app/app.py`: gắn 2 FastAPI routes `GET /api/v1/worker/health` và `POST /api/v1/worker/extract` trả `202 Accepted` ngay (giữ nguyên demo Gradio `/_zerogpu` và Flask `/` của `v2.0.1`), cùng webhook `POST /api/v1/jobs/<job_id>/callback` (kiểm tra chữ ký HMAC-SHA256, khớp tenant `workspace_id` + `document_id`, idempotent `200`).
  - Kiểm thử offline: `tests/test_v3_remote_worker.py` (`4 passed`, mock HTTP hoàn toàn, không kết nối HF Space live).
- ⏳ **Stage 4 — Vercel Lightweight Entrypoint & Cloud E2E (Đã lên kế hoạch, chưa triển khai)**: Thêm `api/index.py`, `vercel.json`, `requirements-vercel.txt`, cô lập helper cache SQLite phụ (`src/services/duplicate_detector.py`, `src/services/mst_lookup.py`), và nghiệm thu end-to-end.

---

## 3. Hướng dẫn Tự Kiểm thử Live Supabase & HF Worker (Chạy tay trên Stages 1–3)

### A. Kiểm tra Live Supabase PostgreSQL (Stage 1)
1. Tạo dự án trên Supabase (gói Free 500MB PostgreSQL), mở **SQL Editor**, dán toàn bộ [`migrations_pg/0001_v3_postgres_full.sql`](../migrations_pg/0001_v3_postgres_full.sql) rồi chạy (**Run**), hoặc cài `pip install "psycopg[binary]>=3.1"` trong virtualenv test và chạy:
   ```powershell
   $env:DATABASE_URL = "postgresql://postgres:<PASSWORD>@<HOST>:5432/postgres"
   $env:PYTHONPATH = "inference/web_app;."
   python -m src.database
   ```
2. Kiểm tra trong SQL Editor: `SELECT version, name FROM schema_migrations;` trả bản ghi `1 | 0001_v3_postgres_full.sql` và `SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';` trả `29` bảng.

### B. Kiểm tra Live Supabase Storage & Direct Signed Upload (Stage 2)
1. Trong Supabase Dashboard → **Storage**, tạo Private Bucket tên `vnextract-docs` (Public = OFF).
2. Nếu kiểm thử upload thẳng từ trình duyệt khác domain (`localhost` hoặc Vercel sau này), cấu hình **CORS** trên Supabase Storage cho phép `PUT`, `GET` từ origin ứng dụng Web của bạn.
3. Đặt biến môi trường cục bộ (tuyệt đối không commit vào Git):
   ```powershell
   $env:SUPABASE_URL = "https://<PROJECT_REF>.supabase.co"
   $env:SUPABASE_SERVICE_ROLE_KEY = "<YOUR_SERVICE_ROLE_KEY>"
   $env:SUPABASE_STORAGE_BUCKET = "vnextract-docs"
   python inference/web_app/app.py
   ```
4. Đăng nhập trên trình duyệt (`http://localhost:5000`), kiểm tra:
   - `GET /api/v1/workspaces/<ws_id>/documents/upload-config` trả `"mode": "direct_signed"`.
   - Kéo thả 1 ảnh PNG hoặc PDF trên Explorer → trình duyệt tự `upload-url` → `PUT` lên Supabase → `upload-complete` → mở Preview Drawer hoặc `/file` (redirect `302` kèm `Cache-Control: no-store`).

### C. Kiểm tra Live HF Stateless AI Worker (Stage 3)
1. Trên **Hugging Face Space** (`deploy/hf_space_app.py`), chỉ đặt Secret `AI_WORKER_SECRET` (chuỗi ngẫu nhiên >= 32 ký tự). **Không** đặt `DATABASE_URL` hoặc `SUPABASE_SERVICE_ROLE_KEY` trên HF Space Worker (Zero-DB).
2. Gọi `GET https://<HF_SPACE_HOST>/api/v1/worker/health` và kiểm tra phản hồi HTTP `200` xác nhận Worker đã bật chế độ Stateless với secret hợp lệ.
3. Trên **Web App** (đã nối Supabase PostgreSQL & Storage ở mục A–B), đặt thêm biến môi trường trỏ tới Space và URL callback công khai:
   ```powershell
   $env:AI_WORKER_URL = "https://<HF_SPACE_HOST>"
   $env:AI_WORKER_SECRET = "<SAME_HMAC_SECRET>"
   $env:APP_PUBLIC_URL = "https://<YOUR_PUBLIC_WEB_APP_URL>"  # hoặc tunnel HTTPS công khai nếu chạy Web App từ localhost
   python inference/web_app/app.py
   ```
4. Upload 1 chứng từ (PNG/PDF/XML) trên Explorer: Web App tạo job, tạo Signed Download URL (`600s`) và gọi `POST /api/v1/worker/extract` (Space trả `202 Accepted`), Space stream tải file và gọi `POST <APP_PUBLIC_URL>/api/v1/jobs/<job_id>/callback` kèm chữ ký HMAC-SHA256; kiểm tra trạng thái job chuyển `done`, kết quả trích xuất + Rule Pack 2026 lưu trên Supabase PostgreSQL.