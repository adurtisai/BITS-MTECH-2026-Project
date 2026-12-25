import json
import pytest
from fastapi.testclient import TestClient
from api.main import app
from llm_usage_metrics import workflow,analysis_jobs,analysis_worker
from llm_usage_metrics.cortex_response import error_kind,decode_envelope,AnalysisResponseError
from shared import db as database
from tests.test_saved_snapshots import isolated,incremental_engine

def other_account():
    database.execute("INSERT INTO accounts(id,label,source,identifier,settings) VALUES('other-ai','New LLM','snowflake','other-ai','{\"model\":\"different-model\"}')")

def test_failed_run_resumes_all_saved_groups_on_new_execution_account(incremental_engine,monkeypatch):
    state=incremental_engine;client=TestClient(app)
    def fail_final(connection,sql,params):
        payload=json.loads(params[1].split('\nEvidence: ',1)[1]);state['calls'].append(payload)
        if payload.get('stage')=='incremental_synthesis':raise RuntimeError('provider unavailable')
        return [{'response':{'structured_output':[{'raw_message':{'summary':'Group covered','status':'attention','findings':[],'answer':'Covered'}}]}}]
    monkeypatch.setattr(workflow,'run',fail_final)
    assert client.post('/api/analyze',json=state['request']).status_code==422
    assert database.one('SELECT count(*) n FROM llm_analysis_units')['n']==3
    # Simulate rows saved by the previous release, before portable cache indexes.
    database.execute('UPDATE llm_analysis_units SET reusable_key=NULL')
    other_account();state['calls'].clear()
    def succeed_final(connection,sql,params):
        payload=json.loads(params[1].split('\nEvidence: ',1)[1]);state['calls'].append(payload)
        assert 'records' not in payload,'Previously completed group was reissued'
        return [{'response':{'structured_output':[{'raw_message':{'summary':'Resumed report','status':'attention','findings':[],'answer':'Covered'}}]}}]
    monkeypatch.setattr(workflow,'run',succeed_final)
    result=client.post('/api/analyze',json={**state['request'],'llm_account':'other-ai'})
    assert result.status_code==200,result.text
    value=result.json()
    assert value['incremental']['reused_groups']==3 and value['incremental']['analyzed_groups']==0
    assert value['incremental']['cross_account_reused_groups']==3 and value['incremental']['new_model_calls']==1
    assert value['llm_account']=='other-ai' and value['model']=='different-model'
    assert len(state['calls'])==1 and state['connections']==['live-ai','other-ai']
    assert value['reused_group_origins'][0]['llm_account']=='live-ai'
    assert all(u['total_tokens']==0 for u in value['usage'] if u.get('reused_analysis_unit'))

def test_new_account_loads_completed_report_without_any_inference(incremental_engine):
    state=incremental_engine;client=TestClient(app)
    first=client.post('/api/analyze',json=state['request']).json();other_account()
    calls=len(state['calls']);connections=len(state['connections'])
    saved=client.get('/api/analysis/stored?agent=sre&account=snwflk1&days=1&llm_account=other-ai').json()['response']
    assert saved['summary']==first['summary'] and saved['saved_result_origin_llm_account']=='live-ai'
    state['fail']=True
    response=client.post('/api/analyze',json={**state['request'],'llm_account':'other-ai'})
    assert response.status_code==200,response.text
    value=response.json()
    assert value['incremental']['report_reused'] and value['incremental']['new_model_calls']==0
    assert value['analysis_origin']['llm_account']=='live-ai' and value['llm_account']=='other-ai'
    assert value['analysis_generated_at']==first['analysis_generated_at']
    assert len(state['calls'])==calls and len(state['connections'])==connections

def test_only_changed_group_is_analyzed_after_account_switch(incremental_engine):
    state=incremental_engine;client=TestClient(app);client.post('/api/analyze',json=state['request']);other_account()
    previous=len(state['calls']);state['records'][0]['row_count']=99
    response=client.post('/api/analyze',json={**state['request'],'llm_account':'other-ai'})
    assert response.status_code==200,response.text
    value=response.json();maps=[p for p in state['calls'][previous:] if 'records' in p]
    assert len(maps)==1 and maps[0]['records'][0]['row_count']==99
    assert value['incremental']['reused_groups']==2 and value['incremental']['analyzed_groups']==1
    assert state['connections'][-1]=='other-ai'

def test_account_switch_does_not_cross_data_scope_or_question_boundary(incremental_engine):
    state=incremental_engine;client=TestClient(app);client.post('/api/analyze',json=state['request']);other_account()
    response=client.post('/api/analyze',json={**state['request'],'llm_account':'other-ai','question':'A new task'})
    assert response.status_code==200 and response.json()['incremental']['reused_groups']==0

def test_saved_snowflake_json_validation_error_enters_output_recovery():
    text='json mode output validation error: Model returned invalid JSON that cannot be parsed due to: unexpected end of JSON input'
    assert error_kind(RuntimeError(text))=='output_truncated'
    with pytest.raises(AnalysisResponseError) as exc:decode_envelope({'value':None,'error':text})
    assert exc.value.kind=='output_truncated'

