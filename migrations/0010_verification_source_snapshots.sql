-- Exact source payloads for Workslop Guard runs, keyed by tenant/document/version.
CREATE TABLE IF NOT EXISTS verification_source_snapshots (
    workspace_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    source_version INTEGER NOT NULL CHECK(source_version >= 1),
    payload_json TEXT NOT NULL,
    PRIMARY KEY (workspace_id, document_id, source_version),
    FOREIGN KEY (workspace_id, document_id)
        REFERENCES documents(workspace_id, id) ON DELETE CASCADE
);
