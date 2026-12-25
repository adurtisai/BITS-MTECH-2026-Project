from fastapi.testclient import TestClient
import pytest
from snowflake.connector.errors import DatabaseError
from connections import accounts
from llm_usage_metrics import workflow
from llm_usage_metrics.cortex_response import AnalysisResponseError,error_kind,guidance
from api.main import app
from shared import db as database
from tests.test_saved_snapshots import isolated

@pytest.mark.parametrize('exc',[
    DatabaseError(msg='Login error',errno=390915,sqlstate='08001'),
    RuntimeError('This account has been marked for decommission'),
    RuntimeError('390915: Failed to login')])
def test_decommission_takes_precedence_over_generic_authentication_error(exc):
    assert error_kind(exc)=='account_decommissioned'
    assert 'organization administrator' in guidance(error_kind(exc))

def test_connector_reports_safe_root_cause_without_trying_another_account(monkeypatch):
    attempted=[]
    def fail(account_id,purpose='read'):
        attempted.append((account_id,purpose))
        raise DatabaseError(msg='Marked for decommission; secret-sentinel',errno=390915,sqlstate='08001')
    monkeypatch.setattr(accounts,'connect',fail)
    monkeypatch.setattr(accounts,'one',lambda *args:{'label':'Chosen LLM','identifier':'ORG-ACCOUNT'})
    with pytest.raises(AnalysisResponseError) as caught:accounts.connect_llm('selected')
    message=str(caught.value)
    assert caught.value.kind=='account_decommissioned' and caught.value.errno==390915
    assert 'Chosen LLM (ORG-ACCOUNT)' in message and 'No AI_COMPLETE request was sent' in message
    assert 'secret-sentinel' not in message and attempted==[('selected','llm')]

@pytest.mark.parametrize('agent',['cost','governance','sre','knowledge_graph','executive'])
def test_ninety_day_refresh_returns_actionable_login_error_and_preserves_saved_analysis(isolated,monkeypatch,agent):
    def collect(s):return {'evidence':{'agent':s['agent'],'window_days':90,'records':[{'account':'snwflk1','table':'queries','row_count':1}]}}
    attempted=[]
    def fail(account_id,purpose='read'):
        attempted.append(account_id)
        raise DatabaseError(msg='Failed to login: This account has been marked for decommission. secret-sentinel',errno=390915,sqlstate='08001')
    monkeypatch.setattr(workflow,'collect',collect)
    monkeypatch.setattr(workflow,'connect',accounts.connect_llm)
    monkeypatch.setattr(accounts,'connect',fail)
    scope='__estate__' if agent=='executive' else 'snwflk1'
    response={'summary':'Previous saved assessment','llm_account':'live-ai','generated_at':'2026-12-20T00:00:00Z'}
    database.execute("INSERT INTO llm_memory(agent,account,area,generated_at,response,days,analysis_mode,tier) VALUES(%s,%s,'overview',now(),%s,90,'llm','balanced')",[agent,scope,database.Jsonb(response)])
    client=TestClient(app)
    result=client.post('/api/analyze',json={'agent':agent,'account':'snwflk1','llm_account':'live-ai','days':90,'tier':'balanced','analysis_mode':'llm','refresh':True})
    assert result.status_code==422,result.text
    detail=result.json()['detail']
    assert '390915' in detail and 'decommission' in detail and 'organization administrator' in detail
    assert 'secret-sentinel' not in detail and 'operation failed' not in detail
    assert attempted==['live-ai']
    saved=client.get('/api/analysis/stored',params={'agent':agent,'account':scope,'llm_account':'live-ai','days':90,'tier':'balanced'}).json()['response']
    assert saved['summary']=='Previous saved assessment'
    assert database.one('SELECT count(*) n FROM llm_calls')['n']==0
    assert database.one('SELECT count(*) n FROM llm_memory')['n']==1

def test_access_test_keeps_decommission_category(isolated,monkeypatch):
    def fail(account_id,purpose='read'):
        raise DatabaseError(msg='Marked for decommission; secret-sentinel',errno=390915,sqlstate='08001')
    monkeypatch.setattr(accounts,'connect',fail)
    monkeypatch.setattr(workflow,'connect',accounts.connect_llm)
    response=TestClient(app).post('/api/accounts/live-ai/llm-test')
    assert response.status_code==422 and 'account_decommissioned' in response.json()['detail']
    assert '390915' in response.json()['detail'] and 'secret-sentinel' not in response.json()['detail']
    assert database.one('SELECT error_kind FROM llm_calls')['error_kind']=='account_decommissioned'
