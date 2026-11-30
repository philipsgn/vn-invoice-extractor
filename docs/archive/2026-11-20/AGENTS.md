# AGENTS.md — VN-Invoice-Extractor Agent Guidelines & Context Lock

> **VAI TRÒ**: Bạn là AI Agent làm việc trên dự án **VN-Invoice-Extractor** — Nền tảng trích xuất dữ liệu hóa đơn tài chính và kiểm toán tuân thủ thuế Việt Nam (On-premise, Local-first).

---

## 1. CONTEXT LOCK (BẮT BUỘC)

1. **Đọc trước khi làm việc**:
   - `AGENTS.md` (Tài liệu này)
   - `PRD.md` (Product Requirements Document)
   - `TECH_ARCHITECTURE.md` (Technical Architecture)
   - `PHASES.md` (8 Phase Lộ trình Kỹ thuật)
   - `PLAN.md` (Kế hoạch Triển khai Tổng thể)
   - `DESIGN_SYSTEM.md` (Hệ thống Thiết kế Apple / macOS)
   - *Ghi chú*: `README.md` và `docs/implementation_plan.md` chỉ mang tính chất tham khảo.

2. **Quy tắc Bất biến về Tài liệu**:
   - **TUYỆT ĐỐI KHÔNG** sửa, xóa, đổi tên 8 file tài liệu trên.
   - Nếu phát hiện mâu thuẫn hoặc cần bổ sung các quyết định mới, tạo file **MỚI** trong thư mục `docs/workspace/` (ví dụ: `docs/workspace/DECISIONS.md`) và ghi lại chi tiết, tuyệt đối không chỉnh sửa đè vào file gốc.

3. **Phạm vi Refactor**:
   - Không tự ý refactor các module nằm ngoài phạm vi yêu cầu của task.
   - Mọi thay đổi mã nguồn phải nằm trong danh sách file được xác định rõ ràng của từng nhiệm vụ.

---

## 2. QUYẾT ĐỊNH CHỐT KHI TÀI LIỆU MÂU THUẪN

- **Local-first, 100% offline**:
  - Hệ thống vận hành độc lập hoàn toàn trên CPU cục bộ.
  - Các kết nối Cloud/Gemini chỉ là Feature Flag bổ trợ, **mặc định TẮT**, chỉ bật theo từng workspace khi có sự đồng ý (consent) tường minh của người dùng.
- **Lưu trữ & Dữ liệu**:
  - Sử dụng **SQLite (chế độ WAL - Write-Ahead Logging)** kết hợp hệ thống tệp cục bộ (`filesystem`).
  - **TUYỆT ĐỐI KHÔNG** đưa vào các dependency cồng kềnh như: PostgreSQL, Redis, Celery, Elasticsearch, hoặc Docker trong phạm vi vận hành này.
- **Trừu tượng hóa Trích xuất (BaseExtractor)**:
  - Luôn duy trì giao diện `BaseExtractor` làm lớp trừu tượng chuẩn cho pipeline.
  - Không tạo sự phụ thuộc cứng vào kiến trúc 3-model (Header, Table, Footer) hay All-in-One model, cho phép hoán đổi engine linh hoạt.

---

## 3. RÀNG BUỘC PHẦN CỨNG (HARDWARE CONSTRAINTS)

- **Cấu hình máy đích**: Intel Core i3 (2 Cores, 4 Threads), 8GB RAM (dung lượng RAM khả dụng thường chỉ ~1GB).
- **Quy tắc huấn luyện**: **TUYỆT ĐỐI KHÔNG** train hoặc fine-tune mô hình cục bộ trên máy này. Mọi tác vụ huấn luyện nặng (LayoutLMv3, Qwen 2.5 LoRA) phải được đóng gói qua Notebook để chạy trên Kaggle/Colab GPU.
- **Kiểm soát luồng CPU (Thread Clamping)**:
  - Luôn duy trì nghiêm ngặt trong mã nguồn Python:
    ```python
    torch.set_num_threads(2)
    torch.set_num_interop_threads(2)
    ```
  - Và các biến môi trường:
    `OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=2`, `NUMEXPR_NUM_THREADS=2`.
- **Worker suy luận**: Duy trì duy nhất **1 worker** suy luận tại một thời điểm để bảo toàn bộ nhớ RAM.

