# Báo cáo Đánh giá Khóa mới (Blind Held-Out v2.2 — Đóng điều kiện Localization) — `workplace_factbench_vn_heldout`

> Release `v2.0.0` giữ nguyên báo cáo benchmark held-out. Pilot RQ3 người dùng đã dừng theo ADR-034; báo cáo này không tuyên bố kết quả người dùng.

- **Ngày thực nghiệm**: 2026-11-29 (**Bản `v2.2` đính chính erratum locator duy nhất trên `ho2_test_011` claim 2 sau `CONDITIONAL GO` của `v2.1`**)
- **Freeze Commit `v2.2`**: `0509291a5e2eae471179d63350fa8b6447e9c672` (`0509291`) thuộc chuỗi commit khóa `c38b019` → `fbd3bee` → `3834629` → `0a13c40` → `0509291`. Trong `v2.2`, **toàn bộ 4 tệp `src/verification/*` và `scripts/eval_workplace_factbench.py` giữ nguyên tuyệt đối SHA-256 baseline từ `c38b019`**; chỉ đính chính gold locator của `ho2_test_011` claim 2 (`"Số lượng danh mục kiểm tra tuân thủ là 18 mục"` từ `table_cell` sang `paragraph` khớp đoạn văn thực tế của `ref_ho2_test_011`), đồng thời bổ sung static schema assert đối chiếu `gold_locator_kind` với cấu trúc tài liệu tham chiếu trong `tests/test_sp27ai28_benchmark_suite.py`.
- **Dataset**: [`data/benchmarks/workplace_factbench_vn_heldout`](../../data/benchmarks/workplace_factbench_vn_heldout/ANNOTATION_GUIDE.md)
  - `dataset_version`: `workplace_factbench_vn_heldout_v2.2` · `seed`: `202611295` (thống nhất cho cả CI đơn lẫn CI ghép cặp)
  - `dataset_hash` (SHA-256 raw bytes `scenarios.jsonl`, khớp blob Git, đĩa và checkout sạch `git worktree`): `f124f5210c81458b61047441deeff473a7f6876f56817339c255a9fd0abc2578`
  - Quy mô: **`40` `template_id` độc lập** (`10 dev` / `30 test`), `120` claims (`30 dev` / `90 test`), `7` miền, đủ `source_version` `1/2/3` và `4` fixture PDF (`entities_bbox` + `table_cell`).
- **Môi trường & Baseline Khóa**:
  - Offline CPU 2 luồng (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `OMP_NUM_THREADS=2`, `torch_num_threads=2`), `--bootstrap 1000` (`seed = 202611295`).
  - Thư viện: `torch 2.0.0`, `transformers 4.36.2`, `psutil 7.2.2`, `numpy 1.26.4`, `pytest 7.4.3`.
  - Model revisions trong cache: `intfloat/multilingual-e5-small` (`614241f622f53c4eeff9890bdc4f31cfecc418b3`), `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` (`8adb042d524ecd5c26d3e3ba0e3fbcf7e2d0864c`).
  - Baseline SHA-256 5 tệp lõi: `evidence_store.py` (`fc4667861621...`), `claim_extractor.py` (`815ec3474942...`), `numeric_table_checker.py` (`6c6f3bf922a7...`), `workslop_service.py` (`1148b2982049...`), `eval_workplace_factbench.py` (`c61d01afe8e7...`).

---

## 1. Kết quả Blind Evaluation trên Held-Out v2.2 (7 Cấu hình)

Mọi lượt chạy đều ghi nhận `extra_predictions = 0`, `missing_predictions = 0`, `offline_only = true` và `scenario_retrieval_mode_counts` khớp cấu hình 100%.

