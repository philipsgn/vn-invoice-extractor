# Product Requirements Document — Trợ lý Kế toán OCR

> Phiên bản: 0.1 — Proposed baseline
> Trạng thái: Chưa triển khai; yêu cầu và target cần xác nhận qua discovery/pilot.
> Phạm vi MVP: Hóa đơn Việt Nam, private/hybrid, Web + Excel + API, dưới 10.000 chứng từ/ngày.

## 1. Tầm nhìn

Xây dựng Trợ lý Kế toán giúp SME chuyển hóa đơn ảnh/PDF thành dữ liệu có cấu trúc, dễ kiểm tra và truy vết, giảm nhập liệu lặp mà vẫn giữ con ngưới kiểm soát quyết định kế toán.

Sản phẩm không thay thế kế toán, phần mềm sổ cái hoặc tư vấn thuế. Giá trị cốt lõi là **đúng dữ liệu hơn, ít thao tác hơn, biết chứng từ đang ở đâu**.

## 2. Vấn đề và cơ hội

Bối cảnh chi tiết nằm tại [DOMAIN_RESEARCH](docs/DOMAIN_RESEARCH.md). MVP ưu tiên các vấn đề:

- Nhập liệu nhiều lần và dồn việc cao điểm (`PAIN-01`).
- Thiếu cảnh báo nhất quán trên dữ liệu hóa đơn (`PAIN-02`, chỉ hỗ trợ).
- Hóa đơn nằm rờirạc, khó theo dõi trạng thái và tìm lại (`PAIN-03`).
- Excel/API thiếu chuẩn dữ liệu trung gian (`PAIN-04`).
- Khó bàn giao khi nhân sự mỏng (`PAIN-05`, hỗ trợ).
- Thiếu phân quyền và lịch sử correction (`PAIN-07`).

Báo cáo quản trị (`PAIN-06`) chỉ được hỗ trợ gián tiếp bằng dữ liệu đã duyệt; không phải mục tiêu MVP.

## 3. Mục tiêu và thước đo

| Mục tiêu | Chỉ số | Baseline | Target MVP đề xuất | Kết quả hiện tại |
|---|---|---|---|---|
| Giảm công sức xử lý | Median human handling time/hóa đơn | Đo Phase 0 | Giảm ≥50% so với quy trình thủ công cùng nhóm mẫu | Chưa đo |
| Giảm lỗi nhập liệu | Critical-field exact-match trên golden set | Chưa có | ≥97% sau normalization đã công bố | Chưa đo |
| Kiểm soát bảng hàng hóa | Line-item extraction F1 | Chưa có | ≥95% trên golden set đại diện | Chưa đo |
| Ổn định kỹ thuật | Tỷ lệ tài liệu hợp lệ hoàn tất không lỗi hệ thống | Chưa có | ≥99% trong load test | Chưa đo |
| Phản hồi kịp thờigian | p95 queue + processing, hóa đơn ≤10 trang | Đo theo reference hardware | ≤120 giây ở reference load | Chưa đo |
| Giảm backlog | Tuổi và số lượng chứng từ chờ review | Đo Phase 0/pilot | Cải thiện theo mốc chốt sau baseline | Chưa đo |
| Có kiểm soát | Approved result có actor, version và audit | Không áp dụng | 100% bản approved | Chưa triển khai |

Các target trên là giả thuyết để thiết kế và kiểm thử, không phải cam kết đạt được trước khi có golden set, reference hardware và baseline quy trình. Cách đo chuẩn nằm tại [EVALUATION](docs/EVALUATION.md).

## 4. Personas và Jobs-to-be-done

| Persona | Nhu cầu chính | JTBD |
|---|---|---|
| Kế toán viên kiêm nhiệm | Ít thao tác, dễ sửa, xử lý được backlog | Khi nhận nhiều hóa đơn, tôi muốn tải hàng loạt và chỉ tập trung vào lỗi để hoàn tất nhập liệu nhanh hơn |
| Reviewer/Kế toán trưởng | Kiểm soát số liệu và trách nhiệm duyệt | Khi dữ liệu đã sửa, tôi muốn đối chiếu nguồn và lịch sử để approve với bằng chứng rõ ràng |
| Chủ doanh nghiệp | Dữ liệu kịp thờigian, chi phí phù hợp | Khi quy trình vận hành, tôi muốn biết backlog và chất lượng để không phụ thuộc vào báo cáo thủ công |
| Quản trị hệ thống | Bảo mật, cấu hình, giám sát | Khi triển khai private, tôi muốn kiểm soát quyền/provider/lưu trữ và xử lý sự cố |
| Auditor | Chứng cứ và truy vết | Khi kiểm tra một kết quả, tôi muốn xem file gốc, version và ai đã thay đổi |
| Integration client | Dữ liệu ổn định, lỗi rõ ràng | Khi đồng bộ hóa đơn, tôi muốn API idempotent và schema versioned để tránh nhập trùng/sai |

