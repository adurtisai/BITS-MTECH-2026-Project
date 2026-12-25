from datetime import timedelta
import pytest
from llm_usage_metrics.assessment_result import enrich_assessment
from llm_usage_metrics.assessment_prompt import assessment_prompt,PROMPT_VERSION
from llm_usage_metrics.assessment_evidence import chart_evidence,collect_calculations
from llm_usage_metrics.cortex_response import ANALYSIS_SCHEMA,parse_analysis,AnalysisResponseError
from tests.test_saved_snapshots import isolated,incremental_engine
from shared import db as database

def evidence():
    return {'agent':'executive','windows':[{'account':'a','label':'A','end':'2026-12-20','collection_notes':[]},
        {'account':'b','label':'B','end':None,'collection_notes':['No collection timestamp.']}],
        'calculated_sections':[{'account':'a','label':'A','area':'performance','title':'Performance',
            'kpis':{'failures':0,'failure_pct':None}}], 'charts':[]}

def test_kpi_values_remain_authoritative_and_unreturned_explanations_are_visible():
    current={'sections':[{'account':'a','area':'performance','status':'healthy','score':'999','score_basis':'invented'}],
        'kpi_insights':[{'account':'a','area':'performance','metric':'failures','value':'900','interpretation':'No observed failures'},
                        {'account':'a','area':'performance','metric':'invented','value':'123'}]}
    result=enrich_assessment({'summary':'Review','status':'healthy'},[current],evidence())
    assert result['kpi_insights'][0]['calculated_value']==0
    assert len(result['kpi_insights'])==1 and result['sections'][0]['score'] is None
    assert result['calculated_sections'][0]['kpis']['failure_pct'] is None
    assert result['status']=='attention'
    assert any('failure_pct' in g['limitation'] for g in result['evidence_gaps'])
    assert {a['account'] for a in result['account_assessments']}=={'a','b'}
    assert all(a['status']=='unknown' for a in result['account_assessments'])

def test_final_synthesis_overrides_current_group_but_unrelated_keys_are_rejected():
    unit={'kpi_insights':[{'account':'a','area':'performance','metric':'failures','interpretation':'Prior group'}]}
    final={'kpi_insights':[{'account':'a','area':'performance','metric':'failures','interpretation':'Final current context'},
        {'account':'unknown','area':'performance','metric':'failures','interpretation':'Wrong account'}],
        'recommendations':[{'action':'Review','needs_approval':False}]}
    result=enrich_assessment(final,[unit],evidence())
    assert len(result['kpi_insights'])==1 and result['kpi_insights'][0]['interpretation']=='Final current context'
    assert result['recommendations'][0]['needs_approval'] is True

def test_charts_do_not_add_derived_calculations_or_double_count_cost_sources():
    values=chart_evidence([{'table':'queries','account':'a','query_day':'2026-12-19T00:00:00','row_count':10,'execution_status':'SUCCESS','queued_ms':3600000},
        {'table':'queries','account':'a','query_day':'2026-12-19T00:00:00','row_count':2,'execution_status':'FAIL','local_spill_bytes':1024**3},
        {'table':'daily_cost','account':'a','usage_date':'2026-12-19','credits':5},
        {'table':'metering','account':'a','usage_date':'2026-12-19','credits':100},
        {'table':'calculation','account':'a','usage_date':'2026-12-19','credits':1000}])
    queries=next(p for p in values if p['area']=='queries');cost=next(p for p in values if p['area']=='spend')
    assert queries['queries']==12 and queries['failed']==2 and queries['queued_hours']==1 and queries['local_spill_gb']==1
    assert cost['credits']==5

@pytest.mark.parametrize('agent',['cost','governance','sre','knowledge_graph','executive'])
def test_every_agent_uses_reviewable_grounded_assessment_prompt(agent):
    prompt=assessment_prompt(agent)
    assert 'needs_approval' in prompt and 'ADAPTIVE' in prompt and 'EVERY KPI' in prompt
    assert all(name in ANALYSIS_SCHEMA['properties'] for name in ['sections','kpi_insights','evidence_gaps','account_assessments'])

@pytest.mark.parametrize('field',['sections','kpi_insights','evidence_gaps','account_assessments'])
def test_malformed_new_fields_cannot_be_saved(field):
    with pytest.raises(AnalysisResponseError):parse_analysis({'structured_output':[{'raw_message':{'summary':'Review',field:['bad']}}]},4096)

