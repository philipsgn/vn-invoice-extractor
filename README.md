# VNExtract

> **Nghiệm thu FP32 — 09/12/2026:** bản vá `59906213` đã lên Vercel và HF Worker `24e4e1b4`, giữ checkpoint sạch `e2234d46…f400` / backend `layoutlmv3`. **Luồng ảnh mẫu văn phòng phẩm → Review/Audit → tải và kiểm tra MISA 13 cột đã PASS trên live** (ảnh gốc, extraction v5; 3M tiền hàng + 300k VAT). Chỉ bản sao được operator chỉ định đã vào Thùng rác; giữ nguyên 5 ID gốc và tệp Supabase. **Toàn bộ chất lượng 5 ảnh vẫn CONDITIONAL**: 4 ảnh còn lỗi, chưa được duyệt/xuất; còn lỗi validation cũ khi đổi loại đối soát. Đây là nghiệm thu một ảnh tổng hợp, không phải SLA dữ liệu SME thật hay kiểm thử import trong phần mềm MISA. [Bằng chứng và giới hạn](docs/workspace/LIVE_ACCEPTANCE_REPORT.md).

> **Định vị sản phẩm**: Nền tảng hỗ trợ kế toán SME và công ty dịch vụ kế toán xử lý hóa đơn đầu vào, kiểm tra nghiệp vụ (**Rule Pack 2026**), đối soát sao kê ngân hàng và xuất dữ liệu **MISA SME.NET 2024** / **Bảng kê mua vào nội bộ**. Các nhóm chứng từ mở rộng khác trong lịch sử v2 (Hợp đồng, BCTC, Lương TNCN, Tài liệu nội bộ) được đánh dấu *legacy / ngoài phạm vi MVP*.
> **Trạng thái hệ thống**: `v2.0.1` local baseline · `v3.0` Cloud Split (`implemented` & `offline/mock verified`; `deployed` lên Vercel + Supabase + HF AI Worker; **`live accepted` đang theo dõi tách biệt**).

---

## 1. Golden Flow & Demo 3 phút (Dữ liệu Tổng hợp)

**Luồng chuẩn**: `Hóa đơn GTGT (XML TT78 / PDF / ảnh) + Sao kê ngân hàng` → `Trích xuất & dẫn chứng` → `Rule Pack 2026` → `Kế toán rà soát/duyệt` → `Đối soát` → `Xuất MISA SME.NET 2024 / Bảng kê mua vào`.

1. **Bộ mẫu Golden Test Set (`n=10`)** ([`data/samples/golden_test_set/`](data/samples/golden_test_set/README.md)): 10 hóa đơn XML TT78 tổng hợp (`<5tr`, `>5tr CK khớp sao kê`, `>5tr TM cảnh báo`, `<20tr trước 01/07/2025`, `KCT`, `0%`, thiếu `NLap` → `NEEDS_REVIEW`, nộp TM vào TK bên bán, trả chậm NĐ 144, cặp cộng dồn cùng ngày 6.6tr) + 1 sao kê CSV mẫu. *(Lưu ý: toàn bộ là dữ liệu tổng hợp không chứa thông tin khách hàng thật; ảnh chụp giao diện từng bước sẽ được bổ sung sau khi chạy nghiệm thu live với đúng bộ mẫu này.)*
2. **Kiểm tra tái lập nhánh XML TT78 + Rule Pack Fixture (`n=10`) & Golden Flow E2E**:
   ```bash
   python scripts/eval_golden_xml.py
   python scripts/eval_golden_e2e.py
   ```
   *(Đo riêng parser XML TT78 + Rule Pack 2026 trên 6 trường và toàn vẹn SHA-256 LF cho 10 fixture, đồng thời kiểm tra luồng E2E trên SQLite cô lập gồm cộng dồn cùng ngày 6.6tr, hard-block `PRECHECK_FAILED`, duyệt `chief` ghi `audit_log` và xuất Excel MISA 13 cột — **không** thay thế eval OCR PDF/ảnh hay vận hành live. Mọi PR/push được kiểm tra tự động qua [`.github/workflows/ci.yml`](.github/workflows/ci.yml).)*

## 2. Trạng thái Kiến trúc Cloud Split & Giới hạn Hiện tại

| Tầng | Nền tảng | Trạng thái | Ghi chú |
| :--- | :--- | :---: | :--- |
| **Control Plane & Web UI** | Vercel Serverless (`api/index.py`, Google OAuth, RBAC) | `implemented`, `offline/mock verified`, `deployed` | `live accepted` chờ checklist vận hành |
| **Database Bền vững** | Supabase PostgreSQL (37 bảng) / Local SQLite WAL | `implemented`, `offline/mock verified`, `deployed` | Cô lập dữ liệu bắt buộc theo `workspace_id` |
| **File Storage** | Supabase Storage REST (Direct Signed Upload) / Local CAS | `implemented`, `offline/mock verified`, `deployed` | Kiểm tra SHA-256 & magic bytes |
| **Stateless AI Worker** | Hugging Face Space (`deploy/hf_space_app.py`) | `implemented`, `offline/mock verified`, `deployed` | Bản HF Space hiện là stateless demo tách biệt |

