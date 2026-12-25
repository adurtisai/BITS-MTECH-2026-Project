from datetime import timedelta, datetime, timezone
import warnings
import numpy as np
from statsmodels.tsa.holtwinters import ExponentialSmoothing
from statsmodels.tsa.seasonal import STL
from sklearn.ensemble import IsolationForest
from sklearn.metrics import precision_recall_fscore_support,confusion_matrix,roc_auc_score,average_precision_score
from shared.db import rows,one,execute,Jsonb,account_info
from cost_agent.service import scope

def history(account,**filters):
    where,args,end=scope(account,400,**filters)
    data=rows(f'SELECT usage_date ds,sum(credits) credits FROM daily_cost WHERE {where} GROUP BY 1 ORDER BY 1',args)
    if not data:return [],np.array([]),end
    lookup={r['ds']:float(r['credits']) for r in data};dates=[data[0]['ds']+timedelta(days=i) for i in range((end-data[0]['ds']).days)]
    return dates,np.array([lookup.get(d,0) for d in dates]),end

def linear_forecast(y,dates,horizon):
    n=len(y);t=np.arange(n);dow=np.array([d.weekday() for d in dates]);X=np.column_stack([np.ones(n),t,*[(dow==d).astype(float) for d in range(6)]])
    beta=np.linalg.lstsq(X,y,rcond=None)[0];resid=y-X@beta;future=[dates[-1]+timedelta(days=k+1) for k in range(horizon)]
    F=np.array([[1,n+k,*[float(d.weekday()==i) for i in range(6)]] for k,d in enumerate(future)])
    mid=np.maximum(0,F@beta);sd=float(np.std(resid,ddof=1)) if n>1 else 0
    return mid,np.maximum(0,mid-1.28*sd),mid+1.28*sd

def fit_forecast(y,dates,horizon,mode='ml'):
    if mode=='ml' and len(y)>=21 and sum(y)>0:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            fit=ExponentialSmoothing(y[-180:],trend='add',damped_trend=True,seasonal='add',seasonal_periods=7,initialization_method='estimated').fit(optimized=True)
            pred=np.maximum(0,np.asarray(fit.forecast(horizon)))
            paths=np.maximum(0,np.asarray(fit.simulate(horizon,repetitions=500,error='add',anchor='end',random_state=np.random.RandomState(7))))
            return pred,np.quantile(paths,.05,axis=1),np.quantile(paths,.95,axis=1),'Holt-Winters',paths
    pred,lo,hi=linear_forecast(y[-90:],dates[-90:],horizon)
    return pred,lo,hi,'Linear trend with weekday seasonality',None

def forecast(account,days=90,mode='deterministic',**filters):
    dates,y,end=history(account,**filters)
    if len(y)<2:return {'available':False,'reason':'At least two days of history required','series':[]}
    horizon=max(30,days,(end.replace(month=12,day=31)-end).days+1)
    mid,lo,hi,method,paths=fit_forecast(y,dates,horizon,mode)
    result={'available':True,'method':method,'history_days':len(y),'prediction_interval':.9 if paths is not None else .8,'series':[],
        'snowflake_ml':{'enabled':False,'reason':'Local models are used. Snowflake model creation requires separately configured scratch schema.'}}
    result['series']=[{'ds':d,'credits':float(v),'kind':'actual'} for d,v in zip(dates[-90:],y[-90:])]
    result['series'] += [{'ds':end+timedelta(days=i),'credits':float(v),'lo':float(lo[i]),'hi':float(hi[i]),'kind':'forecast'} for i,v in enumerate(mid)]
    for name,limit,base in [('next_30_days',end+timedelta(days=29),0),('month_end',(end.replace(day=28)+timedelta(days=4)).replace(day=1)-timedelta(days=1),sum(v for d,v in zip(dates,y) if d>=end.replace(day=1))),('year_end',end.replace(month=12,day=31),sum(v for d,v in zip(dates,y) if d>=end.replace(month=1,day=1)))]:
        n=min(horizon,(limit-end).days+1);lower=float(np.quantile(paths[:n].sum(axis=0),.05)) if paths is not None else float(lo[:n].sum());upper=float(np.quantile(paths[:n].sum(axis=0),.95)) if paths is not None else float(hi[:n].sum())
        result[name]={'credits':float(base+mid[:n].sum()),'lo':float(base+lower),'hi':float(base+upper),'actual_base':float(base),'interval_basis':'simulated paths' if paths is not None else 'sum of daily bounds'}
    return result

