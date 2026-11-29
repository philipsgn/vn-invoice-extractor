-- Keep legacy scalar foreign keys compatible while enforcing the bank tenant boundary.
CREATE TRIGGER IF NOT EXISTS trg_match_link_bank_workspace_insert
BEFORE INSERT ON match_links
WHEN NEW.bank_transaction_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM bank_transactions
    WHERE id = NEW.bank_transaction_id AND workspace_id = NEW.workspace_id
)
BEGIN
    SELECT RAISE(ABORT, 'Bank transaction belongs to a different workspace or is missing');
END;

CREATE TRIGGER IF NOT EXISTS trg_match_link_bank_workspace_update
BEFORE UPDATE OF workspace_id, bank_transaction_id ON match_links
WHEN NEW.bank_transaction_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM bank_transactions
    WHERE id = NEW.bank_transaction_id AND workspace_id = NEW.workspace_id
)
BEGIN
    SELECT RAISE(ABORT, 'Bank transaction belongs to a different workspace or is missing');
END;

CREATE TRIGGER IF NOT EXISTS trg_payment_allocation_bank_workspace_insert
BEFORE INSERT ON payment_allocations
WHEN NEW.bank_transaction_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM bank_transactions
    WHERE id = NEW.bank_transaction_id AND workspace_id = NEW.workspace_id
)
BEGIN
    SELECT RAISE(ABORT, 'Bank transaction belongs to a different workspace or is missing');
END;

CREATE TRIGGER IF NOT EXISTS trg_payment_allocation_bank_workspace_update
BEFORE UPDATE OF workspace_id, bank_transaction_id ON payment_allocations
WHEN NEW.bank_transaction_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM bank_transactions
    WHERE id = NEW.bank_transaction_id AND workspace_id = NEW.workspace_id
)
BEGIN
    SELECT RAISE(ABORT, 'Bank transaction belongs to a different workspace or is missing');
END;

-- A composite FK SET NULL would also null the required workspace_id.
CREATE TRIGGER IF NOT EXISTS trg_match_run_detach_links
BEFORE DELETE ON match_runs
BEGIN
    UPDATE match_links SET run_id = NULL WHERE workspace_id = OLD.workspace_id AND run_id = OLD.id;
END;
