# P2.1 Period-Close Copilot, Approved Spending Breakdown & Telemetry Redaction Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver P2.1 Period-Close Checklist & Snapshot Service (with idempotency, server-side RBAC, rollback safety, and audit trail), Approved Monthly Spending Breakdown, and PII/MST-redacted Structured Telemetry.

**Architecture:** Dual-Backend schema (`migrations/0014_period_close.sql` + `migrations_pg/0003_period_close.sql`) powering `PeriodCloseService` (`src/services/period_close_service.py`) via `begin_write_lock` + portable `ON CONFLICT` SQL, exposed through `inference/web_app/blueprints/period_close.py`, alongside approved-only spend grouping in `DashboardService` and recursive PII redaction in `src/utils/telemetry.py`.

**Tech Stack:** Python 3.10, Flask, SQLite WAL / PostgreSQL Dual-Backend, Rule Pack 2026, Pytest.

**Spec:** `docs/workspace/MASTER_PLAN_2026_2027.md#8.3`

## Global Constraints

- Tenant isolation enforced on every query via `workspace_id = ?`.
- Portable SQL only (dual-migration `0014` SQLite + `0003` PostgreSQL, `begin_write_lock()`, `ON CONFLICT`).
- Server-side RBAC verified from `memberships` (`WorkspaceService.enforce_access(..., "chief")`) for close/reopen.
- Zero-Trust financial casting; never claim `live accepted` without real cloud verification.

## Review Focus

- Closing a period containing unapproved documents or `FAIL` validations must block with `PERIOD_BLOCKED`.
- Retrying `close_period` with the same `idempotency_key` must replay cleanly without creating duplicate snapshots.
- Any DB failure mid-close must roll back `accounting_periods` so it stays `open`.
- `reopen_period` must reject empty reasons and roles below `chief`.
- `get_approved_monthly_spending_breakdown` must exclude `needs_review` / `rejected` drafts.

---

### Task 1: Dual-Migration `0014` (SQLite) & `0003` (PostgreSQL)
- **Files:** `migrations/0014_period_close.sql`, `migrations_pg/0003_period_close.sql`
- [x] **Step 1:** Create parallel `accounting_periods`, `period_close_snapshots`, `period_close_items` with workspace-scoped UNIQUE constraints and indexes.

### Task 2: `PeriodCloseService` (`src/services/period_close_service.py`)
- **Files:** `src/services/period_close_service.py`
- [x] **Step 1:** Implement `build_checklist`, atomic/idempotent `close_period`, and `reopen_period` with server-side RBAC and `audit_log`.

### Task 3: Authenticated Flask Blueprint (`inference/web_app/blueprints/period_close.py`)
- **Files:** `inference/web_app/blueprints/period_close.py`, `inference/web_app/app.py`
- [x] **Step 1:** Expose `/checklist`, `/close`, `/reopen` and register `period_close_bp` in `app.py`.

### Task 4: Approved Monthly Spending Breakdown & Telemetry Redaction
- **Files:** `src/services/dashboard_service.py`, `src/utils/telemetry.py`
- [x] **Step 1:** Implement `DashboardService.get_approved_monthly_spending_breakdown` (`approved`/`exported` only) and `emit_structured_event` with MST/bank account/email/token redaction.

### Task 5: Tests & Fresh Verification
- **Files:** `tests/test_period_close_and_telemetry.py`
- [x] **Step 1:** Cover blocking, idempotency, rollback, RBAC/API, cross-tenant, approved-only breakdown, and telemetry redaction; run all evaluators + pytest + Node E2E + `git diff --check`.
