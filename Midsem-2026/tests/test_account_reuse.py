from copy import deepcopy
from shared import db as database
from llm_usage_metrics.account_reuse import apply
from tests.test_all_agent_reuse import all_source
from tests.test_saved_snapshots import isolated


def scenario():
    source=all_source()
    database.execute("""INSERT INTO analysis_jobs(id,selection_key,arguments,status,progress,partial_result)
        VALUES('previous','previous','{"agent":"executive","days":7,"tier":"balanced"}',
        'failed','{"groups_done":335,"groups_total":335}',%s)""",[database.Jsonb(source)])
    evidence={'records':[{'account':'snwflk1','table':'queries','value':1.23456789012345},
        {'account':'live-ai','table':'queries','value':42}],
        'windows':source['evidence_windows'],'calculated_sections':deepcopy(source['calculated_sections']),
        'charts':[],'coverage':[]}
    return {'agent':'executive','account':'__estate__','area':'overview','question':'','days':7,
        'tier':'balanced','evidence':evidence,'input_snapshot':source['snapshot']}


def test_unchanged_account_reuses_saved_analysis_despite_float_noise(isolated):
    state=scenario();result=apply(state)
    assert result['saved_accounts_reused']=={'snwflk1':'previous'}
    assert {r['account'] for r in result['records']}=={'live-ai'}
    assert result['saved_account_packets']
    assert all(p['account']=='snwflk1' for p in result['saved_account_packets'])
    assert apply({**state,'evidence':result})==result


def test_changed_generation_does_not_reuse_old_account_assessment(isolated):
    state=scenario();state['input_snapshot']['reference_generation']='new'
    assert apply(state)['saved_accounts_reused']=={}


def test_new_operational_counts_keep_only_operations_for_analysis(isolated):
    state=scenario()
    operation=next(v for v in state['evidence']['calculated_sections'] if v['area']=='operations')
    operation['data']={'incidents':[{'status':'open','count':1}],'actions':[]}
    state['evidence']['records'].append({'account':'snwflk1','table':'calculation','area':'operations','value':1})
    result=apply(state)
    assert 'snwflk1' in result['saved_accounts_reused']
    remaining=[r for r in result['records'] if r['account']=='snwflk1']
    assert len(remaining)==1 and remaining[0]['area']=='operations'
    assert not any(v.get('area')=='operations' for p in result['saved_account_packets'] for v in p['saved_result']['sections'])


def test_completed_frozen_report_is_saved_when_new_collection_arrives(isolated):
    from shared.saved_results import freshness
    from llm_usage_metrics.workflow import store
    snapshot=freshness('snwflk1')
    database.execute("UPDATE accounts SET last_sync=last_sync+interval '1 day' WHERE id='snwflk1'")
    value=store({'agent':'sre','account':'snwflk1','llm_account':'live-ai','area':'overview','days':7,
        'tier':'balanced','question':'','analysis_mode':'llm','input_snapshot':snapshot,
        'evidence':{'records':[],'input_frozen':True},'result':{'summary':'Completed old-snapshot assessment'}})['result']
    assert value['newer_data_available'] and value['snapshot']==snapshot
    assert database.one("SELECT count(*) n FROM llm_memory WHERE agent='sre'")['n']==1


def test_executive_maps_only_changed_account_and_reuses_reference_packets(isolated,monkeypatch):
    import json
    from contextlib import contextmanager
    from fastapi.testclient import TestClient
    from api.main import app
    from llm_usage_metrics import workflow
    state=scenario();calls=[]
    def collect(s):return {'evidence':deepcopy(state['evidence'])}
    @contextmanager
    def connect(account):yield object()
    def run(connection,sql,params):
        payload=json.loads(params[1].split('\nEvidence: ',1)[1]);calls.append(payload)
        if 'records' in payload:assert {r['account'] for r in payload['records']}=={'live-ai'}
        return [{'response':{'structured_output':[{'raw_message':{'summary':'Reviewed changed account',
            'status':'attention','findings':[],'recommendations':[],'predictions':[],'answer':'Saved accounts reused.'}}]}}]
    monkeypatch.setattr(workflow,'collect',collect);monkeypatch.setattr(workflow,'connect',connect);monkeypatch.setattr(workflow,'run',run)
    response=TestClient(app).post('/api/analyze',json={'agent':'executive','account':'__estate__',
        'days':7,'tier':'balanced','llm_account':'live-ai','analysis_mode':'llm','refresh':True})
    assert response.status_code==200,response.text
    assert response.json()['incremental']['saved_accounts_reused']==['snwflk1']
    assert len([p for p in calls if 'records' in p])==1


def test_identical_assessment_in_new_job_keeps_same_packet_identity(isolated):
    state=scenario();first=apply(state)
    value=all_source()
    database.execute("""INSERT INTO analysis_jobs(id,selection_key,arguments,status,created_at,progress,partial_result)
        VALUES('later','later','{"agent":"executive","days":7,"tier":"balanced"}',
        'completed',now()+interval '1 second','{"groups_done":335,"groups_total":335}',%s)""",[database.Jsonb(value)])
    second=apply(state)
    assert [p['records'] for p in first['saved_account_packets']]==[p['records'] for p in second['saved_account_packets']]
    assert first['saved_accounts_reused']!=second['saved_accounts_reused']
