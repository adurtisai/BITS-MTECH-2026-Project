from datetime import timedelta
from fastapi.testclient import TestClient
import pytest
from api.main import app
from llm_usage_metrics import analysis_jobs as jobs,analysis_worker,workflow
from shared import db as database
from tests.test_saved_snapshots import isolated

@pytest.fixture
def queued(isolated,monkeypatch):
    launches=[]
    monkeypatch.setattr(jobs,'launch_worker',lambda ident:launches.append(ident))
    return TestClient(app),launches,{'agent':'executive','account':'snwflk1','llm_account':'live-ai','days':90,'tier':'balanced','analysis_mode':'llm','refresh':True}

def test_enqueue_returns_immediately_and_duplicate_refresh_joins_same_job(queued,monkeypatch):
    client,launches,request=queued
    monkeypatch.setattr(workflow,'analyze',lambda **kw:pytest.fail('Enqueue and polling must never run inference'))
    first=client.post('/api/analysis/jobs',json=request)
    assert first.status_code==202 and first.json()['status']=='queued'
    ident=first.json()['id']
    assert client.post('/api/analysis/jobs',json=request).json()['id']==ident
    assert launches==[ident]
    assert client.get('/api/analysis/jobs/'+ident).json()['status']=='queued'
    selection={k:v for k,v in request.items() if k!='refresh'}
    selection['account']='__estate__'
    assert client.get('/api/analysis/jobs/latest',params=selection).json()['job']['id']==ident
    assert client.get('/api/analysis/jobs/'+ident+'/result').status_code==422
    assert database.one('SELECT count(*) n FROM llm_calls')['n']==0

def test_worker_persists_result_and_repeat_refresh_starts_a_new_check(queued,monkeypatch):
    client,launches,request=queued
    ident=client.post('/api/analysis/jobs',json=request).json()['id']
    calls=[]
    def analyze(**arguments):
        calls.append(arguments)
        jobs.progress(arguments['job_id'],stage='synthesis',groups_total=3,groups_done=3,reused_groups=2)
        return {'summary':'Saved assessment','generated_at':'2026-12-23T00:00:00Z'}
    monkeypatch.setattr(workflow,'analyze',analyze)
    analysis_worker.run_job(ident);analysis_worker.run_job(ident)
    assert len(calls)==1 and calls[0]['account']=='__estate__' and calls[0]['days']==90
    assert calls[0]['llm_account']=='live-ai' and calls[0]['tier']=='balanced'
    state=client.get('/api/analysis/jobs/'+ident).json()
    assert state['status']=='completed' and state['progress']['groups_done']==3
    assert client.get('/api/analysis/jobs/'+ident+'/result').json()['summary']=='Saved assessment'
    assert client.post('/api/analysis/jobs',json=request).json()['id']!=ident

def test_worker_failure_is_saved_and_does_not_delete_previous_analysis(queued,monkeypatch):
    client,_,request=queued
    database.execute("INSERT INTO llm_memory(agent,account,area,generated_at,response,days,analysis_mode) VALUES('executive','__estate__','overview',now(),'{\"summary\":\"Previous assessment\"}',90,'llm')")
    ident=client.post('/api/analysis/jobs',json=request).json()['id']
    def fail(**arguments):raise ValueError('Selected account is unavailable; saved analysis retained.')
    monkeypatch.setattr(workflow,'analyze',fail)
    analysis_worker.run_job(ident)
    state=client.get('/api/analysis/jobs/'+ident).json()
    assert state['status']=='failed' and 'Selected account' in state['error']
    assert database.one('SELECT response FROM llm_memory')['response']['summary']=='Previous assessment'

def test_dead_worker_is_interrupted_but_polling_never_restarts_it(queued,monkeypatch):
    client,launches,request=queued
    ident=client.post('/api/analysis/jobs',json=request).json()['id']
    database.execute("UPDATE analysis_jobs SET status='running',pid=123,heartbeat=now()-interval '5 minutes' WHERE id=%s",[ident])
    monkeypatch.setattr(jobs,'alive',lambda pid:False)
    assert client.get('/api/analysis/jobs/'+ident).json()['status']=='interrupted'
    assert launches==[ident]
    assert client.post('/api/analysis/jobs',json=request).json()['id']!=ident

def test_live_worker_survives_api_reconnection_and_selections_are_isolated(queued,monkeypatch):
    client,launches,request=queued
    ident=client.post('/api/analysis/jobs',json=request).json()['id']
    database.execute("UPDATE analysis_jobs SET status='running',pid=123,heartbeat=now()-interval '1 hour' WHERE id=%s",[ident])
    monkeypatch.setattr(jobs,'alive',lambda pid:True)
    assert TestClient(app).get('/api/analysis/jobs/'+ident).json()['status']=='running'
    for change in [{'days':1},{'tier':'efficient'},{'question':'Different question'},{'llm_account':'other'}]:
        selection={**request,**change};selection.pop('refresh')
        assert client.get('/api/analysis/jobs/latest',params=selection).json()['job'] is None
    assert len(launches)==1

def test_explicit_refresh_and_live_llm_are_required(queued):
    client,launches,request=queued
    assert client.post('/api/analysis/jobs',json={**request,'refresh':False}).status_code==422
    assert client.post('/api/analysis/jobs',json={**request,'llm_account':'snwflk1'}).status_code==422
    assert launches==[]