| Cấu hình | Split | Overall Acc | Macro-F1 | 95% CI Macro-F1 | Localization | Doc F1 | Mean / P95 (ms) | Peak RSS (MiB) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **BM25 full** (mặc định SP27AI28) | `all` | `0.608333` | `0.590773` | `[0.482422, 0.682894]` | **`1.000000`** | `0.631579` | `5.568` / `9.480` | `33.52` |
| **BM25 full** (mặc định SP27AI28) | `test` | `0.555556` | `0.516050` | `[0.394517, 0.627671]` | **`1.000000`** | `0.538462` | `4.613` / `7.627` | `32.69` |
| **Native 384D RRF** (`native_rrf`) | `test` | `0.555556` | `0.516050` | `[0.394517, 0.627671]` | **`1.000000`** | `0.538462` | `8.528` / `12.129` | `44.00` |
| **Ablation `no_unit_norm`** | `test` | `0.522222` | `0.445988` | `[0.333139, 0.562779]` | **`1.000000`** | `0.347826` | `5.130` / `8.322` | `32.77` |
| **Ablation `no_table_align`** | `test` | `0.622222` | `0.591795` | `[0.489112, 0.677264]` | **`1.000000`** | `0.538462` | `10.988` / `10.269` | `32.71` |
| **E5-RRF** (`e5_rrf`) | `test` | `0.555556` | `0.516050` | `[0.394517, 0.627671]` | **`1.000000`** | `0.538462` | `782.358` / `1050.268` | `1,314.64` |
| **E5-RRF + Selective NLI** (`e5_rrf --selective-nli`) | `test` | `0.488889` | `0.490854` | `[0.387852, 0.584597]` | **`1.000000`** | **`0.684211`** | `1,378.519` / `1,920.631` *(gồm NLI: `3,626.367 ms/kịch bản`, riêng NLI `67,435.441 ms`)* | **`1,868.75`** |

- **So sánh ghép cặp `Δ Macro-F1` (`E5-RRF + Selective NLI` trừ `BM25 full`) trên 30 mẫu `test`**: **`-0.025196`**, Bootstrap 95% CI ghép cặp = **`[-0.113021, 0.067960]`** (`seed = 202611295`, `1000` resamples).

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
- **Đổi sai (`12/18`)**: `12` ca `INSUFFICIENT_EVIDENCE` bị nâng nhầm (`11` thành `Contradicted`, `1` thành `Supported` tại `ho2_test_008`), kéo Precision `Contradicted` từ `1.00` xuống `0.521739` và đẩy Peak RSS lên `1,868.75 MiB` (trên 8GB RAM CPU).
- **Hợp đồng PDF `entities_bbox`, Xung đột ADR-031 & Localization 100%**: Sau đính chính locator của `ho2_test_011`, **`Localization Accuracy` đạt `1.000000` (CI 95% `[1.0, 1.0]`) trên cả `all` lẫn toàn bộ cấu hình `test`**; `CONFLICTING_EVIDENCE` đạt **`5/5` trên `all` (`4/4` trên `test`)** với nhãn `Unverified`. **Tiếp tục giữ Fast Offline BM25 + RAM Guard `1.200 MiB` làm mặc định sản phẩm.**

---

## 3. Lịch sử Tham chiếu (`v1.0`, `v2.0` & `v2.1`)
- **`v2.1` (`3834629` → `0a13c40`, SHA-256 `e10641aa...`, `seed = 202611294`)**: Đạt `CONDITIONAL GO` trên toàn bộ 7 cấu hình và 5 cổng hệ thống, giữ nguyên toàn bộ chỉ số verdict (`BM25 = 0.516050`, `NLI = 0.490854`, `Δ = -0.025196`, CI ghép cặp `[-0.105588, 0.056754]`, `CONFLICTING_EVIDENCE = 4/4`); điều kiện duy nhất còn lại là erratum gold locator `ho2_test_011` (`table_cell` vs `paragraph`, khiến `Loc` dừng ở `0.983333` `test` / `0.987500` `all`), đã đóng hoàn toàn tại `v2.2`.
- **`v2.0` (`c38b019`, SHA-256 `fb121698...`)**: Bị `NO-GO` do hai lỗi chuẩn đo corpus/gold (`content.bboxes` thay vì `entities_bbox` khiến PDF trả `field`; và chấm `CONFLICTING_EVIDENCE` là `Contradicted` trái ADR-031). Kết quả `test` `v2.0` ghi nhận BM25 `0.476179` (`Loc = 0.933333`, `CONFLICTING_EVIDENCE = 0/4`), E5-RRF + NLI `0.451592` (`Δ = -0.024587`); lượt kiểm toán Codex tái lập chính xác mọi chỉ số chất lượng (BM25 `31.84 MiB`, NLI `1,507.84 MiB` / `4,631.063 ms` gồm NLI).
- **`v1.0` (SHA-256 `a64bb2c3...`)**: Đã thay thế từ `v2.0` do `F1`–`F3` (lặp 10 mẫu gốc giữa `dev`/`test`); tham chiếu lịch sử: BM25 `0.814744`, E5-RRF + NLI `0.847322`.
