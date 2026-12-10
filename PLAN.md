# PLAN.md — Kế hoạch Triển khai Master & Trạng thái Thực tế (Master Plan)

Tài liệu này xác định các cột mốc chiến lược, danh mục công việc đã nghiệm thu, kết quả đo lường KPI thực tế và các phase hành động tiếp theo.

### Cập nhật nghiệm thu checkpoint FP32 — 09/12/2026

- [x] Chuẩn bị bản vá local cho KCT/confidence, bbox, vùng bảng/header nhiều dòng và phân biệt MST người mua/người bán; replay FP32 thật + OCR capture cho ảnh văn phòng phẩm đã đủ header và dòng hàng. QA sau sửa cuối: 325 passed, 3 deselected; Node 23/23; app import + ba evaluator PASS.
- [x] Operator đã duyệt và push đúng 8 tệp: main `59906213`, Vercel deploy thành công, CI PASS. HF `24e4e1b4` thay đúng ba source, giữ model/config; chạy lại đúng 5 ID gốc, 5/5 job done, không tạo thêm document.
- [x] Operator đã cho phép soft-delete riêng `doc_2e0b90d21ce6`; đã kiểm chứng bản sao ở Thùng rác, giữ nguyên cả 5 ID gốc và SHA-256 tệp Supabase.
- [x] Luồng ảnh văn phòng phẩm → Review/Audit → MISA13 trên live: cùng ID gốc `doc_a197e03d8955`, tạo v5 sau khi loại bản trùng; duyệt admin có audit gắn đúng v5, precheck can_export=true/0 FAIL, batch `exp_4fddc5706367`. File tải thật đủ 13 cột, 3 thùng × 1M, net 3M/VAT 300k, tài khoản 6422;111. Không dùng XML thay thế bằng chứng ảnh.
- [ ] P1 validation lifecycle: đổi kết quả đối soát DUP_EXACT→DUP_NEAR còn giữ FAIL cũ theo rule_id. V5 tái trích xuất đã phục hồi luồng hợp lệ và giữ v4 lịch sử; chưa coi lỗi code này đã được sửa. Cần regression cho thay thế nguyên nhóm rule trong giao dịch.
- [x] Checkpoint SHA-256 `e2234d46…f400`: 216 parameter tensors + 1 buffer hữu hạn, tương thích transformers 4.36.2; 2 test suy luận/sliding-window PASS. Mốc kiểm tra trước bản vá: 318 passed, 3 test metadata DB thật deselected; Node 23/23; ba evaluator PASS. Python 3.10.11, CPU 2 luồng, DB tạm. Mốc sau bản vá là 325 passed như trên.
- [x] Triển khai model-only từ gói PowerShell lên HF Worker revision `e7ee6443`; bật `layoutlmv3`, health 200/image_ready=true. Không đưa models lên GitHub main, không đổi code Worker hay secret.
- [x] Năm ảnh tổng hợp qua upload-complete (storage dedup) → ZeroGPU → callback → PostgreSQL: 5/5 job done, engine `layoutlmv3_local`; đối chiếu manifest thực tế. Giữ năm bản ghi cũ và năm lượt mới, tháng 11 đủ 13 chứng từ, can_close=false.
- [x] Kiểm tra cổng xuất ảnh: can_export=false; POST 400 PRECHECK_FAILED. XML đối chứng được duyệt có audit và xuất/download MISA 13 cột đúng số liệu; không coi đây là nghiệm thu ảnh.
- [ ] Nghiệm thu đủ 5 ảnh / nhiều NCC: dù một ảnh đã hoàn tất live, 4 ảnh còn thiếu MST người bán, sai/thiếu mô tả và đơn vị, VAT/dòng tiền bất thường hoặc tách sai dòng hàng. Giữ needs_review và cổng chặn xuất; không thăng trạng thái live accepted toàn Golden Flow. Checklist tháng 11 sau xóa mềm: 12 chứng từ, can_close=false, kỳ mở.
- [ ] Vòng cải tiến kế tiếp: phân tích OCR/bbox/label, bổ sung vendor/layout holdout và bảng nhiều dòng/KCT/ảnh chụp; fine-tune trên Kaggle khi cần, đánh giá riêng trên dữ liệu thật khử định danh. Checkpoint sạch không chứng minh tổng quát hóa ngoài 11 layout đã học.

Chi tiết job/extraction IDs, số đo và giới hạn: [LIVE_ACCEPTANCE_REPORT.md](docs/workspace/LIVE_ACCEPTANCE_REPORT.md).

