from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import json,re
import pytest
from psycopg import sql
from fastapi.testclient import TestClient
from api.main import app
from shared import db as database
from shared import analysis_archive as archive
from shared.saved_results import saved_result
from llm_usage_metrics import workflow as workflow

@pytest.fixture
def isolated(monkeypatch):
    schema='saved_test_'+uuid4().hex;real_connect=database.connect
    with real_connect(autocommit=True) as c:c.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    def connect(dbname=None,autocommit=False):
        c=real_connect(dbname,autocommit)
        if dbname is None:c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        return c
    monkeypatch.setattr(database,'connect',connect);monkeypatch.setattr(archive,'connect',connect)
    with database.db() as c:
        c.execute((database.ROOT/'database/schema.sql').read_text())
        c.execute((database.ROOT/'sre_agent/schema.sql').read_text())
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    database.execute("INSERT INTO dataset_manifest(id,anchor,details) VALUES('reference',%s,'{\"generation_id\":\"initial\"}')",[end.date()])
    for ident,source in [('snwflk1','reference'),('live-ai','snowflake')]:
        database.execute("INSERT INTO accounts(id,label,source,identifier,last_sync,credentials,settings) VALUES(%s,%s,%s,%s,%s,'secret-sentinel','{\"model\":\"test-model\"}')",[ident,ident,source,ident,end])
    database.execute("INSERT INTO queries(account,query_id,start_time,execution_status,elapsed_ms) VALUES('snwflk1','recent',%s,'SUCCESS',10),('snwflk1','older',%s,'FAIL',20)",[end-timedelta(hours=12),end-timedelta(days=3)])
    try:yield end
    finally:
        names=[r['database_name'] for r in database.rows('SELECT database_name FROM analysis_archive_databases')]
        with real_connect('postgres',autocommit=True) as c:
            for name in names:
                assert re.fullmatch(r'astro_archive_\d{8}_\d{6}_[0-9a-f]{8}',name)
                c.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
        with real_connect(autocommit=True) as c:
            c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

def test_get_never_runs_loader_and_explicit_refresh_is_sticky(isolated):
    calls=[]
    def load():calls.append(1);return {'value':len(calls)}
    assert saved_result('cost:test',load)['empty']
    assert calls==[]
    first=saved_result('cost:test',load,True,'snwflk1',1)
    assert first['value']==1
    database.execute("UPDATE dataset_manifest SET details='{\"generation_id\":\"new-data\"}'")
    for _ in range(3):assert saved_result('cost:test',load)['value']==1
    assert len(calls)==1
    assert saved_result('cost:test',load,True,'snwflk1',1)['value']==2
    assert first['snapshot']['accounts'][0]['last_sync']

def test_deterministic_windows_are_separate_and_read_only_until_refresh(isolated,monkeypatch):
    from api import main
    calls=[]
    monkeypatch.setattr(main.cost,'summary',lambda account,days,**kw:calls.append(days) or {'kpis':{'credits':days}})
    client=TestClient(app)
    assert client.get('/api/cost/summary?days=1').json()['empty']
    assert calls==[]
    assert client.get('/api/cost/summary?days=1&refresh=true').json()['kpis']['credits']==1
    assert client.get('/api/cost/summary?days=1').json()['kpis']['credits']==1
    assert client.get('/api/cost/summary?days=7').json()['empty']
    assert calls==[1]