@pytest.mark.parametrize('published_baseline',[False,True])
def test_successful_synthesis_is_reused_when_publication_failed_on_prior_account(incremental_engine,monkeypatch,published_baseline):
    state=incremental_engine;client=TestClient(app);original_store=workflow.store
    if published_baseline:
        assert client.post('/api/analyze',json=state['request']).status_code==200
        state['records'][0]['row_count']=106
    provider=workflow.run;prompts=[]
    def capture(connection,sql,params):
        prompts.append(params[1]);return provider(connection,sql,params)
    monkeypatch.setattr(workflow,'run',capture)
    def fail_store(s):raise ValueError('Publication interrupted')
    fail_store.__name__='store'
    monkeypatch.setattr(workflow,'store',fail_store)
    first=client.post('/api/analyze',json=state['request'])
    assert first.status_code==422 and 'Publication interrupted' in first.text,first.text
    assert database.one('SELECT count(*) n FROM llm_inference_artifacts')['n']==(6 if published_baseline else 4)
    original_prompt=prompts[-1]
    other_account();calls=len(state['calls']);state['fail']=True
    monkeypatch.setattr(workflow,'store',original_store)
    response=client.post('/api/analyze',json={**state['request'],'llm_account':'other-ai'})
    import difflib
    assert response.status_code==200,response.text+'\n'+'\n'.join(difflib.unified_diff(original_prompt.splitlines(),prompts[-1].splitlines()))[-3500:]
    value=response.json()
    assert value['incremental']['new_model_calls']==0 and len(state['calls'])==calls
    assert value['analysis_origin']['llm_account']=='live-ai' and value['llm_account']=='other-ai'

def test_background_progress_prefills_reused_groups_before_first_new_model_request(incremental_engine,monkeypatch):
    state=incremental_engine;client=TestClient(app)
    client.post('/api/analyze',json=state['request']);other_account()
    state['records'][0]['row_count']=101
    monkeypatch.setattr(analysis_jobs,'launch_worker',lambda ident:None)
    request={**state['request'],'llm_account':'other-ai'}
    ident=client.post('/api/analysis/jobs',json=request).json()['id']
    checked=[]
    def run(connection,sql,params):
        progress=database.one('SELECT progress FROM analysis_jobs WHERE id=%s',[ident])['progress']
        checked.append(progress)
        assert progress['reused_groups']==2 and progress['cross_account_reused_groups']==2
        assert progress['groups_done']>=2
        return [{'response':{'structured_output':[{'raw_message':{'summary':'Resumed','status':'attention','findings':[],'answer':'Updated'}}]}}]
    monkeypatch.setattr(workflow,'run',run)
    analysis_worker.run_job(ident)
    assert database.one('SELECT status FROM analysis_jobs WHERE id=%s',[ident])['status']=='completed'
    assert len(checked)==2

def test_old_recovery_plan_and_successful_child_resume_on_new_account(isolated):
    from llm_usage_metrics.analysis_cache import portable_scope,legacy_scope
    from llm_usage_metrics.incremental import fingerprint
    from llm_usage_metrics.inference_recovery import recover_group
    from shared.db import account_info
    from llm_usage_metrics.cortex_response import model_choices
    other_account()
    base={'agent':'sre','account':'snwflk1','area':'overview','question':'','tier':'efficient'}
    records=[{'id':1},{'id':2}];context={'unit_id':'unit','question':'','agent':'sre'}
    evidence_hash=fingerprint([context,records]);shared=fingerprint([portable_scope(base),'unit',evidence_hash])
    calls=[];usage=[];fail=[True]
    def call(connection,payload,purpose,context):
        calls.append((connection,payload))
        if 'records' in payload:
            if len(payload['records'])>1:raise AnalysisResponseError('empty_response')
            if payload['records'][0]['id']==2 and fail[0]:raise AnalysisResponseError('permission_denied')
        usage.append({'id':'fake','model':'test-model','llm_account':connection})
        return {'summary':'Covered','model':'test-model'}
    def run(account):
        state={**base,'llm_account':account};a=account_info(account)
        scope=legacy_scope(state,a,model_choices(a,'efficient'))
        unit={'unit_id':'unit','key':fingerprint([scope,'unit',evidence_hash]),'reusable_key':shared,'evidence_hash':evidence_hash,'context':context}
        return recover_group(state,unit,{'records':records},account,call,usage,scope),unit
    with pytest.raises(AnalysisResponseError):run('live-ai')
    # Convert the saved plan/child into the previous release's representation.
    a=account_info('live-ai');scope=legacy_scope(base,a,model_choices(a,'efficient'))
    old_parent=fingerprint([scope,'unit',evidence_hash])
    database.execute('UPDATE llm_recovery_plans SET key=%s',[fingerprint([old_parent,'recovery-v1','',records])])
    database.execute('UPDATE llm_analysis_units SET reusable_key=NULL')
    fail[0]=False
    value,unit=run('other-ai')
    assert value['summary']=='Covered'
    assert sum(c=='live-ai' and p.get('records')==[{'id':1}] for c,p in calls)==1
    assert not any(c=='other-ai' and p.get('records')==[{'id':1}] for c,p in calls)
    assert sum(len(p.get('records',[]))==2 for c,p in calls)==1
    assert any(u.get('source_llm_account')=='live-ai' and u['total_tokens']==0 for u in usage)
