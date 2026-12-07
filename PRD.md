# Product Requirements Document (PRD) — VNExtract

> **Phiên bản & Trạng thái**: `v2.0.1` local baseline · `v3.0` Cloud Split (`implemented` & `offline/mock verified`; `deployed` lên môi trường cloud; `live accepted` đang theo dõi tách biệt).
> **Định vị v3**: Nền tảng hỗ trợ kế toán SME & công ty dịch vụ kế toán (Golden Flow: Hóa đơn GTGT XML TT78/PDF/ảnh + sao kê ngân hàng → trích xuất → Rule Pack 2026 → kế toán rà soát/duyệt → đối soát → xuất MISA SME.NET 2024 / bảng kê mua vào). Các nhóm chứng từ mở rộng khác (Hợp đồng, BCTC, Lương TNCN, Tài liệu nội bộ) là *legacy / ngoài phạm vi MVP*.

---

## 0. PHẠM VI THU HẸP TẬP TRUNG (v3.0 FOCUSED SCOPE — 2026-12-04)

- **Khách hàng mục tiêu đầu tiên (Primary ICP)**: **Công ty Dịch vụ Kế toán** quản lý đồng thời nhiều doanh nghiệp SME (`multi-workspace`, đa nhà cung cấp, chốt sổ định kỳ và xuất MISA hàng loạt); kế toán nội bộ SME là nhóm mở rộng cùng kiến trúc.
- **Golden Flow 4 bước (giảm tải thủ công tối đa)**:
  1. **Nạp hàng loạt**: Hóa đơn đầu vào (XML TT78 / PDF / Ảnh) + Sao kê ngân hàng (CSV/Excel).
  2. **AI bóc tách + Rule Pack 2026**: Tự động trích xuất dữ liệu, kiểm tra toán học, MST, trùng số và quy tắc thanh toán không dùng tiền mặt (ngưỡng 5 triệu từ 01/07/2025 / 20 triệu lịch sử).
  3. **Đối soát & Duyệt nhanh**: Khớp Hóa đơn ↔ Sao kê ngân hàng, kế toán chỉ soát lại các hóa đơn có cảnh báo Vàng/Đỏ trên Split-View Inspector.
  4. **Xuất khẩu 1 chạm**: Xuất **MISA SME.NET 2024** (13 cột) hoặc **Bảng kê hóa đơn mua vào**.
- **Thu gọn giao diện**: Thanh Sidebar mặc định chỉ hiển thị 3 loại chứng từ cốt lõi (`Hóa đơn GTGT & XML`, `Ngân hàng & UNC`, `Bảng kê Excel`); các nhóm phụ (Hợp đồng, Lương TNCN, BCTC, Tài liệu nội bộ) vẫn giữ nguyên API/Backend để mở rộng khi cần.

---

## 1. TẦM NHÌN SẢN PHẨM

**VNExtract** là Nền tảng trích xuất dữ liệu và kiểm chứng bằng chứng cho tài liệu doanh nghiệp Việt Nam vận hành cục bộ ưu tiên bảo mật (Local-first), giúp doanh nghiệp thu nhận mọi tài liệu kế toán hằng ngày (Hóa đơn PDF/PNG/JPG/XML, Hợp đồng, Báo giá, Ủy nhiệm chi, Sao kê ngân hàng, Phiếu thu/chi/nhập-xuất kho, Chứng từ thuế/lương), bóc tách dữ liệu có tọa độ kiểm chứng trực quan `[0..1000]`, xuất ra **báo cáo nhận định Data Analyst bằng ngôn ngữ tự nhiên dễ hiểu** và xuất khẩu chuẩn **MISA SME.NET 2024** / **bảng kê mua vào nội bộ** (tên đầu ra mục tiêu theo ADR-030). Khi cần thiết cho tài liệu phi cấu trúc phức tạp, quản trị viên có thể chủ động bật công tắc tăng cường **Hybrid AI Global** theo từng Workspace.

---

## 2. MỤC TIÊU VÀ THƯỚC ĐO HIỆU NĂNG (KPIS)

