# -*- coding: utf-8 -*-
"""
Comprehensive Tests for P2.2 & P2.3 (Roadmap 2027):
  - Dual-migration parity (0015 SQLite + 0004 PostgreSQL)
  - ExpensePolicyService + Blueprint RBAC (`401`/`403`/`200`/`201`), audit trail, statutory separation
  - QuoteComparator + Blueprint RBAC (`401`/`403`/`201`/`200`/`404`), variance flag & abstain
  - RAG auth guard (`401`/`403`), soft-delete exclusion, redacted citations, and strict abstain
"""

from decimal import Decimal
import json
from pathlib import Path
import re
import sys
import uuid

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app  # noqa: E402
from src.database import get_db_cursor  # noqa: E402
from src.rag.copilot_engine import CopilotEngine  # noqa: E402
from src.rag.embedder import LocalCPUEmbedder  # noqa: E402
from src.rag.vector_store import LocalInvoiceVectorStore  # noqa: E402
from src.rules.rule_pack import evaluate_workspace_same_day_non_cash  # noqa: E402
from src.services.expense_policy_service import ExpensePolicyError, ExpensePolicyService  # noqa: E402


def _seed_two_workspaces() -> dict:
    ws_a = f"ws_p22a_{uuid.uuid4().hex[:8]}"
    ws_b = f"ws_p22b_{uuid.uuid4().hex[:8]}"
    chief_id = f"usr_chief_{uuid.uuid4().hex[:8]}"
    acct_id = f"usr_acct_{uuid.uuid4().hex[:8]}"
    viewer_id = f"usr_view_{uuid.uuid4().hex[:8]}"
    outsider_id = f"usr_out_{uuid.uuid4().hex[:8]}"

    doc_high = f"doc_high_{uuid.uuid4().hex[:8]}"
    doc_disallowed = f"doc_dis_{uuid.uuid4().hex[:8]}"
    doc_ok = f"doc_ok_{uuid.uuid4().hex[:8]}"
    doc_within_quote = f"doc_wq_{uuid.uuid4().hex[:8]}"
    doc_b = f"doc_b_{uuid.uuid4().hex[:8]}"

    ext_high = f"ext_high_{uuid.uuid4().hex[:8]}"
    ext_dis = f"ext_dis_{uuid.uuid4().hex[:8]}"
    ext_ok = f"ext_ok_{uuid.uuid4().hex[:8]}"
    ext_wq = f"ext_wq_{uuid.uuid4().hex[:8]}"
    ext_b = f"ext_b_{uuid.uuid4().hex[:8]}"

    with get_db_cursor(commit=True) as cur:
        for uid, role in (
            (chief_id, "chief"),
            (acct_id, "accountant"),
            (viewer_id, "viewer"),
            (outsider_id, "admin"),
        ):
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
                (uid, f"{uid}@test.vn", role.title(), role),
            )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_a, "P2.2 Alpha WS", ws_a, chief_id),
        )
        cur.execute(
            "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
            (ws_b, "P2.2 Beta WS", ws_b, outsider_id),
        )
        for uid, role in ((chief_id, "chief"), (acct_id, "accountant"), (viewer_id, "viewer")):
            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                (f"mem_{uuid.uuid4().hex[:8]}", ws_a, uid, role),
            )
        cur.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, 'admin')",
            (f"mem_{uuid.uuid4().hex[:8]}", ws_b, outsider_id),
        )

        docs = [
            (doc_high, ws_a, "high.xml", "000101", "2026-11-10", "NHA HANG TIEP KHACH VIP", "0311111111", 25000000, ext_high, "Dịch vụ tiếp khách VIP phòng riêng"),
            (doc_disallowed, ws_a, "dis.xml", "000102", "2026-11-11", "TRUNG TAM GIAI TRI", "0312222222", 500000, ext_dis, "Dịch vụ karaoke giải trí cuối tuần"),
            (doc_ok, ws_a, "ok.xml", "000103", "2026-11-12", "VAN PHONG PHAM ABC", "0313333333", 2000000, ext_ok, "Giấy A4 Double A và bút bi"),
            (doc_within_quote, ws_a, "wq.xml", "000104", "2026-11-15", "NCC THIET BI A", "0314444444", 10400000, ext_wq, "Máy in laser văn phòng"),
            (doc_b, ws_b, "b.xml", "000201", "2026-11-15", "CONG TY BETA", "0315555555", 15000000, ext_b, "Dịch vụ tư vấn bảo mật Beta"),
        ]
        for did, wid, fname, inv_no, idate, vname, vmst, total, eid, desc in docs:
            cur.execute(
                "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
                "VALUES (?, ?, ?, ?, 100, 'text/xml', ?, 'invoice_xml', 'approved')",
                (did, wid, fname, f"/tmp/{fname}", uuid.uuid4().hex),
            )
            net = round(total / 1.1)
            vat = total - net
            cur.execute(
                "INSERT INTO extractions (id, document_id, version, is_current, invoice_number, invoice_date, "
                "vendor_name, vendor_tax_id, buyer_name, buyer_tax_id, net_amount, vat_amount, total_amount) "
                "VALUES (?, ?, 1, 1, ?, ?, ?, ?, 'CTY TEST', '0319999999', ?, ?, ?)",
                (eid, did, inv_no, idate, vname, vmst, net, vat, total),
            )
            cur.execute(
                "INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, total_amount) "
                "VALUES (?, ?, 1, ?, 'Goi', 1, ?, ?)",
                (f"li_{uuid.uuid4().hex[:8]}", eid, desc, net, net),
            )

    return {
        "ws_a": ws_a,
        "ws_b": ws_b,
        "chief_id": chief_id,
        "acct_id": acct_id,
        "viewer_id": viewer_id,
        "outsider_id": outsider_id,
        "doc_high": doc_high,
        "doc_disallowed": doc_disallowed,
        "doc_ok": doc_ok,
        "doc_within_quote": doc_within_quote,
        "doc_b": doc_b,
    }


