-- 0011_three_way_match.sql
-- MVP 3: 3-Way Match (PO/Hợp đồng <-> Hóa đơn <-> Chứng từ thanh toán nhiều-nhiều)
-- Giữ nguyên bảng `reconciliations` cũ (0003) để tương thích ngược tuyệt đối.
-- Bắt buộc Tenant Isolation qua khóa ngoại composite (workspace_id, id).

CREATE TABLE IF NOT EXISTS match_runs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'completed' CHECK(status IN ('running', 'completed', 'failed')),
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    scope_json TEXT NOT NULL DEFAULT '{}',
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at DATETIME,
    UNIQUE(workspace_id, id)
);
CREATE INDEX IF NOT EXISTS idx_match_runs_ws_created
    ON match_runs(workspace_id, created_at);

CREATE TABLE IF NOT EXISTS match_links (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    run_id TEXT,
    link_type TEXT NOT NULL CHECK(link_type IN ('po_invoice', 'invoice_payment', 'po_payment')),
    invoice_document_id TEXT,
    invoice_source_version INTEGER NOT NULL DEFAULT 1,
    po_document_id TEXT,
    po_source_version INTEGER,
    payment_kind TEXT CHECK(payment_kind IN ('bank_tx', 'bank_voucher')),
    bank_transaction_id TEXT REFERENCES bank_transactions(id) ON DELETE CASCADE,
    payment_document_id TEXT,
    payment_source_version INTEGER,
    status TEXT NOT NULL DEFAULT 'candidate' CHECK(status IN ('candidate', 'partial', 'matched', 'conflict', 'reviewed', 'voided')),
    match_tier TEXT NOT NULL DEFAULT 'exact' CHECK(match_tier IN ('exact', 'partial', 'fuzzy', 'manual')),
    score REAL NOT NULL DEFAULT 0.0,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    review_note TEXT DEFAULT '',
    reviewed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, id),
    FOREIGN KEY (workspace_id, run_id) REFERENCES match_runs(workspace_id, id) ON DELETE SET NULL,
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
    payment_kind TEXT NOT NULL CHECK(payment_kind IN ('bank_tx', 'bank_voucher')),
    bank_transaction_id TEXT REFERENCES bank_transactions(id) ON DELETE CASCADE,
    payment_document_id TEXT,
    payment_source_version INTEGER NOT NULL DEFAULT 1,
    allocated_amount_vnd REAL NOT NULL CHECK(allocated_amount_vnd > 0),
    allocation_status TEXT NOT NULL DEFAULT 'active' CHECK(allocation_status IN ('active', 'voided')),
    is_reviewed INTEGER NOT NULL DEFAULT 0,
    is_cash_deposit_excluded INTEGER NOT NULL DEFAULT 0,
    notes TEXT DEFAULT '',
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    voided_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    voided_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, id),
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