| Chỉ số | Nhánh đo | Kết quả tái lập hiện tại | Ghi chú |
| :--- | :--- | :---: | :--- |
| **Critical Field Exact-Match** (MST, Ngày, Số HĐ, Tổng tiền, VAT) | **XML TT78 deterministic** (`scripts/eval_golden_xml.py`) | **$100.0\%$** (`10/10` mẫu tổng hợp `golden_test_set_v2`, SHA-256 LF `1.0`) | Tách bạch hoàn toàn với OCR PDF/Ảnh |
| **Critical Field & Line-Item (OCR)** | **PDF / Ảnh scan** | `planned` (P0 synthetic holdout + cổng $\ge 30$ chứng từ thật) | Không suy diễn kết quả XML sang OCR |
| **Rule Pack 2026 Verdict Accuracy** | `evaluate_vat_input_non_cash` & `evaluate_vat_treatment` (`golden_test_set_v2`) | **$100.0\%$** (`10/10` kịch bản: `<20tr`, `<5tr`, `KCT`/`0%`, thiếu ngày, cash deposit, NĐ 144) | Cờ payment/trả chậm hiện gán từ manifest; tự trích xuất ở P0/P1 |
| **Golden Flow E2E (SQLite cô lập)** | `scripts/eval_golden_e2e.py` | **4/4 check PASS** (cộng dồn 6.6M, `PRECHECK_FAILED`, `REVIEW_APPROVE`, MISA 13 cột) | Seed từ XML đã parse; chưa gồm upload/OCR/UI |
| **Độ Ổn định Kỹ thuật (Error Rate)** | Flask API & Regression Suite | **$0\%$ Unhandled 500** | Bắt lỗi qua Error Handler kèm `request_id` |
| **Tính Toàn vẹn & Kiểm toán (Audit Trail)** | Duyệt & Pre-check Export | **Bắt buộc pre-check trước export** | Ghi nhận `audit_log` & `review_history` |

---

## 3. PERSONAS VÀ JOBS-TO-BE-DONE

1. **Kế toán viên (`accountant`)**:
   - *JTBD*: Kéo thả hàng loạt hóa đơn đầu vào, kiểm tra bảng tính trích xuất, chỉnh sửa sai sót nhanh và xuất tệp MISA.
2. **Kế toán trưởng / Kiểm toán viên (`chief` / `auditor`)**:
   - *JTBD*: Xem xét các hóa đơn có độ tự tin thấp hoặc vi phạm quy tắc thuế, đối soát với sao kê ngân hàng và phê duyệt/từ chối hóa đơn.
3. **Giám đốc / Chủ doanh nghiệp (`director`)**:
   - *JTBD*: Xem Executive Dashboard nắm bắt tổng chi phí, cơ cấu thuế GTGT, tình trạng tuân thủ thuế của nhà cung cấp mà không cần chờ báo cáo thủ công.
4. **Quản trị viên (`admin`)**:
   - *JTBD*: Quản lý Workspace, phân quyền nhân sự, kiểm soát sao lưu dữ liệu và giám sát tình trạng hệ thống.

---

## 4. MA TRẬN YÊU CẦU CHỨC NĂNG (FUNCTIONAL REQUIREMENTS)

### 4.1. Định danh, Xác thực & Phân quyền (Auth & RBAC)
- [x] **`FR-AUTH-01`**: Hệ thống xác thực người dùng cục bộ, lưu trữ mật khẩu băm an toàn qua PBKDF2/SHA256.
- [x] **`FR-AUTH-02`**: Ma trận phân quyền 6 cấp độ (`director`, `admin`, `chief`, `auditor`, `accountant`, `viewer`).
- [x] **`FR-AUTH-03`**: Cơ chế cô lập đa không gian làm việc (Multi-tenant Workspace Isolation) lọc bắt buộc theo `workspace_id`.

### 4.2. Quản lý Tài liệu & Không gian làm việc (Workspaces & Explorer)
- [x] **`FR-EXP-01`**: Trình duyệt tệp (File Explorer) dạng bảng Full-Width (`table-layout: fixed`, zero horizontal overflow) + Hover Actions + Slide-Over Preview Drawer, 4 thẻ KPI chỉ đếm số lượng chứng từ, và 7 nhóm Tag phân loại có màu riêng (hỗ trợ ghi đè Tag thủ công qua API).
- [x] **`FR-EXP-02`**: Cây thư mục phân cấp hợp nhất mô hình Google Drive (`Tất cả tài liệu` + cây thư mục con trong cùng khối `Hồ sơ tài liệu`, bộ đếm đệ quy đồng bộ live, chống di chuyển vòng lặp, xóa mềm khôi phục được, không tạo sẵn thư mục mặc định trống gây nhầm lẫn với Tag).
- [x] **`FR-EXP-03`**: Tải lên đa tệp kéo-thả (PDF scan, PDF digital, PNG, JPG, XML TT78, XLSX, XLS, CSV, DOCX) với chế độ mặc định tự động phân loại (`category_hint=auto`), hỗ trợ cả multipart cục bộ và Direct Signed Upload lên Supabase Storage (ADR-039 Stage 2).
- [x] **`FR-EXP-04`**: Chống trùng lặp tệp bằng mã hash SHA256 (tạo bản ghi tham chiếu khi tệp trùng trong cùng workspace; hỗ trợ `dedup_hit` không upload lại).
- [x] **`FR-EXP-05`**: Lưu trữ Dual-Backend Content-Addressable Storage (`local CAS` mặc định hoặc `supabase://` kèm kiểm tra SHA-256/magic bytes/XXE/zip-bomb phía server), chống Path Traversal.

