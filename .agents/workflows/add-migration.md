# WORKFLOW: Thêm Migration Cơ sở Dữ liệu (Add Migration)

> Quy trình chuẩn nâng cấp Schema SQLite an toàn trong môi trường SQLite WAL.

---

## BƯỚC 1: XÁC ĐỊNH SỐ PHIÊN BẢN TIẾP THEO
1. Kiểm tra các tệp hiện có trong `migrations/`:
   - Hiện hành: `001_initial_schema.sql` đến `006_performance_indexes.sql`.
   - Phiên bản tiếp theo sẽ là `007_<ten_chuc_nang>.sql`.

## BƯỚC 2: SOẠN THẢO SQL VỚI NGUYÊN TẮC IDEMPOTENT
1. Sử dụng cú pháp không gây lỗi khi chạy lặp lại:
   - `CREATE TABLE IF NOT EXISTS ...`
   - `CREATE INDEX IF NOT EXISTS ...`
2. Mọi bảng dữ liệu nghiệp vụ phải có cột `workspace_id TEXT NOT NULL`.

## BƯỚC 3: ÁP DỤNG & CẬP NHẬT SCHEMA_MIGRATIONS
1. Chạy migration qua script hoặc khi app khởi động:
   ```sql
   INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES ('007', CURRENT_TIMESTAMP);
   ```

## BƯỚC 4: KIỂM TRA PHỤC HỒI & SAO LƯU
1. Chạy thử nghiệm sao lưu và khôi phục:
   ```bash
   python scripts/backup.py --test-restore
   ```
2. Đảm bảo toàn bộ 17 tests của `pytest tests/ -v` vẫn tiếp tục xanh.
