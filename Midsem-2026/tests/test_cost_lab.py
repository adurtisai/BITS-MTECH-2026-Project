from datetime import date,datetime,timedelta,timezone
import numpy as np
import pytest
from fastapi.testclient import TestClient
from api.main import app,CostLabPayload
from shared import db as database
from cost_agent import advanced_forecast as forecast,advanced_anomaly as anomaly,lab_jobs,lab_store
from cost_agent.twin import replay,elasticity,calculate as simulate
from data_foundation.anomaly_benchmark import generate,records
from tests.test_saved_snapshots import isolated

def test_grouped_hierarchy_is_additive_for_both_margins_and_nonwarehouse_spend():
    start=date(2026,1,1);end=start+timedelta(days=100)
    data=[{'ds':start+timedelta(days=i),'tenant':tenant,'warehouse':wh,'credits':v}
        for i in range(100) for tenant,wh,v in [('A','W1',10.),('B','W1',20.),('A','[NON_WAREHOUSE_SERVICES]',3.)]]
    dates,leaves=forecast.hierarchy(data,end)
    artifacts=[{'future':[sum(l['values'])/100]*3,'calibration_prediction':[1.]*28,'holdout_prediction':[1.]*14} for l in leaves]
    nodes=forecast.reconcile(leaves,artifacts)
    root=next(n for n in nodes if n['dimension']=='account')['future']
    assert np.allclose(root,[33]*3)
    for dimension in ['tenant','warehouse','leaf']:
        assert np.allclose(sum(n['future'] for n in nodes if n['dimension']==dimension),root)

def test_conformal_finite_sample_quantile_and_small_sample_rejection():
    assert forecast.conformal_radius(np.arange(1,11))==10
    assert forecast.conformal_radius(np.zeros(28))==0
    with pytest.raises(ValueError):forecast.conformal_radius([1,2])

def test_forward_calibration_and_holdout_never_fit_on_target_and_resume_cache(isolated,monkeypatch):
    dates=[date(2026,1,1)+timedelta(days=i) for i in range(100)];calls=[]
    def point(engine,y,dt,h):
        calls.append((len(y),h));return np.full(h,float(y[-1]))
    monkeypatch.setattr(forecast,'point_forecast',point)
    value=forecast.leaf_forecast('lightgbm',list(range(100)),dates,30,lambda **k:None)
    assert calls==[(58,28),(86,14),(100,30)]
    assert value['calibration_prediction']==[57.]*28 and value['holdout_prediction']==[85.]*14
    assert forecast.leaf_forecast('lightgbm',list(range(100)),dates,30,lambda **k:None)['reused']
    assert len(calls)==3

def test_stopped_leaf_resumes_calibration_checkpoint(isolated,monkeypatch):
    dates=[date(2026,1,1)+timedelta(days=i) for i in range(100)];calls=[]
    def point(engine,y,dt,h):calls.append((len(y),h));return np.ones(h)
    monkeypatch.setattr(forecast,'point_forecast',point)
    def stop(**state):
        if state['stage']=='backtesting':raise lab_jobs.Cancelled()
    with pytest.raises(lab_jobs.Cancelled):forecast.leaf_forecast('lightgbm',list(range(100)),dates,30,stop)
    assert calls==[(58,28)]
    forecast.leaf_forecast('lightgbm',list(range(100)),dates,30,lambda **kw:None)
    assert calls==[(58,28),(86,14),(100,30)]

def test_unchanged_complete_report_reuses_without_refitting(isolated,monkeypatch):
    start=date(2026,1,1);end=start+timedelta(days=100)
    data=[{'ds':start+timedelta(days=i),'tenant':'T1','warehouse':'WH','credits':10.} for i in range(100)]
    monkeypatch.setattr(forecast,'load',lambda args:(data,end));monkeypatch.setattr(forecast,'chronos_signature',lambda:'test-weights')
    calls=[]
    def point(engine,y,dt,h):calls.append(engine);return np.full(h,10.)
    monkeypatch.setattr(forecast,'point_forecast',point)
    args={'account':'snwflk1','kind':'forecasts','horizon':30}
    first=forecast.calculate(args);assert first['models_fitted']==3 and len(calls)==9
    second=forecast.calculate(args)
    assert second['report_reused'] and second['models_fitted']==0 and second['models_reused']==3
    assert len(calls)==9