### 4.3. Hàng đợi Xử lý & Pipeline Suy luận (Job Queue & Extraction)
- [x] **`FR-JOB-01`**: Hàng đợi tác vụ bất đồng bộ trên bảng `jobs` (tương thích Dual-Backend SQLite WAL & PostgreSQL), hỗ trợ retry và tự phục hồi khi crash (`processing` $\rightarrow$ `pending`).
- [x] **`FR-JOB-02`**: Cơ chế khóa suy luận phần cứng `inference_lock` đảm bảo duy nhất 1 worker AI chạy đồng thời trên CPU i3.
- [x] **`FR-JOB-03`**: Phân loại tài liệu tự động (Classifier) theo mật độ chữ PyMuPDF và phần mở rộng tệp.
- [x] **`FR-JOB-04`**: Tích hợp trừu tượng `BaseExtractor`, All-in-One model adapter (49 BIO tags), Excel parser và Docx handler.
- [x] **`FR-JOB-05`**: Chuẩn hóa dữ liệu tài chính qua `_safe_cast_to_numeric` (xử lý dấu chấm hàng nghìn kiểu Việt Nam).
- [x] **`FR-JOB-06`**: Kiểm tra toán học và cấu trúc MST (`RULE_MATH_001`, `RULE_MST_001`).
- [x] **`FR-JOB-07`**: Rule Pack 2026 (`src/rules/rule_pack.py`, ADR-030) chọn phiên bản theo thời điểm, tách GTGT/TNDN/HĐĐT, xử lý ngưỡng riêng (20M/5M), cộng dồn cùng ngày và kiểm tra chứng từ có hiệu lực.

### 4.4. Màn hình Soát xét & Phê duyệt (Split-View Inspector)
- [x] **`FR-REV-01`**: Màn hình Split-View chia đôi: Bên trái hiển thị tài liệu gốc (zoom, xoay 90°, phân trang), bên phải hiển thị form dữ liệu.
- [x] **`FR-REV-02`**: Hiệu ứng Focus Pulse liên kết trường dữ liệu với bounding box trực quan trên ảnh tài liệu.
- [x] **`FR-REV-03`**: Khóa lạc quan (Optimistic Locking) chống ghi đè đồng thời (trả về HTTP 409 khi version mismatch).
- [x] **`FR-REV-04`**: Chỉnh sửa linh hoạt: thêm, xóa, sửa dòng hàng, tự động tính lại tổng tiền an toàn và đánh giá lại Rule Engine.
- [x] **`FR-REV-05`**: Phê duyệt hoặc từ chối chứng từ có kèm lý do kiểm toán, giới hạn quyền duyệt cho `chief` và `director`.
- [x] **`FR-REV-06`**: Ghi nhận toàn vẹn lịch sử chỉnh sửa diff `{field, old, new, user_id, timestamp}` vào `review_history`.

### 4.5. Đối soát 3 Lớp Tuân thủ Thuế (Reconciliation Engine)
- [x] **`FR-REC-01`**: Lớp 1 kiểm tra nội tại và hiển thị cảnh báo theo bộ quy tắc hiện tại. Xem FR-JOB-07 cho điều kiện phát hành bộ quy tắc mới.
- [x] **`FR-REC-02`**: Lớp 2 (Trùng lặp): So khớp SHA256 chính xác (`seller_mst + invoice_no + date + total`) và Near-duplicate mờ ($\pm 5\%$ giá trị).
- [x] **`FR-REC-03`**: Lớp 3 (Sao kê ngân hàng): Nhập sao kê XLSX/CSV, tự động so khớp mờ theo số tiền, khoảng ngày và nội dung chuyển khoản.
- [x] **`FR-REC-04`**: Giao diện Ma trận đối soát trực quan, lọc trạng thái `MATCHED`, `SUGGESTED`, `UNMATCHED`, hỗ trợ ghép thủ công.

