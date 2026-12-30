# Hybrid 2-Tier Vietnamese Invoice KIE (9x% Research) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Push real-world Vietnamese invoice/receipt Key Information Extraction (KIE) toward 9x% accuracy through a reproducible, zero-leakage public corpus benchmark comparing LayoutLMv3 49-BIO (baseline) against a compact VLM challenger, then combining both in a verified 2-tier Hybrid Cascaded Extractor.

**Architecture:**
- **Tier 1 (Fast / BBox-Preserving Baseline):** `PaddleOCR → VietOCR → LayoutLMv3 FP32 49-BIO + Phase 4A/4B guards` (`preprocess_invoice_image`, `ColumnTableExtractor`, `vietnamese_spell_refiner`, `extraction_quality_guard`).
- **Tier 2 (Hard-Case VLM Challenger):** `BaseExtractor`-compatible compact VLM (`Qwen2.5-VL-3B-Instruct` or `PaddleOCR-VL-0.9B`) with strict JSON schema decoding + OCR token BBox grounding + Rule Pack 2026 arithmetic/MST checks.
- **Hybrid Router:** Invokes Tier 2 only when Tier 1 triggers `TABLE_NUMERIC_CONFLICT`, arithmetic mismatch (`> 1.000đ`), `UNRESOLVED_SELLER_MST`, `INVALID_VAT_RATE`, or severe image degradation — preserving Tier 1 speed/BBox on clean invoices while preventing silent hallucination (`false_green_count == 0`).

**Tech Stack:** Python 3.10, `huggingface_hub`, `Pillow`, `numpy`, Hugging Face Datasets Server REST API, existing VNExtract pipeline (`inference/web_app/app.py`, `src/rules/*`, `scripts/eval_real_invoice_holdout.py`), Kaggle T4/P100 GPU (for Phase R3/R5), Codex CLI (`read-only` verification gates).

**Spec:** Approved in conversation on 2026-12-30 (Research Pivot: Hybrid 2-Tier KIE 9x%, public Vietnamese datasets with strict layout verification and zero train/test leakage).

## Global Constraints

- Store all downloaded research images/annotations strictly inside git-ignored `data/research_corpus/` (never commit raw third-party datasets to GitHub).
- Use ONLY publicly accessible, non-gated datasets and public sample documents (no credential bypass, no CAPTCHA bypass, no private scraping).
- Keep `requirements-vercel.txt` untouched and zero heavy ML dependencies added to the Vercel serverless runtime.
- Clamp CPU threads (`OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=2`, `NUMEXPR_NUM_THREADS=2`).
- Never touch `data/app.db` or commit `.agents/skills/` / `.playwright-mcp/`.
- Zero leakage invariant: `train`, `val`, and `sealed_test` MUST have `0` overlapping SHA-256 hashes, `0` overlapping `source_family_id` clusters, AND `0` cross-split pairs with dHash Hamming distance `<= 4` (verified by exact union-find connected components).
- Honesty invariant: Always separate `vn_vat_b2b` (TT78 `1C/1K` B2B VAT invoices), `vn_sales_einvoice` (TT78 `2C/2K` formal sales e-invoices), and `vn_retail_receipt` (MC-OCR/POS bills) and NEVER claim retail or sales-invoice scores prove B2B GTGT accuracy.

## Review Focus

1. Non-invoice noise sneaking in from multi-domain OCR datasets (e.g., ID cards, book pages, screenshots) — must be rejected by `classify_invoice_layout`.
2. Near-duplicate mobile photos (re-encoded/resized copies of the same receipt) leaking across `train` and `sealed_test` — must be grouped by exact union-find connected components at dHash `<= 4` into a single `source_family_id` before splitting (note: dHash distances 5–6 may still appear across splits for visually distinct templates of the same chain and are disclosed in the audit report).
3. Blank, tiny, or corrupted image files poisoning benchmark denominators — must be caught by `validate_image_quality`.
4. Retail receipt vs B2B GTGT schema mismatch (receipts lack buyer MST/KCT) — must preserve explicit `layout_cohort` labels and report metrics per cohort.
5. VLM hallucinating plausible totals/MST during Phase R3/R4 — must verify against arithmetic tolerance (`<= 1.000đ`), MST 10/13 digits, and Rule Pack 2026 before marking GREEN.

---

### Phase R1: Public Vietnamese Invoice Corpus Collection, Layout Verification & Zero-Leakage Splits

