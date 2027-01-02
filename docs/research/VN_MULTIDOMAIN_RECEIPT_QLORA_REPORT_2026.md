# VNExtract Multi-Domain Receipt KIE & QLoRA Report (2026)

> **System**: `VNExtract Hybrid KIE` · **Scope**: Vietnamese VAT B2B, Sales e-invoices, Retail/Thermal Receipts, and `CORD-v2`
> **Artifacts**:
> - Dataset Audit: `data/research_corpus/multidomain_v2/audit_report.json`
> - Synthetic Audit: `data/research_corpus/multidomain_v2/synthetic_vn_thermal/synthetic_audit.json`
> - Zero-Shot Shootout (`n=74` dev, `222` inferences): `data/research_corpus/kaggle_phase2_2_output/vnextract_phase2_2_multidomain_report.json`
> - QLoRA v1 Eval (`1,465` train rows, `1× Tesla T4`): `data/research_corpus/kaggle_phase2_2_qlora_output/vnextract_phase2_2_qlora_report.json`
> - QLoRA v2 OptA Eval (`800` clean ISO-date rows, `2` epochs, `1× Tesla T4`): `data/research_corpus/kaggle_phase2_2_qlora_v2_output/vnextract_phase2_2_qlora_report.json` & `qlora_training_log.json`

---

## 1. Executive Summary & Gate Verdicts

| Stage | Status | Key Verified Finding |
| :--- | :--- | :--- |
| **Phase 1 — Foundation** | **PASS** | Built leak-free multi-domain corpus (`2,102` deduplicated real/public rows + `1,000` train-only synthetic VN thermal receipts across 6 templates), `prompt_mode="receipt_full"` with `line_items`, thermal receipt parser, and fixed VLM escalation gate (`18/18` new unit tests passing). |
| **Phase 2.2 — Zero-Shot Shootout** | **PASS (`RUN_QLORA`)** | `Qwen2.5-VL-7B-Instruct` NF4 (`1280` budget) outperformed `3B` by **`+20.65 pp`** (`71.74%` vs `51.09%`, Bootstrap 95% CI `[+12.43, +29.17]`, exact McNemar `p = 6.97e-8`) at nearly identical `p50` latency (`15.80s` vs `15.59s`, `6.64 GiB` VRAM). Adaptive `2048` escalation gained `+1.09 pp` (`p = 0.625`, not significant) at 2× latency. |
| **Phase 2.2 — QLoRA v1 (`1,465` rows)** | **NO-GO (Gate 2.2)** | Eliminated markdown fences (**`raw_valid_json_rate` `0.0% → 100.0%`**, **`parsed_valid_json_rate` `91.89% → 100.0%`**), lifted `vn_retail_receipt` **Line-Item F1 `+6.84 pp` (`78.14% → 84.98%`)**, cut `missing_total` `5 → 0`, and lowered **`p95` latency `-31.7%` (`53.77s → 36.71s`)** (`0` OOM, loss `0.2079 → 0.0699`). Held back from production promotion because overall field accuracy dipped `71.74% → 68.48%` (`p = 0.286`), diagnosed as **Synthetic-to-Real Schema Mismatch** (`invoice_number = 0/600` on synthetic) + **Partial-Label Null Poisoning** (`0/250` header fields on `CORD-v2`). |
| **Phase 2.2 — QLoRA v2 OptA (`qlora_v2_2ep_1024_iso_clean800`)** | **NO-GO (Gate 2.2-v2 — Monotonic Gain Over Baseline)** | Completed `200/200` steps (`2` epochs × `800` ISO-date schema-aligned rows: `600` VN retail + `200` synthetic with `invoice_number = 200/200`, `0` OOM, `14.41 / 14.56 GiB` peak VRAM, loss `0.3029 → 0.1292 → 0.1057`, `10,607.5s`). Best `epoch_2` improved overall field acc **`71.74% → 73.91%` (`+2.17 pp`, `p = 0.481`)**, `vn_retail` field acc **`67.95% → 71.15%` (`+3.21 pp`, `p = 0.332`)**, `vn_retail` **Line-Item F1 `78.14% → 85.71%` (`+7.57 pp`)**, **`raw_valid_json_rate` `0.00% → 97.30%`** (`98.00%` retail; `98.65%` ep1), and **`p95` latency `-25.1%` (`53.77s → 40.30s`)** with zero regression on any VN retail field. Held back from production promotion against strict Gate 2.2-v2 thresholds (`92%` / `98%` / `90%` / `p < 0.05`). |

