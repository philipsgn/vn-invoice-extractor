-- 0009_workslop_guard.sql
-- MVP 2: SP27AI28 Workslop Guard (ADR-031)
-- Normalized Evidence Store + Verification Runs + Document Claims + Claim Evidences
-- Strict Tenant Isolation via composite (workspace_id, id) foreign keys.

-- Ensure composite unique key on documents(workspace_id, id) for tenant-locked FKs
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_ws_id
    ON documents(workspace_id, id);

-- 1. Normalized Evidence Units (reusable across MVP 2 Workslop Guard & MVP 3 3-Way Match)
CREATE TABLE IF NOT EXISTS evidence_units (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL,
    source_version INTEGER NOT NULL DEFAULT 1,
    unit_type TEXT NOT NULL CHECK(unit_type IN ('field', 'table_row', 'table_cell', 'paragraph')),
    locator_json TEXT NOT NULL DEFAULT '{}',
    header_path TEXT DEFAULT '',
    text_content TEXT NOT NULL,
    normalized_value REAL,
    unit TEXT DEFAULT '',
    period TEXT DEFAULT '',
    content_hash TEXT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, id),
    FOREIGN KEY (workspace_id, document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_evidence_units_ws_doc_ver
    ON evidence_units(workspace_id, document_id, source_version);
CREATE INDEX IF NOT EXISTS idx_evidence_units_hash
    ON evidence_units(workspace_id, document_id, content_hash);

-- 2. Verification Runs (locks draft version + reference_manifest_json + idempotency)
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
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'running', 'completed', 'failed')),
    summary_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at DATETIME,
    UNIQUE(workspace_id, id),
    UNIQUE(workspace_id, idempotency_key),
    FOREIGN KEY (workspace_id, draft_document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_verif_runs_ws_draft_created
    ON verification_runs(workspace_id, draft_document_id, created_at);

-- 3. Document Claims (atomic claims extracted from draft with verdict, severity & review feedback)
CREATE TABLE IF NOT EXISTS document_claims (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    claim_text TEXT NOT NULL,
    claim_type TEXT NOT NULL DEFAULT 'numeric' CHECK(claim_type IN ('numeric', 'table', 'date', 'entity', 'text')),
    subject TEXT DEFAULT '',
    attribute TEXT DEFAULT '',
    anchor_json TEXT NOT NULL DEFAULT '{}',
    normalized_value REAL,
    unit TEXT DEFAULT '',
    period TEXT DEFAULT '',
    qualifier TEXT DEFAULT '',
    verdict TEXT NOT NULL DEFAULT 'Unverified' CHECK(verdict IN ('Supported', 'Contradicted', 'Unverified')),
    severity TEXT NOT NULL DEFAULT 'MEDIUM' CHECK(severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    severity_score REAL NOT NULL DEFAULT 0.5,
    reason_code TEXT NOT NULL DEFAULT 'INSUFFICIENT_EVIDENCE',
    explanation TEXT NOT NULL DEFAULT '',
    review_status TEXT NOT NULL DEFAULT 'pending' CHECK(review_status IN ('pending', 'confirmed', 'dismissed', 'needs_edit')),
    review_note TEXT DEFAULT '',
    reviewed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, id),
    UNIQUE(workspace_id, run_id, ordinal),
    FOREIGN KEY (workspace_id, run_id) REFERENCES verification_runs(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_doc_claims_ws_run
    ON document_claims(workspace_id, run_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_doc_claims_verdict
    ON document_claims(workspace_id, verdict, severity);

-- 4. Claim Evidences (grounded links from each claim to locked reference documents & locators)
CREATE TABLE IF NOT EXISTS claim_evidences (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    claim_id TEXT NOT NULL,
    evidence_unit_id TEXT,
    source_document_id TEXT NOT NULL,
    source_version INTEGER NOT NULL DEFAULT 1,
    locator_json TEXT NOT NULL DEFAULT '{}',
    excerpt TEXT NOT NULL DEFAULT '',
    normalized_value REAL,
    unit TEXT DEFAULT '',
    retrieval_method TEXT NOT NULL DEFAULT 'fts5_bm25',
    rank INTEGER NOT NULL DEFAULT 1,
    score REAL NOT NULL DEFAULT 0.0,
    relation TEXT NOT NULL DEFAULT 'context' CHECK(relation IN ('supports', 'contradicts', 'neutral', 'context')),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (workspace_id, claim_id) REFERENCES document_claims(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, source_document_id) REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_claim_evid_ws_claim_rank
    ON claim_evidences(workspace_id, claim_id, rank);
CREATE INDEX IF NOT EXISTS idx_claim_evid_source
    ON claim_evidences(workspace_id, source_document_id, source_version);
