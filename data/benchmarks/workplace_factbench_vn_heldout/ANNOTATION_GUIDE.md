# WorkplaceFactBench-VN Held-Out v2.1 (40 Mẫu gốc Độc lập — Hiệu chỉnh Chuẩn đo)

Tập **Held-Out Generalization Suite (v2.1)** sử dụng **40 `template_id` hoàn toàn riêng biệt** (`10 dev` / `30 test`) qua `7` miền nghiệp vụ, tách bạch 100% mẫu gốc giữa `dev`, `test`, `workplace_factbench_vn` (120 kịch bản) và `workplace_factbench_vn_mini` (12 kịch bản).

> **Ghi chú minh bạch hiệu chỉnh v2.1**: Sau kiểm toán độc lập bản `v2.0` (`NO-GO` do hai lỗi chuẩn đo corpus/gold), bản `v2.1` giữ nguyên hoàn toàn 4 tệp `src/verification/*` và `scripts/eval_workplace_factbench.py` theo baseline khóa, chỉ sửa: (1) đổi khóa tọa độ 4 fixture PDF từ `bboxes` sang `entities_bbox` (kèm `items`) đúng hợp đồng `EvidenceStore`; (2) đổi `gold_verdict` của `5` claim `CONFLICTING_EVIDENCE` sang `Unverified` đúng quy tắc ADR-031 và rút gọn cụm `subject` ở `ho2_test_026`/`ho2_test_027` (`<= 48` ký tự) để không bị cắt từ giữa chừng tại ngưỡng `[:50]`.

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
- Mọi lượt đánh giá chạy ở chế độ offline với giới hạn CPU mục tiêu Core i3 (`OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=2`, `NUMEXPR_NUM_THREADS=2`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`), `--bootstrap 1000` và seed thống nhất theo `manifest.json` (`seed = 202611294`).
- SHA-256 baseline của verifier & evaluator, revision cache của hai mô hình (`intfloat/multilingual-e5-small` và `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`) và bộ lệnh chuẩn được khóa trực tiếp trong `manifest.json` và Freeze Commit `v2.1` trước khi chạy đo `test`.
