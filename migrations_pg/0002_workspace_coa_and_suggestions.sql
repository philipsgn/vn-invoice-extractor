-- P1.3: Workspace Chart of Accounts, Vendor Rules & Accounting Suggestions (PostgreSQL)

CREATE TABLE IF NOT EXISTS workspace_accounts (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    account_code TEXT NOT NULL,
    account_name TEXT NOT NULL,
    account_type TEXT NOT NULL DEFAULT 'expense',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, account_code)
);

CREATE INDEX IF NOT EXISTS idx_workspace_accounts_ws ON workspace_accounts(workspace_id);

CREATE TABLE IF NOT EXISTS vendor_account_rules (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    vendor_tax_id TEXT NOT NULL,
    item_keyword TEXT NOT NULL DEFAULT '',
    debit_account TEXT NOT NULL,
    credit_account TEXT NOT NULL,
    support_count INTEGER NOT NULL DEFAULT 1,
    last_approved_by TEXT,
    last_approved_role TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, vendor_tax_id, item_keyword)
);

CREATE INDEX IF NOT EXISTS idx_vendor_account_rules_lookup
    ON vendor_account_rules(workspace_id, vendor_tax_id);

CREATE TABLE IF NOT EXISTS accounting_suggestions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    extraction_id TEXT,
    debit_account TEXT,
    credit_account TEXT,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'ABSTAIN',
    reason_code TEXT NOT NULL,
    source_evidence_json TEXT NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_accounting_suggestions_ws_doc
    ON accounting_suggestions(workspace_id, document_id);