> [!IMPORTANT]
> **Giới hạn & Trách nhiệm Nghiệp vụ**: AI và Rule Pack 2026 chỉ hỗ trợ trích xuất và đưa cảnh báo có căn cứ; hệ thống **không** tự quyết định nghĩa vụ thuế và **không** tự duyệt chứng từ. Kế toán chịu trách nhiệm kiểm tra và duyệt trước khi xuất (`ExportService` yêu cầu tối thiểu quyền `chief`). Sao lưu/khôi phục SQLite cục bộ chạy qua `python scripts/backup.py`. Các số đo hiệu năng/F1 cũ trong `PLAN.md` là kết quả thử nghiệm cục bộ lịch sử `v2.0.1`.

---

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-Modular%20Monolith-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![Database](https://img.shields.io/badge/Database-SQLite%20WAL%20%7C%20Supabase%20Postgres%20(37%20Tables)-003B57?logo=postgresql&logoColor=white)](docs/workspace/DATA_MODEL.md)
[![PyTorch](https://img.shields.io/badge/PyTorch-2.0+%20(2%20Threads%20Clamped)-EE4C2C?logo=pytorch&logoColor=white)](https://pytorch.org/)
[![Pytest](https://img.shields.io/badge/Pytest-332%20Passing-brightgreen)](tests/)
[![Node%20JS](https://img.shields.io/badge/Node%20Tests-23%20Passing-brightgreen)](tests/e2e_mvp2b/)
[![Compliance](https://img.shields.io/badge/Compliance-Lu%E1%BA%ADt%2048%2F2024%20%7C%20N%C4%90%20320%2F2025%20%7C%20TT%2091%2F2026-blue)](src/rules/)
[![Hardware](https://img.shields.io/badge/Target%20Hardware-Intel%20i3%20%7C%20<1GB%20RAM-orange)](AGENTS.md)

---

## Hóa đơn mẫu tổng hợp và luồng demo

Ảnh dưới đây là hóa đơn được chuẩn bị riêng cho bộ demo. Tên đơn vị, mã số thuế, địa chỉ, số hóa đơn và giao dịch đều là dữ liệu mẫu tổng hợp; chứng từ ghi rõ không có giá trị thanh toán.

![Hóa đơn GTGT mẫu tổng hợp số 00010001](docs/assets/sample_invoice_demo.png)

Bộ demo gồm hóa đơn PNG và [sao kê CSV mẫu](docs/assets/sample_bank_statement_demo.csv) cho luồng tải lên và OCR → soát xét, sửa và duyệt trong Inspector → đối soát → precheck và xuất MISA SME.NET 2024 → dashboard. Ảnh chụp giao diện từng bước sẽ được bổ sung sau khi luồng này được chạy trên Space với đúng bộ chứng từ mẫu.

---

## 🌟 ĐIỂM NHẤN CÔNG NGHỆ & KIẾN TRÚC HYBRID AI

### 1. Mô hình Hóa đơn All-in-One (LayoutLMv3 Token Classification — Historical v2.0.1 Benchmark)
- Hợp nhất bài toán trích xuất đa vùng (Header, Table, Footer) vào **một mô hình duy nhất** với **49 nhãn BIO canonical**.
- Tối ưu bộ nhớ *(đo trên benchmark cục bộ lịch sử v2.0.1)*: Giảm Peak RSS từ $>2.4\text{ GB}$ (khi chạy 3 mô hình riêng lẻ) xuống **$\approx 1.6\text{ GB}$**, tiết kiệm hơn $800\text{ MB}$ RAM trên máy trạm Intel Core i3.
- Xử lý văn bản dài: Áp dụng kỹ thuật trượt cửa sổ (Sliding Window: 512 tokens, stride 128) với bản vá chuẩn hóa subword `tokenizer.tokenize()` chống tràn token.

### 2. Nguyên lý Dữ liệu Zero-Trust & Nhãn Tin cậy 3 Cấp (3-Tier Confidence)
Hệ thống không bao giờ mù quáng tin tưởng kết quả thô của mô hình ML. Mọi trường trích xuất được phân loại theo ma trận an toàn:
- 🔴 **ĐỎ (RED)**: Vi phạm quy tắc cứng (Sai lệch toán học tiền hàng + VAT $\ne$ Tổng tiền $> 1.000$đ; MST không đủ 10 hoặc 13 chữ số) $\rightarrow$ Khóa không cho phê duyệt nhanh.
- 🟡 **VÀNG (YELLOW)**: Trường văn bản tự do, độ tin cậy mô hình chưa hiệu chuẩn (uncalibrated) hoặc có cảnh báo ngữ nghĩa $\rightarrow$ Đánh dấu bắt buộc kiểm toán viên soát xét.
- 🟢 **XANH (GREEN)**: Chỉ cấp cho các trường đã hiệu chuẩn độ tin cậy trên tập kiểm thử phân tách bố cục (held-out layout) và vượt qua toàn bộ hard-rules.

### 3. Động cơ Pháp lý Thuế theo Thời điểm Nghiệp vụ (Regulation-Aware Rule Pack 2026)
Toàn bộ hệ thống (Pipeline, Semantic Verifier, Đối soát 3 lớp, VAT/MISA Exporters, RAG Router/Analytics/Analyst và giao diện) sử dụng nguồn chân lý duy nhất `src/rules/rule_pack.py` (ADR-030): 20 triệu VNĐ trong giai đoạn GTGT lịch sử (`< 01/07/2025`), **5 triệu VNĐ** từ `01/07/2025` (Luật 48/2024 & NĐ 181/2025) kèm quy tắc **cộng dồn cùng ngày, cùng MST người bán, cùng người mua theo workspace** và loại trừ nộp tiền mặt trực tiếp vào tài khoản bên bán; theo dõi trả chậm NĐ 144 từ `20/06/2026`; mốc TNDN riêng từ `15/12/2025` (NĐ 320/2025 & TT 20/2026); phân kỳ HĐĐT NĐ 123/70 vs NĐ 254/TT 91 từ `01/07/2026`; tách bạch `KCT` khỏi `0%` và chuyển `NEEDS_REVIEW` khi thiếu ngày lập. Xem [ma trận hiệu lực và nguồn pháp lý](docs/workspace/MASTER_PLAN_2026_2027.md#21-ma-trận-áp-dụng).

**Bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ** (tương thích chỉ tiêu `[23]`, `[24]`, `[25]` Tờ khai `01/GTGT`) đã thay thế hoàn toàn nhãn `01-2/GTGT` (vốn là phụ lục phân bổ thuế thủy điện theo TT 80/2021) trên mọi luồng XLSX, CSV, API và giao diện.

### 4. Semantic Verifier & Cơ chế RAM Guard cho Qwen 2.5 LLM
- Hỗ trợ mô hình ngôn ngữ nhỏ cục bộ **Qwen 2.5 1.5B GGUF** phục vụ kiểm tra ngữ nghĩa chuyên sâu (phát hiện chi phí cá nhân nhạy cảm, tính chất kinh doanh không phù hợp theo `RULE_SOFT_002`).
- **RAM Guard chủ động**: Kiểm tra dung lượng RAM vật lý khả dụng trước khi nạp model (yêu cầu $\ge 1.2\text{ GB}$ khả dụng và ngưỡng an toàn RSS).
- Nếu không đủ tài nguyên hoặc ở chế độ mặc định trên máy i3 (`ENABLE_LOCAL_LLM=0`), hệ thống tự động fallback tức thì (< 5ms) sang `RuleBasedSemanticVerifier`, đảm bảo **không bao giờ gây tràn RAM (OOM Crash)**.

### 5. Đối soát 3 Lớp & Xuất khẩu Chuẩn Kế toán MISA
- **Lớp 1 (Toán học & MST)**: Kiểm tra số học nội tại và thuật toán checksum MST.
- **Lớp 2 (Trùng lặp)**: Khử trùng lặp chính xác SHA256 (`seller_mst + invoice_no + date + total`) và Near-duplicate mờ ($\pm 5\%$).
- **Lớp 3 (Sao kê ngân hàng)**: Nhập sao kê ngân hàng (Excel/CSV), so khớp tự động 3 cấp độ (Số tiền, Ngày giao dịch $\pm 3$ ngày, Nội dung chuyển khoản).
- **Xuất MISA SME.NET 2024**: Xuất khẩu trực tiếp tệp Excel đúng chuẩn 13 cột nghiệp vụ của phần mềm MISA (Mã NCC, Tên NCC, MST, Ngày HĐ, Ký hiệu, Số HĐ, Tiền hàng, Thuế suất, Tiền thuế, Tổng tiền...), dữ liệu được định dạng kiểu số nguyên bản cho phần mềm kế toán nhận diện ngay.

### 6. RAG Copilot 2 Tuyến & Read-Only Agentic Audit (`StateGraph` + HITL, ADR-043)
- Tuyến 1 — **SQL Analytics Tool**: Chuyển đổi câu hỏi tự nhiên thành câu lệnh SQL an toàn chạy trực tiếp trên SQLite WAL / PostgreSQL, cho kết quả tổng hợp tài chính xác định (deterministic SQL aggregation) dựa trên dữ liệu đã trích xuất, không suy diễn tự do bằng LLM.
- Tuyến 2 — **Vector Store SQLite / PostgreSQL + multilingual-e5-small**: Tra cứu ngữ nghĩa các văn bản quy phạm pháp luật và ghi chú kiểm toán nội bộ, áp dụng Workslop Guard, redact PII/MST và `INSUFFICIENT_SOURCE_EVIDENCE` abstention.
- Tuyến 3 — **Read-Only Agentic Audit Copilot (`src/rag/audit_agent.py`, ADR-043)**: Đồ thị trạng thái 5 bước (`plan -> gather_evidence -> critic_verify -> propose_actions -> synthesize_brief`) hỗ trợ adapter tùy chọn `langgraph.graph.StateGraph` và bộ chạy thuần Python `"deterministic_state_graph"` (0 MB phát sinh trên Vercel, chạy offline 100%). Tổng hợp cùng lúc chi tiêu kỳ, Rule Pack 2026 (≥5 triệu chuyển khoản), sao kê chưa khớp, hạn mức nội bộ và checklist khóa kỳ, sau đó trả `action_items` + `tool_trace` để kế toán trưởng kiểm tra và phê duyệt thủ công (Human-in-the-Loop, tuyệt đối không tự duyệt hay tự khóa kỳ).

### 7. SP27AI28 Workslop Guard & Đối soát Ba Bên (3-Way Match)
- **SP27AI28 Workslop Guard (`src/verification/`, ADR-031)**: Trích xuất atomic claim, truy hồi bằng chứng có phiên bản (`evidence_units` FTS5/BM25 trên SQLite hoặc `search_tsv` GIN `pg_tsvector` trên PostgreSQL + snapshot `0010`), kiểm tra số & ô bảng (`%` vs `pp`, `VND` vs `USD`, xung đột nguồn $\rightarrow$ `Unverified`), điều hướng `WorkslopNav` trên Split-View Inspector và ghi nhận triage có audit trail.
- **Đối soát Ba Bên (`src/reconcile/three_way_matcher.py`, ADR-032)**: Khớp **PO/Hợp đồng ↔ Hóa đơn ↔ Phân bổ Thanh toán** (`1 -> N`, `M -> 1`), kiểm soát số dư qua khóa ghi di động `begin_write_lock` (`BEGIN IMMEDIATE` trên SQLite / `pg_advisory_xact_lock` trên PostgreSQL), chặn dùng trùng giao dịch sao kê/nộp tiền mặt và nối trực tiếp vào `Rule Pack 2026`.

### 8. Mở rộng Kế toán Dịch vụ Đa Workspace 2027 (P0–P2.3 — ADR-040, `offline/mock verified`)
- **P0 (Evidence Contract & Synthetic Digital-PDF Smoke Test)**: `FactEvidenceContract` bắt buộc nguồn trích xuất thanh toán; `scripts/eval_ocr_synthetic_holdout.py` (`n=30` digital PDF, giữ cổng $\ge 30$ chứng từ thật trước khi công bố chất lượng OCR thực tế) và CI Ubuntu `.github/workflows/ci.yml`.
- **P1 (Bank Parser, Duplicate Payment & Workspace CoA)**: Parser sao kê VCB/TCB/BIDV/MB + bằng chứng cash deposit; phát hiện chi trùng chặn xuất `PRECHECK_FAILED`; gợi ý định khoản CoA theo workspace học có kiểm duyệt từ `chief+` (`audit_log`).
- **P2.1–P2.3 (Period Close, Expense Policy, Quote Comparison, RAG Hardening & Read-Only Agentic Audit)**: Đóng/mở kỳ nguyên tử idempotent (`period_close_service.py`), chi tiêu tháng chỉ trên bản ghi `approved`/`exported`, kiểm tra policy nội bộ tách khỏi Rule Pack 2026 (`expense_policy_service.py`), so sánh báo giá RFQ (`quote_comparator.py`), telemetry redact PII/MST (`telemetry.py`), nâng cấp RAG bắt buộc `401`, lọc soft-delete, redact trích dẫn, giữ chặt phạm vi `document_id` và Read-Only Agentic Audit (`src/rag/audit_agent.py`, ADR-043). *(Đã triển khai Cloud Split và kiểm chứng live luồng văn phòng phẩm → Review/Audit → MISA 13 cột tại `a07363c3`, GitHub CI PASS; đánh giá tổng thể nhiều ảnh vẫn là `CONDITIONAL GO`, xem chi tiết [báo cáo nghiệm thu](docs/workspace/LIVE_ACCEPTANCE_REPORT.md) và [thẩm định KIE GCN](docs/workspace/KIE_BENCHMARK_EVALUATION.md).)*

---

## 📊 THỰC NGHIỆM HUẤN LUYỆN KAGGLE & BÀI HỌC DOMAIN SHIFT (Historical v2.0.1 Benchmark)

Dự án công khai minh bạch bộ dữ liệu thực nghiệm lịch sử `v2.0.1` và đánh giá rủi ro phân tách bố cục *(lưu ý: bộ mẫu giữ lại 803 mẫu thuộc 3 bố cục để kiểm chứng độ dịch chuyển bố cục, không trùng lặp layout với tập train)*:

| Tập dữ liệu | Số lượng Mẫu | Bố cục (Layouts) | Zero-Overlap Layout Leakage |
| :--- | :---: | :---: | :---: |
| **Train Set** | 2.034 | 11 Layouts | Độc lập hoàn toàn với Test |
| **Validation Set** | 360 | 11 Layouts (Cùng phân phối Train) | Không trùng lặp mẫu |
| **Unseen Test Set** | 803 | 3 Layouts mới (`banhang_03`, `gtgt_08`, `gtgt_10`) | **Tách hoàn toàn khỏi 11 layout huấn luyện** |

### Kết quả đo lường thực tế *(Historical v2.0.1 local/Kaggle benchmark)*:
- **Validation Macro F1**: **$92.74\%$** (Mô hình hội tụ cực tốt trên các bố cục đã học).
- **Unseen Test Macro F1**: **$21.52\%$** (Micro F1: **$17.26\%$**).

> **💡 Bài học Kỹ thuật Thực tế (Crucial Engineering Takeaway)**:  
> Khi chuyển sang các bố cục hoàn toàn mới (Layout Domain Shift), mô hình ML trích xuất đạt Recall rất cao ở một số trường (ví dụ `SELLER_TAX_CODE` Recall $99.88\%$), nhưng Precision lại sụt giảm (F1 chỉ đạt $38.54\%$) do gán nhầm sang các khối số khác.  
> Nếu áp dụng cách làm thông thường (tự động phê duyệt dựa trên điểm số thô của model), hệ thống sẽ làm sai lệch dữ liệu kế toán.  
> **Giải pháp kỹ thuật của dự án**: Thay vì dựa vào "phép màu" của AI, chúng tôi thiết kế **Kiến trúc Hybrid Zero-Trust**:
> 1. LayoutLMv3 đóng vai trò đề xuất ứng viên trường (Field Candidate Proposal).
> 2. Rule Engine & Statutory Verifier kiểm soát ràng buộc toán học, cấu trúc và pháp lý.
> 3. Cơ chế Khóa duyệt trạng thái `draft` buộc Kế toán trưởng phải xác nhận trước khi phát hành chứng từ ra phần mềm kế toán.

---

## 🏗️ CẤU TRÚC DỰ ÁN & MÔI TRƯỜNG DỮ LIỆU

```text
invoice_ocr/
├── inference/
│   └── web_app/             # Ứng dụng Flask Web Modular Monolith
│       ├── app.py           # Điểm khởi chạy Flask, Background Workers & App Config
│       ├── blueprints/      # 11 Module Blueprints (workspaces, documents, extractions, period_close, expense_policy...)
│       ├── templates/       # Giao diện Jinja2 Apple macOS Bento Glass (inspector, explorer...)
│       └── static/          # CSS Glassmorphism & Vanilla JS (inspector, explorer, direct_upload...)
├── src/
│   ├── services/            # Tầng Service nghiệp vụ (Workspace, Document, Review, Export, Storage, PeriodClose, ExpensePolicy)
│   ├── pipeline/            # Ingestion đa định dạng, Classifier PyMuPDF, Orchestrator
│   ├── extractors/          # BaseExtractor, LayoutLMv3 Adapter, Rule Parser, Semantic Verifier
│   ├── accounting/          # Workspace CoA Suggester & chief+ Feedback Aggregator
│   ├── rules/               # Rule Engine đánh giá tính hợp lệ tài chính (Hard & Soft Rules)
│   ├── reconcile/           # Đối soát 3 lớp, Duplicate Payments, 3-Way Match & Quote Comparison
│   ├── rag/                 # Dual-path RAG (SQL Analytics Router + Vector Store E5/Native)
│   ├── verification/        # Workslop Guard, FactEvidenceContract & vị trí nguồn
│   └── jobs/                # SQLite Task Queue & Inference Lock Worker
├── migrations/              # 15 migration scripts SQLite (0001–0015)
├── migrations_pg/           # Schema PostgreSQL/Supabase đầy đủ 37 bảng (0001–0004)
├── api/
│   └── index.py             # Entrypoint Vercel Python Serverless (VNEXTRACT_SERVERLESS=1)
├── deploy/
│   ├── HF_DEPLOY_GUIDE.md   # Demo stateless Gradio + ZeroGPU (v2.0.1) & AI Worker Stage 3
│   ├── VPS_DEPLOY_GUIDE.md  # Production SQLite WAL trên VPS Linux (ADR-038)
│   └── V3_CLOUD_SPLIT_GUIDE.md # Kiến trúc v3 Cloud Split $0/tháng (ADR-039: Stages 1–4 Done + Checklist Live)
├── vercel.json              # Định tuyến Vercel Serverless + excludeFiles nhẹ < 250 MB
├── requirements-vercel.txt  # Dependencies gọn nhẹ cho Vercel (không chứa PyTorch/Paddle/NumPy)
├── data/                    # Thư mục dữ liệu cục bộ (Được quản lý trong .gitignore)
│   ├── app.db               # SQLite WAL, 37 bảng qua migration 0015 + FTS5 theo yêu cầu
│   ├── storage/             # Content-Addressable Storage (<ws>/<sha256[:2]>/)
│   └── exports/             # Tệp xuất ra (MISA Excel, bảng kê mua vào, CSV)
├── scripts/
│   ├── eval_golden_xml.py   # Kiểm thử tái lập XML TT78 + Rule Pack 2026 (n=10)
│   ├── eval_golden_e2e.py   # Kiểm thử Golden Flow E2E trên SQLite cô lập
│   ├── eval_ocr_synthetic_holdout.py # Smoke test digital PDF đa layout (n=30 synthetic)
│   ├── seed_demo.py         # Kịch bản nạp dữ liệu tài chính Việt Nam mẫu (Demo Workspace)
│   ├── backup.py            # Sao lưu trực tuyến & Kiểm tra khôi phục toàn vẹn
│   └── healthcheck.py       # Kiểm tra sức khỏe Subsystems (hỗ trợ SQLite WAL & Cloud Split)
├── tests/                   # Bộ kiểm thử tự động (275 pytest offline / 272+3 + 23 Node JS tests)
│   ├── e2e_mvp2b/           # DOM Inspector & WorkslopNav (19) + Direct Upload JS (4)
│   ├── test_golden_eval_e2e.py       # E2E Golden Flow (Aggregation, Hard-Block, Audit, MISA 13-col)
│   ├── test_golden_flow_eval_and_gate.py # Golden XML reproducibility & Export precheck gate
│   ├── test_v3_postgres_compat.py    # Unit & contract tests cho Dual-Backend PostgreSQL Stage 1
│   ├── test_v3_supabase_storage.py   # Offline unit & API tests cho Supabase Storage Stage 2
│   ├── test_v3_remote_worker.py      # Offline HMAC dispatch & callback tests cho AI Worker Stage 3
│   ├── test_v3_vercel_serverless.py  # Offline import-blocker & cache isolation tests cho Vercel Stage 4
│   ├── test_persistent_data_paths.py
│   ├── test_rule_pack_2026.py
│   ├── test_three_way_match.py
│   ├── test_workslop_guard.py
│   ├── test_all_in_one_sliding_window.py
│   ├── test_inspector_draft_workflow.py
│   ├── test_integration.py
│   ├── test_light_load.py
│   ├── test_rbac_and_isolation.py
│   ├── test_semantic_verifier.py
│   └── test_unit.py
└── docs/                    # Tài liệu kiến trúc, PRD, Báo cáo kiểm định và Ảnh chụp
    └── screenshots/         # Ảnh chụp giao diện thực tế hệ thống
```

---

## 🚀 HƯỚNG DẪN CÀI ĐẶT & VẬN HÀNH

### 1. Yêu cầu môi trường
- Python 3.10 trở lên.
- Hệ điều hành: Windows, macOS, hoặc Linux.
- RAM: Tối thiểu 4GB (Khuyến nghị 8GB). Hệ thống chạy hoàn toàn trên CPU.

### 2. Cài đặt các gói phụ thuộc
```bash
pip install -r requirements.txt
```

### 3. Nạp dữ liệu Demo chuẩn nghiệp vụ tài chính Việt Nam
Chạy kịch bản dọn dẹp hàng đợi cũ và khởi tạo workspace mẫu với các tình huống hóa đơn thực tế:
```bash
python scripts/seed_demo.py
```
*Kịch bản sẽ tự động tạo Workspace "Q4 Financial Audits", nạp 5 hóa đơn kiểm toán mẫu (Đã duyệt, Cần duyệt, Vi phạm toán học, Cảnh báo Thông tư 219, Giao dịch sau 01/07/2025 theo Luật 48/2024), sao kê ngân hàng và vector store.*

### 4. Khởi chạy ứng dụng Web
- **Trên Windows**:
  ```cmd
  start_local.bat
  ```
- **Hoặc chạy trực tiếp qua Python**:
  ```bash
  python inference/web_app/app.py
  ```
- Truy cập trình duyệt: `http://localhost:5000`
- **Tài khoản đăng nhập**:
  - Quản trị viên (`admin@vnextract.vn` / `Admin@2026!`)
  - Kế toán trưởng (`chief@vnextract.vn` / `Chief@2026!`)
  - Kế toán viên (`accountant@vnextract.vn` / `Accountant@2026!`)

### 5. Chạy bộ kiểm thử tự động (Regression Test Suite)
```bash
python scripts/eval_golden_xml.py
python scripts/eval_golden_e2e.py
python -m pytest tests/ -q
node --test tests/e2e_mvp2b/js_e2e_nav.test.mjs tests/e2e_mvp2b/js_direct_upload.test.mjs
```
*(Kết quả local sau bản vá FP32 trên Python 3.10.11, 2 luồng CPU: **325 pytest passed, 3 test đọc metadata DB thật deselected**, gồm cả 2 test suy luận/sliding-window thực sự PASS với checkpoint sạch; **23 Node JS tests passed**, 0 failed. CI không có trọng số untracked có thể skip hai test checkpoint; số đo local này không được gán thành số test trên GitHub CI. Checkpoint hỏng/NaN vẫn phải fail trung thực.)*

### 6. Sao lưu và Kiểm tra khôi phục dữ liệu
```bash
python scripts/backup.py --test-restore
python scripts/healthcheck.py
```

---

## 💼 CV / PORTFOLIO HIGHLIGHTS (STAR METHOD)

Phần này được biên soạn sẵn theo chuẩn **STAR (Situation – Task – Action – Result)**, tối ưu cho ứng tuyển các vị trí:
- **Hybrid AI Systems Engineer / Applied Machine Learning Engineer**
- **Senior Backend & Systems Engineer (Python / Local-First / Zero-Trust)**

---

### 🇺🇸 English Version (For International Tech Resumes)

#### **Project: VNExtract — Edge-First Financial Document AI & Tax Compliance Platform**
**Tech Stack:** Python, PyTorch, LayoutLMv3, Hugging Face, Transformers, Flask, SQLite (WAL Mode), OpenPyXL, PyMuPDF, Pytest.

- **Situation:** Vietnamese enterprises handle high volumes of heterogeneous financial invoices requiring strict statutory tax compliance. Cloud OCR APIs raise severe data privacy risks and recurring costs, while local deployment is bottlenecked by low-spec branch hardware (Intel Core i3, 8GB RAM with <1GB available, 2 CPU threads).
- **Task:** Architect and implement a local-first document extraction and audit platform (offline SQLite baseline + optional v3 Cloud Split) capable of end-to-end processing, mathematical verification, statutory legal checking, and native MISA accounting export under a strict 2048MB RAM budget.
- **Action:**
  - **All-in-One Multi-Modal Extraction *(Historical v2.0.1 local benchmark)*:** Engineered a unified token classification pipeline using LayoutLMv3 with 49 canonical BIO tags, consolidating a legacy 3-model architecture to cut peak RSS from >2.4GB down to ~1.6GB (saving >800MB RAM) on edge CPUs clamped to 2 threads (`torch.set_num_threads(2)`).
  - **Zero-Trust Hybrid Guardrails *(Historical v2.0.1 Kaggle benchmark)*:** Addressed layout domain shift (Val Macro F1 92.74% on 11 seen layouts $\rightarrow$ 21.52% on 3 held-out layouts) by rejecting naive ML confidence. Implemented a deterministic 3-tier safety gate (Red/Yellow/Green) and an atomic Human-in-the-Loop state machine preventing unapproved drafts from leaking into accounting exports.
  - **Regulation-Aware Rule Pack 2026:** Built a unified, date-versioned rule engine (`src/rules/rule_pack.py`) enforcing historical 20M vs 5M VAT thresholds (`2025-07-01`), same-day same-seller same-buyer workspace aggregation, NĐ 320/2025 CIT milestone (`2025-12-15`), NĐ 144/2026 deferred tracking, NĐ 254/TT 91 e-invoice regime (`2026-07-01`), cash-deposit exclusion, and `KCT` vs `0%` separation across pipeline, reconciliation, exports, RAG, and UI (verified against `n=10` synthetic TT78 fixtures and E2E isolated SQLite evaluator).
  - **Memory-Hardened LLM Guard:** Designed an optional Qwen 2.5 1.5B GGUF verifier equipped with proactive OS RSS memory guards that automatically falls back to rule-based verification in <5ms when free memory is below 1.2GB.
  - **High-Integrity Backend & CI Quality Gate:** Built a Dual-Backend modular monolith (`Flask`, SQLite WAL / Supabase PostgreSQL across 29 tables) with Optimistic Locking (HTTP 409), strict `workspace_id` tenant isolation, SP27AI28 Workslop Guard, 3-Way Match allocation guard, 13-column MISA SME.NET 2024 export, and GitHub Actions CI gating.
- **Result:**
  - Delivered offline local-first rule/parser execution and historical v2.0.1 CPU inference within <1GB available RAM under 50-consecutive-document v2.0.1 load testing.
  - Verified **325 local pytest passes with 3 production-DB metadata tests deselected**, including both real clean-checkpoint inference tests, and **23/23 Node JS tests**; deterministic `n=10` XML and isolated E2E evaluators also pass. CI may skip checkpoint tests when untracked weights are absent; corrupt/NaN checkpoints fail rather than skip. These counts do not establish real-invoice accuracy or live service reliability.
  - Eliminated unapproved accounting exports via atomic database precheck (`PRECHECK_FAILED`) and chief-only audit logging (`REVIEW_APPROVE`).

---

### 🇻🇳 Phiên bản Tiếng Việt (Dành cho CV / Hồ sơ năng lực Doanh nghiệp Việt Nam)

#### **Dự án: VNExtract — Nền tảng Trích xuất Hóa đơn & Kiểm toán Thuế Hybrid AI**
**Công nghệ:** Python, PyTorch, LayoutLMv3, Hugging Face, Flask Modular Monolith, SQLite WAL, PyMuPDF, OpenPyXL, Pytest.

- **Bối cảnh (Situation):** Quy trình xử lý hóa đơn tài chính và quyết toán thuế tại các doanh nghiệp Việt Nam đối mặt với rủi ro rò rỉ dữ liệu khi đẩy lên Cloud, chi phí API cao và hạ tầng máy trạm chi nhánh yếu (Intel Core i3, RAM khả dụng <1GB, không có GPU rời).
- **Mục tiêu (Task):** Xây dựng nền tảng trích xuất và đối soát hóa đơn theo kiến trúc Local-first (vận hành offline với SQLite WAL mặc định, hỗ trợ mở rộng v3 Cloud Split tùy chọn), tự động hóa kiểm tra tính hợp lệ thuế và xuất dữ liệu sang phần mềm kế toán MISA SME.NET 2024 dưới mức tiêu thụ RAM giới hạn 2GB.
- **Hành động (Action):**
  - **Tối ưu hóa Mô hình All-in-One *(Historical v2.0.1 local benchmark)*:** Hợp nhất 3 mô hình xử lý riêng lẻ thành một mô hình LayoutLMv3 duy nhất (49 nhãn BIO) kết hợp kỹ thuật trượt cửa sổ (Sliding Window), giảm bộ nhớ Peak RSS từ >2.4GB xuống ~1.6GB (tiết kiệm >800MB RAM), khóa luồng tính toán tối đa 2 threads CPU.
  - **Kiến trúc An toàn Zero-Trust *(Historical v2.0.1 Kaggle benchmark)*:** Nhận diện và xử lý rủi ro dịch chuyển bố cục (F1 92.74% trên 11 layout đã học $\rightarrow$ 21.52% trên 3 layout giữ lại) bằng cách từ chối tự động hóa mù quáng. Xây dựng cơ chế nhãn tin cậy 3 cấp (Đỏ/Vàng/Xanh) và cổng duyệt bắt buộc (`draft` $\rightarrow$ `approved`) trước khi xuất chứng từ.
  - **Động cơ Pháp lý theo Thời điểm (Rule Pack 2026):** Xây dựng `src/rules/rule_pack.py` làm nguồn chân lý duy nhất phân kỳ 20 triệu/5 triệu VNĐ GTGT (`01/07/2025`), cộng dồn cùng ngày theo workspace, mốc TNDN riêng theo NĐ 320 (`15/12/2025`), theo dõi trả chậm NĐ 144 (`20/06/2026`), chế độ HĐĐT NĐ 254/TT 91 (`01/07/2026`), loại trừ nộp tiền mặt vào TK bên bán, tách `KCT` khỏi `0%` và kiểm chứng bằng bộ `n=10` XML + E2E evaluator trên SQLite cô lập.
  - **Cơ chế RAM Guard cho Local LLM:** Thiết lập tầng xác minh ngữ nghĩa hỗ trợ Qwen 2.5 1.5B GGUF với cơ chế giám sát dung lượng RAM thực tế; tự động chuyển đổi sang Rule Engine trong vòng <5ms nếu tài nguyên không đảm bảo an toàn.
  - **Kỹ thuật Backend & CI Quality Gate:** Thiết kế kiến trúc Modular Monolith Dual-Backend (SQLite WAL / Supabase PostgreSQL 29 bảng), áp dụng Khóa lạc quan (Optimistic Locking), xuất khẩu tệp Excel MISA 13 cột nghiệp vụ nguyên bản và cổng kiểm tra tự động GitHub Actions CI.
- **Kết quả (Result):**
  - Vận hành ổn định trên môi trường CPU hạn chế với bộ nhớ khả dụng <1GB (theo benchmark lịch sử v2.0.1 chịu tải 50 tài liệu liên tiếp).
  - Kiểm chứng **325 pytest passed trên local, 3 test metadata DB thật deselected**, gồm hai test suy luận với checkpoint sạch; **23/23 Node JS tests passed**, evaluator `n=10` XML và Golden E2E PASS. CI có thể skip test checkpoint khi không có trọng số untracked; trọng số hỏng/NaN phải fail. Không suy diễn số test thành độ chính xác hóa đơn thật hay độ tin cậy vận hành live.
  - Ngăn chặn xuất nhầm chứng từ chưa duyệt nhờ khóa kiểm toán nguyên tử (`PRECHECK_FAILED`) và nhật ký `REVIEW_APPROVE`.

---

## 📜 GIẤY PHÉP & BẢN QUYỀN
Dự án được phát triển theo giấy phép nội bộ phục vụ mục đích nghiên cứu, ứng dụng kỹ thuật AI chuyên sâu và kiểm toán tài chính tuân thủ pháp luật Việt Nam.
