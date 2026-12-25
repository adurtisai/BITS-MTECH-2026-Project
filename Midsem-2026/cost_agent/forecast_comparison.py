"""Saved, comparable forecasts of the same collected PostgreSQL daily credits."""
import hashlib,json,math
from collections import defaultdict
from datetime import datetime,timedelta,timezone
import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from fastapi.encoders import jsonable_encoder
from shared.db import rows,one,execute,Jsonb,account_info
from shared.saved_results import freshness
from cost_agent.service import scope

VERSION='cost-forecast-comparison-v1'
MIN_NATIVE_DAYS=60  # ASTRO's history-quality policy; not Snowflake's minimum.
MAX_DIMENSION_SERIES=25

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest()

def filters_of(args):return {k:args.get(k) or None for k in ('tenant','environment','service')}

def view_key(args):return digest([VERSION,args['account'],filters_of(args)])

def load_daily(args):
    where,params,end=scope(args['account'],400,**filters_of(args))
    data=rows(f'''SELECT usage_date ds,tenant,service_type,sum(credits::numeric) credits,count(*) source_rows
        FROM daily_cost WHERE {where} GROUP BY 1,2,3 ORDER BY 1,2,3''',params)
    return data,end

def history_status(args):
    where,params,end=scope(args['account'],400,**filters_of(args))
    value=one(f'''SELECT count(*) rows,count(DISTINCT usage_date) observed_days,
        min(usage_date) first_date,max(usage_date) last_date FROM daily_cost WHERE {where}''',params)
    return jsonable_encoder({**value,'cutoff':end,'native_eligible':value['observed_days']>=MIN_NATIVE_DAYS,
        'native_policy':f'ASTRO requires {MIN_NATIVE_DAYS} observed daily points for native GBM forecasts.',
        'source':'Collected PostgreSQL daily_cost; this does not collect live Snowflake data.'})

def saved_view(args):
    saved=one('SELECT created_at,result FROM cost_forecast_views WHERE key=%s',[view_key(args)])
    if saved:return {**saved['result'],'cache':{'stored':True,'generated_at':saved['created_at'].isoformat()}}
    return {'available':False,'message':'No saved model comparison yet. Click the page Refresh button to calculate it.',
        'history':history_status(args),'series':[],'cache':{'stored':False}}

def series_inputs(data,end):
    groups=defaultdict(lambda:defaultdict(float));observations=defaultdict(set)
    for row in data:
        for dim,value in [('account','TOTAL'),('service',row['service_type'] or '(unassigned)'),('tenant',row['tenant'] or '(unassigned)')]:
            key=(dim,value);groups[key][row['ds']]+=float(row['credits']);observations[key].add(row['ds'])
    selected=[('account','TOTAL')];omitted={}
    for dim in ('service','tenant'):
        candidates=sorted([k for k in groups if k[0]==dim],key=lambda k:(-sum(groups[k].values()),k[1]))
        selected+=candidates[:MAX_DIMENSION_SERIES];omitted[dim]=max(0,len(candidates)-MAX_DIMENSION_SERIES)
    result=[]
    for key in selected:
        if not groups[key]:continue
        start=min(groups[key]);dates=[start+timedelta(days=i) for i in range((end-start).days)]
        values=[groups[key].get(d,0.) for d in dates]
        result.append({'id':'S_'+digest(key)[:24],'dimension':key[0],'value':key[1],
            'dates':dates,'values':values,'observed_days':len(observations[key]),
            'history_days':len(dates),'missing_days_filled_with_zero':len(dates)-len(observations[key])})
    return result,omitted

def features(values,date,index):
    past=np.asarray(values,dtype=float)
    return [index,date.weekday(),date.day,date.month,
        math.sin(2*math.pi*date.timetuple().tm_yday/365.25),math.cos(2*math.pi*date.timetuple().tm_yday/365.25),
        *[float(past[-lag]) for lag in (1,7,14,28)],float(past[-7:].mean()),float(past[-28:].mean())]

def gradient_forecast(y,dates,horizon):
    if len(y)<60:return {'available':False,'reason':'Local GBM requires at least 60 calendar days of training history.'}
    X=np.asarray([features(y[:i],dates[i],i) for i in range(28,len(y))]);target=np.asarray(y[28:])
    models=[]
    for loss,alpha in [('squared_error',.5),('quantile',.05),('quantile',.95)]:
        model=GradientBoostingRegressor(loss=loss,alpha=alpha,n_estimators=80,max_depth=2,
            min_samples_leaf=6,learning_rate=.06,random_state=7)
        model.fit(X,target);models.append(model)
    history=list(y);mid=[];low=[];high=[]
    for step in range(horizon):
        date=dates[-1]+timedelta(days=step+1)
        x=np.asarray([features(history,date,len(history))])
        center=max(0.,float(models[0].predict(x)[0]));q=[max(0.,float(m.predict(x)[0])) for m in models[1:]]
        mid.append(center);low.append(min(center,*q));high.append(max(center,*q));history.append(center)
    return {'available':True,'method':'Local gradient boosting (scikit-learn)','engine':'local_gbm',
        'mid':mid,'lo':low,'hi':high,'daily_prediction_interval':.9,
        'interval_basis':'Conditional 5th/95th quantiles; summed daily bounds are planning envelopes, not calibrated total-period intervals.'}

