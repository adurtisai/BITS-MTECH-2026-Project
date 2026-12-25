from contextlib import contextmanager
import pytest
from shared import db as database
from llm_usage_metrics.synthesis import synthesize
from llm_usage_metrics.incremental import fingerprint
from tests.test_saved_snapshots import isolated

STATE={'agent':'executive','area':'overview','question':'','tier':'balanced','account':'__estate__'}
CONTEXT={**STATE,'days':7,'assessment_version':'test'}

@contextmanager
def connect(account):yield object()

def inputs(n):return [{'evidence_identity':str(i),'evidence_analysis':{'summary':'x'*18000}} for i in range(n)]

def test_335_large_results_finish_in_five_levels_without_expansion(isolated):
    calls=[]
    def call(c,p,purpose,context):
        calls.append(len(p['summaries']))
        return {'summary':'x'*18000,'model':'test'}
    synthesize(STATE,inputs(335),CONTEXT,None,{},call,connect,'live-ai',object())
    assert len(calls)==84+21+6+2+1
    row=database.one('SELECT completed_levels,items FROM llm_synthesis_frontiers')
    assert row['completed_levels']==5 and len(row['items'])==1

def test_resume_restores_completed_level_and_reuses_unchanged_branch(isolated):
    artifacts={};calls=[];fail=[True]
    def call(c,p,purpose,context):
        key=fingerprint([p,context])
        if key in artifacts:return artifacts[key]
        if len(p['summaries'])==3 and fail[0]:raise ValueError('simulated interruption')
        calls.append(p['source_digest'])
        value={'summary':p['source_digest'],'model':'test'};artifacts[key]=value
        return value
    values=inputs(9)
    with pytest.raises(ValueError,match='interruption'):
        synthesize(STATE,values,CONTEXT,None,{},call,connect,'live-ai',object())
    assert database.one('SELECT completed_levels FROM llm_synthesis_frontiers')['completed_levels']==1
    assert len(calls)==3
    fail[0]=False
    synthesize(STATE,values,CONTEXT,None,{},call,connect,'live-ai',object())
    assert len(calls)==4
    # A completed identical selection needs no more inference.
    synthesize(STATE,values,CONTEXT,None,{},call,connect,'live-ai',object())
    assert len(calls)==4
    values[0]={'evidence_identity':'changed','evidence_analysis':{'summary':'changed'}}
    synthesize(STATE,values,CONTEXT,None,{},call,connect,'live-ai',object())
    assert len(calls)==6  # only the affected branch and final parent


def test_prepared_job_input_survives_resume_but_not_snapshot_change(isolated):
    from shared.saved_results import freshness
    from llm_usage_metrics.analysis_jobs import prepared_input,save_prepared_input
    database.execute("INSERT INTO analysis_jobs(id,selection_key,arguments,status) VALUES('prepared','test','{}','running')")
    snapshot=freshness('snwflk1');evidence={'records':[{'id':1,'value':1.123456789}]}
    save_prepared_input('prepared',snapshot,evidence)
    assert prepared_input('prepared',snapshot)==evidence
    changed={**snapshot,'reference_generation':'changed'}
    assert prepared_input('prepared',changed) is None
