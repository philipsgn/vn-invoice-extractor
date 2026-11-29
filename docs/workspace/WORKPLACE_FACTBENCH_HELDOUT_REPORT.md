# Báo cáo Đánh giá Khóa mới (Blind Held-Out v2.0) — `workplace_factbench_vn_heldout`

- **Ngày thực nghiệm**: 2026-11-29 (Sau khắc phục `F1`–`F5` và khóa Git Zero-Tuning)
- **Freeze Commit #1**: `c38b0196a3da897f0c9bae121b186934c83798f2` (`c38b019`) — khóa trước khi chạy bất kỳ phép đo `test` nào (`git diff c38b019 -- src/verification/ scripts/eval_workplace_factbench.py data/benchmarks/ tests/test_sp27ai28_benchmark_suite.py` bằng rỗng).
- **Dataset**: [`data/benchmarks/workplace_factbench_vn_heldout`](../../data/benchmarks/workplace_factbench_vn_heldout/ANNOTATION_GUIDE.md)
  - `dataset_version`: `workplace_factbench_vn_heldout_v2.0` · `seed`: `202611293`
  - `dataset_hash` (SHA-256 raw bytes `scenarios.jsonl`, trùng khớp giữa blob Git, đĩa và worktree checkout sạch): `fb12169827316323cbc9a9c0300efb15b726087ddfc8c21b08cbd2966db180d1`
  - Quy mô: **`40` `template_id` hoàn toàn độc lập** (`10` `dev` / `30` `test`), `120` claims (`30 dev` / `90 test`), `7` miền (`audit_governance`, `financial_report`, `marketing_kpi`, `procurement_ops`, `tax_compliance`, `technical_ops`, `vat_invoice`), có thật `source_version` `1/2/3` và `4` fixture PDF (`bbox` + `table_cell`).
- **Môi trường & Baseline Khóa**:
  - Offline CPU 2 luồng (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `OMP_NUM_THREADS=2`, `torch_num_threads=2`), `--bootstrap 1000` (`seed = 20261129`).
  - Thư viện: `torch 2.0.0`, `transformers 4.36.2`, `psutil 7.2.2`, `numpy 1.26.4`, `pytest 7.4.3`.
  - Model revisions trong cache: `intfloat/multilingual-e5-small` (`614241f622f53c4eeff9890bdc4f31cfecc418b3`), `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` (`8adb042d524ecd5c26d3e3ba0e3fbcf7e2d0864c`).
  - Baseline SHA-256 5 tệp lõi: `evidence_store.py` (`fc4667861621...`), `claim_extractor.py` (`815ec3474942...`), `numeric_table_checker.py` (`6c6f3bf922a7...`), `workslop_service.py` (`1148b2982049...`), `eval_workplace_factbench.py` (`c61d01afe8e7...`).

---

## 1. Kết quả Blind Evaluation trên Held-Out v2.0 (7 Cấu hình)

Mọi lượt chạy đều ghi nhận `extra_predictions = 0`, `missing_predictions = 0`, `offline_only = true` và chế độ truy hồi khớp đúng 100% cấu hình (không rơi về `lexical_fallback`). Vì mỗi kịch bản `test` thuộc một `template_id` duy nhất (`30/30`), bootstrap theo kịch bản và bootstrap theo mẫu gốc trùng nhau về đơn vị lấy mẫu.

