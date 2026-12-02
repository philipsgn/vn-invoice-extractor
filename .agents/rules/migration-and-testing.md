# RULE: Dual-Backend Migration & Automated Testing

> **RULE ID**: `RULE_OPS_MIGRATION_TESTING`  
> **Áp dụng**: Bất kỳ thay đổi nào liên quan đến Schema DB (`migrations/` SQLite WAL và `migrations_pg/` PostgreSQL/Supabase) và logic nghiệp vụ lõi trong `src/`.

---

## 1. NGUYÊN TẮC QUẢN LÝ DUAL-MIGRATION

1. **Đồng bộ song song SQLite + PostgreSQL**:
   - Mọi nâng cấp schema mới bắt buộc phải có hai tệp đánh số tương ứng:
     - SQLite WAL: `migrations/NNNN_ten_migration.sql` (hiện hành đến `0012_three_way_integrity.sql`, tổng 29 bảng tính cả `schema_migrations`).
     - PostgreSQL/Supabase: `migrations_pg/NNNN_ten_migration.sql` (hiện hành `0001_v3_postgres_full.sql` phủ đủ 28 bảng domain + `schema_migrations` tạo bởi `run_migrations()`).
   - Bảng `schema_migrations` được `src/database.py::run_migrations()` tự động tạo và ghi nhận.
2. **Khả năng lặp lại (Idempotency) & Quy tắc SQL di động**:
   - Luôn dùng `CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`.
   - Tuyệt đối không dùng cú pháp đặc thù chỉ chạy trên một engine ở tầng `src/` mà không có nhánh tách biệt: cấm `BEGIN IMMEDIATE` thô (dùng `begin_write_lock(cur, lock_key)`), cấm `sqlite_master` thô (dùng `table_exists(cur, name)`), cấm `INSERT OR ...` (dùng `ON CONFLICT ... DO ...`), cấm `json_each` / `json_extract` / `strftime` thô trên DB dùng chung (tách nhánh `if is_postgres():`).
   - Mọi cột `TIMESTAMPTZ` từ Postgres (`datetime` có `tzinfo`) phải được chuẩn hóa múi giờ an toàn trước khi so sánh trong Python.
3. **SQLite WAL & PostgreSQL Transaction Safety**:
   - Duy trì `PRAGMA journal_mode=WAL;` cho SQLite và `pg_advisory_xact_lock(hashtext(?))` cho khóa ghi ngắn trên PostgreSQL.

---

## 2. NGUYÊN TẮC KIỂM THỬ (TESTING GATES)

Trước khi nghiệm thu bất kỳ task nào, bắt buộc vượt qua 4 cổng kiểm tra trên Python `3.10.11` (2 luồng CPU):

1. **Cổng kiểm tra tính toàn vẹn ứng dụng (App Integrity)**:
   ```bash
   python -c "import sys; sys.path.extend(['inference/web_app', '.']); import app; print('App integrity verified!')"
   ```
2. **Cổng kiểm thử tự động toàn diện (Pytest, gồm `tests/test_v3_postgres_compat.py`)**:
   ```bash
   pytest tests/ -v
   ```
   - 100% test cases phải đạt màu xanh (PASSED, không bỏ qua hay làm lỏng assertion).
3. **Cổng kiểm thử DOM E2E (Node)**:
   ```bash
   node --test tests/e2e_mvp2b/js_e2e_nav.test.mjs
   ```
4. **Cổng vệ sinh diff (`git diff --check`)**:
   - Không có trailing whitespace hoặc dòng trống thừa cuối tệp.
