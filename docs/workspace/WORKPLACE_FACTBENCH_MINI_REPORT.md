# WorkplaceFactBench-VN mini — Báo cáo Đánh giá RQ1 & RQ2 (SP27AI28 / MVP 2B)

- **Ngày đánh giá độc lập**: 2026-11-29, kiểm toán Ngày 7
- **Dataset Version**: `workplace_factbench_vn_mini_v1.0`
- **Dataset Hash (SHA-256)**: `7b359c36fe4ac4534a642e2588ec6f2ce4c90707c21bd2f19c5bb906ebc90498`
- **Seed**: `20261128`
- **Chế độ vận hành**: **Fast Offline BM25** (`retrieval_mode = fts5_bm25`, `use_embedding_rrf = false`, `use_selective_nli = false`, `offline_only = true`, `torch_num_threads = 2`, `OMP_NUM_THREADS = 2`)
- **Cô lập dữ liệu**: Toàn bộ đợt chạy sử dụng SQLite tạm thời (`tempfile`) và không chạm tới `data/app.db` hay `data/storage/`.

---

## 1. Cấu trúc Tập dữ liệu & Split Độc lập (`source_family` disjoint)

- **Tổng quy mô (`--split all`)**: `total_scenarios = 12`, `total_claims = 39` (phân bố qua 6 nhóm tài liệu doanh nghiệp Việt Nam: BCTC B01/B02-DN, hóa đơn GTGT PDF kèm `entities_bbox` và `line_items`, hồ sơ tuân thủ thuế NĐ 181 / Luật 108, hợp đồng mua sắm đa tiền tệ VND/USD, biên bản kiểm toán & quỹ lương HR).
- **Split `dev`**: 6 kịch bản (`fb_dev_01`..`fb_dev_06`), 19 claims, 6 `source_family` riêng biệt (`fam_dev_*`).
- **Split `test`**: 6 kịch bản (`fb_test_01`..`fb_test_06`), 20 claims, 6 `source_family` riêng biệt (`fam_test_*`), không giao nhau với `dev`.
- **Khóa phiên bản nguồn (`source_version`)**: Evaluator đối chiếu manifest thực chạy với phiên bản đã gán nhãn ở từng kịch bản, bao gồm `source_version = 2` ở `ref_dev_04_tax` và `ref_test_03_law108`. Ghép claim theo văn bản đã chuẩn hóa, với 0 dự đoán thiếu và 0 dự đoán dư trên cả hai lượt.

---

## 2. Kết quả RQ1 — Chất lượng Phán quyết & Định vị Bằng chứng

### Toàn tập (`--split all`, 12 scenarios, 39 claims)

| Chỉ số RQ1 | Giá trị đo |
| :--- | :--- |
| Overall Accuracy (`overall_accuracy`) | **0.948718** (37/39) |
| **Macro-F1** (`macro_f1`) | **0.947531** |
| **Micro-F1** (`micro_f1`) | **0.948718** |
| Evidence Localization (`localization_accuracy`) | **1.0** (28/28 khớp đúng `source_document_id` + `locator.kind`) |

#### Chi tiết theo từng lớp phán quyết (`per_verdict`)

| Lớp (`Verdict`) | Accuracy | Precision | Recall | F1 | Support |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`Supported`** | 0.928571 | 1.0 | 0.928571 | 0.962963 | 14 |
| **`Contradicted`** | 0.928571 | 1.0 | 0.928571 | 0.962963 | 14 |
| **`Unverified`** | 1.0 | 0.846154 | 1.0 | 0.916667 | 11 |

### Phân tập kiểm thử độc lập (`--split test`, 6 scenarios, 20 claims)

| Chỉ số RQ1 (`test`) | Giá trị đo |
| :--- | :--- |
| Overall Accuracy (`overall_accuracy`) | **0.95** (19/20) |
| **Macro-F1** (`macro_f1`) | **0.948718** |
| **Micro-F1** (`micro_f1`) | **0.95** |
| Evidence Localization (`localization_accuracy`) | **1.0** |
| `Supported` (support=7) | Precision 1.0 / Recall 1.0 / F1 1.0 |
| `Contradicted` (support=7) | Precision 1.0 / Recall 0.857143 / F1 0.923077 |
| `Unverified` (support=6) | Precision 0.857143 / Recall 1.0 / F1 0.923077 |

---

## 3. Kết quả RQ2 — Hiệu năng Thời gian & Bộ nhớ trên CPU Mục tiêu

| Chỉ số RQ2 | `--split all` (12 scenarios) | `--split test` (6 scenarios) |
| :--- | :---: | :---: |
| `total_verification_ms` | **143.149 ms** | **52.385 ms** |
| `mean_verification_ms_per_scenario` | **11.929 ms** | **8.731 ms** |
| `p95_verification_ms` | **16.926 ms** | **15.090 ms** |
| `review_triage_ms` | **12.423 ms** | **2.680 ms** |
| `peak_rss_mb` (5 ms sampler) | **179.91 MiB** | **180.37 MiB** |

- RQ2 đo tiến trình CLI trên SQLite và storage tạm sau migration 0012. `review_triage_ms` đo thao tác ghi review tự động. Localization khớp mã tài liệu và kiểu locator. Các bài test DOM kiểm tra định vị trang, ô và offset.

---

## 4. Phân tích Lỗi & Giới hạn Kỹ thuật (Error Analysis)

1. **2/39 claims chuyển sang `Unverified` an toàn thay vì phán quyết sai**:
   - Trong `fb_dev_04` (claim tháng `08/2025`) và `fb_test_04` (dòng hàng hóa chứa `tháng 05/2026` trong mô tả còn `table_cell` gắn `invoice_date = 2026-05-20`), `NumericTableChecker` bảo thủ từ chối kết luận khi chữ ký kỳ cấp tháng và cấp ngày lệch hoặc thiếu neo kỳ đồng nhất, trả `Unverified` (precision `1.0` cho cả `Supported` và `Contradicted`).
2. **Phạm vi mô hình**:
   - Đánh giá này xác nhận hiệu năng **Fast Offline BM25** + bộ kiểm tra định lượng/bảng (`NumericTableChecker`) và vòng lặp rà soát (`submit_claim_review`). Hai cờ tùy chọn **E5-RRF** và **Selective NLI** vẫn giữ mặc định tắt theo RAM Guard.
