"""Held-out detector benchmark, actual-score Shapley explanations, cost attribution."""
from datetime import timedelta,datetime,timezone
import math,warnings
import numpy as np
from sklearn.neighbors import LocalOutlierFactor
from sklearn.ensemble import IsolationForest
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import RobustScaler
from sklearn.metrics import precision_recall_fscore_support,confusion_matrix,roc_auc_score,average_precision_score
from shared.db import rows,one,account_info
from cost_agent.service import scope
from cost_agent.lab_store import key,cached,save,VERSION
from cost_agent.forecast_comparison import digest
from shared.saved_results import freshness
from data_foundation.anomaly_benchmark import FEATURES,feature_vector

DETECTORS=('robust_z','isolation_forest','lof','autoencoder')

def fit_detector(name,train,normal_validation):
    scaler=RobustScaler().fit(train);x=scaler.transform(train)
    if name=='robust_z':
        # Weekday ratio in raw feature space; larger values indicate cost spikes.
        base=float(np.median(train[:,1]));scale=max(float(np.median(abs(train[:,1]-base))),.01)
        score=lambda a:.6745*(np.asarray(a)[:,1]-base)/scale
    elif name=='lof':
        model=LocalOutlierFactor(n_neighbors=min(20,len(x)-1),novelty=True,n_jobs=1).fit(x)
        score=lambda a:-model.score_samples(scaler.transform(a))
    elif name=='autoencoder':
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            model=MLPRegressor(hidden_layer_sizes=(12,3,12),activation='tanh',max_iter=500,random_state=7,
                alpha=.01,early_stopping=False).fit(x,x)
        def score(a):
            z=scaler.transform(a);return np.mean((z-model.predict(z))**2,axis=1)
    elif name=='isolation_forest':
        model=IsolationForest(n_estimators=100,random_state=7,n_jobs=1).fit(x)
        score=lambda a:-model.score_samples(scaler.transform(a))
    else:raise ValueError('Unknown anomaly detector')
    scores=score(normal_validation)
    # Validation observations are out of fit, particularly important for LOF novelty.
    threshold=float(np.quantile(scores,.98,method='higher'))
    return score,threshold

def classification_metrics(labels,scores,threshold):
    labels=np.asarray(labels,dtype=bool);scores=np.asarray(scores);pred=scores>threshold
    p,r,f,_=precision_recall_fscore_support(labels,pred,average='binary',zero_division=0)
    tn,fp,fn,tp=confusion_matrix(labels,pred,labels=[False,True]).ravel()
    return {'precision':float(p),'recall':float(r),'f1':float(f),'false_positive_rate':float(fp/(fp+tn)) if fp+tn else None,
        'roc_auc':float(roc_auc_score(labels,scores)) if len(set(labels))==2 else None,
        'pr_auc':float(average_precision_score(labels,scores)) if labels.any() else None,
        'tp':int(tp),'fp':int(fp),'tn':int(tn),'fn':int(fn),'threshold':threshold,'samples':len(labels)}

def exact_shap(score,x,background):
    """Exact interventional SHAP for eight inputs; explains the detector itself.

    v(S)=mean_background f(x_S, background_notS). No surrogate or fake SHAP.
    Values are in each detector's score units, not credits and not causal effects.
    """
    x=np.asarray(x);background=np.asarray(background);n=len(x);m=len(background)
    masks=np.array([[(s>>j)&1 for j in range(n)] for s in range(1<<n)],dtype=bool)
    coalitions=np.where(masks[:,None,:],x[None,None,:],background[None,:,:])
    values=score(coalitions.reshape(-1,n)).reshape(1<<n,m).mean(axis=1);phi=np.zeros(n)
    for j in range(n):
        for s in range(1<<n):
            if s&(1<<j):continue
            size=s.bit_count();weight=1/(n*math.comb(n-1,size))
            phi[j]+=weight*(values[s|(1<<j)]-values[s])
    return {'method':'Exact interventional SHAP, actual detector score','base_value':float(values[0]),
        'score':float(values[-1]),'sum_shap':float(phi.sum()),'additivity_error':float(abs(values[0]+phi.sum()-values[-1])),
        'features':[{'feature':FEATURES[j],'value':float(x[j]),'shap':float(phi[j])} for j in np.argsort(-abs(phi))]}