> **Trạng thái 1 nguồn duy nhất (v3.0 Focused Scope)**: `v2.0.1` local baseline · `v3.0` Cloud Split (`deployed` trên Vercel + Supabase + HF ZeroGPU Worker FP32 `24e4e1b4`; nghiệm thu live `a07363c3` đạt **GO có điều kiện (`CONDITIONAL GO`)** cho luồng văn phòng phẩm → MISA 13 cột, 4 ảnh còn lại theo dõi tiếp tại [LIVE_ACCEPTANCE_REPORT.md](docs/workspace/LIVE_ACCEPTANCE_REPORT.md)). Phạm vi sản phẩm khóa chặt vào **Golden Flow** (*Hóa đơn GTGT XML TT78/PDF/ảnh + sao kê ngân hàng → trích xuất → Rule Pack 2026 → kế toán duyệt → đối soát → xuất MISA SME.NET 2024 / bảng kê mua vào*); các nhóm chứng từ mở rộng v2 là *legacy / ngoài MVP*. Bộ smoke-test tổng hợp tái lập (`n=10` XML + isolated E2E): [`data/samples/golden_test_set/`](data/samples/golden_test_set/README.md) (`python scripts/eval_golden_xml.py`, `python scripts/eval_golden_e2e.py`). Lộ trình mở rộng P0–P2.3 (ADR-040), thẩm định KIE GCN (ADR-042) và Read-Only Agentic Audit Copilot (ADR-043) xem tại [Master Plan mục 8](docs/workspace/MASTER_PLAN_2026_2027.md#8-product--ai-engineering-roadmap-2027-accounting-firm-multi-workspace--p0p23-offline-mock-verified).

---

## 1. CÁC CỘT MỐC CHIẾN LƯỢC (MILESTONES SUMMARY)

```mermaid
gantt
    title Lộ trình Triển khai Master VNExtract
    dateFormat  YYYY-MM-DD
    section Giao diện & Không gian
    M1: UI Bento macOS & File Explorer  :done, 2026-11-15, 2026-11-19
    M2: Context Lock & Đa Workspace     :done, 2026-11-19, 2026-11-20
    section Pipeline & Xử lý
    M3: Job Queue SQLite & Pipeline     :done, 2026-11-20, 2026-11-20
    M4: Split-View Inspector & Duyệt    :done, 2026-11-20, 2026-11-20
    section Tuân thủ & Xuất khẩu
    M5: Đối soát 3 Lớp & Sao kê         :done, 2026-11-20, 2026-11-20
    M6: Export Center MISA 13 Cột       :done, 2026-11-20, 2026-11-20
    section Trí tuệ & Vận hành
    M7: RAG 2 Đường & Dashboard         :done, 2026-11-20, 2026-11-20
    M8: Đóng gói QA & Đồng bộ Tài liệu  :done, 2026-11-20, 2026-11-20
    M9: All-in-One Model & Kaggle Train :done, 2026-11-21, 2026-11-23
    M10: Phase 2 Hardening & CV Delivery:done, 2026-11-23, 2026-11-24
```

---

## 2. BẢNG CHECKLIST CHI TIẾT THEO CÁC PROMPT (0 ĐẾN 9)

- [x] **Prompt 0: Context Lock & Governance**:
  - [x] Khởi tạo `AGENTS.md`, các ràng buộc phần cứng CPU Core i3, RAM 8GB, 1 inference lock worker.
  - [x] Khởi tạo `docs/workspace/DECISIONS.md` ghi nhận các quyết định kiến trúc (ADR-001 đến ADR-013).
  - [x] Thiết lập lệnh kiểm tra tính toàn vẹn: `python -c "import app; print('App integrity verified!')"`.

- [x] **Prompt 1: Data Layer & Auth**:
  - [x] SQLite WAL với 29 bảng sau migrations `0001`–`0012`. FTS5 được khởi tạo theo yêu cầu.
  - [x] Hệ thống tài khoản, mật khẩu băm, quản lý phiên và phân quyền RBAC 6 roles (`director`, `admin`, `chief`, `auditor`, `accountant`, `viewer`).
  - [x] Tenant Isolation bắt buộc qua `workspace_id = ?`.

- [x] **Prompt 2: Workspace Explorer**:
  - [x] Trang danh sách và chuyển đổi Workspace nhanh (`/workspaces`).
  - [x] Cây thư mục phân cấp cha - con động (chống vòng lặp, xóa mềm vào thùng rác).
  - [x] Upload kéo thả đa tệp (PDF, ảnh, bảng tính, docx) kèm content-addressable storage và chống trùng SHA256.

- [x] **Prompt 3: Job Queue & Pipeline**:
  - [x] Hàng đợi SQLite WAL (`pending` $\rightarrow$ `processing` $\rightarrow$ `done`/`failed`) tự phục hồi khi crash.
  - [x] Khóa tài nguyên `inference_lock` đảm bảo 1 worker chạy đồng thời, clamp luồng CPU (`torch.set_num_threads(2)`).
  - [x] Bộ phân loại PyMuPDF và Orchestrator điều phối BaseExtractor, chuẩn hóa `_safe_cast_to_numeric` và Rule Engine.

- [x] **Prompt 4: Split-View Inspector & Review**:
  - [x] Giao diện Split-View chia đôi: Canvas xem tài liệu (zoom, xoay, phân trang) + Form dữ liệu cấu trúc.
  - [x] Hiệu ứng Focus Pulse liên kết trường dữ liệu với bounding box trực quan trên ảnh.
  - [x] Khóa lạc quan (Optimistic Locking) chống xung đột đồng thời (`new_version`, HTTP 409 khi conflict).
  - [x] Chỉnh sửa dòng hàng, tự động tính lại tổng tiền, lưu trữ `review_history` và phân quyền duyệt.

- [x] **Prompt 5: Reconciliation Engine**:
  - [x] Lớp 1 có kiểm tra toán học, MST và cảnh báo legacy. Thay thế logic ngưỡng cố định theo ADR-030 là hạng mục mở.
  - [x] Lớp 2 (Trùng lặp): So khớp chính xác SHA256 và Near-duplicate $\pm 5\%$.
  - [x] Lớp 3 nhập và đề xuất ghép sao kê. Xác minh phương thức/bằng chứng trước khi gỡ cảnh báo là hạng mục ADR-030.

- [x] **Prompt 6: Export Center**:
  - [x] Xuất MISA SME.NET 2024 chuẩn 13 cột nghiệp vụ bằng `openpyxl` với kiểu số thực tế.
  - [x] Xuất Bảng kê mua vào chịu thuế GTGT và tệp CSV.
  - [x] Chặn hoặc cảnh báo xuất hóa đơn FAIL hoặc chưa được phê duyệt.
  - [x] Quản lý lô xuất `export_batches` và tải lại tệp xuất cũ.

- [x] **Prompt 7: RAG Copilot 2 Đường**:
  - [x] Knowledge Base đa workspace, chunker ngữ cảnh theo cấu trúc hóa đơn và đoạn văn bản.
  - [x] Kiến trúc 2 đường (Dual-Path Router): Tuyến tính toán số liệu bằng SQL Analytics Tool chính xác 100%; Tuyến quy chế bằng Vector Store SQLite + `multilingual-e5-small`.
  - [x] Drawer chat tương tác ngay trong màn hình Inspector với trích dẫn bấm được (Focus Pulse Citation).

- [x] **Prompt 8: Dashboard & Hardening & QA**:
  - [x] Executive Dashboard hiển thị biểu đồ Chart.js: chi phí theo tháng, top 10 nhà cung cấp, tỷ lệ tuân thủ thuế.
  - [x] Định dạng tiền tệ an toàn qua filter `| safe_currency`.
  - [x] Bộ test tự động `pytest tests/ -v`: 100% test cases xanh.
  - [x] Kịch bản sao lưu `scripts/backup.py` (hỗ trợ kiểm tra phục hồi) và kịch bản giám sát `scripts/healthcheck.py`.

- [x] **Prompt 9: LayoutLMv3 All-in-One Model Pipeline & Kaggle Deep Training (FORMAL GO 95/100)**:
  - [x] Hợp nhất 3 mô hình (Header, Table, Footer) thành All-in-One Model với 49 nhãn canonical BIO.
  - [x] Bộ dữ liệu không rò rỉ: 3.200 files (3.197 ảnh), Train/Val 2.034/360 mẫu, Unseen Test 803 mẫu (Zero Template Leakage 0.00%).
  - [x] Đồng bộ Schema Migration: Bổ sung trạng thái `exported` vào `0001_core_explorer.sql`, test suite đạt 17/17 passed trên fresh clone.
  - [x] Khóa bảo vệ Production: `RuntimeError` khi thiếu weights OCR native ngoài môi trường test.
  - [x] Đo đạc RAM runtime thực nghiệm trên Intel Core i3: Peak RSS $1.612 - 1.634\text{ MB} \le 2048\text{ MB}$ (chuẩn PRD Table 23), tiết kiệm $> 800\text{ MB}$ RAM so với 3 models cũ.
  - [x] Codex Agent thẩm định độc lập và chính thức ký duyệt **Readiness Score: 95/100 — FORMAL GO** cho lượt huấn luyện trên Kaggle T4 GPU.

- [x] **Prompt 10: Phase 2 Production Hardening, Zero-Trust Safety & CV Packaging (2026-11-24)**:
  - [x] Sửa lỗi tokenizer subword `tok.tokenize(w)` cho sliding window trong `app.py` và bổ sung `test_all_in_one_sliding_window.py`.
  - [x] Thiết lập migration `0007_semantic_audit.sql` hỗ trợ `confidence_summary`, `semantic_audit`, và các trường kiểm soát phiên bản đã duyệt.
  - [x] Runtime cũ đã tách một số nhãn căn cứ theo ngày. Việc chọn ngưỡng và điều kiện chứng từ theo ngày, kỳ và loại thuế thuộc Rule Pack 2026.
  - [x] Cơ chế RAM Guard cho Qwen 2.5 1.5B GGUF: Tự động fallback sang Rule-based khi RAM khả dụng <1.2GB.
  - [x] Khóa an toàn xuất khẩu Zero-Trust: Khóa trạng thái `draft`, chỉ cho phép `chief`, `admin`, `director` duyệt; kiểm tra nguyên tử trong giao dịch SQL.
  - [x] Giao diện Split-View hiển thị nhãn tin cậy 3 cấp (Đỏ/Vàng/Xanh) và thẻ tư vấn pháp lý thuế có dẫn chứng văn bản.
  - [x] Nạp kịch bản dữ liệu demo thực tế (`scripts/seed_demo.py`) và chụp ảnh kiểm định E2E vào `docs/screenshots/`.
  - [x] Đạt 100% test suite regression và đóng gói hồ sơ dự án / CV Highlights theo chuẩn STAR.

- [x] **Prompt 11: VNExtract Enterprise Multi-Document, Full-Width Slide-Over UI, Google-Drive Folders & HF Spaces Deploy (2026-11-26)**:
  - [x] Nâng cấp nền tảng **VNExtract**: hỗ trợ 7 nhóm chứng từ doanh nghiệp (Hóa đơn GTGT/Bán hàng/XML TT78, Hợp đồng/Báo giá, Báo cáo Tài chính B01/B02/B03-DN, Ngân hàng/UNC, Kho & Thu Chi, Thuế TNCN & Lương, Tài liệu nội bộ & Bảng kê Excel) với Tag màu và API ghi đè Tag `PATCH /category`.
  - [x] Báo cáo Data Analyst bằng văn xuôi tiếng Việt (`src/rag/financial_analyst.py`), cách ly hoàn toàn `docx_knowledge` khỏi kiểm toán hóa đơn & nạp RAG từ văn bản thật (ADR-026).
  - [x] Nâng cấp Explorer thành bảng Full-Width zero-overflow + Hover Actions + Slide-Over Preview Drawer, 4 thẻ KPI chỉ đếm số lượng chứng từ.
  - [x] Hợp nhất cây thư mục theo mô hình Google Drive (`Tất cả tài liệu` + `Thư mục con` trong khối `Hồ sơ tài liệu`), bộ đếm đệ quy & live badge sync, bỏ tạo sẵn 2 thư mục trống gây nhầm lẫn và chuẩn hóa RBAC `accountant` theo `AGENTS.md` (ADR-028).
  - [x] Đóng gói Production cho Hugging Face Spaces miễn phí (`Dockerfile`, `requirements-prod.txt`, `ProxyFix`, `deploy/HF_DEPLOY_GUIDE.md`, ADR-027); kiểm chứng toàn bộ bộ test tự động 100% xanh.
  - [x] Bổ sung đường deploy Gradio SDK + ZeroGPU giữ nguyên Flask modular monolith (`deploy/hf_space_app.py`, `deploy/requirements-zerogpu.txt`, `deploy/prepare_hf_deploy.ps1`, ADR-035); ZeroGPU Space phải chọn hardware thủ công trong Settings.

- [x] **Prompt 12: MVP 1 — Regulation-Aware Rule Pack 2026 (ADR-030) & Đồng bộ Sprint Tuân thủ (2026-11-27)**:
  - [x] Xây dựng nguồn chân lý duy nhất `src/rules/rule_pack.py` (không chồng lấn hiệu lực) cho GTGT (20tr TT 219 `< 01/07/2025`, 5tr Luật 48/2024 & NĐ 181/2025 `>= 01/07/2025`, theo dõi trả chậm NĐ 144/2026 `>= 20/06/2026`), TNDN (NĐ 320/2025 & TT 20/2026 `>= 15/12/2025`), HĐĐT (NĐ 123/70 `< 01/07/2026`, Luật 108/NĐ 254/TT 91 `>= 01/07/2026`), tách bạch `KCT` khỏi `0%` & `MISSING_DATA`, và chuyển `NEEDS_REVIEW` khi thiếu/sai định dạng ngày.
  - [x] Tích hợp Rule Pack vào `orchestrator.py`, `semantic_verifier.py`, `internal_checks.py`, `bank_matcher.py` (loại trừ nộp tiền mặt vào TK bên bán, kiểm tra đủ tiền, đồng bộ `match_manual`/`unmatch` với bảng `validations`), `blueprints/reconcile.py`, RAG (`financial_analyst.py`, `chunker.py`, `router.py`, `analytics_tools.py`, `copilot_engine.py`, `embedder.py`) và giao diện (`exports.html`, `reconcile.html`, `rag.html`, `base.html`, `results_multi.html`, `tab_manager.js`).
  - [x] Gỡ bỏ 100% nhãn `01-2/GTGT` (TT 80/2021 thủy điện) trên 3 luồng xuất VAT (`vat_report.py`, `vat_report_exporter.py`, `misa_exporter.py`, `export_service.py`, `app.py`), đổi sang **Bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ** và khấu trừ thuế theo kết quả Rule Pack.
  - [x] Lượt tích hợp trước có 79 test đạt. Lượt kiểm toán độc lập 27/11 đạt 88 test, với 9 ca hồi quy mới và kiểm tra API liên tenant trên dữ liệu tạm. [Biên bản](docs/workspace/MASTER_PLAN_2026_2027.md#6-kiểm-toán-độc-lập-mvp-1--27112026).

- [x] **Prompt 13: MVP 2A — SP27AI28 Workslop Guard Core (ADR-031, 2026-11-27)**:
  - [x] Tạo `migrations/0009_workslop_guard.sql` (25 bảng SQLite WAL tổng cộng): `evidence_units`, `verification_runs`, `document_claims`, `claim_evidences` với khóa ngoại composite `(workspace_id, id)` `ON DELETE CASCADE` và chỉ mục SQLite FTS5 (`evidence_units_fts` kèm fallback lexical).
  - [x] Xây dựng lõi `src/verification/` (`evidence_store.py`, `claim_extractor.py`, `numeric_table_checker.py`, `workslop_service.py`): chuẩn hóa locator Ảnh BBox / PDF / DOCX / Excel, trích xuất atomic claim kèm Unicode span, kiểm tra số & bảng (`%` vs điểm phần trăm `pp`, `VND` vs `USD`, lệch dấu, lệch kỳ, xung đột nguồn -> `Unverified`), chốt `reference_manifest_json` + idempotency.
  - [x] Đăng ký năm endpoint có RBAC và tenant isolation. Review và `audit_log` ghi trong cùng giao dịch. Suite Workslop Guard có 25 ca, gồm cascade FTS5, fallback từ vựng, khóa phiên bản, lỗi số và dữ liệu đầu vào API. Benchmark Fast Offline xác nhận từng claim (7 Supported, 2 Contradicted, 1 Unverified) và đo RSS theo mẫu 5 ms.

- [x] **Prompt 14: MVP 2B — Split-View Inspector UI, Multi-Source Navigation & WorkplaceFactBench-VN mini (2026-11-28)**:
  - [x] Tích hợp bảng điều khiển Workslop Guard vào `inference/web_app/templates/workspaces/inspector.html`, `static/js/inspector.js`, `static/css/design_system.css` và module `static/js/evidence_navigation.js` (`WorkslopNav`): 3 verdict badges, claim triage (`confirmed`/`needs_edit`/`dismissed`/`pending`), banner phiên bản đã khóa, chuyển đổi PDF 1-based -> `/preview?page=` 0-based (`X-Total-Pages`), Focus Pulse BBox `0..1000`, điều hướng ô bảng (`table_1` & `line_items`), chuyển đổi offset Unicode code point -> UTF-16 (hỗ trợ non-BMP emoji), Excerpt Fallback Card thoát HTML an toàn và hỗ trợ `prefers-reduced-motion`.
  - [x] Tạo bộ benchmark `data/benchmarks/workplace_factbench_vn_mini/` (`ANNOTATION_GUIDE.md`, `scenarios.jsonl`, `manifest.json` với `source_family` disjoint giữa `dev` và `test`, 12 kịch bản / 39 claims) và CLI `scripts/eval_workplace_factbench.py` chạy Fast Offline BM25 trên SQLite tạm cô lập.
  - [x] Đối chiếu RQ1 (`overall_accuracy = 0.948718`, `Macro-F1 = 0.947531`, `localization_accuracy = 1.0`) và RQ2 Ngày 7 (all, `mean = 11.929 ms`, `p95 = 16.926 ms`, `peak_rss = 179.91 MiB`) tại [báo cáo FactBench mini](docs/workspace/WORKPLACE_FACTBENCH_MINI_REPORT.md).

- [x] **Prompt 15: MVP 3 — Đối soát Ba Bên (3-Way Match: PO/Hợp đồng ↔ Hóa đơn ↔ Phân bổ Thanh toán, ADR-032, 2026-11-28)**:
  - [x] Tạo `migrations/0011_three_way_match.sql` & `0012_three_way_integrity.sql` (29 bảng SQLite WAL tổng cộng): bổ sung `match_runs`, `match_links`, `payment_allocations` song song bảng `reconciliations` cũ với khóa ngoại composite `(workspace_id, id)` `ON DELETE CASCADE`, trigger chặn cross-tenant sao kê, lưu `source_version` và trạng thái độc lập (`candidate/partial/matched/conflict/reviewed/voided`).
  - [x] Xây dựng `src/reconcile/three_way_matcher.py`: hỗ trợ ghép `1 PO -> N Hóa đơn`, `1 Sao kê/UNC -> N Hóa đơn` (trả gộp) và `M Thanh toán -> 1 Hóa đơn` (trả từng phần), chặn phân bổ vượt mức/dùng trùng qua SQLite `BEGIN IMMEDIATE`, cảnh báo 2 giao dịch cùng số tiền (`AMBIGUOUS_DUPLICATE_AMOUNT`) & loại trừ nộp tiền mặt trực tiếp vào TK bên bán, ghi `audit_log` cùng giao dịch.
  - [x] Tích hợp vào `src/rules/rule_pack.py` (chỉ cộng dồn phân bổ `is_reviewed = 1` không phải nộp tiền mặt, kiểm tra phiên bản/tình trạng nguồn và điều khoản trả chậm PO), mở API 3-Way Match (`auditor+`, `viewer` chỉ đọc) trong `inference/web_app/blueprints/reconcile.py`, giao diện tab **Đối soát 3 Bên** trong `templates/reconcile.html` (chống XSS event/textContent) và bộ kiểm thử `tests/test_three_way_match.py`.

- [x] **Prompt 16: Mở rộng Thực nghiệm Khóa luận SP27AI28 — 120 Kịch bản, Ablation RQ1/RQ2 & Kaggle GPU Notebook (2026-11-29)**:
  - [x] Tạo bộ benchmark `data/benchmarks/workplace_factbench_vn/` (`120` kịch bản: `36 dev` / `84 test`, `480` claims qua 4 miền, `source_family` disjoint, SHA-256 `d526094b...`) giữ nguyên tập `mini` cho E2E regression.
  - [x] Mở rộng `scripts/eval_workplace_factbench.py` hỗ trợ `--ablation full|no_unit_norm|no_table_align`, `--retrieval bm25|native_rrf` (Native 384D Dense Projector offline), `--bootstrap 1000`, `doc_level_f1`, `error_breakdown` và `ambiguous_nli_candidate_rate`.
  - [x] Tái lập trên Core i3 và sửa parser `pp`/mã thực thể. Macro-F1 trên 84 kịch bản test là `1.000000` cho BM25 full, `0.777778` cho `no_unit_norm` và `0.133333` cho `no_table_align`. E5-RRF chạy thật trên 84/84 kịch bản, đạt `1.000000`. Nhánh Selective NLI tạo một verdict sai, đạt `0.996765`. Chi tiết CI, độ trễ và RSS ở [báo cáo 120 kịch bản](docs/workspace/WORKPLACE_FACTBENCH_120_REPORT.md).
  - [x] Đồng bộ [notebook tái lập CPU](kaggle/kaggle-eval-sp27ai28.ipynb) với evaluator CLI và kiểm thử hồi quy.
  - [x] **Tập khóa mới Blind Held-Out v2.2 `data/benchmarks/workplace_factbench_vn_heldout/` (`40` `template_id` hoàn toàn độc lập: `10 dev` / `30 test`, `120` claims qua `7` miền, `entities_bbox` chuẩn PDF, `CONFLICTING_EVIDENCE` theo ADR-031, static locator-schema assertions, `seed = 202611295`, SHA-256 `f124f521...`, khóa tại Freeze Commit `0509291` trên verifier `c38b019`)**: BM25 full `test` đạt Macro-F1 `0.516050` (`4.613 ms`, `32.69 MiB` RSS, Precision `1.000000`, `Loc = 1.000000`, `CONFLICTING_EVIDENCE: 4/4`), `no_unit_norm` `0.445988`, `no_table_align` `0.591795` (Precision `Contradicted = 0.875`), E5-RRF `0.516050`, E5-RRF + Selective NLI `0.490854` (`Δ = -0.025196`, CI ghép cặp `[-0.113021, 0.067960]`, `doc_f1` `0.684211`, `1,868.75 MiB` RSS). Xem [báo cáo tập khóa mới](docs/workspace/WORKPLACE_FACTBENCH_HELDOUT_REPORT.md). Pilot RQ3 người dùng đã dừng theo ADR-034; kết quả này chỉ báo cáo benchmark kỹ thuật.

- [x] **Prompt 17: VNExtract v3 Stage 1 — Dual-Backend DB Adapter, Schema PostgreSQL 29 bảng & Đồng bộ toàn bộ Tài liệu (ADR-039, 2026-12-02)**:
  - [x] Xây dựng Dual-Backend DB Adapter trong `src/database.py` (tự động chuyển SQLite WAL ↔ PostgreSQL/Supabase qua `DATABASE_URL`, `_HybridRow`, `translate_sql_for_postgres()`, `_PgCursorWrapper`/`_PgConnectionWrapper`, `begin_write_lock()`, `table_exists()`, chặn tạo `DB_DIR` khi chạy Postgres).
  - [x] Tạo migration PostgreSQL đầy đủ 29 bảng tại `migrations_pg/0001_v3_postgres_full.sql` (28 bảng domain + `schema_migrations`), khóa ngoại ghép `(workspace_id, id) ON DELETE CASCADE`, partial unique indexes cho `payment_allocations`, cột `evidence_units.search_tsv tsvector GENERATED ALWAYS AS (...) STORED` kèm index `USING GIN`, cùng PL/pgSQL trigger `fn_check_bank_tx_workspace()` và `fn_detach_match_run_links()` (`DEFERRABLE INITIALLY DEFERRED`).
  - [x] Port toàn bộ truy vấn đặc thù SQLite và kiểu dữ liệu Postgres trong `src/rules/rule_pack.py`, `src/verification/evidence_store.py` (`pg_tsvector`, `jsonb_array_elements`, `begin_write_lock`), `src/verification/workslop_service.py`, `src/reconcile/three_way_matcher.py`, `src/services/document_service.py`, `src/services/dashboard_service.py`, `src/rag/vector_store.py`, và chuẩn hóa `TIMESTAMPTZ` tại `src/services/auth_service.py` mà không làm thay đổi ngưỡng/chấm điểm Workslop Guard hay Rule Pack.
  - [x] Bổ sung bộ kiểm thử `tests/test_v3_postgres_compat.py` (9 unit/contract tests), tạo `deploy/V3_CLOUD_SPLIT_GUIDE.md`, nâng cấp `docs/workspace/DATA_MODEL.md` và đồng bộ toàn bộ tài liệu dự án.

- [x] **Prompt 18: VNExtract v3 Stage 2 — Supabase Storage Backend, Direct Signed Upload API & Frontend Integration (ADR-039, 2026-12-03)**:
  - [x] Nâng cấp `src/services/storage.py` hỗ trợ song song `local CAS` (mặc định) và `Supabase Storage REST` nhẹ bằng stdlib `urllib.request` khi bật `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`, lưu URI `supabase://<bucket>/<workspace_id>/<sha256[:2]>/<sha256>.<ext>` (hoặc `<ws>/exports/<filename>`), chống tràn bộ nhớ khi đọc (`max_bytes`) và bỏ qua `mkdir` trên filesystem chỉ đọc.
  - [x] Cập nhật `DocumentService`, `PipelineOrchestrator`, `WorkslopService`, `ExportService`, `blueprints/documents.py`, `blueprints/exports.py` với 3 endpoint Direct Signed Upload (`upload-config`, `upload-url` có `dedup_hit`, `upload-complete` kiểm tra SHA-256 + magic bytes/XXE/zip-bomb phía server và xóa rác an toàn), cùng `302` signed download (`Cache-Control: no-store`) cho `/file` & `/exports/*/download` và render trang PDF/ảnh `/preview?page=N`.
  - [x] Tạo `inference/web_app/static/js/direct_upload.js` tính SHA-256 trên trình duyệt qua Web Crypto và nối vào `base.html`, `explorer.html`, `explorer.js` (tự động fallback multipart khi chạy local).
  - [x] Bổ sung bộ kiểm thử offline `tests/test_v3_supabase_storage.py` (6 tests) và `tests/e2e_mvp2b/js_direct_upload.test.mjs` (4 tests); đóng dứt điểm điểm P2 câu chữ Stage 1 trên toàn bộ tài liệu.

- [x] **Prompt 19: VNExtract v3 Stage 3 — Stateless HF ZeroGPU AI Worker, Async `202` Dispatch & HMAC-SHA256 Callback (ADR-039, 2026-12-03)**:
  - [x] Tạo `src/jobs/remote_worker.py` (chuẩn stdlib: ký/xác thực `X-VNExtract-Timestamp` + `X-VNExtract-Signature` HMAC-SHA256 chống replay `±300s`, dispatch HTTP `202`, tải file streaming giới hạn `max_bytes`, chạy stateless runner Zero-DB & gửi callback).
  - [x] Tách `extract_stateless_bytes()` và `apply_remote_extraction_result()` trong `src/pipeline/orchestrator.py` để HF Worker không đụng DB trong khi Web App vẫn chạy đủ Rule Pack 2026, Semantic Verifier, Data Analyst và KB indexing.
  - [x] Đấu nối `PersistentJobQueue` (`src/jobs/queue.py`) tự tắt worker thread cục bộ và dispatch sang `AI_WORKER_URL` (fail-safe sang `failed` khi lỗi mạng), mở `/api/v1/jobs/<job_id>/callback` (bỏ qua auth session để kiểm tra HMAC + tenant + idempotent) và mount `/api/v1/worker/health` + `/api/v1/worker/extract` (`202`) trên `deploy/hf_space_app.py`.
  - [x] Bổ sung `tests/test_v3_remote_worker.py` (4 tests HMAC, dispatch fail-safe, callback idempotency & TT78 XML end-to-end).

- [x] **Prompt 20: VNExtract v3 Stage 4 — Vercel Lightweight Serverless Entrypoint, Auxiliary Cache Isolation & Cloud E2E Checklist (ADR-039, 2026-12-03)**:
  - [x] Tạo gói Vercel nhẹ không chứa PyTorch/Paddle/Transformers/NumPy (`api/index.py`, `vercel.json`, `.vercelignore`, `requirements-vercel.txt`).
  - [x] Cô lập `DuplicateDetector` (`src/services/duplicate_detector.py`) & `MSTLookupService` (`src/services/mst_lookup.py`) chuyển sang `/tmp` + fallback in-memory an toàn khi `VERCEL=1` / filesystem read-only; giữ nguyên 100% đường dẫn `data/` cục bộ.
  - [x] Guard `inference/__init__.py`, `inference/web_app/app.py` (`LOCAL_AI_AVAILABLE`, trả `503 LOCAL_AI_UNAVAILABLE` ở 5 route OCR cục bộ cũ, chuyển `Config.init_dirs()` & `PREVIEW_FOLDER` sang `/tmp` serverless-safe), hỗ trợ pure-Python fallback khi thiếu `numpy` trong `src/rag/embedder.py` & `vector_store.py`, và mở rộng `scripts/healthcheck.py` hỗ trợ `cloud_split` / PostgreSQL.
  - [x] Bổ sung `tests/test_v3_vercel_serverless.py` (4 tests gồm subprocess import-blocker chặn AI libs + `numpy`) và checklist live 3 tầng tại `deploy/V3_CLOUD_SPLIT_GUIDE.md`.

---

## 3. SỐ ĐO LỊCH SỬ CỤC BỘ (`v2.0.1`) & HIỆN TRẠNG KIỂM THỬ

> [!NOTE]
> Bảng dưới đây lưu lại số đo lịch sử trên môi trường cục bộ `v2.0.1` và trạng thái bộ kiểm thử offline hiện tại. Các con số lịch sử như `96.8%` F1, `3.75 ms`, `253.9 MB` **không** được dùng làm cam kết accuracy OCR tổng quát hay SLA production cho nhánh PDF/ảnh v3; kiểm chứng tái lập nhánh XML TT78 tổng hợp (`n=10`) chạy qua `python scripts/eval_golden_xml.py` và kiểm chứng service-level E2E trên SQLite cô lập qua `python scripts/eval_golden_e2e.py`.

| Chỉ số Đánh giá | Mục tiêu Lịch sử | Số đo Lịch sử / Offline Hiện tại | Ghi chú Giới hạn |
| :--- | :---: | :---: | :--- |
| **XML TT78 Parser + Rule Pack Fixture** | Tái lập deterministic | **`10/10` mẫu tổng hợp pass** (`scripts/eval_golden_xml.py`) + **4/4 check E2E** (`scripts/eval_golden_e2e.py`) | Không đại diện cho OCR PDF/ảnh hay upload UI |
| **Số đo OCR Lịch sử (`v2.0.1`)** | $\ge 95\%$ | `100%` critical field / `96.8%` F1 *(lịch sử cục bộ)* | Chưa có tập held-out PDF/ảnh thật |
| **Hiệu năng Cục bộ Lịch sử (`v2.0.1`)** | $\le 120$ s / $\le 2048$ MB | `3.75 ms` Rules / `< 1.5 s` Inference / `253.9 MB` Peak RAM | Số đo máy trạm cục bộ lịch sử |
| **Tỷ lệ Lỗi Hệ thống (500 Error)** | $0\%$ Unhandled | **$0\%$ (bắt qua error handler)** | Đạt chuẩn |
| **Khả năng Phục hồi sau Sự cố** | Tự động khôi phục | **$100\%$ job processing $\rightarrow$ pending** | Đạt chuẩn |
| **Kiểm thử Hồi quy Tự động** | Green | **`pytest` + `23 Node JS tests`** (`offline/mock verified`) | Không thay thế nghiệm thu live |

---

## 4. KẾ HOẠCH HÀNH ĐỘNG 5 PHASE (A ĐẾN E) — ĐÃ NGHIỆM THU HOÀN THÀNH

- [x] **Phase A: Drift & Security Verification** (✅ Đã nghiệm thu)
  - Xác minh cô lập Tenant (`workspace_id`), phân quyền RBAC và xử lý số an toàn `_safe_cast_to_numeric`.
  - Báo cáo chi tiết: [`docs/workspace/PHASE_A_REPORT.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/workspace/PHASE_A_REPORT.md).

- [x] **Phase B: Core Flow Verification** (✅ Đã nghiệm thu)
  - Xác minh toàn bộ luồng Ingestion $\rightarrow$ Queue $\rightarrow$ Extraction $\rightarrow$ Review $\rightarrow$ Optimistic Locking $\rightarrow$ Approval.
  - Báo cáo chi tiết: [`docs/workspace/PHASE_B_REPORT.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/workspace/PHASE_B_REPORT.md).

- [x] **Phase C: Reconcile + Export Verification** (✅ Đã nghiệm thu)
  - Xác minh đối soát 3 lớp, ghép sao kê ngân hàng và xuất tệp MISA SME 13 cột chuẩn.
  - Báo cáo chi tiết: [`docs/workspace/PHASE_C_REPORT.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/workspace/PHASE_C_REPORT.md).

- [x] **Phase D: RAG + Dashboard Verification** (✅ Đã nghiệm thu)
  - Xác minh RAG 2 đường (SQL Analytics + Vector Search) và Executive Dashboard Chart.js.
  - Báo cáo chi tiết: [`docs/workspace/PHASE_D_REPORT.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/workspace/PHASE_D_REPORT.md).

- [x] **Phase E: Hardening, Performance & Packaging Verification** (✅ Đã nghiệm thu)
  - Xác minh chống Zip-bomb, kịch bản backup, kịch bản healthcheck và benchmark hiệu năng.
  - Báo cáo chi tiết: [`docs/workspace/PHASE_E_REPORT.md`](file:///c:/Users/TanPhat/Documents/DEEPLEARNING/invoice_ocr/docs/workspace/PHASE_E_REPORT.md).

## 5. Master Plan 2026–2027 & Sprint Tăng tốc 7 ngày (27/11–03/12/2026)

- [x] MVP 1 tích hợp và vượt bốn cổng kỹ thuật sau sửa lỗi. Phán quyết **CONDITIONAL GO** cho sprint nghiên cứu. Chuẩn hóa nguồn bằng chứng, pilot dữ liệu được duyệt và đo tải đồng thời trước khi mở rộng sử dụng.
- [x] **MVP 2A (27/11/2026, CONDITIONAL GO sang MVP 2B)** — 113/113 test xanh, benchmark Fast Offline đúng 10/10 claim. Trên Core i3, yêu cầu E5-RRF bị chặn dưới 1.200 MiB RAM khả dụng và tiếp tục bằng BM25. Selective NLI hiện chỉ có trạng thái bỏ qua.
- [x] **MVP 2B & Blind Held-Out v2.2 (`afb4830`, GO)** — Inspector chuyển tài liệu và hiển thị ô bảng nguồn theo snapshot. FactBench mini gồm 12 kịch bản / 39 claims (`Macro-F1 = 0.947531`, `Peak RSS = 179.91 MiB`). Tập mở rộng 120 kịch bản đạt `Macro-F1 = 1.000000` (BM25 full). Tập khóa **Blind Held-Out v2.2** (`0509291` / `afb4830`, 40 template độc lập) đạt `Precision = 1.000000` và `Localization = 1.000000`, `19/19` Node DOM và `214+` pytest.
- [x] **MVP 3 (`c9f7f6a`, GO)** — 3-Way Match khóa số dư (`BEGIN IMMEDIATE`), nguồn và phiên bản; nối Rule Pack 2026 (`remaining_po_vnd` loại trừ `conflict`); `15/15` tests tại `tests/test_three_way_match.py`; migration `0012` giữ schema ở 29 bảng.
- [x] **Release `v2.0.1` (`4480779`, ADR-038)** — Pilot RQ3 đã được loại khỏi phạm vi theo ADR-034; các cổng phát hành dựa trên benchmark held-out, Docker/VPS persistent storage và QA sản phẩm.
- [x] **VNExtract v3 Cloud Split — Stages 1–3 (`v3.0-dev`, ADR-039)** — Hoàn tất **Stage 1** (`2425d18`), **Stage 2** (Codex **`GO`** tại `97fd235`), và **Stage 3** (`remote_worker.py` + async `202` dispatch + HMAC callback + FastAPI worker routes trên `deploy/hf_space_app.py`, Codex **`GO`** tại `41ca410`).
- [x] **VNExtract v3 Cloud Split — Stage 4 (`v3.0`, ADR-039 & ADR-042)** — Hoàn tất Vercel Lightweight Flask Entrypoint (`api/index.py`, `vercel.json`, `.vercelignore`, `requirements-vercel.txt`), cô lập 2 helper cache SQLite phụ (`/tmp` + in-memory fallback), guard `inference/__init__.py` + pure-Python embedder/vector fallback + `LOCAL_AI_AVAILABLE` (`503 LOCAL_AI_UNAVAILABLE`), cloud-aware `healthcheck.py`, nghiệm thu cloud live `59906213` / `a07363c3` + HF FP32 `24e4e1b4` (`CONDITIONAL GO`, GitHub CI PASS), và kiểm thử toàn bộ hiện hành **330 pytest chính + 2 sliding-window (`test_all_in_one_sliding_window.py` với checkpoint FP32 `e2234d46`) + 23 Node DOM E2E + 3 evaluators PASS**.

[Lịch theo tuần, Sprint tăng tốc 7 ngày và các tiêu chí nghiệm thu](docs/workspace/MASTER_PLAN_2026_2027.md).

---

## 6. Product & AI Engineering Roadmap 2027 (P0 / P1 / P2 — `offline/mock verified`)

Mục tiêu: Phát triển VNExtract thành nền tảng hỗ trợ kế toán **công ty dịch vụ kế toán** quản lý đa SME trên một kiến trúc thống nhất quanh chứng từ, giao dịch, bằng chứng, workflow duyệt và phân tích (`offline/mock verified` theo **ADR-040**, chi tiết tại [Master Plan mục 8](docs/workspace/MASTER_PLAN_2026_2027.md#8-product--ai-engineering-roadmap-2027-accounting-firm-multi-workspace--p0p23-offline-mock-verified)):

- [x] **P0 — Độ tin cậy Golden Flow, Eval OCR Synthetic & Evidence Contract (`implemented`, `offline/mock verified`)**: tách benchmark synthetic PDF đa layout (`scripts/eval_ocr_synthetic_holdout.py`, `n=30`, `overall_field_exact_match=0.9667`, `false_green_rate=0.0`); chuẩn hóa `FactEvidenceContract` (`src/verification/fact_contract.py`, `test_fact_contract.py`); Golden XML `n=10` + Golden E2E `4/4` + workflow `.github/workflows/ci.yml` (`git diff` & Linux CI ready; **chờ push chạy GitHub Ubuntu CI và bộ $\ge 30$ chứng từ thật đã khử định danh trước khi công bố chất lượng OCR thực tế**).
- [x] **P1 — Ba module sát Golden Flow (`Codex GO` — `offline/mock verified`)**: (1) **Bank Statement Parser** cứng hóa VCB/TCB/BIDV/MB + bằng chứng `EXCLUDED_CASH_DEPOSIT` (`bank_matcher.py`, `test_bank_parser_vn.py`); (2) **Duplicate Payment Detector** (`duplicates.py` + nối vào `validations` và chặn xuất `PRECHECK_FAILED`, `test_duplicate_payments.py`); (3) **Workspace CoA Suggester & Governed Feedback** (`migrations/0013` + `migrations_pg/0002`, server-side `chief+` RBAC, `COA_RULE_APPROVED` audit, API `/accounting-suggestion` & `/accounting-rules/approve`, `test_workspace_coa_suggester.py`, `test_p1_end_to_end_integration.py`).
- [x] **P2.1 — Period-Close Copilot, Monthly Spending & Telemetry Redaction (`Codex GO` — `offline/mock verified`)**: Dual-Migration `0014`/`0003`, dựng checklist trong serialized `begin_write_lock`, fail-closed `RULE_PACK_ERROR`, snapshot bất biến + idempotency + RBAC `chief+` close/reopen (`period_close_service.py`, `blueprints/period_close.py`), `DashboardService.get_approved_monthly_spending_breakdown` (chỉ tính `approved`/`exported`), và redaction telemetry (`src/utils/telemetry.py`, `test_period_close_and_telemetry.py` 9 passed).
- [x] **P2.2 + P2.3 & Read-Only Agentic Audit Copilot (`ADR-040`, `ADR-042`, `ADR-043`)**: Dual-Migration `0015`/`0004` (`37` bảng), **Expense Policy Checker** nội bộ tách khỏi Rule Pack 2026 (`expense_policy_service.py`, `MAX_SAFE_VND = 2**53 - 1`), **Purchase Quote Comparison** (`quote_comparator.py`, `QUOTE_PRICE_VARIANCE` & `ABSTAIN_NO_QUOTES`), nâng cấp `src/rag/*` + `blueprints/rag.py` (401 auth, SQL soft-delete guard, E5/Native threshold calibration, redact đệ quy mọi citation/title/LLM context, giữ chặt `document_id` scope `8c91c76a`, abstain `INSUFFICIENT_SOURCE_EVIDENCE`), thẩm định KIE GCN (`bf7ae0dd`, giữ LayoutLMv3 ADR-042), và **Read-Only Agentic Audit Copilot** (`src/rag/audit_agent.py`: đồ thị 5 bước `StateGraph` + `langgraph` tùy chọn / thuần Python fallback, zero-mutation `commit=False`, `/copilot/audit-investigate` + HITL `action_items` + `tool_trace`, `tests/test_agentic_audit_copilot.py`). *(Đã kiểm chứng cloud live một phần tới `a07363c3`; vẫn tiếp tục thu thập $\ge 30$ chứng từ SME thật và xử lý 4 ảnh còn lại trước `live accepted` toàn phần.)*
- **Ngoài phạm vi 2027**: Cash Flow Forecasting Dashboard & Budget Variance Explainer (chỉ mở khi có $\ge 6$ tháng dữ liệu thật), DocVQA/VLM fine-tuning và research track.

---

## 7. Kế hoạch Tiếp tục Fine-Tune OCR & Nâng cao Độ chính xác (Handoff / Resume Plan — Tạm ngưng từ 10/12/2026)

> **Mốc bàn giao hiện tại ([`cefecf31`](https://github.com/philipsgn/vn-invoice-extractor/commit/cefecf314626c074ec5166d5031761684a1663ee), 10/12/2026)**:
> - **Lớp 1 — Nền tảng Cloud Split, Kế toán, Bảo mật & Read-Only Agentic Audit Copilot (`ADR-043`)**: **GO** *(trong phạm vi kỹ thuật đã nghiệm thu)* — Vercel Production (`0a85b591`) + Supabase PostgreSQL 37 bảng + Supabase Storage + HF ZeroGPU Worker (`24e4e1b4`) `healthy`, 0 lỗi `prepared statement`, Zero DB Mutations BEFORE/AFTER PASS (`14 documents`, `27 extractions`, `1 accounting_period open`), Outsider 7/7 endpoint `403 FORBIDDEN`, Foreign-document 3/3 abstain, và luồng XML / văn phòng phẩm v5 → MISA 13 cột không hồi quy.
> - **Lớp 2 — OCR tổng quát trên ảnh chụp bất kỳ**: **CONDITIONAL GO** — Ảnh văn phòng phẩm (`doc_a197e03d8955` v5) đạt GO tới MISA 13 cột; 4 ảnh tổng hợp còn lại tiếp tục giữ `needs_review` do còn tồn đọng thiếu MST người bán (`02`, `03`), cắt mô tả/đơn vị (`03`), lệch VAT/thành tiền dòng hàng tiếp khách (`05`), và tách dòng/tên người bán ở ảnh nhăn/bóng đổ (`06`).

### 7.1. Lộ trình 4 bước Fine-Tune & Nâng cao Độ chính xác khi quay lại dự án

- [ ] **Bước 1 — Tiền xử lý hình học & ánh sáng (`inference/image_preprocessor.py`)**:
  - Bổ sung deskew (xoay thẳng góc nghiêng), khử bóng đổ / chuẩn hóa độ tương phản cục bộ (CLAHE / illumination normalization) và hiệu chỉnh phối cảnh 4 góc (tránh `minAreaRect` thô như phân tích tại [`docs/workspace/KIE_BENCHMARK_EVALUATION.md`](docs/workspace/KIE_BENCHMARK_EVALUATION.md)).
  - Chạy kiểm chứng A/B trên 5 ảnh tổng hợp (`01`–`06`) trước khi bắt đầu vòng retrain.

- [ ] **Bước 2 — Nâng cấp dữ liệu huấn luyện (Data-Centric, giải quyết Domain Shift 11 layouts)**:
  - Thu thập và khử định danh tối thiểu **$\ge 30$ hóa đơn GTGT SME thật** đa nhà phát hành (MISA, VNPT, Viettel, BKAV, FPT) bao gồm bảng nhiều dòng, thuế suất KCT / 0% / 8% / 10%, ảnh chụp nghiêng, nhăn và bóng đổ.
  - Phân tách tập **Vendor / Layout Holdout thật** (0 trùng lặp nhà cung cấp và template giữa train / validation / unseen test).
  - Gán nhãn chuẩn đủ **49 nhãn BIO canonical** (giữ kiến trúc LayoutLMv3 theo **ADR-042**), bổ sung mẫu khó cho các cặp dễ nhầm: `SELLER_TAX_CODE` vs `BUYER_TAX_CODE`, `ITEM_DESC` nhiều dòng, `ITEM_UNIT`, `ITEM_VAT_RATE` và `ITEM_TOTAL_AMOUNT`.

- [ ] **Bước 3 — Fine-Tune FP32 trên Kaggle GPU (`kaggle-train-all-in-one-layoutlmv3.ipynb`)**:
  - Tuyệt đối không train/fine-tune cục bộ trên máy Core i3 / 8GB RAM.
  - Giữ nguyên cấu hình an toàn số học đã kiểm chứng: **FP32**, gradient clipping `1.0`, fail-fast `NaN`/`Inf`, kiểm tra toàn bộ parameters, buffers và validation forward trước khi đóng gói và đẩy tùy chọn lên HF Model Hub bằng Kaggle Secrets.
  - Tinh chỉnh class-weight / loss cho nhóm `ITEM_*` & `SELLER_*`, đánh giá trực tiếp trên **Vendor / Layout Holdout thật** (không dùng tập synthetic để kết luận độ chính xác thực tế).

- [ ] **Bước 4 — Hậu xử lý bảng nhiều dòng, Hiệu chuẩn (Calibration) & Nghiệm thu Live**:
  - Cứng hóa `src/rules/column_table_extractor.py` và `src/rules/heuristic_anchor_refiner.py` cho mô tả hàng xuống dòng nhiều tầng và đối chiếu tổng dòng hàng với `net_amount` / `vat_amount`.
  - Hiệu chuẩn độ tin cậy (Temperature Scaling / Risk–Coverage) đạt mục tiêu `False-Green Rate <= 1.0%` và `ECE <= 0.08` trên holdout thật; giữ nguyên Zero-Trust Gate (`needs_review` + `PRECHECK_FAILED`) và Peak RSS $\le 2.048\text{ MB}$ trên 2 luồng CPU.
  - Triển khai checkpoint FP32 mới lên HF ZeroGPU Worker và chạy nghiệm thu E2E live trên cả 5 ảnh + tập chứng từ thật đã khử định danh.

### 7.2. Tiêu chí thăng hạng Lớp 2 (`CONDITIONAL GO` → `GO`)

- [ ] Có bộ benchmark $\ge 30$ chứng từ SME thật đã khử định danh tách riêng nhà cung cấp / template.
- [ ] Đạt mục tiêu hiệu chuẩn trên holdout thật (`False-Green Rate <= 1.0%`, `ECE <= 0.08`).
- [ ] Toàn bộ **5/5 ảnh mẫu** trích xuất đúng header, MST người bán/người mua, thuế suất KCT/VAT và đầy đủ từng dòng hàng.
- [ ] HF Worker FP32 mới cập nhật thành công và hoàn tất nghiệm thu live End-to-End tới MISA 13 cột trong [`docs/workspace/LIVE_ACCEPTANCE_REPORT.md`](docs/workspace/LIVE_ACCEPTANCE_REPORT.md).