### 4.6. Trung tâm Xuất dữ liệu Kế toán (Export Center)
- [x] **`FR-EXP-06`**: Xuất khẩu định dạng MISA SME.NET 2024 chuẩn 13 cột nghiệp vụ (Ngày, Số HĐ, MST, Tên NCC, Mặt hàng, TK Nợ/Có, Tiền, VAT...).
- [x] **`FR-EXP-07`**: Có chức năng xuất bảng kê mua vào XLSX và CSV.
- [x] **`FR-EXP-10`**: Đồng bộ tên “Bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ” trên workbook, CSV, tên tệp và UI. Tệp hỗ trợ tổng hợp số liệu, không gắn mã phân bổ 01-2/GTGT.
- [x] **`FR-EXP-08`**: Kiểm soát chất lượng trước xuất: cảnh báo hoặc chặn cứng các hóa đơn chưa phê duyệt hoặc có trạng thái FAIL.
- [x] **`FR-EXP-09`**: Quản lý lịch sử lô xuất (`export_batches`), ngăn chặn xuất trùng lặp vô ý, hỗ trợ tải lại tệp xuất bất kỳ lúc nào.

### 4.7. Trợ lý Trí tuệ Nhân tạo & Tri thức (RAG Copilot)
- [x] **`FR-RAG-01`**: Quản lý Knowledge Base theo từng Workspace, lập chỉ mục tự động hóa đơn đã phê duyệt và quy định thuế (PDF/DOCX).
- [x] **`FR-RAG-02`**: Chunker ngữ cảnh: cắt đoạn theo cấu trúc hóa đơn (Header, Line items, Footer) kèm metadata phân cấp.
- [x] **`FR-RAG-03`**: Mô hình nhúng đa ngôn ngữ nhẹ chạy trên CPU (`multilingual-e5-small`) lưu trữ trong Vector Store SQLite.
- [x] **`FR-RAG-04`**: Kiến trúc RAG 2 đường (Dual-path Router):
  - Tuyến số liệu: Tự động chuyển thành SQL Analytics Tool truy vấn DB theo `workspace_id`, tránh suy diễn số tự do ngoài kết quả truy vấn (*workflow mở rộng ngoài Golden Flow*).
  - Tuyến quy chế: Tìm kiếm vector ngữ nghĩa kết hợp mô hình ngôn ngữ CPU phục vụ trích dẫn chính sách thuế.
- [x] **`FR-RAG-05`**: Giao diện Drawer Chat tương tác mượt mà trong màn hình Inspector, hỗ trợ trích dẫn bấm nhảy tới vị trí tài liệu.

### 4.8. Bảng điều khiển Quản trị & Vận hành (Dashboard & Operations)
- [x] **`FR-DASH-01`**: Executive Dashboard hiển thị biểu đồ Chart.js: Tổng chi phí theo tháng, tỷ lệ tuân thủ PASS/WARN/FAIL, Top 10 nhà cung cấp.
- [x] **`FR-DASH-02`**: Định dạng tiền tệ an toàn trên giao diện Jinja2 qua `| safe_currency`.
- [x] **`FR-DASH-03`**: Chặn các cuộc tấn công Zip-bomb, giả mạo đuôi tệp, chống tràn bộ đệm.
- [x] **`FR-DASH-04`**: Kịch bản sao lưu & khôi phục tự động `scripts/backup.py` sử dụng SQLite Online Backup API.
- [x] **`FR-DASH-05`**: Kịch bản kiểm tra sức khỏe hệ thống `scripts/healthcheck.py` giám sát 5 subsystem chủ chốt.

## 5. Lộ trình sản phẩm 2026–2027 (Trạng thái hiện tại)

