import json
import pytest
from llm_usage_metrics.synthesis import synthesis_batches,reduce_group,COMPACT
from llm_usage_metrics.cortex_response import AnalysisResponseError
from shared import db as database
from tests.test_saved_snapshots import isolated,incremental_engine
from fastapi.testclient import TestClient
from api.main import app
from llm_usage_metrics import workflow

STATE={'agent':'executive','area':'overview','question':'','tier':'balanced','account':'__estate__'}


def test_batches_reduce_count_even_when_summaries_are_large():
    values=[{'id':i,'summary':'x'*1000} for i in range(15)]
    values.append({'id':'large','summary':'y'*28000})
    groups=list(synthesis_batches(values))
    assert all(len(group)<=4 for group in groups)
    flattened=[item for group in groups for item in group]
    assert flattened==values
    assert len(groups)<len(values)


def test_failed_merge_retains_split_plan_and_never_bypasses_auth_errors(isolated):
    calls=[]
    def call(connection,payload,purpose,context):
        calls.append(payload)
        assert payload['output_contract']==COMPACT
        if payload['stage']=='initial' and len(payload['summaries'])>1:
            raise AnalysisResponseError('output_truncated')
        return {'summary':'covered','model':'test'}
    payload={'stage':'initial','summaries':[{'id':1},{'id':2}]}
    reduce_group(STATE,object(),payload,call)
    assert database.one('SELECT count(*) n FROM llm_recovery_plans')['n']==1
    calls.clear()
    reduce_group(STATE,object(),payload,call)
    assert not any(p['stage']=='initial' and len(p['summaries'])>1 for p in calls)
    def denied(*args):raise AnalysisResponseError('permission_denied')
    with pytest.raises(AnalysisResponseError,match='permission_denied'):
        reduce_group(STATE,object(),{**payload,'stage':'denied'},denied)
    assert database.one('SELECT count(*) n FROM llm_recovery_plans')['n']==1


def test_full_workflow_recovers_synthesis_without_reanalyzing_groups(incremental_engine,monkeypatch):
    state=incremental_engine;original=workflow.run;failed=[]
    def run(connection,sql,params):
        payload=json.loads(params[1].split('\nEvidence: ',1)[1])
        if payload.get('stage')=='incremental_synthesis' and len(payload['summaries'])>1:
            failed.append(payload)
            raise AnalysisResponseError('output_truncated')
        return original(connection,sql,params)
    monkeypatch.setattr(workflow,'run',run)
    response=TestClient(app).post('/api/analyze',json=state['request'])
    assert response.status_code==200,response.text
    # Three inputs split into 1+2, then 1+1. Each oversized parent tries both budgets.
    assert len(failed)==4
    assert len([p for p in state['calls'] if 'records' in p])==3
    assert database.one('SELECT count(*) n FROM llm_inference_artifacts')['n']>=7
