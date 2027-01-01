# -*- coding: utf-8 -*-
"""
Tests for Read-Only Agentic Audit Copilot (`src/rag/audit_agent.py`):
  - Multi-step StateGraph routing & tool orchestration (Zero DB mutations / HITL only)
  - Document-scope isolation & 401/403/404 tenant security on /copilot/audit-investigate
  - Empty workspace abstention (INSUFFICIENT_SOURCE_EVIDENCE) & recursive PII redaction
  - Optional LangGraph adapter branch (`langgraph.graph.StateGraph`) + pure-Python fallback
"""

import json
import sys
import types
import uuid
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app  # noqa: E402
from src.database import get_db_cursor  # noqa: E402
from src.rag.audit_agent import AuditInvestigationAgent  # noqa: E402
from src.services.expense_policy_service import ExpensePolicyService  # noqa: E402


def _seed_audit_workspaces() -> dict:
    ws_a = f"ws_ag_a_{uuid.uuid4().hex[:8]}"
    ws_b = f"ws_ag_b_{uuid.uuid4().hex[:8]}"
    ws_empty = f"ws_ag_e_{uuid.uuid4().hex[:8]}"

    chief_id = f"usr_chief_{uuid.uuid4().hex[:8]}"
    outsider_id = f"usr_out_{uuid.uuid4().hex[:8]}"

    doc_ok = f"doc_ok_{uuid.uuid4().hex[:8]}"
    doc_cash = f"doc_cash_{uuid.uuid4().hex[:8]}"
    doc_pol = f"doc_pol_{uuid.uuid4().hex[:8]}"
    doc_b = f"doc_b_{uuid.uuid4().hex[:8]}"

    with get_db_cursor(commit=True) as cur:
        for uid, role in ((chief_id, "chief"), (outsider_id, "admin")):
            cur.execute(
                "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', ?, ?)",
                (uid, f"{uid}@test.vn", role.title(), role),
            )
        for wid, name, owner in (
            (ws_a, "Audit Alpha", chief_id),
            (ws_b, "Audit Beta", outsider_id),
            (ws_empty, "Audit Empty", chief_id),
        ):
            cur.execute(
                "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
                (wid, name, wid, owner),
            )
            cur.execute(
                "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, ?, ?, ?)",
                (f"mem_{uuid.uuid4().hex[:8]}", wid, owner, "chief" if owner == chief_id else "admin"),
            )

        rows = [
            (doc_ok, ws_a, "ok_vpp.xml", "approved", "0000101", "2026-11-10", "CÔNG TY VPP SÀI GÒN", "0312345678", 3000000, 300000, 3300000, "TM", "Giấy in Double A A4"),
            (doc_cash, ws_a, "cash_over5m.xml", "needs_review", "0000103", "2026-11-12", "CÔNG TY THIẾT BỊ MINH ANH", "0314444444", 8000000, 800000, 8800000, "TM", "Ghế công thái học"),
            (doc_pol, ws_a, "vip_tiepkhach.xml", "needs_review", "0000518", "2026-11-22", "NHÀ HÀNG TIẾP KHÁCH VIP", "0311111111", 16363636, 1636364, 18000000, "CK", "Dịch vụ tiếp khách VIP"),
            (doc_b, ws_b, "foreign_ws_b.xml", "approved", "0000999", "2026-11-25", "CÔNG TY BETA", "0399999999", 50000000, 5000000, 55000000, "CK", "Hợp đồng bảo mật Beta"),
        ]
        for did, wid, fname, st, inv_no, idate, vname, vmst, net, vat, total, pay, desc in rows:
            cur.execute(
                "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
                "VALUES (?, ?, ?, ?, 120, 'text/xml', ?, 'invoice_xml', ?)",
                (did, wid, fname, f"/tmp/{fname}", uuid.uuid4().hex, st),
            )
            eid = f"ext_{uuid.uuid4().hex[:8]}"
            cur.execute(
                "INSERT INTO extractions (id, document_id, version, is_current, invoice_type, invoice_number, invoice_date, "
                "vendor_name, vendor_tax_id, buyer_name, buyer_tax_id, payment_method, net_amount, vat_amount, total_amount) "
                "VALUES (?, ?, 1, 1, 'HOA_DON_XML', ?, ?, ?, ?, 'CTY TEST', '0109876543', ?, ?, ?, ?)",
                (eid, did, inv_no, idate, vname, vmst, pay, net, vat, total),
            )
            cur.execute(
                "INSERT INTO line_items (id, extraction_id, line_no, description, unit, quantity, unit_price, total_amount, vat_rate, vat_amount) "
                "VALUES (?, ?, 1, ?, 'Gói', 1, ?, ?, '10', ?)",
                (f"li_{uuid.uuid4().hex[:8]}", eid, desc, net, net, vat),
            )

    ExpensePolicyService.upsert_policy(
        workspace_id=ws_a,
        actor_user_id=chief_id,
        policy_code="MEALS_CAP_10M",
        policy_name="Hạn mức tiếp khách",
        category_keyword="tiếp khách",
        max_amount_vnd=10_000_000,
        action_on_exceed="require_chief_approval",
    )
    return {
        "ws_a": ws_a,
        "ws_b": ws_b,
        "ws_empty": ws_empty,
        "chief_id": chief_id,
        "outsider_id": outsider_id,
        "doc_ok": doc_ok,
        "doc_cash": doc_cash,
        "doc_pol": doc_pol,
        "doc_b": doc_b,
    }


