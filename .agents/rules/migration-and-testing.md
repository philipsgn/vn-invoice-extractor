# RULE: Database Migration & Automated Testing

> **RULE ID**: `RULE_OPS_MIGRATION_TESTING`  
> **Áp dụng**: Bất kỳ thay đổi nào liên quan đến Schema SQLite và logic nghiệp vụ lõi.

---

## 1. NGUYÊN TẮC QUẢN LÝ MIGRATION

1. **Đánh số thứ tự tăng dần**:
   - Mọi tệp nâng cấp Schema đặt trong thư mục `migrations/` với định dạng `NNN_ten_migration.sql` (ví dụ: `007_add_new_column.sql`).
   - Ghi nhận phiên bản áp dụng vào bảng `schema_migrations`.
2. **Khả năng lặp lại (Idempotency)**:
   - Sử dụng `CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`.
   - Kiểm tra tồn tại cột trước khi `ALTER TABLE`.
3. **SQLite WAL Compatibility**:
   - Không thực hiện các thao tác khóa độc quyền kéo dài; duy trì chế độ `PRAGMA journal_mode=WAL;`.

---

## 2. NGUYÊN TẮC KIỂM THỬ (TESTING GATES)

Trước khi nghiệm thu bất kỳ task nào, bắt buộc vượt qua 2 cổng kiểm tra:

1. **Cổng kiểm tra tính toàn vẹn ứng dụng (App Integrity)**:
   ```bash
   python -c "import sys; sys.path.extend(['inference/web_app', '.']); import app; print('App integrity verified!')"
   ```
2. **Cổng kiểm thử tự động toàn diện (Pytest)**:
   ```bash
   pytest tests/ -v
   ```
   - 100% test cases phải đạt màu xanh (PASSED).
   - Không được phép chấp nhận cảnh báo ngoại lệ chưa được xử lý (Unhandled Exceptions).
