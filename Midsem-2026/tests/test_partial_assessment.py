from contextlib import contextmanager
from threading import Barrier,Lock,get_ident
from fastapi.testclient import TestClient
from api.main import app
from llm_usage_metrics import analysis_jobs,analysis_worker,workflow
from llm_usage_metrics.synthesis import parallel_merges
from tests.test_saved_snapshots import isolated,incremental_engine
from shared import db as database


def test_parallel_merges_use_three_isolated_selected_account_sessions_in_order():
    gate=Barrier(3);lock=Lock();sessions={};counts=[]
    @contextmanager
    def connect(account):
        assert account=='selected-ai'
        session=object()
        with lock:sessions[id(session)]=get_ident()
        yield session
    def merge(session,index):
        assert sessions[id(session)]==get_ident()
        if index<3:gate.wait(timeout=5)
        return index*10
    values=parallel_merges(list(range(9)),merge,connect,'selected-ai',lambda n:counts.append(n))
    assert values==[i*10 for i in range(9)]
    assert len(sessions)==3 and counts==list(range(1,10))


def test_saved_group_assessments_visible_after_synthesis_failure_without_new_calls(incremental_engine,monkeypatch):
    import json
    state=incremental_engine;provider=workflow.run
    def run(connection,sql,params):
        payload=json.loads(params[1].split('\nEvidence: ',1)[1])
        if payload.get('stage')=='incremental_synthesis':raise RuntimeError('not authorized')
        return provider(connection,sql,params)
    monkeypatch.setattr(workflow,'run',run)
    monkeypatch.setattr(analysis_jobs,'launch_worker',lambda ident:None)
    client=TestClient(app)
    ident=client.post('/api/analysis/jobs',json=state['request']).json()['id']
    analysis_worker.run_job(ident)
    status=client.get('/api/analysis/jobs/'+ident).json()
    assert status['status']=='failed' and status['partial_updated_at']
    calls=len(state['calls'])
    value=client.get('/api/analysis/jobs/'+ident+'/partial').json()['response']
    assert value['partial_report'] and value['status']=='unknown'
    assert value['incremental']['analyzed_groups']==3
    assert '3 saved AI evidence-group assessments' in value['summary']
    assert client.get('/api/analysis/jobs/'+ident+'/result').status_code==422
    assert len(state['calls'])==calls
    assert database.one('SELECT count(*) n FROM llm_memory')['n']==0
    assert client.get('/api/analysis/jobs/not-a-job/partial').status_code==404
    # A later changed group can fail before mapping finishes. Already matched
    # groups must still be visible rather than waiting behind that request.
    state['records'][0]['row_count']=104
    def denied(*args):raise RuntimeError('not authorized')
    monkeypatch.setattr(workflow,'run',denied)
    resumed=client.post('/api/analysis/jobs',json=state['request']).json()['id']
    analysis_worker.run_job(resumed)
    assert client.get('/api/analysis/jobs/'+resumed).json()['status']=='failed'
    preview=client.get('/api/analysis/jobs/'+resumed+'/partial').json()['response']
    assert preview['partial_report'] and preview['incremental']['reused_groups']==2
    assert '2 saved AI evidence-group assessments' in preview['summary']