def test_agentic_audit_multi_step_workspace_investigation_and_zero_mutations():
    ctx = _seed_audit_workspaces()
    client = app.test_client()
    headers = {"X-User-ID": ctx["chief_id"]}

    # 1) Via /copilot/query using natural Vietnamese multi-step audit prompt
    r_query = client.post(
        f"/api/v1/workspaces/{ctx['ws_a']}/copilot/query",
        headers=headers,
        json={"prompt": "Rà soát rủi ro thuế, hạn mức & khóa kỳ tháng 11/2026"},
    )
    assert r_query.status_code == 200
    body = r_query.get_json()
    assert body["success"] is True
    data = body["data"]
    assert data["intent"] == "AGENTIC_AUDIT"
    assert data["human_in_the_loop"] is True
    assert data["abstained"] is False
    assert data["evidence_verified"] is True
    assert data["graph_engine"] == "deterministic_state_graph"
    assert data["findings"]["spending"]["invoice_count"] == 3
    assert "**3 chứng từ**" in data["answer"]

    nodes_executed = [step["node"] for step in data["tool_trace"]]
    for expected_node in ("plan", "gather_evidence", "critic_verify", "propose_actions", "synthesize_brief"):
        assert expected_node in nodes_executed

    assert data["findings"]["expense_policy"]["breach_count"] == 1
    assert data["findings"]["non_cash_tax"]["risk_count"] >= 1
    assert data["findings"]["period_close"]["period_key"] == "2026-11"
    assert data["findings"]["period_close"]["can_close"] is False
    assert data["findings"]["period_close"]["blocking_count"] == 2
    assert len(data["action_items"]) >= 3
    for act in data["action_items"]:
        assert act["requires_human_approval"] is True
        assert act["auto_executed"] is False

    # 2) Via dedicated /copilot/audit-investigate endpoint
    r_ep = client.post(
        f"/api/v1/workspaces/{ctx['ws_a']}/copilot/audit-investigate",
        headers=headers,
        json={"period_key": "2026-11"},
    )
    assert r_ep.status_code == 200
    assert r_ep.get_json()["data"]["intent"] == "AGENTIC_AUDIT"

    # 3) Verify zero mutations: document statuses and accounting_periods remain untouched
    with get_db_cursor(commit=False) as cur:
        cur.execute(
            "SELECT id, status FROM documents WHERE workspace_id = ? ORDER BY id",
            (ctx["ws_a"],),
        )
        statuses = {r["id"]: r["status"] for r in cur.fetchall()}
        assert statuses[ctx["doc_ok"]] == "approved"
        assert statuses[ctx["doc_cash"]] == "needs_review"
        assert statuses[ctx["doc_pol"]] == "needs_review"

        cur.execute(
            "SELECT COUNT(*) as cnt FROM accounting_periods WHERE workspace_id = ?",
            (ctx["ws_a"],),
        )
        assert int(cur.fetchone()["cnt"]) == 0