def test_new_archive_databases_preserve_both_analysis_modes(isolated):
    database.execute("INSERT INTO llm_synthesis_frontiers(key,scope_key,completed_levels,items) VALUES('frontier','scope',2,'[]')")
    database.execute("INSERT INTO llm_analysis_units(key,scope_key,unit_id,evidence_hash,llm_account,model,evidence,result,usage) VALUES('unit-key','scope','unit','hash','live-ai','test-model','[]','{\"summary\":\"saved group\"}','{}')")
    database.execute("INSERT INTO llm_analysis_manifests(key,scope_key,units,context,result) VALUES('report-key','scope','[]','{}','{\"summary\":\"saved report\"}')")
    database.execute("INSERT INTO result_cache VALUES('cost:snapshot',now(),'{\"credits\":123}')")
    database.execute("INSERT INTO llm_memory(agent,account,area,generated_at,response,days,analysis_mode) VALUES('sre','snwflk1','overview',now(),'{\"summary\":\"previous AI result\"}',1,'llm')")
    a=archive.archive_before_collection(['snwflk1'])
    b=archive.archive_before_collection(['snwflk1'])
    assert a['database']!=b['database']
    assert a['counts']['deterministic']==1 and a['counts']['llm']==1
    assert a['counts']['incremental_units']==1 and a['counts']['incremental_reports']==1
    assert a['counts']['synthesis_levels']==1
    database.execute("UPDATE result_cache SET value='{\"credits\":999}'")
    with database.connect(a['database']) as c:
        assert c.execute('SELECT record FROM synthesis_levels').fetchone()['record']['completed_levels']==2
        assert c.execute('SELECT record FROM incremental_units').fetchone()['record']['result']['summary']=='saved group'
        assert c.execute('SELECT record FROM incremental_reports').fetchone()['record']['result']['summary']=='saved report'
        assert c.execute('SELECT value FROM deterministic_results').fetchone()['value']['credits']==123
        assert c.execute('SELECT record FROM llm_results').fetchone()['record']['response']['summary']=='previous AI result'
        metadata=c.execute('SELECT source_metadata FROM archive_metadata').fetchone()['source_metadata']
        assert 'secret-sentinel' not in json.dumps(metadata)
    client=TestClient(app)
    assert len(client.get('/api/archives').json()['archives'])==2
    assert client.get('/api/archives/'+a['id']+'/results?mode=llm').json()['results']

def test_window_evidence_counts_every_selected_row_without_top_n(isolated):
    from llm_usage_metrics.window_evidence import collect_window
    one_day=collect_window('sre','snwflk1',1)
    seven=collect_window('sre','snwflk1',7)
    query_count=lambda ev:next(r['rows'] for r in ev['coverage'] if r['table']=='queries')
    assert query_count(one_day)==1 and query_count(seven)==2
    assert one_day['window_days']==1
    estate=collect_window('executive','__estate__',1)
    assert {w['account'] for w in estate['windows']}=={'snwflk1','live-ai'}

def test_uncollected_accounts_do_not_invent_a_changing_snapshot_cutoff(isolated):
    from llm_usage_metrics.window_evidence import collect_window
    database.execute("INSERT INTO accounts(id,label,source,identifier) VALUES('uncollected','uncollected','snowflake','uncollected')")
    first=collect_window('executive','__estate__',1)
    second=collect_window('executive','__estate__',1)
    window=next(w for w in first['windows'] if w['account']=='uncollected')
    assert window['start'] is None and window['end'] is None
    assert first==second
    assert all(c['rows']==0 for c in first['coverage'] if c['account']=='uncollected')


def test_llm_refresh_covers_large_evidence_and_retains_prior_result_on_error(isolated,monkeypatch):
    prompts=[];connections=[];fail=[False]
    @contextmanager
    def connect(account):connections.append(account);yield object()
    def run(c,query,params):
        prompts.append(params[1])
        if fail[0]:raise ValueError('provider unavailable')
        return [{'response':json.dumps({'choices':[{'messages':json.dumps({'summary':'Complete result','findings':[],'answer':'Window covered'})}],'usage':{'prompt_tokens':10,'completion_tokens':10}})}]
    records=[{'row':i,'text':'x'*1000} for i in range(100)]+[{'sentinel':'LAST_RECORD_BEYOND_58000'}]
    monkeypatch.setattr(workflow,'connect',connect);monkeypatch.setattr(workflow,'run',run)
    def collect(s):return {'evidence':{'records':records,'coverage':[{'table':'test','rows':101}]}}
    monkeypatch.setattr(workflow,'collect',collect)
    request={'agent':'sre','account':'snwflk1','llm_account':'live-ai','days':1,'refresh':True}
    client=TestClient(app)
    r=client.post('/api/analyze',json=request)
    assert r.status_code==200,r.text
    assert any('LAST_RECORD_BEYOND_58000' in p for p in prompts)
    assert len(prompts)>3 and connections==['live-ai']
    assert r.json()['analysis_method']=='Snowflake Cortex' and r.json()['window_days']==1
    count=len(prompts)
    assert client.post('/api/analyze',json={**request,'refresh':False}).json()['summary']=='Complete result'
    assert len(prompts)==count
    identical=client.post('/api/analyze',json=request)
    assert identical.status_code==200 and identical.json()['incremental']['report_reused']
    assert len(prompts)==count
    assert client.get('/api/analysis/stored',params={'agent':'sre','account':'snwflk1','llm_account':'live-ai','days':7}).json()['response'] is None
    fail[0]=True
    records.append({'sentinel':'NEW_DATA_AFTER_PREVIOUS_ANALYSIS'})
    assert client.post('/api/analyze',json=request).status_code==422
    assert client.post('/api/analyze',json={**request,'refresh':False}).json()['summary']=='Complete result'

