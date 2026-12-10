# VNExtract — Master Plan kỹ thuật và nghiên cứu 2026–2027

Ngày đối chiếu gần nhất **10/12/2026** (mốc phát hành ổn định local `v2.0.1` tại `4480779`, ADR-038; `v3.0` Cloud Split đã **`deployed`** trên Vercel + Supabase + HF ZeroGPU Worker FP32 `24e4e1b4`, nghiệm thu live `a07363c3` đạt **GO có điều kiện (`CONDITIONAL GO`)** cho luồng văn phòng phẩm → MISA 13 cột). **MVP 1 (Rule Pack 2026)** là thành phần cốt lõi của Golden Flow. **MVP 2A/2B (Workslop Guard, `afb4830`)** và **MVP 3 (3-Way Match PO/hợp đồng, `c9f7f6a`)** là các capability/QA độc lập đã có bằng chứng kiểm thử (*workflow mở rộng ngoài Golden Flow hóa đơn–ngân hàng*). Thẩm định kiến trúc KIE GCN (`bf7ae0dd`) giữ nguyên LayoutLMv3 49 BIO + nâng cấp dữ liệu (ADR-042), và Copilot bổ sung nhánh **Read-Only Agentic Audit (`src/rag/audit_agent.py`, ADR-043)**. Pilot RQ3 đã dừng theo ADR-034.

**Định vị** — VNExtract là nền tảng trích xuất dữ liệu và kiểm chứng bằng chứng cho tài liệu doanh nghiệp Việt Nam. Hướng nghiên cứu chính của SP27AI28 là *Numeric and Table-Aware Reference-Grounded Verification of LLM-Generated Vietnamese Enterprise Documents* (Direction 1).

## 1. Kiểm kê

### 1.1. Tài liệu và giao diện

| Tệp | Điểm lệch trước kiểm toán | Cách đồng bộ |
| --- | --- | --- |
| `AGENTS.md` | Tên cũ, 19 bảng, thiếu chủ sở hữu Rule Pack và xác minh claim | VNExtract, 21 bảng hiện có, bổ sung VerificationGuardAgent và quy tắc hiệu lực |
| `PRD.md` | FR-JOB-06 diễn giải ngưỡng 20 triệu như mặc định, đầu ra VAT mang nhãn TT80, thiếu yêu cầu kiểm chứng claim | Tách chức năng hiện có khỏi tiêu chí nghiệm thu của ba trụ cột |
| `TECH_ARCHITECTURE.md` | ERD có tên bảng không tồn tại, cứng 20 triệu, chưa có dữ kiện hiệu lực và model claim | Đối chiếu danh mục SQLite, thêm luồng bằng chứng và liên kết hợp đồng Rule Pack |
| `PHASES.md` | Phase 4 mô tả rule TT219 như hiện hành, Phase 7 chưa phân biệt đầu ra nội bộ | Ghi rõ baseline, thêm thứ tự bàn giao ba MVP |
| `PLAN.md` | 19 bảng và danh mục migration cũ, checklist chuyển căn cứ chưa phân ngưỡng | Sửa baseline và liên kết lịch theo tuần, các mục mới để mở |
| `README.md` | Badge 21 bảng mâu thuẫn sơ đồ 19 bảng/7 migration, tuyên bố chuyển kỳ chính xác, gắn tên mẫu cho export | Đồng nhất schema và nêu rõ hạn chế runtime |
| `docs/INDEX.md` | Phạm vi ADR dừng ở 028, schema cũ | Cập nhật mốc ADR và thêm Master Plan |
| `.agents/rules/ai-extraction-rules.md` | Ví dụ kiểm MST/toán học dễ bị hiểu là kết luận thuế | Tách tính toàn vẹn khỏi điều kiện thuế, yêu cầu provenance |
| `docs/workspace/DECISIONS.md` | ADR-005/010 mô tả TT219 như mặc định, ADR-011 đặt nhầm tên biểu mẫu | Chú thích lịch sử, ghi ADR-030 và ADR-031 |
| `DESIGN_SYSTEM.md` | Focus Pulse đã có nhưng thiếu verdict claim và thao tác đến ô bảng/span | Bổ sung đặc tả giao diện, giữ token màu hiện hành |
| Runtime ngoài 10 mô-đun | `misa_exporter.py:163,386`, `export_service.py:225` và `templates/exports.html:133,357` gắn nhãn mẫu cũ; `templates/reconcile.html:350–353`, `rag.html:150`, `results_multi.html:985–986,1113`, `base.html:315` có copy lỗi thời; `src/rag/embedder.py:151` chứa anchor truy hồi lịch sử | Đổi mọi đường xuất, template và gợi ý trong cùng bản phát hành. Giữ truy vấn số tiền 20 triệu khi người dùng yêu cầu rõ. Anchor từ vựng chỉ có vai trò xếp hạng |

### 1.2. Mười luồng nghiệp vụ còn dùng ngưỡng 20 triệu

| # | Mô-đun và dòng tại thời điểm kiểm kê | Lỗi và hướng chuyển |
| --- | --- | --- |
| 1 | `src/pipeline/orchestrator.py:425–433` | `RULE_NON_CASH_VOUCHER` trộn căn cứ lịch sử với hiện hành; nhận nguyên kết quả Rule Pack có ngày và mã quy tắc |
| 2 | `src/services/semantic_verifier.py:82–100,128–136` | Đổi citation nhưng giữ ngưỡng; dùng kết quả cấu trúc, tách KCT và 0%, xử lý thiếu ngày bằng trạng thái cần rà soát |
| 3 | `src/reconcile/internal_checks.py:20,159–223` | Hằng toàn cục, đồng nhất KCT và 0%; giữ các phép toán/MST, chuyển chính sách sang Rule Pack; rà export tương thích của hằng ở `src/reconcile/__init__.py:2,11` |
| 4 | `src/reconcile/bank_matcher.py:125–156,284–285` | Điều kiện ngưỡng ảnh hưởng cả gợi ý hạch toán; ghép tay luôn ghi đã đạt. Tách liên kết giao dịch và thẩm định chứng từ, chuyển tiếp trường tương thích `is_tt219_cleared` |
| 5 | `src/rag/financial_analyst.py:132–146,248–265,295–302` | Văn xuôi cấp tài liệu và workspace dùng cùng ngưỡng; tổng hợp từ kết quả đã tính theo từng chế độ, không suy luận lại từ text hoặc `is_over_20m` |
| 6 | `src/rag/chunker.py:218–264` | Chunk TT219 thiếu khoảng hiệu lực; sinh các chunk theo phiên bản, gắn ngày nguồn và tái lập chỉ mục |
| 7 | `src/rag/analytics_tools.py:180–231` | Một truy vấn vừa lọc số tiền vừa kết luận pháp lý; tách lọc số và danh sách cần chứng từ, giữ truy vấn theo workspace |
| 8 | `src/rag/copilot_engine.py:106` | Điền ngưỡng 20 triệu khi thiếu tham số; dispatch theo intent, đưa căn cứ và ngày đánh giá vào câu trả lời |
| 9 | `src/rag/router.py:61–66` | Đồng nhất “hóa đơn lớn”, “ngưỡng 20” với yêu cầu pháp lý; tham số ngưỡng chỉ khi được yêu cầu, truy vấn pháp lý dùng ngày/kỳ hoặc hỏi lại |
| 10 | `src/services/vat_report.py:165,250–259,320,362` và **đường xuất song song** `src/services/vat_report_exporter.py:48,212,279–280` | Hai exporter độc lập có ngưỡng riêng; chuẩn hóa mã cảnh báo và dữ liệu đầu ra, bỏ nhận diện lỗi qua chuỗi “20 triệu” và bỏ nhãn 01-2 |

Bảng này gồm 10 bề mặt nghiệp vụ theo yêu cầu và **11 tệp** mã nguồn, vì báo cáo VAT có hai đường xuất. Chuỗi 20 triệu dùng trong căn cứ lịch sử, hồi quy và truy vấn số tiền tường minh phải được giữ.

## 2. MVP 1 — Regulation-Aware Rule Pack 2026 (CONDITIONAL GO)

### 2.1. Ma trận áp dụng

Khoảng phiên bản trong phần mềm là `effective_from <= relevant_date < effective_to`, trong đó `effective_to = null` là mở. `invoice_date` là ngày lựa chọn phiên bản cho kiểm tra GTGT hóa đơn thông thường. Giao dịch chuyển tiếp, kỳ TNDN và hồ sơ trả chậm cần thêm ngày nghiệp vụ riêng. Ngày thiếu hoặc không hợp lệ dẫn đến `NEEDS_REVIEW`, không lấy ngày máy làm ngày hóa đơn.

