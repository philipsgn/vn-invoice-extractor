# WORKFLOW: Danh mục Kiểm tra Phát hành (Release Checklist)

> Danh sách kiểm tra nghiệm thu bắt buộc trước khi đóng gói hoặc phát hành phiên bản mới của **VNExtract**.

---

## 1. KIỂM TRA BẢO MẬT & DỮ LIỆU
- [ ] Tenant Isolation: Đã kiểm tra 100% truy vấn nghiệp vụ lọc theo `workspace_id = ?`.
- [ ] Zero Trust Data: 100% trường số tài chính đi qua `_safe_cast_to_numeric` và `| safe_currency`.
- [ ] Dual-Backend SQL: Không còn `BEGIN IMMEDIATE`, `INSERT OR`, `sqlite_master`, `json_each`/`json_extract`, `strftime` thô rò rỉ trong truy vấn DB dùng chung ở `src/`.
- [ ] Không có endpoint nào phát sinh lỗi unhandled HTTP 500 khi gặp lỗi đầu vào bất thường.
- [ ] Endpoint kiểm tra polling job không trả về 404 khi job còn tồn tại hoặc đang chạy.

## 2. KIỂM TRA PHẦN CỨNG & HIỆU NĂNG
- [ ] Thread Clamping: Đã ghim `torch.set_num_threads(2)` và biến môi trường 2 luồng.
- [ ] Single Worker Lock: Đã kích hoạt `inference_lock` bảo vệ RAM.
- [ ] Đo Peak RAM: Dưới ngưỡng cho phép (2048 MB).

## 3. KIỂM THỬ TỰ ĐỘNG & TOÀN VẸN
- [ ] App integrity: `python -c "import sys; sys.path.extend(['inference/web_app', '.']); import app; print('App integrity verified!')"` $\rightarrow$ Exit code 0.
- [ ] Postgres Compat Tests: `pytest tests/test_v3_postgres_compat.py -v` $\rightarrow$ 100% PASSED.
- [ ] Full Pytest suite: `pytest tests/ -v` $\rightarrow$ 100% tests PASSED (229+ tests).
- [ ] Node DOM E2E: `node --test tests/e2e_mvp2b/js_e2e_nav.test.mjs` $\rightarrow$ 19/19 PASSED.
- [ ] Docker Compose / Git hygiene: `docker compose -f docker-compose.prod.yml config --quiet` và `git diff --check` $\rightarrow$ Exit code 0.
- [ ] Backup & Restore (chế độ SQLite DB tạm, không đụng DB prod): `python scripts/backup.py --test-restore` $\rightarrow$ SQLite integrity OK (29 bảng).
- [ ] Healthcheck (trên DB tạm): `python scripts/healthcheck.py` $\rightarrow$ HEALTHY.

## 4. TÀI LIỆU & ĐỒNG BỘ
- [ ] Đồng bộ phiên bản, trạng thái & bảng dữ liệu: `AGENTS.md`, `TECH_ARCHITECTURE.md`, `README.md`, `PRD.md`, `PHASES.md`, `PLAN.md`, `docs/INDEX.md`, `docs/workspace/DATA_MODEL.md`, `docs/workspace/MASTER_PLAN_2026_2027.md`, `deploy/`.
- [ ] Ghi nhận mọi quyết định kiến trúc mới vào `docs/workspace/DECISIONS.md`.