def test_p2_2_dual_migration_parity():
    sql_sqlite = (PROJECT_ROOT / "migrations" / "0015_expense_policy_and_quotes.sql").read_text(encoding="utf-8")
    sql_pg = (PROJECT_ROOT / "migrations_pg" / "0004_expense_policy_and_quotes.sql").read_text(encoding="utf-8")

    for text in (sql_sqlite, sql_pg):
        assert "workspace_expense_policies" in text
        assert "purchase_quotes" in text
        assert re.search(r"UNIQUE\s*\(\s*workspace_id\s*,\s*policy_code\s*\)", text, re.IGNORECASE)
        for forbidden in ("BEGIN IMMEDIATE", "INSERT OR", "sqlite_master"):
            assert forbidden not in text

    assert "DOUBLE PRECISION" in sql_pg
    assert "TIMESTAMPTZ" in sql_pg

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('workspace_expense_policies', 'purchase_quotes')")
        names = {r["name"] for r in cur.fetchall()}
    assert names == {"workspace_expense_policies", "purchase_quotes"}


def test_expense_policy_rbac_audit_and_rule_pack_separation(monkeypatch):
    ctx = _seed_two_workspaces()
    client = app.test_client()
    base_a = f"/api/v1/workspaces/{ctx['ws_a']}"

    # 1. Unauthenticated access must fail 401 when app.testing=False
    monkeypatch.setattr(app, "testing", False)
    assert client.get(f"{base_a}/expense-policies").status_code == 401
    assert client.post(f"{base_a}/expense-policies", json={"policy_code": "P1", "policy_name": "N1"}).status_code == 401
    assert client.get(f"{base_a}/documents/{ctx['doc_high']}/expense-policy-check").status_code == 401
    monkeypatch.setattr(app, "testing", True)

    # 2. Accountant and outsider cannot create/update policies (403)
    res_acct = client.post(
        f"{base_a}/expense-policies",
        headers={"X-User-ID": ctx["acct_id"]},
        json={
            "policy_code": "CAP_TK",
            "policy_name": "Hạn mức tiếp khách",
            "category_keyword": "tiếp khách",
            "max_amount_vnd": 10000000,
            "action_on_exceed": "require_chief_approval",
        },
    )
    assert res_acct.status_code == 403

    res_out = client.post(
        f"{base_a}/expense-policies",
        headers={"X-User-ID": ctx["outsider_id"]},
        json={
            "policy_code": "CAP_TK",
            "policy_name": "Hạn mức tiếp khách",
            "category_keyword": "tiếp khách",
            "max_amount_vnd": 10000000,
            "action_on_exceed": "require_chief_approval",
        },
    )
    assert res_out.status_code == 403
    assert client.get(f"{base_a}/documents/{ctx['doc_high']}/expense-policy-check", headers={"X-User-ID": ctx["outsider_id"]}).status_code == 403

    # 3. Chief creates policies -> 201, upsert updates -> 200, audit log written
    res_create = client.post(
        f"{base_a}/expense-policies",
        headers={"X-User-ID": ctx["chief_id"]},
        json={
            "policy_code": "CAP_TK",
            "policy_name": "Hạn mức tiếp khách",
            "category_keyword": "tiếp khách",
            "max_amount_vnd": 12000000,
            "action_on_exceed": "require_chief_approval",
        },
    )
    assert res_create.status_code == 201
    assert res_create.get_json()["data"]["created"] is True

    res_update = client.post(
        f"{base_a}/expense-policies",
        headers={"X-User-ID": ctx["chief_id"]},
        json={
            "policy_code": "CAP_TK",
            "policy_name": "Hạn mức tiếp khách (điều chỉnh)",
            "category_keyword": "tiếp khách",
            "max_amount_vnd": 10000000,
            "action_on_exceed": "require_chief_approval",
        },
    )
    assert res_update.status_code == 200
    assert res_update.get_json()["data"]["created"] is False

    res_dis = client.post(
        f"{base_a}/expense-policies",
        headers={"X-User-ID": ctx["chief_id"]},
        json={
            "policy_code": "NO_KARAOKE",
            "policy_name": "Cấm chi giải trí karaoke",
            "category_keyword": "karaoke",
            "action_on_exceed": "disallow",
        },
    )
    assert res_dis.status_code == 201

    with get_db_cursor(commit=False) as cur:
        cur.execute(
            "SELECT COUNT(*) as cnt FROM audit_log WHERE workspace_id = ? AND action = 'EXPENSE_POLICY_UPSERTED'",
            (ctx["ws_a"],),
        )
        assert cur.fetchone()["cnt"] == 3

    # 4. Evaluate documents as viewer+
    r_high = client.get(f"{base_a}/documents/{ctx['doc_high']}/expense-policy-check", headers={"X-User-ID": ctx["viewer_id"]})
    assert r_high.status_code == 200
    d_high = r_high.get_json()["data"]
    assert d_high["status"] == "REQUIRES_CHIEF_APPROVAL"
    assert d_high["policy_layer"] == "internal_expense_policy"
    assert d_high["statutory_override_allowed"] is False
    assert d_high["violation_count"] == 1
    assert d_high["violations"][0]["policy_code"] == "CAP_TK"

    r_dis = client.get(f"{base_a}/documents/{ctx['doc_disallowed']}/expense-policy-check", headers={"X-User-ID": ctx["viewer_id"]})
    assert r_dis.get_json()["data"]["status"] == "POLICY_DISALLOWED"

    r_ok = client.get(f"{base_a}/documents/{ctx['doc_ok']}/expense-policy-check", headers={"X-User-ID": ctx["viewer_id"]})
    assert r_ok.get_json()["data"]["status"] == "PASS"
    assert r_ok.get_json()["data"]["violation_count"] == 0

    # Cross-tenant document ID must return 404
    assert client.get(f"{base_a}/documents/{ctx['doc_b']}/expense-policy-check", headers={"X-User-ID": ctx["viewer_id"]}).status_code == 404

    # Statutory separation: internal policy NEVER alters statutory Rule Pack 2026
    rp_before = evaluate_workspace_same_day_non_cash(ctx["ws_a"], ctx["doc_high"])
    ExpensePolicyService.upsert_policy(
        ctx["ws_a"],
        ctx["chief_id"],
        policy_code="CAP_TK",
        policy_name="Mở rộng hạn mức",
        category_keyword="tiếp khách",
        max_amount_vnd=50000000,
        action_on_exceed="warn",
    )
    rp_after = evaluate_workspace_same_day_non_cash(ctx["ws_a"], ctx["doc_high"])
    assert rp_before["threshold_vnd"] == rp_after["threshold_vnd"]
    assert rp_before["requires_non_cash"] is True
    assert rp_after["requires_non_cash"] is True