## 5. Phạm vi

### 5.1 Trong MVP

- Hóa đơn GTGT và hóa đơn bán hàng Việt Nam; chiều đầu vào/đầu ra.
- PDF có text layer, PDF scan; JPEG, PNG, TIFF; nhiều trang.
- Upload đơn lẻ/batch qua Web và API; hàng đợi async.
- Phân loại loại/chiều hóa đơn; OCR header và line items.
- Chuẩn hóa dữ liệu, provenance, confidence và validation issues.
- Web review song song ảnh gốc và form/table; correction có version.
- Review/approve/reject; RBAC và audit.
- Cảnh báo exact duplicate và possible business duplicate.
- Tìm kiếm/lọc, xuất XLSX và REST API versioned.
- Triển khai private/hybrid; external AI bị chặn mặc định.

### 5.2 Ngoài MVP

- Phiếu thu/chi, sao kê, hợp đồng, biên bản, kho, lương và tài liệu hành chính.
- Hạch toán, kê khai/nộp thuế, khóa sổ hoặc kết luận hóa đơn hợp pháp.
- Đối chiếu ngân hàng/công nợ/kho; báo cáo dòng tiền/lợi nhuận/ngân sách.
- Tự động thu hồi chứng từ từ phòng ban, checklist kỳ và cảnh báo hạn thuế.
- Mobile app native, email ingestion, XML parser chuyên dụng, chữ ký số verification.
- Connector hai chiều cho một phần mềm kế toán cụ thể nếu chưa có sub-project.
- Auto-approve, auto-posting hoặc tự train từ correction.

### 5.3 Nguyên tắc xử lý tài liệu ngoài phạm vi

Tài liệu không được nhận diện là hóa đơn phải chuyển `NEEDS_REVIEW` với `document_type=UNKNOWN` hoặc bị reject bởi ngưới dùng. Hệ thống không suy diễn thành loại chứng từ khác và không trích xuất dữ liệu không có bằng chứng.

## 6. Yêu cầu chức năng

| ID | Yêu cầu | Ưu tiên | Acceptance tóm tắt |
|---|---|---|---|
| `FR-01` | Upload đơn lẻ/batch PDF/JPEG/PNG/TIFF, giữ file gốc và SHA-256 | P0 | File hợp lệ có document ID; invalid input có lỗi rõ; gốc immutable |
| `FR-02` | Xử lý async, trạng thái, attempt, retry và progress | P0 | Ngưới dùng biết queued/processing/failed; retry không tạo kết quả lặp ngoài ý muốn |
| `FR-03` | Phân loại VAT/sales invoice, direction và unknown | P0 | Có confidence; unknown đi review, không tự gán loại |
| `FR-04` | OCR và trích xuất header/line items kèm provenance | P0 | Mỗi giá trị có raw/normalized/null và nguồn khi có |
| `FR-05` | Normalize và validate theo profile versioned | P0 | Issue có field path, severity, blocking và mã ổn định |
| `FR-06` | Review UI hiển thị file gốc, bbox, confidence, fields và line items | P0 | Sửa được field/dòng; điều hướng tới lỗi; correction không ghi đè history |
| `FR-07` | Approve/reject/reopen theo quyền, SoD tùy chọn | P0 | Blocking issue chưa xử lý không approve; mọi quyết định có actor/reason khi cần |
| `FR-08` | Phát hiện file trùng và hóa đơn nghi trùng | P0 | Có liên kết tới candidate; ngưới dùng quyết định; không tự xóa |
| `FR-09` | Tìm kiếm/lọc và xem lịch sử | P0 | Lọc theo trạng thái/ngày/số hóa đơn/đối tác; xem được version/events |
| `FR-10` | Xuất XLSX từ bản approved | P0 | Workbook có invoices, line items, issues, metadata và template version |
| `FR-11` | REST API upload, status, result, correction, review, reprocess và export | P0 | OIDC/OAuth2, tenant scope, idempotency, stable errors và schema version |
| `FR-12` | Dashboard vận hành tối thiểu cho backlog và chất lượng review | P1 | Theo dõi số chờ, tuổi backlog, failed jobs và correction rate; không phải báo cáo tài chính |

