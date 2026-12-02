# -*- coding: utf-8 -*-
"""
MVP 3: Three-Way Match Engine & Payment Allocation Guard.
=======================================================================
Links PO / Contract (`contract_quote`) <-> Invoice <-> Payment (`bank_tx` / `bank_voucher`)
with strict workspace tenant isolation, SQLite BEGIN IMMEDIATE over-allocation guards,
same-transaction audit logging, and live Rule Pack 2026 recalculation on confirm/void.
"""
import json
import math
import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from src.database import begin_write_lock, get_db_cursor
from src.rules.rule_pack import (
    EXCLUDED_DOC_TYPES,
    EXCLUDED_INVOICE_TYPES,
    is_cash_deposit_to_seller_account,
    normalize_seller_mst,
    parse_business_date,
    refresh_non_cash_validations,
    safe_vnd_decimal,
)

TOLERANCE_VND = Decimal("1000")

PO_DOC_TYPES = {"contract_quote"}
PO_INVOICE_TYPES = {"HOP_DONG_BAO_GIA"}
PAYMENT_DOC_TYPES = {"bank_voucher"}
PAYMENT_INVOICE_TYPES = {"CHUNG_TU_NGAN_HANG", "UY_NHIEM_CHI"}

_PO_NUMBER_RE = re.compile(r"\b(?:PO|HD|HĐ)[-_/\s]?([A-Z0-9\-/]{3,24})\b", re.IGNORECASE)


def _norm_code(val: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(val or "").strip().upper())


