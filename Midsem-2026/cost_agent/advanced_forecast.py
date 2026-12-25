"""Bottom-up grouped forecasts, split conformal calibration and untouched holdout.

Leaves are disjoint (tenant, warehouse) credit buckets. Non-warehouse services
have their own bucket, so account totals never silently drop serverless spend.
"""
from collections import defaultdict
from datetime import timedelta
from functools import lru_cache
import hashlib,math,warnings
import numpy as np
from shared.db import rows,account_info,ROOT
from shared.saved_results import freshness
from cost_agent.service import scope
from cost_agent.forecast_comparison import features,digest
from cost_agent.lab_store import cached,save,VERSION
from cost_agent.ml import regression_metrics

ENGINES=('sarima','lightgbm','chronos')
CALIBRATION=28
HOLDOUT=14

@lru_cache(maxsize=1)
def chronos_signature():
    path=ROOT/'data/models/chronos-bolt-tiny'
    if not (path/'model.safetensors').is_file():raise ValueError('Chronos weights are not installed. Run scripts/setup_cost_models.py once.')
    with (path/'model.safetensors').open('rb') as f:signature=hashlib.file_digest(f,'sha256').hexdigest()
    return signature

@lru_cache(maxsize=1)
def chronos_model():
    from chronos import BaseChronosPipeline
    import torch
    torch.set_num_threads(2)
    chronos_signature()
    return BaseChronosPipeline.from_pretrained(str(ROOT/'data/models/chronos-bolt-tiny'),device_map='cpu',local_files_only=True)

def point_forecast(engine,y,dates,horizon):
    y=np.asarray(y,dtype=float)
    if not np.isfinite(y).all():raise ValueError('Forecast history contains non-finite values.')
    if np.max(np.abs(y))<1e-12:return np.zeros(horizon)
    if engine=='sarima':
        from statsmodels.tsa.statespace.sarimax import SARIMAX
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            fit=None
            for order in [(1,1,1),(1,0,0)]:
                model=SARIMAX(y[-180:],order=order,seasonal_order=(1,0,0,7),trend='c' if order[1]==0 else None,
                    enforce_stationarity=False,enforce_invertibility=False)
                for optimizer,iterations in [('lbfgs',60),('powell',100)]:
                    candidate=model.fit(disp=False,method=optimizer,maxiter=iterations)
                    if candidate.mle_retvals.get('converged',False) and np.isfinite(candidate.params).all():
                        fit=candidate;break
                if fit is not None:break
        if fit is None:raise ValueError('Neither weekly SARIMA specification converged for this series; no substitute model was used.')
        pred=np.asarray(fit.forecast(horizon))
    elif engine=='lightgbm':
        from lightgbm import LGBMRegressor
        X=np.asarray([features(y[:i],dates[i],i) for i in range(28,len(y))])
        fit=LGBMRegressor(n_estimators=100,num_leaves=7,max_depth=3,min_child_samples=7,
            learning_rate=.05,verbosity=-1,n_jobs=1,random_state=7,deterministic=True,force_col_wise=True)
        fit.fit(X,y[28:]);history=list(y);pred=[]
        for k in range(horizon):
            x=np.asarray([features(history,dates[-1]+timedelta(days=k+1),len(history))])
            value=max(0.,float(fit.booster_.predict(x,num_threads=1)[0]));pred.append(value);history.append(value)
        pred=np.asarray(pred)
    elif engine=='chronos':
        import torch
        with torch.inference_mode():
            quantiles,_=chronos_model().predict_quantiles(torch.tensor(y.copy(),dtype=torch.float32),prediction_length=horizon,quantile_levels=[.1,.5,.9])
        pred=quantiles[0,:,1].cpu().numpy().astype(float)
    else:raise ValueError('Unknown forecast engine')
    if len(pred)!=horizon or not np.isfinite(pred).all():raise ValueError(engine+' returned incomplete/non-finite predictions.')
    return np.maximum(0.,pred)

def conformal_radius(errors,coverage=.9):
    errors=np.asarray(errors,dtype=float)
    if len(errors)<math.ceil(1/(1-coverage))-1:raise ValueError('Too few calibration residuals for the requested conformal level.')
    k=min(len(errors),math.ceil((len(errors)+1)*coverage))
    return float(np.sort(np.abs(errors))[k-1])

