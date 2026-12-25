from datetime import date,timedelta,datetime
from contextlib import contextmanager
import json
import numpy as np
import pytest
from fastapi.testclient import TestClient
from api.main import app
from shared import db as database
from cost_agent import forecast_comparison as fc,forecast_jobs as jobs,snowflake_forecast as native
from tests.test_saved_snapshots import isolated


def data():
    start=date(2026,8,1)
    return [{'ds':start+timedelta(days=i),'tenant':tenant,'service_type':'WAREHOUSE_METERING',
        'credits':value+(i%7),'source_rows':1} for i in range(100) for tenant,value in [('T1',10.),('T2',20.)]],start+timedelta(days=100)

def model(series,horizon,engine):
    return {'available':True,'engine':engine,'method':engine,'mid':[10.]*horizon,
        'lo':[8.]*horizon,'hi':[12.]*horizon,'daily_prediction_interval':.9,'interval_basis':'daily bounds'}


def test_period_math_includes_actual_once_and_next_30_is_only_future():
    end=date(2026,12,20);dates=[date(2026,12,1)+timedelta(days=i) for i in range(19)]
    s={'dates':dates,'values':[5.]*19}
    r=fc.describe(model(s,90,'test'),s,end,3.,'USD')
    assert r['month_end']['credits']==95+12*10
    assert r['month_end']['amount']==(95+120)*3
    assert r['next_30_days']['credits']==300 and r['next_30_days']['actual_base']==0
    assert r['year_end']['credits']==215 and not r['year_end']['actual_history_complete']


def test_gbm_uses_only_past_features_and_returns_ordered_nonnegative_bounds():
    dates=[date(2026,1,1)+timedelta(days=i) for i in range(90)]
    y=[100+20*(d.weekday()<5) for d in dates]
    result=fc.gradient_forecast(y,dates,14)
    assert result['available'] and len(result['mid'])==14
    assert all(0<=l<=m<=h for l,m,h in zip(result['lo'],result['mid'],result['hi']))
    before=fc.features(y[:40],dates[40],40)
    y[40:]=[99999]*50
    assert fc.features(y[:40],dates[40],40)==before
    assert not fc.gradient_forecast(y[:20],dates[:20],14)['available']


def test_identical_histories_reuse_native_across_execution_accounts_and_only_dirty_series_retrain(isolated,monkeypatch):
    values,end=data();calls=[]
    monkeypatch.setattr(fc,'load_daily',lambda args:(values,end))
    monkeypatch.setattr(fc,'fit_local',model)
    def train(args,series,horizon,progress):
        calls.append([s['value'] for s in series])
        return {s['id']:{**model(s,horizon,'snowflake_gbm'),'source_execution_account':args['execution_account']} for s in series}
    monkeypatch.setattr(native,'train_forecasts',train)
    args={'account':'snwflk1','include_native':True,'execution_account':'live-ai','database':'SCRATCH','schema':'ML'}
    first=fc.calculate(args)
    assert first['native_series_trained']==4 and len(calls)==1
    second=fc.calculate({**args,'execution_account':'different-executor'})
    assert second['native_series_trained']==0 and len(calls)==1
    assert second['series'][0]['snowflake_gbm']['source_execution_account']=='live-ai'
    values[0]['credits']+=7
    third=fc.calculate(args)
    assert third['native_series_trained']==3 and 'T2' not in calls[-1]


def test_open_and_enqueue_never_train_and_invalid_native_destination_is_rejected(isolated,monkeypatch):
    database.execute("INSERT INTO daily_cost(account,usage_date,service_type,resource_name,credits) VALUES('snwflk1','2026-12-20','WAREHOUSE_METERING','WH',1),('snwflk1','2026-12-21','WAREHOUSE_METERING','WH',2)")
    def forbidden(*a,**kw):pytest.fail('Read-only/enqueue action trained a model')
    monkeypatch.setattr(fc,'calculate',forbidden);monkeypatch.setattr(native,'train_forecasts',forbidden)
    launches=[];monkeypatch.setattr(jobs,'launch',lambda ident:launches.append(ident))
    client=TestClient(app)
    response=client.get('/api/cost/ml/comparison?account=snwflk1')
    assert response.status_code==200 and not response.json()['available']
    assert client.post('/api/cost/ml/comparison/jobs',json={'account':'snwflk1'}).status_code==422
    result=client.post('/api/cost/ml/comparison/jobs',json={'account':'snwflk1','refresh':True})
    assert result.status_code==202,result.text
    assert len(launches)==1
    assert client.post('/api/cost/ml/comparison/jobs',json={'account':'snwflk1','refresh':True}).json()['id']==result.json()['id']
    assert client.post('/api/cost/ml/comparison/jobs',json={'account':'snwflk1','refresh':True,'include_native':True,'execution_account':'live-ai'}).status_code==422