def test_agentic_audit_document_scope_isolation_and_cross_tenant_block(monkeypatch):
    ctx = _seed_audit_workspaces()
    client = app.test_client()

    # Unauthenticated -> 401 UNAUTHENTICATED (temporarily disable Flask testing bypass)
    monkeypatch.setattr(app, "testing", False)
    r_unauth = client.post(
        f"/api/v1/workspaces/{ctx['ws_a']}/copilot/audit-investigate",
        json={"period_key": "2026-11"},
    )
    assert r_unauth.status_code == 401
    err_unauth = r_unauth.get_json()["error"]
    assert err_unauth == "UNAUTHENTICATED" or err_unauth.get("code") == "UNAUTHENTICATED"
    monkeypatch.setattr(app, "testing", True)

    # Cross-tenant outsider -> 403
    r_out = client.post(
        f"/api/v1/workspaces/{ctx['ws_a']}/copilot/audit-investigate",
        headers={"X-User-ID": ctx["outsider_id"]},
        json={"period_key": "2026-11"},
    )
    assert r_out.status_code == 403

    # Document-scoped audit on doc_ok must NEVER leak totals or citations of 18M/8.8M docs
    r_doc = client.post(
        f"/api/v1/workspaces/{ctx['ws_a']}/copilot/audit-investigate",
        headers={"X-User-ID": ctx["chief_id"]},
        json={
            "prompt": "Rà soát rủi ro thuế và hạn mức của hóa đơn này",
            "scope_type": "document",
            "scope_id": ctx["doc_ok"],
        },
    )
    assert r_doc.status_code == 200
    d_data = r_doc.get_json()["data"]
    assert d_data["abstained"] is False
    assert d_data["findings"]["spending"]["total_amount"] == 3300000.0
    assert d_data["findings"]["spending"]["invoice_count"] == 1
    assert "1 chứng từ" in d_data["answer"]
    assert "18,000,000" not in d_data["answer"]
    assert "18.000.000" not in d_data["answer"]
    assert len(d_data["citations"]) >= 1
    assert all(c["document_id"] == ctx["doc_ok"] for c in d_data["citations"])

    # Cross-tenant doc_b probed inside ws_a must abstain without workspace fallback
    r_foreign_doc = client.post(
        f"/api/v1/workspaces/{ctx['ws_a']}/copilot/audit-investigate",
        headers={"X-User-ID": ctx["chief_id"]},
        json={
            "prompt": "Rà soát rủi ro hóa đơn",
            "scope_type": "document",
            "scope_id": ctx["doc_b"],
        },
    )
    assert r_foreign_doc.status_code == 200
    f_data = r_foreign_doc.get_json()["data"]
    assert f_data["abstained"] is True
    assert f_data["abstain_reason"] == "DOCUMENT_NOT_FOUND_IN_WORKSPACE"
    assert f_data["evidence_verified"] is False
    assert f_data["citations"] == []

    # Missing scope_id with scope_type="document" must abstain without workspace fallback
    r_missing_doc = client.post(
        f"/api/v1/workspaces/{ctx['ws_a']}/copilot/audit-investigate",
        headers={"X-User-ID": ctx["chief_id"]},
        json={
            "prompt": "Rà soát rủi ro hóa đơn",
            "scope_type": "document",
            "scope_id": "",
        },
    )
    assert r_missing_doc.status_code == 200
    m_data = r_missing_doc.get_json()["data"]
    assert m_data["abstained"] is True
    assert m_data["abstain_reason"] == "DOCUMENT_NOT_FOUND_IN_WORKSPACE"
    assert m_data["citations"] == []


def test_agentic_audit_tool_failure_marks_partial_evidence_and_warns(monkeypatch):
    from src.rag.analytics_tools import AnalyticsTools

    ctx = _seed_audit_workspaces()

    def fail_tool(*args, **kwargs):
        raise RuntimeError('prepared statement "_pg3_0" already exists')

    monkeypatch.setattr(AnalyticsTools, "get_non_cash_required_invoices", fail_tool)
    result = AuditInvestigationAgent.run(
        workspace_id=ctx["ws_a"],
        user_prompt="Rà soát rủi ro thuế, hạn mức & khóa kỳ tháng 11/2026",
    )
    assert result["evidence_verified"] is False
    assert result["abstain_reason"] == "PARTIAL_TOOL_FAILURE"
    assert result["abstained"] is False  # Other scoped evidence remains usable.
    assert result["findings"]["tool_errors"]
    assert result["answer"].startswith("CẢNH BÁO:")
    assert "chưa được xác minh đầy đủ" in result["answer"]
    assert "evidence_verified=false" in result["answer"]