1. ✅ **Regulation-Aware Rule Pack 2026 (MVP 1, ADR-030)** — Cùng một kết quả có căn cứ cho Inspector, đối soát, RAG và xuất bảng kê nội bộ.
2. ✅ **SP27AI28 Workslop Guard (MVP 2A/2B, ADR-031, GO `afb4830`)** — Tách claim trong báo cáo/báo giá, kiểm chứng số và ô bảng bằng tài liệu tham chiếu, hiển thị verdict và vị trí bằng chứng trên Inspector.
3. ✅ **3-Way Match (`implemented` & `offline/mock verified`, ADR-032, `c9f7f6a`)** — *Workflow kế toán liên quan khi có PO/hợp đồng (không thay thế Golden Flow hóa đơn–ngân hàng)*. Liên kết hóa đơn, hợp đồng/PO và chứng từ thanh toán; kiểm soát phân bổ `begin_write_lock` và audit trail.
4. ✅ **VNExtract v3 Cloud Split (`implemented` & `offline/mock verified`, ADR-039)** — Giữ nguyên `v2.0.1` local-first, bổ sung kiến trúc tách lớp Vercel + Supabase + Stateless HF AI Worker (`Stage 1–4` hoàn tất mã nguồn & kiểm thử offline; `deployed` lên cloud; `live accepted` theo dõi tách biệt theo [`deploy/V3_CLOUD_SPLIT_GUIDE.md`](deploy/V3_CLOUD_SPLIT_GUIDE.md)).
   - ✅ **Stage 1**: Dual-Backend DB Adapter (`src/database.py`), schema 29 bảng PostgreSQL (`migrations_pg/0001_v3_postgres_full.sql`), truy vấn SQL & FTS/GIN di động.
   - ✅ **Stage 2**: Supabase Storage backend (`src/services/storage.py` REST nhẹ) + Direct Signed Upload API (`upload-config`, `upload-url`, `upload-complete`), phục vụ `/file`, `/preview` & `ExportService` + frontend `direct_upload.js`.
   - ✅ **Stage 3**: Stateless Zero-DB HF AI Worker (`src/jobs/remote_worker.py`, `deploy/hf_space_app.py` `/api/v1/worker/extract` trả `202`, callback `/api/v1/jobs/<id>/callback` ký HMAC-SHA256 chống replay `±300s`).
   - ✅ **Stage 4**: Vercel Lightweight Flask Entrypoint (`api/index.py`, `vercel.json`, `.vercelignore`, `requirements-vercel.txt`), cô lập 2 cache SQLite phụ → `/tmp` + in-memory fallback, guard `LOCAL_AI_AVAILABLE`, pure-Python RAG fallback, cloud-aware `healthcheck.py`, và Checklist Smoke/E2E 3 tầng (`live accepted` theo dõi tách biệt).
5. 📋 **Product & AI Engineering Roadmap 2027 (`planned`, xem [Master Plan mục 8](docs/workspace/MASTER_PLAN_2026_2027.md#8-product--ai-engineering-roadmap-2027-accounting-firm-multi-workspace--planned))**:
   - **P0 (`6–8 PD`)**: Benchmark OCR PDF/ảnh **synthetic** (gắn nhãn `synthetic`) + cổng điều kiện $\ge 30$ chứng từ thật, `FactEvidenceContract` (abstain/`NEEDS_REVIEW` khi thiếu bằng chứng), sửa checkpoint `NaN` cục bộ & CI Ubuntu xanh.
   - **P1 (`18–24 PD`)**: **Hardened Bank Statement Parser** (VCB/TCB/BIDV/MB + bằng chứng cash deposit), **Duplicate Payment Detector** trên sao kê/UNC, và **Workspace CoA/Categorisation Suggester** (thay default `642`/`331`/`112`, chỉ học từ `corrections` được `chief+` xác nhận).
   - **P2 (`16–22 PD`)**: **Period-Close Checklist** (snapshot/RBAC/idempotency/rollback), **Monthly Spending Breakdown** (trên bản ghi đã duyệt), **Expense Policy Checker** (tách khỏi Rule Pack 2026), **Purchase Quote Comparison**, và nâng cấp **RAG Search** bắt buộc citation + quyền workspace.
   - **Ngoài phạm vi 2027**: Cash Flow Forecasting Dashboard, Budget Variance Explainer (chờ $\ge 6$ tháng dữ liệu thật), DocVQA/VLM fine-tuning.

Tiêu chí nghiệm thu sản phẩm và trạng thái phát hành được theo dõi tại [Master Plan](docs/workspace/MASTER_PLAN_2026_2027.md) và [`deploy/V3_CLOUD_SPLIT_GUIDE.md`](deploy/V3_CLOUD_SPLIT_GUIDE.md).