---

## 4. NGUYÊN TẮC DỮ LIỆU ZERO TRUST (ZERO TRUST DATA)

- **Chuẩn hóa số liệu tài chính**:
  - Mọi giá trị số tài chính, tiền tệ, thuế suất bắt buộc phải đi qua hàm `_safe_cast_to_numeric` ở tầng Backend.
  - Ở tầng giao diện (Jinja/Templates), bắt buộc dùng filter `| safe_currency` hoặc hàm định dạng có bọc try/catch.
  - **Tuyệt đối không** sử dụng `sum()`, format chuỗi hoặc ép kiểu `float()` / `int()` trực tiếp trên dữ liệu thô chưa qua làm sạch.
- **Xử lý ngoại lệ**:
  - Không để phát sinh lỗi `HTTP 500` không được bắt (unhandled exceptions). Mọi lỗi đều phải có mã lỗi và thông báo thân thiện dạng JSON.
  - Các endpoint kiểm tra trạng thái / polling job: Nếu job còn tồn tại hoặc đang chạy, **không được phép trả về 404**.

---

## 5. TIÊU CHUẨN GIAO DIỆN (UI / DESIGN SYSTEM)

Tuân thủ nghiêm ngặt tài liệu `DESIGN_SYSTEM.md`:
- **Design Tokens**: Sử dụng biến CSS chuẩn Apple (`--apple-bg`, `--apple-stage`, `--apple-card`, `--apple-sidebar`, `--apple-glass`, `--apple-blue`, `--apple-green`, `--apple-amber`).
- **Hình học Bo góc (Squircle)**:
  - Container chính / Bento Cards: `20px` – `24px`.
  - Inner cards / Preview containers: `14px`.
  - Dropdown / Form controls: `10px`.
  - Buttons / Status tags: `9999px` (Pill shape).
- **Hiệu ứng & Chuyển động**:
  - Kính lỏng (Liquid Glass): `backdrop-filter: blur(24px) saturate(180%)`.
  - Vật lý chuyển động lò xo chuẩn Apple: `cubic-bezier(0.22, 1, 0.36, 1)`.
- **Kiểu chữ (Typography)**:
  - Hiển thị văn bản: `-apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", sans-serif`.
  - Mã số thuế, Mã hóa đơn, JSON và Số tiền: Dùng font monospace (`"SF Mono", "JetBrains Mono"`) kết hợp bật thuộc tính `tabular-nums` (`font-variant-numeric: tabular-nums`).
- **Thẩm mỹ**: Tuyệt đối không dùng viền đen thô `1px solid black` hay bóng đổ gắt. Sử dụng bóng mờ khuếch tán và viền specular siêu mảnh. Bỏ hoàn toàn các nút tròn đỏ/vàng/xanh giả lập macOS window controls.

---

## 6. QUY TRÌNH THỰC HIỆN MỖI TASK (TASK WORKFLOW)

Mỗi khi nhận một nhiệm vụ mới, AI Agent bắt buộc phải thực hiện tuần tự 5 bước:

1. **Pre-flight**:
   - Đọc kỹ tài liệu dự án, đối chiếu mục tiêu với `PHASES.md` và `docs/workspace/DECISIONS.md`.
2. **Kế hoạch ngắn**:
   - Xác định phạm vi các file cần thay đổi, giả định kỹ thuật, và rủi ro tiềm ẩn.
3. **Thực thi**:
   - Chỉ chỉnh sửa đúng các file trong phạm vi nhiệm vụ.
4. **Kiểm tra tính toàn vẹn (Integrity Check)**:
   - Chạy lệnh kiểm tra bắt buộc:
     ```bash
     python -c "import app; print('App integrity verified!')"
     ```
   - Đảm bảo app import thành công, các dịch vụ lõi khởi tạo trơn tru và không bị xung đột cú pháp.
5. **Báo cáo nghiệm thu**:
   - Báo cáo rõ ràng: Danh sách file đã đổi, Các quyết định kỹ thuật đã đưa ra, Rủi ro tiềm ẩn (nếu có), và Hướng dẫn kiểm thử cụ thể cho người dùng.
   - *Nguyên tắc giao tiếp*: Nếu thiếu thông tin, nêu rõ giả định hợp lý rồi tiếp tục thực hiện. Không hỏi lan man.