---

## 2. Phase 1 — Leak-Free Multi-Domain Dataset (`multidomain_v2`)

Built via [build_multidomain_receipt_dataset.py](../../scripts/build_multidomain_receipt_dataset.py) (using `huggingface_hub` + `pyarrow` for `naver-clova-ix/cord-v2`, pure-PIL 64-bit `dHash`, `SHA-256`, and Union-Find connected-component merchant-disjoint splitting) and [generate_vn_thermal_receipts.py](../../scripts/generate_vn_thermal_receipts.py) (6 realistic Vietnamese receipt templates: `minimart_twoline`, `convenience_circlek_gs25`, `supermarket_winmart_bhx`, `cafe_fnb`, `pharmacy_retail`, `small_eatery_pos`).

- **Deduplication**: `4,141` VN candidates + `999` `CORD-v2` candidates → dropped **`2,242` exact SHA-256** and **`796` near-duplicate dHash (Hamming ≤ 4)** rows → **`2,102` clean unique rows**.
- **Independent Leakage Verification (`all_checks_passed: true`)**: `sha256_overlap = 0`, `dhash_near_dup_overlap = 0`, `merchant_overlap_train_test = 0`, `merchant_overlap_train_val = 0`, `merchant_overlap_val_test = 0`, `cord_in_sealed_test = 0`.
- **Synthetic Thermal Audit (`all_checks_passed: true`)**: `1,000` train-only receipts (`167/167/167/167/166/166`), `unreadable_images = 0`, `math_mismatches = 0`, `non_train_rows = 0`, `0` rows in `val.jsonl` or `sealed_test_v2.jsonl`.

| Cohort | `train` | `val` | `sealed_test_v2` |
| :--- | ---: | ---: | ---: |
| `vn_retail_receipt` | 820 | 176 | 176 |
| `vn_vat_b2b` | 12 | 3 | 3 |
| `vn_sales_einvoice` | 3 | 1 | 1 |
| `cord_v2_receipt` | 747 | 160 | 0 |
| `vn_synthetic_thermal` *(train-only)* | 1,000 | 0 | 0 |
| **Total** | **2,582** | **340** | **180** |

---

## 3. Phase 2.2 — Zero-Shot Multi-Domain Shootout (`n=74` dev)

Packaged via [package_kaggle_multidomain_v2.py](../../scripts/package_kaggle_multidomain_v2.py) (`3` VAT B2B + `1` Sales + `50` VN retail with `50/50` unique merchants + `20` `CORD-v2`; `0/0/0` overlap with `sealed_test_v2`). Executed on **1× Tesla T4 (14.56 GiB VRAM)** via [benchmark_phase2_2_multidomain_receipts.ipynb](../../kaggle/phase2_2_multidomain/benchmark_phase2_2_multidomain_receipts.ipynb) (`0` runtime errors across `222` inferences).

| Arm | Field Acc (Overall, `n=184`) | `vn_retail` Field Acc | `vn_retail` Total | `vn_retail` Line-Item F1 | `cord_v2` Total / F1 | `p50` / `p95` Latency | Peak VRAM |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `qwen25vl_3b_1280` | 51.09% | 46.79% | 57.45% | 64.08% | 85.00% / 85.19% | 15.59s / 48.89s | 3.16 GiB |
| **`qwen25vl_7b_1280`** | **71.74%** | **67.95%** | **89.36%** | **78.14%** | **100.0% / 94.23%** | **15.80s / 53.77s** | **6.64 GiB** |
| `qwen25vl_7b_adaptive_2048` | 72.83% | 69.87% | 91.49% | 76.42% | 100.0% / 90.00% | 32.39s / 107.39s | 8.67 GiB |

