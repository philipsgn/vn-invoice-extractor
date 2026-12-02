-- 0001_v3_postgres_full.sql
-- VNExtract v3 Complete PostgreSQL / Supabase Schema (28 domain tables + schema_migrations = 29 tables)
-- Ported faithfully from SQLite migrations 0001..0012 (ADR-030, ADR-031, ADR-032, ADR-039)

-- 1. Core Users, Workspaces, Memberships, Folders, Documents (0001, 0006, 0008, 0009)
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL,
    avatar_url TEXT,
    role TEXT NOT NULL CHECK (role IN ('admin', 'chief', 'director', 'auditor', 'accountant', 'viewer')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    slug TEXT UNIQUE NOT NULL,
    description TEXT,
    owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    settings_json TEXT DEFAULT '{}',
    invite_code TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_workspaces_owner ON workspaces(owner_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_workspaces_invite_code ON workspaces(invite_code);

CREATE TABLE IF NOT EXISTS memberships (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('admin', 'chief', 'director', 'auditor', 'accountant', 'viewer')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (workspace_id, user_id)
);

CREATE TABLE IF NOT EXISTS folders (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    parent_id TEXT REFERENCES folders(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('smart', 'custom')),
    icon TEXT NOT NULL DEFAULT 'folder',
    filter_rules_json TEXT DEFAULT '{}',
    deleted_at TIMESTAMPTZ DEFAULT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (workspace_id, parent_id, name)
);
CREATE INDEX IF NOT EXISTS idx_folders_workspace ON folders(workspace_id);
CREATE INDEX IF NOT EXISTS idx_folders_parent ON folders(parent_id);
CREATE INDEX IF NOT EXISTS idx_folders_deleted ON folders(deleted_at);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    folder_id TEXT REFERENCES folders(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size BIGINT NOT NULL,
    mime_type TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    doc_type TEXT NOT NULL DEFAULT 'invoice_image',
    page_count INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK (status IN ('uploaded', 'queued', 'processing', 'extracted', 'needs_review', 'approved', 'rejected', 'failed', 'exported')),
    deleted_at TIMESTAMPTZ DEFAULT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_documents_workspace ON documents(workspace_id);
CREATE INDEX IF NOT EXISTS idx_documents_folder ON documents(folder_id);
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(file_hash);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
CREATE INDEX IF NOT EXISTS idx_documents_deleted ON documents(deleted_at);
CREATE INDEX IF NOT EXISTS idx_documents_status_ws ON documents(workspace_id, status, deleted_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_ws_id ON documents(workspace_id, id);

INSERT INTO users (id, email, password_hash, full_name, avatar_url, role)
VALUES (
    'usr_admin_default',
    'tanphat@example.com',
    'pbkdf2:sha256:260000$RQOxk95JRESgf9Ue$10c205925c50557f1a9c67873d7bc72219547f024f647df1d430a6df6196924e',
    'Phan Tấn Phát',
    '',
    'admin'
)
ON CONFLICT (id) DO NOTHING;

-- 2. Jobs, Extractions, Line Items, Validations, Corrections, Audit Log (0002, 0006, 0007)
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('pending', 'processing', 'done', 'failed', 'cancelled')),
    progress INTEGER NOT NULL DEFAULT 0,
    stage TEXT DEFAULT 'queued',
    error_message TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    worker_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ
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

    net_amount DOUBLE PRECISION DEFAULT 0,
    vat_rate TEXT,
    vat_amount DOUBLE PRECISION DEFAULT 0,
    total_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    total_in_words TEXT,
    currency TEXT NOT NULL DEFAULT 'VND',
    payment_method TEXT,

    confidence_score DOUBLE PRECISION NOT NULL DEFAULT 0,
    field_confidences_json TEXT DEFAULT '{}',
    raw_json TEXT NOT NULL DEFAULT '{}',
    semantic_audit TEXT DEFAULT '{}',
    confidence_summary TEXT DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (document_id, version)
);
CREATE INDEX IF NOT EXISTS idx_extractions_doc_current ON extractions(document_id, is_current);
CREATE INDEX IF NOT EXISTS idx_extractions_date_total ON extractions(invoice_date, total_amount);
CREATE INDEX IF NOT EXISTS idx_extractions_vendor ON extractions(vendor_tax_id, total_amount);

CREATE TABLE IF NOT EXISTS line_items (
    id TEXT PRIMARY KEY,
    extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    line_no INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL,
    unit TEXT,
    quantity DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    unit_price DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    total_amount DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    vat_rate TEXT,
    vat_amount DOUBLE PRECISION DEFAULT 0.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_line_items_extraction ON line_items(extraction_id);

CREATE TABLE IF NOT EXISTS validations (
    id TEXT PRIMARY KEY,
    extraction_id TEXT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    rule_id TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('Deterministic', 'Semantic')),
    status TEXT NOT NULL CHECK (status IN ('PASS', 'WARNING', 'FAIL')),
    message TEXT NOT NULL,
    details_json TEXT DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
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
    correction_type TEXT NOT NULL CHECK (correction_type IN ('header', 'table', 'footer')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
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
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_audit_log_workspace ON audit_log(workspace_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_created ON audit_log(created_at);

-- 3. 3-Layer Reconciliation & Bank Statements (0003)
CREATE TABLE IF NOT EXISTS bank_transactions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
    transaction_date TEXT NOT NULL,
    amount BIGINT NOT NULL,
    description TEXT NOT NULL,
    reference_no TEXT,
    counterpart_name TEXT,
    counterpart_account TEXT,
    raw_json TEXT DEFAULT '{}',
    is_reconciled INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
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
    reconcile_status TEXT NOT NULL CHECK (reconcile_status IN ('matched', 'suggested', 'unmatched', 'duplicate_flagged', 'manual_matched')),
    match_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    bank_transaction_id TEXT REFERENCES bank_transactions(id) ON DELETE SET NULL,
    bank_statement_doc_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    bank_ref TEXT,
    bank_date TEXT,
    bank_amount BIGINT,
    exact_duplicate_hash TEXT,
    duplicate_doc_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    near_duplicate_doc_ids_json TEXT DEFAULT '[]',
    accounting_debit TEXT NOT NULL DEFAULT '642',
    accounting_credit TEXT NOT NULL DEFAULT '112',
    accounting_note TEXT,
    is_tt219_cleared INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (document_id)
);
CREATE INDEX IF NOT EXISTS idx_reconcile_ws ON reconciliations(workspace_id);
CREATE INDEX IF NOT EXISTS idx_reconcile_doc ON reconciliations(document_id);
CREATE INDEX IF NOT EXISTS idx_reconcile_status ON reconciliations(reconcile_status);
CREATE INDEX IF NOT EXISTS idx_reconcile_bank_tx ON reconciliations(bank_transaction_id);

-- 4. Export Batches (0004)
CREATE TABLE IF NOT EXISTS export_batches (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    batch_type TEXT NOT NULL CHECK (batch_type IN ('misa_sme_2024', 'vat_report', 'raw_csv')),
    filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size BIGINT NOT NULL DEFAULT 0,
    file_hash TEXT NOT NULL,
    document_count INTEGER NOT NULL DEFAULT 0,
    document_ids_json TEXT NOT NULL DEFAULT '[]',
    filters_json TEXT DEFAULT '{}',
    status TEXT NOT NULL CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_export_batches_ws ON export_batches(workspace_id);
CREATE INDEX IF NOT EXISTS idx_export_batches_user ON export_batches(user_id);
CREATE INDEX IF NOT EXISTS idx_export_batches_created ON export_batches(created_at);

-- 5. RAG Knowledge Bases & Copilot Sessions (0005)
CREATE TABLE IF NOT EXISTS knowledge_bases (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    folder_id TEXT REFERENCES folders(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    description TEXT,
    doc_types_json TEXT DEFAULT '["all"]',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_kb_workspace ON knowledge_bases(workspace_id);
CREATE INDEX IF NOT EXISTS idx_kb_folder ON knowledge_bases(folder_id);

CREATE TABLE IF NOT EXISTS rag_chunks (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    kb_id TEXT REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
    chunk_type TEXT NOT NULL CHECK (chunk_type IN ('header', 'line_item', 'footer', 'text_passage', 'legal_clause')),
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    embedding_blob BYTEA,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_rag_chunks_ws_kb ON rag_chunks(workspace_id, kb_id);
CREATE INDEX IF NOT EXISTS idx_rag_chunks_doc ON rag_chunks(document_id);
CREATE INDEX IF NOT EXISTS idx_rag_chunks_type ON rag_chunks(chunk_type);

CREATE TABLE IF NOT EXISTS copilot_sessions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Phiên trò chuyện mới',
    scope_type TEXT NOT NULL DEFAULT 'workspace' CHECK (scope_type IN ('workspace', 'folder', 'document')),
    scope_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_copilot_sessions_ws ON copilot_sessions(workspace_id);
CREATE INDEX IF NOT EXISTS idx_copilot_sessions_user ON copilot_sessions(user_id);

CREATE TABLE IF NOT EXISTS copilot_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES copilot_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    intent TEXT,
    citations_json TEXT DEFAULT '[]',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_copilot_messages_session ON copilot_messages(session_id);

-- 6. Enterprise Sessions & Lockouts (0008)
CREATE TABLE IF NOT EXISTS user_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    csrf_token TEXT NOT NULL,
    ip_address TEXT,
    user_agent TEXT,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_user_sessions_token_hash ON user_sessions(token_hash);
CREATE INDEX IF NOT EXISTS idx_user_sessions_user_id ON user_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_user_sessions_expires ON user_sessions(expires_at);

CREATE TABLE IF NOT EXISTS auth_lockouts (
    email TEXT PRIMARY KEY,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ DEFAULT NULL,
    last_attempt_ip TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 7. SP27AI28 Workslop Guard + Postgres tsvector GIN Search (0009, 0010)
CREATE TABLE IF NOT EXISTS evidence_units (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL,
    source_version INTEGER NOT NULL DEFAULT 1,
    unit_type TEXT NOT NULL CHECK (unit_type IN ('field', 'table_row', 'table_cell', 'paragraph')),
    locator_json TEXT NOT NULL DEFAULT '{}',
    header_path TEXT DEFAULT '',
    text_content TEXT NOT NULL,
    normalized_value DOUBLE PRECISION,
    unit TEXT DEFAULT '',
    period TEXT DEFAULT '',
    content_hash TEXT NOT NULL,
    search_tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('simple', coalesce(text_content, '') || ' ' || coalesce(header_path, ''))
    ) STORED,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_evidence_units_ws_doc_ver
    ON evidence_units(workspace_id, document_id, source_version);
CREATE INDEX IF NOT EXISTS idx_evidence_units_hash
    ON evidence_units(workspace_id, document_id, content_hash);
CREATE INDEX IF NOT EXISTS idx_evidence_units_tsv
    ON evidence_units USING GIN (search_tsv);

CREATE TABLE IF NOT EXISTS verification_runs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    draft_document_id TEXT NOT NULL,
    draft_version INTEGER NOT NULL DEFAULT 1,
    reference_manifest_json TEXT NOT NULL DEFAULT '[]',
    idempotency_key TEXT NOT NULL,
    pipeline_version TEXT NOT NULL DEFAULT 'workslop_v2a_fast_offline',
    config_hash TEXT NOT NULL DEFAULT '',
    retrieval_mode TEXT NOT NULL DEFAULT 'fts5_bm25',
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    summary_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMPTZ,
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, idempotency_key),
    FOREIGN KEY (workspace_id, draft_document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_verif_runs_ws_draft_created
    ON verification_runs(workspace_id, draft_document_id, created_at);

CREATE TABLE IF NOT EXISTS document_claims (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    claim_text TEXT NOT NULL,
    claim_type TEXT NOT NULL DEFAULT 'numeric' CHECK (claim_type IN ('numeric', 'table', 'date', 'entity', 'text')),
    subject TEXT DEFAULT '',
    attribute TEXT DEFAULT '',
    anchor_json TEXT NOT NULL DEFAULT '{}',
    normalized_value DOUBLE PRECISION,
    unit TEXT DEFAULT '',
    period TEXT DEFAULT '',
    qualifier TEXT DEFAULT '',
    verdict TEXT NOT NULL DEFAULT 'Unverified' CHECK (verdict IN ('Supported', 'Contradicted', 'Unverified')),
    severity TEXT NOT NULL DEFAULT 'MEDIUM' CHECK (severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    severity_score DOUBLE PRECISION NOT NULL DEFAULT 0.5,
    reason_code TEXT NOT NULL DEFAULT 'INSUFFICIENT_EVIDENCE',
    explanation TEXT NOT NULL DEFAULT '',
    review_status TEXT NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending', 'confirmed', 'dismissed', 'needs_edit')),
    review_note TEXT DEFAULT '',
    reviewed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, run_id, ordinal),
    FOREIGN KEY (workspace_id, run_id) REFERENCES verification_runs(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_doc_claims_ws_run
    ON document_claims(workspace_id, run_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_doc_claims_verdict
    ON document_claims(workspace_id, verdict, severity);

CREATE TABLE IF NOT EXISTS claim_evidences (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    claim_id TEXT NOT NULL,
    evidence_unit_id TEXT,
    source_document_id TEXT NOT NULL,
    source_version INTEGER NOT NULL DEFAULT 1,
    locator_json TEXT NOT NULL DEFAULT '{}',
    excerpt TEXT NOT NULL DEFAULT '',
    normalized_value DOUBLE PRECISION,
    unit TEXT DEFAULT '',
    retrieval_method TEXT NOT NULL DEFAULT 'fts5_bm25',
    rank INTEGER NOT NULL DEFAULT 1,
    score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    relation TEXT NOT NULL DEFAULT 'context' CHECK (relation IN ('supports', 'contradicts', 'neutral', 'context')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (workspace_id, claim_id) REFERENCES document_claims(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, source_document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_claim_evid_ws_claim_rank
    ON claim_evidences(workspace_id, claim_id, rank);
CREATE INDEX IF NOT EXISTS idx_claim_evid_source
    ON claim_evidences(workspace_id, source_document_id, source_version);

CREATE TABLE IF NOT EXISTS verification_source_snapshots (
    workspace_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    source_version INTEGER NOT NULL CHECK (source_version >= 1),
    payload_json TEXT NOT NULL,
    PRIMARY KEY (workspace_id, document_id, source_version),
    FOREIGN KEY (workspace_id, document_id)
        REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);

-- 8. MVP 3: 3-Way Match + Tenant Integrity Triggers (0011, 0012)
CREATE TABLE IF NOT EXISTS match_runs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('running', 'completed', 'failed')),
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    scope_json TEXT NOT NULL DEFAULT '{}',
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMPTZ,
    UNIQUE (workspace_id, id)
);
CREATE INDEX IF NOT EXISTS idx_match_runs_ws_created
    ON match_runs(workspace_id, created_at);

CREATE TABLE IF NOT EXISTS match_links (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    run_id TEXT,
    link_type TEXT NOT NULL CHECK (link_type IN ('po_invoice', 'invoice_payment', 'po_payment')),
    invoice_document_id TEXT,
    invoice_source_version INTEGER NOT NULL DEFAULT 1,
    po_document_id TEXT,
    po_source_version INTEGER,
    payment_kind TEXT CHECK (payment_kind IN ('bank_tx', 'bank_voucher')),
    bank_transaction_id TEXT REFERENCES bank_transactions(id) ON DELETE CASCADE,
    payment_document_id TEXT,
    payment_source_version INTEGER,
    status TEXT NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'partial', 'matched', 'conflict', 'reviewed', 'voided')),
    match_tier TEXT NOT NULL DEFAULT 'exact' CHECK (match_tier IN ('exact', 'partial', 'fuzzy', 'manual')),
    score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    review_note TEXT DEFAULT '',
    reviewed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, run_id) REFERENCES match_runs(workspace_id, id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (workspace_id, invoice_document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, po_document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, payment_document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_match_links_ws_inv
    ON match_links(workspace_id, invoice_document_id, status);
CREATE INDEX IF NOT EXISTS idx_match_links_ws_po
    ON match_links(workspace_id, po_document_id, status);
CREATE INDEX IF NOT EXISTS idx_match_links_ws_run
    ON match_links(workspace_id, run_id);

CREATE TABLE IF NOT EXISTS payment_allocations (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    match_link_id TEXT NOT NULL,
    invoice_document_id TEXT NOT NULL,
    invoice_source_version INTEGER NOT NULL DEFAULT 1,
    payment_kind TEXT NOT NULL CHECK (payment_kind IN ('bank_tx', 'bank_voucher')),
    bank_transaction_id TEXT REFERENCES bank_transactions(id) ON DELETE CASCADE,
    payment_document_id TEXT,
    payment_source_version INTEGER NOT NULL DEFAULT 1,
    allocated_amount_vnd DOUBLE PRECISION NOT NULL CHECK (allocated_amount_vnd > 0),
    allocation_status TEXT NOT NULL DEFAULT 'active' CHECK (allocation_status IN ('active', 'voided')),
    is_reviewed INTEGER NOT NULL DEFAULT 0,
    is_cash_deposit_excluded INTEGER NOT NULL DEFAULT 0,
    notes TEXT DEFAULT '',
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    voided_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    voided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, match_link_id) REFERENCES match_links(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, invoice_document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, payment_document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_pay_alloc_ws_inv
    ON payment_allocations(workspace_id, invoice_document_id, allocation_status, is_reviewed);
CREATE INDEX IF NOT EXISTS idx_pay_alloc_ws_btx
    ON payment_allocations(workspace_id, bank_transaction_id, allocation_status);
CREATE INDEX IF NOT EXISTS idx_pay_alloc_ws_pdoc
    ON payment_allocations(workspace_id, payment_document_id, allocation_status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pay_alloc_unique_btx
    ON payment_allocations(workspace_id, invoice_document_id, bank_transaction_id)
    WHERE allocation_status = 'active' AND bank_transaction_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_pay_alloc_unique_vch
    ON payment_allocations(workspace_id, invoice_document_id, payment_document_id)
    WHERE allocation_status = 'active' AND payment_kind = 'bank_voucher' AND payment_document_id IS NOT NULL;

CREATE OR REPLACE FUNCTION fn_check_bank_tx_workspace()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.bank_transaction_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM bank_transactions
        WHERE id = NEW.bank_transaction_id AND workspace_id = NEW.workspace_id
    ) THEN
        RAISE EXCEPTION 'Bank transaction belongs to a different workspace or is missing';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_match_link_bank_workspace_insert ON match_links;
CREATE TRIGGER trg_match_link_bank_workspace_insert
BEFORE INSERT ON match_links
FOR EACH ROW EXECUTE FUNCTION fn_check_bank_tx_workspace();

DROP TRIGGER IF EXISTS trg_match_link_bank_workspace_update ON match_links;
CREATE TRIGGER trg_match_link_bank_workspace_update
BEFORE UPDATE OF workspace_id, bank_transaction_id ON match_links
FOR EACH ROW EXECUTE FUNCTION fn_check_bank_tx_workspace();

DROP TRIGGER IF EXISTS trg_payment_allocation_bank_workspace_insert ON payment_allocations;
CREATE TRIGGER trg_payment_allocation_bank_workspace_insert
BEFORE INSERT ON payment_allocations
FOR EACH ROW EXECUTE FUNCTION fn_check_bank_tx_workspace();

DROP TRIGGER IF EXISTS trg_payment_allocation_bank_workspace_update ON payment_allocations;
CREATE TRIGGER trg_payment_allocation_bank_workspace_update
BEFORE UPDATE OF workspace_id, bank_transaction_id ON payment_allocations
FOR EACH ROW EXECUTE FUNCTION fn_check_bank_tx_workspace();

CREATE OR REPLACE FUNCTION fn_detach_match_run_links()
RETURNS TRIGGER AS $$
BEGIN
    UPDATE match_links SET run_id = NULL WHERE workspace_id = OLD.workspace_id AND run_id = OLD.id;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_match_run_detach_links ON match_runs;
CREATE TRIGGER trg_match_run_detach_links
BEFORE DELETE ON match_runs
FOR EACH ROW EXECUTE FUNCTION fn_detach_match_run_links();