## 7. Yêu cầu phi chức năng

| ID | Nhóm | Yêu cầu |
|---|---|---|
| `NFR-01` | AI quality | Đánh giá trên golden set độc lập, theo slice; không dùng accuracy tổng để che lỗi critical fields |
| `NFR-02` | Performance | Kiểm thử dưới 10.000 documents/ngày và peak profile; p95 target chỉ áp dụng trên reference hardware đã công bố |
| `NFR-03` | Reliability | Retry/backoff, idempotency, DLQ, backup/restore và model rollback; SLO đề xuất tại OPERATIONS |
| `NFR-04` | Security/privacy | OIDC, RBAC, tenant isolation, encryption, signed URL, external AI allowlist và log redaction |
| `NFR-05` | Auditability | File gốc, extraction, correction, approval và export có version/actor/timestamp; audit không sửa qua UI |
| `NFR-06` | Usability | UI tiếng Việt, thao tác bàn phím cho review, lỗi dễ hiểu, zoom/pan và contrast đáp ứng WCAG 2.1 AA cho luồng chính |
| `NFR-07` | Observability | Structured logs, correlation ID, metrics queue/latency/failure/quality và traces không chứa nội dung hóa đơn |
| `NFR-08` | Extensibility | Provider adapter, canonical schema version, validation profile version và export template version |
| `NFR-09` | Deployment | Chạy trên hạ tầng Linux private; hybrid chỉ qua egress được duyệt; không phụ thuộc public AI để hoạt động baseline |
| `NFR-10` | Cost | Theo dõi compute/storage/API cost theo document và model version để so sánh phương án |

## 8. Business rules

| ID | Quy tắc |
|---|---|
| `BR-01` | File gốc immutable; reprocess tạo attempt mới, không thay thế file hoặc attempt cũ |
| `BR-02` | Không suy diễn giá trị không có bằng chứng; thiếu/không đọc được trả `null` và issue phù hợp |
| `BR-03` | Tiền/quantity dùng decimal chính xác; ngày ISO; timestamp UTC; tax rate dùng phần trăm theo schema |
| `BR-04` | MVP mọi kết quả đi `NEEDS_REVIEW`; auto-approve mặc định tắt và không phải tiêu chí MVP |
| `BR-05` | Correction tạo result version mới, lưu before/after và actor; OCR result gốc không bị ghi đè |
| `BR-06` | Chỉ approve khi blocking issues đã xử lý hoặc được reviewer override với lý do nếu policy cho phép |
| `BR-07` | Duplicate chỉ là cảnh báo cho tới khi ngưới dùng xác nhận; không tự xóa/merge |
| `BR-08` | Mọi truy cập theo tenant và role; SoD khi bật cấm ngưới correction tự approve cùng version |
| `BR-09` | Export nghiệp vụ chỉ dùng approved result version; bản draft phải có cờ riêng và không dùng cho connector |
| `BR-10` | Validation kỹ thuật không phải kết luận hợp lệ thuế/pháp lý; profile phải có owner và version |
| `BR-11` | Mutation phải idempotent hoặc kiểm tra optimistic version; retry không nhân đôi document/export |
| `BR-12` | Correction chỉ vào dataset train sau khi có quyền dữ liệu, review annotation và dataset version mới |
| `BR-13` | Timestamp lưu UTC; UI mặc định hiển thị Asia/Ho_Chi_Minh nhưng không làm mất offset nguồn nếu có |

## 9. Luồng ngưới dùng chính

1. Kế toán tải một/batch hóa đơn.
2. Hệ thống kiểm tra file, lưu gốc, tạo document/attempt và đưa vào hàng đợi.
3. Pipeline phân loại, OCR, trích xuất và validate.
4. Kết quả chuyển `NEEDS_REVIEW`; UI ưu tiên blocking issues và low confidence.
5. Kế toán đối chiếu bbox/file gốc, sửa dữ liệu và lưu correction version.
6. Reviewer approve hoặc reject kèm lý do; SoD được áp dụng nếu bật.
7. Ngưới dùng export XLSX hoặc integration client lấy đúng approved version.
8. Hệ thống giữ lịch sử để tìm kiếm, audit và đánh giá chất lượng.

