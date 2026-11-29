-- 0004_exports.sql
-- Export Batches, Download Artifacts and Export Tracking

CREATE TABLE IF NOT EXISTS export_batches (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    batch_type TEXT NOT NULL CHECK(batch_type IN ('misa_sme_2024', 'vat_report', 'raw_csv')),
    filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    file_hash TEXT NOT NULL,
    document_count INTEGER NOT NULL DEFAULT 0,
    document_ids_json TEXT NOT NULL DEFAULT '[]',
    filters_json TEXT DEFAULT '{}',
    status TEXT NOT NULL CHECK(status IN ('pending', 'processing', 'completed', 'failed')),
    error_message TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at DATETIME
);
CREATE INDEX IF NOT EXISTS idx_export_batches_ws ON export_batches(workspace_id);
CREATE INDEX IF NOT EXISTS idx_export_batches_user ON export_batches(user_id);
CREATE INDEX IF NOT EXISTS idx_export_batches_created ON export_batches(created_at);
