# WORKFLOW: Danh mục Kiểm tra Phát hành (Release Checklist)

> Danh sách kiểm tra nghiệm thu bắt buộc trước khi đóng gói hoặc phát hành phiên bản mới của VN-Invoice-Extractor.

---

## 1. KIỂM TRA BẢO MẬT & DỮ LIỆU
- [ ] Tenant Isolation: Đã kiểm tra 100% truy vấn có mệnh đề `workspace_id = ?`.
- [ ] Zero Trust Data: 100% trường số tài chính đi qua `_safe_cast_to_numeric` và `| safe_currency`.
- [ ] Không có endpoint nào phát sinh lỗi unhandled HTTP 500 khi gặp lỗi đầu vào bất thường.
- [ ] Endpoint kiểm tra polling job không trả về 404 khi job còn tồn tại hoặc đang chạy.

## 2. KIỂM TRA PHẦN CỨNG & HIỆU NĂNG
- [ ] Thread Clamping: Đã ghim `torch.set_num_threads(2)` và biến môi trường 2 luồng.
- [ ] Single Worker Lock: Đã kích hoạt `inference_lock` bảo vệ RAM.
- [ ] Đo Peak RAM: Dưới ngưỡng cho phép (2048 MB).

## 3. KIỂM THỬ TỰ ĐỘNG & TOÀN VẸN
- [ ] App integrity: `python -c "import sys; sys.path.extend(['inference/web_app', '.']); import app; print('App integrity verified!')"` $\rightarrow$ Exit code 0.
- [ ] Pytest suite: `pytest tests/ -v` $\rightarrow$ 100% tests PASSED.
- [ ] Backup & Restore: `python scripts/backup.py --test-restore` $\rightarrow$ SQLite integrity OK.
- [ ] Healthcheck: `python scripts/healthcheck.py` $\rightarrow$ Tất cả 5 subsystems trạng thái HEALTHY.

## 4. TÀI LIỆU & ĐỒNG BỘ
- [ ] Cập nhật `PLAN.md` và `docs/INDEX.md`.
- [ ] Ghi nhận các quyết định mới vào `docs/workspace/DECISIONS.md`.