def test_agentic_audit_all_evidence_missing_after_tool_failure_abstains():
    state = {
        "workspace_id": "ws_unused", "scope_type": "workspace",
        "findings": {"doc_inventory_count": 0}, "citations": [],
        "tool_trace": [{"node": "gather_evidence", "tool": "test_tool",
                        "status": "error", "summary": "api_key=NOT_A_REAL_KEY"}],
    }
    result = AuditInvestigationAgent.critic_verify_node(state)
    assert result["evidence_verified"] is False
    assert result["abstained"] is True
    assert result["abstain_reason"] == "PARTIAL_TOOL_FAILURE"
    assert result["citations"] == []
    assert result["findings"]["tool_errors"]
    assert "NOT_A_REAL_KEY" not in json.dumps(result)
    assert "chưa được xác minh đầy đủ" in result["answer"]


def test_agentic_audit_empty_workspace_abstains_and_redacts_pii():
    ctx = _seed_audit_workspaces()
    client = app.test_client()
    headers = {"X-User-ID": ctx["chief_id"]}

    # Empty workspace must abstain honestly
    r_empty = client.post(
        f"/api/v1/workspaces/{ctx['ws_empty']}/copilot/audit-investigate",
        headers=headers,
        json={"period_key": "2026-11"},
    )
    assert r_empty.status_code == 200
    e_data = r_empty.get_json()["data"]
    assert e_data["abstained"] is True
    assert e_data["abstain_reason"] == "INSUFFICIENT_SOURCE_EVIDENCE"
    assert e_data["evidence_verified"] is False
    assert e_data["citations"] == []

    # Inject sensitive email and bearer token into a document inside ws_empty
    doc_sec = f"doc_sec_{uuid.uuid4().hex[:8]}"
    ext_sec = f"ext_sec_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, ?, '/tmp/sec.xml', 100, 'text/xml', ?, 'invoice_xml', 'needs_review')",
            (doc_sec, ctx["ws_empty"], "sec_secret_user@corp.vn.xml", uuid.uuid4().hex),
        )
        cur.execute(
            "INSERT INTO extractions (id, document_id, version, is_current, invoice_type, invoice_number, invoice_date, "
            "vendor_name, vendor_tax_id, net_amount, vat_amount, total_amount) "
            "VALUES (?, ?, 1, 1, 'HOA_DON_XML', '0000999', '2026-11-28', ?, '0319999999', 10000000, 1000000, 11000000)",
            (ext_sec, doc_sec, "CTY Bearer sk_live_secret_token_999"),
        )

    r_red = client.post(
        f"/api/v1/workspaces/{ctx['ws_empty']}/copilot/audit-investigate",
        headers=headers,
        json={"period_key": "2026-11"},
    )
    assert r_red.status_code == 200
    serialized = json.dumps(r_red.get_json()["data"], ensure_ascii=False)
    assert "secret_user@corp.vn" not in serialized
    assert "sk_live_secret_token_999" not in serialized


def test_resolve_period_key_prefers_invoice_date_over_newer_unextracted_upload():
    from src.rag.audit_agent import _resolve_period_key

    ctx = _seed_audit_workspaces()
    doc_unext = f"doc_unext_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status, created_at) "
            "VALUES (?, ?, 'newer_failed.jpg', '/tmp/n.jpg', 100, 'image/jpeg', ?, 'invoice_image', 'failed', '2026-12-31 23:59:59')",
            (doc_unext, ctx["ws_a"], uuid.uuid4().hex),
        )
    resolved = _resolve_period_key(ctx["ws_a"], "Rà soát rủi ro thuế và điều kiện khóa kỳ", None)
    assert resolved == "2026-11"


def test_export_precheck_reports_real_validation_reason_not_hardcoded_math_mst():
    from src.services.export_service import ExportService

    ctx = _seed_audit_workspaces()
    doc_dup = f"doc_dup_{uuid.uuid4().hex[:8]}"
    ext_dup = f"ext_dup_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'dup.xml', '/tmp/d.xml', 100, 'text/xml', ?, 'invoice_xml_hddt', 'approved')",
            (doc_dup, ctx["ws_a"], uuid.uuid4().hex),
        )
        cur.execute(
            "INSERT INTO extractions (id, document_id, version, is_current, invoice_type, invoice_number, invoice_date, "
            "vendor_name, vendor_tax_id, net_amount, vat_amount, total_amount) "
            "VALUES (?, ?, 1, 1, 'HOA_DON_XML', '0000013', '2026-11-13', 'CTY A', '0315556667', 6000000, 600000, 6600000)",
            (ext_dup, doc_dup),
        )
        cur.execute(
            "INSERT INTO validations (id, extraction_id, rule_id, rule_name, category, status, message) "
            "VALUES (?, ?, 'DUPLICATE_CHECK', 'DUPLICATE_CHECK', 'Deterministic', 'FAIL', 'Phát hiện hóa đơn trùng số 0000013')",
            (f"val_{uuid.uuid4().hex[:8]}", ext_dup),
        )
    res = ExportService.validate_and_precheck(ctx["ws_a"], document_ids=[doc_dup])
    val_warns = [w for w in res["warnings"] if w["type"] == "VALIDATION_FAIL"]
    assert len(val_warns) == 1
    assert "trùng số 0000013" in val_warns[0]["message"]
    assert "Toán học hoặc MST FAIL" not in val_warns[0]["message"]


