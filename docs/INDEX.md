# docs/INDEX.md — Mục Lục Tài Liệu Chuẩn & Thứ Tự Đọc Bắt Buộc

> **Dự án**: VNExtract (Nền tảng Hóa đơn đầu vào & Đối soát Sao kê cho Kế toán SME — `v2.0.1` local baseline · `v3.0` Cloud Split khóa phạm vi Golden Flow) · **Cập nhật ngày**: 2026-12-10
> **Trạng thái**: `deployed` trên Vercel + Supabase + HF ZeroGPU Worker FP32 `24e4e1b4`; nghiệm thu live `a07363c3` đạt **GO có điều kiện (`CONDITIONAL GO`)** cho luồng văn phòng phẩm → MISA 13 cột (4 ảnh tổng hợp còn lại tiếp tục theo dõi tại [`workspace/LIVE_ACCEPTANCE_REPORT.md`](workspace/LIVE_ACCEPTANCE_REPORT.md), hướng dẫn triển khai tại [`deploy/V3_CLOUD_SPLIT_GUIDE.md`](../deploy/V3_CLOUD_SPLIT_GUIDE.md)). Bộ smoke-test XML TT78: `python scripts/eval_golden_xml.py`. Các nhóm chứng từ mở rộng khác của v2 là *legacy / ngoài phạm vi MVP v3*.

---

## 1. THỨ TỰ ĐỌC BẮT BUỘC DÀNH CHO AI AGENT & DEVELOPER

Trước khi bắt đầu bất kỳ tác vụ đọc hiểu, refactor hoặc phát triển tính năng mới, bắt buộc phải đọc các tài liệu theo đúng trình tự sau:

```mermaid
flowchart TD
    D1["1. docs/INDEX.md (Mục lục & Thứ tự đọc)"] --> D2["2. AGENTS.md (Context Lock, Vai trò & Ràng buộc)"]
    D2 --> D3["3. PRD.md (Yêu cầu chức năng FR-01 đến FR-09)"]
    D3 --> D4["4. TECH_ARCHITECTURE.md (Kiến trúc Dual-Backend 37 bảng: SQLite 0015 + Postgres 0004, Pipeline)"]
    D4 --> D5["5. DESIGN_SYSTEM.md (VNExtract Warm Cream & Emerald Mint UI)"]
    D5 --> D6["6. PHASES.md & PLAN.md (Lộ trình & Checkbox Master)"]
    D6 --> D7["7. docs/workspace/DECISIONS.md (Lịch sử ADR-001 đến ADR-043)"]
    D7 --> D8["8. Master Plan 2026–2027"]
```

---

## 2. DANH MỤC TÀI LIỆU CỐT LÕI (CORE DOCUMENTS)

| Thứ tự | Tệp tài liệu | Mục đích & Nội dung chính |
| :---: | :--- | :--- |
| **0** | [`docs/INDEX.md`](INDEX.md) | **Mục lục điều hướng duy nhất** và quy định thứ tự đọc tài liệu. |
| **1** | [`AGENTS.md`](../AGENTS.md) | **Context Lock**, nguyên tắc bất biến (Local-first + Dual-Backend SQLite/Supabase Postgres, i3/8GB RAM, Zero Trust Data), phân vai Agent và ma trận RBAC. |
| **2** | [`PRD.md`](../PRD.md) | **Yêu cầu Sản phẩm**, Personas, 7 nhóm chứng từ doanh nghiệp, Thước đo KPI và danh mục Functional Requirements (`FR-AUTH-01` $\rightarrow$ `FR-DASH-05`). |
| **3** | [`TECH_ARCHITECTURE.md`](../TECH_ARCHITECTURE.md) | **Kiến trúc Kỹ thuật chi tiết**, Dual-Backend Data Model (SQLite WAL & Supabase PostgreSQL 37 bảng), Pipeline đa chứng từ 7 nhóm, State Machine, RAG + Read-Only Agentic Audit Copilot (ADR-043) và lộ trình Cloud Split ADR-039. |
| **4** | [`DESIGN_SYSTEM.md`](../DESIGN_SYSTEM.md) | **Hệ thống Thiết kế VNExtract** (Warm Cream & Emerald Mint), Bảng Full-Width + Slide-Over Preview, 7 màu Tag, Sidebar Google Drive. |
| **5** | [`PHASES.md`](../PHASES.md) | **Lộ trình Kỹ thuật 8 Giai đoạn**, cấu trúc từng phase đến mở rộng MVP 1/2/3, lộ trình v3 Cloud Split và P0–P2.3 + ADR-043. |
| **6** | [`PLAN.md`](../PLAN.md) | **Kế hoạch Triển khai Master**, bảng checkbox các giai đoạn (`deployed`, `CONDITIONAL GO` live trên workstation/cloud) và số đo kiểm thử. |
| **7** | [`README.md`](../README.md) | **Tài liệu Hướng dẫn Sử dụng & Khởi chạy**, Golden Flow, kịch bản demo 3 phút và lệnh kiểm thử. |
| **8** | [`deploy/HF_DEPLOY_GUIDE.md`](../deploy/HF_DEPLOY_GUIDE.md) | **Hướng dẫn triển khai Gradio SDK + ZeroGPU** trên Hugging Face Spaces (Stateless Demo `v2.0.1` + API Worker `/api/v1/worker/*`, FP32 `e2234d46` tại `24e4e1b4`). |
| **9** | [`deploy/VPS_DEPLOY_GUIDE.md`](../deploy/VPS_DEPLOY_GUIDE.md) | **Hướng dẫn triển khai Production SQLite WAL (`v2.0.1`)** trên VPS Linux `x86_64` đơn (`docker-compose.prod.yml`) với local SSD volume `/data/vnextract` và `VNEXTRACT_REQUIRE_PERSISTENT_STORAGE=1` (ADR-038). |
| **10** | [`deploy/V3_CLOUD_SPLIT_GUIDE.md`](../deploy/V3_CLOUD_SPLIT_GUIDE.md) | **Hướng dẫn VNExtract v3 Cloud Split ($0/tháng, ADR-039)**: Vercel Lightweight Flask (`api/index.py`, `vercel.json`, `requirements-vercel.txt`) + Supabase (Postgres/Storage) + Stateless HF Worker. |
| **11** | [`data/samples/golden_test_set/README.md`](../data/samples/golden_test_set/README.md) | **Bộ Golden Test Set (`n=10`)**: 10 hóa đơn XML TT78 tổng hợp (`scripts/eval_golden_xml.py`) + 1 sao kê CSV + Golden E2E evaluator (`scripts/eval_golden_e2e.py`) kiểm chứng luồng XML → Rule Pack 2026 → Hard-Block → Audit → MISA 13 cột (không đại diện cho OCR PDF/ảnh). |

