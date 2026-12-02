# WORKFLOW: Thêm Dual-Backend Migration (Add Migration)

> Quy trình chuẩn nâng cấp Schema an toàn song song cho cả **SQLite WAL** (`migrations/`) và **PostgreSQL / Supabase** (`migrations_pg/`).

---

## BƯỚC 1: XÁC ĐỊNH SỐ PHIÊN BẢN TIẾP THEO
1. Kiểm tra các tệp hiện có:
   - SQLite (`migrations/`): hiện hành `0001_core_explorer.sql` đến `0012_three_way_integrity.sql` (29 bảng tính cả `schema_migrations`). Phiên bản tiếp theo là `0013_<ten_chuc_nang>.sql`.
   - PostgreSQL (`migrations_pg/`): hiện hành `0001_v3_postgres_full.sql` (gộp đủ 28 bảng domain + `schema_migrations` tạo bởi `run_migrations()`). Phiên bản tiếp theo là `0002_<ten_chuc_nang>.sql`.

## BƯỚC 2: SOẠN THẢO SQL DI ĐỘNG & IDEMPOTENT
1. Áp dụng cú pháp idempotent trên cả hai tệp:
   - `CREATE TABLE IF NOT EXISTS ...`
   - `CREATE INDEX IF NOT EXISTS ...`
2. Quy chuẩn ánh xạ bắt buộc cho tệp `migrations_pg/*.sql`:
   - Kiểu dữ liệu: `TIMESTAMPTZ` thay `DATETIME`, `DOUBLE PRECISION` thay `REAL`, `BYTEA` thay `BLOB`, `BIGINT`/`INTEGER` phù hợp.
   - Ràng buộc đa tenant: giữ `workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE` và khóa ngoại ghép `UNIQUE (workspace_id, id)` + `FOREIGN KEY (workspace_id, ...) ON DELETE CASCADE`.
   - Không dùng `AUTOINCREMENT`, `INSERT OR`, `sqlite_master`, `PRAGMA` trong `migrations_pg/`.

## BƯỚC 3: ÁP DỤNG QUA `run_migrations()` & CẬP NHẬT TÀI LIỆU
1. Không chèn tay vào `schema_migrations`: `src/database.py::run_migrations()` tự phát hiện `is_postgres()`, chạy `migrations_pg/*.sql` (hoặc `migrations/*.sql`) và tự ghi nhận `INSERT INTO schema_migrations (version, name) VALUES (?, ?)`.
2. Cập nhật `docs/workspace/DATA_MODEL.md` và `tests/test_v3_postgres_compat.py` (danh sách bảng/contract).

## BƯỚC 4: KIỂM TRA TƯƠNG THÍCH & SAO LƯU
1. Chạy thử nghiệm tương thích Postgres và sao lưu SQLite trên DB tạm:
   ```bash
   pytest tests/test_v3_postgres_compat.py -v
   python scripts/backup.py --test-restore
   ```
2. Đảm bảo toàn bộ `pytest tests/ -v`, `node --test tests/e2e_mvp2b/js_e2e_nav.test.mjs`, và `git diff --check` đều xanh.