def test_llm_mode_rejects_reference_account_and_implicit_runs(isolated,monkeypatch):
    calls=[];monkeypatch.setattr(workflow,'connect',lambda account:calls.append(account))
    client=TestClient(app)
    assert client.post('/api/analyze',json={'agent':'sre','account':'snwflk1','llm_account':'snwflk1','days':1}).json()['empty']
    assert client.post('/api/analyze',json={'agent':'sre','account':'snwflk1','llm_account':'snwflk1','days':1,'refresh':True}).status_code==422
    assert calls==[]

def test_executive_deterministic_and_llm_scopes_are_estate_wide(isolated,monkeypatch):
    from api import main
    calls=[]
    monkeypatch.setattr(main.executive,'overview',lambda days:calls.append(days) or {'accounts':[{'id':'snwflk1'},{'id':'live-ai'}]})
    client=TestClient(app)
    assert client.get('/api/executive/overview?days=1').json()['empty']
    r=client.get('/api/executive/overview?days=1&refresh=true').json()
    assert len(r['snapshot']['accounts'])==2 and r['selection']['account']=='__estate__'
    assert client.get('/api/executive/overview?days=1').json()['cache']['stored']
    assert calls==[1]

def test_collection_cannot_replace_data_if_archival_fails(isolated,monkeypatch):
    from connections import sync
    connections=[]
    def fail(*args,**kwargs):raise ValueError('archive database unavailable')
    monkeypatch.setattr(archive,'archive_before_collection',fail)
    monkeypatch.setattr(sync,'connect',lambda account:connections.append(account))
    with pytest.raises(ValueError,match='archive database'):sync.sync('live-ai')
    assert connections==[]
    assert database.one("SELECT status FROM accounts WHERE id='live-ai'")['status']=='ready'

def test_collection_preserves_saved_results_and_returns_archive_database(isolated,monkeypatch):
    from connections import sync,operations
    from knowledge_graph import build
    @contextmanager
    def snowflake(account):yield object()
    monkeypatch.setattr(archive,'archive_before_collection',lambda *args,**kw:{'database':'archive-sentinel','status':'complete'})
    monkeypatch.setattr(sync,'connect',snowflake);monkeypatch.setattr(sync,'DATASETS',{})
    monkeypatch.setattr(sync,'sync_extra',lambda *args:{})
    monkeypatch.setattr(operations,'collect',lambda *args:({},[]))
    monkeypatch.setattr(build,'build',lambda account:{})
    database.execute("INSERT INTO result_cache VALUES('cost:saved',now(),'{\"value\":\"previous analysis\"}')")
    result=sync.sync('live-ai')
    assert result['archive']['database']=='archive-sentinel'
    assert database.one("SELECT value FROM result_cache WHERE key='cost:saved'")['value']['value']=='previous analysis'

def test_snapshot_change_during_refresh_never_overwrites_saved_result(isolated):
    saved_result('cost:race',lambda:{'value':'original'},True,'snwflk1',1)
    def changed():
        database.execute("UPDATE dataset_manifest SET details='{\"generation_id\":\"changed\"}'")
        return {'value':'mixed data'}
    with pytest.raises(ValueError,match='changed during analysis'):saved_result('cost:race',changed,True,'snwflk1',1)
    assert saved_result('cost:race',lambda:None)['value']=='original'