**Files:**
- Modify: `.gitignore` (explicitly list `data/research_corpus/`)
- Create: `scripts/research/verify_corpus_layout.py`
- Create: `scripts/research/collect_public_vn_invoices.py`
- Test: `tests/test_research_corpus_pipeline.py`
- Generated (git-ignored): `data/research_corpus/corpus_audit_report.json`, `train.jsonl`, `val.jsonl`, `sealed_test.jsonl`, `manifest.json`

**Interfaces:**
- `compute_dhash(img) -> str`
- `hamming_distance(h1: str, h2: str) -> int`
- `classify_invoice_layout(text_blob: str, metadata: dict | None = None) -> tuple[str, list[str]]`
- `validate_image_quality(img_path: Path) -> tuple[bool, dict]`
- `build_zero_leakage_splits(records: list[dict], *, seed: int = 20261230, test_ratio: float = 0.2, val_ratio: float = 0.1) -> dict`

- [ ] **Step 1:** Probe disk space and accessible Hugging Face public dataset schemas.
- [ ] **Step 2:** Implement `verify_corpus_layout.py` and `collect_public_vn_invoices.py`.
- [ ] **Step 3:** Add unit tests in `tests/test_research_corpus_pipeline.py` and verify green.
- [ ] **Step 4:** Collect corpus (`--max-per-source`), generate `corpus_audit_report.json` and splits, and visually inspect 3–4 `sealed_test` images.
- [ ] **Step 5:** Pass independent Codex CLI read-only audit (`Gate R1`: `0 P0 / 0 P1 / 0 P2`).

---

### Phase R2: Baseline Benchmark & Error Decomposition (LayoutLMv3 FP32 + Phase 4B)

**Files:**
- Create: `scripts/research/run_kie_benchmark.py`
- Test: `tests/test_research_kie_benchmark.py`

**Deliverables:**
- Run current `PaddleOCR -> VietOCR -> LayoutLMv3 FP32 + Phase 4A/4B` on `sealed_test.jsonl` separated by `vn_vat_b2b` and `vn_retail_receipt`.
- Report Critical-Field Exact Match, Line-Item F1, False-Green Rate, p50/p95 latency, and 4-bucket error attribution *(OCR error vs LayoutLMv3 BIO error vs Table parser error vs Image degradation)*.
- **Gate R2:** Codex CLI audits metric definitions, denominators, and zero-leakage compliance.

---

### Phase R3: Compact VLM Challenger Benchmark (`Qwen2.5-VL-3B` / `PaddleOCR-VL-0.9B`)

**Files:**
- Create: `src/extractors/vlm_challenger.py` (implements `BaseExtractor`)
- Create: `kaggle/benchmark_vlm_vs_layoutlmv3.ipynb`
- Test: `tests/test_vlm_challenger.py`

**Deliverables:**
- Head-to-head comparison on the exact same `sealed_test.jsonl` split with strict schema validation, arithmetic/MST verification, and latency/VRAM logging.
- **Gate R3:** Codex CLI audits fairness of comparison and hallucination guards.

---

### Phase R4: Hybrid 2-Tier Cascaded Extractor (`HybridCascadedExtractor`)

**Files:**
- Create: `src/extractors/hybrid_cascaded_extractor.py`
- Test: `tests/test_hybrid_cascaded_extractor.py`

**Deliverables:**
- Tier 1 (`LayoutLMv3 FP32 + Phase 4B`) → Router (`ExtractionQualityGuard` + math/MST/table conflict) → Tier 2 (VLM fallback) → Token-level BBox re-grounding + Rule Pack 2026 verification.
- Ablation table: `LayoutLMv3 only` vs `VLM only` vs `Hybrid 2-Tier` (accuracy, Tier-2 trigger %, false-green rate, latency).
- **Gate R4:** Codex CLI audits routing logic, BBox re-grounding, and zero auto-approve invariants.

---

### Phase R5: Targeted Fine-Tuning & Reproducible Research Report

**Files:**
- Create: `kaggle/finetune_hybrid_targeted.ipynb` (LoRA VLM or real-data LayoutLMv3 targeted solely at residual R4 errors)
- Create: `docs/research/VN_INVOICE_KIE_BENCHMARK_2026.md`

**Deliverables:**
- Execute 1–2 focused Kaggle GPU runs only on verified real-data residual error buckets to push target accuracy to 9x%.
- Publish reproducible benchmark tables, error taxonomy, dataset provenance, and limitations.
