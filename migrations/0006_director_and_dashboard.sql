-- 0006_director_and_dashboard.sql
-- Allow 'director' role in users and memberships, add dashboard performance indexes

PRAGMA foreign_keys=OFF;

CREATE TABLE IF NOT EXISTS users_new (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL,
    avatar_url TEXT,
    role TEXT NOT NULL CHECK(role IN ('admin', 'chief', 'director', 'auditor', 'accountant', 'viewer')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT OR IGNORE INTO users_new SELECT * FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

CREATE TABLE IF NOT EXISTS memberships_new (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('admin', 'chief', 'director', 'auditor', 'accountant', 'viewer')),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, user_id)
);

INSERT OR IGNORE INTO memberships_new SELECT * FROM memberships;
DROP TABLE memberships;
ALTER TABLE memberships_new RENAME TO memberships;

-- Performance indexes for Dashboard metrics aggregations
CREATE INDEX IF NOT EXISTS idx_extractions_date_total ON extractions(invoice_date, total_amount);
CREATE INDEX IF NOT EXISTS idx_extractions_vendor ON extractions(vendor_tax_id, total_amount);
CREATE INDEX IF NOT EXISTS idx_documents_status_ws ON documents(workspace_id, status, deleted_at);

PRAGMA foreign_keys=ON;
