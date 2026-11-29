-- 0003_reconciliation.sql
-- 3-Layer Reconciliation tables: Internal Checks, Duplicates, and Bank Statement Matching

CREATE TABLE IF NOT EXISTS bank_transactions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
    transaction_date TEXT NOT NULL,
    amount INTEGER NOT NULL, -- Integer amount in VND (Dong)
    description TEXT NOT NULL,
    reference_no TEXT,
    counterpart_name TEXT,
    counterpart_account TEXT,
    raw_json TEXT DEFAULT '{}',
    is_reconciled INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_bank_tx_ws ON bank_transactions(workspace_id);
CREATE INDEX IF NOT EXISTS idx_bank_tx_doc ON bank_transactions(document_id);
CREATE INDEX IF NOT EXISTS idx_bank_tx_date ON bank_transactions(transaction_date);
CREATE INDEX IF NOT EXISTS idx_bank_tx_amount ON bank_transactions(amount);

CREATE TABLE IF NOT EXISTS reconciliations (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    extraction_id TEXT REFERENCES extractions(id) ON DELETE CASCADE,
    reconcile_status TEXT NOT NULL CHECK(reconcile_status IN ('matched', 'suggested', 'unmatched', 'duplicate_flagged', 'manual_matched')),
    match_score REAL NOT NULL DEFAULT 0.0,
    
    -- Bank statement match details
    bank_transaction_id TEXT REFERENCES bank_transactions(id) ON DELETE SET NULL,
    bank_statement_doc_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    bank_ref TEXT,
    bank_date TEXT,
    bank_amount INTEGER,
    
    -- Duplicate detection details
    exact_duplicate_hash TEXT,
    duplicate_doc_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    near_duplicate_doc_ids_json TEXT DEFAULT '[]',
    
    -- Accounting suggestions
    accounting_debit TEXT NOT NULL DEFAULT '642',
    accounting_credit TEXT NOT NULL DEFAULT '112',
    accounting_note TEXT,
    
    -- Status and metadata
    is_tt219_cleared INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(document_id)
);
CREATE INDEX IF NOT EXISTS idx_reconcile_ws ON reconciliations(workspace_id);
CREATE INDEX IF NOT EXISTS idx_reconcile_doc ON reconciliations(document_id);
CREATE INDEX IF NOT EXISTS idx_reconcile_status ON reconciliations(reconcile_status);
CREATE INDEX IF NOT EXISTS idx_reconcile_bank_tx ON reconciliations(bank_transaction_id);