def benchmark(reference='snwflk1',progress=lambda **kw:None):
    if reference not in ('snwflk1','snwflk2','snwflk3'):raise ValueError('Select one of the three labelled reference benchmarks.')
    version=one('SELECT version FROM ml_anomaly_benchmark WHERE account=%s ORDER BY created_at DESC,version DESC LIMIT 1',[reference]).get('version')
    if not version:return {'available':False,'reason':'No labelled benchmark. Generate it in the separate data-generator tool.'}
    ident=digest([VERSION,'detector-benchmark',reference,version]);old=cached(ident)
    if old:return {**old,'reused':True}
    data=rows('SELECT split,features,label,scenario FROM ml_anomaly_benchmark WHERE account=%s AND version=%s ORDER BY usage_date,sample_id',[reference,version])
    train=np.asarray([r['features'] for r in data if r['split']=='train' and not r['label']]);validation=np.asarray([r['features'] for r in data if r['split']=='validation' and not r['label']])
    test=[r for r in data if r['split']=='test'];X=np.asarray([r['features'] for r in test]);labels=[r['label'] for r in test];result=[];by_scenario=[]
    for detector in DETECTORS:
        progress(stage='benchmark',detector=detector)
        score,threshold=fit_detector(detector,train,validation);scores=score(X)
        result.append({'detector':detector,**classification_metrics(labels,scores,threshold)})
        for scenario in sorted({r['scenario'] for r in test if r['label']}):
            indexes=[i for i,r in enumerate(test) if r['scenario']==scenario]
            by_scenario.append({'detector':detector,'scenario':scenario,'samples':len(indexes),'recall':float(np.mean(scores[indexes]>threshold))})
    return save(ident,'detector-benchmark',{'available':True,'reference_account':reference,'version':version,'reused':False,
        'metrics':result,'by_scenario':by_scenario,'train_normal_rows':len(train),'validation_normal_rows':len(validation),'test_rows':len(test),
        'method':'Chronological normal-only training; thresholds fixed from separate normal validation (98th percentile); test labels used only for final scoring.',
        'notes':'Synthetic labelled performance is not evidence of accuracy on live account anomalies.'})

def load_history(args):
    where,params,end=scope(args['account'],400,args.get('tenant'),args.get('environment'),args.get('service'))
    cost=rows(f'SELECT usage_date ds,sum(credits::numeric) credits FROM daily_cost WHERE {where} GROUP BY 1 ORDER BY 1',params)
    q=rows('''SELECT (q.start_time AT TIME ZONE 'UTC')::date ds,count(*) queries,
        sum(coalesce(execution_ms,0))/1000 execution,sum(coalesce(queued_ms,0))/1000 queue,
        sum(coalesce(local_bytes,0)+coalesce(remote_bytes,0))/power(1024,3) spill,count(DISTINCT warehouse_name) warehouses
        FROM queries q LEFT JOIN warehouses w ON w.account=q.account AND w.name=q.warehouse_name
        WHERE q.account=%s AND q.start_time>=%s AND q.start_time<%s
        AND (%s::text IS NULL OR w.tenant=%s) AND (%s::text IS NULL OR w.environment=%s) GROUP BY 1''',
        [args['account'],end-timedelta(days=400),end,args.get('tenant'),args.get('tenant'),args.get('environment'),args.get('environment')])
    if args.get('service') and args['service']!='WAREHOUSE_METERING':q=[]
    lookup={r['ds']:r for r in q};first_query_date=min(lookup) if lookup else None;dates=[];vectors=[];values=[]
    for i,r in enumerate(cost):
        if i<28:continue
        # Absent old query coverage is unknown, not a historical zero workload.
        if first_query_date and r['ds']<first_query_date:continue
        previous=[float(p['credits']) for p in cost[:i] if 0<(r['ds']-p['ds']).days<=56 and p['ds'].weekday()==r['ds'].weekday()]
        if len(previous)<4:continue
        v=float(r['credits']);baseline=float(np.median(previous));query=lookup.get(r['ds'],{})
        vectors.append(feature_vector(v,baseline,float(cost[i-1]['credits']),query.get('queries',0),query.get('execution',0) or 0,
            query.get('queue',0) or 0,query.get('spill',0) or 0,query.get('warehouses',0)))
        dates.append(r['ds']);values.append(v)
    return dates,np.asarray(vectors),values,end