def test_purchase_quote_comparison_and_isolation(monkeypatch):
    ctx = _seed_two_workspaces()
    client = app.test_client()
    base_a = f"/api/v1/workspaces/{ctx['ws_a']}"

    # 1. Unauthenticated blocked with 401
    monkeypatch.setattr(app, "testing", False)
    assert client.post(f"{base_a}/quotes", json={"rfq_code": "RFQ-1"}).status_code == 401
    assert client.get(f"{base_a}/quotes/compare?rfq_code=RFQ-1").status_code == 401
    monkeypatch.setattr(app, "testing", True)

    # 2. Viewer cannot add quote (403); outsider blocked (403)
    assert client.post(
        f"{base_a}/quotes",
        headers={"X-User-ID": ctx["viewer_id"]},
        json={"rfq_code": "RFQ-2026-01", "vendor_name": "NCC A", "item_name": "Máy in", "quantity": 1, "unit_price_vnd": 10000000},
    ).status_code == 403
    assert client.get(f"{base_a}/quotes/compare?rfq_code=RFQ-2026-01", headers={"X-User-ID": ctx["outsider_id"]}).status_code == 403

    # 3. Cross-tenant source_document_id rejected with 404
    assert client.post(
        f"{base_a}/quotes",
        headers={"X-User-ID": ctx["acct_id"]},
        json={
            "rfq_code": "RFQ-2026-01",
            "vendor_name": "NCC A",
            "item_name": "Máy in",
            "quantity": 1,
            "unit_price_vnd": 10000000,
            "source_document_id": ctx["doc_b"],
        },
    ).status_code == 404

    # 4. Accountant creates two quotes for RFQ-2026-01 -> 201 + audit log
    q1 = client.post(
        f"{base_a}/quotes",
        headers={"X-User-ID": ctx["acct_id"]},
        json={
            "rfq_code": "RFQ-2026-01",
            "vendor_name": "NCC THIET BI A",
            "vendor_tax_id": "0314444444",
            "item_name": "Máy in laser",
            "quantity": 1,
            "unit_price_vnd": 10000000,
            "source_document_id": ctx["doc_within_quote"],
        },
    )
    assert q1.status_code == 201
    q2 = client.post(
        f"{base_a}/quotes",
        headers={"X-User-ID": ctx["acct_id"]},
        json={
            "rfq_code": "RFQ-2026-01",
            "vendor_name": "NCC THIET BI B",
            "vendor_tax_id": "0316666666",
            "item_name": "Máy in laser",
            "quantity": 1,
            "unit_price_vnd": 12500000,
        },
    )
    assert q2.status_code == 201

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) as cnt FROM audit_log WHERE workspace_id = ? AND action = 'PURCHASE_QUOTE_CREATED'", (ctx["ws_a"],))
        assert cur.fetchone()["cnt"] == 2

    # 5. Empty RFQ abstains cleanly
    r_empty = client.get(f"{base_a}/quotes/compare?rfq_code=RFQ-EMPTY", headers={"X-User-ID": ctx["viewer_id"]})
    assert r_empty.status_code == 200
    assert r_empty.get_json()["data"]["status"] == "ABSTAIN_NO_QUOTES"

    # 6. Cross-tenant invoice_document_id rejected with 404
    assert client.get(
        f"{base_a}/quotes/compare?rfq_code=RFQ-2026-01&invoice_document_id={ctx['doc_b']}",
        headers={"X-User-ID": ctx["viewer_id"]},
    ).status_code == 404

    # 7. Within tolerance (+4% vs lowest 10M -> PASS)
    r_pass = client.get(
        f"{base_a}/quotes/compare?rfq_code=RFQ-2026-01&invoice_document_id={ctx['doc_within_quote']}",
        headers={"X-User-ID": ctx["viewer_id"]},
    )
    assert r_pass.status_code == 200
    d_pass = r_pass.get_json()["data"]
    assert d_pass["quote_count"] == 2
    assert d_pass["spread_pct"] == 25.0
    assert d_pass["lowest_quote"]["vendor_name"] == "NCC THIET BI A"
    assert d_pass["invoice_comparison"]["variance_status"] == "PASS"
    assert d_pass["invoice_comparison"]["flag"] is None

    # 8. Exceeds tolerance (doc_high 25M vs 10M -> +150% > 5% -> WARNING + QUOTE_PRICE_VARIANCE)
    r_warn = client.get(
        f"{base_a}/quotes/compare?rfq_code=RFQ-2026-01&invoice_document_id={ctx['doc_high']}",
        headers={"X-User-ID": ctx["viewer_id"]},
    )
    assert r_warn.status_code == 200
    d_warn = r_warn.get_json()["data"]
    assert d_warn["status"] == "WARNING"
    assert d_warn["invoice_comparison"]["variance_status"] == "WARNING"
    assert d_warn["invoice_comparison"]["flag"] == "QUOTE_PRICE_VARIANCE"