def _safe_json_obj(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except (TypeError, ValueError):
            pass
    return {}


def _parse_positive_amount(raw: Any) -> Decimal:
    """Strictly validates positive finite VND amount from int, float, Decimal, or VN string."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal, str)):
        raise ValueError("Số tiền phân bổ không hợp lệ.")
    if isinstance(raw, float):
        if not math.isfinite(raw):
            raise ValueError("Số tiền phân bổ không hữu hạn.")
    dec = safe_vnd_decimal(raw)
    if not dec.is_finite() or dec <= 0 or dec > 2**53 - 1:
        raise ValueError("Số tiền phân bổ phải lớn hơn 0 VND.")
    return dec


def _classify_doc_role(doc: Dict[str, Any]) -> str:
    dtype = str(doc.get("doc_type") or "").strip().lower()
    itype = str(doc.get("invoice_type") or "").strip().upper()
    raw_obj = _safe_json_obj(doc.get("raw_json"))
    cat = str(raw_obj.get("doc_category") or "").strip().lower()

    if dtype == "bank_statement":
        return "bank_statement"
    if dtype in PO_DOC_TYPES or itype in PO_INVOICE_TYPES or cat == "contract_quote":
        return "po"
    if dtype in PAYMENT_DOC_TYPES or itype in PAYMENT_INVOICE_TYPES or cat == "bank_voucher":
        return "bank_voucher"
    if dtype in EXCLUDED_DOC_TYPES or itype in EXCLUDED_INVOICE_TYPES:
        return "other"
    return "invoice"


def _legacy_bank_reservations(cur, workspace_id):
    return {row["bank_transaction_id"] for row in cur.execute("""
        SELECT r.bank_transaction_id FROM reconciliations r
        JOIN documents d ON d.id = r.document_id AND d.workspace_id = r.workspace_id
        WHERE r.workspace_id = ? AND r.bank_transaction_id IS NOT NULL
          AND r.reconcile_status IN ('matched', 'manual_matched') AND d.deleted_at IS NULL
    """, (workspace_id,))}


def _write_audit_in_tx(
    cur,
    workspace_id: str,
    user_id: Optional[str],
    action: str,
    entity_type: str,
    entity_id: str,
    diff: Dict[str, Any],
) -> str:
    audit_id = f"aud_{uuid.uuid4().hex[:12]}"
    cur.execute(
        """
        INSERT INTO audit_log (
            id, workspace_id, user_id, action, entity_type, entity_id, change_diff_json, ip_address
        ) VALUES (?, ?, ?, ?, ?, ?, ?, '')
        """,
        (
            audit_id,
            workspace_id,
            user_id,
            action,
            entity_type,
            entity_id,
            json.dumps(diff, ensure_ascii=False),
        ),
    )
    return audit_id


class ThreeWayMatcher:
    """
    Service coordinating MVP 3 (3-Way Match: PO <-> Invoice <-> Payment) within a workspace.
    """

    @staticmethod
    def _load_workspace_context(cur, workspace_id: str) -> Dict[str, Any]:
        cur.execute(
            """
            SELECT d.id, d.workspace_id, d.filename, d.doc_type, d.status AS doc_status, d.created_at,
                   e.id AS extraction_id, COALESCE(e.version, 1) AS source_version,
                   e.invoice_type, e.invoice_number, e.invoice_date,
                   e.vendor_name, e.vendor_tax_id, e.buyer_name, e.buyer_tax_id,
                   e.net_amount, e.vat_amount, e.total_amount, e.payment_method, e.raw_json
            FROM documents d
            LEFT JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
            WHERE d.workspace_id = ? AND d.deleted_at IS NULL
            ORDER BY d.created_at DESC, d.id ASC
            """,
            (workspace_id,),
        )
        all_docs = [dict(r) for r in cur.fetchall()]

        ext_ids = [d["extraction_id"] for d in all_docs if d.get("extraction_id")]
        items_by_ext: Dict[str, List[Dict[str, Any]]] = {}
        if ext_ids:
            ph = ",".join("?" for _ in ext_ids)
            cur.execute(
                f"""
                SELECT extraction_id, line_no, description, unit, quantity, unit_price, total_amount
                FROM line_items
                WHERE extraction_id IN ({ph})
                ORDER BY line_no ASC
                """,
                tuple(ext_ids),
            )
            for row in cur.fetchall():
                items_by_ext.setdefault(row["extraction_id"], []).append(dict(row))

        invoices: Dict[str, Dict[str, Any]] = {}
        pos: Dict[str, Dict[str, Any]] = {}
        vouchers: Dict[str, Dict[str, Any]] = {}
        for d in all_docs:
            d["raw_obj"] = _safe_json_obj(d.get("raw_json"))
            d["line_items"] = items_by_ext.get(d.get("extraction_id") or "", [])
            role = _classify_doc_role(d)
            d["role"] = role
            if role == "invoice" and d.get("extraction_id"):
                invoices[d["id"]] = d
            elif role == "po" and d.get("extraction_id"):
                pos[d["id"]] = d
            elif role == "bank_voucher" and d.get("extraction_id"):
                vouchers[d["id"]] = d

        cur.execute(
            """
            SELECT bt.* FROM bank_transactions bt
            LEFT JOIN documents d ON d.id = bt.document_id AND d.workspace_id = bt.workspace_id
            WHERE bt.workspace_id = ? AND (bt.document_id IS NULL OR (d.id IS NOT NULL AND d.deleted_at IS NULL))
            ORDER BY bt.transaction_date DESC, bt.id DESC
            """,
            (workspace_id,),
        )
        bank_txs = {r["id"]: dict(r) for r in cur.fetchall()}
        legacy_reserved = _legacy_bank_reservations(cur, workspace_id)

        cur.execute(
            """
            SELECT * FROM match_links
            WHERE workspace_id = ? AND status != 'voided'
            ORDER BY created_at DESC, id DESC
            """,
            (workspace_id,),
        )
        active_links = []
        for r in cur.fetchall():
            item = dict(r)
            if item["invoice_document_id"] not in invoices:
                continue
            if item["po_document_id"] and item["po_document_id"] not in pos:
                continue
            if item["payment_kind"] == "bank_tx" and item["bank_transaction_id"] not in bank_txs:
                continue
            if item["payment_kind"] == "bank_voucher" and item["payment_document_id"] not in vouchers:
                continue
            item["evidence"] = _safe_json_obj(item.get("evidence_json"))
            active_links.append(item)

        cur.execute(
            """
            SELECT * FROM payment_allocations
            WHERE workspace_id = ? AND allocation_status = 'active'
            ORDER BY created_at ASC, id ASC
            """,
            (workspace_id,),
        )
        active_link_ids = {item["id"] for item in active_links}
        active_allocs = [dict(r) for r in cur.fetchall() if r["match_link_id"] in active_link_ids]

        return {
            "invoices": invoices,
            "pos": pos,
            "vouchers": vouchers,
            "bank_txs": bank_txs,
            "legacy_reserved": legacy_reserved,
            "active_links": active_links,
            "active_allocs": active_allocs,
        }

    @staticmethod
    def _compute_balances(ctx: Dict[str, Any]) -> Tuple[Dict[str, Decimal], Dict[str, Decimal], Dict[str, Decimal], Dict[str, Decimal]]:
        """Returns (inv_paid_active, inv_paid_reviewed, btx_allocated, voucher_allocated)."""
        inv_paid_active: Dict[str, Decimal] = {}
        inv_paid_reviewed: Dict[str, Decimal] = {}
        btx_allocated: Dict[str, Decimal] = {}
        voucher_allocated: Dict[str, Decimal] = {}

        for a in ctx["active_allocs"]:
            amt = safe_vnd_decimal(a["allocated_amount_vnd"])
            inv_id = a["invoice_document_id"]
            inv_paid_active[inv_id] = inv_paid_active.get(inv_id, Decimal("0")) + amt
            invoice_current = ctx["invoices"][inv_id]["source_version"] == a["invoice_source_version"]
            payment_current = a["payment_kind"] == "bank_tx" or (
                ctx["vouchers"].get(a["payment_document_id"], {}).get("source_version") == a["payment_source_version"]
            )
            if invoice_current and payment_current and a["is_reviewed"] and not a["is_cash_deposit_excluded"]:
                inv_paid_reviewed[inv_id] = inv_paid_reviewed.get(inv_id, Decimal("0")) + amt
            if a["payment_kind"] == "bank_tx" and a.get("bank_transaction_id"):
                btx_id = a["bank_transaction_id"]
                btx_allocated[btx_id] = btx_allocated.get(btx_id, Decimal("0")) + amt
            elif a["payment_kind"] == "bank_voucher" and a.get("payment_document_id"):
                v_id = a["payment_document_id"]
                voucher_allocated[v_id] = voucher_allocated.get(v_id, Decimal("0")) + amt

        for tx_id in ctx["legacy_reserved"] & ctx["bank_txs"].keys():
            btx_allocated[tx_id] = safe_vnd_decimal(ctx["bank_txs"][tx_id]["amount"])
        return inv_paid_active, inv_paid_reviewed, btx_allocated, voucher_allocated

    @classmethod
    def _score_po_invoice(
        cls,
        po: Dict[str, Any],
        inv: Dict[str, Any],
        po_used_total: Decimal,
    ) -> Optional[Tuple[str, str, float, Dict[str, Any]]]:
        """Scores PO <-> Invoice pair. Returns (status, match_tier, score, evidence) or None."""
        po_mst = normalize_seller_mst(po.get("vendor_tax_id"))
        inv_mst = normalize_seller_mst(inv.get("vendor_tax_id"))
        po_amt = safe_vnd_decimal(po.get("total_amount"))
        inv_amt = safe_vnd_decimal(inv.get("total_amount"))

        po_code = _norm_code(po.get("invoice_number"))
        inv_raw = inv.get("raw_obj") or {}
        inv_po_ref = _norm_code(inv_raw.get("po_number") or inv_raw.get("contract_number"))
        if not inv_po_ref:
            raw_text = str(inv_raw.get("full_text") or "")
            m_po = _PO_NUMBER_RE.search(raw_text)
            if m_po:
                inv_po_ref = _norm_code(m_po.group(0))

        exact_po_ref = bool(po_code and inv_po_ref and (po_code == inv_po_ref or po_code in inv_po_ref or inv_po_ref in po_code))
        mst_match = bool(po_mst and inv_mst and po_mst == inv_mst)

        if not exact_po_ref and not mst_match:
            return None

        score = 0.0
        reasons: List[str] = []
        if exact_po_ref:
            score += 0.55
            reasons.append("EXACT_PO_NUMBER")
        if mst_match:
            score += 0.30
            reasons.append("VENDOR_MST_MATCH")

        po_date = parse_business_date(po.get("invoice_date"))
        inv_date = parse_business_date(inv.get("invoice_date"))
        if po_date and inv_date and inv_date >= po_date:
            score += 0.10
            reasons.append("DATE_CHRONOLOGY_OK")

        # Compare line items when both exist
        line_diffs = []
        if po.get("line_items") and inv.get("line_items"):
            po_descs = {str(it.get("description") or "").strip().lower(): it for it in po["line_items"]}
            matched_lines = 0
            for it in inv["line_items"]:
                desc_k = str(it.get("description") or "").strip().lower()
                if desc_k in po_descs:
                    matched_lines += 1
                    po_it = po_descs[desc_k]
                    if safe_vnd_decimal(it.get("unit_price")) > safe_vnd_decimal(po_it.get("unit_price")) + TOLERANCE_VND:
                        line_diffs.append({"description": it.get("description"), "issue": "UNIT_PRICE_HIGHER_THAN_PO"})
            if matched_lines > 0:
                score += 0.05
                reasons.append(f"LINE_ITEMS_MATCHED:{matched_lines}")

        score = min(1.0, round(score, 4))
        if score < 0.45:
            return None

        exceeds_po = po_amt > 0 and po_used_total + inv_amt > po_amt
        payment_terms = str((po.get("raw_obj") or {}).get("payment_terms") or "")
        is_deferred = bool(re.search(r"trả\s*chậm|trả\s*góp|công\s*nợ|sau\s*\d+\s*ngày", payment_terms, re.IGNORECASE))

        evidence = {
            "reasons": reasons,
            "po_number": po.get("invoice_number") or "",
            "po_total_vnd": float(po_amt),
            "po_used_after_link_vnd": float(po_used_total + inv_amt),
            "invoice_total_vnd": float(inv_amt),
            "line_item_variances": line_diffs,
            "is_deferred_terms": is_deferred,
            "payment_terms": payment_terms,
        }

        if exceeds_po or line_diffs:
            evidence["conflict_reason"] = "EXCEEDS_PO_VALUE" if exceeds_po else "LINE_ITEM_PRICE_VARIANCE"
            return ("conflict", "exact" if exact_po_ref else "fuzzy", score, evidence)

        tier = "exact" if exact_po_ref else "fuzzy"
        if exact_po_ref and po_amt > Decimal("0") and abs(inv_amt - po_amt) <= TOLERANCE_VND:
            status = "matched"
        elif exact_po_ref:
            status = "partial"
        else:
            status = "candidate"
        return (status, tier, score, evidence)

    @classmethod
    def _build_payment_candidates(cls, ctx: Dict[str, Any], btx_alloc: Dict[str, Decimal], vch_alloc: Dict[str, Decimal]) -> List[Dict[str, Any]]:
        sources: List[Dict[str, Any]] = []
        for btx_id, tx in ctx["bank_txs"].items():
            total = safe_vnd_decimal(tx.get("amount"))
            rem = total - btx_alloc.get(btx_id, Decimal("0"))
            if rem <= Decimal("0"):
                continue
            desc = str(tx.get("description") or "")
            sources.append({
                "payment_kind": "bank_tx",
                "bank_transaction_id": btx_id,
                "payment_document_id": tx.get("document_id"),
                "payment_source_version": 1,
                "total_amount": total,
                "remaining_amount": rem,
                "date": str(tx.get("transaction_date") or ""),
                "ref": str(tx.get("reference_no") or ""),
                "description": desc,
                "counterpart": str(tx.get("counterpart_name") or ""),
                "cash_deposit_excluded": is_cash_deposit_to_seller_account(desc),
            })

        for v_id, vdoc in ctx["vouchers"].items():
            total = safe_vnd_decimal(vdoc.get("total_amount"))
            rem = total - vch_alloc.get(v_id, Decimal("0"))
            if rem <= Decimal("0"):
                continue
            raw_obj = vdoc.get("raw_obj") or {}
            memo = str(raw_obj.get("memo") or raw_obj.get("full_text") or "")
            sources.append({
                "payment_kind": "bank_voucher",
                "bank_transaction_id": None,
                "payment_document_id": v_id,
                "payment_source_version": int(vdoc.get("source_version") or 1),
                "total_amount": total,
                "remaining_amount": rem,
                "date": str(vdoc.get("invoice_date") or ""),
                "ref": str(vdoc.get("invoice_number") or ""),
                "description": memo,
                "counterpart": str(vdoc.get("vendor_name") or raw_obj.get("payee") or ""),
                "cash_deposit_excluded": is_cash_deposit_to_seller_account(memo, vdoc.get("payment_method")),
            })
        return sources

    @classmethod
    def run_three_way_match(
        cls,
        workspace_id: str,
        *,
        created_by: Optional[str] = None,
        target_invoice_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Generates 3-Way Match candidates (`po_invoice`, `invoice_payment`) for workspace invoices.
        Never auto-confirms Rule Pack compliance: candidate/matched links stay `is_reviewed = 0`
        until explicitly confirmed by an `auditor+` user.
        """
        run_id = f"mrun_{uuid.uuid4().hex[:12]}"
        now_iso = datetime.utcnow().isoformat()
        scope_obj = {"invoice_ids": list(target_invoice_ids)} if target_invoice_ids else {"scope": "all"}

        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"three_way:{workspace_id}")
            cur.execute(
                """
                INSERT INTO match_runs (id, workspace_id, status, created_by, scope_json, created_at)
                VALUES (?, ?, 'running', ?, ?, ?)
                """,
                (run_id, workspace_id, created_by, json.dumps(scope_obj, ensure_ascii=False), now_iso),
            )

            ctx = cls._load_workspace_context(cur, workspace_id)
            inv_paid_active, _, btx_alloc, vch_alloc = cls._compute_balances(ctx)

            # Remove unreviewed non-manual stale candidates on targeted scope so reruns stay clean
            raw_targets = set(target_invoice_ids) if target_invoice_ids else set(ctx["invoices"].keys())
            target_ids = sorted(
                raw_targets,
                key=lambda i: (
                    parse_business_date(ctx["invoices"].get(i, {}).get("invoice_date")) or date.max,
                    str(ctx["invoices"].get(i, {}).get("created_at") or ""),
                    str(ctx["invoices"].get(i, {}).get("invoice_number") or ""),
                    i,
                ),
            )
            target_set = set(target_ids)
            if target_set - ctx["invoices"].keys():
                raise LookupError("Có hóa đơn không khả dụng trong workspace.")
            for lnk in ctx["active_links"]:
                if (
                    lnk["invoice_document_id"] in target_set
                    and lnk["status"] in ("candidate", "partial", "matched", "conflict")
                    and lnk["match_tier"] != "manual"
                ):
                    cur.execute(
                        "DELETE FROM payment_allocations WHERE workspace_id = ? AND match_link_id = ? AND is_reviewed = 0",
                        (workspace_id, lnk["id"]),
                    )
                    cur.execute(
                        "DELETE FROM match_links WHERE workspace_id = ? AND id = ? AND status != 'reviewed'",
                        (workspace_id, lnk["id"]),
                    )

            # Reload fresh context after clearing unreviewed candidates
            ctx = cls._load_workspace_context(cur, workspace_id)
            inv_paid_active, _, btx_alloc, vch_alloc = cls._compute_balances(ctx)

            existing_po_inv_pairs = {
                (l["po_document_id"], l["invoice_document_id"])
                for l in ctx["active_links"]
                if l["link_type"] == "po_invoice" and l.get("po_document_id") and l.get("invoice_document_id")
            }
            existing_btx_inv_pairs = {
                (a["bank_transaction_id"], a["invoice_document_id"])
                for a in ctx["active_allocs"]
                if a["payment_kind"] == "bank_tx" and a.get("bank_transaction_id")
            }
            existing_vch_inv_pairs = {
                (a["payment_document_id"], a["invoice_document_id"])
                for a in ctx["active_allocs"]
                if a["payment_kind"] == "bank_voucher" and a.get("payment_document_id")
            }

            po_used_map: Dict[str, Decimal] = {}
            linked_invoices = set()
            for l in ctx["active_links"]:
                if l["link_type"] == "po_invoice" and l.get("po_document_id") and l.get("invoice_document_id") in ctx["invoices"]:
                    pid = l["po_document_id"]
                    iid = l["invoice_document_id"]
                    linked_invoices.add(iid)
                    if l["status"] != "conflict":
                        po_used_map[pid] = po_used_map.get(pid, Decimal("0")) + safe_vnd_decimal(ctx["invoices"][iid].get("total_amount"))

            po_links_created = 0
            payment_links_created = 0
            conflicts_detected = 0

            # 1. PO <-> Invoice matching (Exact PO ref first, MST/value fallback)
            for inv_id in target_ids:
                inv = ctx["invoices"].get(inv_id)
                if not inv or inv_id in linked_invoices:
                    continue
                best_po: Optional[Tuple[str, str, str, float, Dict[str, Any]]] = None
                for po_id, po in ctx["pos"].items():
                    if (po_id, inv_id) in existing_po_inv_pairs:
                        continue
                    scored = cls._score_po_invoice(po, inv, po_used_map.get(po_id, Decimal("0")))
                    if not scored:
                        continue
                    st, tier, sc, ev = scored
                    if best_po is None or sc > best_po[3]:
                        best_po = (po_id, st, tier, sc, ev)
                if best_po:
                    po_id, st, tier, sc, ev = best_po
                    po_doc = ctx["pos"][po_id]
                    link_id = f"mlk_{uuid.uuid4().hex[:12]}"
                    cur.execute(
                        """
                        INSERT INTO match_links (
                            id, workspace_id, run_id, link_type,
                            invoice_document_id, invoice_source_version,
                            po_document_id, po_source_version,
                            status, match_tier, score, evidence_json, created_at, updated_at
                        ) VALUES (?, ?, ?, 'po_invoice', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            link_id, workspace_id, run_id,
                            inv_id, int(inv.get("source_version") or 1),
                            po_id, int(po_doc.get("source_version") or 1),
                            st, tier, sc, json.dumps(ev, ensure_ascii=False), now_iso, now_iso,
                        ),
                    )
                    existing_po_inv_pairs.add((po_id, inv_id))
                    if st != "conflict":
                        po_used_map[po_id] = po_used_map.get(po_id, Decimal("0")) + safe_vnd_decimal(inv.get("total_amount"))
                    po_links_created += 1
                    if st == "conflict":
                        conflicts_detected += 1

            # 2. Invoice <-> Payment candidates (bank_tx & bank_voucher)
            pay_sources = cls._build_payment_candidates(ctx, btx_alloc, vch_alloc)
            for inv_id in target_ids:
                inv = ctx["invoices"].get(inv_id)
                if not inv:
                    continue
                inv_total = safe_vnd_decimal(inv.get("total_amount"))
                inv_rem = inv_total - inv_paid_active.get(inv_id, Decimal("0"))
                if inv_total <= Decimal("0") or inv_rem <= Decimal("0"):
                    continue

                inv_no = _norm_code(inv.get("invoice_number"))
                inv_mst = normalize_seller_mst(inv.get("vendor_tax_id"))
                inv_vendor = str(inv.get("vendor_name") or "").strip().lower()

                scored_sources: List[Tuple[float, Decimal, str, str, Dict[str, Any], Dict[str, Any]]] = []
                for src in pay_sources:
                    if src["remaining_amount"] <= Decimal("0"):
                        continue
                    if src["payment_kind"] == "bank_tx" and (src["bank_transaction_id"], inv_id) in existing_btx_inv_pairs:
                        continue
                    if src["payment_kind"] == "bank_voucher" and (src["payment_document_id"], inv_id) in existing_vch_inv_pairs:
                        continue

                    desc_upper = _norm_code(src["description"] + " " + src["ref"])
                    has_inv_no = bool(inv_no and len(inv_no) >= 3 and inv_no in desc_upper)
                    has_mst = bool(inv_mst and inv_mst in re.sub(r"\D", "", src["description"]))
                    has_vendor = bool(inv_vendor and len(inv_vendor) >= 4 and (inv_vendor in src["counterpart"].lower() or inv_vendor in src["description"].lower()))

                    amt_exact = abs(src["remaining_amount"] - inv_rem) <= TOLERANCE_VND
                    amt_grouped = src["remaining_amount"] > inv_rem + TOLERANCE_VND and has_inv_no
                    amt_partial = src["remaining_amount"] < inv_rem - TOLERANCE_VND and (has_inv_no or has_mst)

                    if not (has_inv_no or amt_exact):
                        continue

                    score = 0.0
                    reasons = []
                    if has_inv_no:
                        score += 0.45
                        reasons.append("INVOICE_NO_IN_MEMO")
                    if amt_exact:
                        score += 0.40
                        reasons.append("EXACT_AMOUNT_MATCH")
                    elif amt_grouped:
                        score += 0.30
                        reasons.append("GROUPED_PAYMENT_COVERING_INVOICE")
                    elif amt_partial:
                        score += 0.25
                        reasons.append("PARTIAL_PAYMENT_MATCH")
                    if has_mst:
                        score += 0.15
                        reasons.append("MST_IN_MEMO")
                    elif has_vendor:
                        score += 0.10
                        reasons.append("VENDOR_NAME_MATCH")

                    alloc_amt = min(src["remaining_amount"], inv_rem)
                    if src["cash_deposit_excluded"]:
                        st = "conflict"
                        tier = "exact" if has_inv_no else "fuzzy"
                        reasons.append("CASH_DEPOSIT_TO_SELLER_EXCLUDED")
                    elif amt_exact and (has_inv_no or has_mst or has_vendor):
                        st = "matched"
                        tier = "exact"
                    elif amt_partial or amt_grouped:
                        st = "partial"
                        tier = "exact" if has_inv_no else "partial"
                    else:
                        st = "candidate"
                        tier = "fuzzy"

                    ev = {
                        "reasons": reasons,
                        "invoice_remaining_before_vnd": float(inv_rem),
                        "payment_remaining_before_vnd": float(src["remaining_amount"]),
                        "suggested_allocation_vnd": float(alloc_amt),
                        "cash_deposit_excluded": bool(src["cash_deposit_excluded"]),
                        "payment_ref": src["ref"],
                        "payment_date": src["date"],
                        "payment_description": src["description"][:200],
                    }
                    scored_sources.append((min(1.0, round(score, 4)), alloc_amt, st, tier, ev, src))

                if not scored_sources:
                    continue

                scored_sources.sort(key=lambda x: x[0], reverse=True)
                # Detect ambiguous duplicate exact amounts (>= 2 distinct sources tying with top fuzzy exact amount without invoice_no)
                has_linked_payment = any("INVOICE_NO_IN_MEMO" in s[4]["reasons"] for s in scored_sources)
                top_ties = [s for s in scored_sources if not has_linked_payment and s[5]["remaining_amount"] == inv_rem
                            and not s[5]["cash_deposit_excluded"]]
                if len(top_ties) >= 2:
                    # Insert conflict candidates (do not consume source remaining capacity beyond invoice total if conflicting -> mark status='conflict')
                    chosen_list = top_ties[:2]
                    for sc, alloc_amt, _st, tier, ev, src in chosen_list:
                        ev["conflict_reason"] = "AMBIGUOUS_DUPLICATE_AMOUNT"
                        link_id = f"mlk_{uuid.uuid4().hex[:12]}"
                        cur.execute(
                            """
                            INSERT INTO match_links (
                                id, workspace_id, run_id, link_type,
                                invoice_document_id, invoice_source_version,
                                payment_kind, bank_transaction_id, payment_document_id, payment_source_version,
                                status, match_tier, score, evidence_json, created_at, updated_at
                            ) VALUES (?, ?, ?, 'invoice_payment', ?, ?, ?, ?, ?, ?, 'conflict', ?, ?, ?, ?, ?)
                            """,
                            (
                                link_id, workspace_id, run_id,
                                inv_id, int(inv.get("source_version") or 1),
                                src["payment_kind"], src["bank_transaction_id"], src["payment_document_id"], src["payment_source_version"],
                                tier, sc, json.dumps(ev, ensure_ascii=False), now_iso, now_iso,
                            ),
                        )
                        payment_links_created += 1
                        conflicts_detected += 1
                    continue

                # Non-ambiguous: pick best matching source(s) up to inv_rem (supports auto-discovering multi-installment / grouped)
                remaining_to_cover = inv_rem
                for sc, _suggested, st, tier, ev, src in scored_sources:
                    if remaining_to_cover <= Decimal("0") or src["remaining_amount"] <= Decimal("0"):
                        continue
                    # Only auto-create multiple allocations when invoice number explicitly links them; otherwise single top candidate
                    if remaining_to_cover < inv_rem and "INVOICE_NO_IN_MEMO" not in ev["reasons"]:
                        break
                    alloc_amt = min(src["remaining_amount"], remaining_to_cover)
                    if alloc_amt <= Decimal("0"):
                        continue
                    ev["suggested_allocation_vnd"] = float(alloc_amt)
                    link_id = f"mlk_{uuid.uuid4().hex[:12]}"
                    cur.execute(
                        """
                        INSERT INTO match_links (
                            id, workspace_id, run_id, link_type,
                            invoice_document_id, invoice_source_version,
                            payment_kind, bank_transaction_id, payment_document_id, payment_source_version,
                            status, match_tier, score, evidence_json, created_at, updated_at
                        ) VALUES (?, ?, ?, 'invoice_payment', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            link_id, workspace_id, run_id,
                            inv_id, int(inv.get("source_version") or 1),
                            src["payment_kind"], src["bank_transaction_id"], src["payment_document_id"], src["payment_source_version"],
                            st, tier, sc, json.dumps(ev, ensure_ascii=False), now_iso, now_iso,
                        ),
                    )
                    alloc_id = f"pal_{uuid.uuid4().hex[:12]}"
                    cur.execute(
                        """
                        INSERT INTO payment_allocations (
                            id, workspace_id, match_link_id,
                            invoice_document_id, invoice_source_version,
                            payment_kind, bank_transaction_id, payment_document_id, payment_source_version,
                            allocated_amount_vnd, allocation_status, is_reviewed, is_cash_deposit_excluded,
                            notes, created_by, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 0, ?, ?, ?, ?, ?)
                        """,
                        (
                            alloc_id, workspace_id, link_id,
                            inv_id, int(inv.get("source_version") or 1),
                            src["payment_kind"], src["bank_transaction_id"], src["payment_document_id"], src["payment_source_version"],
                            float(alloc_amt), 1 if src["cash_deposit_excluded"] else 0,
                            f"Ứng viên tự động ({run_id})", created_by, now_iso, now_iso,
                        ),
                    )
                    src["remaining_amount"] -= alloc_amt
                    remaining_to_cover -= alloc_amt
                    if src["payment_kind"] == "bank_tx":
                        existing_btx_inv_pairs.add((src["bank_transaction_id"], inv_id))
                    else:
                        existing_vch_inv_pairs.add((src["payment_document_id"], inv_id))
                    payment_links_created += 1
                    if st == "conflict":
                        conflicts_detected += 1

            summary = {
                "invoices_evaluated": len(target_ids),
                "po_links_created": po_links_created,
                "payment_links_created": payment_links_created,
                "conflicts_detected": conflicts_detected,
            }
            cur.execute(
                """
                UPDATE match_runs
                SET status = 'completed', summary_json = ?, finished_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (json.dumps(summary, ensure_ascii=False), datetime.utcnow().isoformat(), run_id, workspace_id),
            )
            _write_audit_in_tx(
                cur, workspace_id, created_by, "THREE_WAY_MATCH_RUN", "match_run", run_id, summary
            )

        return {"run_id": run_id, "workspace_id": workspace_id, "summary": summary}

    @classmethod
    def create_manual_po_link(
        cls,
        workspace_id: str,
        invoice_document_id: str,
        po_document_id: str,
        *,
        user_id: Optional[str] = None,
        confirm: bool = True,
        note: str = "",
    ) -> Dict[str, Any]:
        """Manually links a PO/contract with an invoice inside a single atomic SQLite transaction."""
        now_iso = datetime.utcnow().isoformat()
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"three_way:{workspace_id}")
            cur.execute(
                """
                SELECT d.id, d.doc_type, e.invoice_type, COALESCE(e.version, 1) AS ver, e.invoice_number, e.total_amount, e.raw_json
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.id = ? AND d.deleted_at IS NULL
                """,
                (workspace_id, invoice_document_id),
            )
            inv_row = cur.fetchone()
            if not inv_row:
                raise LookupError("Không tìm thấy hóa đơn trong workspace.")

            cur.execute(
                """
                SELECT d.id, d.doc_type, e.invoice_type, COALESCE(e.version, 1) AS ver, e.invoice_number, e.total_amount, e.raw_json
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.id = ? AND d.deleted_at IS NULL
                """,
                (workspace_id, po_document_id),
            )
            po_row = cur.fetchone()
            if not po_row:
                raise LookupError("Không tìm thấy PO / Hợp đồng trong workspace.")
            if invoice_document_id == po_document_id:
                raise ValueError("Hóa đơn và PO không thể là cùng một tài liệu.")
            if _classify_doc_role(dict(inv_row)) != "invoice" or _classify_doc_role(dict(po_row)) != "po":
                raise ValueError("Cần chọn đúng hóa đơn và PO hoặc hợp đồng.")

            cur.execute(
                """
                SELECT id FROM match_links
                WHERE workspace_id = ? AND link_type = 'po_invoice'
                  AND invoice_document_id = ? AND status != 'voided'
                """,
                (workspace_id, invoice_document_id),
            )
            if cur.fetchone():
                raise ValueError("Liên kết PO và hóa đơn này đã tồn tại.")

            po_amt = safe_vnd_decimal(po_row["total_amount"])
            inv_amt = safe_vnd_decimal(inv_row["total_amount"])
            cur.execute(
                """
                SELECT COALESCE(SUM(e.total_amount), 0) AS used_amt
                FROM match_links ml
                JOIN extractions e ON ml.invoice_document_id = e.document_id AND e.is_current = 1
                WHERE ml.workspace_id = ? AND ml.link_type = 'po_invoice'
                  AND ml.po_document_id = ? AND ml.status NOT IN ('voided', 'conflict')
                """,
                (workspace_id, po_document_id),
            )
            used_amt = safe_vnd_decimal(cur.fetchone()["used_amt"])
            exceeds = po_amt > 0 and used_amt + inv_amt > po_amt
            confirm = confirm and not exceeds
            status = "conflict" if exceeds else ("reviewed" if confirm else "matched")

            ev = {
                "reasons": ["MANUAL_PO_INVOICE_LINK"],
                "po_number": po_row["invoice_number"] or "",
                "po_total_vnd": float(po_amt),
                "po_used_after_link_vnd": float(used_amt + inv_amt),
                "exceeds_po_value": exceeds,
                "conflict_reason": "EXCEEDS_PO_VALUE" if exceeds else None,
            }
            link_id = f"mlk_{uuid.uuid4().hex[:12]}"
            cur.execute(
                """
                INSERT INTO match_links (
                    id, workspace_id, link_type,
                    invoice_document_id, invoice_source_version,
                    po_document_id, po_source_version,
                    status, match_tier, score, evidence_json,
                    review_note, reviewed_by, reviewed_at, created_at, updated_at
                ) VALUES (?, ?, 'po_invoice', ?, ?, ?, ?, ?, 'manual', 1.0, ?, ?, ?, ?, ?, ?)
                """,
                (
                    link_id, workspace_id,
                    invoice_document_id, int(inv_row["ver"]),
                    po_document_id, int(po_row["ver"]),
                    status, json.dumps(ev, ensure_ascii=False),
                    (note or "").strip(), user_id if confirm else None, now_iso if confirm else None,
                    now_iso, now_iso,
                ),
            )
            _write_audit_in_tx(
                cur, workspace_id, user_id, "THREE_WAY_PO_LINKED", "match_link", link_id,
                {"invoice_document_id": invoice_document_id, "po_document_id": po_document_id, "status": status},
            )
            if confirm:
                refresh_non_cash_validations(cur, workspace_id, invoice_document_id)

        return {"link_id": link_id, "status": status, "evidence": ev}

    @classmethod
    def create_manual_allocation(
        cls,
        workspace_id: str,
        invoice_document_id: str,
        *,
        payment_kind: str,
        bank_transaction_id: Optional[str] = None,
        payment_document_id: Optional[str] = None,
        allocated_amount_vnd: Any = None,
        user_id: Optional[str] = None,
        confirm: bool = True,
        note: str = "",
    ) -> Dict[str, Any]:
        """
        Allocates a specific VND amount from `bank_tx` or `bank_voucher` to `invoice_document_id`.
        Enforces strict non-over-allocation and anti-double-use inside SQLite BEGIN IMMEDIATE.
        """
        if payment_kind not in ("bank_tx", "bank_voucher"):
            raise ValueError("Loại chứng từ thanh toán phải là 'bank_tx' hoặc 'bank_voucher'.")

        now_iso = datetime.utcnow().isoformat()
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"three_way:{workspace_id}")

            cur.execute(
                """
                SELECT d.id, d.doc_type, e.invoice_type, e.raw_json, COALESCE(e.version, 1) AS ver, e.total_amount
                FROM documents d
                JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                WHERE d.workspace_id = ? AND d.id = ? AND d.deleted_at IS NULL
                """,
                (workspace_id, invoice_document_id),
            )
            inv_row = cur.fetchone()
            if not inv_row:
                raise LookupError("Không tìm thấy hóa đơn trong workspace.")
            if _classify_doc_role(dict(inv_row)) != "invoice":
                raise ValueError("Tài liệu đích phải là hóa đơn.")
            inv_total = safe_vnd_decimal(inv_row["total_amount"])
            inv_ver = int(inv_row["ver"])

            # Check current invoice remaining due
            cur.execute(
                """
                SELECT COALESCE(SUM(allocated_amount_vnd), 0) AS inv_paid
                FROM payment_allocations
                WHERE workspace_id = ? AND invoice_document_id = ? AND allocation_status = 'active'
                """,
                (workspace_id, invoice_document_id),
            )
            inv_paid = safe_vnd_decimal(cur.fetchone()["inv_paid"])
            inv_remaining = max(Decimal("0"), inv_total - inv_paid)

            if payment_kind == "bank_tx":
                if not bank_transaction_id:
                    raise ValueError("Thiếu bank_transaction_id.")
                cur.execute(
                    """SELECT bt.* FROM bank_transactions bt
                       LEFT JOIN documents d ON d.id = bt.document_id AND d.workspace_id = bt.workspace_id
                       WHERE bt.workspace_id = ? AND bt.id = ?
                         AND (bt.document_id IS NULL OR (d.id IS NOT NULL AND d.deleted_at IS NULL))""",
                    (workspace_id, bank_transaction_id),
                )
                src_row = cur.fetchone()
                if not src_row:
                    raise LookupError("Không tìm thấy giao dịch ngân hàng trong workspace.")
                if bank_transaction_id in _legacy_bank_reservations(cur, workspace_id):
                    raise ValueError("Giao dịch đã được giữ bởi đối soát sao kê.")
                src_total = safe_vnd_decimal(src_row["amount"])
                src_ver = 1
                pay_doc_id = src_row["document_id"]
                desc = str(src_row["description"] or "")
                cash_excluded = is_cash_deposit_to_seller_account(desc)

                cur.execute(
                    """
                    SELECT COALESCE(SUM(allocated_amount_vnd), 0) AS used_src
                    FROM payment_allocations
                    WHERE workspace_id = ? AND bank_transaction_id = ? AND allocation_status = 'active'
                    """,
                    (workspace_id, bank_transaction_id),
                )
                used_src = safe_vnd_decimal(cur.fetchone()["used_src"])

                cur.execute(
                    """
                    SELECT id FROM payment_allocations
                    WHERE workspace_id = ? AND invoice_document_id = ? AND bank_transaction_id = ? AND allocation_status = 'active'
                    """,
                    (workspace_id, invoice_document_id, bank_transaction_id),
                )
                if cur.fetchone():
                    raise ValueError("Giao dịch ngân hàng này đã được phân bổ cho hóa đơn hiện tại.")
            else:
                if not payment_document_id:
                    raise ValueError("Thiếu payment_document_id cho chứng từ UNC.")
                cur.execute(
                    """
                    SELECT d.id, d.doc_type, e.invoice_type, COALESCE(e.version, 1) AS ver, e.total_amount, e.payment_method, e.raw_json
                    FROM documents d
                    JOIN extractions e ON d.id = e.document_id AND e.is_current = 1
                    WHERE d.workspace_id = ? AND d.id = ? AND d.deleted_at IS NULL
                    """,
                    (workspace_id, payment_document_id),
                )
                src_row = cur.fetchone()
                if not src_row:
                    raise LookupError("Không tìm thấy chứng từ thanh toán UNC trong workspace.")
                if _classify_doc_role(dict(src_row)) != "bank_voucher":
                    raise ValueError("Nguồn thanh toán phải là chứng từ UNC.")
                if payment_document_id == invoice_document_id:
                    raise ValueError("Chứng từ thanh toán không thể trùng với hóa đơn.")
                src_total = safe_vnd_decimal(src_row["total_amount"])
                src_ver = int(src_row["ver"])
                pay_doc_id = payment_document_id
                raw_obj = _safe_json_obj(src_row["raw_json"])
                desc = str(raw_obj.get("memo") or raw_obj.get("full_text") or "")
                cash_excluded = is_cash_deposit_to_seller_account(desc, src_row["payment_method"])

                cur.execute(
                    """
                    SELECT COALESCE(SUM(allocated_amount_vnd), 0) AS used_src
                    FROM payment_allocations
                    WHERE workspace_id = ? AND payment_kind = 'bank_voucher' AND payment_document_id = ? AND allocation_status = 'active'
                    """,
                    (workspace_id, payment_document_id),
                )
                used_src = safe_vnd_decimal(cur.fetchone()["used_src"])

                cur.execute(
                    """
                    SELECT id FROM payment_allocations
                    WHERE workspace_id = ? AND invoice_document_id = ? AND payment_kind = 'bank_voucher'
                      AND payment_document_id = ? AND allocation_status = 'active'
                    """,
                    (workspace_id, invoice_document_id, payment_document_id),
                )
                if cur.fetchone():
                    raise ValueError("Chứng từ UNC này đã được phân bổ cho hóa đơn hiện tại.")

            src_remaining = max(Decimal("0"), src_total - used_src)
            if allocated_amount_vnd is None or str(allocated_amount_vnd).strip() == "":
                alloc_dec = min(src_remaining, inv_remaining)
                if alloc_dec <= Decimal("0"):
                    raise ValueError("Không còn số dư khả dụng trên hóa đơn hoặc chứng từ thanh toán.")
            else:
                alloc_dec = _parse_positive_amount(allocated_amount_vnd)

            if alloc_dec > src_remaining:
                raise ValueError(
                    f"Số tiền phân bổ ({int(alloc_dec)}đ) vượt quá số dư còn lại của chứng từ thanh toán ({int(src_remaining)}đ)."
                )
            if alloc_dec > inv_remaining:
                raise ValueError(
                    f"Tổng phân bổ ({int(inv_paid + alloc_dec)}đ) vượt quá tổng thanh toán của hóa đơn ({int(inv_total)}đ)."
                )

            status = "conflict" if (cash_excluded and not confirm) else ("reviewed" if confirm else "partial")
            ev = {
                "reasons": ["MANUAL_PAYMENT_ALLOCATION"] + (["CASH_DEPOSIT_TO_SELLER_EXCLUDED"] if cash_excluded else []),
                "allocated_amount_vnd": float(alloc_dec),
                "cash_deposit_excluded": bool(cash_excluded),
                "source_total_vnd": float(src_total),
                "invoice_total_vnd": float(inv_total),
            }

            link_id = f"mlk_{uuid.uuid4().hex[:12]}"
            cur.execute(
                """
                INSERT INTO match_links (
                    id, workspace_id, link_type,
                    invoice_document_id, invoice_source_version,
                    payment_kind, bank_transaction_id, payment_document_id, payment_source_version,
                    status, match_tier, score, evidence_json,
                    review_note, reviewed_by, reviewed_at, created_at, updated_at
                ) VALUES (?, ?, 'invoice_payment', ?, ?, ?, ?, ?, ?, ?, 'manual', 1.0, ?, ?, ?, ?, ?, ?)
                """,
                (
                    link_id, workspace_id,
                    invoice_document_id, inv_ver,
                    payment_kind, bank_transaction_id, pay_doc_id, src_ver,
                    status, json.dumps(ev, ensure_ascii=False),
                    (note or "").strip(), user_id if confirm else None, now_iso if confirm else None,
                    now_iso, now_iso,
                ),
            )

            alloc_id = f"pal_{uuid.uuid4().hex[:12]}"
            cur.execute(
                """
                INSERT INTO payment_allocations (
                    id, workspace_id, match_link_id,
                    invoice_document_id, invoice_source_version,
                    payment_kind, bank_transaction_id, payment_document_id, payment_source_version,
                    allocated_amount_vnd, allocation_status, is_reviewed, is_cash_deposit_excluded,
                    notes, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)
                """,
                (
                    alloc_id, workspace_id, link_id,
                    invoice_document_id, inv_ver,
                    payment_kind, bank_transaction_id, pay_doc_id, src_ver,
                    float(alloc_dec), 1 if confirm else 0, 1 if cash_excluded else 0,
                    (note or "").strip(), user_id, now_iso, now_iso,
                ),
            )

            if payment_kind == "bank_tx" and src_remaining == alloc_dec:
                cur.execute(
                    "UPDATE bank_transactions SET is_reconciled = 1 WHERE workspace_id = ? AND id = ?",
                    (workspace_id, bank_transaction_id),
                )

            _write_audit_in_tx(
                cur, workspace_id, user_id, "THREE_WAY_PAYMENT_ALLOCATED", "payment_allocation", alloc_id,
                {
                    "match_link_id": link_id,
                    "invoice_document_id": invoice_document_id,
                    "payment_kind": payment_kind,
                    "bank_transaction_id": bank_transaction_id,
                    "payment_document_id": pay_doc_id,
                    "allocated_amount_vnd": float(alloc_dec),
                    "confirmed": bool(confirm),
                    "cash_deposit_excluded": bool(cash_excluded),
                },
            )

            if confirm:
                refresh_non_cash_validations(cur, workspace_id, invoice_document_id)

        return {
            "link_id": link_id,
            "allocation_id": alloc_id,
            "allocated_amount_vnd": float(alloc_dec),
            "status": status,
            "is_reviewed": bool(confirm),
            "cash_deposit_excluded": bool(cash_excluded),
        }

    @classmethod
    def confirm_match_link(
        cls,
        workspace_id: str,
        link_id: str,
        *,
        user_id: Optional[str] = None,
        allocated_amount_vnd: Any = None,
        note: str = "",
    ) -> Dict[str, Any]:
        """Confirms (`reviewed`) a candidate/partial/matched link & triggers Rule Pack recalculation."""
        now_iso = datetime.utcnow().isoformat()
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"three_way:{workspace_id}")
            cur.execute(
                "SELECT * FROM match_links WHERE workspace_id = ? AND id = ? LIMIT 1",
                (workspace_id, link_id),
            )
            link = cur.fetchone()
            if not link:
                raise LookupError("Không tìm thấy liên kết 3-Way Match trong workspace.")
            if link["status"] == "voided":
                raise ValueError("Không thể xác nhận liên kết đã bị hủy.")

            inv_id = link["invoice_document_id"]
            ctx = cls._load_workspace_context(cur, workspace_id)
            invoice = ctx["invoices"].get(inv_id)
            if not invoice or invoice["source_version"] != link["invoice_source_version"]:
                raise ValueError("Phiên bản hóa đơn đã đổi hoặc tài liệu đã bị xóa. Hãy đảo liên kết cũ.")
            if link["link_type"] == "po_invoice":
                po = ctx["pos"].get(link["po_document_id"])
                if not po or po["source_version"] != link["po_source_version"]:
                    raise ValueError("Phiên bản PO đã đổi hoặc tài liệu đã bị xóa.")
                if link["status"] == "conflict":
                    raise ValueError("Cần xử lý xung đột PO trước khi xác nhận.")
                committed = sum(
                    (safe_vnd_decimal(ctx["invoices"][row["invoice_document_id"]]["total_amount"])
                     for row in ctx["active_links"] if row["link_type"] == "po_invoice"
                     and row["po_document_id"] == po["id"] and row["status"] != "conflict"),
                    Decimal("0"),
                )
                po_total = safe_vnd_decimal(po["total_amount"])
                if po_total > 0 and committed > po_total:
                    raise ValueError("Tổng hóa đơn vượt giá trị PO.")

            if link["link_type"] == "invoice_payment":
                alloc = next((row for row in ctx["active_allocs"] if row["match_link_id"] == link_id), None)
                if alloc:
                    ctx["active_allocs"].remove(alloc)
                invoice_used, _, btx_used, vch_used = cls._compute_balances(ctx)
                invoice_remaining = safe_vnd_decimal(invoice["total_amount"]) - invoice_used.get(inv_id, Decimal("0"))

                if link["payment_kind"] == "bank_tx":
                    source_id = link["bank_transaction_id"]
                    source = ctx["bank_txs"].get(source_id)
                    if not source:
                        raise LookupError("Giao dịch ngân hàng không còn khả dụng.")
                    source_remaining = safe_vnd_decimal(source["amount"]) - btx_used.get(source_id, Decimal("0"))
                    cash_excluded = is_cash_deposit_to_seller_account(source["description"])
                else:
                    source_id = link["payment_document_id"]
                    source = ctx["vouchers"].get(source_id)
                    if not source or source["source_version"] != link["payment_source_version"]:
                        raise ValueError("Phiên bản chứng từ UNC đã đổi hoặc tài liệu đã bị xóa.")
                    source_remaining = safe_vnd_decimal(source["total_amount"]) - vch_used.get(source_id, Decimal("0"))
                    raw = source["raw_obj"]
                    cash_excluded = is_cash_deposit_to_seller_account(
                        raw.get("memo") or raw.get("full_text") or "", source["payment_method"],
                    )

                if allocated_amount_vnd is not None:
                    amount = _parse_positive_amount(allocated_amount_vnd)
                elif alloc:
                    amount = safe_vnd_decimal(alloc["allocated_amount_vnd"])
                elif link["status"] == "conflict":
                    raise ValueError("Cần nhập số tiền phân bổ khi xác nhận nguồn đang xung đột.")
                else:
                    amount = min(invoice_remaining, source_remaining)
                if amount <= 0 or amount > min(invoice_remaining, source_remaining):
                    raise ValueError("Số tiền phân bổ vượt quá số dư còn lại.")
                if alloc:
                    cur.execute(
                        """UPDATE payment_allocations
                           SET allocated_amount_vnd = ?, is_reviewed = 1,
                               is_cash_deposit_excluded = ?, updated_at = ?
                           WHERE workspace_id = ? AND id = ?""",
                        (float(amount), int(cash_excluded), now_iso, workspace_id, alloc["id"]),
                    )
                else:
                    duplicate = any(
                        row["invoice_document_id"] == inv_id and row["payment_kind"] == link["payment_kind"]
                        and (row["bank_transaction_id"] if link["payment_kind"] == "bank_tx" else row["payment_document_id"]) == source_id
                        for row in ctx["active_allocs"]
                    )
                    if duplicate:
                        raise ValueError("Nguồn thanh toán đã được phân bổ cho hóa đơn này.")
                    cur.execute("""
                        INSERT INTO payment_allocations (
                            id, workspace_id, match_link_id, invoice_document_id, invoice_source_version,
                            payment_kind, bank_transaction_id, payment_document_id, payment_source_version,
                            allocated_amount_vnd, is_reviewed, is_cash_deposit_excluded, notes, created_by
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                    """, (f"pal_{uuid.uuid4().hex[:12]}", workspace_id, link_id, inv_id, link["invoice_source_version"],
                          link["payment_kind"], link["bank_transaction_id"], link["payment_document_id"],
                          link["payment_source_version"], float(amount), int(cash_excluded), note.strip(), user_id))

                if link["payment_kind"] == "bank_tx":
                    cls._sync_bank_usage(cur, workspace_id, source_id)

            cur.execute(
                """
                UPDATE match_links
                SET status = 'reviewed', review_note = ?, reviewed_by = ?, reviewed_at = ?, updated_at = ?
                WHERE workspace_id = ? AND id = ?
                """,
                ((note or link["review_note"] or "").strip(), user_id, now_iso, now_iso, workspace_id, link_id),
            )
            _write_audit_in_tx(
                cur, workspace_id, user_id, "THREE_WAY_MATCH_CONFIRMED", "match_link", link_id,
                {"invoice_document_id": inv_id, "link_type": link["link_type"], "note": (note or "").strip()},
            )

            if inv_id:
                refresh_non_cash_validations(cur, workspace_id, inv_id)

        return {"link_id": link_id, "status": "reviewed", "invoice_document_id": inv_id}

    @classmethod
    def void_match_link(
        cls,
        workspace_id: str,
        link_id: str,
        *,
        user_id: Optional[str] = None,
        reason: str = "",
    ) -> Dict[str, Any]:
        """Reverses/voids a match link + allocation, frees capacity, logs audit, and recalculates Rule Pack."""
        with get_db_cursor(commit=True) as cur:
            begin_write_lock(cur, f"three_way:{workspace_id}")
            cur.execute(
                "SELECT * FROM match_links WHERE workspace_id = ? AND id = ? LIMIT 1",
                (workspace_id, link_id),
            )
            link = cur.fetchone()
            if not link:
                raise LookupError("Không tìm thấy liên kết 3-Way Match trong workspace.")
            if link["status"] == "voided":
                return {"link_id": link_id, "status": "voided", "already_voided": True}

            return cls._void_link_in_transaction(cur, workspace_id, link, user_id, reason)

    @staticmethod
    def _sync_bank_usage(cur, workspace_id, bank_transaction_id):
        cur.execute("""
            UPDATE bank_transactions SET is_reconciled = (
                EXISTS(SELECT 1 FROM reconciliations r WHERE r.workspace_id = bank_transactions.workspace_id
                          AND r.bank_transaction_id = bank_transactions.id
                          AND r.reconcile_status IN ('matched', 'manual_matched'))
                OR (amount > 0 AND COALESCE((
                    SELECT SUM(a.allocated_amount_vnd) FROM payment_allocations a
                    WHERE a.workspace_id = bank_transactions.workspace_id
                      AND a.bank_transaction_id = bank_transactions.id AND a.allocation_status = 'active'
                ), 0) >= amount)
            ) WHERE workspace_id = ? AND id = ?
        """, (workspace_id, bank_transaction_id))

    @classmethod
    def void_document_links(cls, cur, workspace_id, document_id, user_id=None):
        links = cur.execute("""
            SELECT * FROM match_links
            WHERE workspace_id = ? AND status != 'voided'
              AND (invoice_document_id = ? OR po_document_id = ? OR payment_document_id = ?
                   OR bank_transaction_id IN (SELECT id FROM bank_transactions WHERE workspace_id = ? AND document_id = ?))
        """, (workspace_id, document_id, document_id, document_id, workspace_id, document_id)).fetchall()
        for link in links:
            cls._void_link_in_transaction(cur, workspace_id, link, user_id, "Tài liệu nguồn đã chuyển vào thùng rác.")

    @classmethod
    def _void_link_in_transaction(cls, cur, workspace_id, link, user_id, reason):
        link_id = link["id"]
        now_iso = datetime.utcnow().isoformat()
        inv_id = link["invoice_document_id"]
        cur.execute(
            """
            UPDATE match_links
            SET status = 'voided', review_note = ?, reviewed_by = ?, reviewed_at = ?, updated_at = ?
            WHERE workspace_id = ? AND id = ?
            """,
            ((reason or "Đảo/hủy liên kết đối soát").strip(), user_id, now_iso, now_iso, workspace_id, link_id),
        )
        cur.execute(
            """
            UPDATE payment_allocations
            SET allocation_status = 'voided', is_reviewed = 0, voided_by = ?, voided_at = ?, updated_at = ?
            WHERE workspace_id = ? AND match_link_id = ? AND allocation_status = 'active'
            """,
            (user_id, now_iso, now_iso, workspace_id, link_id),
        )

        if link["payment_kind"] == "bank_tx" and link["bank_transaction_id"]:
            cls._sync_bank_usage(cur, workspace_id, link["bank_transaction_id"])

        _write_audit_in_tx(
            cur, workspace_id, user_id, "THREE_WAY_MATCH_VOIDED", "match_link", link_id,
            {"invoice_document_id": inv_id, "link_type": link["link_type"], "reason": (reason or "").strip()},
        )

        if inv_id:
            refresh_non_cash_validations(cur, workspace_id, inv_id)
        return {"link_id": link_id, "status": "voided", "invoice_document_id": inv_id}

    @classmethod
    def get_workspace_three_way_view(cls, workspace_id: str) -> Dict[str, Any]:
        """Returns 3-Way Match board state, balances, POs, payment sources & Rule Pack status."""
        from src.rules.rule_pack import evaluate_workspace_same_day_non_cash, load_workspace_non_cash_rows

        with get_db_cursor(commit=False) as cur:
            ctx = cls._load_workspace_context(cur, workspace_id)
            inv_paid_active, inv_paid_reviewed, btx_alloc, vch_alloc = cls._compute_balances(ctx)
            rp_rows = load_workspace_non_cash_rows(cur, workspace_id)

            links_by_inv: Dict[str, List[Dict[str, Any]]] = {}
            for l in ctx["active_links"]:
                if l.get("invoice_document_id"):
                    links_by_inv.setdefault(l["invoice_document_id"], []).append(l)

            alloc_by_link: Dict[str, Dict[str, Any]] = {}
            for a in ctx["active_allocs"]:
                alloc_by_link[a["match_link_id"]] = a

            items: List[Dict[str, Any]] = []
            for inv_id, inv in ctx["invoices"].items():
                inv_total = safe_vnd_decimal(inv.get("total_amount"))
                paid_rev = inv_paid_reviewed.get(inv_id, Decimal("0"))
                paid_act = inv_paid_active.get(inv_id, Decimal("0"))
                inv_links = links_by_inv.get(inv_id, [])

                po_links = []
                pay_links = []
                has_conflict = any(l["status"] == "conflict" for l in inv_links)
                has_unreviewed_match = False
                for l in inv_links:
                    enriched = dict(l)
                    if l["link_type"] == "po_invoice":
                        po = ctx["pos"].get(l.get("po_document_id") or "")
                        enriched["po_filename"] = po["filename"] if po else ""
                        enriched["po_number"] = po["invoice_number"] if po else ""
                        enriched["po_total_amount"] = float(safe_vnd_decimal(po.get("total_amount"))) if po else 0.0
                        po_links.append(enriched)
                    elif l["link_type"] == "invoice_payment":
                        a = alloc_by_link.get(l["id"])
                        if a:
                            enriched["allocation_id"] = a["id"]
                            enriched["allocated_amount_vnd"] = float(safe_vnd_decimal(a["allocated_amount_vnd"]))
                            enriched["is_reviewed"] = bool(int(a.get("is_reviewed") or 0))
                            enriched["is_cash_deposit_excluded"] = bool(int(a.get("is_cash_deposit_excluded") or 0))
                        if l["status"] != "reviewed":
                            has_unreviewed_match = True
                        if l["payment_kind"] == "bank_tx" and l.get("bank_transaction_id"):
                            bt = ctx["bank_txs"].get(l["bank_transaction_id"])
                            enriched["payment_label"] = f"{bt['reference_no'] or 'GD'} · {bt['description'][:60]}" if bt else l["bank_transaction_id"]
                            enriched["payment_date"] = bt["transaction_date"] if bt else ""
                            enriched["payment_source_total_vnd"] = float(safe_vnd_decimal(bt["amount"])) if bt else 0.0
                        elif l["payment_kind"] == "bank_voucher" and l.get("payment_document_id"):
                            vd = ctx["vouchers"].get(l["payment_document_id"])
                            enriched["payment_label"] = f"UNC {vd['invoice_number'] or vd['filename']}" if vd else l["payment_document_id"]
                            enriched["payment_date"] = vd["invoice_date"] if vd else ""
                            enriched["payment_source_total_vnd"] = float(safe_vnd_decimal(vd["total_amount"])) if vd else 0.0
                        pay_links.append(enriched)

                if not inv_links:
                    overall_status = "unmatched"
                elif has_conflict:
                    overall_status = "conflict"
                elif inv_total > 0 and paid_rev == inv_total and not has_unreviewed_match:
                    overall_status = "reviewed"
                elif 0 < paid_rev < inv_total:
                    overall_status = "partial"
                elif inv_total > 0 and paid_act == inv_total:
                    overall_status = "matched"
                elif paid_act > Decimal("0") or po_links:
                    overall_status = "partial"
                else:
                    overall_status = "candidate"

                try:
                    rp_eval = evaluate_workspace_same_day_non_cash(workspace_id, inv_id, _rows=rp_rows)
                except Exception:
                    rp_eval = {}

                items.append({
                    "document_id": inv_id,
                    "filename": inv["filename"],
                    "doc_status": inv["doc_status"],  # Kept separate from 3-way status
                    "source_version": int(inv["source_version"]),
                    "invoice_number": inv.get("invoice_number") or "",
                    "invoice_date": inv.get("invoice_date") or "",
                    "vendor_name": inv.get("vendor_name") or "",
                    "vendor_tax_id": inv.get("vendor_tax_id") or "",
                    "total_amount_vnd": float(inv_total),
                    "confirmed_paid_vnd": float(paid_rev),
                    "allocated_total_vnd": float(paid_act),
                    "remaining_due_vnd": float(max(Decimal("0"), inv_total - paid_act)),
                    "three_way_status": overall_status,
                    "po_links": po_links,
                    "payment_links": pay_links,
                    "rule_evaluation": rp_eval,
                })

            po_list = []
            for pid, po in ctx["pos"].items():
                po_total = safe_vnd_decimal(po.get("total_amount"))
                linked_inv_total = sum(
                    (
                        safe_vnd_decimal(ctx["invoices"][l["invoice_document_id"]].get("total_amount"))
                        for l in ctx["active_links"]
                        if l["link_type"] == "po_invoice"
                        and l.get("status") != "conflict"
                        and l.get("po_document_id") == pid
                        and l.get("invoice_document_id") in ctx["invoices"]
                    ),
                    Decimal("0"),
                )
                po_list.append({
                    "document_id": pid,
                    "filename": po["filename"],
                    "source_version": int(po["source_version"]),
                    "po_number": po.get("invoice_number") or "",
                    "po_date": po.get("invoice_date") or "",
                    "vendor_name": po.get("vendor_name") or "",
                    "vendor_tax_id": po.get("vendor_tax_id") or "",
                    "total_amount_vnd": float(po_total),
                    "remaining_po_vnd": float(max(Decimal("0"), po_total - linked_inv_total)),
                })

            pay_sources_view = []
            for btx_id, bt in ctx["bank_txs"].items():
                tot = safe_vnd_decimal(bt.get("amount"))
                used = btx_alloc.get(btx_id, Decimal("0"))
                pay_sources_view.append({
                    "payment_kind": "bank_tx",
                    "source_id": btx_id,
                    "bank_transaction_id": btx_id,
                    "payment_document_id": bt.get("document_id"),
                    "label": f"Sao kê {bt.get('reference_no') or btx_id}",
                    "date": str(bt.get("transaction_date") or ""),
                    "description": str(bt.get("description") or ""),
                    "total_amount_vnd": float(tot),
                    "allocated_vnd": float(used),
                    "remaining_vnd": float(max(Decimal("0"), tot - used)),
                })
            for v_id, vd in ctx["vouchers"].items():
                tot = safe_vnd_decimal(vd.get("total_amount"))
                used = vch_alloc.get(v_id, Decimal("0"))
                pay_sources_view.append({
                    "payment_kind": "bank_voucher",
                    "source_id": v_id,
                    "bank_transaction_id": None,
                    "payment_document_id": v_id,
                    "label": f"UNC {vd.get('invoice_number') or vd['filename']}",
                    "date": str(vd.get("invoice_date") or ""),
                    "description": str((vd.get("raw_obj") or {}).get("memo") or vd.get("vendor_name") or ""),
                    "total_amount_vnd": float(tot),
                    "allocated_vnd": float(used),
                    "remaining_vnd": float(max(Decimal("0"), tot - used)),
                })

            return {
                "items": items,
                "count": len(items),
                "po_documents": po_list,
                "payment_sources": pay_sources_view,
            }
