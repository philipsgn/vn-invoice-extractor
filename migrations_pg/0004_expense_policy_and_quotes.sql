-- P2.2: Workspace Expense Policies & Purchase Quotes (PostgreSQL)

CREATE TABLE IF NOT EXISTS workspace_expense_policies (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    policy_code TEXT NOT NULL,
    policy_name TEXT NOT NULL,
    category_keyword TEXT NOT NULL DEFAULT '',
    max_amount_vnd DOUBLE PRECISION,
    action_on_exceed TEXT NOT NULL DEFAULT 'require_chief_approval',
    is_active INTEGER NOT NULL DEFAULT 1,
    updated_by TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, policy_code)
);

CREATE INDEX IF NOT EXISTS idx_ws_expense_policies_ws
    ON workspace_expense_policies(workspace_id, is_active);

CREATE TABLE IF NOT EXISTS purchase_quotes (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    rfq_code TEXT NOT NULL,
    vendor_name TEXT NOT NULL,
    vendor_tax_id TEXT NOT NULL DEFAULT '',
    item_name TEXT NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    quantity DOUBLE PRECISION NOT NULL DEFAULT 1,
    unit_price_vnd DOUBLE PRECISION NOT NULL,
    total_amount_vnd DOUBLE PRECISION NOT NULL,
    quote_date TEXT NOT NULL DEFAULT '',
    source_document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_purchase_quotes_ws_rfq
    ON purchase_quotes(workspace_id, rfq_code);