---

## 3. BỘ QUY TẮC AGENT (AGENT RULES — `.agents/rules/`)

Các quy tắc cưỡng chế hành vi lập trình và kiểm soát mã nguồn:
- [`ai-extraction-rules.md`](../.agents/rules/ai-extraction-rules.md): Quy tắc kiểm tra toán học, MST và ngữ nghĩa chi phí.
- [`tenant-isolation.md`](../.agents/rules/tenant-isolation.md): Quy tắc cô lập dữ liệu Workspace bắt buộc `workspace_id = ?`.
- [`zero-trust-data.md`](../.agents/rules/zero-trust-data.md): Quy tắc chuẩn hóa số liệu qua `_safe_cast_to_numeric` và filter `| safe_currency`.
- [`hardware-limits.md`](../.agents/rules/hardware-limits.md): Quy tắc khống chế luồng CPU (`torch.set_num_threads(2)`) và khóa `inference_lock`.
- [`ui-design-rules.md`](../.agents/rules/ui-design-rules.md): Quy chuẩn giao diện Apple Bento Squircle, cấm 3 nút cửa sổ macOS và cấm viền đen thô.
- [`migration-and-testing.md`](../.agents/rules/migration-and-testing.md): Quy chuẩn Dual-Migration (`migrations/` + `migrations_pg/`), quy tắc SQL di động và 4 cổng kiểm thử bắt buộc (App integrity + Pytest + Node DOM E2E + `git diff --check`).

---

## 4. QUY TRÌNH THỰC HIỆN (AGENT WORKFLOWS — `.agents/workflows/`)

- [`add-feature.md`](../.agents/workflows/add-feature.md): Quy trình 5 bước thêm tính năng mới an toàn.
- [`add-migration.md`](../.agents/workflows/add-migration.md): Quy trình thêm tệp nâng cấp Schema song song cho cả SQLite WAL (`migrations/`) và PostgreSQL/Supabase (`migrations_pg/`).
- [`add-extractor.md`](../.agents/workflows/add-extractor.md): Quy trình tích hợp mô hình/trình trích xuất mới qua `BaseExtractor`.
- [`release-checklist.md`](../.agents/workflows/release-checklist.md): Danh mục kiểm tra nghiệm thu trước khi phát hành.
- [`kaggle-training.md`](../.agents/workflows/kaggle-training.md): Hướng dẫn huấn luyện ngoại vi trên Kaggle GPU.

---

## 5. THƯ MỤC LƯU TRỮ VÀ GHI NHẬN (WORKSPACE & ARCHIVES)

- [`docs/workspace/DECISIONS.md`](workspace/DECISIONS.md): Ghi nhận toàn bộ các quyết định kiến trúc (ADR-001 đến ADR-043).
- [`docs/workspace/DATA_MODEL.md`](workspace/DATA_MODEL.md): Thiết kế chi tiết 37 bảng Dual-Backend (SQLite WAL `0001–0015` & PostgreSQL/Supabase `migrations_pg/0001–0004`) kèm trigger và parity FTS5 ↔ GIN `search_tsv`.
- [`docs/workspace/LIVE_ACCEPTANCE_REPORT.md`](workspace/LIVE_ACCEPTANCE_REPORT.md): Nhật ký kiểm chứng cloud live (`a07363c3`, luồng văn phòng phẩm → Review/Audit → MISA 13 cột, kết luận chung `CONDITIONAL GO`).
- [`docs/workspace/KIE_BENCHMARK_EVALUATION.md`](workspace/KIE_BENCHMARK_EVALUATION.md): Báo cáo thẩm định kiến trúc `KIE_invoice_minimal` / GCN so với LayoutLMv3 49 BIO (`bf7ae0dd`).
- [Master Plan 2026–2027](workspace/MASTER_PLAN_2026_2027.md) — Kiểm kê runtime, ma trận pháp lý, thiết kế MVP 1–3, lộ trình **VNExtract v3 Cloud Split ($0/tháng, ADR-039)**, P0–P2.3 (ADR-040) và Read-Only Agentic Audit Copilot (ADR-043).
- [`docs/workspace/SYNC_AUDIT.md`](workspace/SYNC_AUDIT.md): Snapshot lịch sử ngày 2026-11-20 (bảng đối chiếu thời điểm ổn định 17 tests / 19 bảng; xem `TECH_ARCHITECTURE.md` & `DATA_MODEL.md` cho hiện trạng mới nhất).
- [`docs/archive/2026-11-20/`](archive/2026-11-20/): Bản sao lưu nguyên trạng 8 tài liệu gốc trước ngày 2026-11-20.
- [`docs/implementation_plan.md`](implementation_plan.md): Backlog ý tưởng nghiệp vụ và cấu trúc cột MISA tham khảo.
