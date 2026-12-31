# VNExtract-Bench — Vietnamese Invoice KIE Visual-Token Ablation (2026)

> **Research system**: `VNExtract Hybrid KIE` · **Benchmark**: `VNExtract-Bench` (`v1_raw` + documented adjudication overlay)
> **Independent audit verdict**: **CONDITIONAL PASS** — Experiment valid, **Arm B (`1280` budget) frozen (`AMBER`)**, **Arm C (`seller-header crop`) diagnostic (`RED`)**, immediate QLoRA **deferred**.
> **Provenance**: Verified against completed Kaggle Tesla T4 outputs (`vnextract_phase2_1_resolution_ablation.json`, SHA-256 `c9452624595acd296a8d45ac49cb367991a5208fcb9735a108cdc4e2299ab99e`; `vnextract-phase-2-1-resolution-ablation.log`, SHA-256 `895c7899d91f720b915d8248bb41c0fb1abea2834025109c54ab360098c69992`).

---

## 1. Executive Summary

To decide whether to invest GPU compute in synthetic-data QLoRA fine-tuning or first fix visual resolution bottlenecks, we ran a controlled **paired resolution ablation** (`Phase 2.1 v3`) of **Qwen2.5-VL-7B-Instruct (NF4 4-bit)** on a single Tesla T4 across **23 unique real Vietnamese invoices (69 target fields)**.

- **Headline result (verified, zero parse/runtime errors across 46 A/B inferences)**:
  - Increasing median effective visual tokens from **736 → 1,260** (`+71.20%`) raised normalized field accuracy from:
    - **`v1_raw` (immutable original labels)**: `53/69 (76.81%)` → **`57/69 (82.61%)`** (`+5.80 pp`, **25.00% relative field-error reduction**, `16 → 12` errors).
    - **Documented adjudication overlay**: `56/69 (81.16%)` → **`61/69 (88.41%)`** (`+7.25 pp`, **38.46% relative field-error reduction**, `13 → 8` errors).
  - **Invoice number**: `22/23 (95.65%)` → **`23/23 (100%)`** in both scoring policies.
  - **Cost & memory**: Median latency `15.997 s → 18.742 s` (`+17.16%`), p95 `17.211 s → 19.987 s` (`+16.13%`), conservative peak GPU memory **`6.83 GiB`** (`6.88 GiB` with Arm C), strictly on `cuda:0` (`cuda:1 = 0 MiB` allocated/reserved).
- **Decision**: **Freeze Arm B (`AMBER`) and skip blind QLoRA for now.** Both field-level McNemar and document-level sign tests show encouraging directional gains but do **not** reach statistical significance at `α = 0.05`. Meanwhile, error analysis shows that **seller-vs-buyer MST identity (`5/8 = 62.5%` remaining adjudicated errors)** and **hard-rule false reassurance (`4` adjudicated hard-pass errors)** require targeted seller-header handling and mandatory human review — not premature LLM fine-tuning.

---

## 2. Dataset & Experiment Integrity

- **Benchmark size**: 23 unique real Vietnamese invoice images (18 VAT B2B invoices = 54 fields; 5 Sales e-invoices = 15 fields; **69 target fields**: `invoice_number`, `seller_tax_id`, `total_amount`).
- **Source integrity**: All 23 image SHA-256 hashes matched local corpus manifests; 23 unique IDs, 23 unique image hashes, 23 source families.
- **Inference controls**: Image-only zero-shot inference, empty OCR tokens, static prompt (**exact 486 non-visual input tokens on every record**), deterministic generation, balanced execution order (Arm A first on 12 docs, Arm B first on 11 docs).
- **Split disclosure (`eval_split_origin`)**:

| Origin | Docs | Fields | Arm A raw | Arm B raw | Arm A adj | Arm B adj |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `train` | 15 | 45 | 36 | 38 | 38 | 42 |
| `val` | 3 | 9 | 5 | 7 | 6 | 7 |
| `sealed_test` | 5 | 15 | 12 | 12 | 12 | 12 |
| **Total** | **23** | **69** | **53** | **57** | **56** | **61** |

- **Qualifications** (stated explicitly for research rigor):
  1. Mixed-origin reused benchmark (all 23 IDs also appeared in Phase 2); no direct label leakage or fine-tuning occurred, while base-model pretraining contamination remains unknown.
  2. The 5 `sealed_test` invoices showed zero aggregate delta (`12/15` in both arms), so this experiment certifies a **controlled zero-shot visual-token ablation**, **not** proven held-out generalization.
  3. All 5 field overrides in the adjudication overlay (`train_0007`, `test_0000` ×2, `train_0008`, `train_0016`) were visually confirmed against source images; however, `88.41%` must always be reported alongside `82.61%` raw.
  4. Model/processor Hub commit hashes were not recorded in the run log (reproducibility limitation).

