-- Phase 2: Guest Quick-Scan & Role-Scoped Workspace Invite Links (PostgreSQL)

CREATE TABLE IF NOT EXISTS guest_sessions (
    id TEXT PRIMARY KEY,
    ip_hash TEXT NOT NULL,
    daily_date TEXT NOT NULL,
    image_scans_used INTEGER NOT NULL DEFAULT 0,
    fast_lane_scans_used INTEGER NOT NULL DEFAULT 0,
    claimed_by_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    claimed_workspace_id TEXT REFERENCES workspaces(id) ON DELETE SET NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_guest_sessions_ip_date
    ON guest_sessions(ip_hash, daily_date);

CREATE INDEX IF NOT EXISTS idx_guest_sessions_expires
    ON guest_sessions(expires_at);

CREATE TABLE IF NOT EXISTS guest_ip_quotas (
    ip_hash TEXT NOT NULL,
    daily_date TEXT NOT NULL,
    image_scans_used INTEGER NOT NULL DEFAULT 0,
    fast_lane_scans_used INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (ip_hash, daily_date)
);

CREATE TABLE IF NOT EXISTS guest_scans (
    id TEXT PRIMARY KEY,
    guest_session_id TEXT NOT NULL REFERENCES guest_sessions(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    doc_type TEXT NOT NULL DEFAULT 'invoice_image',
    page_count INTEGER NOT NULL DEFAULT 1,
    storage_uri TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'done',
    extraction_json TEXT NOT NULL DEFAULT '{}',
    line_items_json TEXT NOT NULL DEFAULT '[]',
    claimed_document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    claim_token TEXT,
    claim_started_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_guest_scans_session
    ON guest_scans(guest_session_id, created_at);

CREATE INDEX IF NOT EXISTS idx_guest_scans_expires
    ON guest_scans(expires_at);

CREATE TABLE IF NOT EXISTS workspace_invite_links (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    max_uses INTEGER NOT NULL DEFAULT 10,
    used_count INTEGER NOT NULL DEFAULT 0,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ws_invite_links_ws
    ON workspace_invite_links(workspace_id, created_at);