def test_audit_history_is_strictly_tenant_isolated():
    from src.services.audit_service import AuditService

    ctx = _seed_audit_workspaces()
    doc_b = f"doc_audit_b_{uuid.uuid4().hex[:8]}"
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO documents (id, workspace_id, filename, file_path, file_size, mime_type, file_hash, doc_type, status) "
            "VALUES (?, ?, 'b_secret.xml', '/tmp/b.xml', 100, 'text/xml', ?, 'invoice_xml_hddt', 'approved')",
            (doc_b, ctx["ws_empty"], uuid.uuid4().hex),
        )
    AuditService.log_change(ctx["ws_empty"], ctx["chief_id"], "REVIEW_APPROVE", "document", doc_b, {"note": "WS_B_SECRET"})
    client = app.test_client()
    r = client.get(f"/api/v1/workspaces/{ctx['ws_a']}/documents/{doc_b}/audit", headers={"X-User-ID": ctx["chief_id"]})
    assert r.status_code == 200
    assert r.get_json()["data"] == []


def test_agentic_audit_langgraph_adapter_branch(monkeypatch):
    ctx = _seed_audit_workspaces()

    class FakeCompiledGraph:
        def __init__(self, nodes, entry, edges, cond_edges):
            self.nodes = nodes
            self.entry = entry
            self.edges = edges
            self.cond_edges = cond_edges

        def invoke(self, state):
            cur_node = self.entry
            cur_state = dict(state)
            while cur_node and cur_node != "__END__":
                cur_state = self.nodes[cur_node](cur_state)
                if cur_node in self.cond_edges:
                    router_fn, mapping = self.cond_edges[cur_node]
                    cur_node = mapping[router_fn(cur_state)]
                else:
                    cur_node = self.edges.get(cur_node, "__END__")
            return cur_state

    class FakeStateGraph:
        def __init__(self, _state_type):
            self.nodes = {}
            self.entry = None
            self.edges = {}
            self.cond_edges = {}

        def add_node(self, name, fn):
            self.nodes[name] = fn

        def set_entry_point(self, name):
            self.entry = name

        def add_edge(self, src, dst):
            self.edges[src] = dst

        def add_conditional_edges(self, src, fn, mapping):
            self.cond_edges[src] = (fn, mapping)

        def compile(self):
            return FakeCompiledGraph(self.nodes, self.entry, self.edges, self.cond_edges)

    fake_graph_mod = types.ModuleType("langgraph.graph")
    fake_graph_mod.StateGraph = FakeStateGraph
    fake_graph_mod.END = "__END__"
    fake_root_mod = types.ModuleType("langgraph")
    fake_root_mod.graph = fake_graph_mod

    monkeypatch.setitem(sys.modules, "langgraph", fake_root_mod)
    monkeypatch.setitem(sys.modules, "langgraph.graph", fake_graph_mod)

    res = AuditInvestigationAgent.run(
        workspace_id=ctx["ws_a"],
        user_prompt="Rà soát rủi ro thuế và khóa kỳ tháng 11/2026",
        period_key="2026-11",
    )
    assert res["graph_engine"] == "langgraph"
    assert res["abstained"] is False
    assert [s["node"] for s in res["tool_trace"]][-1] == "synthesize_brief"

    res_empty = AuditInvestigationAgent.run(
        workspace_id=ctx["ws_empty"],
        user_prompt="Rà soát rủi ro thuế và khóa kỳ tháng 11/2026",
        period_key="2026-11",
    )
    assert res_empty["graph_engine"] == "langgraph"
    assert res_empty["abstained"] is True
    assert "propose_actions" not in [s["node"] for s in res_empty["tool_trace"]]
