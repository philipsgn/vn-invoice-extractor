# Hướng dẫn Lộ trình VNExtract v3 Cloud Split ($0/tháng — ADR-039)

> **Trạng thái trên nhánh `main` (`v3.0` Cloud Split)**: `implemented` & `offline/mock verified` cho cả **Stages 1–4** — Dual-Backend DB (**Stage 1**), Supabase Storage REST & Direct Signed Upload (**Stage 2**), Stateless HF ZeroGPU AI Worker (**Stage 3**), và Vercel Lightweight Serverless Entrypoint + Auxiliary Cache Isolation (**Stage 4**, `deployed` lên cloud; **`live accepted` chờ hoàn tất checklist nghiệm thu Mục 3–4 bên dưới**). HF ZeroGPU Space là bản stateless demo tách biệt, không đồng nhất với `live accepted` của Cloud Split. Mốc phát hành ổn định Local-First SQLite WAL / VPS Linux vẫn là **`v2.0.1` (`4480779`)**.

> [!IMPORTANT]
> **Ranh giới kiểm chứng**: Toàn bộ Stages 1–4 đã đạt **243 pytest + 23 Node JS tests** bằng kiểm thử offline/mock trên `%TEMP%` DB (không chạm `data/app.db` thật và chưa gọi Supabase/HF/Vercel live từ CI). Người vận hành dùng Mục 3 và Mục 4 dưới đây để kiểm chứng triển khai live 3 tầng miễn phí.

---

## 1. Tổng quan Kiến trúc 3 Tầng Miễn phí ($0/tháng)

| Tầng | Nền tảng mục tiêu (Free Tier) | Trách nhiệm | Trạng thái |
| :--- | :--- | :--- | :---: |
| **Control Plane & Web UI** | **Vercel Python Serverless** | Entrypoint `api/index.py` + `vercel.json` + `requirements-vercel.txt` (không chứa PyTorch/Paddle/Transformers/NumPy), route OCR cục bộ trả `503 LOCAL_AI_UNAVAILABLE` | ✅ **Stage 4 (Xong)** |
| **Database Bền vững** | **Supabase Free PostgreSQL (500MB)** | Toàn bộ **29 bảng** nghiệp vụ, Full-Text Search `search_tsv` GIN, Trigger 3-Way Match | ✅ **Stage 1 (Xong)** |
| **File Storage (`>4.5MB` safe)** | **Supabase Free Storage (1GB)** | Trình duyệt upload trực tiếp qua **Direct Signed Upload URL** để né giới hạn 4.5MB của Vercel, tải xuống qua `302` signed URL (`Cache-Control: no-store`) | ✅ **Stage 2 (Xong)** |
| **Stateless AI Worker** | **Hugging Face Space ZeroGPU** | Chạy Zero-DB (`GET /api/v1/worker/health`, `POST /api/v1/worker/extract` trả `202 Accepted`), stream tải file qua Signed URL `600s` và callback HMAC-SHA256 về Web App | ✅ **Stage 3 (Xong)** |

---

## 2. Tổng kết 4 Chặng trên `main`