def robust_z(y,i):
    b=np.array([y[i-7*k] for k in range(1,9) if i-7*k>=0])
    if len(b)<4:return None,None,None
    med=float(np.median(b));mad=float(np.median(abs(b-med)))
    if mad<=0:mad=float(np.mean(abs(b-med))*.7979)
    if mad<=0:mad=max(.05*abs(med),.01)
    return .6745*(y[i]-med)/mad,med,mad

def anomalies(account,days=30,_expand=True,**filters):
    dates,y,end=history(account,**filters);out=[];resids=None;stl_flags=set();iforest_flags=set()
    if len(y)>=28:
        resids=STL(y[-180:],period=7,robust=True).fit().resid
        med=np.median(resids);mad=max(np.median(abs(resids-med)),1e-9)
        stl_flags={len(y)-len(resids)+i for i,v in enumerate(resids) if .6745*(v-med)/mad>3.5}
        labels=IsolationForest(random_state=0,contamination='auto').fit_predict(resids.reshape(-1,1))
        iforest_flags={len(y)-len(resids)+i for i,v in enumerate(labels) if v==-1 and resids[i]>0}
    for i in range(max(0,len(y)-days),len(y)):
        z,med,mad=robust_z(y,i)
        if z is not None and z>3.5 and y[i]>=1:
            out.append({'dimension':'total','value':'TOTAL','usage_date':dates[i],'credits':float(y[i]),'baseline_median':med,'baseline_mad':mad,'robust_z':round(float(z),2),
                'excess_credits':float(y[i]-med),'engines':['robust_z'],'stl_confirmed':i in stl_flags,'isolation_forest_confirmed':i in iforest_flags})
    checked=1
    if _expand:
        for dimension,key in [('tenant','tenant'),('service_type','service')]:
            if filters.get(key):continue
            candidates=rows(f'SELECT {dimension} name,sum(credits) credits FROM daily_cost WHERE account=%s AND usage_date>=%s GROUP BY 1 ORDER BY credits DESC LIMIT 25',[account,end-timedelta(days=120)])
            for row in candidates:
                scoped={**filters,key:row['name']};child=anomalies(account,days,_expand=False,**scoped);checked+=1
                out.extend([{**r,'dimension':dimension,'value':row['name']} for r in child['anomalies']])
    out.sort(key=lambda r:(r['usage_date'],r['robust_z']),reverse=True)
    price=account_info(account)['price']
    flagged={r['usage_date'] for r in out if r['dimension']=='total'}
    return {'engine':'robust_z','method':'Same weekday over eight weeks; robust z > 3.5','anomalies':out,'series_checked':checked,'history_days':len(y),
        'daily_series':[{'ds':dates[i],'credits':float(y[i]),'amount':float(y[i])*price,'is_anomaly':dates[i] in flagged} for i in range(max(0,len(y)-days),len(y))]}

def regression_metrics(y,p,scale=None):
    y=np.asarray(y);p=np.asarray(p);e=y-p;ae=abs(e);denom=abs(y)+abs(p)
    return {'n':len(y),'mae':float(ae.mean()),'rmse':float(np.sqrt((e**2).mean())),
        'mape_pct':float((ae[y>0]/y[y>0]).mean()*100) if (y>0).any() else None,
        'smape_pct':float(np.divide(2*ae,denom,out=np.zeros_like(ae),where=denom>0).mean()*100),
        'wape_pct':float(ae.sum()/abs(y).sum()*100) if abs(y).sum() else None,
        'mase':float(ae.mean()/scale) if scale else None,'bias':float((p-y).mean())}

