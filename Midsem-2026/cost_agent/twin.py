"""Discrete-event query replay. Simulation never executes ALTER WAREHOUSE."""
import heapq,math
from collections import defaultdict
from datetime import timedelta,datetime,timezone
import numpy as np
from shared.db import rows,one,account_info
from shared.saved_results import freshness
from cost_agent.service import scope
from cost_agent.forecast_comparison import digest
from cost_agent.lab_store import VERSION,cached,save

SIZES=['X-Small','Small','Medium','Large','X-Large','2X-Large','3X-Large','4X-Large']
RATES={name:float(2**i) for i,name in enumerate(SIZES)}

def size(value):
    normal=str(value or '').upper().replace('-','').replace('_','').replace(' ','')
    aliases={'XS':'X-Small','S':'Small','M':'Medium','L':'Large','XL':'X-Large'}
    return aliases.get(normal) or next((v for v in SIZES if v.upper().replace('-','')==normal),None)

def utc(value):
    if value.tzinfo is None:return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)

def elasticity(history,assumption):
    groups=defaultdict(lambda:defaultdict(list))
    for q in history:
        s=size(q.get('warehouse_size'));duration=(q.get('execution_ms') or 0)/1000
        if q.get('query_hash') and s and duration>0 and not (q.get('local_bytes') or q.get('remote_bytes')):
            groups[q['query_hash']][s].append(duration)
    estimates=[]
    for sizes in groups.values():
        reliable=[(s,np.median(v)) for s,v in sizes.items() if len(v)>=3]
        for i,(a,da) in enumerate(reliable):
            for b,db in reliable[i+1:]:
                estimate=float(-math.log(db/da)/math.log(RATES[b]/RATES[a]))
                if math.isfinite(estimate):estimates.append(estimate)
    if len(estimates)>=3:return {'value':float(np.clip(np.median(estimates),0,1.5)),'source':'Matched query-hash median runtimes across observed warehouse sizes','matched_pairs':len(estimates)}
    return {'value':assumption,'source':'User assumption; insufficient matched queries at different observed sizes','matched_pairs':len(estimates)}

def replay(history,start,end,baseline_size,target_size,auto_suspend,slots=8,scaling=.7,resume_seconds=3.,rate_multiplier=1.):
    if baseline_size not in RATES or target_size not in RATES:raise ValueError('A supported standard warehouse size is required.')
    start=utc(start);end=utc(end);duration=(end-start).total_seconds();available=[0.]*slots;heapq.heapify(available)
    active=[];waits=[];latencies=[];examples=[];last_finish=-math.inf;resumes=0;incomplete=0
    valid=[q for q in history if q.get('start_time') and (q.get('execution_ms') or 0)>0]
    for q in sorted(valid,key=lambda q:(utc(q['start_time']),q['query_id'])):
        arrival=max(0.,(utc(q['start_time'])-start).total_seconds())
        if arrival>=duration:continue
        original=size(q.get('warehouse_size')) or baseline_size
        runtime=(q['execution_ms']/1000)*(RATES[original]/RATES[target_size])**scaling
        slot=heapq.heappop(available);begin=max(arrival,slot)
        cold=not active or (auto_suspend>0 and arrival>last_finish+auto_suspend)
        provision=resume_seconds if cold else 0.
        if cold:resumes+=1
        begin+=provision;finish=begin+runtime
        heapq.heappush(available,finish);last_finish=max(last_finish,finish)
        waits.append(max(0,begin-arrival-provision));latencies.append(begin-arrival+runtime)
        active.append((arrival if cold else begin,finish))
        incomplete+=int(finish>end.timestamp()-start.timestamp())
        if len(examples)<200:examples.append({'query_id':q['query_id'],'arrival_seconds':arrival,'execution_seconds':runtime,
            'queue_seconds':waits[-1],'provision_seconds':provision,'elapsed_seconds':latencies[-1]})
    intervals=[]
    if active and auto_suspend==0:intervals=[(0.,duration)]
    else:
        for begin,finish in sorted(active):
            if intervals and begin<=intervals[-1][1]+auto_suspend:intervals[-1]=(intervals[-1][0],max(intervals[-1][1],finish))
            else:intervals.append((begin,finish))
    billed=sum(max(0.,min(duration,a+max(60.,math.ceil(b-a+auto_suspend)))-a) for a,b in intervals)
    credits=billed/3600*RATES[target_size]*rate_multiplier
    return {'credits':credits,'billed_seconds':billed,'resumes':resumes,'queries_replayed':len(waits),'queries_without_execution':len(history)-len(valid),
        'mean_queue_seconds':float(np.mean(waits)) if waits else 0.,'p95_queue_seconds':float(np.quantile(waits,.95)) if waits else 0.,
        'p95_elapsed_seconds':float(np.quantile(latencies,.95)) if latencies else 0.,'queries_finishing_after_window':incomplete,'sample_queries':examples}

