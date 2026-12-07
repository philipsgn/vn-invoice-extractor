# VNExtract Context Lock (`AGENTS.md`) & PRD 2027 Synchronization Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Synchronize `AGENTS.md` (Context Lock) and `PRD.md` with the finalized VNExtract Product & AI Engineering Roadmap 2027, `n=10` Golden XML + E2E evaluators, and honest capability statuses.

**Architecture:** Documentation-only alignment connecting the root Context Lock (`AGENTS.md`) and Product Requirements Document (`PRD.md`) to the authoritative Evidence Matrix and P0/P1/P2 roadmap in `docs/workspace/MASTER_PLAN_2026_2027.md`. Preserves all hardware, Zero-Trust, Dual-Backend, and RBAC invariants without altering code, tests, fixtures, or deploy configs.

**Tech Stack:** Markdown documentation, Git (`git diff --check`), existing CLI evaluators (`scripts/eval_golden_xml.py`, `scripts/eval_golden_e2e.py`).

**Spec:** `docs/workspace/MASTER_PLAN_2026_2027.md#8-product--ai-engineering-roadmap-2027-accounting-firm-multi-workspace--planned`

## Global Constraints

- Keep `v2.0.1` local baseline + `v3.0` Cloud Split (`implemented`, `offline/mock verified`, `deployed`; `live accepted` tracked separately).
- Target hardware invariants remain `torch.set_num_threads(2)`, `OMP/MKL/OPENBLAS/NUMEXPR_NUM_THREADS=2`, single `inference_lock`.
- Dual-Backend SQL portability and parallel `migrations/` + `migrations_pg/` rule remains mandatory.
- Zero-Trust financial casting via `_safe_cast_to_numeric` and human approval (`chief`/`admin`/`director`) before export.
- Never report `"production-ready"`, `"100% accurate"`, or `"live accepted"` without real verification evidence.

## Review Focus

- `AGENTS.md` still citing `data/samples/golden_test_set/` without referencing `eval_golden_xml.py` (`n=10`) or `eval_golden_e2e.py` in Section 7 Integrity Check.
- `AGENTS.md` Section 7 suggesting bare `pytest tests/ -v` without clarifying the local untracked NaN checkpoint behavior (`test_all_in_one_sliding_window.py`).
- `PRD.md` Section 0 treating internal SME accountants and accounting firms equally instead of prioritizing multi-workspace Accounting Firms as the primary ICP.
- `PRD.md` Section 2 KPI table still citing `3/3` / `golden_test_set_v1` instead of `10/10` / `golden_test_set_v2` and `4/4 check` isolated E2E.
- `PRD.md` Section 5 omitting the locked `planned` 2027 Roadmap (P0/P1/P2) and explicit out-of-scope boundaries (Cash Flow Forecast, Budget Variance, DocVQA/VLM).

---

### Task 1: Synchronize Context Lock (`AGENTS.md`)

**Files:**
- Modify: `AGENTS.md:3`
- Modify: `AGENTS.md:142-155`

**Interfaces:**
- Consumes: `docs/workspace/MASTER_PLAN_2026_2027.md#8`
- Produces: Updated Context Lock header & Section 7 Integrity Check command block

- [x] **Step 1: Update `AGENTS.md` header summary**
  Update line 3 to reflect Accounting Firm multi-workspace Golden Flow focus, `n=10` synthetic TT78 XML fixtures + isolated E2E evaluator, and pointer to `planned` Roadmap 2027.
- [x] **Step 2: Update `AGENTS.md` Section 7 Integrity Check commands**
  Include `python scripts/eval_golden_xml.py`, `python scripts/eval_golden_e2e.py`, `python -m pytest tests/ --ignore=tests/test_all_in_one_sliding_window.py -q` (noting local NaN checkpoint behavior), `node --test ...`, and `git diff --check`.
- [x] **Step 3: Verify formatting**
  Run `git diff --check` and confirm exit code `0`.

### Task 2: Synchronize Product Requirements (`PRD.md`)

**Files:**
- Modify: `PRD.md:8-17`
- Modify: `PRD.md:26-36`
- Modify: `PRD.md:111-120`

**Interfaces:**
- Consumes: `docs/workspace/MASTER_PLAN_2026_2027.md#8`, `data/samples/golden_test_set/expected_golden.json`
- Produces: Synchronized ICP, KPI table (`n=10` XML + `4/4` E2E), and Section 5 Roadmap 2027 (`planned`)

- [x] **Step 1: Prioritize Accounting Firm ICP in `PRD.md` Section 0**
  Highlight **Công ty Dịch vụ Kế toán** managing multiple SMEs (`multi-workspace`) as the primary target user.
- [x] **Step 2: Update KPI table in `PRD.md` Section 2**
  Update XML TT78 KPI rows to `10/10` (`golden_test_set_v2`, `scripts/eval_golden_xml.py`) and add `Golden Flow E2E (SQLite cô lập)` (`4/4 check`, `scripts/eval_golden_e2e.py`), preserving separation from PDF/image OCR.
- [x] **Step 3: Append Roadmap 2027 (`planned`) to `PRD.md` Section 5**
  Add item 5 summarizing P0, P1 (3 modules), P2, and explicit Out-of-Scope 2027 items, linking to `docs/workspace/MASTER_PLAN_2026_2027.md#8`.
- [x] **Step 4: Verify formatting**
  Run `git diff --check` and confirm exit code `0`.
