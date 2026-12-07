-- P2.1: Accounting Period Close Checklist & Immutable Snapshots (PostgreSQL)

CREATE TABLE IF NOT EXISTS accounting_periods (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    period_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    closed_by TEXT,
    closed_at TIMESTAMPTZ,
    reopened_by TEXT,
    reopened_at TIMESTAMPTZ,
    reopen_reason TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, period_key)
);

CREATE INDEX IF NOT EXISTS idx_accounting_periods_ws
    ON accounting_periods(workspace_id, period_key);

CREATE TABLE IF NOT EXISTS period_close_snapshots (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    period_id TEXT NOT NULL REFERENCES accounting_periods(id) ON DELETE CASCADE,
    idempotency_key TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, period_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_period_close_snapshots_ws_period
    ON period_close_snapshots(workspace_id, period_id);

CREATE TABLE IF NOT EXISTS period_close_items (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    period_id TEXT NOT NULL REFERENCES accounting_periods(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    item_type TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    message TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_period_close_items_ws_period
    ON period_close_items(workspace_id, period_id);
