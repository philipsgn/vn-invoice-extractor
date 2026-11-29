# Báo cáo Đánh giá Khóa mới (Blind Held-Out v2.1 — Hiệu chỉnh Chuẩn đo) — `workplace_factbench_vn_heldout`

- **Ngày thực nghiệm**: 2026-11-29 (**Bản hiệu chỉnh `v2.1` trên các ca đã quan sát sau phán quyết `NO-GO` của `v2.0`**)
- **Freeze Commit `v2.1`**: `38346291c1408dd33cc95d7d6762422ec00d31db` (`3834629`) trên nền mã khóa ban đầu `c38b0196a3da897f0c9bae121b186934c83798f2` (`c38b019`). Trong `v2.1`, **toàn bộ 4 tệp `src/verification/*` và `scripts/eval_workplace_factbench.py` giữ nguyên bất biến SHA-256 baseline**; chỉ sửa chuẩn đo corpus & test: (1) đổi `content.bboxes` → `content.entities_bbox` (kèm `items`) ở 4 fixture PDF; (2) sửa `gold_verdict` của `5` ca `CONFLICTING_EVIDENCE` sang `Unverified` theo ADR-031 và rút ngắn `subject` tại `ho2_test_026`/`027` (`<= 48` ký tự); (3) thêm assert kiểm tra runtime thực tế `bbox`, `table_cell`, `source_version` và `CONFLICTING_EVIDENCE` trong `test_sp27ai28_benchmark_suite.py`.
- **Dataset**: [`data/benchmarks/workplace_factbench_vn_heldout`](../../data/benchmarks/workplace_factbench_vn_heldout/ANNOTATION_GUIDE.md)
  - `dataset_version`: `workplace_factbench_vn_heldout_v2.1` · `seed`: `202611294` (thống nhất cho cả CI đơn lẫn CI ghép cặp)
  - `dataset_hash` (SHA-256 raw bytes `scenarios.jsonl`, khớp blob Git, đĩa và checkout sạch `git worktree`): `e10641aa9f0a78cb6b6ff649c4fd6aa37fbf4a39bfcac8b0cd041fab0fe9c7fe`
  - Quy mô: **`40` `template_id` độc lập** (`10 dev` / `30 test`), `120` claims (`30 dev` / `90 test`), `7` miền, đủ `source_version` `1/2/3` và `4` fixture PDF (`bbox` + `table_cell`).
- **Môi trường & Baseline Khóa**:
  - Offline CPU 2 luồng (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `OMP_NUM_THREADS=2`, `torch_num_threads=2`), `--bootstrap 1000` (`seed = 202611294`).
  - Thư viện: `torch 2.0.0`, `transformers 4.36.2`, `psutil 7.2.2`, `numpy 1.26.4`, `pytest 7.4.3`.
  - Model revisions trong cache: `intfloat/multilingual-e5-small` (`614241f622f53c4eeff9890bdc4f31cfecc418b3`), `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` (`8adb042d524ecd5c26d3e3ba0e3fbcf7e2d0864c`).
  - Baseline SHA-256 5 tệp lõi: `evidence_store.py` (`fc4667861621...`), `claim_extractor.py` (`815ec3474942...`), `numeric_table_checker.py` (`6c6f3bf922a7...`), `workslop_service.py` (`1148b2982049...`), `eval_workplace_factbench.py` (`c61d01afe8e7...`).

---

## 1. Kết quả Blind Evaluation trên Held-Out v2.1 (7 Cấu hình)

Mọi lượt chạy đều ghi nhận `extra_predictions = 0`, `missing_predictions = 0`, `offline_only = true` và `scenario_retrieval_mode_counts` khớp cấu hình 100%.

| Cấu hình | Split | Overall Acc | Macro-F1 | 95% CI Macro-F1 | Localization | Doc F1 | Mean / P95 (ms) | Peak RSS (MiB) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **BM25 full** (mặc định SP27AI28) | `all` | `0.608333` | `0.590773` | `[0.492593, 0.690278]` | `0.987500` | `0.631579` | `5.161` / `8.401` | `33.29` |
| **BM25 full** (mặc định SP27AI28) | `test` | `0.555556` | `0.516050` | `[0.375940, 0.625990]` | `0.983333` | `0.538462` | `5.328` / `8.005` | `32.59` |
| **Native 384D RRF** (`native_rrf`) | `test` | `0.555556` | `0.516050` | `[0.375940, 0.625990]` | `0.983333` | `0.538462` | `9.143` / `13.896` | `44.30` |
| **Ablation `no_unit_norm`** | `test` | `0.522222` | `0.445988` | `[0.325554, 0.557692]` | `0.983333` | `0.347826` | `5.807` / `10.799` | `32.86` |
| **Ablation `no_table_align`** | `test` | `0.622222` | `0.591795` | `[0.489695, 0.679282]` | `0.983333` | `0.538462` | `8.436` / `15.875` | `32.73` |
| **E5-RRF** (`e5_rrf`) | `test` | `0.555556` | `0.516050` | `[0.375940, 0.625990]` | `0.983333` | `0.538462` | `622.850` / `834.761` | `1,316.58` |
| **E5-RRF + Selective NLI** (`e5_rrf --selective-nli`) | `test` | `0.488889` | `0.490854` | `[0.376121, 0.586084]` | `0.983333` | **`0.684211`** | `633.295` / `1,183.077` *(gồm NLI: `1,938.763 ms/kịch bản`, riêng NLI `39,164.030 ms`)* | **`1,917.05`** |