def test_rag_auth_soft_delete_citations_and_abstain(monkeypatch):
    ctx = _seed_two_workspaces()
    client = app.test_client()
    base_a = f"/api/v1/workspaces/{ctx['ws_a']}"

    # 1. Unauthenticated calls must return 401 UNAUTHENTICATED
    monkeypatch.setattr(app, "testing", False)
    r_unauth = client.post(f"{base_a}/copilot/query", json={"prompt": "máy chủ Dell"})
    assert r_unauth.status_code == 401
    err_unauth = r_unauth.get_json()["error"]
    assert err_unauth == "UNAUTHENTICATED" or err_unauth.get("code") == "UNAUTHENTICATED"
    assert client.post(f"{base_a}/rag/chat", json={"prompt": "máy chủ Dell"}).status_code == 401
    assert client.get(f"{base_a}/kbs").status_code == 401
    assert client.get(f"{base_a}/copilot/sessions").status_code == 401
    monkeypatch.setattr(app, "testing", True)

    # 2. Cross-tenant outsider returns 403
    assert client.post(
        f"{base_a}/copilot/query",
        headers={"X-User-ID": ctx["outsider_id"]},
        json={"prompt": "máy chủ Dell"},
    ).status_code == 403

    # Index workspace A chunk with sensitive MST that must be redacted in excerpt
    store = LocalInvoiceVectorStore()
    store.add_chunks([
        {
            "id": f"chk_{uuid.uuid4().hex[:10]}",
            "workspace_id": ctx["ws_a"],
            "document_id": ctx["doc_ok"],
            "chunk_type": "text_passage",
            "title": "Biên bản bàn giao thiết bị",
            "content": "Bàn giao máy chủ Dell PowerEdge R750 cho kho TP.HCM theo hợp đồng MST: 0313333333 token=secret_abc_99.",
            "metadata": {"invoice_number": "000103", "page": 2, "field_ref": "line_items"},
        }
    ])

    # 3. Valid workspace search returns verified citation with redacted excerpt
    r_hit = client.post(
        f"{base_a}/copilot/query",
        headers={"X-User-ID": ctx["viewer_id"]},
        json={"prompt": "máy chủ Dell PowerEdge R750 kho TP.HCM"},
    )
    assert r_hit.status_code == 200
    data_hit = r_hit.get_json()["data"]
    assert data_hit["abstained"] is False
    assert data_hit["evidence_verified"] is True
    assert data_hit["citation_count"] >= 1
    cit = data_hit["citations"][0]
    assert cit["workspace_id"] == ctx["ws_a"]
    assert cit["document_id"] == ctx["doc_ok"]
    assert "0313333333" not in cit["excerpt"]
    assert "secret_abc_99" not in cit["excerpt"]

    # Check SSE stream_chat final event includes abstained + citation_count + evidence_verified
    monkeypatch.setattr("src.rag.copilot_engine.time.sleep", lambda _: None)
    r_sse = client.post(
        f"{base_a}/rag/chat",
        headers={"X-User-ID": ctx["viewer_id"]},
        json={"prompt": "máy chủ Dell PowerEdge R750 kho TP.HCM"},
        buffered=True,
    )
    assert r_sse.status_code == 200
    events = [json.loads(ln[6:]) for ln in r_sse.get_data(as_text=True).splitlines() if ln.startswith("data: ")]
    final_evt = [ev for ev in events if ev.get("done") is True][-1]
    assert final_evt["abstained"] is False
    assert final_evt["evidence_verified"] is True
    assert final_evt["citation_count"] >= 1

    # 4. Unrelated query below min_similarity must abstain honestly
    r_unrel = client.post(
        f"{base_a}/copilot/query",
        headers={"X-User-ID": ctx["viewer_id"]},
        json={"prompt": "lịch sử giải vô địch bóng đá thế giới 1930"},
    )
    assert r_unrel.status_code == 200
    d_unrel = r_unrel.get_json()["data"]
    assert d_unrel["abstained"] is True
    assert d_unrel["abstain_reason"] == "INSUFFICIENT_SOURCE_EVIDENCE"
    assert d_unrel["evidence_verified"] is False
    assert d_unrel["citations"] == []

    # 5. Cross-tenant document scope must abstain without disclosing cross-tenant doc
    r_scope = client.post(
        f"{base_a}/copilot/query",
        headers={"X-User-ID": ctx["viewer_id"]},
        json={"prompt": "máy chủ Dell", "scope_type": "document", "scope_id": ctx["doc_b"]},
    )
    assert r_scope.status_code == 200
    d_scope = r_scope.get_json()["data"]
    assert d_scope["abstained"] is True
    assert d_scope["abstain_reason"] == "DOCUMENT_NOT_FOUND_IN_WORKSPACE"
    assert d_scope["evidence_verified"] is False
    assert d_scope["citations"] == []

    # 6. Soft-deleted document chunks are excluded in SQL and trigger abstain
    with get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE documents SET deleted_at = CURRENT_TIMESTAMP WHERE id = ?", (ctx["doc_ok"],))

    r_deleted = client.post(
        f"{base_a}/copilot/query",
        headers={"X-User-ID": ctx["viewer_id"]},
        json={"prompt": "máy chủ Dell PowerEdge R750 kho TP.HCM"},
    )
    assert r_deleted.status_code == 200
    d_del = r_deleted.get_json()["data"]
    assert d_del["abstained"] is True
    assert d_del["abstain_reason"] == "INSUFFICIENT_SOURCE_EVIDENCE"
    assert d_del["evidence_verified"] is False
    assert d_del["citations"] == []