def query_history(account,warehouse,start,end):
    values=rows('''SELECT query_id,query_hash,start_time,end_time,execution_ms,queued_ms,provisioning_ms,attributed_credits,
        local_bytes,remote_bytes,warehouse_size FROM queries WHERE account=%s AND warehouse_name=%s
        AND start_time>=%s AND start_time<%s ORDER BY start_time,query_id LIMIT 100001''',[account,warehouse,start,end])
    if len(values)>100000:raise ValueError('This warehouse has over 100,000 queries in the window. Select fewer days; partial replays are not published.')
    return values

def meter(account,warehouse,start,end):
    return float(one('''SELECT coalesce(sum(compute_credits),0) credits FROM daily_cost
        WHERE account=%s AND resource_name=%s AND service_type='WAREHOUSE_METERING' AND usage_date>=%s AND usage_date<%s''',
        [account,warehouse,start.date(),end.date()])['credits'])

def validate_events(account,warehouse,args,progress):
    events=rows('SELECT * FROM warehouse_events WHERE account=%s AND warehouse_name=%s ORDER BY timestamp DESC LIMIT 10',[account,warehouse]);result=[]
    for e in events:
        progress(stage='validating_realized_savings')
        details=e['details'] or {};event_time=utc(e['timestamp']);boundary=event_time.replace(hour=0,minute=0,second=0,microsecond=0)
        # Full days exclude the mixed-configuration event date.
        before_start=boundary-timedelta(days=14);after_start=boundary+timedelta(days=1);after_end=after_start+timedelta(days=14)
        before=query_history(account,warehouse,before_start,boundary);after=query_history(account,warehouse,after_start,after_end)
        old_size=size(details.get('previous_size'));new_size=size(details.get('target_size') or details.get('size'))
        old_suspend=details.get('previous_auto_suspend');new_suspend=details.get('target_auto_suspend')
        old_sizes={size(q.get('warehouse_size')) for q in before if size(q.get('warehouse_size'))};new_sizes={size(q.get('warehouse_size')) for q in after if size(q.get('warehouse_size'))}
        old_size=old_size or (next(iter(old_sizes)) if len(old_sizes)==1 else None)
        new_size=new_size or (next(iter(new_sizes)) if len(new_sizes)==1 else None)
        record={'event':e['event_name'],'timestamp':event_time,'validated':False,'before_queries':len(before),'after_queries':len(after)}
        if not before or not after or not old_size or not new_size or (old_size==new_size and (old_suspend is None or new_suspend is None)):
            record['reason']='Requires before/after query evidence and a known size or auto-suspend change. Adaptive/Gen2 conversion percentages are not comparable to a standard-size replay.'
            result.append(record);continue
        old_suspend=old_suspend if old_suspend is not None else args['baseline_auto_suspend']
        new_suspend=new_suspend if new_suspend is not None else old_suspend
        before_credits=meter(account,warehouse,before_start,boundary);after_credits=meter(account,warehouse,after_start,after_end)
        if before_credits<=0 or after_credits<=0:
            record['reason']='Comparable pre/post compute metering is missing.';result.append(record);continue
        scaling=elasticity(before,args['elasticity'])['value']
        original=replay(before,before_start,boundary,old_size,old_size,old_suspend,args['concurrency'],scaling,args['resume_seconds'],args['rate_multiplier'])
        alternate=replay(before,before_start,boundary,old_size,new_size,new_suspend,args['concurrency'],scaling,args['resume_seconds'],args['rate_multiplier'])
        predicted=1-alternate['credits']/original['credits'] if original['credits'] else 0.
        observed=1-(after_credits/len(after))/(before_credits/len(before))
        record.update({'validated':True,'predicted_savings_pct':100*predicted,'realized_savings_pct':100*observed,
            'absolute_error_percentage_points':100*abs(predicted-observed),'before_credits_per_query':before_credits/len(before),
            'after_credits_per_query':after_credits/len(after),'basis':'Replayed pre-change workload versus observed pre/post metered credits per query; workload/cache changes remain confounders.'})
        result.append(record)
    return result