- ✅ **Stage 1 — Dual-Backend DB Adapter & 29-Table PostgreSQL Schema** (`2425d18`): `src/database.py`, `migrations_pg/0001_v3_postgres_full.sql`, truy vấn SQL/GIN/trigger di động, `tests/test_v3_postgres_compat.py` (9 passed).
- ✅ **Stage 2 — Supabase Storage REST & Direct Signed Upload** (`97fd235`, Codex **`GO`**): `src/services/storage.py`, Direct Signed Upload API (`upload-config`, `upload-url`, `upload-complete`), `/file` `302`, `/preview?page=N`, `static/js/direct_upload.js`, `tests/test_v3_supabase_storage.py` (6 passed) & `js_direct_upload.test.mjs` (4 passed).
- ✅ **Stage 3 — Stateless HF ZeroGPU AI Worker & Async Dispatch/Callback** (`41ca410`, Codex **`GO`**): `src/jobs/remote_worker.py` (HMAC-SHA256 `±300s`, streaming download `max_bytes`, `sanitize_worker_error`), `extract_stateless_bytes` + `apply_remote_extraction_result`, `PersistentJobQueue` (`600s` signed URL + `dispatch_failed` isolation), `POST /api/v1/jobs/<id>/callback`, FastAPI worker routes trên `deploy/hf_space_app.py`, `tests/test_v3_remote_worker.py` (4 passed).
- ✅ **Stage 4 — Vercel Lightweight Serverless Entrypoint & Auxiliary Cache Isolation** (`HEAD`, chờ Codex **`GO`**):
  - Đóng gói nhẹ: `api/index.py` (`VNEXTRACT_SERVERLESS=1`), `vercel.json` (`rewrites` → `/api/index`, `excludeFiles`), `.vercelignore`, và `requirements-vercel.txt` (không chứa PyTorch/Paddle/Transformers/OpenCV/NumPy/PyQt5; giữ nguyên `requirements.txt` & `requirements-prod.txt` cho Local/VPS/HF).
  - Cô lập cache SQLite phụ (`DuplicateDetector` & `MSTLookupService`): chuyển sang `tempfile.gettempdir()` khi `VERCEL=1` / `VNEXTRACT_SERVERLESS=1` / `DATABASE_URL` và tự fallback sang bộ nhớ RAM khi filesystem read-only (vẫn giữ nguyên `29` bảng Schema & đường dẫn `data/` cục bộ).
  - Khởi động nhẹ & an toàn: guard `inference/__init__.py` + `inference/web_app/app.py` (`LOCAL_AI_AVAILABLE`, trả JSON `503 LOCAL_AI_UNAVAILABLE` tại 5 route OCR cục bộ cũ, chuyển `Config.init_dirs()` & `PREVIEW_FOLDER` sang `/tmp`), bổ sung pure-Python fallback khi thiếu `numpy` trong `src/rag/embedder.py` + `vector_store.py`, mở rộng `scripts/healthcheck.py` hỗ trợ `cloud_split` / PostgreSQL, và thêm `tests/test_v3_vercel_serverless.py` (4 passed).

---

## 3. Hướng dẫn Thiết lập & Kiểm thử Từng Thành phần

### A. Supabase PostgreSQL (Stage 1)
1. Tạo dự án trên Supabase (Free 500MB PostgreSQL), mở **SQL Editor**, dán toàn bộ [`migrations_pg/0001_v3_postgres_full.sql`](../migrations_pg/0001_v3_postgres_full.sql) và nhấn **Run** (hoặc chạy `python -m src.database` với `DATABASE_URL` ở local).
2. Xác nhận `SELECT version, name FROM schema_migrations;` có `1 | 0001_v3_postgres_full.sql` và `SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';` trả `29`.

### B. Supabase Storage & Direct Signed Upload (Stage 2)
1. Tạo Private Bucket tên `vnextract-docs` (Public = OFF).
2. Cấu hình **CORS** cho bucket `vnextract-docs` cho phép `PUT`, `GET`, `HEAD` từ domain Vercel (`https://<YOUR_VERCEL_DOMAIN>`) và/hoặc `http://localhost:5000`.
3. Kiểm tra API local/staging với `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_STORAGE_BUCKET=vnextract-docs`: `upload-config` trả `"mode": "direct_signed"`.

### C. Hugging Face Space ZeroGPU — Stateless Worker (Stage 3)
1. Trong Space **Settings → Variables and secrets**, chỉ đặt `AI_WORKER_SECRET` (khóa HMAC ngẫu nhiên `>= 32` ký tự), `VNEXTRACT_ENV=production`, `VNEXTRACT_AUTO_SEED=0`, `VNEXTRACT_REQUIRE_PERSISTENT_STORAGE=0`. **Tuyệt đối không** đặt `DATABASE_URL` hay `SUPABASE_SERVICE_ROLE_KEY` lên Space Worker (Zero-DB).
2. Kiểm tra `GET https://<HF_SPACE_HOST>/api/v1/worker/health` trả HTTP `200`.

