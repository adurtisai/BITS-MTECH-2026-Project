import json
from contextlib import contextmanager
import pytest
from fastapi.testclient import TestClient
from api.main import app
from shared import db as database
from shared.saved_results import freshness
from llm_usage_metrics import workflow,assessment_evidence
from llm_usage_metrics.source_reuse import AREAS,saved_executive_view
from tests.test_source_reuse import source,save,selection
from tests.test_saved_snapshots import isolated


def all_source(include_operations=True):
    value=source();areas=set().union(*AREAS.values())
    if not include_operations:areas.remove('operations')
    value['calculated_sections']=[{'account':'snwflk1','area':a,'title':a,'kpis':{'count':2}} for a in sorted(areas)]
    value['sections']=[{'account':'snwflk1','area':a,'assessment':'Saved '+a,'status':'attention'} for a in sorted(areas)]
    return value


@pytest.mark.parametrize('agent',['cost','governance','sre','knowledge_graph'])
def test_all_covered_agents_open_and_refresh_without_model_calls(isolated,monkeypatch,agent):
    save(all_source())
    def forbidden(*args,**kwargs):pytest.fail('A covered agent must not collect or call Snowflake')
    monkeypatch.setattr(workflow,'collect',forbidden)
    monkeypatch.setattr(workflow,'connect',forbidden)
    client=TestClient(app);args=selection(agent=agent)
    saved=client.get('/api/analysis/stored',params=args).json()['response']
    assert {s['area'] for s in saved['calculated_sections']}==AREAS[agent]
    assert saved['missing_sections']==[]
    result=client.post('/api/analyze',json={**args,'refresh':True})
    assert result.status_code==200,result.text
    assert result.json()['incremental']['new_model_calls']==0
    assert database.one('SELECT count(*) n FROM llm_calls')['n']==0


def test_governance_individual_area_and_status_are_saved_only(isolated,monkeypatch):
    save(all_source())
    monkeypatch.setattr(workflow,'run',lambda *a:pytest.fail('Read-only route made a model call'))
    client=TestClient(app)
    value=client.get('/api/analysis/stored',params=selection(agent='governance',area='replication')).json()['response']
    assert [s['area'] for s in value['calculated_sections']]==['replication']
    status=client.get('/api/results/status',params=selection(agent='governance')).json()
    assert status['llm_reused_from_agent']=='executive' and status['llm_shared_sections']==6


def test_sre_refresh_analyzes_only_missing_operations_then_reuses_everything(isolated,monkeypatch):
    save(all_source(include_operations=False));client=TestClient(app);args=selection(agent='sre')
    before=client.get('/api/analysis/stored',params=args).json()['response']
    assert before['missing_sections']==['operations']
    assert before['incremental']['reused_sections']==6
    def forbidden():pytest.fail('Already assessed Governance calculations were repeated')
    monkeypatch.setattr(assessment_evidence,'jobs',lambda *a:[('performance',forbidden),
        ('operations',lambda:{'kpis':{'open_incidents':2},'notes':[]})])
    @contextmanager
    def connect(account):
        assert account=='live-ai'
        yield object()
    calls=[]
    def run(connection,sql,params):
        payload=json.loads(params[1].split('\nEvidence: ',1)[1]);calls.append(payload)
        assert payload.get('records') and all(v.get('area')=='operations' for v in payload['records'])
        return [{'response':{'structured_output':[{'raw_message':{'summary':'Operations reviewed','status':'attention',
            'findings':[],'recommendations':[],'predictions':[],'answer':'Two saved open incidents.',
            'sections':[{'account':'snwflk1','area':'operations','assessment':'Review incidents','status':'attention'}],
            'kpi_insights':[{'account':'snwflk1','area':'operations','metric':'open_incidents','interpretation':'Two open','action':'Triage'}]}}]}}]
    monkeypatch.setattr(workflow,'connect',connect);monkeypatch.setattr(workflow,'run',run)
    response=client.post('/api/analyze',json={**args,'refresh':True})
    assert response.status_code==200,response.text
    value=response.json()
    assert len(calls)==1 and value['incremental']['new_model_calls']==1
    assert value['missing_sections']==[] and len(value['calculated_sections'])==7
    again=client.post('/api/analyze',json={**args,'refresh':True})
    assert again.status_code==200,again.text
    assert len(calls)==1 and again.json()['incremental']['new_model_calls']==0


def test_new_executive_fetch_updates_existing_individual_saved_view(isolated):
    value=all_source();save(value);client=TestClient(app);args=selection(agent='governance')
    client.post('/api/analyze',json={**args,'refresh':True})
    value['sections'][0]['assessment']='Updated Executive assessment'
    for section in value['sections']:
        if section['area']=='performance':section['assessment']='Latest performance assessment'
    save(value)
    loaded=client.get('/api/analysis/stored',params=args).json()['response']
    assert next(s for s in loaded['sections'] if s['area']=='performance')['assessment']=='Latest performance assessment'


def test_new_incident_marks_only_saved_operations_stale(isolated):
    save(all_source());client=TestClient(app);args=selection(agent='sre')
    assert client.get('/api/analysis/stored',params=args).json()['response']['missing_sections']==[]
    database.execute("""INSERT INTO sre_incidents(id,account,kind,object,finding,recommendation,evidence,first_seen,last_seen)
        VALUES('incident','snwflk1','task','TASK1','Task failed','Review owner','{}',now(),now())""")
    value=client.get('/api/analysis/stored',params=args).json()['response']
    assert value['missing_sections']==['operations'] and value['stale_sections']==['operations']
    assert len(value['calculated_sections'])==7 and value['incremental']['new_model_calls']==0
    own=all_source()
    own['snapshot']=freshness('snwflk1')
    own['calculated_sections']=[v for v in own['calculated_sections'] if v['area'] in AREAS['sre']]
    own['sections']=[v for v in own['sections'] if v['area'] in AREAS['sre']]
    ops=next(s for s in own['calculated_sections'] if s['area']=='operations')
    ops['data']={'incidents':[{'status':'open','count':1}],'actions':[]}
    next(s for s in own['sections'] if s['area']=='operations')['assessment']='Fresh operations assessment'
    database.execute("""INSERT INTO llm_memory(agent,account,area,generated_at,response,days,analysis_mode,tier,question)
        VALUES('sre','snwflk1','overview',now(),%s,7,'llm','balanced','')""",[database.Jsonb(own)])
    reused=saved_executive_view(args)
    assert reused['missing_sections']==[] and reused['stale_sections']==[]
    assert len([s for s in reused['calculated_sections'] if s['area']=='operations'])==1
    assert next(s for s in reused['sections'] if s['area']=='operations')['assessment']=='Fresh operations assessment'