---

## 3. Verified NF4 Runtime & Visual-Token Intervention

| Criterion | Verified Result |
| :--- | :--- |
| Model & quantization | `Qwen2.5-VL-7B-Instruct`, runtime 4-bit NF4 (`5,516.6 MiB` model footprint) |
| Device placement | Parameters & buffers exclusively on `cuda:0`; `cuda:1` `0 MiB` allocated / `0 MiB` reserved |
| Peak GPU memory (conservative) | Arm A: **`6.83 GiB`** · Arm B: **`6.83 GiB`** · Arm C: **`6.88 GiB`** (ceiling `13 GiB`) |
| Historical Phase 2 probe | `init_max_pixels = 602112`, grid `[1,64,46]`, **`736` visual tokens** |
| Pre-/post-load processor probes | `768 → 1280 → 768` (`736 → 1260 → 736`); `768 → 1024 → 768` (`736 → 988 → 736`) |
| Budget violations | **0/23** (`visual_tokens == prod(image_grid_thw) // 4 <= budget`) |
| Runtime / JSON parse errors (A & B) | **0/46** runtime, **0/46** parse |

Actual per-document visual-token increases (`23/23` increased, `0` equal/decreased):

| Docs | Arm A grid (tokens) | Arm B grid (tokens) | Visual-token Δ |
| ---: | :--- | :--- | ---: |
| 21 | `[1,64,46]` (`736`) | `[1,84,60]` (`1,260`) | `+71.20%` |
| 2 (`train_0016`, `train_0018`) | `[1,66,46]` (`759`) | `[1,84,58]` (`1,218`) | `+60.47%` |

---

## 4. Quantitative Results

### 4.1 Primary Immutable Benchmark (`v1_raw`)

| Metric | Arm A (`768` budget) | Arm B (`1280` budget) | Change |
| :--- | ---: | ---: | ---: |
| **Normalized field accuracy** | **53/69 (76.81%)** | **57/69 (82.61%)** | **+5.80 pp** |
| Invoice number | 22/23 (95.65%) | 23/23 (100%) | +1 |
| Seller tax ID | 15/23 (65.22%) | 15/23 (65.22%) | 0 |
| Total amount | 16/23 (69.57%) | 19/23 (82.61%) | +3 |
| Complete documents | 12/23 (52.17%) | 13/23 (56.52%) | +1 |
| Sales e-invoice fields | 9/15 (60.00%) | 11/15 (73.33%) | +2 |
| VAT invoice fields | 44/54 (81.48%) | 46/54 (85.19%) | +2 |
| Strict exact match* | 37/69 (53.62%) | 38/69 (55.07%) | +1 |
| Incorrect fields | 16 | 12 | −4 (`−25.00%` rel.) |

*\*Strict exact-match caveat: scores `0/23` total amounts on both arms due to formatting (`168050` vs `168050.0`), so normalized accuracy is the meaningful financial metric.*

### 4.2 Documented Adjudicated Sensitivity Analysis

| Metric | Arm A (`768` budget) | Arm B (`1280` budget) | Change |
| :--- | ---: | ---: | ---: |
| **Normalized field accuracy** | **56/69 (81.16%)** | **61/69 (88.41%)** | **+7.25 pp** |
| Invoice number | 22/23 (95.65%) | 23/23 (100%) | +1 |
| Seller tax ID | 16/23 (69.57%) | 18/23 (78.26%) | +2 |
| Total amount | 18/23 (78.26%) | 20/23 (86.96%) | +2 |
| Complete documents | 14/23 (60.87%) | 16/23 (69.57%) | +2 |
| Sales e-invoice fields | 9/15 (60.00%) | 11/15 (73.33%) | +2 |
| VAT invoice fields | 47/54 (87.04%) | 50/54 (92.59%) | +3 |
| Strict exact match* | 38/69 (55.07%) | 41/69 (59.42%) | +3 |
| Incorrect fields | 13 | 8 | −5 (`−38.46%` rel.) |

### 4.3 Latency & Paired Statistical Tests

| Latency metric | Arm A | Arm B | Δ (B − A) |
| :--- | ---: | ---: | ---: |
| `p50` | 15.997 s | 18.742 s | +2.745 s (`+17.16%`) |
| `p95` | 17.211 s | 19.987 s | +2.777 s (`+16.13%`) |
| Min / Max | 13.939 s / 19.103 s | 16.689 s / 20.727 s | +2.750 s / +1.624 s |
| Combined B+C `p95` | — | — | **27.084 s** |

Arm B was slower on **23/23** paired documents with **+444 MiB** peak allocated memory (`6,253.6 → 6,697.8 MiB`).