def test_exact_shap_explains_actual_nonlinear_detector_with_additivity():
    X=np.array([[1.,2.,3.,4.,5.,6.,7.,8.],[2.,3.,4.,5.,6.,7.,8.,9.]])
    score=lambda a:2*a[:,0]+a[:,1]**2-3*a[:,3]
    x=np.array([5.,7.,3.,4.,5.,6.,7.,8.]);result=anomaly.exact_shap(score,x,X)
    assert result['additivity_error']<1e-10
    by_name={r['feature']:r['shap'] for r in result['features']}
    assert by_name['log_credits']==pytest.approx(7.)
    assert by_name['log_queries']==pytest.approx(1.5)
    assert abs(by_name['log_spill_gb'])<1e-12

@pytest.mark.parametrize('name',anomaly.DETECTORS)
def test_detectors_compare_unseen_outliers_and_provide_actual_score_shap(name):
    rng=np.random.default_rng(7);train=rng.normal(size=(100,8));validation=rng.normal(size=(40,8))
    score,threshold=anomaly.fit_detector(name,train,validation)
    test=np.array([[0.]*8,[10.]*8]);values=score(test)
    assert np.isfinite(values).all() and values[1]>values[0]
    result=anomaly.exact_shap(score,test[1],train[:2])
    assert result['additivity_error']<1e-8
    metrics=anomaly.classification_metrics([False,True],values,threshold)
    assert set(['precision','recall','f1','roc_auc','pr_auc','false_positive_rate'])<=metrics.keys()

def test_generator_benchmark_is_reproducible_labelled_and_rejects_live_accounts(isolated):
    a=list(records('snwflk1',7,date(2026,12,20)));b=list(records('snwflk1',7,date(2026,12,20)))
    assert [(r[2],r[6],r[7]) for r in a]==[(r[2],r[6],r[7]) for r in b]
    assert {r[4] for r in a}=={'train','validation','test'}
    assert any(r[6] for r in a) and any(not r[6] for r in a)
    from data_foundation.anomaly_benchmark import generate_for_account
    with database.db() as c:
        with pytest.raises(ValueError,match='restricted'):generate_for_account(c,'live-ai',7,date.today())
    assert database.one('SELECT count(*) n FROM ml_anomaly_benchmark')['n']==0

def workload(arrivals,seconds=10):
    start=datetime(2026,1,1,tzinfo=timezone.utc)
    return start,[{'query_id':str(i),'start_time':start+timedelta(seconds=a),'execution_ms':seconds*1000} for i,a in enumerate(arrivals)]

def test_twin_minimum_resume_billing_and_idle_sessions():
    start,history=workload([0,120],1);end=start+timedelta(hours=1)
    r=replay(history,start,end,'X-Small','X-Small',30,slots=1,resume_seconds=0)
    assert r['resumes']==2 and r['billed_seconds']==120
    assert r['credits']==pytest.approx(120/3600)
    no_suspend=replay(history,start,end,'X-Small','X-Small',0,slots=1,resume_seconds=0)
    assert no_suspend['billed_seconds']==3600 and no_suspend['credits']==1

def test_twin_replays_queue_and_size_effect_instead_of_fixed_savings():
    start,history=workload([0]*8,60);end=start+timedelta(hours=1)
    base=replay(history,start,end,'X-Small','X-Small',1,slots=1,scaling=1,resume_seconds=0)
    resized=replay(history,start,end,'X-Small','Small',1,slots=1,scaling=1,resume_seconds=0)
    assert resized['p95_queue_seconds']==pytest.approx(base['p95_queue_seconds']/2)
    assert abs(resized['credits']-base['credits'])<.001
    identical=replay(history,start,end,'X-Small','X-Small',1,slots=1,scaling=1,resume_seconds=0)
    assert identical==base

