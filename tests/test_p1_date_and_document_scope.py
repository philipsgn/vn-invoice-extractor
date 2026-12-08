"""Regression proofs for the two P1 blockers found by live acceptance."""
import json
import uuid

import pytest

from app import app
from src.database import get_db_cursor
from src.pipeline.orchestrator import PipelineOrchestrator
from src.rag.analytics_tools import AnalyticsTools
from src.rag.copilot_engine import CopilotEngine
from src.rag.router import IntentRouter
from src.services.period_close_service import PeriodCloseService
from src.services.review_service import ReviewService


@pytest.fixture
def scope_data():
    suffix = uuid.uuid4().hex[:10]
    ws, other, uid = f"ws_scope_{suffix}", f"ws_other_{suffix}", f"usr_scope_{suffix}"
    docs = []
    with get_db_cursor(commit=True) as cur:
        cur.execute("INSERT INTO users (id,email,password_hash,full_name,role) VALUES (?,?,'test','Scope chief','chief')", (uid, uid + '@test.vn'))
        for wid in (ws, other):
            cur.execute("INSERT INTO workspaces (id,name,slug,owner_id) VALUES (?,?,?,?)", (wid, wid, wid, uid))
        cur.execute("INSERT INTO memberships (id,workspace_id,user_id,role) VALUES (?,?,?,'chief')", (f"mem_{suffix}", ws, uid))
        for i in range(11):
            did, eid = f"doc_{suffix}_{i}", f"ext_{suffix}_{i}"
            wid = other if i == 9 else ws
            date = '2026-10-31' if i == 8 else ('2026-11-10' if i < 3 or i >= 9 else '15/11/2026')
            status = 'approved' if i < 3 else 'needs_review'
            cur.execute("INSERT INTO documents (id,workspace_id,filename,file_path,file_hash,file_size,mime_type,doc_type,status) VALUES (?,?,?,?,?,100,'application/xml','gtgt',?)", (did, wid, f'{i}.xml', '/tmp/fixture.xml', uuid.uuid4().hex, status))
            cur.execute("INSERT INTO extractions (id,document_id,version,is_current,invoice_number,invoice_date,vendor_name,vendor_tax_id,net_amount,vat_amount,total_amount,raw_json) VALUES (?,?,1,1,?,?,'Scope seller','0312345678',3000000,300000,3300000,?)", (eid, did, str(i), date, json.dumps({'invoice': {'date': date}, 'entities_bbox': {'invoice_date': [1,2,3,4]}})))
            docs.append(did)
        cur.execute("UPDATE documents SET deleted_at=CURRENT_TIMESTAMP WHERE id=?", (docs[10],))
    return {'ws': ws, 'other': other, 'uid': uid, 'docs': docs}


def test_mixed_legacy_dates_count_all_eight_and_block_close(scope_data):
    c = scope_data
    client = app.test_client()
    headers = {'X-User-Id': c['uid']}
    base = f"/api/v1/workspaces/{c['ws']}/periods/2026-11"
    result = client.get(base + '/checklist', headers=headers).get_json()['data']
    assert result['total_documents'] == 8
    assert result['can_close'] is False
    assert {x['document_id'] for x in result['items'] if x['item_type'] == 'UNAPPROVED_DOCUMENT'} == set(c['docs'][3:8])
    response = client.post(base + '/close', headers=headers, json={'idempotency_key': 'mixed-format-close'})
    assert response.status_code == 400
    assert response.get_json()['error']['code'] == 'PERIOD_BLOCKED'
    with get_db_cursor(commit=False) as cur:
        cur.execute('SELECT COUNT(*) AS n FROM period_close_snapshots WHERE workspace_id=?', (c['ws'],))
        assert cur.fetchone()['n'] == 0
    assert PeriodCloseService.build_checklist(c['ws'], '2026-11')['period_status'] == 'open'


def test_persistence_and_review_normalize_dates_preserving_source(scope_data, monkeypatch):
    from src.rag.kb_service import KBService
    monkeypatch.setattr(KBService, 'index_document', lambda *a, **k: None)
    c = scope_data
    did = c['docs'][3]
    payload = {'invoice_date': '15/11/2026', 'invoice_number': 'SCOPE', 'vendor_tax_id': '0312345678',
               'net_amount': 3000000, 'vat_amount': 300000, 'total_amount': 3300000,
               'raw_json': json.dumps({'invoice': {'date': '15/11/2026'}})}
    PipelineOrchestrator._save_extractions_to_db(did, payload, [], [])
    with get_db_cursor(commit=False) as cur:
        cur.execute('SELECT version,invoice_date,raw_json FROM extractions WHERE document_id=? AND is_current=1', (did,))
        row = dict(cur.fetchone())
    assert row['invoice_date'] == '2026-11-15'
    assert json.loads(row['raw_json'])['invoice']['date'] == '15/11/2026'
    result = ReviewService.update_field_optimistic(c['ws'], did, row['version'], 'invoice_date', '16/11/2026', c['uid'])
    assert result['value'] == '2026-11-16'
    with get_db_cursor(commit=False) as cur:
        cur.execute('SELECT invoice_date,raw_json FROM extractions WHERE document_id=? AND is_current=1', (did,))
        updated = cur.fetchone()
        assert updated['invoice_date'] == '2026-11-16'
        assert json.loads(updated['raw_json'])['invoice']['date'] == '15/11/2026'
        cur.execute("SELECT change_diff_json FROM audit_log WHERE entity_id=? AND action='UPDATE_FIELD'", (did,))
        assert '16/11/2026' in cur.fetchone()['change_diff_json']