| Cấu hình | Split | Overall Acc | Macro-F1 | 95% CI Macro-F1 | Localization | Doc F1 | Mean / P95 (ms) | Peak RSS (MiB) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **BM25 full** (mặc định SP27AI28) | `all` | `0.566667` | `0.550505` | `[0.450409, 0.637414]` | `0.937500` | `0.571429` | `6.231` / `10.409` | `33.67` |
| **BM25 full** (mặc định SP27AI28) | `test` | `0.511111` | `0.476179` | `[0.351089, 0.585137]` | `0.933333` | `0.482759` | `6.730` / `10.608` | `32.82` |
| **Native 384D RRF** (`native_rrf`) | `test` | `0.511111` | `0.476179` | `[0.351089, 0.585137]` | `0.933333` | `0.482759` | `14.658` / `24.755` | `44.25` |
| **Ablation `no_unit_norm`** | `test` | `0.477778` | `0.412546` | `[0.302832, 0.520933]` | `0.933333` | `0.307692` | `7.773` / `13.158` | `32.82` |
| **Ablation `no_table_align`** | `test` | `0.577778` | `0.552351` | `[0.442019, 0.646519]` | `0.933333` | `0.482759` | `7.320` / `12.976` | `32.82` |
| **E5-RRF** (`e5_rrf`) | `test` | `0.511111` | `0.476179` | `[0.351089, 0.585137]` | `0.933333` | `0.482759` | `671.672` / `825.357` | `1,316.98` |
| **E5-RRF + Selective NLI** (`e5_rrf --selective-nli`) | `test` | `0.444444` | `0.451592` | `[0.342613, 0.545536]` | `0.933333` | **`0.731707`** | `698.475` / `1,580.173` *(gồm NLI: `2,295.714 ms/kịch bản`, riêng NLI `47,917.176 ms`)* | **`1,889.39`** |

- **So sánh ghép cặp `Δ Macro-F1` (`E5-RRF + Selective NLI` trừ `BM25 full`) trên 30 mẫu `test`**: **`-0.024587`**, Bootstrap 95% CI ghép cặp = **`[-0.107883, 0.059205]`** (`seed = 20261129`, `1000` resamples). Selective NLI **không cải thiện** Macro-F1 tổng thể trên tập `test` 30 mẫu độc lập.

---

## 2. Phân tích Theo Nhãn, Nhóm Lỗi & Truy vết Selective NLI (`test`, 90 claims)

### 2.1. Theo Nhãn Verdict (`per_verdict`)

| Nhãn (Support) | BM25 full (`Precision / Recall / F1`) | `no_table_align` (`Precision / Recall / F1`) | E5-RRF + Selective NLI (`Precision / Recall / F1`) |
| :--- | :---: | :---: | :---: |
| `Supported` (36) | **`1.000000`** / `0.250000` / `0.400000` | `1.000000` / `0.444444` / `0.615385` | `0.909091` / `0.277778` / `0.425532` |
| `Contradicted` (24) | **`1.000000`** / `0.291667` / `0.451613` | `0.875000` / `0.291667` / `0.437500` | `0.521739` / **`0.500000`** / **`0.510638`** |
| `Unverified` (30) | `0.405405` / **`1.000000`** / `0.576923` | `0.439394` / `0.966667` / `0.604167` | `0.321429` / `0.600000` / `0.418605` |

### 2.2. Theo Nhóm Lỗi (`error_breakdown`)

| Nhóm kiểm tra (Support) | BM25 full | `no_unit_norm` | `no_table_align` | E5-RRF + Selective NLI |
| :--- | :---: | :---: | :---: | :---: |
| `MATCH_EXACT` (31) | `9/31` (`0.290323`) | `9/31` (`0.290323`) | `16/31` (`0.516129`) | `9/31` (`0.290323`) |
| `NUMERIC_MISMATCH` (9) | `4/9` (`0.444444`) | `4/9` (`0.444444`) | `5/9` (`0.555556`) | `4/9` (`0.444444`) |
| `INSUFFICIENT_EVIDENCE` (30) | **`30/30` (`1.000000`)** | `30/30` (`1.000000`) | `29/30` (`0.966667`) | `18/30` (`0.600000`) |
| `CURRENCY_MISMATCH` (3) | `2/3` (`0.666667`) | `0/3` (`0.000000`) | `1/3` (`0.333333`) | `2/3` (`0.666667`) |
| `PERCENT_VS_PP_MISMATCH` (3) | `1/3` (`0.333333`) | `0/3` (`0.000000`) | `1/3` (`0.333333`) | `1/3` (`0.333333`) |
| `CONFLICTING_EVIDENCE` (4) | `0/4` (`0.000000`) | `0/4` (`0.000000`) | `0/4` (`0.000000`) | `0/4` (`0.000000`) |
| `PARAPHRASE_ENTAILMENT` (5) | `0/5` (`0.000000`) | `0/5` (`0.000000`) | `0/5` (`0.000000`) | `1/5` (`0.200000`) |
| `SEMANTIC_CONTRADICTION` (5) | `0/5` (`0.000000`) | `0/5` (`0.000000`) | `0/5` (`0.000000`) | **`5/5` (`1.000000`)** |

