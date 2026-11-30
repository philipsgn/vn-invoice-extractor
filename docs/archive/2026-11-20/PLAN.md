# PLAN.md — Kế hoạch Hành động Chiến lược (Strategic Roadmap)

Tài liệu này xác định các cột mốc chiến lược, thứ tự ưu tiên và tiêu chí hoàn thành của dự án **VN-Invoice-Extractor**.

---

## 1. CÁC CỘT MỐC CHIẾN LƯỢC (MILESTONES)

```mermaid
gantt
    title Lộ trình Triển khai VN-Invoice-Extractor
    dateFormat  YYYY-MM-DD
    section Giao diện & Trải nghiệm
    M1: Web Studio 3-Pane Zero-State :done, 2026-11-15, 2026-11-19
    M2: Context Lock & AGENTS.md     :active, 2026-11-20, 2026-11-20
    section Mô hình & Dữ liệu
    M3: Train LayoutLMv3 All-in-One  :2026-11-21, 2026-11-23
    M4: Fine-tune Qwen 2.5 QLoRA      :2026-11-24, 2026-11-26
    section Tích hợp & Kiểm toán
    M5: GGUF CPU Ingestion & MISA     :2026-11-27, 2026-11-30
```

---

### Mốc 1: Giao diện Web Workspace 3 Cột Chuẩn Apple (Đã hoàn thành ✅)
- [x] Thiết lập bố cục toàn màn hình 3 cột: Left Sidebar (240px), Center Canvas, Right Bento (420px).
- [x] Xóa bỏ hoàn toàn 3 nút tròn đỏ-vàng-xanh giả lập macOS window controls.
- [x] Triển khai **Zero-State** từ con số 0: AirDrop Minimalist Dropzone và Bento Placeholders viền nét mờ.
- [x] Luồng trích xuất bất đồng bộ SPA (Single Page Application) không reload trang, hiển thị Glass Overlay với tiến trình 3 bước.
- [x] Quản lý danh sách tài liệu động tại Sidebar và hỗ trợ nhấp chuyển đổi linh hoạt.
- [x] Tạo các script khởi chạy nhanh `start_local.bat` và `start_local.ps1` ghim sẵn tài nguyên CPU Core i3.

---

### Mốc 2: Khóa Ngữ cảnh Dự án & Quản trị AI Agent (Đang hoàn thành 🔄)
- [x] Khởi tạo tài liệu [AGENTS.md](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/AGENTS.md) chuẩn mực với các quy tắc Context Lock, Hardware Constraints và Zero Trust Data.
- [x] Thiết lập thư mục `docs/workspace/` và [DECISIONS.md](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/workspace/DECISIONS.md) lưu trữ các quyết định kiến trúc đã chốt.
- [x] Khóa bộ 8 tài liệu gốc (`AGENTS`, `PRD`, `TECH_ARCHITECTURE`, `PHASES`, `PLAN`, `DESIGN_SYSTEM`, `README`, `implementation_plan`).
- [x] Thiết lập quy trình kiểm thử tính toàn vẹn hệ thống: `python -c "import app; print('App integrity verified!')"`.

---

### Mốc 3: Nâng cấp Chất lượng Mô hình Trích xuất (Huấn luyện All-in-One)
- [ ] Chuyển đổi từ mô hình 3 nhánh (Header, Table, Footer) sang **LayoutLMv3 All-in-One duy nhất (49 nhãn BIO)**.
- [ ] Tận dụng Kaggle GPU với notebook `kaggle/kaggle-train-all-in-one-layoutlmv3.ipynb`.
- [ ] Đạt mục tiêu Macro F1-score &ge; 0.92 trên tập kiểm thử hóa đơn thực tế.
- [ ] Xuất trọng số mô hình và tích hợp qua giao diện trừu tượng `BaseExtractor`.

---

### Mốc 4: Tinh chỉnh Mô hình Ngôn ngữ Nhỏ (Qwen 2.5 LoRA QA Thuế)
- [ ] Đóng gói tập dữ liệu QA pháp luật thuế Việt Nam (Thông tư 219/2013/TT-BTC, Thông tư 78/2021/TT-BTC, Nghị định 123/2020/NĐ-CP).
- [ ] Chạy fine-tune 4-bit QLoRA cho `Qwen 2.5 1.5B/3B` trên Kaggle GPU bằng notebook `kaggle/kaggle-finetune-qwen-invoice.ipynb`.
- [ ] Lượng tử hóa sang định dạng **GGUF Q4_K_M** siêu nhẹ để chạy offline trên CPU cục bộ.

---

### Mốc 5: Tích hợp Động cơ Suy luận Offline & Xuất Dữ liệu MISA
- [ ] Nạp mô hình GGUF vào `src/rag/copilot_engine.py` qua thư viện `llama-cpp-python` (giới hạn 2 threads).
- [ ] Hoàn thiện kết nối API xuất dữ liệu sang MISA SME (`/api/v1/export/misa`) và báo cáo thuế GTGT (`/api/v1/export/vat-report`).
- [ ] Kiểm thử toàn diện tải đồng thời (End-to-End Stress Test).
