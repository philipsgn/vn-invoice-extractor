# WorkplaceFactBench-VN Held-Out v2.2 (40 Mẫu gốc Độc lập — Hoàn chỉnh Locator & Chuẩn đo)

Tập **Held-Out Generalization Suite (v2.2)** sử dụng **40 `template_id` hoàn toàn riêng biệt** (`10 dev` / `30 test`) qua `7` miền nghiệp vụ, tách bạch 100% mẫu gốc giữa `dev`, `test`, `workplace_factbench_vn` (120 kịch bản) và `workplace_factbench_vn_mini` (12 kịch bản).

> **Lịch sử hiệu chỉnh minh bạch (`v2.0` → `v2.1` → `v2.2`)**: Toàn bộ 4 tệp `src/verification/*` và `scripts/eval_workplace_factbench.py` giữ nguyên bất biến SHA-256 baseline từ `c38b019`.
> - **`v2.1`**: Sửa `content.bboxes` → `content.entities_bbox` ở 4 fixture PDF; sửa `gold_verdict` của `5` ca `CONFLICTING_EVIDENCE` sang `Unverified` theo ADR-031 và rút gọn `subject` tại `ho2_test_026`/`027` (`<= 48` ký tự).
> - **`v2.2`**: Đính chính duy nhất nhãn vị trí gold ở `ho2_test_011` claim 2 (`Số lượng danh mục kiểm tra tuân thủ là 18 mục`) từ `table_cell` → `paragraph` cho khớp với đoạn văn nguồn duy nhất chứa số `18 mục` trong `ref_ho2_test_011` (không thay đổi nội dung câu hay nhãn verdict).

## 1. Quy tắc Tách Mẫu & Chống Rò rỉ (F1 & F2)
- Mỗi kịch bản có `template_id`, `source_family` và ngữ cảnh doanh nghiệp riêng (không lặp mẫu gốc giữa `dev` và `test`).
- **Tập `test` (`30` kịch bản / `90` claims)** bao gồm `15` mẫu ngữ nghĩa độc nhất cho nhánh **Selective NLI** từ `15 template_id` khác nhau (`parse_vn_numeric_with_unit(...) == None`):
  - `5` mẫu `PARAPHRASE_ENTAILMENT` độc nhất (khác chủ thể, hành động, điều kiện, thời điểm).
  - `5` mẫu `SEMANTIC_CONTRADICTION` độc nhất.
  - `5` mẫu `INSUFFICIENT_EVIDENCE` định tính (đã rà toàn bộ tài liệu nguồn của kịch bản để bảo đảm không có đoạn nào giải quyết claim).
- `15` mẫu `test` còn lại đo tổng hợp: `MATCH_EXACT`, `NUMERIC_MISMATCH`, `CURRENCY_MISMATCH`, `PERCENT_VS_PP_MISMATCH`, `CONFLICTING_EVIDENCE` (`Unverified`), biên xấp xỉ `±1%` và hóa đơn PDF `bbox` + `table_cell`.

## 2. Hợp đồng Phiên bản & Locator (F3)
- Corpus chạy đủ ba cấp phiên bản thực tế **`source_version` `1`, `2` và `3`** (trong đó bản v3 xác nhận hệ thống chỉ chọn phiên bản hiện hành `is_current = 1`).
- Các fixture hóa đơn PDF (`doc_type = "pdf_invoice"`) khai báo `content.entities_bbox` (`net_amount`, `vat_amount`, `total_amount` cùng danh sách `items`) để sinh `locator.kind = "bbox"` (trang, `bbox_0_1000`, `field`) và `line_items` (`table_id = "line_items"`, `locator.kind = "table_cell"`).

## 3. Giao thức Khóa Zero-Tuning & Tái lập Offline (F4 & F5)
- **Tuyệt đối không** chỉnh sửa `src/verification/*` hay `scripts/eval_workplace_factbench.py`.
- Mọi lượt đánh giá chạy ở chế độ offline với giới hạn CPU mục tiêu Core i3 (`OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=2`, `NUMEXPR_NUM_THREADS=2`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`), `--bootstrap 1000` và seed thống nhất theo `manifest.json` (`seed = 202611295`).
- SHA-256 baseline của verifier & evaluator, revision cache của hai mô hình (`intfloat/multilingual-e5-small` và `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`) và bộ lệnh chuẩn được khóa trực tiếp trong `manifest.json` và Freeze Commit `v2.2` trước khi chạy đo `test`.