def calculate(args,progress=lambda **kw:None):
    info=account_info(args['account']);w=one('SELECT * FROM warehouses WHERE account=%s AND name=%s',[args['account'],args['warehouse']])
    if not w:raise ValueError('Warehouse not found in the selected data account.')
    if w['type']!='STANDARD' or (w.get('max_clusters') or 1)>1:raise ValueError('Replay currently supports single-cluster STANDARD warehouses; adaptive, Snowpark and multi-cluster billing require other capacity models.')
    current=size(w['size']);target=size(args['target_size'])
    if not current or not target:raise ValueError('Unsupported warehouse size.')
    _,_,cutoff=scope(args['account'],args['days']);end=datetime.combine(cutoff,datetime.min.time(),timezone.utc);start=end-timedelta(days=args['days'])
    snapshot=freshness(args['account']);history=query_history(args['account'],w['name'],start,end)
    if not history:raise ValueError('No collected queries for this warehouse and window.')
    if not any((q.get('execution_ms') or 0)>0 for q in history):raise ValueError('Query execution durations are unavailable; no replay estimate can be made.')
    old_suspend=w['auto_suspend'] or 0;scaled=elasticity(history,args['elasticity']);actual=meter(args['account'],w['name'],start,end)
    signature=digest([VERSION,'twin',args,history,w,actual,snapshot])
    previous=cached(signature)
    if previous:return {**previous,'reused':True}
    progress(stage='replaying_baseline',queries=len(history));baseline=replay(history,start,end,current,current,old_suspend,args['concurrency'],scaled['value'],args['resume_seconds'],args['rate_multiplier'])
    progress(stage='replaying_scenario');scenario=replay(history,start,end,current,target,args['auto_suspend'],args['concurrency'],scaled['value'],args['resume_seconds'],args['rate_multiplier'])
    sensitivity=[]
    for exponent in sorted({.3,.7,1.,round(scaled['value'],3)}):
        progress(stage='sensitivity',elasticity=exponent)
        estimate=replay(history,start,end,current,target,args['auto_suspend'],args['concurrency'],exponent,args['resume_seconds'],args['rate_multiplier'])
        sensitivity.append({'elasticity':exponent,'credits':estimate['credits'],'savings_credits':baseline['credits']-estimate['credits'],'p95_queue_seconds':estimate['p95_queue_seconds']})
    validation=validate_events(args['account'],w['name'],{**args,'baseline_auto_suspend':old_suspend},progress)
    valid=[v for v in validation if v['validated']]
    savings=baseline['credits']-scenario['credits']
    baseline_error=100*(baseline['credits']-actual)/actual if actual else None
    result={'available':True,'reused':False,'account':args['account'],'warehouse':w['name'],'from_size':current,'to_size':target,
        'from_auto_suspend':old_suspend,'to_auto_suspend':args['auto_suspend'],'window_start':start,'window_end':end,'currency':info['currency'],
        'snapshot':snapshot,'elasticity':scaled,'baseline':baseline,'scenario':scenario,'savings_credits':savings,'savings_amount':savings*info['price'],
        'savings_pct':100*savings/baseline['credits'] if baseline['credits'] else None,'observed_metered_compute_credits':actual,
        'baseline_error_pct':baseline_error,
        'replay_quality':'baseline_mismatch' if baseline_error is not None and abs(baseline_error)>20 else 'needs_realized_validation' if not valid else 'has_comparable_event_evidence',
        'observed_mean_queue_seconds':float(np.mean([(q.get('queued_ms') or 0)/1000 for q in history])),
        'sensitivity':sensitivity,'validation':validation,'validation_mae_percentage_points':float(np.mean([v['absolute_error_percentage_points'] for v in valid])) if valid else None,
        'validated_events':len(valid),'size_observations_missing':sum(not size(q.get('warehouse_size')) for q in history),
        'settings':args,'notes':['FCFS discrete-event replay: fixed concurrency slots, measured query arrivals/execution durations, size-dependent runtimes, idle suspend/resume sessions, per-second credits with a 60-second resume minimum.',
            'Size-rate table is nominal standard Gen1 credits/hour; rate multiplier is explicit for your warehouse generation/contract. No configuration change is executed.',
            'Runtime elasticity is estimated from repeated query hashes at different observed sizes when possible, otherwise uses your stated assumption. Sensitivity is shown.',
            'Missing historical query sizes use the current warehouse size. Query-history truncation, data cache, compilation, spills, locks, QAS, concurrency-slot policies and workload changes can make estimates inaccurate.',
            'Baseline error against actual metering is shown without forcing a fit. Savings compare two simulations; they are not guaranteed savings.',
            'Realized savings validation excludes the event day and compares pre/post credits per query. Without known setting changes and comparable history it reports not validated, never a fabricated accuracy score.']}
    return save(signature,'twin-replay',result)