def test_native_sql_selects_gbm_binds_rows_and_cleans_only_owned_objects(isolated,monkeypatch):
    database.execute("UPDATE accounts SET settings=settings||'{\"warehouse\":\"COMPUTE_WH\"}' WHERE id='live-ai'")
    sqls=[];inserts=[];series=[{'id':'SERIES_1','dates':[date(2026,1,1)+timedelta(days=i) for i in range(60)],'values':[10.]*60}]
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def executemany(self,sql,values):inserts.extend(values);assert '%s' in sql
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def connect(account,purpose):
        assert account=='live-ai' and purpose=='ml';yield Connection()
    def execute(connection,sql,params=None):
        sqls.append(sql)
        if 'FORECASTING_PERIODS' in sql:
            return [{'series':'"SERIES_1"','ts':datetime(2026,3,2)+timedelta(days=i),'forecast':10.,'lower_bound':8.,'upper_bound':12.} for i in range(3)]
        return []
    monkeypatch.setattr(native,'connect',connect);monkeypatch.setattr(native,'execute',execute)
    args={'execution_account':'live-ai','database':'SCRATCH','schema':'ML'}
    result=native.train_forecasts(args,series,3)
    assert result['SERIES_1']['available']
    assert len(inserts)==60 and any("'method':'fast'" in sql for sql in sqls)
    assert sum(sql.startswith('DROP ') for sql in sqls)==2
    assert all('ASTRO_ML_' in sql for sql in sqls if sql.startswith('DROP '))
    with pytest.raises(ValueError):native.identifier('PUBLIC; DROP DATABASE X')


def test_no_native_training_for_short_history_and_native_failure_preserves_local(isolated,monkeypatch):
    values,end=data();monkeypatch.setattr(fc,'load_daily',lambda args:(values,end));monkeypatch.setattr(fc,'fit_local',model)
    def fail(*args):raise ValueError('Missing forecast privileges')
    monkeypatch.setattr(native,'train_forecasts',fail)
    result=fc.calculate({'account':'snwflk1','include_native':True,'execution_account':'live-ai'})
    assert result['available'] and result['native_error']=='Missing forecast privileges'
    assert all(s['local_existing']['available'] and not s['snowflake_gbm']['available'] for s in result['series'])


def test_native_eligibility_uses_observed_dates_not_zero_filled_history(isolated,monkeypatch):
    values,end=data();values[:]=[r for i,r in enumerate(values) if i//2%3==0]
    monkeypatch.setattr(fc,'load_daily',lambda args:(values,end));monkeypatch.setattr(fc,'fit_local',model)
    monkeypatch.setattr(native,'train_forecasts',lambda *a:pytest.fail('Sparse history must not train native models'))
    result=fc.calculate({'account':'snwflk1','include_native':True})
    assert not result['history']['native_eligible']
    assert result['native_series_trained']==0 and result['history']['history_days']==100


def test_prior_native_result_survives_repeated_changed_snapshot_failures(isolated,monkeypatch):
    values,end=data();monkeypatch.setattr(fc,'load_daily',lambda args:(values,end));monkeypatch.setattr(fc,'fit_local',model)
    monkeypatch.setattr(native,'train_forecasts',lambda args,series,horizon,progress:{s['id']:model(s,horizon,'snowflake_gbm') for s in series})
    args={'account':'snwflk1','include_native':True};fc.calculate(args)
    values[0]['credits']+=7
    def fail(*a):raise ValueError('Native unavailable')
    monkeypatch.setattr(native,'train_forecasts',fail)
    for _ in range(2):
        result=fc.calculate(args)
        assert result['series'][0]['previous_snowflake_gbm']['available']
        assert not result['series'][0]['snowflake_gbm']['available']