def fit_local(series,horizon,engine):
    from cost_agent.ml import fit_forecast
    y=np.asarray(series['values']);dates=series['dates']
    if len(y)<2:return {'available':False,'reason':'At least two daily observations are required.'}
    if engine=='local_gbm':return gradient_forecast(y,dates,horizon)
    mid,lo,hi,method,paths=fit_forecast(y,dates,horizon,'ml')
    # Keep the existing local method and its simulated aggregate intervals.
    return {'available':True,'engine':'local_existing','method':method,
        'mid':mid.tolist(),'lo':lo.tolist(),'hi':hi.tolist(),
        'daily_prediction_interval':.9 if paths is not None else .8,
        'interval_basis':'simulated paths' if paths is not None else 'sum of daily bounds',
        'path_totals':{name:[float(np.quantile(paths[:n].sum(axis=0),.05)),float(np.quantile(paths[:n].sum(axis=0),.95))]
            for name,n in period_lengths(dates[-1]+timedelta(days=1),horizon).items()} if paths is not None else {}}

def period_lengths(end,horizon):
    month_end=(end.replace(day=28)+timedelta(days=4)).replace(day=1)-timedelta(days=1)
    return {name:min(horizon,(limit-end).days+1) for name,limit in
        [('next_30_days',end+timedelta(days=29)),('month_end',month_end),('year_end',end.replace(month=12,day=31))]}

def describe(model,series,end,price,currency):
    if not model.get('available'):return model
    result={k:v for k,v in model.items() if k not in ('mid','lo','hi','path_totals')}
    result['series']=[{'ds':end+timedelta(days=i),'credits':float(v),'lo':float(model['lo'][i]),
        'hi':float(model['hi'][i]),'amount':float(v)*price,'amount_lo':float(model['lo'][i])*price,
        'amount_hi':float(model['hi'][i])*price} for i,v in enumerate(model['mid'])]
    for name,n in period_lengths(end,len(model['mid'])).items():
        start=end.replace(day=1) if name=='month_end' else end.replace(month=1,day=1)
        base=0. if name=='next_30_days' else sum(v for d,v in zip(series['dates'],series['values']) if d>=start)
        bounds=model.get('path_totals',{}).get(name,[sum(model['lo'][:n]),sum(model['hi'][:n])])
        credits=base+sum(model['mid'][:n]);low=base+bounds[0];high=base+bounds[1]
        result[name]={'credits':credits,'lo':low,'hi':high,'amount':credits*price,
            'amount_lo':low*price,'amount_hi':high*price,'actual_base':base,'actual_base_amount':base*price,
            'actual_history_complete':name=='next_30_days' or series['dates'][0]<=start,
            'interval_basis':model.get('interval_basis'),'currency':currency}
    return result

def model_key(series,horizon,engine):
    return digest([VERSION,engine,series['id'],series['dates'],series['values'],horizon,.9])

def cached_model(key):
    row=one('SELECT result,created_at FROM cost_forecast_cache WHERE key=%s',[key])
    return {**row['result'],'reused':True,'model_generated_at':row['created_at'].isoformat()} if row else None

def save_model(key,engine,result):
    result=jsonable_encoder(result)
    execute('INSERT INTO cost_forecast_cache(key,engine,result) VALUES(%s,%s,%s) ON CONFLICT(key) DO UPDATE SET result=excluded.result',
        [key,engine,Jsonb(result)])
    return result