| Phạm vi | Mốc | Quy tắc thiết kế và nguồn |
| --- | --- | --- |
| GTGT lịch sử | Trước 01/07/2025 | Từ 20.000.000 VND gồm GTGT, lưu cả cộng dồn cùng ngày theo điều kiện của Điều 15 TT 219 đã sửa bởi TT 26/2015 và TT 173/2016. Căn cứ giáo dục là khoản 13 Điều 4 TT 219. Hồ sơ HĐĐT theo NĐ 123/2020 và TT 78/2021 ở thời kỳ tương ứng. [Bộ Tài chính về TT219/26](https://vbpq.mof.gov.vn/DKC.FileManagement/FileStorage/File/247083) |
| GTGT | 01/07/2025–19/06/2026 | Từ 5.000.000 VND gồm GTGT, hoặc cộng các lần mua dưới ngưỡng cùng người bán cùng ngày đạt ngưỡng. Loại chứng từ người mua nộp tiền mặt vào tài khoản người bán. Các hình thức đặc thù cần đúng bộ chứng từ. Điểm b khoản 2 Điều 14 Luật 48 và Điều 26 NĐ 181 là căn cứ ngưỡng. TT 69 và Luật 149/NĐ 359 từ 01/01/2026 là các lớp nguồn theo điều khoản. [Luật 48](https://vanban.chinhphu.vn/?docid=212476&pageid=27160), [NĐ 181](https://vanban.chinhphu.vn/?docid=214336&pageid=27160), [TT 69](https://vanban.chinhphu.vn/?docid=214417&pageid=27160), [Luật 149](https://vanban.chinhphu.vn/?docid=216588&pageid=27160), [NĐ 359](https://vanban.chinhphu.vn/?docid=216388&pageid=27160) |
| TNDN | Mốc riêng | Luật 67/2025/QH15 hiệu lực 01/10/2025, áp dụng từ kỳ tính thuế 2025. Theo hướng dẫn Bộ Tài chính, điều kiện chứng từ 5 triệu đối với khoản chi mua hàng hóa, dịch vụ và khoản thanh toán khác gắn với NĐ 320 hiệu lực 15/12/2025. Điểm c khoản 1 Điều 9 gồm cộng dồn cùng người bán trong ngày. TT 20 ban hành và hiệu lực 12/03/2026, áp dụng từ kỳ 2025 theo điều khoản thi hành, quy định hồ sơ, chuyển tiếp và phạm vi văn bản cũ được thay thế/bãi bỏ, gồm TT 78/2014 và TT 96/2015 theo điều khoản thi hành. Xét ngày thanh toán, kỳ tính thuế và loại chi, chuyển rà soát hồ sơ giao thời. [NĐ 320](https://chinhphu.vn/?docid=216219&pageid=27160), [TT 20](https://vanban.chinhphu.vn/?docid=217191&pageid=27160), [Giải đáp Bộ Tài chính](https://ttcg.mof.gov.vn/hoidapcstc/home/cthoidap/160280) |
| GTGT sửa đổi | Từ 20/06/2026 | Ngưỡng 5 triệu tiếp tục. Điều 4 NĐ 144 sửa điểm g khoản 2 Điều 26. Theo dõi kỳ phát sinh nghĩa vụ thanh toán theo hợp đồng/phụ lục, điều chỉnh giảm phần chưa đủ chứng từ khi đến hạn, theo dõi khấu trừ phần đủ hồ sơ ở kỳ có chứng từ. Tách phân bổ GTGT đầu vào dùng chung thành rule riêng. [NĐ 144](https://vanban.chinhphu.vn/?docid=218020&pageid=27160), [Giải thích của Bộ Tài chính](https://www.mof.gov.vn/tin-tuc-tai-chinh/tin-chinh-sach-tai-chinh/nghi-dinh-1442026nd-cp-bo-sung-nhieu-doi-tuong-khong-chiu-thue-gtgt) |
| HĐĐT | Từ 01/07/2026 | Luật 108, NĐ 254 và TT 91 điều chỉnh HĐĐT/chứng từ điện tử, tiếp nối NĐ 123 đã sửa bởi NĐ 70. Bộ kiểm tra định dạng phải có nhánh chuyển tiếp và lưu schema XML gốc. Khoản 5 Điều 8 NĐ 68, theo sửa đổi của NĐ 141, quy định hộ/cá nhân có doanh thu năm **trên** 1 tỷ đồng áp dụng HĐĐT, còn nhóm **từ 1 tỷ đồng trở xuống** có thể đăng ký nếu đủ điều kiện và có nhu cầu. Xét đối tượng, ngành nghề và quy định chuyển tiếp của NĐ 254 trước khi chọn loại có mã hay máy tính tiền. Điều 2 NĐ 141 quy định riêng về miễn TNDN với doanh nghiệp/tổ chức đủ điều kiện có doanh thu từ 1 tỷ trở xuống. Không suy ra doanh thu năm từ một hóa đơn. [Luật 108](https://vanban.chinhphu.vn/?docid=216541&pageid=27160), [NĐ 254](https://vanban.chinhphu.vn/?docid=218689&pageid=27160), [TT 91](https://vanban.chinhphu.vn/?docid=219006&pageid=27160), [NĐ 141](https://vanban.chinhphu.vn/?docid=217960&pageid=27160) |

- **KCT và 0%**. Dạy học, dạy nghề thuộc KCT khi đáp ứng phạm vi theo khoản 13 Điều 5 Luật 48. Thuế suất 0% áp dụng cho các trường hợp đủ điều kiện theo Điều 9, chủ yếu liên quan xuất khẩu. Lưu `vat_treatment` độc lập với `vat_amount`; số thuế bằng 0 chưa xác định được chế độ. [Luật 48, Điều 5 và Điều 9](https://vanban.chinhphu.vn/?docid=212476&pageid=27160)
- **Bảng kê nội bộ**. Đặt tên “Bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ” trên Excel, CSV, tên tệp và UI. Phân biệt 01-2/GTGT là phụ lục phân bổ cho hoạt động thủy điện theo hệ thống biểu mẫu TT 80 và TT 89/2026 (hiệu lực 01/07/2026), 01/GTGT [23]/[24]/[25] là chỉ tiêu tham chiếu, và 01-1/HT là mẫu hồ sơ hoàn thuế khi áp dụng. Không gắn nhãn tệp nội bộ như hồ sơ khai/hoàn thuế chính thức. Nếu bổ sung chức năng nộp tờ khai, chọn mẫu theo kỳ và điều khoản chuyển tiếp Điều 100 TT 89, kể cả trường hợp hệ thống thuế chưa cập nhật mẫu. [Danh mục Công báo](https://congbaocdn.chinhphu.vn/180507251028987904/2026/1/31/373signed-17698505431021677253156.pdf), [TT 89 và bản đính chính](https://vanban.chinhphu.vn/?docid=218974&pageid=27160), [Thủ tục khai GTGT](https://vpcp.dichvucong.gov.vn/p/home/dvc-chi-tiet-thu-tuc-hanh-chinh.html?ma_thu_tuc=1.007014), [Thủ tục hoàn thuế của Bộ Tài chính](https://dichvucong.mof.gov.vn/en/web/guest/dichvucong/-/dvc-thutuchanhchinh/1105403.html)

### 2.2. Hợp đồng triển khai và nghiệm thu

- `src/rules/rule_pack.py` cung cấp `resolve_rule(rule_id, date, facts)` và evaluator thuần cho `VAT_INPUT_NON_CASH`, `CIT_EXPENSE_NON_CASH`, `VAT_TREATMENT`, `E_INVOICE_REGIME`. Mỗi phiên bản lưu citation đến điều/khoản, khoảng ngày, mốc nghiệp vụ, scope, ngưỡng và bằng chứng bắt buộc. Chặn khoảng chồng lấn trong cùng scope. Trả `rule_id, version, legal_basis, date_basis, effective_from, effective_to, threshold_vnd, trigger, status, evidence_ids, missing_facts`.
- Đọc các bản extraction hiện hành, tài liệu còn hoạt động, khóa theo `workspace_id` và pháp nhân mua đã xác định, MST người bán đã chuẩn hóa (giữ mã chi nhánh và số 0 đầu), ngày mua địa phương. Nhóm các lần mua đã xác nhận; bỏ bản trùng và xử lý hóa đơn điều chỉnh/thay thế trước khi cộng. Dùng `_safe_cast_to_numeric` tại biên, giữ dấu vết giá trị gốc và sử dụng Decimal/VND nguyên trong điều kiện. Thiếu định danh/đơn vị tiền/ngày hoặc dữ liệu còn nháp thì gắn cảnh báo cần đối chiếu, không gộp theo tên gần giống.
- Đánh giá lại cả nhóm khi nhập, sửa, xóa, thay thế chứng từ hoặc thay đổi bằng chứng thanh toán; snapshot nhóm có `document_ids`, tổng và phiên bản, sử dụng khóa đợt chạy để tránh lặp. Ghép sao kê là đề xuất, cần kiểm tra phương thức, đối tác, số tiền được phân bổ và bằng chứng đặc thù. Báo thiếu chứng từ, chờ đến hạn, chứng từ bị loại hoặc đạt điều kiện cụ thể theo dữ kiện.
- Dùng cùng kết quả cho pipeline, reconcile, Copilot, văn xuôi và export. Reindex chunk pháp lý, giữ lịch sử và bộ lọc ngày; tính lại trên bản sao trước khi chuyển artifact cũ. Mọi quyết định xuất vẫn qua người có quyền và lưu audit.
- Cổng hồi quy gồm 30/06 và 01/07/2025; ngay dưới/đúng ngưỡng 20M và 5M; 2M + 3M cùng ngày, khác ngày/MST/pháp nhân/workspace; mất hoặc sửa một hóa đơn trong nhóm; nộp tiền mặt vào tài khoản; ngày lỗi; ranh 15/12/2025, 20/06 và 01/07/2026; trả chậm trước/đúng hạn, thanh toán một phần và chứng từ tới sau; KCT và 0%; Excel/CSV/UI cùng tên; ghép tay không tự xác nhận đủ chứng từ. Chỉ phát hành khi toàn bộ bề mặt cùng dùng kết quả mới và mẫu kiểm toán được đối chiếu.

## 3. MVP 2 — SP27AI28 Workslop Guard

`Extractor → Evidence Store → Verifier → Severity Scorer → Split-View Inspector`. Hóa đơn dùng Rule Pack, bản nháp AI dùng claim verifier. Hai nhánh dùng cùng nguồn bằng chứng có phiên bản và vùng định vị. Quy ước bằng chứng gồm `workspace_id, document_id, source_version, page, bbox_0_1000` hoặc `table_id/row/column/header_path` hoặc `paragraph_id/start/end`, kèm nguyên văn, giá trị chuẩn, đơn vị và dấu kiểm nội dung. BBox gắn với phiên bản trang; span dùng offset Unicode nửa mở. Mỗi run khóa danh sách tài liệu nguồn và phiên bản tương ứng; không dùng nguồn ngoài danh sách đó.

| Bảng SQLite đề xuất | Cột, ràng buộc và chỉ mục |
| --- | --- |
| `verification_runs` | `id, workspace_id, draft_document_id, draft_version, reference_manifest_json, pipeline_version, config_hash, created_by, status, created_at, finished_at`; trạng thái `pending/running/completed/failed`; unique idempotency key theo workspace và snapshot, index `(workspace_id, draft_document_id, created_at)` |
| `document_claims` | `id, workspace_id, run_id, ordinal, claim_text, claim_type, anchor_json, normalized_value, unit, period, qualifier, verdict, severity, reason_code`; unique `(workspace_id, run_id, ordinal)`, FK về run cùng tenant |
| `claim_evidences` | `id, workspace_id, claim_id, source_document_id, source_version, locator_json, excerpt, normalized_value, retrieval_method, rank, score, relation`; FK về claim và tài liệu cùng tenant, index `(workspace_id, claim_id, rank)`. Thêm unique parent key `(workspace_id,id)` ở nơi cần FK composite |

1. **Atomic Claim Extractor** tách chủ thể, thuộc tính, giá trị, đơn vị, thời điểm và điều kiện. Ưu tiên pattern số/bảng; giữ span gốc. Claim hợp thành được chia thành mệnh đề độc lập; thiếu điều khoản đánh giá bằng danh sách điều kiện đã gán nhãn.
2. **Retrieval** dùng SQLite FTS5/BM25 và `multilingual-e5-small` đã cache cục bộ, hợp nhất thứ hạng RRF trên tập nguồn của run. Kiểm tra FTS5 khi khởi động, có tuyến lexical cục bộ làm dự phòng và ghi chế độ thực tế. Giữ tiêu đề bảng, hàng/cột, kỳ, đơn vị và dấu trang trong kết quả. Không mô tả RAG hiện tại như đã có BM25.
3. **Deterministic checker** dùng `_safe_cast_to_numeric` cùng kiểm tra chuỗi/đơn vị. Phân biệt %, điểm phần trăm, nghìn/triệu/tỷ, tiền tệ, kỳ báo cáo, làm tròn được khai báo và sai khác dấu. Chỉ so số khi cùng thực thể, hàng/cột và kỳ. Bằng chứng trực tiếp xung đột hoặc thiếu căn cứ → `Unverified` kèm lý do, số xác nhận mâu thuẫn → `Contradicted`.
4. **Selective NLI/Qwen** dành cho claim văn bản còn mơ hồ sau checker, có ngân sách, giới hạn thời gian và guard RAM. Nguồn được coi là dữ liệu tham chiếu, nội dung trong nguồn không điều khiển verifier. LLM tùy chọn tắt mặc định, chỉ tiếp nhận verdict có locator hợp lệ, không ghi đè kiểm tra số đã có căn cứ. `Unverified` bao gồm thiếu/tìm chưa ra bằng chứng và không đồng nghĩa với bịa đặt.
5. **Severity và UI** tách mức tác động khỏi verdict. Điểm mức độ dựa vào loại trường và độ lệch theo phạm vi đã định; thiếu bằng chứng cho trường trọng yếu tạo tác vụ review. Inspector hiển thị chữ, biểu tượng và màu cho Supported/Contradicted/Unverified. Chọn claim đưa người dùng đến trang/ô/đoạn, Focus Pulse tôn trọng giảm chuyển động, cho xem lý do và ghi audit phản hồi.
6. **Tài nguyên** chạy CPU, `torch.set_num_threads(2)`, một `inference_lock`, giới hạn batch/k, lazy load và giảm tải model theo RAM thực đo. Dữ liệu chuẩn bị cho Kaggle/Colab phải là tổng hợp hoặc đã được phép chia sẻ và khử định danh. Sinh lỗi có kiểm soát và baseline lớn chạy trên Kaggle/Colab; verifier chính và soát xét chạy offline.

### Thực nghiệm WorkplaceFactBench-VN

- Tập mở rộng `data/benchmarks/workplace_factbench_vn/` (120 kịch bản: 36 `dev` / 84 `test`, 480 claims qua 4 miền `financial_report`, `tax_compliance`, `technical_ops`, `marketing_kpi`, `source_family` không giao nhau, SHA-256 `d526094b...`) song song với tập `mini` (12 kịch bản / 39 claims). Toàn bộ dữ liệu là tổng hợp và khử định danh, cho phép chạy baseline nặng trên Kaggle/Colab (`kaggle/kaggle-eval-sp27ai28.ipynb`).
- **RQ1**: BM25 full đạt Macro-F1 `1.000000` (CI 95% `[1, 1]`) trên 84 kịch bản test tổng hợp sau sửa parser ([Báo cáo 120 kịch bản](WORKPLACE_FACTBENCH_120_REPORT.md)). Trên **tập khóa mới Blind Held-Out v2.2 (`workplace_factbench_vn_heldout_v2.2`, 40 mẫu gốc độc lập hoàn toàn: 10 `dev` / 30 `test`, 120 claims, SHA-256 `f124f521...`, `seed = 202611295`, khóa tại Freeze Commit `0509291` trên nền verifier `c38b019`)**, BM25 full `test` đạt Macro-F1 **`0.516050`** (CI 95% `[0.394517, 0.627671]`, `4.613 ms/kịch bản`, `32.69 MiB` RSS), giữ Precision **`1.000000`** cho cả `Supported` lẫn `Contradicted`, `CONFLICTING_EVIDENCE: 4/4` (`Unverified` theo ADR-031) và Localization **`1.000000`** (`[1.0, 1.0]`) ([Báo cáo tập khóa mới](WORKPLACE_FACTBENCH_HELDOUT_REPORT.md)).
- **RQ2**: Trên tập 120 kịch bản: `no_unit_norm` đạt `0.777778`, `no_table_align` đạt `0.133333`, E5-RRF đạt `1.000000`, Selective NLI đạt `0.996765`. Trên **Held-Out v2.2 (`30` mẫu `test` độc lập / `90` claims)**: `no_unit_norm` giảm còn `0.445988`, `no_table_align` tăng recall lên `0.591795` nhưng tạo báo động giả `Contradicted` (`Precision = 0.875`), E5-RRF giữ `0.516050` (`1,314.64 MiB`), còn **E5-RRF + Selective NLI (`mDeBERTa-v3-base-mnli-xnli`) đạt `0.490854` (`Δ Macro-F1 = -0.025196`, CI ghép cặp thống nhất seed `[-0.113021, 0.067960]`, `doc_f1 = 0.684211`)** vì gán nhầm `12/30` ca `INSUFFICIENT_EVIDENCE` (`11` thành `Contradicted`, `Contradicted Precision = 0.521739`) và tiêu thụ `1,868.75 MiB` RSS. Giữ BM25 mặc định và RAM Guard 1.200 MiB trong sản phẩm. Notebook tái lập các cấu hình trên CPU.
- Pilot RQ3 người dùng đã dừng theo ADR-034; không có kết quả người dùng trong báo cáo phát hành.

## 4. MVP 3 — 3-Way Match

- Dùng bên mua/bán, MST, PO/hợp đồng, số hóa đơn, ngày và số tiền để tạo ứng viên trong workspace. Ưu tiên liên kết mã và số tiền chính xác trước; fuzzy chỉ đề xuất. Khớp theo dòng PO/giá/số lượng và hạn thanh toán, hỗ trợ nhiều hóa đơn trên một PO, nhiều giao dịch cho một hóa đơn, thanh toán gộp, chiết khấu và điều chỉnh.
- Đề xuất `match_runs`, `match_links`, `payment_allocations` sau khi chốt schema. Lưu phiên bản nguồn, căn cứ từng cạnh và phần tiền đã dùng. Giao dịch SQLite kiểm tra tổng phân bổ, chặn dùng trùng và rollback khi xung đột. API gửi workspace từ quyền phiên và lọc mọi lookup/index theo workspace.
- Trạng thái `candidate/partial/matched/conflict/reviewed` độc lập với trạng thái chứng từ và kết quả thuế. Reviewer xác nhận hoặc bỏ liên kết có audit trail. Kiểm thử trả nhiều lần, gộp, thanh toán vượt mức, hai giao dịch cùng số tiền, hoàn/hủy, giao tenant, đảo liên kết và tính lại Rule Pack.

## 5. Lộ trình theo tuần & Sprint Tăng tốc 7 ngày (27/11–03/12/2026)

### 5.1. Sprint tăng tốc 7 ngày hoàn tất nền tảng lõi (27/11–03/12/2026)

| Ngày | Mục tiêu Sprint Tăng tốc | Đầu ra & Trạng thái |
| --- | --- | --- |
| 27/11 (Ngày 1) | Tích hợp Rule Pack và kiểm toán độc lập | CONDITIONAL GO sau bốn cổng, 88 test đạt |
| 28–30/11 (Ngày 2–4) | MVP 2A: Evidence Store, Atomic Extractor, Numeric/Table Checker, API và benchmark RAM. MVP 2B: Snapshot nguồn, UI Inspector và WorkplaceFactBench-VN mini | **Fast Offline BM25**. FactBench mini tái lập tại Ngày 7: 12 kịch bản / 39 claims, `Macro-F1 = 0.947531`, `Peak RSS = 179.91 MiB`. Xem [báo cáo độc lập](WORKPLACE_FACTBENCH_MINI_REPORT.md) |
| 01–02/12 (Ngày 5–6) | Khởi động MVP 3: Thiết kế & migration đối soát ba bên (`match_runs`, `match_links`, `payment_allocations`), nối cạnh cơ bản với Rule Pack | **Đã triển khai & kiểm toán MVP 3 (ADR-032)**: Migration `0011` (29 bảng), `ThreeWayMatcher` + Allocation Guard, nối `Rule Pack 2026`, fail-closed 401 (`_current_user_id`), `remaining_po_vnd` loại trừ `conflict`, API & tab Đối soát 3 bên trong `reconcile.html`, `15/15` test tại `tests/test_three_way_match.py` |
| 03/12 (Ngày 7) | Kiểm thử chéo toàn hệ thống (MVP 1 + lõi MVP 2/3), healthcheck & backup restore gate | **GO** Blind Held-Out v2.2 & QA Gates tại `afb4830`; **GO** MVP 3 tại `c9f7f6a`. Pilot RQ3 dừng theo ADR-034; phát hành `v2.0.0` sau khi hoàn tất các cổng QA sản phẩm |

### 5.2. Lộ trình chi tiết theo tuần (12/2026 – 04/2027)

| Tuần | Bàn giao / điều kiện qua mốc |
| --- | --- |
| 01–06/12/2026 | ✅ Hoàn tất sớm trong MVP 1 (27/11): Chốt corpus pháp lý, biên ngày và fixture mẫu |
| 07–13/12 | ✅ Hoàn tất sớm trong MVP 1 (27/11): Rule Pack thuần (`src/rules/rule_pack.py`), bảng hiệu lực không chồng lấn, unit tests hai ngưỡng |
| 14–20/12 | ✅ Hoàn tất sớm trong MVP 1 (27/11): Tích hợp orchestrator, semantic, reconcile, cộng dồn cùng ngày và `match_manual`/`unmatch` |
| 21–27/12 | ✅ Hoàn tất sớm trong MVP 1 (27/11): Đồng bộ RAG, prose analyst, 3 luồng xuất VAT/MISA (bỏ `01-2/GTGT`) và UI |
| 28/12–03/01/2027 | Rà soát phương án rollback và pilot vận hành bằng bộ hồ sơ có người duyệt |
| 04–10/01 | Protocol nghiên cứu, mapping đề cương và rubric claims |
| 11–17/01 | Migration ba bảng, reference snapshot, locator trang/ô/span |
| 18–24/01 | Corpus dev được phép, quy trình gán nhãn và atomic extractor |
| 25–31/01 | Numeric/table checker, thống nhất tolerance, thử nghiệm nguồn xung đột |
| 01–07/02 | BM25, embeddings cục bộ, RRF và test giới hạn workspace |
| 08–14/02 | Selective NLI, chế độ offline, đo latency/RSS trên Core i3 |
| 15–21/02 | 100–150 kịch bản, phân xử nhãn và đóng băng dev/test |
| 22–28/02 | Baseline Kaggle/Colab, checklist tái lập và thu log tham số |
| 01–07/03 | Inspector: verdict, locator, bàn phím, giảm chuyển động |
| 08–14/03 | Chạy RQ1, phân tích lỗi theo nhóm nguồn |
| 15–21/03 | Chạy RQ2, ablation, đóng gói evaluator và nghiệm thu MVP 2 |
| 22–28/03 | Chốt đặc tả phân bổ tiền cho đối soát ba bên |
| 29/03–04/04 | Matching theo mã, phân bổ nhiều giao dịch và nguồn bằng chứng |
| 05–11/04 | Review đối soát, audit trail, tích hợp lại Rule Pack |
| 12–18/04 | Hồi quy MVP 3, thử đồng thời, mô phỏng rollback và khóa xuất |
| 19–25/04 | Phân tích giới hạn benchmark, viết báo cáo khóa luận |
| 26–30/04 | Hoàn tất demo, code, benchmark, evaluator và biên bản nghiệm thu |

Cổng phát hành dùng Python 3.10.11 tại workspace chỉ định: import app, `-m pytest tests/ -v` với DB cô lập và `scripts/healthcheck.py`. Kết quả kiểm thử hiện tại chỉ là baseline. Kết quả vận hành phải ghi phiên bản luật, ngày áp dụng, bộ dữ kiện và người soát xét.

**Baseline trước tích hợp (27/11/2026)** — Import thành công, pytest 69/69 (4 cảnh báo, có `StopIteration` ở `persistent-job-worker`), healthcheck Healthy, SQLite WAL và 21 bảng. Kết luận lúc đó là `NO-GO` cho tuân thủ 2026.

**Baseline ngay sau tích hợp** — Bộ test trước kiểm toán độc lập có 79 ca. Kết quả kiểm toán mới và điều kiện bàn giao được ghi dưới đây.

## 6. Kiểm toán độc lập MVP 1 — 27/11/2026

**CONDITIONAL GO** cho sprint MVP 2 ở chế độ nghiên cứu trên dữ liệu cô lập hoặc đã khử định danh. Trước pilot tài chính, đối chiếu dữ liệu thanh toán thật với người duyệt, gồm thanh toán một phần, trả chậm và chứng từ thay thế. Trước khi ghép NLI vào runtime, đo tài nguyên của toàn chuỗi, gồm OCR, embedding và NLI chạy cạnh tác vụ hiện có.

| Cổng trên Python 3.10.11 | Kết quả |
| --- | --- |
| Import Flask | `App integrity verified!` |
| Healthcheck | `VN-Invoice-Extractor Health Check — HEALTHY`, SQLite WAL, integrity OK và 21 bảng |
| Backup/restore | `[+] SQLite integrity verified: OK (21 tables)`, `[+] Test backup & restore verification PASSED 100%!` |
| Pytest | `88 passed, 3 warnings in 64.30s (0:01:04)` |
| Load riêng | `Completed: 50/50 (100.0%)`, `Errors (500s): 0`, `Peak RAM: 259.7 MB (Constraint <= 2048 MB)` |

Cả bốn lệnh trả exit code 0. Restore dùng thư mục tạm. `os.path.samefile` xác nhận đường dẫn workspace DEEPLEARNING qua junction tới `C:\Users\TanPhat\Documents\DATA_ANALYST\DeepLearning\invoice_ocr\data\app.db`. App, backup và healthcheck cùng đọc `VN_INVOICE_DB_PATH`. Kiểm tra `PRAGMA foreign_key_check` trên DB thực trả 0 dòng.

- P0 — Chỉ cho phép header nhận diện trong Flask `TESTING`.
- P1 — Giới hạn phiên Copilot theo workspace/chủ phiên và hiển thị nội dung chat dưới dạng văn bản. RAG bổ sung bộ luật theo nhu cầu, đặt căn cứ lịch sử trong khoảng hiệu lực và tách lọc số tiền khỏi hỏi luật.
- P1 — Xuất từ DB dùng cùng kết quả cộng dồn. Hiệu chỉnh trong Inspector tái tính nhóm cũ và mới. Đối soát kiểm tra liên kết giao dịch, số tiền, nộp tiền mặt, phiên bản extraction và ngăn dùng lại chứng từ thanh toán cho hóa đơn thứ hai.
- P1 — Chuẩn hóa ngày trước khi chọn rule. Giữ `NEEDS_REVIEW` ở kết quả chi tiết, lưu `WARNING` theo ràng buộc SQLite. Sửa đường đọc DB override, thêm kiểm tra thành phần archive và đồng bộ script tạo dữ liệu mẫu.
- Smoke Flask xác minh GET reconcile có sáu trường Rule Pack, manual/unmatch 200, xuất nháp 400, xuất đã duyệt 201, ba intent RAG SSE 200, khác tenant 403 và khác phiên 404. Test cách ly extraction dùng hai workspace trong DB tạm. Node kiểm tra cú pháp script của Reconcile, Exports, RAG, Tab Manager và Inspector, trả `JS syntax failures=0`. Đã escape các trường ngày, tài khoản và thông báo xuất, đồng thời bỏ dòng sao kê có ngày thiếu hoặc sai. UI trình duyệt toàn luồng chưa được đo.
- Tệp dữ liệu benchmark đã lưu là snapshot lịch sử. Hội thoại pháp lý mới cần trích đúng phiên bản. Các cảnh báo thư viện trong suite không gồm lỗi worker. Import chạy với fallback khi Gemini tùy chọn không khả dụng.

### Tệp đã thay đổi trong kiểm toán

| Khu vực | Tệp |
| --- | --- |
| Phân kỳ và tính lại cảnh báo | `src/rules/rule_pack.py`, `src/pipeline/orchestrator.py`, `src/services/review_service.py`, `src/reconcile/bank_matcher.py` |
| Xuất bảng kê và MISA | `src/services/export_service.py`, `src/services/vat_report.py`, `src/services/vat_report_exporter.py`, `src/services/misa_exporter.py` |
| Copilot và kho pháp lý | `src/rag/router.py`, `src/rag/analytics_tools.py`, `src/rag/financial_analyst.py`, `src/rag/copilot_engine.py`, `src/rag/kb_service.py`, `src/rag/chunker.py` |
| Flask, khóa và UI | `src/jobs/queue.py`, `inference/web_app/app.py`, `inference/web_app/blueprints/reconcile.py`, `inference/web_app/blueprints/rag.py`, `inference/web_app/templates/rag.html`, `inference/web_app/templates/reconcile.html`, `inference/web_app/templates/exports.html`, `inference/web_app/templates/results_multi.html`, `inference/web_app/static/js/tab_manager.js` |
| Vận hành và dữ liệu mẫu | `scripts/backup.py`, `scripts/healthcheck.py`, `scripts/seed_demo.py`, `scripts/prepare_tax_qa_dataset.py` |
| Hồi quy | `tests/test_rule_pack_2026.py` thêm 9 ca, `tests/conftest.py` bật chế độ kiểm thử tường minh, `tests/test_nationwide_layouts.py` kiểm tra API bằng hai tenant trong DB tạm |
| Tài liệu | `AGENTS.md`, `PLAN.md`, `README.md`, `docs/INDEX.md`, `docs/workspace/MASTER_PLAN_2026_2027.md`, `docs/workspace/DECISIONS.md` |

### Điều kiện kỹ thuật sang MVP 2

1. **Schema**. Migration `0009_workslop_guard.sql` đã thêm `evidence_units`, `verification_runs`, `document_claims`, `claim_evidences` theo ADR-031. Khóa ngoại composite theo `(workspace_id,id)` và `ON DELETE CASCADE` áp dụng cho các quan hệ đa tenant. Trigger đồng bộ FTS5 khi dữ liệu nguồn đổi. SQLite thiếu FTS5 dùng truy xuất từ vựng.
2. **Provenance**. Ba hóa đơn ảnh trong DB có `entities_bbox`; PDF tri thức có thống kê trang và đoạn, chưa có ô bảng/offset. DOCX lưu đoạn và hàng bảng. Excel hiện chỉ lưu `rows_count` trong `raw_json`, với line items tách riêng. Chuẩn hóa page, hệ tọa độ, table/row/column, Unicode span, source hash và extraction version trước khi sản xuất evidence spans.
3. **Tài nguyên**. i3-1115G4, 2 lõi/4 luồng, 7,71 GiB RAM. OCR/app và queue dùng cùng lock, Torch chạy 2 luồng. Peak 259,7 MB đo ở endpoint upload. Đỉnh RSS toàn verifier, có đồng thời OCR, embedding và NLI, đang **UNVERIFIED**.
4. **Thứ tự thực hiện**. (1) Chốt schema và bộ chuẩn locator trên fixtures PDF/DOCX/Excel. (2) Làm checker số/bảng và BM25 với tập nguồn cô lập. (3) Đo RSS/latency thật rồi mới bật embedding/NLI chọn lọc dưới giới hạn RAM; chạy pilot có người duyệt trước khi phát hành cảnh báo thuế tự động.

**Tài liệu phương pháp** — [FActScore](https://aclanthology.org/2023.emnlp-main.741/) cho atomic claims, [SAFE](https://arxiv.org/abs/2403.18802) cho fact checking có truy hồi, [RAGAS](https://aclanthology.org/2024.eacl-demo.16/) cho baseline faithfulness. Ba tài liệu là căn cứ thiết kế thí nghiệm; chưa có số đo của VNExtract trên benchmark.

---

## 7. Lộ trình VNExtract v3 Cloud Split — $0/tháng (ADR-039)

Kiến trúc tách lớp 3 tầng miễn phí (Vercel Lightweight Flask + Supabase Postgres/Storage + Stateless HF ZeroGPU AI Worker) được triển khai từng chặng trực tiếp trên nhánh `main` mà không phá vỡ chế độ local-first / Docker VPS của mốc ổn định `v2.0.1` (`4480779`):

| Chặng | Phạm vi kỹ thuật chính | Thành phần mục tiêu | Trạng thái & Cổng kiểm chứng |
| :--- | :--- | :--- | :--- |
| **Stage 1** | Dual-Backend DB Adapter & 37-Table Schema (SQLite 0015 / Postgres 0004) | `src/database.py`, `migrations_pg/0001_v3_postgres_full.sql` (`0001–0004`), port truy vấn `src/` (`rule_pack.py`, `evidence_store.py` GIN + `jsonb_array_elements`, `workslop_service.py`, `three_way_matcher.py`, `document_service.py`, `dashboard_service.py`, `vector_store.py`, `auth_service.py` `TIMESTAMPTZ`), `tests/test_v3_postgres_compat.py`, đồng bộ toàn bộ tài liệu | ✅ **Đã triển khai trên `main`** (`CONDITIONAL GO` Codex tại `2425d18`; mở rộng lên 37 bảng ở P1–P2 `0013–0015` / `pg 0002–0004`) |
| **Stage 2** | Supabase Storage REST & Direct Signed Upload (`>4.5 MB` safe) | `src/services/storage.py` (REST stdlib `urllib.request`, URI `supabase://` trên `file_path`), `DocumentService`, `ExportService`, `Orchestrator`, `WorkslopService`, `blueprints/documents.py` (`upload-config`, `upload-url` `dedup_hit`, `upload-complete` + kiểm tra SHA-256/magic bytes/XXE/zip-bomb & cleanup an toàn, `302` signed URL `/file` + render trang `/preview?page=N`), `blueprints/exports.py` (`302` signed download), `static/js/direct_upload.js` + `explorer.html`/`explorer.js`, `tests/test_v3_supabase_storage.py` & `js_direct_upload.test.mjs` | ✅ **Đã triển khai trên `main`** (Codex **`GO`**, `235 pytest + 23 Node JS tests`) |
| **Stage 3** | Stateless HF ZeroGPU AI Worker & Async Callback | `src/jobs/remote_worker.py` (HMAC-SHA256 `±300s`, stream download `max_bytes`), `deploy/hf_space_app.py` (`GET /api/v1/worker/health`, `POST /api/v1/worker/extract` trả `202`), `src/jobs/queue.py` (`dispatch_failed` isolation + signed URL `600s`), `src/pipeline/orchestrator.py` (`extract_stateless_bytes`, `apply_remote_extraction_result`), `blueprints/jobs.py` (`POST /api/v1/jobs/<job_id>/callback`), `tests/test_v3_remote_worker.py` | ✅ **Đã triển khai trên `main`** (Codex **`GO`** tại `41ca410`, `239 pytest + 23 Node JS tests`) |
| **Stage 4** | Vercel Lightweight Serverless Entrypoint & Cache Isolation | `api/index.py`, `vercel.json`, `.vercelignore`, `requirements-vercel.txt`, cô lập cache SQLite phụ (`duplicate_detector.py`, `mst_lookup.py` → `/tmp` + in-memory), guard `inference/__init__.py` & `app.py` (`LOCAL_AI_AVAILABLE`, `503 LOCAL_AI_UNAVAILABLE`), pure-Python embedder/vector fallback, cloud `healthcheck.py`, `tests/test_v3_vercel_serverless.py` & nghiệm thu live 3 tầng | ✅ **Đã triển khai & kiểm chứng live có điều kiện** (`59906213` / `a07363c3`, HF FP32 `24e4e1b4`, GitHub CI PASS; local **330 pytest chính + 2 sliding-window + 23 Node DOM E2E** xanh; xem `LIVE_ACCEPTANCE_REPORT.md`) |

---

## 8. Product & AI Engineering Roadmap 2027 (Accounting Firm Multi-Workspace — P0–P2.3 `offline/mock verified`)

### 8.0. Định vị Sản phẩm Đích & Kiến trúc Thống nhất

- **Người dùng mục tiêu đầu tiên**: Kế toán viên và kế toán trưởng tại **công ty dịch vụ kế toán** quản lý đồng thời nhiều doanh nghiệp SME (`workspace_id` độc lập, đa nhà cung cấp, áp lực chốt sổ định kỳ và xuất MISA hàng loạt).
- **Công việc quan trọng nhất (JTBD)**: Gom hóa đơn đầu vào (`XML TT78` làm luồng chính + PDF/ảnh bổ trợ) cùng sao kê ngân hàng theo từng workspace khách hàng → kiểm tra tuân thủ **Rule Pack 2026** + phát hiện trùng/ngoại lệ có bằng chứng → rà soát & định khoản có kiểm soát → khóa sổ và xuất **MISA SME.NET 2024** / **Bảng kê mua vào nội bộ** không sai sót.
- **Kiến trúc thống nhất**: Mọi module nối vào chung một lõi dữ liệu (`documents` → `extractions` + `evidence_units` → `validations` / `reconciliations` / `payment_allocations` → `accounting_suggestions` → `export_batches` / `period_close_snapshots`), dùng chung RBAC, `workspace_id` isolation, `_safe_cast_to_numeric` và `audit_log` thay vì tách thành các app rời rạc.
- **Trong phạm vi MVP 2027**: Golden Flow XML/PDF/ảnh + Rule Pack 2026 + Bank Statement Parser cứng hóa + Duplicate Payment Detector + Gợi ý định khoản theo workspace + Period-Close Checklist + Monthly Spending Breakdown (trên bản ghi đã duyệt) + Quote Comparison + Expense Policy nội bộ + RAG trích dẫn theo quyền workspace.
- **Ngoài phạm vi MVP / Legacy**: Các nhóm tài liệu mở rộng v2 (BCTC, Lương TNCN, Tài liệu nội bộ tổng quát), **Cash Flow Forecasting Dashboard**, **Budget Variance Explainer** (tạm dừng đến khi có $\ge 6$ tháng dữ liệu thật), DocVQA/fine-tuning VLM hay research track mới.

### 8.1. Bảng trạng thái năng lực theo bằng chứng (Evidence Matrix)

| Capability | File / Code / Test Evidence | Status | Gap | Confidence |
| :--- | :--- | :--- | :--- | :--- |
| **XML TT78 Parser & Rule Pack 2026** | `src/services/hddt_xml_parser.py`, `src/rules/rule_pack.py`, `scripts/eval_golden_xml.py`, `tests/test_rule_pack_2026.py` | `implemented`, `offline/mock verified` | 10/10 fixture tổng hợp pass nhưng cờ `is_cash_deposit_excluded`, `is_deferred_payment`, `payment_due_date` lấy từ manifest, chưa tự trích từ chứng từ thật. | Cao (nhánh XML/Rule thuần) |
| **Hard-Block Export, Review Audit & MISA 13-Col** | `src/services/export_service.py`, `review_service.py`, `misa_exporter.py`, `scripts/eval_golden_e2e.py` | `implemented`, `offline/mock verified` | E2E seed trực tiếp từ XML đã parse; chưa chạy luồng upload → OCR PDF/ảnh → Inspector UI thật. | Cao (service/DB gate) |
| **OCR LayoutLMv3 All-in-One (PDF/Ảnh)** | `inference/web_app/app.py`, `scripts/eval_ocr_synthetic_holdout.py`, `tests/test_eval_ocr_synthetic_holdout.py`, `tests/test_all_in_one_sliding_window.py`, `docs/workspace/KIE_BENCHMARK_EVALUATION.md` | `implemented`, `deployed` (`24e4e1b4`), `CONDITIONAL GO` | Checkpoint FP32 mới (`e2234d46`, 216 tensor, 0 NaN/Inf) đã chạy live 5/5 ảnh: văn phòng phẩm → MISA 13 cột PASS (`a07363c3`), 4 ảnh tổng hợp còn thiếu MST/lệch dòng; chưa đánh giá trên $\ge 30$ chứng từ scan SME thật. | Trung bình (giữ LayoutLMv3 ADR-042) |
| **Duplicate Invoice & Payment Detection** | `src/reconcile/duplicates.py` (`check_duplicate_payments`), `src/reconcile/bank_matcher.py`, `src/reconcile/three_way_matcher.py`, `src/services/export_service.py`, `tests/test_duplicate_payments.py`, `tests/test_p1_end_to_end_integration.py` | `implemented`, `offline/mock verified` *(Codex `GO` P1)* | Đã nối `reconcile_invoice` → `validations` → chặn xuất `PRECHECK_FAILED`. Chưa kiểm thử trên dữ liệu sao kê thật nhiều tháng của SME. | Cao (service & export gate) |
| **Bank Statement Parser & 3-Way Match** | `src/reconcile/bank_matcher.py` (`detect_vn_bank_template`, VCB/TCB/BIDV/MB + `FactEvidenceContract`), `three_way_matcher.py`, `tests/test_bank_parser_vn.py`, `tests/test_three_way_match.py` | `implemented`, `offline/mock verified` *(Codex `GO` P1)* | Đã trích `counterpart_account` + `source_row` và nối cash-deposit fact vào Rule Pack 2026. Test dùng CSV tổng hợp; chưa chạy trên file XLSX sao kê ngân hàng thật. | Trung bình-Cao |
| **Account / Expense Categorisation** | `migrations/0013_*`, `migrations_pg/0002_*`, `src/accounting/coa_suggester.py`, `src/accounting/feedback_aggregator.py`, `blueprints/extractions.py`, `tests/test_workspace_coa_suggester.py` | `implemented`, `offline/mock verified` *(Codex `GO` P1)* | Đã có engine gợi ý CoA theo workspace + `ABSTAIN` + RBAC `chief+` phía server + `audit_log` + API; chưa làm UI Inspector nút duyệt quy tắc trực quan và chưa đo holdout thời gian trên dữ liệu thật. | Cao (RBAC & service) |
| **Dashboard & Monthly Spending Breakdown** | `src/services/dashboard_service.py` (`get_approved_monthly_spending_breakdown`), `tests/test_period_close_and_telemetry.py` | `implemented`, `offline/mock verified` *(Codex `GO` P2.1)* | Chỉ tổng hợp chứng từ `approved`/`exported`, loại bỏ `draft`/`needs_review`. Chưa có biểu đồ UI riêng trên `dashboard_workspace.html`. | Cao |
| **RAG / Financial Search & Read-Only Agentic Audit** | `src/rag/router.py`, `analytics_tools.py`, `vector_store.py`, `embedder.py`, `copilot_engine.py`, `audit_agent.py`, `blueprints/rag.py`, `tests/test_p2_2_policy_quote_rag.py`, `tests/test_agentic_audit_copilot.py` | `implemented`, `live scope fixed` (`8c91c76a`) + Agentic ADR-043 | Khóa chặt `scope_type='document'`, bắt buộc `401`/`403`, lọc soft-delete, redact trích dẫn & abstain; bổ sung đồ thị trạng thái chỉ đọc 5 bước `StateGraph` (`langgraph` tùy chọn + bộ chạy thuần Python) cho `/copilot/audit-investigate` với `action_items` HITL + `tool_trace`. Chưa đo trên bộ câu hỏi SME thật. | Cao (security, HITL & abstain) |
| **Expense Policy, Quote Comparison & Period Close** | `migrations/0014–0015`, `migrations_pg/0003–0004`, `period_close_service.py`, `expense_policy_service.py`, `quote_comparator.py`, `src/utils/telemetry.py`, `tests/test_period_close_and_telemetry.py`, `tests/test_p2_2_policy_quote_rag.py` | `implemented`, `live P1 fixed` (`8c91c76a`) | Kiểm chứng live `DD/MM/YYYY` period-close blocking, policy cảnh báo tiếp khách 18M và so sánh báo giá 4%/25% (`LIVE_ACCEPTANCE_REPORT.md`); còn tồn đọng vòng đời stale duplicate rule trong `bank_matcher.py`. | Cao (core & live verified) |
| **Cloud Split (Vercel + Supabase + HF Worker)** | `api/index.py`, `src/database.py`, `src/services/storage.py`, `src/jobs/remote_worker.py`, `deploy/hf_space_app.py` | `deployed`, `CONDITIONAL GO` (`a07363c3`) | GitHub CI PASS, luồng văn phòng phẩm → MISA 13 cột PASS live (`d9dcd529...`), tenant isolation 403 đạt; 4 ảnh còn lại chưa GO và cần dữ liệu SME thật. | Trung bình-Cao |

### 8.2. Phân loại 10 ý tưởng FinTech quanh Golden Flow

| # | Ý tưởng | Nhóm phân loại | Đánh giá bám code & phạm vi |
| :---: | :--- | :--- | :--- |
| 1 | **Invoice Data Extractor** | Đã có trong repo (`implemented` XML; OCR lịch sử `v2.0.1`) | Lõi Golden Flow (`hddt_xml_parser.py`, `app.py`). Cần bổ sung eval synthetic PDF/ảnh + cổng dữ liệu thật (P0). |
| 2 | **Bank Statement Parser** | Đã có nền (`bank_matcher.py`) → **Gần Golden Flow (P1)** | Cứng hóa parser cho sao kê VCB/TCB/BIDV/MB + trích bằng chứng nộp tiền mặt/UNC thay cờ manifest. |
| 3 | **Duplicate Payment Detector** | Đã có nền (`duplicates.py` + `three_way_matcher.py`) → **Gần Golden Flow (P1)** | Mở rộng từ chống trùng hóa đơn & allocation sang phát hiện chi trùng/thanh toán kép trên sao kê & UNC. |
| 4 | **Receipt Categorisation App** | Chưa có AI (`misa_exporter.py` dùng `642`/`331` tĩnh) → **Gần Golden Flow (P1)** | Thiết kế thành **Gợi ý định khoản Nợ/Có theo CoA workspace** học từ `corrections` được `chief+` duyệt. |
| 5 | **Expense Policy Checker** | Chưa có → **Gần Golden Flow, làm ở P2** | Tách rạch ròi policy nội bộ doanh nghiệp (hạn mức, nhóm chi được phép) khỏi **Rule Pack 2026** pháp lý. |
| 6 | **Purchase Quote Comparison Tool** | Đã có nền `three_way_matcher.py` → **Gần Golden Flow, làm ở P2** | Mở rộng 3-Way Match thành Báo giá/Đề xuất ↔ PO ↔ Hóa đơn ↔ Thanh toán để phát hiện lệch đơn giá/NCC. |
| 7 | **Monthly Spending Breakdown** | Đã có nền (`dashboard_service.py`) → **Gần Golden Flow, làm ở P2** | Nối với danh mục định khoản P1, chỉ tổng hợp từ chứng từ đã `approved`/`exported`. |
| 8 | **Financial Report Search Assistant** | Đã có nền (`src/rag/*`) → **Cần dữ liệu sạch trước (P2)** | Không tạo app/RAG mới; chỉ nâng cấp `src/rag/*` bắt buộc RBAC theo workspace và trích dẫn chứng từ nguồn. |
| 9 | **Budget Variance Explainer** | Chưa có → **Ngoài phạm vi 2027** | Thiếu dữ liệu ngân sách kế hoạch và chuỗi chi phí nhiều tháng; không dựng bằng số giả. |
| 10 | **Cash Flow Forecasting Dashboard** | Chưa có → **Ngoài phạm vi 2027** | Cần tối thiểu $\ge 6$ tháng dữ liệu sao kê & công nợ thật để dự báo có khoảng bất định đáng tin cậy. |

### 8.3. Roadmap ưu tiên P0 → P1 → P2 (`offline/mock verified` — chờ cổng dữ liệu thật & CI live)

> **Trạng thái nghiệm thu hiện tại (ADR-040 / ADR-042 / ADR-043)**: Cả **P0**, **P1**, **P2.1–P2.3**, **FP32 LayoutLMv3** (`24e4e1b4`) và **Read-Only Agentic Audit Copilot** (`src/rag/audit_agent.py`) đều đã kiểm thử đầy đủ offline (`330` pytest chính + `2` sliding-window = `332 passed`, `23 Node DOM E2E`, 3 evaluators `all_passed: true`) và triển khai trên cloud với GitHub CI PASS + Vercel deploy PASS (`a07363c3` đạt GO cho luồng văn phòng phẩm → MISA 13 cột; kết luận tổng thể 5 ảnh vẫn `CONDITIONAL GO`, chờ sửa vòng đời rule trùng lặp trong `bank_matcher.py` và thu thập $\ge 30$ chứng từ PDF/ảnh SME thật khử định danh).

#### ✅ P0 — Độ tin cậy Golden Flow, Eval OCR Synthetic & Evidence Contract (`offline/mock verified`)
- **Vấn đề giải quyết**: Tách bạch chất lượng nhánh XML deterministic khỏi OCR PDF/ảnh; khắc phục lỗ hổng fact thanh toán đọc từ manifest và checkpoint cục bộ chứa `NaN`.
- **Phạm vi & Phần cố ý chưa làm**:
  - Xây bộ benchmark **synthetic** đa layout (render PDF/ảnh từ XML TT78 kèm nhiễu scan/xoay/mờ, gắn nhãn rõ `synthetic`) đo Exact Match/F1 trường, Line-item F1, ECE calibration, Risk–Coverage, False-Green Rate, Human Edit Rate, p50/p95 latency và Peak RSS (`<= 2048 MB`, 2 threads).
  - Xác định hợp đồng bằng chứng `FactEvidenceContract` (`source_doc_id`, `locator`, `extractor_version`, `confidence`, `abstain_reason`) cho `is_cash_deposit_excluded`, `is_deferred_payment`, `payment_due_date`; thiếu/mơ hồ → `NEEDS_REVIEW`.
  - Xử lý checkpoint cục bộ chứa `NaN`, xác nhận `.github/workflows/ci.yml` chạy xanh trên GitHub Ubuntu runner sạch, và khóa điều kiện cổng: **phải xin $\ge 30$ chứng từ PDF/ảnh thật đã khử định danh trước khi công bố chất lượng OCR thực tế**.
  - *Cố ý chưa làm*: không fine-tune VLM/DocVQA, không mở rộng tính năng UI mới.
- **File / Module dự kiến**: `scripts/eval_golden_xml.py`, `scripts/eval_golden_e2e.py`, `src/pipeline/orchestrator.py`, `src/rules/rule_pack.py`, `.github/workflows/ci.yml`; tạo mới `scripts/eval_ocr_synthetic_holdout.py`, `src/verification/fact_contract.py`. (Chưa đổi schema; nếu cần lưu metadata calibration sẽ tạo song song `migrations/0013_*` & `migrations_pg/0002_*`).
- **Phụ thuộc & Rủi ro**: Phụ thuộc nguồn PDF/ảnh thật từ đối tác kế toán cho giai đoạn sau P0; rủi ro overfitting vào synthetic noise.
- **Tiêu chí nghiệm thu & Test/Eval**: `eval_ocr_synthetic_holdout.py` exit `0` trên $\ge 30$ mẫu synthetic holdout theo layout; `target False-Green <= 1.0%`, `target ECE <= 0.08`; test âm `fact_contract` thiếu bằng chứng luôn trả `NEEDS_REVIEW`; CI Ubuntu green.
- **Trạng thái đã đạt**: ✅ `implemented` & `offline/mock verified` (`eval_golden_xml.py` `n=10`, `eval_golden_e2e.py` `4/4`, `eval_ocr_synthetic_holdout.py` `n=30` `all_passed: true`, `test_fact_contract.py` `5 passed`; chờ chạy CI Ubuntu live & $\ge 30$ chứng từ thật).

#### ✅ P1 — Cứng hóa Thu thập Sao kê, Chống Chi Trùng & Gợi ý Định khoản có Kiểm soát (Codex `GO` — `offline/mock verified`)
1. **Hardened Bank Statement Parser (`6–8 person-days`)**:
   - *Vấn đề*: Sao kê thực tế nhiều ngân hàng VN khác cột/mã tham chiếu; hiện `bank_matcher.py` mới parse CSV/XLSX chung và đọc cờ manifest.
   - *Phạm vi*: Hỗ trợ template chuẩn VCB, TCB, BIDV, MB (Excel/CSV), trích xuất tài khoản đối ứng + nội dung để tạo bằng chứng phát hiện nộp tiền mặt vào TK bên bán (kèm dòng sao kê làm locator). *Không làm*: kết nối Open Banking API live.
   - *File*: `src/reconcile/bank_matcher.py`, `src/rules/rule_pack.py`, `tests/test_bank_parser_vn.py`.
2. **Duplicate Payment Detector (`5–6 person-days`)**:
   - *Vấn đề*: `duplicates.py` mới chặn trùng hóa đơn; kế toán dịch vụ dễ bỏ sót UNC/giao dịch chuyển khoản trùng cho cùng một hóa đơn hoặc khác ngày.
   - *Phạm vi*: Phát hiện trùng thanh toán theo `workspace_id` + số tham chiếu ngân hàng + tài khoản nhận + số tiền + cửa sổ ngày, nối trực tiếp vào cảnh báo đối soát và `PRECHECK_FAILED`. *Không làm*: tự động hoàn tiền/chặn lệnh ngân hàng.
   - *File*: `src/reconcile/duplicates.py`, `src/reconcile/three_way_matcher.py`, `src/services/export_service.py`, `tests/test_duplicate_payments.py`.
3. **Workspace Account / Categorisation Suggester (`7–10 person-days`)**:
   - *Vấn đề*: Xuất MISA đang gán cứng `642`/`331`/`112`, buộc kế toán dịch vụ phải sửa lại hàng loạt trong Excel.
   - *Phạm vi & Schema*: Dual-Migration `migrations/0013_workspace_coa_and_suggestions.sql` + `migrations_pg/0002_workspace_coa_and_suggestions.sql` (`workspace_accounts`, `vendor_account_rules`, `accounting_suggestions`). Đề xuất Nợ/Có theo CoA từng workspace, tên hàng, MST NCC và `corrections` **chỉ học từ bản ghi đã được `chief`/`admin`/`director` xác nhận**; trả kèm lý do, confidence và `ABSTAIN` khi dưới ngưỡng; giữ human gate trước export. *Không làm*: online learning từ mọi user hoặc học chéo tenant.
   - *File*: `src/accounting/coa_suggester.py`, `src/accounting/feedback_aggregator.py`, `src/services/review_service.py`, `src/services/misa_exporter.py`, `templates/workspaces/inspector.html`.
- **Tiêu chí nghiệm thu P1**: Time-split holdout evaluator cho gợi ý định khoản (`target Top-1 >= 85%` tại calibrated coverage, còn lại `ABSTAIN`); test âm chặn `accountant`/`viewer` hoặc cross-workspace cập nhật rule; test âm payment duplicate chặn export trùng; độ chính xác parse mẫu sao kê 4 ngân hàng VN `>= 98%` trường số tiền/ngày/mô tả.
- **Trạng thái đã đạt**: ✅ `implemented` & `offline/mock verified` (Codex **`GO` P1**; `test_bank_parser_vn.py`, `test_duplicate_payments.py`, `test_workspace_coa_suggester.py`, `test_p1_end_to_end_integration.py` xanh; chờ xác minh sao kê XLSX/PDF thật nhiều tháng).

#### ✅ P2 — Đóng kỳ, Kiểm soát Nội bộ, Báo giá & Phân tích Có Trích dẫn (Codex `GO` P2.1 + P2.2/P2.3 — `offline/mock verified`)
1. **Period-Close Checklist & Monthly Spending Breakdown (`7–9 person-days`)**:
   - Checklist đóng kỳ tổng hợp từ `validations`, `reconciliations`, `three_way_matcher`, `export_service` + Dual-Migration `0014`/`0003` (`accounting_periods`, `period_close_snapshots`, `period_close_items` với idempotency key, RBAC `chief+` close/reopen, audit trail và rollback test); mở rộng `dashboard_service.py` hiển thị phân rã chi phí tháng theo tài khoản/danh mục chỉ trên chứng từ đã duyệt.
2. **Expense Policy Checker & Purchase Quote Comparison (`6–8 person-days`)**:
   - Dual-Migration `0015`/`0004` cho `workspace_expense_policies` (tách biệt hoàn toàn khỏi `src/rules/rule_pack.py`) và mở rộng `three_way_matcher.py` thêm tầng `quote` (Báo giá ↔ PO ↔ Hóa đơn ↔ Thanh toán) kèm redaction telemetry (`src/utils/telemetry.py`).
3. **Financial Report Search Assistant & Read-Only Agentic Audit Copilot (`ADR-043`)**:
   - Nâng cấp `src/rag/*` ép trả lời kèm trích dẫn `document_id`/`locator` theo đúng quyền `workspace_id`, abstaining khi thiếu chứng từ nguồn; bổ sung `src/rag/audit_agent.py` (đồ thị trạng thái chỉ đọc 5 bước `StateGraph` với adapter `langgraph` tùy chọn + bộ chạy thuần Python `"deterministic_state_graph"` và `action_items` HITL) phục vụ rà soát đa bước không tự sửa dữ liệu.
- **Trạng thái đã đạt**: ✅ `implemented`, `offline verified` & **đóng P1 live (`8c91c76a`)** (`test_period_close_and_telemetry.py`, `test_p2_2_policy_quote_rag.py`, `test_p1_date_and_document_scope.py`, `test_agentic_audit_copilot.py` đều xanh; tiếp tục hoàn thiện 4 ảnh tổng hợp còn lại và dữ liệu SME thật).

### 8.4. Danh sách Anti-Bloat (Không làm)

- **Không** tự thanh toán, tự duyệt hóa đơn, tự ghi sổ hoặc để LLM quyết định số tiền/ngưỡng thuế/kết quả pháp lý.
- **Không** chạy online learning trực tiếp từ mọi correction hoặc chia sẻ dữ liệu/trọng số giữa các `workspace_id` khi chưa có consent.
- **Không** thêm DocVQA, fine-tuning VLM, autonomous write-agent, thư viện agent nặng ép vào bundle Vercel (`requirements-vercel.txt`), vector DB rời, microservices, Redis, Celery hay Elasticsearch (`src/rag/audit_agent.py` chỉ dùng đồ thị trạng thái chỉ đọc nhẹ hỗ trợ `langgraph` tùy chọn + thuần Python fallback 0 MB).
- **Không** triển khai Cash Flow Forecasting hay Budget Variance Explainer trước khi có $\ge 6$ tháng dữ liệu thật.
- **Không** tuyên bố `"production-ready"`, `"100% accurate"` hay `"live accepted"` khi chưa có bằng chứng nghiệm thu tương ứng.