def test_rag_title_secret_redaction_and_overflow_bounds(monkeypatch):
    import pytest

    ctx = _seed_two_workspaces()
    client = app.test_client()
    base_a = f"/api/v1/workspaces/{ctx['ws_a']}"

    # 1. Regression for P2 Codex probe: huge int / Decimal / digit-string overflow must return 400, never 500
    r_int_overflow = client.post(
        f"{base_a}/expense-policies",
        headers={"X-User-ID": ctx["chief_id"]},
        data=json.dumps({
            "policy_code": "CAP_OVF",
            "policy_name": "Test Overflow",
            "max_amount_vnd": 10**400,
            "action_on_exceed": "warn",
        }),
        content_type="application/json",
    )
    assert r_int_overflow.status_code == 400
    assert r_int_overflow.get_json()["error"]["code"] == "INVALID_AMOUNT"

    r_str_overflow = client.post(
        f"{base_a}/expense-policies",
        headers={"X-User-ID": ctx["chief_id"]},
        json={
            "policy_code": "CAP_OVF2",
            "policy_name": "Test Overflow Str",
            "max_amount_vnd": "9" * 400,
            "action_on_exceed": "warn",
        },
    )
    assert r_str_overflow.status_code == 400
    assert r_str_overflow.get_json()["error"]["code"] == "INVALID_AMOUNT"

    with pytest.raises(ExpensePolicyError) as dec_err:
        ExpensePolicyService.upsert_policy(
            ctx["ws_a"],
            ctx["chief_id"],
            policy_code="CAP_DEC_OVF",
            policy_name="Test Decimal Overflow",
            max_amount_vnd=Decimal("1e400"),
            action_on_exceed="warn",
        )
    assert dec_err.value.status_code == 400

    # Sibling quote boundaries: huge unit_price_vnd / quantity / tolerance must return 400
    r_q_ovf = client.post(
        f"{base_a}/quotes",
        headers={"X-User-ID": ctx["acct_id"]},
        data=json.dumps({
            "rfq_code": "RFQ-OVF",
            "vendor_name": "NCC Test",
            "item_name": "Server",
            "quantity": 1,
            "unit_price_vnd": 10**400,
        }),
        content_type="application/json",
    )
    assert r_q_ovf.status_code == 400
    assert client.post(
        f"{base_a}/quotes",
        headers={"X-User-ID": ctx["acct_id"]},
        data=json.dumps({
            "rfq_code": "RFQ-OVF",
            "vendor_name": "NCC Test",
            "item_name": "Server",
            "quantity": 10**400,
            "unit_price_vnd": 100000,
        }),
        content_type="application/json",
    ).status_code == 400
    assert client.get(
        f"{base_a}/quotes/compare?rfq_code=RFQ-OVF&variance_tolerance_pct=1e400",
        headers={"X-User-ID": ctx["viewer_id"]},
    ).status_code == 400

    # 2. Regression for P1 Codex probe: secret inside chunk title/metadata must NOT leak into RAG answer, citations, or LLM context
    secret_chunk = {
        "id": f"chk_title_{uuid.uuid4().hex[:10]}",
        "workspace_id": ctx["ws_a"],
        "document_id": ctx["doc_ok"],
        "chunk_type": "text_passage",
        "title": "Hồ sơ api_key=probeTitleSecret MST: 0313333333",
        "content": "Quy trình lưu trữ máy chủ kế toán sao lưu định kỳ hàng tháng tại kho quận Ba Đình.",
        "metadata": {
            "invoice_number": "token=probeMetaSecret",
            "page": "secret=probePageSecret",
            "field_ref": "api_key=probeFieldSecret",
        },
    }

    # Direct unit test of LLM context builder
    llm_ctx = CopilotEngine._build_llm_context([secret_chunk])
    assert "probeTitleSecret" not in llm_ctx
    assert "0313333333" not in llm_ctx
    assert "[REDACTED_SECRET]" in llm_ctx

    # Index under active embedder (E5 or Native) and test full query
    store = LocalInvoiceVectorStore()
    store.add_chunks([secret_chunk])

    r_e5 = client.post(
        f"{base_a}/copilot/query",
        headers={"X-User-ID": ctx["viewer_id"]},
        json={"prompt": "máy chủ kế toán sao lưu định kỳ kho quận Ba Đình"},
    )
    assert r_e5.status_code == 200
    d_e5 = r_e5.get_json()["data"]
    assert d_e5["abstained"] is False
    assert "probeTitleSecret" not in d_e5["answer"]
    assert "probeMetaSecret" not in d_e5["answer"]
    assert "0313333333" not in d_e5["answer"]
    assert all("probeTitleSecret" not in json.dumps(c, ensure_ascii=False) for c in d_e5["citations"])
    assert all("probeMetaSecret" not in json.dumps(c, ensure_ascii=False) for c in d_e5["citations"])

    # Also verify forced Native Dense Projector mode (simulating CI without HF model cache)
    native_embedder = LocalCPUEmbedder()
    native_embedder._is_loaded = True
    native_embedder._hf_model = None
    native_embedder._hf_tokenizer = None
    monkeypatch.setattr(LocalCPUEmbedder, "_instance", native_embedder)
    native_store = LocalInvoiceVectorStore(embedder=native_embedder)
    native_store.add_chunks([secret_chunk])

    r_native = client.post(
        f"{base_a}/copilot/query",
        headers={"X-User-ID": ctx["viewer_id"]},
        json={"prompt": "máy chủ kế toán sao lưu định kỳ kho quận Ba Đình"},
    )
    assert r_native.status_code == 200
    d_native = r_native.get_json()["data"]
    assert d_native["abstained"] is False
    assert "probeTitleSecret" not in d_native["answer"]
    assert "probeMetaSecret" not in d_native["answer"]
    assert "0313333333" not in d_native["answer"]
    assert all("probeTitleSecret" not in json.dumps(c, ensure_ascii=False) for c in d_native["citations"])
    assert all("probeMetaSecret" not in json.dumps(c, ensure_ascii=False) for c in d_native["citations"])

    for result in (d_e5, d_native):
        for secret in ("probeFieldSecret", "probePageSecret"):
            assert secret not in json.dumps(result, ensure_ascii=False)

    monkeypatch.setattr("src.rag.copilot_engine.time.sleep", lambda _: None)
    response = client.post(
        f"{base_a}/rag/chat",
        headers={"X-User-ID": ctx["viewer_id"]},
        json={"prompt": "máy chủ kế toán sao lưu định kỳ kho quận Ba Đình"},
        buffered=True,
    )
    assert response.status_code == 200
    stream = response.get_data(as_text=True)
    for secret in ("probeTitleSecret", "probeMetaSecret", "probeFieldSecret", "probePageSecret", "0313333333"):
        assert secret not in stream