def calculate(args,progress=lambda **kw:None):
    snapshot=freshness(args['account']);data,end=load_daily(args)
    if snapshot!=freshness(args['account']):raise ValueError('Collection changed while preparing forecast history. No native training was started.')
    info=account_info(args['account']);inputs,omitted=series_inputs(data,end)
    if not inputs:raise ValueError('No collected daily cost history exists for these filters.')
    horizon=max(90,(end.replace(month=12,day=31)-end).days+1)
    outputs=[];dirty=[];reused=0;local_new=0
    for index,series in enumerate(inputs):
        progress(stage='local_forecasts',series_done=index,series_total=len(inputs))
        item={k:v for k,v in series.items() if k not in ('values','dates')}
        item['first_date']=series['dates'][0];item['last_date']=series['dates'][-1]
        item['actual']=[{'ds':d,'credits':v,'amount':v*info['price']} for d,v in zip(series['dates'][-90:],series['values'][-90:])]
        for engine in ('local_existing','local_gbm'):
            key=model_key(series,horizon,engine);model=cached_model(key)
            if model:reused+=1
            else:model=save_model(key,engine,fit_local(series,horizon,engine));local_new+=1
            item[engine]=describe(model,series,end,info['price'],info['currency'])
        native_key=model_key(series,horizon,'snowflake_gbm');native=cached_model(native_key)
        if native:reused+=1;item['snowflake_gbm']=describe(native,series,end,info['price'],info['currency'])
        else:
            item['snowflake_gbm']={'available':False,'reason':'Not run. Enable native Snowflake ML and click Refresh.'}
            if series['observed_days']<MIN_NATIVE_DAYS:
                item['snowflake_gbm']['reason']=f'Below ASTRO native eligibility: {series["observed_days"]}/{MIN_NATIVE_DAYS} observed days.'
            elif args.get('include_native'):dirty.append((series,native_key,index))
        outputs.append(item)
    native_count=0;native_error=None
    if dirty:
        from cost_agent.snowflake_forecast import train_forecasts
        progress(stage='snowflake_training',native_series=len(dirty))
        try:
            native_results=train_forecasts(args,[s for s,_,_ in dirty],horizon,progress)
            for series,key,index in dirty:
                model=native_results.get(series['id'],{'available':False,'reason':'Snowflake returned no forecast for this series. Review training diagnostics.'})
                if model.get('available'):
                    model=save_model(key,'snowflake_gbm',model);native_count+=1
                outputs[index]['snowflake_gbm']=describe(model,series,end,info['price'],info['currency'])
        except Exception as exc:
            native_error=str(exc) if isinstance(exc,ValueError) else f'{type(exc).__name__}: native forecasting failed. Review scratch-schema privileges and warehouse access.'
            for _,_,index in dirty:outputs[index]['snowflake_gbm']={'available':False,'reason':native_error}
    value={'available':True,'generated_at':datetime.now(timezone.utc).isoformat(),'method_version':VERSION,
        'account':args['account'],'label':info['label'],'currency':info['currency'],'price_per_credit':info['price'],
        'snapshot':snapshot,'cutoff':end,'forecast_horizon':horizon,'filters':filters_of(args),
        'history':{'rows':sum(r['source_rows'] for r in data),'observed_days':inputs[0]['observed_days'],
            'history_days':inputs[0]['history_days'],'first_date':inputs[0]['dates'][0],'last_date':inputs[0]['dates'][-1],
            'native_eligible':inputs[0]['observed_days']>=MIN_NATIVE_DAYS},'series':outputs,'omitted_series':omitted,
        'native_error':native_error,'native_series_trained':native_count,'cached_models_reused':reused,'local_models_fitted':local_new,
        'native_execution_account':args.get('execution_account'),'native_database':args.get('database'),'native_schema':args.get('schema'),
        'newer_data_available':snapshot!=freshness(args['account']),
        'notes':['All methods use the same collected daily credit history and cutoff. The existing Holt–Winters/linear calculations remain available.',
            'History is limited to the latest 400 collected days. Missing calendar days inside each series are filled with zero and counted explicitly.',
            'Service/tenant series overlap account totals; do not add these forecasts together. Up to 25 services and 25 tenants are compared.',
            'Forecast horizon covers at least 90 days and the collection year end. The page observation window does not shorten training history.',
            'Local GBM is scikit-learn, not Snowflake ML. Native Snowflake uses SNOWFLAKE.ML.FORECAST with method=fast (GBM).',
            '90% native/GBM bounds describe daily forecasts. Summed daily bounds are planning envelopes, not calibrated total-period intervals.',
            'Month/year totals include only collected actuals. Check actual_history_complete before treating them as full calendar totals.']}
    value=jsonable_encoder(value)
    # A native failure must not replace a previously successful native result.
    previous=one('SELECT result FROM cost_forecast_views WHERE key=%s',[view_key(args)])
    if previous:
        prior={r['id']:r for r in previous['result'].get('series',[])}
        for item in value['series']:
            prior_item=prior.get(item['id'],{})
            old=prior_item.get('snowflake_gbm',{})
            if not old.get('available'):old=prior_item.get('previous_snowflake_gbm',{})
            if old.get('available') and not item['snowflake_gbm'].get('available'):
                item['previous_snowflake_gbm']={**old,'previous_snapshot':True}
    execute('INSERT INTO cost_forecast_views(key,account,result) VALUES(%s,%s,%s) ON CONFLICT(key) DO UPDATE SET created_at=now(),result=excluded.result',
        [view_key(args),args['account'],Jsonb(value)])
    progress(stage='completed',series_done=len(inputs),series_total=len(inputs),cached_models_reused=reused,native_series_trained=native_count)
    return value
