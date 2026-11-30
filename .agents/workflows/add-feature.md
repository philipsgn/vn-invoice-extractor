# WORKFLOW: Thêm Tính năng Mới (Add Feature)

> Quy trình chuẩn 5 bước bổ sung tính năng mới vào VN-Invoice-Extractor mà không làm phá vỡ kiến trúc và quy tắc bảo mật.

---

## BƯỚC 1: XÁC ĐỊNH PHẠM VI & ROLE SỞ HỮU
1. Xác định Agent sở hữu tính năng theo bảng phân vai trong `AGENTS.md` (ví dụ: `WorkspaceAgent`, `ExportAgent`...).
2. Liệt kê danh sách các tệp sẽ chỉnh sửa (Blueprint, Service, Template, Tests).

## BƯỚC 2: THIẾT KẾ DATA & TENANT ISOLATION
1. Nếu cần thêm bảng hoặc cột, tạo tệp migration theo workflow `add-migration.md`.
2. Đảm bảo mọi truy vấn SQL đều có ràng buộc `workspace_id = ?`.

## BƯỚC 3: HIỆN THỰC HÓA MÃ NGUỒN
1. Tầng Service: Xử lý logic, chuẩn hóa số liệu qua `_safe_cast_to_numeric`.
2. Tầng Blueprint: Xác thực RBAC quyền hạn người dùng, bọc xử lý ngoại lệ JSON/HTML thân thiện.
3. Tầng Template: Áp dụng CSS Bento Glass, định dạng tiền tệ qua `| safe_currency`.

## BƯỚC 4: VIẾT TEST BỔ SUNG
1. Thêm test case vào `tests/test_unit.py` hoặc `tests/test_integration.py`.
2. Đảm bảo kiểm tra cả luồng thành công và luồng xử lý lỗi (ví dụ 409 conflict, 403 forbidden).

## BƯỚC 5: KIỂM TRA TOÀN VẸN & NGHIỆM THU
1. Chạy `python -c "import sys; sys.path.extend(['inference/web_app', '.']); import app; print('App integrity verified!')"`.
2. Chạy `pytest tests/ -v`.
3. Cập nhật `PLAN.md` và ghi chú quyết định vào `docs/workspace/DECISIONS.md` nếu có thay đổi kiến trúc.