def test_quote_explicit_total_cannot_bypass_product_limit():
    ctx = _seed_two_workspaces()
    client = app.test_client()
    for supplied_total in (None, 1):
        payload = {
            "rfq_code": "RFQ_PRODUCT_OVERFLOW", "vendor_name": "Vendor",
            "item_name": "Server", "quantity": 1000000000,
            "unit_price_vnd": 1000000000,
        }
        if supplied_total is not None:
            payload["total_amount_vnd"] = supplied_total
        response = client.post(
            f"/api/v1/workspaces/{ctx['ws_a']}/quotes",
            headers={"X-User-ID": ctx["acct_id"]}, json=payload,
        )
        assert response.status_code == 400
        assert response.get_json()["error"]["code"] == "INVALID_AMOUNT"
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) AS cnt FROM purchase_quotes WHERE workspace_id = ?", (ctx["ws_a"],))
        assert cur.fetchone()["cnt"] == 0


def test_p1_p2_ui_panels_and_github_pages_render():
    ctx = _seed_two_workspaces()
    client = app.test_client()
    headers = {"X-User-ID": ctx["chief_id"]}

    r_dash = client.get(f"/workspaces/{ctx['ws_a']}/dashboard", headers=headers)
    assert r_dash.status_code == 200
    assert "p2-governance-grid" in r_dash.get_data(as_text=True)

    r_rec = client.get(f"/workspaces/{ctx['ws_a']}/reconcile", headers=headers)
    assert r_rec.status_code == 200
    rec_html = r_rec.get_data(as_text=True)
    assert "panel-quotes" in rec_html
    assert "mode-btn-quotes" in rec_html

    r_insp = client.get(f"/workspaces/{ctx['ws_a']}/documents/{ctx['doc_ok']}/inspector", headers=headers)
    assert r_insp.status_code == 200
    assert "sec-coa-policy" in r_insp.get_data(as_text=True)

    gh_html = (PROJECT_ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert "VNExtract" in gh_html
    assert "MISA SME.NET 2024" in gh_html
    assert "Đa doanh nghiệp" in gh_html
    assert "https://vn-invoice-extractor.vercel.app/login" in gh_html
    assert "Be+Vietnam+Pro" in gh_html
    for forbidden in (
        "v2.0",
        "v3.0",
        "api/index.py",
        "hf_space_app.py",
        "hf.space",
        "SQLite",
        "PostgreSQL",
        "Pytest",
        "begin_write_lock",
        "VNEXTRACT_AUTO_SEED",
        "37 bảng",
        "Lora",
        "JetBrains+Mono",
    ):
        assert forbidden not in gh_html

    r_login = client.get("/login")
    assert r_login.status_code == 200
    login_html = r_login.get_data(as_text=True)
    assert "Be+Vietnam+Pro" in login_html
    assert "https://philipsgn.github.io/vn-invoice-extractor/" in login_html
    for forbidden_login in ("Supabase", "ZeroGPU", "ProMax", "family=Inter"):
        assert forbidden_login not in login_html


def test_phase_c_content_vector_abstains_out_of_domain_and_keeps_invoice_citations(monkeypatch):
    from src.rag.vector_store import LocalInvoiceVectorStore

    ctx = _seed_two_workspaces()
    client = app.test_client()
    base = f"/api/v1/workspaces/{ctx['ws_a']}"

    def scoped_search(self, workspace_id, query, top_k=4, document_id=None, exclude_chunk_types=None):
        return [{
            "workspace_id": workspace_id, "document_id": ctx["doc_ok"],
            "title": "\u0056\u0103n ph\u00f2ng ph\u1ea9m", "content": "\u0043\u00e1c m\u1eb7t h\u00e0ng gi\u1ea5y in ho\u1eb7c v\u0103n ph\u00f2ng ph\u1ea9m \u0111\u00e3 mua.",
            "score": 0.31, "metadata": {"invoice_number": "000001", "page": 1, "field_ref": "line_items"},
        }]

    monkeypatch.setattr(LocalInvoiceVectorStore, "search", scoped_search)
    headers = {"X-User-ID": ctx["viewer_id"]}
    outside = client.post(f"{base}/copilot/query", headers=headers, json={"prompt": "\u0047i\u00e1 c\u1ed5 phi\u1ebfu Vinamilk h\u00f4m nay l\u00e0 bao nhi\u00eau?"}).get_json()["data"]
    assert outside["abstained"] is True
    assert outside["abstain_reason"] == "INSUFFICIENT_SOURCE_EVIDENCE"
    assert outside["citations"] == []

    inside = client.post(f"{base}/copilot/query", headers=headers, json={"prompt": "\u0043\u00e1c m\u1eb7t h\u00e0ng gi\u1ea5y in ho\u1eb7c v\u0103n ph\u00f2ng ph\u1ea9m n\u00e0o \u0111\u00e3 mua?"}).get_json()["data"]
    assert inside["abstained"] is False
    assert inside["citation_count"] == 1
    assert inside["citations"][0]["document_id"] == ctx["doc_ok"]


def test_stage2_chunker_and_copilot_never_emit_empty_vat_rate():
    from src.rag.chunker import DocumentChunker
    from src.rag.copilot_engine import _format_chunk_content_vi

    chunks = DocumentChunker.chunk_invoice(
        invoice_doc={
            "id": "doc_vat",
            "invoice_number": "0000101",
            "invoice_date": "2026-11-10",
            "net_amount": 3000000,
            "vat_rate": "",
            "vat_amount": 300000,
            "total_amount": 3300000,
            "line_items": [{"line_no": 1, "description": "Giấy in A4", "quantity": 1, "unit_price": 3000000, "total_amount": 3000000}],
        },
        workspace_id="ws_vat",
        kb_id="kb_vat",
    )
    footer = next(c for c in chunks if c["chunk_type"] == "footer")
    assert "Thuế suất GTGT: 10%," in footer["content"]
    assert "Thuế suất GTGT: ," not in footer["content"]

    unknown_chunks = DocumentChunker.chunk_invoice(
        invoice_doc={"id": "doc_vat2", "invoice_number": "0000102", "net_amount": 0, "vat_rate": "", "vat_amount": 0, "total_amount": 0, "line_items": []},
        workspace_id="ws_vat",
        kb_id="kb_vat",
    )
    unknown_footer = next(c for c in unknown_chunks if c["chunk_type"] == "footer")
    assert "Thuế suất GTGT: Chưa xác định," in unknown_footer["content"]
    assert _format_chunk_content_vi("- Thuế suất GTGT: , Tiền thuế GTGT: 300,000 VNĐ") == "- Thuế suất GTGT: Chưa xác định, Tiền thuế GTGT: 300,000 VNĐ"
    assert _format_chunk_content_vi("Thuế suất: , Tiền thuế: 0") == "Thuế suất: Chưa xác định, Tiền thuế: 0"
