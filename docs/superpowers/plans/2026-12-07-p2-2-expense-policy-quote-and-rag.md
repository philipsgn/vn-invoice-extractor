# P2.2 + P2.3 Implementation Plan: Expense Policy Checker, Purchase Quote Comparison, and RAG Search Hardening

**Date**: 2026-12-07
**Scope**: VNExtract Accounting-Firm Automation (`P2.2` Expense Policy Checker + Purchase Quote Comparison, `P2.3` RAG Financial Report Search Hardening)
**Baseline Commit**: `main` @ `223b11ad` (P0 + P1 + P2.1 implemented and verified offline/mock in working tree)

---

## 1. Objectives & Boundaries

1. **P2.2a — Internal Expense Policy Checker (`workspace_expense_policies`)**:
   - Let accounting firms/CFOs define per-workspace internal spending caps and category rules (`warn`, `require_chief_approval`, `disallow`).
   - Strict separation from statutory Regulation-Aware Rule Pack 2026 (`policy_layer="internal_expense_policy"`, `statutory_override_allowed=False`) so internal rules NEVER override or mask tax law compliance (VAT/CIT deductions).
   - Server-side `chief+` RBAC (`WorkspaceService.enforce_access`) on writes + `EXPENSE_POLICY_UPSERTED` in `audit_log` + redacted telemetry.

2. **P2.2b — Purchase Quote Comparison (`purchase_quotes`)**:
   - Store vendor RFQ quotes scoped strictly by `workspace_id`, with cross-tenant guard on `source_document_id`.
   - Rank vendor quotes by total/unit price, calculate spread %, and compare an invoice against the baseline quote (`QUOTE_PRICE_VARIANCE` warning when variance exceeds tolerance; `ABSTAIN_NO_QUOTES` when no quotes exist for RFQ).

3. **P2.3 — RAG Financial Report Search Hardening (`src/rag/*`, `blueprints/rag.py`)**:
   - Replace `getattr(g, "user_id", "usr_admin_default")` with strict `_current_user_id()` (`401 UNAUTHENTICATED` when unauthenticated).
   - Filter out soft-deleted and cross-workspace documents directly in SQL (`LEFT JOIN documents ... AND d.deleted_at IS NULL`) inside `LocalInvoiceVectorStore.search`.
   - Require `workspace_id`, `document_id`, redacted `excerpt` in citations, validate `scope_type="document"` ownership, and abstain explicitly (`INSUFFICIENT_SOURCE_EVIDENCE` / `DOCUMENT_NOT_FOUND_IN_WORKSPACE`) when no workspace evidence matches.

---

## 2. Database Dual-Backend Migrations

- `migrations/0015_expense_policy_and_quotes.sql` (SQLite WAL)
- `migrations_pg/0004_expense_policy_and_quotes.sql` (PostgreSQL)

Tables:
1. `workspace_expense_policies` (`UNIQUE(workspace_id, policy_code)`, index `idx_ws_expense_policies_ws`)
2. `purchase_quotes` (index `idx_purchase_quotes_ws_rfq`, `source_document_id REFERENCES documents(id) ON DELETE SET NULL`)

Portable SQL rules enforced: `begin_write_lock`, `ON CONFLICT ... DO UPDATE`, no `BEGIN IMMEDIATE`, no `INSERT OR`, no `sqlite_master`, no `LIKE` on `TIMESTAMPTZ`.

---

## 3. API Endpoints

- `GET  /api/v1/workspaces/<workspace_id>/expense-policies` (`viewer+`)
- `POST /api/v1/workspaces/<workspace_id>/expense-policies` (`chief+` server-side)
- `GET  /api/v1/workspaces/<workspace_id>/documents/<document_id>/expense-policy-check` (`viewer+`)
- `POST /api/v1/workspaces/<workspace_id>/quotes` (`accountant+`)
- `GET  /api/v1/workspaces/<workspace_id>/quotes/compare` (`viewer+`)
- `rag_bp` routes hardened with strict `401` unauthenticated check and `403` cross-tenant check.

---

## 4. Verification Protocol

1. App import integrity check
2. `tests/test_p2_2_policy_quote_rag.py` (isolated `tmp_path` SQLite, never `data/app.db`)
3. Evaluators: `scripts/eval_golden_xml.py`, `scripts/eval_golden_e2e.py`, `scripts/eval_ocr_synthetic_holdout.py`
4. Full offline regression: `pytest tests/ --ignore=tests/test_all_in_one_sliding_window.py -q` + Node DOM E2E + `git diff --check`