- **So sánh ghép cặp `Δ Macro-F1` (`E5-RRF + Selective NLI` trừ `BM25 full`) trên 30 mẫu `test`**: **`-0.025196`**, Bootstrap 95% CI ghép cặp = **`[-0.105588, 0.056754]`** (`seed = 202611294`, `1000` resamples).

---

## 2. Phân tích Theo Nhãn, Nhóm Lỗi & Truy vết Selective NLI (`test`, 90 claims)

### 2.1. Theo Nhãn Verdict (`per_verdict`)

| Nhãn (Support) | BM25 full (`Precision / Recall / F1`) | `no_table_align` (`Precision / Recall / F1`) | E5-RRF + Selective NLI (`Precision / Recall / F1`) |
| :--- | :---: | :---: | :---: |
| `Supported` (36) | **`1.000000`** / `0.250000` / `0.400000` | `1.000000` / `0.444444` / `0.615385` | `0.909091` / `0.277778` / `0.425532` |
| `Contradicted` (20) | **`1.000000`** / `0.350000` / `0.518519` | `0.875000` / `0.350000` / `0.500000` | `0.521739` / **`0.600000`** / **`0.558140`** |
| `Unverified` (34) | `0.459459` / **`1.000000`** / `0.629630` | `0.500000` / `0.970588` / `0.660000` | `0.392857` / `0.647059` / `0.488889` |

### 2.2. Theo Nhóm Lỗi (`error_breakdown`)

| Nhóm kiểm tra (Support) | BM25 full | `no_unit_norm` | `no_table_align` | E5-RRF + Selective NLI |
| :--- | :---: | :---: | :---: | :---: |
| `MATCH_EXACT` (31) | `9/31` (`0.290323`) | `9/31` (`0.290323`) | `16/31` (`0.516129`) | `9/31` (`0.290323`) |
| `NUMERIC_MISMATCH` (9) | `4/9` (`0.444444`) | `4/9` (`0.444444`) | `5/9` (`0.555556`) | `4/9` (`0.444444`) |
| `INSUFFICIENT_EVIDENCE` (30) | **`30/30` (`1.000000`)** | `30/30` (`1.000000`) | `29/30` (`0.966667`) | `18/30` (`0.600000`) |
| `CURRENCY_MISMATCH` (3) | `2/3` (`0.666667`) | `0/3` (`0.000000`) | `1/3` (`0.333333`) | `2/3` (`0.666667`) |
| `PERCENT_VS_PP_MISMATCH` (3) | `1/3` (`0.333333`) | `0/3` (`0.000000`) | `1/3` (`0.333333`) | `1/3` (`0.333333`) |
| `CONFLICTING_EVIDENCE` (4) | **`4/4` (`1.000000`)** | `4/4` (`1.000000`) | `4/4` (`1.000000`) | **`4/4` (`1.000000`)** |
| `PARAPHRASE_ENTAILMENT` (5) | `0/5` (`0.000000`) | `0/5` (`0.000000`) | `0/5` (`0.000000`) | `1/5` (`0.200000`) |
| `SEMANTIC_CONTRADICTION` (5) | `0/5` (`0.000000`) | `0/5` (`0.000000`) | `0/5` (`0.000000`) | **`5/5` (`1.000000`)** |

### 2.3. Truy vết Độc lập Nhánh Selective NLI & Kết luận ADR-031
- Tổng claim đủ điều kiện NLI (`Unverified` phi số học): **`39`** · Số lượt gọi `mDeBERTa`: **`39`** · Số claim đổi verdict: **`18`**.
- **Đổi đúng (`6/18`)**: `5/5 SEMANTIC_CONTRADICTION` (`ho2_test_006, 007, 008, 009, 010`) và `1/5 PARAPHRASE_ENTAILMENT` (`ho2_test_004`).
- **Đổi sai (`12/18`)**: `12` ca `INSUFFICIENT_EVIDENCE` bị nâng nhầm (`11` thành `Contradicted`, `1` thành `Supported` tại `ho2_test_008`), kéo Precision `Contradicted` từ `1.00` xuống `0.521739` và đẩy Peak RSS lên `1,917.05 MiB`.
- **Hợp đồng PDF `entities_bbox` & Xung đột ADR-031**: `Localization` tăng lên `0.983333` (`test`, `[0.95, 1.0]`) và `0.987500` (`all`, `[0.9625, 1.0]`); `CONFLICTING_EVIDENCE` đạt **`5/5` trên `all` (`4/4` trên `test`)** với nhãn `Unverified`. **Tiếp tục giữ Fast Offline BM25 + RAM Guard `1.200 MiB` làm mặc định sản phẩm.**

---

## 3. Lịch sử Tham chiếu (`v1.0` & `v2.0`)
- **`v2.0` (`c38b019`, SHA-256 `fb121698...`)**: Bị `NO-GO` do hai lỗi chuẩn đo corpus/gold (`content.bboxes` thay vì `entities_bbox` khiến PDF trả `field`; và chấm `CONFLICTING_EVIDENCE` là `Contradicted` trái ADR-031). Kết quả `test` `v2.0` ghi nhận BM25 `0.476179` (`Loc = 0.933333`, `CONFLICTING_EVIDENCE = 0/4`), E5-RRF + NLI `0.451592` (`Δ = -0.024587`); lượt kiểm toán Codex tái lập chính xác mọi chỉ số chất lượng (BM25 `31.84 MiB`, NLI `1,507.84 MiB` / `4,631.063 ms` gồm NLI).
- **`v1.0` (SHA-256 `a64bb2c3...`)**: Đã thay thế từ `v2.0` do `F1`–`F3` (lặp 10 mẫu gốc giữa `dev`/`test`); tham chiếu lịch sử: BM25 `0.814744`, E5-RRF + NLI `0.847322`.
