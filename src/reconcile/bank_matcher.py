# -*- coding: utf-8 -*-
"""
Layer 3: Bank Statement Matching & Accounting Journal Suggestions
- Imports bank statements (xlsx, csv) with flexible column mapping.
- 3-level matching algorithm: matched, suggested, unmatched.
- Manual matching & unmatching.
- Payment evidence checks use the date-versioned Rule Pack.
- Accounting double-entry suggestion: Debit 642 / Credit 112 (bank) or 111 (cash).
- Persists to reconciliations and validations tables.
"""
import csv
import io
import json
import uuid
import re
from datetime import datetime
from decimal import Decimal
from typing import Dict, Any, List, Optional, Tuple

from src.database import get_db_cursor
from src.services.document_service import DocumentService
from src.reconcile.internal_checks import to_decimal_vnd
from src.rules.rule_pack import (
    evaluate_workspace_same_day_non_cash,
    is_cash_deposit_to_seller_account,
    parse_business_date,
    safe_vnd_decimal,
)
from src.verification.fact_contract import (
    contracts_to_rule_pack_kwargs,
    extract_payment_facts_from_evidence,
)

class BankMatcher:
    @classmethod
    def import_bank_statement(
        cls,
        workspace_id: str,
        filename: str,
        file_bytes: bytes,
        column_mapping: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        """
        Parses bank statement Excel/CSV, saves document as 'bank_statement',
        and populates bank_transactions table.
        """
        doc_row, is_dup = DocumentService.create_or_reference_document(
            workspace_id=workspace_id,
            filename=filename,
            file_bytes=file_bytes,
            doc_type="bank_statement"
        )
        doc_id = doc_row["id"]
        
        transactions = cls._parse_statement_bytes(filename, file_bytes, column_mapping)
        
        saved_count = 0
        with get_db_cursor(commit=True) as cur:
            for tx in transactions:
                tx_id = f"btx_{uuid.uuid4().hex[:12]}"
                cur.execute("""
                    INSERT INTO bank_transactions (
                        id, workspace_id, document_id, transaction_date, amount,
                        description, reference_no, counterpart_name, counterpart_account, raw_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    tx_id, workspace_id, doc_id, tx["date"], int(tx["amount"]),
                    tx["description"], tx.get("reference_no", ""),
                    tx.get("counterpart_name", ""), tx.get("counterpart_account", ""),
                    json.dumps(tx, ensure_ascii=False)
                ))
                saved_count += 1
                
        return {
            "document_id": doc_id,
            "filename": filename,
            "transactions_imported": saved_count
        }

    @classmethod
    def reconcile_invoice(
        cls,
        workspace_id: str,
        document_id: str,
        auto_commit: bool = True
    ) -> Dict[str, Any]:
        """
        Runs complete 3-layer reconciliation for a single invoice document.
        Updates reconciliations and validations tables.
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT d.id as doc_id, d.filename, e.id as ext_id, e.invoice_type, e.invoice_number,
                       e.invoice_date, e.vendor_tax_id, e.vendor_name, e.buyer_tax_id, e.buyer_name,
                       e.net_amount, e.vat_amount, e.total_amount, e.vat_rate, e.payment_method, e.raw_json
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.id = ? AND d.deleted_at IS NULL
            """, (workspace_id, document_id))
            inv = cur.fetchone()
            if not inv:
                raise ValueError(f"Không tìm thấy hóa đơn {document_id}")
            inv_dict = dict(inv)

        from src.reconcile.internal_checks import InternalChecks
        from src.reconcile.duplicates import DuplicateDetector

        # ── LAYER 1: INTERNAL CHECKS ──
        layer1_rules = InternalChecks.run_all_checks(inv_dict, workspace_id=workspace_id, document_id=document_id)

        # ── LAYER 2: DUPLICATE DETECTION ──
        dup_rule = DuplicateDetector.check_duplicates(
            workspace_id=workspace_id,
            document_id=document_id,
            seller_mst=inv_dict.get("vendor_tax_id", ""),
            invoice_number=inv_dict.get("invoice_number", ""),
            invoice_date=inv_dict.get("invoice_date", ""),
            total_amount=inv_dict.get("total_amount", 0)
        )

        # ── LAYER 3: BANK STATEMENT MATCHING ──
        total_vnd = int(to_decimal_vnd(inv_dict.get("total_amount", 0)))
        match_res = cls._find_bank_match(workspace_id, inv_dict, total_vnd)

        reconcile_status = match_res["status"]
        match_score = match_res["score"]
        matched_tx = match_res.get("transaction")

        # Duplicate override
        if dup_rule["status"] == "FAIL":
            reconcile_status = "duplicate_flagged"

        # Strict non-cash evidence verification via FactEvidenceContract (provenance-backed)
        is_matched_bank = reconcile_status in ("matched", "manual_matched") and matched_tx is not None
        if matched_tx is not None:
            fact_source_id = str(matched_tx.get("document_id") or matched_tx.get("id") or document_id)
            fact_locator: Dict[str, Any] = {
                "bank_transaction_id": matched_tx.get("id"),
                "excerpt": str(matched_tx.get("description") or "")[:120],
            }
            fact_text = str(matched_tx.get("description") or "")
        else:
            fact_source_id = str(document_id)
            fact_locator = {
                "paragraph_id": "payment_method",
                "excerpt": str(inv_dict.get("payment_method") or ""),
            }
            fact_text = str(inv_dict.get("payment_method") or "")

        payment_contracts = extract_payment_facts_from_evidence(
            fact_text,
            source_doc_id=fact_source_id,
            locator=fact_locator,
            payment_method=str(inv_dict.get("payment_method") or ""),
        )
        contract_kwargs = contracts_to_rule_pack_kwargs(payment_contracts)
        cash_deposit_excluded = contract_kwargs["is_cash_deposit_excluded"]

        tx_amt_dec = safe_vnd_decimal(matched_tx.get("amount")) if matched_tx else Decimal("0")
        amount_sufficient = bool(is_matched_bank and tx_amt_dec >= Decimal(total_vnd) - Decimal("1000"))
        proof_verified = is_matched_bank and amount_sufficient and (not cash_deposit_excluded)

        rule_res = evaluate_workspace_same_day_non_cash(
            workspace_id=workspace_id,
            document_id=document_id,
            has_valid_non_cash_proof=proof_verified,
            is_cash_deposit_excluded=cash_deposit_excluded,
            is_deferred_payment=contract_kwargs["is_deferred_payment"],
            payment_due_date=contract_kwargs["payment_due_date"],
            candidate_facts=inv_dict,
        )
        non_cash_verified = bool(rule_res.get("non_cash_verified"))
        is_tt219_cleared = int(non_cash_verified and not cash_deposit_excluded)

        # ── LAYER 2B: DUPLICATE PAYMENT DETECTION ──
        if matched_tx is not None:
            dup_pay_rule = DuplicateDetector.check_duplicate_payments(
                workspace_id,
                bank_transaction_id=matched_tx.get("id"),
                reference_no=str(matched_tx.get("reference_no") or ""),
                amount=matched_tx.get("amount") or 0,
                transaction_date=str(matched_tx.get("transaction_date") or ""),
                counterpart_account=str(matched_tx.get("counterpart_account") or ""),
                description=str(matched_tx.get("description") or ""),
            )
        else:
            dup_pay_rule = {
                "rule_id": "RULE_DUP_PAY_CLEAN",
                "rule_name": "Kiem_Tra_Chi_Trung_Thanh_Toan",
                "category": "Deterministic",
                "status": "PASS",
                "match_type": None,
                "matched_transactions": [],
                "message": "Chưa có giao dịch ngân hàng khớp để kiểm tra chi trùng.",
                "details": {},
            }

        # ── P1.3: WORKSPACE COA SUGGESTION (persisted to accounting_suggestions) ──
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                "SELECT description FROM line_items WHERE extraction_id = ? ORDER BY line_no ASC",
                (inv_dict.get("ext_id"),),
            )
            item_desc_text = " ".join(str(r["description"] or "") for r in cur.fetchall())

        from src.accounting.coa_suggester import WorkspaceCoASuggester
        coa_suggestion = WorkspaceCoASuggester.suggest_and_record(
            workspace_id=workspace_id,
            document_id=document_id,
            extraction_id=inv_dict.get("ext_id"),
            vendor_tax_id=str(inv_dict.get("vendor_tax_id") or ""),
            item_description=item_desc_text or str(inv_dict.get("vendor_name") or ""),
            payment_method=str(inv_dict.get("payment_method") or ""),
        )

        # Accounting Double-Entry Suggestion using Workspace CoA Suggester + Rule Pack
        debit_acct = coa_suggestion.get("debit_account") or "642"
        threshold_val = rule_res.get("threshold_vnd")
        thresh_label = f"{threshold_val // 1_000_000} triệu" if threshold_val else "quy định"
        if proof_verified or rule_res.get("requires_non_cash"):
            credit_acct = coa_suggestion.get("credit_account") or "112"
            acct_note = f"Chi phí QLDN thanh toán qua chuyển khoản ngân hàng ({rule_res.get('legal_basis', '')})."
        else:
            credit_acct = coa_suggestion.get("credit_account") or "111"
            acct_note = f"Chi phí QLDN dưới ngưỡng {thresh_label} VNĐ thanh toán tiền mặt hợp lệ ({rule_res.get('version') or '2026'})."

        # Synchronize Layer 1 non-cash rule with bank verification & Rule Pack
        for r in layer1_rules:
            if r["rule_id"] in ("RULE_NON_CASH_PAYMENT", "RULE_TT219_NONCASH"):
                r["status"] = "PASS" if rule_res["status"] == "PASS" else "WARNING"
                r["severity"] = rule_res.get("severity", "warning")
                if proof_verified and matched_tx:
                    r["message"] = (
                        f"Đã đối soát khớp chứng từ thanh toán không dùng tiền mặt "
                        f"(Mã GD: {matched_tx.get('reference_no') or matched_tx['id'][:8]}, "
                        f"Số tiền: {int(matched_tx['amount']):,.0f}đ ngày {matched_tx['transaction_date']}). "
                        f"Đủ điều kiện theo {rule_res.get('legal_basis')}."
                    )
                else:
                    r["message"] = rule_res["message"]
                r["details"].update({
                    "bank_matched": bool(is_matched_bank),
                    "non_cash_verified": non_cash_verified,
                    "cash_deposit_excluded": cash_deposit_excluded,
                    "amount_sufficient": amount_sufficient,
                    "rule_version": rule_res.get("version"),
                    "legal_basis": rule_res.get("legal_basis"),
                    "threshold": rule_res.get("threshold_vnd"),
                    "trigger": rule_res.get("trigger"),
                    "rule_status": rule_res.get("status"),
                })

        rec_result = {
            "document_id": document_id,
            "extraction_id": inv_dict.get("ext_id"),
            "reconcile_status": reconcile_status,
            "bank_link_status": reconcile_status,
            "match_score": match_score,
            "matched_tx": matched_tx,
            "non_cash_verified": non_cash_verified,
            "is_tt219_cleared": is_tt219_cleared,
            "rule_evaluation": rule_res,
            "accounting": {
                "debit": debit_acct,
                "credit": credit_acct,
                "note": acct_note
            },
            "layer1_rules": layer1_rules,
            "duplicate_rule": dup_rule,
            "duplicate_payment_rule": dup_pay_rule,
            "accounting_suggestion": coa_suggestion,
            "payment_fact_contracts": {k: v.to_dict() for k, v in payment_contracts.items()},
        }

        if auto_commit:
            cls._save_reconciliation(workspace_id, rec_result)

        return rec_result

    @classmethod
    def _find_bank_match(cls, workspace_id: str, inv: Dict[str, Any], total_vnd: int) -> Dict[str, Any]:
        """Finds matching bank transactions with scoring."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT * FROM bank_transactions
                WHERE workspace_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM payment_allocations a
                      WHERE a.workspace_id = bank_transactions.workspace_id
                        AND a.bank_transaction_id = bank_transactions.id AND a.allocation_status = 'active'
                  )
                  AND (is_reconciled = 0 OR id IN (
                      SELECT bank_transaction_id FROM reconciliations
                      WHERE workspace_id = ? AND document_id = ?
                  ))
                ORDER BY transaction_date DESC
            """, (workspace_id, workspace_id, inv["doc_id"]))
            candidates = [dict(r) for r in cur.fetchall()]

        if not candidates or total_vnd <= 0:
            return {"status": "unmatched", "score": 0.0, "transaction": None}

        inv_no_clean = str(inv.get("invoice_number") or "").replace(" ", "").strip().lstrip("0").lower()
        inv_mst_clean = str(inv.get("vendor_tax_id") or "").replace("-", "").replace(" ", "").strip().lower()
        inv_vendor = str(inv.get("vendor_name") or "").lower()
        inv_date = str(inv.get("invoice_date") or "")[:10]

        best_score = 0.0
        best_tx = None

        for tx in candidates:
            score = 0.0
            tx_amount = int(tx["amount"])
            tx_desc = str(tx["description"]).lower()
            tx_counterpart = str(tx.get("counterpart_name") or "").lower()
            combined_tx_text = f"{tx_desc} {tx_counterpart}"

            # 1. Amount matching
            amount_diff = abs(tx_amount - total_vnd)
            if amount_diff == 0:
                score += 0.50
            elif amount_diff <= 1000:
                score += 0.35
            else:
                continue # Significant amount mismatch cannot match this invoice

            # 2. Date proximity (Transaction should be close to or after invoice date)
            days_diff = cls._calculate_date_diff(inv_date, tx["transaction_date"])
            if days_diff is not None:
                if 0 <= days_diff <= 10:
                    score += 0.25
                elif 0 <= days_diff <= 35:
                    score += 0.15
                elif abs(days_diff) <= 14:
                    score += 0.10

            # 3. Text content matching (Invoice Number, Tax ID, or Vendor Name)
            has_no_match = bool(inv_no_clean and inv_no_clean in combined_tx_text)
            has_mst_match = bool(inv_mst_clean and inv_mst_clean in combined_tx_text)
            
            if has_no_match:
                score += 0.25
            if has_mst_match:
                score += 0.20

            # Check vendor words overlap
            vendor_tokens = [w for w in re.split(r"\W+", inv_vendor) if len(w) > 3 and w not in ("cong", "tnhh", "phan", "co")]
            token_matches = sum(1 for w in vendor_tokens if w in combined_tx_text)
            if token_matches >= 2:
                score += 0.15

            score = min(1.0, score)
            if score > best_score:
                best_score = score
                best_tx = tx

        if best_score >= 0.75:
            return {"status": "matched", "score": round(best_score, 2), "transaction": best_tx}
        elif best_score >= 0.45:
            return {"status": "suggested", "score": round(best_score, 2), "transaction": best_tx}
        else:
            return {"status": "unmatched", "score": 0.0, "transaction": None}

    @classmethod
    def match_manual(
        cls,
        workspace_id: str,
        document_id: str,
        bank_transaction_id: str,
        notes: str = ""
    ) -> Dict[str, Any]:
        """Manually links an invoice with a specific bank statement transaction."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT * FROM bank_transactions WHERE id = ? AND workspace_id = ?", (bank_transaction_id, workspace_id))
            tx = cur.fetchone()
            if not tx:
                raise ValueError("Không tìm thấy giao dịch ngân hàng.")
            tx_dict = dict(tx)

            cur.execute("""
                SELECT d.id, e.id as ext_id, e.total_amount, e.invoice_date,
                       e.vendor_tax_id, e.buyer_name, e.buyer_tax_id, e.payment_method
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.id = ? AND d.workspace_id = ? AND d.deleted_at IS NULL
            """, (document_id, workspace_id))
            doc = cur.fetchone()
            if not doc:
                raise ValueError("Không tìm thấy tài liệu hóa đơn.")
            doc_dict = dict(doc)

        rec_id = f"rec_{uuid.uuid4().hex[:12]}"
        now = datetime.utcnow().isoformat()
        total_dec = safe_vnd_decimal(doc_dict["total_amount"])
        tx_amt_dec = safe_vnd_decimal(tx_dict["amount"])
        cash_deposit_excluded = is_cash_deposit_to_seller_account(
            tx_dict.get("description", ""), f"{notes or ''} {doc_dict.get('payment_method') or ''}"
        )
        amount_sufficient = tx_amt_dec > 0 and abs(tx_amt_dec - total_dec) <= Decimal("1000")
        proof_verified = amount_sufficient and (not cash_deposit_excluded)

        rule_res = evaluate_workspace_same_day_non_cash(
            workspace_id=workspace_id,
            document_id=document_id,
            has_valid_non_cash_proof=proof_verified,
            is_cash_deposit_excluded=cash_deposit_excluded,
        )
        non_cash_verified = bool(rule_res.get("non_cash_verified"))
        # NEVER auto-clear if cash deposit excluded, insufficient amount, or date missing
        is_tt219_cleared = 1 if (
            not cash_deposit_excluded
            and rule_res.get("status") == "PASS"
            and non_cash_verified
        ) else 0

        with get_db_cursor(commit=True) as cur:
            cls._reserve_transaction(cur, workspace_id, document_id, bank_transaction_id)
            cur.execute("""
                INSERT INTO reconciliations (
                    id, workspace_id, document_id, extraction_id, reconcile_status,
                    match_score, bank_transaction_id, bank_statement_doc_id, bank_ref,
                    bank_date, bank_amount, accounting_debit, accounting_credit,
                    accounting_note, is_tt219_cleared, notes, updated_at
                ) VALUES (?, ?, ?, ?, 'manual_matched', 1.0, ?, ?, ?, ?, ?, '642', '112', ?, ?, ?, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    extraction_id = excluded.extraction_id,
                    reconcile_status = 'manual_matched',
                    match_score = 1.0,
                    bank_transaction_id = excluded.bank_transaction_id,
                    bank_statement_doc_id = excluded.bank_statement_doc_id,
                    bank_ref = excluded.bank_ref,
                    bank_date = excluded.bank_date,
                    bank_amount = excluded.bank_amount,
                    accounting_credit = '112',
                    accounting_note = excluded.accounting_note,
                    is_tt219_cleared = excluded.is_tt219_cleared,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
            """, (
                rec_id, workspace_id, document_id, doc_dict["ext_id"],
                tx_dict["id"], tx_dict["document_id"], tx_dict.get("reference_no", ""),
                tx_dict["transaction_date"], int(tx_amt_dec),
                rule_res.get("message", ""),
                is_tt219_cleared, notes or "Ghép tay bởi kế toán", now
            ))

            from src.rules.rule_pack import refresh_non_cash_validations
            refresh_non_cash_validations(cur, workspace_id, document_id)

        return {
            "success": True,
            "reconcile_status": "manual_matched",
            "bank_link_status": "manual_matched",
            "non_cash_verified": non_cash_verified,
            "is_tt219_cleared": is_tt219_cleared,
            "cash_deposit_excluded": cash_deposit_excluded,
            "amount_sufficient": amount_sufficient,
            "rule_evaluation": rule_res,
            "document_id": document_id,
        }

    manual_match = match_manual

    @staticmethod
    def _reserve_transaction(cur, workspace_id, document_id, transaction_id):
        """Reserve a bank transaction for one invoice within the active write transaction."""
        if transaction_id:
            cur.execute("""
                UPDATE bank_transactions SET is_reconciled = 1
                WHERE id = ? AND workspace_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM payment_allocations a
                      WHERE a.workspace_id = bank_transactions.workspace_id
                        AND a.bank_transaction_id = bank_transactions.id AND a.allocation_status = 'active'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM reconciliations
                      WHERE bank_transaction_id = bank_transactions.id AND workspace_id = ?
                        AND document_id != ? AND reconcile_status IN ('matched', 'manual_matched')
                  )
            """, (transaction_id, workspace_id, workspace_id, document_id))
            if cur.rowcount != 1:
                raise ValueError("Giao dịch ngân hàng đã gắn với chứng từ khác hoặc không còn tồn tại.")
        release_sql = """
            UPDATE bank_transactions SET is_reconciled = 0
            WHERE workspace_id = ? AND id IN (
                SELECT bank_transaction_id FROM reconciliations
                WHERE document_id = ? AND workspace_id = ?
            )
        """
        release_params = [workspace_id, document_id, workspace_id]
        # A missing replacement releases every prior reservation. Otherwise,
        # retain the selected transaction using portable non-null comparison.
        if transaction_id:
            release_sql += " AND id <> ?"
            release_params.append(transaction_id)
        cur.execute(release_sql, tuple(release_params))

    @classmethod
    def unmatch(cls, workspace_id: str, document_id: str) -> bool:
        """Removes bank match association and re-evaluates non-cash compliance validation."""
        ext_id = None
        changed = False
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                SELECT bank_transaction_id FROM reconciliations 
                WHERE document_id = ? AND workspace_id = ?
            """, (document_id, workspace_id))
            row = cur.fetchone()
            if row and row["bank_transaction_id"]:
                cur.execute("UPDATE bank_transactions SET is_reconciled = 0 WHERE id = ? AND workspace_id = ?",
                            (row["bank_transaction_id"], workspace_id))

            cur.execute("""
                UPDATE reconciliations
                SET reconcile_status = 'unmatched', match_score = 0.0,
                    bank_transaction_id = NULL, bank_statement_doc_id = NULL, bank_ref = NULL, bank_date = NULL,
                    bank_amount = NULL, is_tt219_cleared = 0, updated_at = CURRENT_TIMESTAMP
                WHERE document_id = ? AND workspace_id = ?
            """, (document_id, workspace_id))
            changed = cur.rowcount > 0

            cur.execute("""
                SELECT e.id
                FROM extractions e
                JOIN documents d ON e.document_id = d.id
                WHERE e.document_id = ? AND d.workspace_id = ? AND e.is_current = 1
                LIMIT 1
            """, (document_id, workspace_id))
            ext_row = cur.fetchone()
            if ext_row:
                ext_id = ext_row["id"]

            if changed and ext_id:
                from src.rules.rule_pack import refresh_non_cash_validations
                refresh_non_cash_validations(cur, workspace_id, document_id)
        return changed

    @classmethod
    def update_accounting(
        cls,
        workspace_id: str,
        document_id: str,
        debit: str,
        credit: str,
        note: str = ""
    ) -> bool:
        """Updates debit/credit accounts for an invoice."""
        with get_db_cursor(commit=True) as cur:
            cur.execute("""
                UPDATE reconciliations
                SET accounting_debit = ?, accounting_credit = ?, accounting_note = ?, updated_at = CURRENT_TIMESTAMP
                WHERE document_id = ? AND workspace_id = ?
            """, (debit.strip(), credit.strip(), note.strip(), document_id, workspace_id))
            return cur.rowcount > 0

    @classmethod
    def _save_reconciliation(cls, workspace_id: str, rec: Dict[str, Any]):
        """Persists full reconciliation details and validation rules into SQLite."""
        doc_id = rec["document_id"]
        ext_id = rec["extraction_id"]
        matched_tx = rec.get("matched_tx") or {}

        rec_id = f"rec_{uuid.uuid4().hex[:12]}"
        now = datetime.utcnow().isoformat()

        with get_db_cursor(commit=True) as cur:
            tx_id = matched_tx.get("id") if rec["reconcile_status"] == "matched" else None
            cls._reserve_transaction(cur, workspace_id, doc_id, tx_id)
            cur.execute("""
                INSERT INTO reconciliations (
                    id, workspace_id, document_id, extraction_id, reconcile_status,
                    match_score, bank_transaction_id, bank_statement_doc_id, bank_ref,
                    bank_date, bank_amount, accounting_debit, accounting_credit,
                    accounting_note, is_tt219_cleared, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    extraction_id = excluded.extraction_id,
                    reconcile_status = excluded.reconcile_status,
                    match_score = excluded.match_score,
                    bank_transaction_id = excluded.bank_transaction_id,
                    bank_statement_doc_id = excluded.bank_statement_doc_id,
                    bank_ref = excluded.bank_ref,
                    bank_date = excluded.bank_date,
                    bank_amount = excluded.bank_amount,
                    accounting_debit = excluded.accounting_debit,
                    accounting_credit = excluded.accounting_credit,
                    accounting_note = excluded.accounting_note,
                    is_tt219_cleared = excluded.is_tt219_cleared,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
            """, (
                rec_id, workspace_id, doc_id, ext_id, rec["reconcile_status"],
                rec["match_score"], matched_tx.get("id"), matched_tx.get("document_id"),
                matched_tx.get("reference_no", ""), matched_tx.get("transaction_date"),
                int(matched_tx.get("amount", 0)) if matched_tx.get("amount") else None,
                rec["accounting"]["debit"], rec["accounting"]["credit"],
                rec["accounting"]["note"], rec["is_tt219_cleared"], "", now
            ))

            # Replace reconciliation rules while preserving unrelated semantic findings.
            # Escape underscores: only the literal RULE_DUP_ family is retired.
            cur.execute(
                "DELETE FROM validations WHERE extraction_id = ? AND rule_id LIKE ? ESCAPE '!'",
                (ext_id, "RULE!_DUP!_%"),
            )
            all_rules = rec["layer1_rules"] + [rec["duplicate_rule"], rec["duplicate_payment_rule"]]
            for rule in all_rules:
                cur.execute("DELETE FROM validations WHERE extraction_id = ? AND rule_id = ?",
                            (ext_id, rule["rule_id"]))
                v_id = f"val_{uuid.uuid4().hex[:12]}"
                cur.execute("""
                    INSERT INTO validations (
                        id, extraction_id, rule_id, rule_name, category, status, message, details_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    v_id, ext_id, rule["rule_id"], rule["rule_name"],
                    rule.get("category", "Deterministic"), rule["status"],
                    rule["message"], json.dumps(rule.get("details", {}), ensure_ascii=False)
                ))

            from src.rules.rule_pack import refresh_non_cash_validations
            refresh_non_cash_validations(cur, workspace_id, doc_id)

    @staticmethod
    def _parse_statement_bytes(
        filename: str,
        file_bytes: bytes,
        column_mapping: Optional[Dict[str, str]] = None
    ) -> List[Dict[str, Any]]:
        """Parses CSV or Excel bank statement bytes into normalized transactions."""
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        transactions = []

        if ext == "csv":
            try:
                text = file_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = file_bytes.decode("latin-1")
            reader = csv.DictReader(io.StringIO(text))
            rows = list(reader)
            if not rows:
                return []
            headers = reader.fieldnames or []
            bank_template = BankMatcher.detect_vn_bank_template(headers)
            mapping = column_mapping or BankMatcher._detect_headers(headers)

            for row_idx, r in enumerate(rows, start=2):
                tx = BankMatcher._map_row(r, mapping, bank_template=bank_template, source_row=row_idx)
                if tx and tx["amount"] > 0:
                    transactions.append(tx)

        elif ext in ("xlsx", "xls"):
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
            sheet = wb.active
            rows = list(sheet.iter_rows(values_only=True))
            if len(rows) < 2:
                return []
            
            # Find header row
            header_idx = 0
            headers = []
            for idx, row in enumerate(rows[:10]):
                str_cells = [str(c or "").lower() for c in row]
                if any("ngày" in c or "date" in c for c in str_cells) and any("tiền" in c or "amount" in c or "nợ" in c or "debit" in c for c in str_cells):
                    header_idx = idx
                    headers = [str(c or "").strip() for c in row]
                    break
            if not headers:
                headers = [str(c or "").strip() for c in rows[0]]

            bank_template = BankMatcher.detect_vn_bank_template(headers)
            mapping = column_mapping or BankMatcher._detect_headers(headers)

            for row_idx, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
                row_dict = {headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers))}
                tx = BankMatcher._map_row(row_dict, mapping, bank_template=bank_template, source_row=row_idx)
                if tx and tx["amount"] > 0:
                    transactions.append(tx)

        return transactions

    @staticmethod
    def detect_vn_bank_template(headers: List[str]) -> str:
        """Detects major Vietnamese bank statement templates (VCB, TCB, BIDV, MB)."""
        norm = " | ".join(str(h or "").lower().strip() for h in headers)
        if ("ngày gd" in norm or "so ct" in norm or "số ct" in norm) and "phát sinh nợ" in norm:
            return "vcb"
        if "transaction date" in norm and "debit" in norm and "reference" in norm:
            return "tcb"
        if ("ngày giao dịch" in norm or "số bút toán" in norm) and ("số tiền ghi nợ" in norm or "nội dung giao dịch" in norm):
            return "bidv"
        if ("ngày hiệu lực" in norm or "ghi nợ" in norm) and ("mã giao dịch" in norm or "nội dung" in norm):
            return "mb"
        return "generic"

    @staticmethod
    def _detect_headers(headers: List[str]) -> Dict[str, str]:
        """Auto-detects statement column names based on common Vietnamese banking terms."""
        mapping = {}
        for h in headers:
            hl = h.lower().strip()
            if not mapping.get("date_col") and any(k in hl for k in ["ngày gd", "ngày giao dịch", "ngày hiệu lực", "transaction date", "ngày", "date", "thời gian", "ngay_gd"]):
                mapping["date_col"] = h
            elif not mapping.get("amount_col") and any(k in hl for k in ["số tiền ghi nợ", "phát sinh nợ", "ghi nợ", "tiền ghi nợ", "số tiền", "amount", "debit"]):
                mapping["amount_col"] = h
            elif not mapping.get("desc_col") and any(k in hl for k in ["nội dung giao dịch", "nội dung", "diễn giải", "description", "chi tiết"]):
                mapping["desc_col"] = h
            elif not mapping.get("ref_col") and any(k in hl for k in ["số tham chiếu", "số ct", "mã giao dịch", "số bút toán", "mã gd", "reference", "ref", "ft"]):
                mapping["ref_col"] = h
            elif not mapping.get("cp_acct_col") and any(k in hl for k in ["tài khoản đối ứng", "stk đối ứng", "counterpart account", "tk đối ứng"]):
                mapping["cp_acct_col"] = h
            elif not mapping.get("counterpart_col") and any(k in hl for k in ["đối tác", "đơn vị hưởng", "tên người nhận", "counterpart"]):
                mapping["counterpart_col"] = h

        # Fallback if amount_col still not found
        if not mapping.get("amount_col"):
            for h in headers:
                hl = h.lower()
                if "tiền" in hl or "vnd" in hl or "amount" in hl:
                    mapping["amount_col"] = h
                    break

        return mapping

    @staticmethod
    def _map_row(
        row_dict: Dict[str, Any],
        mapping: Dict[str, str],
        *,
        bank_template: str = "generic",
        source_row: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """Maps row into standard transaction dict."""
        date_col = mapping.get("date_col")
        amount_col = mapping.get("amount_col")
        desc_col = mapping.get("desc_col")
        ref_col = mapping.get("ref_col")
        cp_col = mapping.get("counterpart_col")
        cp_acct_col = mapping.get("cp_acct_col")

        raw_date = row_dict.get(date_col) if date_col else None
        raw_amount = row_dict.get(amount_col) if amount_col else None
        raw_desc = row_dict.get(desc_col) if desc_col else ""
        raw_ref = row_dict.get(ref_col) if ref_col else ""
        raw_cp = row_dict.get(cp_col) if cp_col else ""
        raw_cp_acct = row_dict.get(cp_acct_col) if cp_acct_col else ""

        amount_dec = to_decimal_vnd(raw_amount)
        if amount_dec <= 0:
            return None

        transaction_date = parse_business_date(raw_date)
        if transaction_date is None:
            return None

        return {
            "date": transaction_date.isoformat(),
            "amount": int(amount_dec),
            "description": str(raw_desc or "").strip(),
            "reference_no": str(raw_ref or "").strip(),
            "counterpart_name": str(raw_cp or "").strip(),
            "counterpart_account": str(raw_cp_acct or "").strip(),
            "bank_template": bank_template,
            "source_row": source_row,
        }

    @staticmethod
    def _calculate_date_diff(d1_str: str, d2_str: str) -> Optional[int]:
        """Calculates days between d2 and d1 (d2 - d1). Positive means d2 is after d1."""
        if not d1_str or not d2_str:
            return None
        formats = ["%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"]
        d1, d2 = None, None
        for fmt in formats:
            try:
                if not d1:
                    d1 = datetime.strptime(d1_str[:10], fmt)
            except ValueError:
                pass
            try:
                if not d2:
                    d2 = datetime.strptime(d2_str[:10], fmt)
            except ValueError:
                pass
        if d1 and d2:
            return (d2 - d1).days
        return None