def leaf_forecast(engine,values,dates,horizon,progress):
    signature=chronos_signature() if engine=='chronos' else engine+'-fixed-v1'
    ident=digest([VERSION,'hierarchy-leaf',signature,values,dates,horizon])
    old=cached(ident)
    if old:return {**old,'reused':True}
    y=np.asarray(values);cal_end=len(y)-HOLDOUT;train_end=cal_end-CALIBRATION
    if train_end<56:raise ValueError('At least 98 calendar days are needed for training, calibration and holdout.')
    def forward(stage,train,dt,length):
        phase_key=digest([VERSION,'forecast-phase',signature,train.tolist(),dt,length])
        previous=cached(phase_key)
        if previous:return np.asarray(previous['prediction'])
        prediction=point_forecast(engine,train,dt,length)
        save(phase_key,'forecast-phase',{'prediction':prediction.tolist(),'stage':stage})
        return prediction
    progress(stage='calibrating',engine=engine)
    # Calibration is a separate forward forecast, never in-sample residuals.
    cal=forward('calibration',y[:train_end],dates[:train_end],CALIBRATION)
    progress(stage='backtesting',engine=engine)
    test=forward('holdout',y[:cal_end],dates[:cal_end],HOLDOUT)
    progress(stage='forecasting',engine=engine)
    future=forward('future',y,dates,horizon)
    return save(ident,'hierarchy-leaf',{'calibration_prediction':cal.tolist(),'holdout_prediction':test.tolist(),
        'future':future.tolist(),'reused':False,'model_signature':signature})

def load(args):
    where,params,end=scope(args['account'],400,args.get('tenant'),args.get('environment'),args.get('service'))
    data=rows(f'''SELECT usage_date ds,coalesce(nullif(tenant,''),'UNASSIGNED') tenant,
        CASE WHEN service_type='WAREHOUSE_METERING' THEN resource_name ELSE '[NON_WAREHOUSE_SERVICES]' END warehouse,
        sum(credits::numeric) credits FROM daily_cost WHERE {where} GROUP BY 1,2,3 ORDER BY 1,2,3''',params)
    return data,end

def hierarchy(data,end):
    if not data:return [],[]
    start=min(r['ds'] for r in data);dates=[start+timedelta(days=i) for i in range((end-start).days)]
    daily=defaultdict(dict)
    for r in data:daily[(r['tenant'],r['warehouse'])][r['ds']]=float(r['credits'])
    leaves=[{'tenant':t,'warehouse':w,'observed_days':len(values),
        'values':[values.get(d,0.) for d in dates]} for (t,w),values in sorted(daily.items())]
    return dates,leaves

def reconcile(leaves,artifacts):
    """All margins sum the exact same disjoint leaves; no independent total fit."""
    nodes={}
    for leaf,result in zip(leaves,artifacts):
        for dim,value in [('account','TOTAL'),('tenant',leaf['tenant']),('warehouse',leaf['warehouse']),('leaf',leaf['tenant']+' / '+leaf['warehouse'])]:
            node=nodes.setdefault((dim,value),{'dimension':dim,'value':value,'actual':np.zeros(len(leaf['values'])),
                **{k:np.zeros(len(result[k])) for k in ('calibration_prediction','holdout_prediction','future')}})
            node['actual']+=leaf['values']
            for k in ('calibration_prediction','holdout_prediction','future'):node[k]+=result[k]
    return list(nodes.values())