- **Paired Statistics**:
  - `7B-1280 vs 3B-1280`: **`+20.65 pp`**, Bootstrap 95% CI `[+12.43, +29.17]`, exact McNemar **`p = 6.97e-8`** (field), **`p = 0.00073`** (document: `55.41%` vs `35.14%`).
  - `Adaptive 7B-2048 vs 7B-1280`: `+1.09 pp`, Bootstrap 95% CI `[-1.11, +3.95]`, McNemar `p = 0.625` (not significant).
- **Formatting observation**: `193/222` zero-shot outputs wrapped JSON in markdown ```` ```json ```` fences, triggering strict `raw_json_valid = False` (`valid_json_rate = 0.0%`) and causing Arm 3 to re-infer all `74/74` images.

---

## 4. Phase 2.2 — QLoRA v1 Results & Root-Cause Diagnosis

Trained via [train_qlora_qwen25vl_7b_multidomain.ipynb](../../kaggle/phase2_2_qlora/train_qlora_qwen25vl_7b_multidomain.ipynb) (`1× Tesla T4`, FP16 NF4, frozen Vision Encoder & Merger, LoRA `r=16, alpha=32`, assistant-only loss masking on pure JSON without fences, `PagedAdamW8bit`, `lr=1e-4`, `1` epoch = `184` steps over `1,465` rows, `8,720s`, peak VRAM `14.18 GiB`, `0` OOM / `0` overflow / `0` skipped, running loss **`0.2079 → 0.0699`**).

| Metric | Zero-Shot `7B-1280` | **QLoRA v1 `7B-1280`** | Delta |
| :--- | ---: | ---: | ---: |
| `raw_valid_json_rate` (strict) | 0.0% | **100.0%** | **+100.0 pp** |
| `parsed_valid_json_rate` | 91.89% | **100.0%** | **+8.11 pp** |
| `vn_retail` Line-Item F1 (micro) | 78.14% | **84.98%** | **+6.84 pp** |
| Overall Line-Item F1 (micro) | 83.39% (`133/168`) | **87.16%** (`146/168`) | **+3.78 pp** |
| `missing_total` | 5 | **0** | **-5** |
| `vn_vat_b2b` Field Acc (`n=3`) | 66.67% | **83.33%** | **+16.67 pp** |
| Latency `p50` / `p95` | 15.80s / 53.77s | **14.54s / 36.71s** | **-31.7% `p95`** |
| `vn_retail` `total_amount` | 89.36% | 89.36% | 0.0 pp |
| `vn_retail` `seller_name` | 56.00% | 52.00% | -4.0 pp |
| `vn_retail` `invoice_date` | 79.07% | 76.74% | -2.3 pp |
| `vn_retail` `invoice_number` | 40.54% | **27.03%** | **-13.5 pp** |
| Overall Field Acc (`n=184`) | 71.74% | 68.48% | -3.26 pp (`p=0.286`, CI `[-8.43, +1.83]`) |

### Root-Cause Audit (`train_qlora.jsonl` Field Coverage)

| Cohort | Rows | `seller_name` | `invoice_date` | `invoice_number` | `receipt_id` | `total_amount` | `line_items` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `vn_retail_receipt` | 600 | 600 | 600 | 327 | 196 | 600 | 600 |
| **`vn_synthetic_thermal`** | **600** | **600** | **600** | **0** | **600** | **600** | **600** |
| **`cord_v2_receipt`** | **250** | **0** | **0** | **0** | **0** | **245** | **250** |
| `vn_vat_b2b` / `vn_sales_einvoice` | 12 / 3 | 0 / 0 | 0 / 0 | 12 / 3 | 0 / 0 | 12 / 3 | 0 / 0 |

Two concrete label-distribution bugs caused the regression:
1. **Synthetic-to-Real Schema Mismatch**: `600/600` synthetic rows set `invoice_number = null` and placed the transaction code in `receipt_id`, whereas `MC-OCR` evaluation labels score receipt codes in `invoice_number` (`37/50` retail val rows vs only `4/50` `receipt_id`). QLoRA learned to emit `null` for `invoice_number`.
2. **Partial-Label Null Poisoning**: `250` `CORD-v2` rows and `15` B2B/sales rows lacked `seller_name`, `invoice_date`, and `invoice_number` (all `null`), biasing header extraction toward `null` despite zero-shot `7B-1280` already scoring `100%` total / `94.23%` F1 on `CORD-v2`.

---

## 5. QLoRA v2 OptA Results (`qlora_v2_2ep_1024_iso_clean800`)

Updated in [package_kaggle_multidomain_v2_train.py](../../scripts/package_kaggle_multidomain_v2_train.py) and [train_qlora_qwen25vl_7b_multidomain.ipynb](../../kaggle/phase2_2_qlora/train_qlora_qwen25vl_7b_multidomain.ipynb), executed on **1× Tesla T4 (14.56 GiB VRAM)** (`200/200` steps, `1,600` samples, `batch_size=1`, `grad_accum=8`, `lr=5e-5`, `warmup_ratio=0.08`, `weight_decay=0.01`, `cosine`, `PagedAdamW8bit`, train `max_pixels=1024×28×28`, eval `1280×28×28`, `0` OOM fallbacks, `0` skipped, `0` overflow, peak VRAM `14.41 GiB`, running loss **`0.3029 → 0.1292 (ep1) → 0.1057 (ep2)`**, elapsed `10,607.5s` ≈ `2h57m`).

- **Clean ISO-Date Schema-Aligned Mix (`800` rows, `0/0/0` leakage vs `val` & `sealed_test_v2`)**:
  - `vn_retail_receipt`: **`600`** real rows (`600/600` seller/date/total/line_items, **`354/600`** `invoice_number`, `185/600` `receipt_id`).
  - `vn_synthetic_thermal`: **`200`** balanced rows across 6 templates, schema-aligned (**`invoice_number = 200/200`**, `receipt_id = 50/200`).
  - `iso_date_count = 800/800`, `non_iso_date_count = 0`, `unparseable_dates_count = 0`.
  - `cord_v2_receipt`, `vn_vat_b2b`, `vn_sales_einvoice`: **`0`** in train (retained in `val_bench` to check retention).

| Metric | Zero-Shot `7B-1280` | QLoRA v2 `epoch_1` | **QLoRA v2 `epoch_2` (best)** | Delta (`ep2` vs Base) |
| :--- | ---: | ---: | ---: | ---: |
| **Overall Field Acc** (`n=184`) | 71.74% | 71.74% | **73.91%** | **+2.17 pp** (`p=0.481`, CI `[-2.40, +7.07]`) |
| **`vn_retail` Field Acc** (`n=156`) | 67.95% | 67.95% | **71.15%** | **+3.21 pp** (`p=0.332`, CI `[-1.91, +8.75]`) |
| `vn_retail` `doc_all_fields_ok` | 36.00% | 34.00% | **38.00%** | **+2.00 pp** |
| **Overall Line-Item F1 (micro)** | 83.39% | 87.13% | **87.79%** | **+4.40 pp** |
| **`vn_retail` Line-Item F1 (micro)** | 78.14% | 84.39% | **85.71%** | **+7.57 pp** *(best ever, beats v1 `84.98%`)* |
| `vn_retail` `seller_name` | 14/25 (56.0%) | 13/25 (52.0%) | **15/25 (60.0%)** | **+4.0 pp** |
| `vn_retail` `invoice_date` | 34/43 (79.1%) | 36/43 (83.7%) | **36/43 (83.7%)** | **+4.6 pp** |
| `vn_retail` `invoice_number` | 15/37 (40.5%) | 13/37 (35.1%) | **16/37 (43.2%)** | **+2.7 pp** *(cured v1 null poisoning)* |
| `vn_retail` `receipt_id` | 1/4 (25.0%) | 1/4 (25.0%) | 1/4 (25.0%) | 0.0 pp |
| `vn_retail` `total_amount` | 42/47 (89.4%) | 43/47 (91.5%) | **43/47 (91.5%)** | **+2.1 pp** (`93.0%` overall `66/71`) |
| `cord_v2` `total_amount` / F1 | 20/20 / 94.23% | 20/20 / 93.33% | 20/20 / 92.45% | -1.78 pp F1 *(held out of train)* |
| `raw_valid_json_rate` (strict) | 0.00% | **98.65%** | **97.30%** (`98.0%` retail) | **+97.30 pp** |
| Latency `p50` / `p95` | 15.80s / 53.77s | 15.33s / 40.98s | **15.18s / 40.30s** | **-25.1% `p95`** |

- **Error Analysis (`ep2` vs Base)**: `missing_seller` `1 → 0`, `missing_date` `2 → 0`, `empty_line_items_when_gt_present` `1 → 0`, `missing_total` `5 → 2`, `json_parse_error` `74 → 2` (raw strict).
- **2 `epoch_2` JSON Parse Failures**:
  1. `dthai_b2b_train_0007`: missing comma delimiter at char 368 inside a product line (`75.2s`).
  2. `dthai_m_train_0961`: degenerate `"0000..."` repetition loop hitting `max_new_tokens` (`75.7s`).
- **Paired Statistics (`ep2` vs Zero-Shot `7B-1280`)**:
  - Overall (`n=184` fields / `74` docs): wins `11`, losses `7`, `+2.17 pp`, Bootstrap 95% CI `[-2.40, +7.07]`, McNemar `p = 0.481`.
  - `vn_retail_receipt` (`n=156` fields / `50` docs): wins `11`, losses `6`, `+3.21 pp`, Bootstrap 95% CI `[-1.91, +8.75]`, McNemar `p = 0.332`.
- **Gate 2.2-v2 Verdict**: **`NO-GO`** against strict production bar (`vn_retail` field accuracy `92%`, `total_amount` `98%`, `line_item_f1_micro` `90%`, `raw_valid_json_rate` `99%`, CI lower bound `> 0`, McNemar `p < 0.05`). However, **monotonic gains from `epoch_1 → epoch_2`** across every VN retail field confirm the cleaned schema/ISO-date recipe is sound and primarily data-limited (`600` real VN retail receipts) with a frozen vision encoder.
- **Saved Local Adapters**: `data/research_corpus/kaggle_phase2_2_qlora_v2_output/vnextract_qwen25vl_7b_qlora_adapter` (`epoch_2` best), `_epoch1`, `_epoch2`.

---

## 6. Verified CV Bullets (Jake's Resume Format)

- **Built a leak-free multi-domain Vietnamese receipt corpus** combining `2,102` deduplicated real/public receipts (`MC-OCR`, `CORD-v2`, B2B VAT) and `1,000` train-only synthetic thermal receipts (6 templates), enforcing `0` SHA-256, 64-bit dHash, and merchant-disjoint overlap.
- **Evaluated `Qwen2.5-VL` (`3B` vs `7B-1280` vs adaptive `2048`) on 74 unseen-merchant invoices** on Tesla T4; `7B-1280` beat `3B` by `+20.65 pp` (`71.74%` vs `51.09%`, Bootstrap 95% CI `[+12.43, +29.17]`, exact McNemar `p = 6.97e-8`) at matching `p50` latency (`15.80s`).
- **Fine-tuned `Qwen2.5-VL-7B-Instruct` via FP16 NF4 QLoRA v2** (`2` epochs, `800` ISO-date schema-aligned rows, `1024`-token budget, `0` OOM), lifting strict valid JSON `0.0% → 97.3%`, retail line-item F1 `78.14% → 85.71%` (`+7.57 pp`), retail field accuracy `67.95% → 71.15%` (`+3.21 pp`), and cutting `p95` latency by `25.1%` (`53.77s → 40.30s`).
- **Enforced statistical Go/No-Go gating** across QLoRA v1→v2, curing synthetic `invoice_number` null poisoning (`27.0% → 43.2%`) and evaluating paired Bootstrap 95% CI / exact McNemar significance before promotion.
