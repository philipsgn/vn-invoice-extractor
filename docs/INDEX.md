# docs/INDEX.md — Mục Lục Tài Liệu Chuẩn & Thứ Tự Đọc Bắt Buộc

> **Dự án**: VNExtract (Nền tảng Trích xuất & Kiểm toán Tài liệu Doanh nghiệp — mốc phát hành ổn định `v2.0.1` · `v3.0-dev` đã xong Stages 1–4) · **Cập nhật ngày**: 2026-12-03
> **Trạng thái**: Đã hoàn thiện Rule Pack 2026, SP27AI28 Workslop Guard, Blind Held-Out v2.2 và 3-Way Match; hoàn tất trọn bộ **v3 Cloud Split Stages 1–4** (**Dual-Backend DB**, **Supabase Storage / Direct Signed Upload**, **Stateless HF AI Worker + HMAC Callback**, **Vercel Lightweight Entrypoint + Cache Isolation**), đạt `243 pytest + 23 Node JS tests` (ADR-039, chờ Codex **`GO`** Stage 4 & kiểm thử live 3 tầng theo checklist). Pilot RQ3 đã được loại khỏi phạm vi theo ADR-034. Space Demo Gradio/ZeroGPU: [VNExtract](https://phatphan2005-vnextract.hf.space/).

---

## 1. THỨ TỰ ĐỌC BẮT BUỘC DÀNH CHO AI AGENT & DEVELOPER

Trước khi bắt đầu bất kỳ tác vụ đọc hiểu, refactor hoặc phát triển tính năng mới, bắt buộc phải đọc các tài liệu theo đúng trình tự sau:

```mermaid
flowchart TD
    D1["1. docs/INDEX.md (Mục lục & Thứ tự đọc)"] --> D2["2. AGENTS.md (Context Lock, Vai trò & Ràng buộc)"]
    D2 --> D3["3. PRD.md (Yêu cầu chức năng FR-01 đến FR-09)"]
    D3 --> D4["4. TECH_ARCHITECTURE.md (Kiến trúc Dual-Backend 29 bảng: SQLite 0012 + Postgres 0001, Pipeline)"]
    D4 --> D5["5. DESIGN_SYSTEM.md (VNExtract Warm Cream & Emerald Mint UI)"]
    D5 --> D6["6. PHASES.md & PLAN.md (Lộ trình & Checkbox Master)"]
    D6 --> D7["7. docs/workspace/DECISIONS.md (Lịch sử ADR-001 đến ADR-039)"]
    D7 --> D8["8. Master Plan 2026–2027"]
```

---

## 2. DANH MỤC TÀI LIỆU CỐT LÕI (CORE DOCUMENTS)

| Thứ tự | Tệp tài liệu | Mục đích & Nội dung chính |
| :---: | :--- | :--- |
| **0** | [`docs/INDEX.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/INDEX.md) | **Mục lục điều hướng duy nhất** và quy định thứ tự đọc tài liệu. |
| **1** | [`AGENTS.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/AGENTS.md) | **Context Lock**, nguyên tắc bất biến (Local-first + Dual-Backend SQLite/Supabase Postgres, i3/8GB RAM, Zero Trust Data), phân vai Agent và ma trận RBAC. |
| **2** | [`PRD.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/PRD.md) | **Yêu cầu Sản phẩm**, Personas, 7 nhóm chứng từ doanh nghiệp, Thước đo KPI và danh mục Functional Requirements (`FR-AUTH-01` $\rightarrow$ `FR-DASH-05`). |
| **3** | [`TECH_ARCHITECTURE.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/TECH_ARCHITECTURE.md) | **Kiến trúc Kỹ thuật chi tiết**, Dual-Backend Data Model (SQLite WAL & Supabase PostgreSQL 29 bảng), Pipeline đa chứng từ 7 nhóm, State Machine, RAG 2 đường và lộ trình Cloud Split ADR-039. |
| **4** | [`DESIGN_SYSTEM.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/DESIGN_SYSTEM.md) | **Hệ thống Thiết kế VNExtract** (Warm Cream & Emerald Mint), Bảng Full-Width + Slide-Over Preview, 7 màu Tag, Sidebar Google Drive. |
| **5** | [`PHASES.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/PHASES.md) | **Lộ trình Kỹ thuật 8 Giai đoạn**, cấu trúc từng phase đến mở rộng MVP 1/2/3 và lộ trình v3 Cloud Split. |
| **6** | [`PLAN.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/PLAN.md) | **Kế hoạch Triển khai Master**, bảng checkbox nghiệm thu các Prompt 0–20 (`Stages 1–4` hoàn tất trên `main`, chờ Codex GO Stage 4), số đo KPI thực tế và 5 Phase xác minh A $\rightarrow$ E. |
| **7** | [`README.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/README.md) | **Tài liệu Hướng dẫn Sử dụng & Khởi chạy**, hướng dẫn cài đặt, tài khoản mặc định, các lệnh kiểm thử và vận hành. |
| **8** | [`deploy/HF_DEPLOY_GUIDE.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/deploy/HF_DEPLOY_GUIDE.md) | **Hướng dẫn triển khai Gradio SDK + ZeroGPU** trên Hugging Face Spaces (Stateless Demo `v2.0.1` + API Worker `/api/v1/worker/*` khi đặt `AI_WORKER_SECRET` cho Stage 3). Live: [VNExtract ZeroGPU](https://phatphan2005-vnextract.hf.space/). |
| **9** | [`deploy/VPS_DEPLOY_GUIDE.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/deploy/VPS_DEPLOY_GUIDE.md) | **Hướng dẫn triển khai Production SQLite WAL (`v2.0.1`)** trên VPS Linux `x86_64` đơn (`docker-compose.prod.yml`) với local SSD volume `/data/vnextract` và `VNEXTRACT_REQUIRE_PERSISTENT_STORAGE=1` (ADR-038). |
| **10** | [`deploy/V3_CLOUD_SPLIT_GUIDE.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/deploy/V3_CLOUD_SPLIT_GUIDE.md) | **Hướng dẫn VNExtract v3 Cloud Split ($0/tháng, ADR-039)**: Vercel Lightweight Flask (`api/index.py`, `vercel.json`, `requirements-vercel.txt`) + Supabase (Postgres/Storage) + Stateless HF Worker. |
| **11** | [`data/samples/golden_test_set/README.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/data/samples/golden_test_set/README.md) | **Bộ Golden Test Set 5 phút**: 3 hóa đơn XML TT78 (hợp lệ <5tr, >5tr khớp sao kê, >5tr tiền mặt kích hoạt cảnh báo Rule Pack 2026) + 1 sao kê CSV để test trọn vẹn Golden Flow. |

---

## 3. BỘ QUY TẮC AGENT (AGENT RULES — `.agents/rules/`)

Các quy tắc cưỡng chế hành vi lập trình và kiểm soát mã nguồn:
- [`ai-extraction-rules.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/rules/ai-extraction-rules.md): Quy tắc kiểm tra toán học, MST và ngữ nghĩa chi phí.
- [`tenant-isolation.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/rules/tenant-isolation.md): Quy tắc cô lập dữ liệu Workspace bắt buộc `workspace_id = ?`.
- [`zero-trust-data.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/rules/zero-trust-data.md): Quy tắc chuẩn hóa số liệu qua `_safe_cast_to_numeric` và filter `| safe_currency`.
- [`hardware-limits.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/rules/hardware-limits.md): Quy tắc khống chế luồng CPU (`torch.set_num_threads(2)`) và khóa `inference_lock`.
- [`ui-design-rules.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/rules/ui-design-rules.md): Quy chuẩn giao diện Apple Bento Squircle, cấm 3 nút cửa sổ macOS và cấm viền đen thô.
- [`migration-and-testing.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/rules/migration-and-testing.md): Quy chuẩn Dual-Migration (`migrations/` + `migrations_pg/`), quy tắc SQL di động và 4 cổng kiểm thử bắt buộc (App integrity + Pytest + Node DOM E2E + `git diff --check`).

---

## 4. QUY TRÌNH THỰC HIỆN (AGENT WORKFLOWS — `.agents/workflows/`)

- [`add-feature.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/workflows/add-feature.md): Quy trình 5 bước thêm tính năng mới an toàn.
- [`add-migration.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/workflows/add-migration.md): Quy trình thêm tệp nâng cấp Schema song song cho cả SQLite WAL (`migrations/`) và PostgreSQL/Supabase (`migrations_pg/`).
- [`add-extractor.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/workflows/add-extractor.md): Quy trình tích hợp mô hình/trình trích xuất mới qua `BaseExtractor`.
- [`release-checklist.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/workflows/release-checklist.md): Danh mục kiểm tra nghiệm thu trước khi phát hành.
- [`kaggle-training.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/.agents/workflows/kaggle-training.md): Hướng dẫn huấn luyện ngoại vi trên Kaggle GPU.

---

## 5. THƯ MỤC LƯU TRỮ VÀ GHI NHẬN (WORKSPACE & ARCHIVES)

- [`docs/workspace/DECISIONS.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/workspace/DECISIONS.md): Ghi nhận toàn bộ các quyết định kiến trúc (ADR-001 đến ADR-039).
- [`docs/workspace/DATA_MODEL.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/workspace/DATA_MODEL.md): Thiết kế chi tiết 29 bảng Dual-Backend (SQLite WAL `0001–0012` & PostgreSQL/Supabase `migrations_pg/0001`) kèm trigger và parity FTS5 ↔ GIN `search_tsv`.
- [Master Plan 2026–2027](workspace/MASTER_PLAN_2026_2027.md) — Kiểm kê runtime, ma trận pháp lý, phán quyết CONDITIONAL GO (27/11/2026), thiết kế MVP 1–3 và lộ trình **VNExtract v3 Cloud Split ($0/tháng, ADR-039)**.
- [`docs/workspace/SYNC_AUDIT.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/workspace/SYNC_AUDIT.md): Snapshot lịch sử ngày 2026-11-20 (bảng đối chiếu thời điểm ổn định 17 tests / 19 bảng; xem `TECH_ARCHITECTURE.md` & `DATA_MODEL.md` cho hiện trạng mới nhất).
- [`docs/archive/2026-11-20/`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/archive/2026-11-20/): Bản sao lưu nguyên trạng 8 tài liệu gốc trước ngày 2026-11-20.
- [`docs/implementation_plan.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/implementation_plan.md): Backlog ý tưởng nghiệp vụ và cấu trúc cột MISA tham khảo.