def test_failed_refresh_resumes_successful_model_batches_without_reissuing_them(isolated,monkeypatch):
    from llm_usage_metrics import complete_analysis
    counts={};failed=[True]
    @contextmanager
    def connect(account):yield object()
    def collect(s):return {'evidence':{'records':[{'row':i,'text':'x'*1000} for i in range(70)]}}
    def run(connection,query,params):
        payload=json.loads(params[1].split('\nEvidence: ',1)[1])
        part=payload.get('part','reduce');counts[part]=counts.get(part,0)+1
        if part==2 and failed[0]:raise RuntimeError('request timed out')
        return [{'response':{'structured_output':[{'raw_message':{'summary':'Batch processed','findings':[],'recommendations':[],'predictions':[],'answer':'Complete'}}]}}]
    monkeypatch.setattr(workflow,'connect',connect);monkeypatch.setattr(workflow,'collect',collect);monkeypatch.setattr(workflow,'run',run)
    monkeypatch.setattr(complete_analysis.time,'sleep',lambda seconds:None)
    client=TestClient(app);request={'agent':'sre','account':'snwflk1','llm_account':'live-ai','days':1,'refresh':True}
    assert client.post('/api/analyze',json=request).status_code==422
    assert counts[1]==1 and database.one('SELECT count(*) n FROM llm_batch_checkpoints')['n']==1
    failed[0]=False
    r=client.post('/api/analyze',json=request)
    assert r.status_code==200,r.text
    assert counts[1]==1 and r.json()['resumed_batches']==1
    assert any(u.get('reused_checkpoint') for u in r.json()['usage'])
    assert database.one('SELECT count(*) n FROM llm_batch_checkpoints')['n']==0

@pytest.fixture
def incremental_engine(isolated,monkeypatch):
    import copy
    state={'connections':[],'calls':[],'fail':False,'extra_days':False,'records':[
        {'account':'snwflk1','table':'queries','query_day':'2026-12-19T00:00:00Z','row_count':10},
        {'account':'snwflk1','table':'warehouses','name':'WH','size':'SMALL'},
        {'account':'snwflk1','table':'logins','success':False,'row_count':2}]}
    def collect(s):
        records=copy.deepcopy(state['records'])
        if state['extra_days'] and s['days']>1:records.append({'account':'snwflk1','table':'queries','query_day':'2026-12-18T00:00:00Z','row_count':7})
        return {'evidence':{'records':records,'window_days':s['days'],'coverage':[{'rows':len(records)}],
            'windows':[{'account':'snwflk1','label':'Reference','source':'reference','price_per_credit':3,'currency':'USD','days':s['days']}]}}
    @contextmanager
    def connect(account):state['connections'].append(account);yield object()
    def run(connection,query,params):
        payload=json.loads(params[1].split('\nEvidence: ',1)[1]);state['calls'].append(payload)
        if state['fail']:raise RuntimeError('provider unavailable')
        return [{'response':{'structured_output':[{'raw_message':{'summary':'Current report','status':'attention','findings':[],'recommendations':[],'predictions':[],'answer':'Current evidence covered'}}]}}]
    monkeypatch.setattr(workflow,'collect',collect);monkeypatch.setattr(workflow,'connect',connect);monkeypatch.setattr(workflow,'run',run)
    state['collect']=collect
    state['request']={'agent':'sre','account':'snwflk1','llm_account':'live-ai','days':1,'refresh':True}
    return state

def test_unchanged_refresh_uses_persistent_report_without_snowflake_connection(incremental_engine):
    state=incremental_engine;client=TestClient(app);first=client.post('/api/analyze',json=state['request']).json()
    assert first['incremental']['analyzed_groups']==3
    count=len(state['calls']);connections=len(state['connections']);state['fail']=True
    second=client.post('/api/analyze',json=state['request'])
    assert second.status_code==200,second.text
    result=second.json()
    assert result['incremental']=={'reused_groups':3,'analyzed_groups':0,'total_groups':3,'removed_groups':0,'new_model_calls':0,'report_reused':True}
    assert len(state['calls'])==count and len(state['connections'])==connections
    assert result['analysis_generated_at']==first['analysis_generated_at'] and result['usage']==[]
    assert database.one('SELECT count(*) n FROM llm_analysis_units')['n']==3

def test_changed_group_alone_is_reanalyzed_with_saved_report_context(incremental_engine):
    state=incremental_engine;client=TestClient(app)
    assert client.post('/api/analyze',json=state['request']).status_code==200
    count=len(state['calls']);state['records'][0]['row_count']=15
    result=client.post('/api/analyze',json=state['request']).json();new=state['calls'][count:]
    maps=[p for p in new if 'records' in p]
    assert len(maps)==1 and maps[0]['records'][0]['table']=='queries'
    assert result['incremental']['reused_groups']==2 and result['incremental']['analyzed_groups']==1
    assert result['incremental']['prior_analysis_considered']
    final=next(p for p in new if p.get('stage')=='incremental_synthesis')
    assert final['prior_analysis']['summary']['summary']=='Current report'
    assert len(final['summaries'])==3
    assert all(u['total_tokens']==0 for u in result['usage'] if u.get('reused_analysis_unit'))

