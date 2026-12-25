"""Separate evidence/billing accounts, with local journals and mocked AI_COMPLETE."""
from contextlib import contextmanager
from uuid import uuid4
import json
import pytest
from fastapi.testclient import TestClient
from api.main import app
from llm_usage_metrics import workflow as w
from shared.db import execute,one,Jsonb


@pytest.fixture
def routing(monkeypatch):
    accounts=['llm-test-'+uuid4().hex for _ in range(2)]
    for ident in accounts:
        execute("INSERT INTO accounts(id,label,source,identifier,price,settings) VALUES(%s,'LLM test','snowflake',%s,9,%s)",
            [ident,ident,Jsonb({'model':'test-model','llm_rates':{'test-model':{'input':2,'output':4}}})])
    trace={'connections':[],'queries':[],'evidence_accounts':[],'window_days':[],'fail':False}
    @contextmanager
    def connect(account):
        trace['connections'].append(account)
        yield account
    def run(account,sql,params=None):
        trace['queries'].append((account,sql,params))
        if trace['fail']:raise RuntimeError('provider unavailable')
        response={'summary':'Selected data account evidence','findings':[],'recommendations':[],'answer':'OK'}
        return [{'response':json.dumps({'choices':[{'messages':json.dumps(response)}],'usage':{'prompt_tokens':100,'completion_tokens':10}})}]
    def collect(s):
        trace['evidence_accounts'].append(s['account']);trace['window_days'].append(s['days'])
        return {'evidence':{'account':s['account'],'sample':'selected-data-only','test_case':accounts[0]}}
    monkeypatch.setattr(w,'connect',connect);monkeypatch.setattr(w,'run',run)
    monkeypatch.setattr(w,'collect',collect);monkeypatch.setattr(w,'predict',lambda s:{'result':s['result']})
    try:yield accounts,trace
    finally:
        for ident in accounts:
            execute('DELETE FROM llm_inference_artifacts WHERE llm_account=%s',[ident])
            execute('DELETE FROM llm_analysis_units WHERE llm_account=%s',[ident])
            execute("DELETE FROM llm_analysis_manifests WHERE result->>'llm_account'=%s",[ident])
            execute('DELETE FROM llm_batch_checkpoints WHERE llm_account=%s',[ident])
            execute('DELETE FROM tool_calls WHERE agent_run_id IN (SELECT workflow_id FROM llm_calls WHERE llm_account=%s)',[ident])
            execute('DELETE FROM agent_runs WHERE workflow_id IN (SELECT workflow_id FROM llm_calls WHERE llm_account=%s)',[ident])
            execute('DELETE FROM workflow_runs WHERE id IN (SELECT workflow_id FROM llm_calls WHERE llm_account=%s)',[ident])
            execute("DELETE FROM llm_memory WHERE response->>'llm_account'=%s",[ident])
            execute('DELETE FROM llm_calls WHERE llm_account=%s',[ident])
            execute('DELETE FROM accounts WHERE id=%s',[ident])


@pytest.mark.parametrize('agent',['cost','governance','sre','knowledge_graph','executive'])
def test_every_agent_uses_selected_llm_account_only(routing,agent):
    accounts,trace=routing
    r=TestClient(app).post('/api/analyze',json={'refresh':True,'agent':agent,'account':'snwflk1','llm_account':accounts[1],'days':1,'question':'Analyze selected data'})
    assert r.status_code==200,r.text
    d=r.json()
    expected='__estate__' if agent=='executive' else 'snwflk1'
    assert trace['evidence_accounts']==[expected]
    assert trace['window_days']==[1] and d['window_days']==1
    assert trace['connections']==[accounts[1]]
    assert trace['queries'][0][0]==accounts[1]
    assert 'selected-data-only' in trace['queries'][0][2][1]
    assert d['account']==expected and d['llm_account']==accounts[1]
    call=one('SELECT * FROM llm_calls WHERE id=%s',[d['usage'][0]['id']])
    assert call['account']==expected and call['llm_account']==accounts[1]
    assert call['model']=='test-model'
    assert call['credits']==pytest.approx(.00024)
    assert call['cost_usd']==pytest.approx(.00024*9)


def test_saved_results_are_scoped_by_both_accounts(routing):
    accounts,trace=routing;client=TestClient(app)
    for account in accounts:
        assert client.post('/api/analyze',json={'refresh':True,'agent':'sre','account':'snwflk1','llm_account':account}).status_code==200
    for account in accounts:
        saved=client.get('/api/analysis/stored',params={'refresh':True,'agent':'sre','account':'snwflk1','llm_account':account}).json()
        assert saved['response']['llm_account']==account


def test_provider_failure_never_falls_back_to_another_account(routing):
    accounts,trace=routing;trace['fail']=True
    r=TestClient(app).post('/api/analyze',json={'refresh':True,'agent':'sre','account':'snwflk1','llm_account':accounts[0]})
    assert r.status_code==422,r.text
    assert trace['connections']==[accounts[0]]
    assert {q[0] for q in trace['queries']}=={accounts[0]}
    assert 'previous saved analysis' in r.json()['detail'].lower()


def test_access_test_runs_and_logs_only_in_selected_account(routing):
    accounts,trace=routing
    r=TestClient(app).post('/api/accounts/'+accounts[1]+'/llm-test',json={})
    assert r.status_code==200,r.text
    assert r.json()['llm_account']==accounts[1]
    assert trace['connections']==[accounts[1]]
    assert one("SELECT count(*) n FROM llm_calls WHERE llm_account=%s AND purpose='access_test'",[accounts[1]])['n']==1


def test_unknown_llm_account_fails_before_collecting_evidence(routing):
    accounts,trace=routing
    r=TestClient(app).post('/api/analyze',json={'refresh':True,'agent':'sre','account':'snwflk1','llm_account':'missing-llm-account'})
    assert r.status_code==422
    assert trace['connections']==[] and trace['evidence_accounts']==[]
