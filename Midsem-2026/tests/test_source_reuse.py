import copy
from fastapi.testclient import TestClient
from api.main import app
from shared import db as database
from shared.saved_results import freshness
from llm_usage_metrics import workflow
from llm_usage_metrics.source_reuse import AREAS,project,saved_executive_view
from llm_usage_metrics.assessment_prompt import PROMPT_VERSION
from tests.test_saved_snapshots import isolated


def source():
    snapshot=freshness('__estate__');account=database.account_info('snwflk1')
    areas=sorted(AREAS['cost'])
    window={'account':'snwflk1','label':account['label'],'source':account['source'],
        'end':'2026-12-22T00:00:00Z','start':'2026-12-15T00:00:00Z',
        'last_collected_at':next(a['last_sync'] for a in snapshot['accounts'] if a['id']=='snwflk1'),
        'price_per_credit':account['price'],'currency':account['currency']}
    return {'assessment_version':PROMPT_VERSION,'window_days':7,'snapshot':snapshot,
        'llm_account':'live-ai','model':'saved-model','evidence_windows':[window],
        'calculated_sections':[{'account':'snwflk1','area':a,'kpis':{'credits':4}} for a in areas],
        'sections':[{'account':'snwflk1','area':a,'assessment':'Saved AI assessment'} for a in areas],
        'kpi_insights':[{'account':'snwflk1','area':'spend','metric':'credits','interpretation':'Saved meaning'}],
        'recommendations':[{'account':'snwflk1','area':'spend','action':'Review spending','needs_approval':False},
            {'account':'snwflk1','area':'access','action':'Unrelated authentication action'},
            {'account':'snwflk2','area':'spend','action':'Other account action'}]}


def selection(**changes):
    return {'agent':'cost','account':'snwflk1','area':'overview','question':'','days':7,
        'tier':'balanced','analysis_mode':'llm','llm_account':'live-ai',**changes}


def save(value):
    database.execute("""INSERT INTO llm_memory(agent,account,area,generated_at,response,days,analysis_mode,tier,question)
        VALUES('executive','__estate__','overview',now(),%s,7,'llm','balanced','')""",[database.Jsonb(value)])


def test_project_filters_account_and_cost_scope_without_claiming_new_inference(isolated):
    value=project(source(),selection(),freshness('snwflk1'))
    assert value['assembled_report'] and not value['partial_report']
    assert value['incremental']['new_model_calls']==0 and value['incremental']['reused_sections']==7
    assert len(value['recommendations'])==1 and value['recommendations'][0]['needs_approval']
    assert value['kpi_insights'][0]['interpretation']=='Saved meaning'
    assert value['analysis_origin']['llm_account']=='live-ai'


def test_question_days_snapshot_generation_and_missing_sections_are_not_reused(isolated):
    value=source();current=freshness('snwflk1')
    assert project(value,selection(question='A different question'),current) is None
    assert project(value,selection(days=1),current) is None
    changed=copy.deepcopy(current);changed['reference_generation']='new-generation'
    assert project(value,selection(),changed) is None
    removed=value['calculated_sections'].pop()['area']
    assert project(value,selection(),current)['missing_sections']==[removed]


def test_opening_cost_and_refreshing_reuse_executive_without_collect_or_connection(isolated,monkeypatch):
    save(source())
    def forbidden(*args,**kwargs):raise AssertionError('Reuse must not collect evidence or contact Snowflake')
    monkeypatch.setattr(workflow,'collect',forbidden)
    monkeypatch.setattr(workflow,'connect',forbidden)
    monkeypatch.setattr(workflow,'run',forbidden)
    client=TestClient(app)
    first=client.get('/api/analysis/stored',params=selection()).json()['response']
    assert first['assembled_report'] and first['incremental']['new_model_calls']==0
    result=client.post('/api/analyze',json={**selection(),'refresh':True})
    assert result.status_code==200,result.text
    assert result.json()['incremental']['new_model_calls']==0
    assert database.one('SELECT count(*) n FROM llm_calls')['n']==0
    assert database.one("SELECT count(*) n FROM llm_memory WHERE agent='cost'")['n']==1
    assert saved_executive_view(selection(tier='efficient')) is None


def test_source_pricing_and_collection_changes_require_new_evidence(isolated):
    save(source())
    assert saved_executive_view(selection())
    database.execute("UPDATE accounts SET price=9 WHERE id='snwflk1'")
    assert saved_executive_view(selection()) is None
    database.execute("UPDATE accounts SET price=3,last_sync=last_sync+interval '1 day' WHERE id='snwflk1'")
    assert saved_executive_view(selection()) is None


def test_legacy_partial_cannot_be_carried_across_reference_generation(isolated):
    value=source();value.pop('snapshot')
    current=freshness('snwflk1')
    assert project(value,selection(),current,'2026-12-22T00:00:00Z','2026-12-21T00:00:00Z')
    assert project(value,selection(),current,'2026-12-22T00:00:00Z','2026-12-23T00:00:00Z') is None