| Statistical test (two-sided exact) | Policy | Wins / Losses | p-value |
| :--- | :--- | :---: | ---: |
| Paired field-level McNemar (exploratory) | `v1_raw` | 5 / 1 | `0.21875` |
| Paired field-level McNemar (exploratory) | Adjudicated | 6 / 1 | `0.12500` |
| Document-level paired sign test | `v1_raw` | 3 / 1 | `0.62500` |
| Document-level paired sign test | Adjudicated | 4 / 1 | `0.37500` |

> **Interpretation**: Results are **descriptive and directionally encouraging**; statistical superiority at `α = 0.05` is **not** claimed.

---

## 5. Error Analysis, Arm C Crop Forensics & Hard-Rule Insight

### 5.1 Document-level transitions (`Arm A → Arm B`)

- **Wins**: `train_0001` (total), `train_0005` (invoice + total), `train_0010` (seller MST + negative total `−232,800`), `train_0016` (branch MST `1500202535-016` under adjudication).
- **Regression**: `train_0007` (total `845,618 → 8,456,180`, 10× monetary error under visually confirmed annotation).
- **Remaining Arm B adjudicated errors**: **8 fields across 7 documents** (`0003`, `0004`, `0005`, `0007`, `0011`, `0013`, `0017`). **Seller MST accounts for 5/8 (62.5%)**.

### 5.2 Arm C — Seller-header crop (`RED`, kept diagnostic only)

Three crops triggered, three executed (`0` runtime errors), **0/3 accepted** due to hitting the `max_new_tokens = 96` limit on all three crops:

| Document | Raw crop MST | JSON parse | Outcome | Audit finding |
| :--- | :--- | :--- | :--- | :--- |
| `train_0011` | `030294301` | Failed (truncated) | Rejected | Dropped 1 digit from `0302994301`; Arm B picked buyer MST `0401074707` |
| `train_0013` | `0303923529-003` | Passed | Conflict flagged | Visually correct selling-branch MST (Arm B picked buyer MST `3300688255`); labels still retain parent MST |
| `train_0017` | `0102624215-015` | Failed (truncated) | Rejected | Exact branch MST recovered visually, lost because JSON truncated inside `seller_evidence` |

Arm C proves real visual signal exists on seller headers (`2/3` visually correct raw MST candidates), but stays `RED` because strict parsing rejected `2/3` truncated outputs.

### 5.3 Why Deterministic Validation Is Necessary — But Insufficient Without Humans

| Hard-rule false reassurance | Arm A | Arm B |
| :--- | ---: | ---: |
| Hard-rule passes containing `v1_raw` errors | 4 | 6 |
| Hard-rule passes containing adjudicated errors | 4 | 4 |

On Arm B, `train_0004`, `train_0005`, `train_0011`, and `train_0017` passed deterministic format/math checks while still containing semantic/identity errors (e.g., valid 10-digit buyer MST placed in seller field). This directly validates VNExtract's architecture: **combine fast XML/digital parsers + AI extraction + deterministic Rule Pack 2026 + mandatory human-in-the-loop review (`requires_human_review = True`)**.

---

## 6. Gate Summary & Next Steps

| Configuration | Raw gate | Adjudicated gate | Status |
| :--- | :--- | :--- | :--- |
| Arm A (`768` budget) | RED | RED | Baseline |
| **Arm B (`1280` budget)** | RED | **AMBER** | **Frozen research winner** |
| Arm B + Arm C crop | RED | RED | Diagnostic only (disabled for auto-replace) |

### Production Guardrail Alignment (VNExtract)
- **Fast-lane (`XML TT78` / digital PDF)** bypasses VLM entirely with deterministic parsing (`data/samples/golden_test_set/`, `n=10`).
- **Scanned / image invoices** route to async Worker (`AI_WORKER_URL`, HMAC-signed callbacks) with Split-View BBox Inspector, **Rule Pack 2026** (non-cash 5M/20M thresholds, same-day supplier aggregation, KCT vs 0%), **3-Way Match** reconciliation, **13-column MISA SME.NET 2024** export, and **Read-Only LangGraph Audit Copilot** (ADR-043).
- **Highest-value future research** (before committing GPU to QLoRA): expand fresh held-out evaluation images, standardize branch-MST annotation policy, raise Arm C crop `max_new_tokens` beyond `96`, and target seller-vs-buyer disambiguation.

---

## 7. CV-Ready Statement (Verified)

> Conducted a paired resolution ablation of Qwen2.5-VL-7B-Instruct with NF4 quantization on a single Tesla T4 across 23 Vietnamese invoices and 69 target fields. Increasing median visual tokens from 736 to 1,260 improved normalized extraction accuracy from 76.81% to 82.61% on original annotations and from 81.16% to 88.41% under documented annotation adjudication, with a 17.16% median latency increase and less than 7 GiB observed GPU memory usage.