def calculate(args,progress=lambda **kw:None):
    snapshot=freshness(args['account']);data,end=load(args);dates,leaves=hierarchy(data,end)
    if len(dates)<98:raise ValueError('At least 98 calendar days are required for the advanced forecast comparison (56 training + 28 calibration + 14 untouched holdout).')
    if len(leaves)>200:raise ValueError('More than 200 disjoint warehouse/tenant series. Select a tenant or service filter to bound this run; no series was silently dropped.')
    info=account_info(args['account']);h=args['horizon'];results=[];reused=0;new=0;failures=[]
    report_key=digest([VERSION,'forecast-report-v1',args,data,end,info['price'],info['currency'],chronos_signature()])
    previous=cached(report_key)
    if previous:
        count=len(leaves)*len({n['engine'] for n in previous['nodes']})
        progress(stage='reusing_saved_report',completed=len(leaves),total=len(leaves),models_reused=count,models_fitted=0)
        return {**previous,'report_reused':True,'models_reused':count,'models_fitted':0,'snapshot':snapshot,
            'newer_data_available':snapshot!=freshness(args['account'])}
    for engine in ENGINES:
        artifacts=[]
        for i,leaf in enumerate(leaves):
            progress(stage='preparing',engine=engine,completed=i,total=len(leaves),models_reused=reused,models_fitted=new)
            try:artifact=leaf_forecast(engine,leaf['values'],dates,h,progress)
            except ValueError as e:
                failures.append({'engine':engine,'series':leaf['tenant']+' / '+leaf['warehouse'],'reason':str(e)})
                break
            artifacts.append(artifact);reused+=int(artifact.get('reused',False));new+=int(not artifact.get('reused',False))
        if len(artifacts)!=len(leaves):continue  # Never publish an incomplete total as a reconciled account forecast.
        for node in reconcile(leaves,artifacts):
            actual=node.pop('actual');cal=node.pop('calibration_prediction');test=node.pop('holdout_prediction');future=node.pop('future')
            calibration_actual=actual[-HOLDOUT-CALIBRATION:-HOLDOUT];holdout_actual=actual[-HOLDOUT:]
            radius=conformal_radius(calibration_actual-cal);lo=np.maximum(0,future-radius);hi=future+radius
            coverage=float(np.mean((holdout_actual>=np.maximum(0,test-radius))&(holdout_actual<=test+radius)))
            results.append({**node,'engine':engine,'conformal_radius_credits':radius,'nominal_coverage':.9,
                'holdout_coverage':coverage,'holdout_mean_width':float(np.mean(test+radius-np.maximum(0,test-radius))),
                'coverage_status':'meets_empirical_target' if coverage>=.9 else 'undercoverage_on_holdout',
                'holdout_metrics':regression_metrics(holdout_actual,test),'forecast_total_credits':float(future.sum()),
                'forecast_total_amount':float(future.sum()*info['price']),
                'points':[{'ds':end+timedelta(days=k),'credits':float(v),'lo':float(lo[k]),'hi':float(hi[k]),'amount':float(v*info['price'])} for k,v in enumerate(future)],
                'holdout':[{'ds':dates[-HOLDOUT+k],'actual':float(v),'prediction':float(test[k]),'lo':float(max(0,test[k]-radius)),'hi':float(test[k]+radius)} for k,v in enumerate(holdout_actual)]})
    if not results:raise ValueError('No engine completed every hierarchy leaf. Check saved model checkpoints and engine errors: '+str(failures[:3]))
    report={'available':True,'report_reused':False,'account':args['account'],'currency':info['currency'],'snapshot':snapshot,'newer_data_available':snapshot!=freshness(args['account']),
        'cutoff':end,'history_days':len(dates),'horizon':h,'leaf_count':len(leaves),'nodes':results,'errors':failures,
        'leaf_metadata':[{'tenant':l['tenant'],'warehouse':l['warehouse'],'observed_days':l['observed_days'],'zero_filled_days':len(dates)-l['observed_days']} for l in leaves],
        'models_reused':reused,'models_fitted':new,'calibration_days':CALIBRATION,'holdout_days':HOLDOUT,
        'reconciliation':'Bottom-up grouped reconciliation from disjoint warehouse x tenant leaves; account = sum(tenants) = sum(warehouse buckets).',
        'notes':['Existing forecasts remain unchanged. SARIMA, LightGBM and locally pretrained Chronos are compared separately.',
            'LightGBM uses calendar month/day/weekday, annual sin/cos, lags 1/7/14/28 and rolling means. Chronos weights run locally; no cloud inference call.',
            'Point forecasts reconcile exactly. Each level is calibrated on its own aggregated errors; uncertainty bounds must not be added across nodes.',
            'Split conformal uses 28 forward calibration residuals and a separate 14-day chronological holdout. Serial dependence/distribution shift can reduce coverage; measured coverage is shown, not guaranteed.',
            'Bounds beyond the 28-day calibration horizon are extrapolated. Missing dates are zero-filled; non-warehouse service spend stays in an explicit bucket.',
            'An engine with any failed leaf is withheld entirely to preserve additive totals; successful leaf models remain checkpointed.']}
    if not failures:save(report_key,'forecast-report',report)
    return report
