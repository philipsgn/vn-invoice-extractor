-- 0002_jobs_and_extractions.sql
-- Schemas for Persistent Job Queue, Extractions, Line Items, Validations, Corrections, and Audit Log

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('pending', 'processing', 'done', 'failed', 'cancelled')),
    progress INTEGER NOT NULL DEFAULT 0,
    stage TEXT DEFAULT 'queued',
    error_message TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    worker_id TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at DATETIME,
    completed_at DATETIME
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_workspace ON jobs(workspace_id);
CREATE INDEX IF NOT EXISTS idx_jobs_document ON jobs(document_id);

CREATE TABLE IF NOT EXISTS extractions (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version INTEGER NOT NULL DEFAULT 1,
    is_current INTEGER NOT NULL DEFAULT 1,
    engine TEXT NOT NULL DEFAULT 'layoutlmv3-ensemble',
    invoice_type TEXT NOT NULL DEFAULT 'HOA_DON_GTGT',
    invoice_number TEXT,
    invoice_series TEXT,
    invoice_date TEXT,
    
    vendor_name TEXT,
    vendor_tax_id TEXT,
    vendor_address TEXT,
    
    buyer_name TEXT,
    buyer_tax_id TEXT,
    buyer_student_id TEXT,
    buyer_address TEXT,
    
    net_amount REAL DEFAULT 0,
    vat_rate TEXT,
    vat_amount REAL DEFAULT 0,
    total_amount REAL NOT NULL DEFAULT 0,
    total_in_words TEXT,
    currency TEXT NOT NULL DEFAULT 'VND',
    payment_method TEXT,
    
    confidence_score REAL NOT NULL DEFAULT 0,
    field_confidences_json TEXT DEFAULT '{}',
    raw_json TEXT NOT NULL DEFAULT '{}',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(document_id, version)
);
CREATE INDEX IF NOT EXISTS idx_extractions_doc_current ON extractions(document_id, is_current);

CREATE TABLE IF NOT EXISTS line_items (
    id TEXT PRIMARY KEY,
    extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    line_no INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL,
    unit TEXT,
    quantity REAL NOT NULL DEFAULT 1.0,
    unit_price REAL NOT NULL DEFAULT 0.0,
    total_amount REAL NOT NULL DEFAULT 0.0,
    vat_rate TEXT,
    vat_amount REAL DEFAULT 0.0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_line_items_extraction ON line_items(extraction_id);

CREATE TABLE IF NOT EXISTS validations (
    id TEXT PRIMARY KEY,
    extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    rule_id TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('Deterministic', 'Semantic')),
    status TEXT NOT NULL CHECK(status IN ('PASS', 'WARNING', 'FAIL')),
    message TEXT NOT NULL,
    details_json TEXT DEFAULT '{}',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_validations_extraction ON validations(extraction_id);

CREATE TABLE IF NOT EXISTS corrections (
    id TEXT PRIMARY KEY,
    extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    user_id TEXT REFERENCES users(id),
    field_name TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    correction_type TEXT NOT NULL CHECK(correction_type IN ('header', 'table', 'footer')),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_corrections_doc ON corrections(document_id);

CREATE TABLE IF NOT EXISTS audit_log (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT REFERENCES users(id),
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    change_diff_json TEXT DEFAULT '{}',
    ip_address TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_audit_log_workspace ON audit_log(workspace_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_created ON audit_log(created_at);