def metrics(account,refresh=False):
    dates,y,end=history(account)
    if not dates:return {'available':False,'reason':'No collected daily cost history.'}
    cached=one('SELECT * FROM ml_metrics_snapshot WHERE account=%s',[account])
    if not refresh and cached and cached['last_date']==dates[-1] and (datetime.now(timezone.utc)-cached['generated_at']).total_seconds()<21600:return cached['metrics']
    if len(y)<56:return {'available':False,'reason':'56 days of history required'}
    actual=[];preds={m:[] for m in ['holt_winters','seasonal_naive','linear_weekday']};folds=[];scales=[];points=[]
    for k in range(8):
        origin=len(y)-14-k*7
        if origin<42:continue
        train=y[max(0,origin-180):origin];dt=dates[max(0,origin-180):origin];target=y[origin:origin+14]
        hw,lo,hi,_,_=fit_forecast(train,dt,14,'ml');linear,_,_=linear_forecast(train,dt,14);naive=np.tile(train[-7:],2)
        actual.extend(target);scales.append(float(np.mean(abs(train[7:]-train[:-7]))))
        for name,pr in [('holt_winters',hw),('seasonal_naive',naive),('linear_weekday',linear)]:preds[name].extend(pr)
        folds.append({'fold':k+1,'origin':str(dates[origin]),**{f'{n}_mape_pct':regression_metrics(target,pr)['mape_pct'] for n,pr in [('holt_winters',hw),('seasonal_naive',naive),('linear_weekday',linear)]}})
        points.extend([{'ds':str(dates[origin+i]),'actual':float(v),'forecast':float(hw[i]),'lo':float(lo[i]),'hi':float(hi[i])} for i,v in enumerate(target)])
    scored=[];labels=[]
    for trial in range(20):
        r=np.random.default_rng(1000*trial+len(account));test=y.copy();injected=set(r.choice(np.arange(len(y)-60,len(y)),4,replace=False).tolist())
        for i in injected:test[i]*=float(r.choice([1.5,2,3,5]))
        for i in range(len(y)-60,len(y)):
            z,_,_=robust_z(test,i)
            if z is not None:scored.append(float(z));labels.append(i in injected)
    lab=np.array(labels);scores=np.array(scored);sweep=[]
    for threshold in [1.5,2,2.5,3,3.5,4,5,6,8]:
        predicted=scores>threshold;p,r,f,_=precision_recall_fscore_support(lab,predicted,average='binary',zero_division=0);tn,fp,fn,tp=confusion_matrix(lab,predicted,labels=[False,True]).ravel()
        sweep.append({'threshold':threshold,'precision':float(p),'recall':float(r),'f1':float(f),'tp':int(tp),'fp':int(fp),'tn':int(tn),'fn':int(fn)})
    data={'available':True,'generated_at':datetime.now(timezone.utc).isoformat(),'history_days':len(y),
        'forecast':{'folds':folds,'horizon_days':14,'overall':{n:regression_metrics(actual,p,float(np.mean(scales))) for n,p in preds.items()},'points':points},
        'anomaly':{'labelled_benchmark':{'trials':20,'spike_factors':[1.5,2,3,5],'threshold_sweep':sweep,'roc_auc':float(roc_auc_score(lab,scores)),'pr_auc':float(average_precision_score(lab,scores))},
            'agreement':{'reference_is_not_ground_truth':True,'notes':'STL and IsolationForest corroboration is shown per anomaly.'}},
        'snowflake_ml':{'backtested':False,'eligible':False,'reason':'Local Holt-Winters backtest; Snowflake ML is not enabled.'}}
    execute('INSERT INTO ml_metrics_snapshot VALUES(%s,now(),%s,%s) ON CONFLICT(account) DO UPDATE SET generated_at=excluded.generated_at,last_date=excluded.last_date,metrics=excluded.metrics',[account,dates[-1],Jsonb(data)])
    return data