def test_removed_group_is_excluded_instead_of_counting_old_finding(incremental_engine):
    state=incremental_engine;client=TestClient(app);client.post('/api/analyze',json=state['request'])
    count=len(state['calls']);state['records'].pop()
    result=client.post('/api/analyze',json=state['request']).json();new=state['calls'][count:]
    assert not any('records' in p for p in new)
    assert result['incremental']['removed_groups']==1 and result['incremental']['reused_groups']==2
    assert len(new[-1]['summaries'])==2
    assert new[-1]['changes']['removed_from_current_scope']

def test_overlapping_day_windows_reuse_the_previously_analyzed_days(incremental_engine):
    state=incremental_engine;state['extra_days']=True;client=TestClient(app)
    client.post('/api/analyze',json=state['request']);count=len(state['calls'])
    result=client.post('/api/analyze',json={**state['request'],'days':3}).json()
    assert result['window_days']==3 and result['incremental']['reused_groups']==3
    new=state['calls'][count:];maps=[p for p in new if 'records' in p]
    assert len(maps)==1 and maps[0]['records'][0]['query_day'].startswith('2026-12-18')

def test_changed_question_and_tier_cannot_reuse_unrelated_analyses(incremental_engine):
    state=incremental_engine;client=TestClient(app);client.post('/api/analyze',json=state['request'])
    result=client.post('/api/analyze',json={**state['request'],'question':'Investigate a different question'}).json()
    assert result['incremental']['reused_groups']==0
    result=client.post('/api/analyze',json={**state['request'],'tier':'balanced'}).json()
    assert result['incremental']['reused_groups']==0

def test_versioned_saved_analysis_is_used_without_a_call_when_its_hash_matches(incremental_engine):
    import hashlib
    from llm_usage_metrics.assessment_prompt import PROMPT_VERSION
    state=incremental_engine;evidence=state['collect']({'days':1})['evidence']
    digest=hashlib.sha256(json.dumps(evidence,default=str,sort_keys=True).encode()).hexdigest()
    response={'summary':'Existing saved report','findings':[],'answer':'Already analyzed','model':'test-model','analysis_method':'Snowflake Cortex',
        'generated_at':'2026-12-19T00:00:00+00:00','llm_account':'live-ai','window_days':1,'assessment_version':PROMPT_VERSION}
    database.execute("INSERT INTO llm_memory(agent,account,area,generated_at,evidence_hash,response,days,analysis_mode) VALUES('sre','snwflk1','overview',now(),%s,%s,1,'llm')",[digest,database.Jsonb(response)])
    state['fail']=True
    r=TestClient(app).post('/api/analyze',json=state['request'])
    assert r.status_code==200,r.text
    assert r.json()['summary']=='Existing saved report' and r.json()['incremental']['report_reused']
    assert state['calls']==[] and state['connections']==[]


def test_legacy_changed_evidence_considers_previous_report_and_builds_reusable_baseline(incremental_engine):
    state=incremental_engine
    response={'summary':'Earlier saved assessment','model':'test-model','generated_at':'2026-12-19T00:00:00+00:00','llm_account':'live-ai'}
    database.execute("INSERT INTO llm_memory(agent,account,area,generated_at,evidence_hash,response,days,analysis_mode) VALUES('sre','snwflk1','overview',now(),'old-hash',%s,1,'llm')",[database.Jsonb(response)])
    result=TestClient(app).post('/api/analyze',json=state['request']).json()
    assert result['incremental']['baseline_groups']==3 and result['incremental']['prior_analysis_considered']
    final=next(p for p in state['calls'] if p.get('stage')=='incremental_synthesis')
    assert final['prior_analysis']['summary']['summary']=='Earlier saved assessment'
    assert database.one('SELECT count(*) n FROM llm_analysis_units')['n']==3


def test_llm_execution_account_reuses_saved_analysis_with_original_provenance(incremental_engine):
    state=incremental_engine;client=TestClient(app)
    client.post('/api/analyze',json=state['request'])
    database.execute("INSERT INTO accounts(id,label,source,identifier,settings) VALUES('other-ai','Other AI','snowflake','other-ai','{\"model\":\"test-model\"}')")
    result=client.post('/api/analyze',json={**state['request'],'llm_account':'other-ai'}).json()
    assert result['llm_account']=='other-ai' and result['incremental']['reused_groups']==3
    assert result['analysis_origin']['llm_account']=='live-ai'
    assert result['incremental']['new_model_calls']==0 and state['connections']==['live-ai']