### D. Vercel Python Serverless — Control Plane & Web UI (Stage 4)
1. Import GitHub repository (`main`) vào **Vercel**:
   - **Important (Install Command)**: Do thư mục gốc vẫn giữ `requirements.txt` (nặng, chứa PyTorch/Paddle cho Local/HF), trong **Vercel Project Settings → Build & Deployment → Install Command**, bật Override và đặt:
     ```bash
     pip install -r requirements-vercel.txt
     ```
     *(Ngoài ra có thể đặt `PIP_NO_CACHE_DIR=1` trong Env để bảo toàn dung lượng build `< 250 MB` unzipped).*
2. Cấu hình **Environment Variables** trên Vercel (Production & Preview):
   - `VNEXTRACT_ENV` = `production`
   - `VNEXTRACT_SERVERLESS` = `1`
   - `VNEXTRACT_AUTO_SEED` = `0`
   - `VNEXTRACT_REQUIRE_PERSISTENT_STORAGE` = `0`
   - `FLASK_SECRET_KEY` = `<random-hex-64-chars>`
   - `DATABASE_URL` = `postgresql://postgres.<PROJECT_REF>:<PASSWORD>@<POOLER_HOST>:6543/postgres?sslmode=require` *(ưu tiên Supabase Transaction/Session Pooler IPv4 cho Serverless)*
   - `SUPABASE_URL` = `https://<PROJECT_REF>.supabase.co`
   - `SUPABASE_SERVICE_ROLE_KEY` = `<YOUR_SERVICE_ROLE_KEY>`
   - `SUPABASE_STORAGE_BUCKET` = `vnextract-docs`
   - `AI_WORKER_URL` = `https://<HF_SPACE_HOST>`
   - `AI_WORKER_SECRET` = `<SAME_SECRET_AS_HF_SPACE>`
   - `APP_PUBLIC_URL` = `https://<YOUR_VERCEL_DOMAIN>`

---

## 4. Checklist Nghiệm thu Live 3 Tầng (Smoke & Cloud E2E)

Sau khi deploy xong 3 dịch vụ ở Mục 3, tự kiểm chứng lần lượt các cổng sau trước khi dùng dữ liệu thật:

- [ ] **Check 1 — Boot & Healthcheck (`GET https://<VERCEL>/api/v1/health`)**: Trả HTTP `200`; `components.cloud_split` báo `serverless: true`, `db_backend: "postgresql"`, `storage_backend: "supabase"`, `remote_worker_enabled: true`; `components.database.tables` = `29`.
- [ ] **Check 2 — Guard OCR cục bộ (`POST https://<VERCEL>/api/v1/extract`)**: Đã đăng nhập phiên hợp lệ nhưng gọi route đồng bộ cũ → trả `503` kèm `"error_code": "LOCAL_AI_UNAVAILABLE"` (không crash `HTTP 500`).
- [ ] **Check 3 — Direct Signed Upload (`> 4.5 MB` safe)**: Mở Explorer → kéo thả 1 PDF hoặc ảnh `> 4.5 MB` → trình duyệt gọi `upload-url` → `PUT` trực tiếp lên Supabase Storage → `upload-complete` tạo bản ghi document.
- [ ] **Check 4 — Async Worker Dispatch & HMAC Callback**: Web App tạo Signed Download URL (`600s`) và gọi `POST https://<HF_SPACE>/api/v1/worker/extract` (`202 Accepted`) → HF Worker tải stream từ Supabase, chạy OCR/LayoutLMv3 và gọi `POST https://<VERCEL>/api/v1/jobs/<job_id>/callback` kèm chữ ký HMAC → job chuyển `done`, mở Inspector thấy trường trích xuất + verdict Rule Pack 2026 trên Postgres.
- [ ] **Check 5 — Signed Download & Export**: Mở Preview Drawer / `/file` và xuất MISA / bảng kê mua vào nội bộ → trình duyệt redirect `302` (`Cache-Control: no-store`) tải trực tiếp từ Supabase Storage mà không đi qua giới hạn payload của Vercel.
- [ ] **Check 6 — Thu hồi quyền / Cô lập Tenant**: Tài khoản `viewer` bị chặn upload/duyệt (`403`), thành viên workspace B không truy cập được document/signed URL của workspace A (`403`/`404`).