def test_calculation_dossiers_are_read_only_and_honor_governance_area(isolated):
    from llm_usage_metrics.window_evidence import collect_window
    database.execute('UPDATE queries SET local_bytes=0,remote_bytes=0,queued_ms=0,provisioning_ms=0')
    windows=collect_window('governance','snwflk1',1)['windows']
    dossier=collect_calculations('governance',windows,1,'performance')
    assert not dossier['gaps'] and len(dossier['sections'])==1
    section=dossier['sections'][0]
    assert section['area']=='performance' and section['kpis']['queries']==1
    assert database.one('SELECT count(*) n FROM workflow_runs')['n']==0
    assert database.one('SELECT count(*) n FROM llm_calls')['n']==0

def test_full_query_count_is_not_limited_to_displayed_examples(isolated):
    from governance_agent.service import workload
    for i in range(15):
        database.execute("INSERT INTO queries(account,query_id,start_time,execution_status,elapsed_ms,local_bytes,remote_bytes,queued_ms,provisioning_ms) VALUES('snwflk1',%s,%s,'SUCCESS',3600001,0,0,0,0)",['long-'+str(i),isolated-timedelta(hours=2)])
    result=workload('snwflk1',1)
    assert result['kpis']['long_sql_queries']==15 and len(result['longest_queries'])==10

@pytest.mark.parametrize('agent,expected',[('cost',7),('sre',7),('knowledge_graph',1),('executive',15)])
def test_every_agent_collects_its_supported_calculations_without_live_calls(isolated,agent,expected):
    from llm_usage_metrics.window_evidence import collect_window
    database.execute('UPDATE queries SET local_bytes=0,remote_bytes=0,queued_ms=0,provisioning_ms=0')
    windows=collect_window(agent,'snwflk1',1)['windows']
    dossier=collect_calculations(agent,windows,1)
    assert not dossier['gaps'],dossier['gaps']
    assert len(dossier['sections'])==expected*len(windows)+(1 if agent=='executive' else 0)
    assert all(section['method'].startswith('Deterministic') for section in dossier['sections'])
    assert database.one('SELECT count(*) n FROM llm_calls')['n']==0

def test_rich_assessment_persists_exact_values_and_reuses_without_new_calls(incremental_engine,monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from api.main import app
    from llm_usage_metrics import workflow
    state=incremental_engine;collect=state['collect']
    section={'account':'snwflk1','label':'Reference','area':'performance','title':'Performance','kpis':{'failed_queries':0},
        'window_days':1,'method':'Deterministic','data':{},'notes':[]}
    def enriched(s):
        value=collect(s);ev=value['evidence'];ev['calculated_sections']=[section]
        ev['records'].append({'table':'calculation',**section})
        return value
    enriched.__name__='collect'
    monkeypatch.setattr(workflow,'collect',enriched)
    def run(connection,sql,params):
        state['calls'].append(params)
        if state['fail']:raise ValueError('Provider unavailable')
        return [{'response':{'structured_output':[{'raw_message':{
            'summary':'Review the evidence','status':'attention','findings':[],'predictions':[],'answer':'Reviewed',
            'sections':[{'account':'snwflk1','area':'performance','title':'Performance','status':'attention','assessment':'Check coverage','score':'75','score_basis':'Advisory rubric'}],
            'kpi_insights':[{'account':'snwflk1','area':'performance','metric':'failed_queries','value':'999','interpretation':'No measured failures','action':'Monitor','evidence':'Calculation'}],
            'recommendations':[{'account':'snwflk1','area':'performance','object':'WH','action':'Review','needs_approval':False}],
            'evidence_gaps':[],'account_assessments':[]}}]}}]
    monkeypatch.setattr(workflow,'run',run)
    client=TestClient(app)
    first=client.post('/api/analyze',json=state['request'])
    assert first.status_code==200,first.text
    result=first.json();assert result['assessment_version']==PROMPT_VERSION
    assert result['kpi_insights'][0]['calculated_value']==0 and result['sections'][0]['score']==75
    assert result['recommendations'][0]['needs_approval'] is True
    calls=len(state['calls']);connections=len(state['connections']);state['fail']=True
    reused=client.post('/api/analyze',json=state['request'])
    assert reused.status_code==200 and reused.json()['incremental']['report_reused']
    assert len(state['calls'])==calls and len(state['connections'])==connections
    saved=client.get('/api/analysis/stored?agent=sre&account=snwflk1&llm_account=live-ai&days=1').json()['response']
    assert saved['calculated_sections'][0]['kpis']['failed_queries']==0
    state['records'][0]['row_count']=16
    assert client.post('/api/analyze',json=state['request']).status_code==422
    retained=client.get('/api/analysis/stored?agent=sre&account=snwflk1&llm_account=live-ai&days=1').json()['response']
    assert retained['analysis_generated_at']==result['analysis_generated_at']