def test_elasticity_uses_matched_query_hashes_and_distinguishes_assumptions():
    values=[{'query_hash':h,'warehouse_size':s,'execution_ms':ms} for h in ['a','b','c'] for s,ms in [('Small',10000),('Medium',5000)] for _ in range(3)]
    assert elasticity(values,.3)['value']==pytest.approx(1.)
    assert elasticity(values,.3)['matched_pairs']==3
    assert elasticity([], .7)['value']==.7 and 'assumption' in elasticity([],.7)['source']

def test_saved_only_routes_do_not_launch_and_duplicate_run_joins(isolated,monkeypatch):
    launches=[];monkeypatch.setattr(lab_jobs,'launch',lambda ident:launches.append(ident))
    client=TestClient(app)
    assert not client.get('/api/cost/lab?account=snwflk1&kind=forecasts').json()['available']
    assert launches==[]
    assert client.post('/api/cost/lab/jobs',json={'account':'snwflk1','kind':'forecasts'}).status_code==422
    payload={'account':'snwflk1','kind':'forecasts','refresh':True}
    first=client.post('/api/cost/lab/jobs',json=payload)
    assert first.status_code==202,first.text
    assert client.post('/api/cost/lab/jobs',json=payload).json()['id']==first.json()['id'] and len(launches)==1
    assert client.post('/api/cost/lab/jobs/'+first.json()['id']+'/stop',json={}).json()['cancel_requested']
    args=CostLabPayload(**payload).selection();lab_store.publish(args,{'available':True,'nodes':[{'engine':'test'}]})
    assert client.get('/api/cost/lab?account=snwflk1&kind=forecasts').json()['stored']
    assert len(launches)==1
    assert database.one("SELECT count(*) n FROM cost_lab_cache WHERE kind='published-forecasts'")['n']==1

def test_saved_ml_evidence_for_ai_reads_only_and_preserves_scope(isolated,monkeypatch):
    monkeypatch.setattr(forecast,'calculate',lambda *a:pytest.fail('Evidence must never fit a model'))
    args={'account':'snwflk1','kind':'forecasts','horizon':30,'tenant':'T001'}
    lab_store.publish(args,{'available':True,'nodes':[{'dimension':'account','engine':'lightgbm','forecast_total_credits':123,'points':[1]*100}]})
    value=lab_store.assessment_evidence('snwflk1')[0]
    assert value['settings']['tenant']=='T001' and value['models'][0]['forecast_total_credits']==123
    assert 'points' not in value['models'][0]

def test_replay_rejects_unsupported_multicluster_without_guessing(isolated):
    database.execute("INSERT INTO warehouses(account,name,type,size,max_clusters) VALUES('snwflk1','MULTI','STANDARD','Small',4)")
    with pytest.raises(ValueError,match='single-cluster'):simulate({'account':'snwflk1','warehouse':'MULTI'})

def test_realized_validation_compares_estimate_to_observed_per_query_cost(monkeypatch):
    from cost_agent import twin
    event=datetime(2026,6,1,tzinfo=timezone.utc)
    monkeypatch.setattr(twin,'rows',lambda *a:[{'event_name':'RESIZE','timestamp':event,'details':{'previous_size':'X-Small','target_size':'Small','previous_auto_suspend':0,'target_auto_suspend':0}}])
    def history(account,warehouse,start,end):
        return [{'query_id':str(i),'start_time':start+timedelta(seconds=i*100),'execution_ms':1000} for i in range(3)]
    monkeypatch.setattr(twin,'query_history',history)
    monkeypatch.setattr(twin,'meter',lambda a,w,start,end:100. if end<=event else 50.)
    results=twin.validate_events('snwflk1','WH',{'elasticity':.7,'concurrency':8,'resume_seconds':0,'rate_multiplier':1,'baseline_auto_suspend':0},lambda **k:None)
    assert results[0]['validated']
    assert results[0]['realized_savings_pct']==50
    assert results[0]['predicted_savings_pct']==-100
    assert results[0]['absolute_error_percentage_points']==150
