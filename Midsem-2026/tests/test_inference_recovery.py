import json
import pytest
from llm_usage_metrics.inference_recovery import recover_group,split_records
from llm_usage_metrics.cortex_response import AnalysisResponseError,decode_envelope,error_kind,analysis_sql
from tests.test_saved_snapshots import isolated
from tests.test_cortex_response import stub_analysis,result
from llm_usage_metrics import complete_analysis
from shared import db as database

def group(records,call,usage):
    return recover_group({'llm_account':'live-ai','agent':'sre','account':'snwflk1','area':'overview','question':'','tier':'efficient'}, {'key':'parent','unit_id':'unit','context':{}},
        {'records':records,'part':1},object(),call,usage,'scope')

def test_null_group_is_split_without_dropping_records_and_successes_are_reused(isolated):
    calls=[];usage=[]
    def call(connection,payload,purpose,context):
        calls.append(payload)
        if 'records' in payload:
            if len(payload['records'])>1:raise AnalysisResponseError('empty_response')
            seen=[payload['records'][0]['id']]
        else:seen=[item for value in payload['summaries'] for item in value['seen']]
        usage.append({'id':'test-call','model':'test-model'})
        return {'summary':'Covered','model':'test-model','seen':seen}
    records=[{'id':i} for i in range(4)]
    first=group(records,call,usage)
    assert sorted(first['seen'])==list(range(4)) and len(first['seen'])==4
    count=len(calls)
    second=group(records,call,usage)
    assert second['seen']==first['seen'] and len(calls)==count+1
    assert 'records' not in calls[-1]
    assert any(u.get('reused_analysis_unit') for u in usage)

def test_failed_subgroup_retry_keeps_successful_sibling_and_split_plan(isolated):
    calls=[];usage=[];fail=[True]
    def call(connection,payload,purpose,context):
        calls.append(payload)
        if 'records' in payload:
            records=payload['records']
            if len(records)>1:raise AnalysisResponseError('context_limit')
            if records[0]['id']==2 and fail[0]:raise AnalysisResponseError('permission_denied')
            seen=[records[0]['id']]
        else:seen=[item for value in payload['summaries'] for item in value['seen']]
        usage.append({'id':'test-call','model':'test-model'})
        return {'summary':'Covered','model':'test-model','seen':seen}
    with pytest.raises(AnalysisResponseError):group([{'id':1},{'id':2}],call,usage)
    fail[0]=False
    value=group([{'id':1},{'id':2}],call,usage)
    assert value['seen']==[1,2]
    assert sum(p.get('records')==[{'id':1}] for p in calls)==1
    assert sum(len(p.get('records',[]))==2 for p in calls)==1

@pytest.mark.parametrize('kind',['permission_denied','content_filtered','authentication_failed'])
def test_nonrecoverable_errors_are_not_split_or_bypassed(isolated,kind):
    calls=[]
    def call(*args):calls.append(1);raise AnalysisResponseError(kind)
    with pytest.raises(AnalysisResponseError):group([{'id':1},{'id':2}],call,[])
    assert len(calls)==1 and database.one('SELECT count(*) n FROM llm_recovery_plans')['n']==0

def test_recovery_depth_is_bounded(isolated):
    calls=[]
    def call(*args):calls.append(1);raise AnalysisResponseError('empty_response')
    with pytest.raises(AnalysisResponseError):group([{'id':i} for i in range(32)],call,[])
    assert len(calls)==4

def test_wide_single_record_fragments_reconstruct_exact_input():
    from llm_usage_metrics.incremental import canonical
    record={'object':'WIDE','details':'x'*20000}
    parts=split_records([record]);items=[part[0] for part in parts]
    assert len(parts)==3
    assert ''.join(p['text'] for p in items)==canonical(record)
    assert len({p['record_hash'] for p in items})==1
    assert not split_records([items[0]])

def test_detailed_wrapper_is_unwrapped_and_raw_provider_error_is_not_exposed():
    envelope={'structured_output':[{'raw_message':result()}]}
    assert decode_envelope({'value':json.dumps(envelope),'error':None})==envelope
    with pytest.raises(AnalysisResponseError) as error:
        decode_envelope({'value':None,'error':'Too many tokens for context window secret-sentinel'})
    assert error_kind(error.value)=='context_limit' and 'secret-sentinel' not in str(error.value)
    assert 'return_error_details => TRUE' in analysis_sql()

def test_unsupported_error_details_parameter_has_narrow_compatibility_fallback(monkeypatch):
    state,calls,logs=stub_analysis(monkeypatch,[RuntimeError('Invalid named argument return_error_details'),{'value':{'structured_output':[{'raw_message':result()}]},'error':None}])
    value=complete_analysis.analyze_complete(state)
    assert len(calls)==2 and 'return_error_details' in calls[0][0] and 'return_error_details' not in calls[1][0]
    assert value['result']['analysis_method']=='Snowflake Cortex'

def test_repeated_null_gets_larger_output_budget_before_payload_subdivision(monkeypatch):
    state,calls,logs=stub_analysis(monkeypatch,[None,None,{'value':{'structured_output':[{'raw_message':result()}]},'error':None}])
    state['evidence']['records']=[{'id':1},{'id':2}]
    monkeypatch.setattr(complete_analysis.time,'sleep',lambda seconds:None)
    value=complete_analysis.analyze_complete(state)
    assert len(calls)==3 and "'max_tokens':8192" in calls[2][0]
    assert value['result']['model']=='selected-model'