@pytest.mark.parametrize('endpoint', ['copilot/query', 'rag/chat', 'copilot/chat'])
def test_sql_document_scope_filters_amount_and_every_citation(scope_data, endpoint, monkeypatch):
    c = scope_data
    monkeypatch.setattr(IntentRouter, 'route_query', lambda _: {'primary_intent': 'ANALYTICS_SQL', 'sub_type': 'TOTAL_EXPENSE', 'params': {}})
    response = app.test_client().post(f"/api/v1/workspaces/{c['ws']}/{endpoint}", headers={'X-User-Id': c['uid']}, json={
        'prompt': 'Tổng tiền thanh toán và thuế GTGT của hóa đơn này là bao nhiêu?', 'scope_type': 'document', 'scope_id': c['docs'][0]})
    assert response.status_code == 200
    if endpoint == 'copilot/query':
        result = response.get_json()['data']
        answer = result['answer']
    else:
        events = [json.loads(line[6:]) for line in response.get_data(as_text=True).splitlines() if line.startswith('data: ')]
        result = next(x for x in events if x.get('done'))
        answer = result['full_text']
    assert result['abstained'] is False
    assert '3,300,000' in answer and '300,000' in answer
    assert {x['document_id'] for x in result['citations']} == {c['docs'][0]}
    assert {x['workspace_id'] for x in result['citations']} == {c['ws']}


@pytest.mark.parametrize('scope_index', [9, 10, None])
def test_sql_missing_deleted_or_cross_tenant_document_never_falls_back(scope_data, scope_index):
    c = scope_data
    result = CopilotEngine().query(c['ws'], 'Tổng chi phí', scope_type='document', scope_id=c['docs'][scope_index] if scope_index is not None else None)
    assert result['abstained'] is True
    assert result['citations'] == []


@pytest.mark.parametrize('intent', ['TOP_VENDORS', 'NON_CASH_REQUIRED_INVOICES', 'LARGE_INVOICES_BY_AMOUNT', 'UNMATCHED_INVOICES', 'FUTURE_INTENT'])
def test_other_sql_document_intents_abstain_instead_of_workspace_fallback(scope_data, intent, monkeypatch):
    c = scope_data
    monkeypatch.setattr(IntentRouter, 'route_query', lambda _: {'primary_intent': 'ANALYTICS_SQL', 'sub_type': intent, 'params': {'threshold': 0, 'inclusive': True}})
    result = CopilotEngine().query(c['ws'], 'Scoped query', scope_type='document', scope_id=c['docs'][0])
    assert result['abstained'] is True
    assert result['citations'] == []
    assert result['abstain_reason'] == 'UNSUPPORTED_DOCUMENT_ANALYTICS'


def test_total_expense_citations_use_same_month_filter_as_aggregate(scope_data):
    c = scope_data
    result = AnalyticsTools.get_total_expense(c['ws'], month=10, year=2026)
    assert result['total_amount'] == 3300000
    assert {x['document_id'] for x in result['citations']} == {c['docs'][8]}


@pytest.mark.parametrize('endpoint', ['copilot/query', 'rag/chat', 'copilot/chat'])
def test_sql_api_foreign_document_and_foreign_workspace_are_isolated(scope_data, endpoint):
    c = scope_data
    client = app.test_client()
    payload = {'prompt': 'Tổng chi phí', 'scope_type': 'document', 'scope_id': c['docs'][9]}
    response = client.post(f"/api/v1/workspaces/{c['ws']}/{endpoint}", headers={'X-User-Id': c['uid']}, json=payload)
    assert response.status_code == 200
    if endpoint == 'copilot/query':
        result = response.get_json()['data']
    else:
        result = next(json.loads(line[6:]) for line in response.get_data(as_text=True).splitlines() if line.startswith('data: ') and json.loads(line[6:]).get('done'))
    assert result['abstained'] is True and result['citations'] == []
    assert result['abstain_reason'] == 'DOCUMENT_NOT_FOUND_IN_WORKSPACE'
    denied = client.post(f"/api/v1/workspaces/{c['other']}/{endpoint}", headers={'X-User-Id': c['uid']}, json=payload)
    assert denied.status_code == 403


def test_invalid_date_is_not_fabricated_or_dropped():
    from src.utils.invoice_dates import normalize_extraction_date
    for value in ('31/11/2026', '', None, 'unknown'):
        assert normalize_extraction_date({'invoice_date': value, 'raw_json': '{}'})['invoice_date'] == value