### 2.3. Truy vết Độc lập Nhánh Selective NLI (F2)
- Tổng claim đủ điều kiện NLI (`Unverified` phi số học): **`39`** · Số lượt gọi `mDeBERTa`: **`39`** · Số claim đổi verdict: **`18`**.
- **Đổi đúng (`6/18`)**: Bắt trúng `5/5 SEMANTIC_CONTRADICTION` (`ho2_test_006, 007, 008, 009, 010`, xác suất `> 0.998`) và `1/5 PARAPHRASE_ENTAILMENT` (`ho2_test_004`, xác suất `0.9990`).
- **Đổi sai (`12/18`)**: Cả `12` ca sai đều thuộc nhóm `INSUFFICIENT_EVIDENCE`, trong đó `11` ca bị gán nhầm thành `Contradicted` (`ho2_test_001, 002, 003, 005, 006, 007, 018, 022, 027, 028, 029`, xác suất `0.7904`–`0.9992`) và `1` ca bị gán nhầm `Supported` (`ho2_test_008`, xác suất `0.8656`).
- **Kết luận ADR-031**: Trên văn phong doanh nghiệp ngoài mẫu, `mDeBERTa-v3-base-mnli-xnli` zero-shot phát sinh báo động giả mạnh trên các mệnh đề thiếu bằng chứng (kéo Precision `Contradicted` từ `1.00` xuống `0.522`), chậm hơn `~340x` và tiêu thụ `1,889.39 MiB` RSS. **Tiếp tục giữ Fast Offline BM25 (`Precision = 1.00`, `6.73 ms/kịch bản`, `32.82 MiB` RSS) + RAM Guard `1.200 MiB` làm mặc định sản phẩm.**
- **Ghi chú về `no_table_align`**: Bỏ ràng buộc căn chỉnh thực thể/bảng giúp recall `MATCH_EXACT` nhích lên (`9/31 -> 16/31`) nhưng làm phát sinh báo động giả ở `Contradicted` (`1.00 -> 0.875`) và mất kiểm soát `INSUFFICIENT_EVIDENCE` (`29/30`), vi phạm nguyên tắc an toàn kiểm toán Workslop Guard.

---

## 3. Lịch sử Tham chiếu v1.0 & Đối chiếu Hai Lần đo Hiệu năng (F5)

> Tập v1.0 (`workplace_factbench_vn_heldout_v1.0`, SHA-256 `a64bb2c3...`, `40` kịch bản / `124` claims) đã được **thay thế hoàn toàn bởi v2.0** do phát hiện `F1`–`F3` (10 mẫu gốc lặp giữa `dev` và `test`, lặp 1 câu ngữ nghĩa ở 3 kịch bản `test`). Số liệu v1.0 dưới đây chỉ lưu trữ làm lịch sử đối chiếu hiệu năng phần cứng:
> - **Lượt công bố v1.0 (`test`, 93 claims)**: BM25 `Macro-F1 = 0.814744` (`5.248 ms` / `P95 7.613 ms`, `32.74 MiB`), E5-RRF `0.814744` (`629.236 ms` / `P95 390.791 ms`, `1,288.27 MiB`), E5-RRF + NLI `0.847322` (`539.895 ms` truy hồi / `946.259 ms` gồm NLI, `1,974.09 MiB`).
> - **Lượt kiểm toán độc lập v1.0 (Codex)**: BM25 `0.814744` (`32.620 ms` / `P95 118.033 ms`, `32.77 MiB`), E5-RRF `0.814744` (`2,139.005 ms`, `1,171.37 MiB`), E5-RRF + NLI `0.847322` (`3,230.514 ms` / `6,234.920 ms` gồm NLI, `1,317.06 MiB`). Sự khác biệt độ trễ/RSS giữa hai lượt phản ánh tải CPU và trình tự giải phóng bộ nhớ cục bộ tại thời điểm đo; các chỉ số chất lượng trùng khớp 100%.