Trạng thái, lỗi và ngoại lệ chi tiết: [SPEC](SPEC.md).

## 10. User stories và acceptance nổi bật

### US-01 — Review một hóa đơn khó đọc

**Given** OCR thiếu mã số thuế và total có chênh lệch  
**When** kế toán mở tài liệu  
**Then** UI đưa tới các issue, giữ field thiếu là `null`, hiển thị nguồn total và không cho approve cho tới khi xử lý theo policy.

### US-02 — Retry khi worker lỗi

**Given** attempt `FAILED` do lỗi hệ thống  
**When** ngưới dùng retry hoặc scheduler retry theo policy  
**Then** attempt mới được tạo, file gốc giữ nguyên, lịch sử lỗi còn nguyên và idempotency ngăn job trùng.

### US-03 — Phát hiện hóa đơn nghi trùng

**Given** hai file khác hash nhưng cùng business key  
**When** pipeline hoàn tất  
**Then** hệ thống tạo `POSSIBLE_DUPLICATE`, liên kết candidate và vẫn cho review; không tự loại bỏ.

### US-04 — SME chỉ có một kế toán

**Given** tenant tắt SoD do không đủ nhân sự  
**When** cùng ngưới sửa và approve  
**Then** hệ thống cho phép theo policy nhưng audit ghi rõ cấu hình và ngưới thực hiện.

## 11. Nghiệm thu MVP

MVP chỉ được nghiệm thu khi:

- End-to-end flow chạy được trên bộ hóa đơn đại diện và golden test không dùng để train.
- Critical-field, line-item, latency và reliability được đo theo EVALUATION; target đạt hoặc có quyết định chấp nhận chênh lệch được ghi nhận.
- Không có đường auto-approve hoặc auto-posting ẩn.
- File gốc, provenance, correction, approval và export truy vết được.
- RBAC/tenant isolation/SoD có automated tests cho allow và deny cases.
- Backup restore, retry/DLQ, model rollback và load/peak tests vượt gate tại PHASES.
- Kế toán pilot hoàn tất các kịch bản chính và handling time được so với baseline.
- Không còn lỗi bảo mật mức critical/high chưa có quyết định xử lý.

## 12. Rủi ro và giả định

| Rủi ro/giả định | Tác động | Phản hồi |
|---|---|---|
| Template hóa đơn rất đa dạng | Accuracy giảm trên mẫu mới | Slice theo unseen template, layout/model benchmark, fallback review |
| Ảnh mờ/nghiêng/bảng nhiều trang | Sai line items/totals | Input quality check, preprocessing, multi-page tests, null thay vì đoán |
| Confidence không phản ánh xác suất đúng | Review sai ưu tiên | Calibration và không dùng auto-approve |
| Review tốn hơn nhập thủ công | Không có ROI | Đo human time theo slice, dừng/phạm vi hóa model nếu không hiệu quả |
| Thay đổi quy định | Validation lỗi thờigian | Profile version/owner, chuyên môn duyệt, không tự tuyên bố compliance |
| SME thiếu ngưới duyệt | SoD gây nghẽn | Cấu hình tắt SoD có cảnh báo và audit |
| Dữ liệu nhạy cảm | Rò rỉ tài chính/đối tác | Private baseline, egress deny, encryption, retention và audit |
| Tích hợp bị hiểu nhầm là hạch toán | Sai sổ kế toán | Chỉ bàn giao approved data; connector có acceptance riêng |

## 13. Quyết định mở

- Golden set gồm những loại/template/chất lượng nào và ai là annotation owner?
- Required fields và override policy theo từng invoice type do kế toán/pháp chế nào phê duyệt?
- Reference hardware, peak profile và SLO chính thức là gì?
- Phần mềm kế toán và Excel template ưu tiên trong pilot là gì?
- Retention, quyền dùng dữ liệu train và điều kiện hybrid/external AI là gì?

Các câu hỏi này là Phase 0 gates, không được mặc định coi là đã giải quyết.
