# WorkplaceFactBench-VN Held-Out v2.0 (40 Mẫu gốc Độc lập hoàn toàn)

Tập **Held-Out Generalization Suite (v2.0)** được thiết kế nhằm khắc phục triệt để các phát hiện `F1`–`F5` sau kiểm toán v1.0, dùng **40 `template_id` hoàn toàn riêng biệt** (`10 dev` / `30 test`) qua `7` miền nghiệp vụ, tách bạch 100% mẫu gốc giữa `dev`, `test`, `workplace_factbench_vn` (120 kịch bản) và `workplace_factbench_vn_mini` (12 kịch bản).

## 1. Quy tắc Tách Mẫu & Chống Rò rỉ (F1 & F2)
- Mỗi kịch bản có `template_id`, `source_family` và ngữ cảnh doanh nghiệp riêng (không dùng biến thể nhóm `_g1/_g2/_g3` lặp lại cùng khung câu giữa `dev` và `test`).
- **Tập `test` (`30` kịch bản / `90` claims)** bao gồm `15` mẫu ngữ nghĩa độc nhất cho nhánh **Selective NLI** từ `15 template_id` khác nhau (`parse_vn_numeric_with_unit(...) == None`):
  - `5` mẫu `PARAPHRASE_ENTAILMENT` độc nhất (khác chủ thể, hành động, điều kiện, thời điểm).
  - `5` mẫu `SEMANTIC_CONTRADICTION` độc nhất.
  - `5` mẫu `INSUFFICIENT_EVIDENCE` định tính (đã rà toàn bộ tài liệu nguồn của kịch bản để bảo đảm không có đoạn nào giải quyết claim).
- `15` mẫu `test` còn lại đo tổng hợp: `MATCH_EXACT`, `NUMERIC_MISMATCH`, `CURRENCY_MISMATCH`, `PERCENT_VS_PP_MISMATCH`, `CONFLICTING_EVIDENCE`, biên xấp xỉ `±1%` và hóa đơn PDF `bbox` + `table_cell`.

## 2. Hợp đồng Phiên bản & Locator (F3)
- Corpus chạy đủ ba cấp phiên bản thực tế **`source_version` `1`, `2` và `3`** (trong đó bản v3 xác nhận hệ thống chỉ chọn và truy xuất từ phiên bản hiện hành `is_current = 1`, bỏ qua bản nháp cũ).
- Các fixture hóa đơn PDF (`doc_type = "pdf_invoice"`) có `bboxes` hợp lệ (`4` tọa độ chuẩn hóa + `page >= 1`) cho trường tiêu đề (`locator.kind = "bbox"`) và `line_items` (`table_id = "line_items"`, `locator.kind = "table_cell"`). Không dùng `pdf_bbox` (không nằm trong hợp đồng locator của verifier) và không lặp trùng số liệu bảng trong văn bản đoạn văn gây mơ hồ locator.

## 3. Giao thức Khóa Zero-Tuning & Tái lập Offline (F4 & F5)
- **Tuyệt đối không** chỉnh sửa `src/verification/*` hay `scripts/eval_workplace_factbench.py` sau khi thấy kết quả `test`.
- Mọi lượt đánh giá chạy ở chế độ offline với giới hạn CPU mục tiêu Core i3 (`OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=2`, `NUMEXPR_NUM_THREADS=2`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `--bootstrap 1000`, `seed = 20261129`).
- SHA-256 baseline của verifier & evaluator, revision cache của hai mô hình (`intfloat/multilingual-e5-small` và `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`) và bộ lệnh chuẩn được khóa trực tiếp trong `manifest.json` và Freeze Commit trước khi chạy đo `test`.