def attribution(account,day,credits,args):
    start=datetime.combine(day,datetime.min.time(),timezone.utc);end=start+timedelta(days=1)
    # Credits are existing per-query attribution. They do not cover idle/serverless cost.
    common='''FROM queries q LEFT JOIN warehouses w ON w.account=q.account AND w.name=q.warehouse_name
        WHERE q.account=%s AND q.start_time>=%s AND q.start_time<%s
        AND (%s::text IS NULL OR w.tenant=%s) AND (%s::text IS NULL OR w.environment=%s)'''
    values=[account,start,end,args.get('tenant'),args.get('tenant'),args.get('environment'),args.get('environment')]
    if args.get('service') and args['service']!='WAREHOUSE_METERING':
        return {'warehouses':[],'users':[],'queries':[],'attributed_credits':0,'metered_credits':credits,
            'unattributed_or_nonquery_credits':credits,'basis':'Selected serverless/service cost is not attributed to warehouse query history.'}
    result={}
    for name,col in [('warehouses','q.warehouse_name'),('users','q.user_name'),('queries','q.query_id')]:
        current=rows(f'''SELECT {col} object,coalesce(sum(q.attributed_credits),0) attributed_credits,
            count(*) queries,sum(coalesce(q.queued_ms,0))/1000 queued_seconds,
            sum(coalesce(q.local_bytes,0)+coalesce(q.remote_bytes,0))/power(1024,3) spill_gb {common}
            GROUP BY 1 ORDER BY attributed_credits DESC LIMIT 100''',values)
        if name!='queries':
            past=rows(f'''SELECT {col} object,coalesce(sum(q.attributed_credits),0)/4 baseline_credits {common}
                AND extract(isodow FROM q.start_time AT TIME ZONE 'UTC')=%s GROUP BY 1''',
                [account,start-timedelta(days=28),start,args.get('tenant'),args.get('tenant'),args.get('environment'),args.get('environment'),day.isoweekday()])
            baseline={r['object']:r['baseline_credits'] for r in past}
            for r in current:r.update({'baseline_credits':baseline.get(r['object'],0),'excess_attributed_credits':r['attributed_credits']-baseline.get(r['object'],0)})
            current.sort(key=lambda r:r['excess_attributed_credits'],reverse=True)
        result[name]=current[:5]
    attributed=one('SELECT coalesce(sum(q.attributed_credits),0) credits '+common,values)['credits']
    result.update({'attributed_credits':attributed,'metered_credits':credits,'unattributed_or_nonquery_credits':max(0,credits-attributed),
        'attribution_exceeds_metering':attributed>credits,'basis':'Users/warehouses ranked by increase over the previous four same weekdays; query IDs ranked by observed credits. Baseline assumes query collection covers those dates. Contributor lists overlap; this is evidence, not proof of causality.'})
    return result

def calculate(args,progress=lambda **kw:None):
    snapshot=freshness(args['account']);dates,X,credits,end=load_history(args)
    if len(X)<60:raise ValueError('At least 60 aligned feature days plus earlier weekday-baseline history are needed. Query features are restricted to dates with query-history coverage; older missing history is not treated as zero.')
    # Freeze training/calibration before the displayed window whenever enough history exists.
    display=max(0,len(X)-args['days']);train_end=min(int(len(X)*.6),max(36,display-14));cal_end=min(display,max(train_end+14,int(len(X)*.8)))
    if cal_end<=train_end or display<cal_end:raise ValueError('The selected window leaves too little prior history. Choose a shorter anomaly window.')
    train=X[:train_end];validation=X[train_end:cal_end];background=train[np.linspace(0,len(train)-1,min(8,len(train))).astype(int)]
    benchmark_version=one('SELECT version FROM ml_anomaly_benchmark WHERE account=%s ORDER BY created_at DESC,version DESC LIMIT 1',[args.get('benchmark_account','snwflk1')]).get('version')
    report_key=digest([VERSION,'anomaly-report',args,dates,X.tolist(),snapshot,benchmark_version])
    old=cached(report_key)
    if old:return {**old,'reused':True}
    detectors={};thresholds={};scores={}
    for name in DETECTORS:
        progress(stage='fitting_detectors',detector=name)
        score,threshold=fit_detector(name,train,validation);detectors[name]=score;thresholds[name]=threshold;scores[name]=score(X[display:])
    flags=[];daily=[]
    for i in range(display,len(X)):
        triggered=[name for name in DETECTORS if scores[name][i-display]>thresholds[name]]
        flagged=len(triggered)>=2 or 'robust_z' in triggered
        daily.append({'ds':dates[i],'credits':credits[i],'detectors':len(triggered),'flag':flagged})
        if not flagged:continue
        progress(stage='explaining_flags',completed=len(flags),date=dates[i].isoformat())
        ident=digest([VERSION,'shap-attribution',args['account'],dates[i],X[i].tolist(),train.tolist(),validation.tolist(),snapshot,args.get('tenant'),args.get('environment')])
        explanation=cached(ident)
        if not explanation:
            explanation={'explanations':{name:exact_shap(detectors[name],X[i],background) for name in triggered},
                'attribution':attribution(args['account'],dates[i],credits[i],args)}
            save(ident,'shap-attribution',explanation)
        flags.append({'date':dates[i],'credits':credits[i],'triggered':triggered,
            'scores':{name:float(scores[name][i-display]) for name in DETECTORS},**explanation})
    return save(report_key,'anomaly-report',{'available':True,'reused':False,'account':args['account'],'snapshot':snapshot,'newer_data_available':snapshot!=freshness(args['account']),
        'flags':flags,'daily':daily,'thresholds':thresholds,'features':FEATURES,'training_rows':len(train),'calibration_rows':len(validation),
        'benchmark':benchmark(args.get('benchmark_account','snwflk1'),progress),
        'notes':['Live detectors fit only earlier collected history; 98th-percentile thresholds use a subsequent calibration slice, before the displayed days.',
            'A flag requires two detectors, or the robust weekday spike detector. Every triggering detector receives exact SHAP in its own anomaly-score units.',
            'SHAP explains model sensitivity against an earlier-history background; it does not establish a causal root cause.',
            'Root-cause drill-down ranks measured attributed query credits. Idle/serverless/unattributed spend is shown separately.',
            'The labelled reference benchmark is separate from operational history. Live anomalies do not have known truth labels.']})
