-- 0008_enterprise_auth_and_security.sql
-- Enterprise Session Management, Brute-Force Lockout, and Workspace Invite Code

CREATE TABLE IF NOT EXISTS user_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    csrf_token TEXT NOT NULL,
    ip_address TEXT,
    user_agent TEXT,
    expires_at DATETIME NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_user_sessions_token_hash ON user_sessions(token_hash);
CREATE INDEX IF NOT EXISTS idx_user_sessions_user_id ON user_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_user_sessions_expires ON user_sessions(expires_at);

CREATE TABLE IF NOT EXISTS auth_lockouts (
    email TEXT PRIMARY KEY,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until DATETIME DEFAULT NULL,
    last_attempt_ip TEXT,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Workspace invite code
ALTER TABLE workspaces ADD COLUMN invite_code TEXT;

-- Generate default invite code for existing workspaces (e.g. INVITE-A12D0362)
UPDATE workspaces 
SET invite_code = 'INVITE-' || UPPER(SUBSTR(REPLACE(id, '-', ''), 4, 8)) 
WHERE invite_code IS NULL OR invite_code = '';

CREATE UNIQUE INDEX IF NOT EXISTS idx_workspaces_invite_code ON workspaces(invite_code);

-- Update default admin password to 'Admin@123' if dummy_hash
UPDATE users 
SET password_hash = 'pbkdf2:sha256:260000$RQOxk95JRESgf9Ue$10c205925c50557f1a9c67873d7bc72219547f024f647df1d430a6df6196924e' 
WHERE password_hash = 'dummy_hash';
