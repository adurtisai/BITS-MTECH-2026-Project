from datetime import datetime,timedelta,timezone
from collections import defaultdict
from shared.db import rows,one,anchor,account_info
from data_foundation.universe import AUTH_HINTS

AREAS=['performance','pipelines','replication','access','warehouses','workload']
def end_time(account):
    info=account_info(account)
    return datetime.combine(anchor(),datetime.min.time(),timezone.utc) if info['source']=='reference' else info.get('last_sync') or datetime.now(timezone.utc)
def finding(kind,severity,obj,text,action,**extra):
    if str(obj).startswith('COMPUTE_SERVICE_WH_'):severity='low'
    return {'type':kind,'severity':severity,'object':obj,'finding':text,'action':action,**extra}
def pack(kpis,findings,**extra):
    findings.sort(key=lambda f:({'high':0,'medium':1,'low':2,'info':3}[f['severity']],f['object']))
    return {'kpis':kpis,'findings':findings,'high':sum(f['severity']=='high' for f in findings),'medium':sum(f['severity']=='medium' for f in findings),**extra}

def performance(account,days=7):
    end=end_time(account);start=end-timedelta(days=days);f=[]
    wh=rows('''SELECT warehouse_name,count(*) queries,sum(local_bytes)/power(1024,3) local_gb,
        sum(remote_bytes)/power(1024,3) remote_gb,sum(queued_ms)/1000 queued_s,count(*) FILTER(WHERE queued_ms>0) queued_queries,
        sum(provisioning_ms)/1000 provisioning_s,count(*) FILTER(WHERE execution_status<>'SUCCESS') failed_queries,
        max(elapsed_ms)/60000 max_min,avg(elapsed_ms)/1000 avg_s FROM queries WHERE account=%s AND start_time>=%s AND start_time<%s GROUP BY 1 ORDER BY remote_gb DESC''',[account,start,end])
    for w in wh:
        obj=w['warehouse_name']
        if w['remote_gb']>0:f.append(finding('REMOTE_SPILL','high',obj,f'{w["remote_gb"]:.2f} GB spilled remotely.','Inspect query profiles, joins, and partition filters.'))
        elif w['local_gb']>=10:f.append(finding('LOCAL_SPILL','medium',obj,f'{w["local_gb"]:.2f} GB spilled locally.','Review memory-intensive query plans.'))
        if w['queued_s']>=60:f.append(finding('QUEUEING','medium',obj,f'{w["queued_s"]:.0f} seconds queued.','Review concurrency and workload schedules.'))
    shapes=rows('''SELECT query_hash,count(*) queries,avg(elapsed_ms)/1000 avg_s,
        avg(100.0*partitions_scanned/nullif(partitions_total,0)) pct_scanned,max(query_text) query_text FROM queries WHERE account=%s AND start_time>=%s AND start_time<%s GROUP BY 1 ORDER BY avg_s DESC LIMIT 10''',[account,start,end])
    for s in shapes:
        if (s['pct_scanned'] or 0)>=80 and s['avg_s']>=30:f.append(finding('POOR_PRUNING','medium',s['query_hash'],f'{s["pct_scanned"]:.1f}% partitions scanned; {s["avg_s"]:.1f}s average.','Filter on partition columns and inspect clustering.'))
    errors=rows('''SELECT error_code,max(error_message) message,count(*) n FROM queries WHERE account=%s AND start_time>=%s AND start_time<%s AND execution_status<>'SUCCESS' GROUP BY 1 ORDER BY n DESC LIMIT 5''',[account,start,end])
    for e in errors:
        if e['n']>=20:f.append(finding('REPEATED_QUERY_ERROR','low',e['error_code'],f'{e["n"]} failures: {e["message"]}','Review failing query IDs and object grants.'))
    return pack({'queries':sum(w['queries'] for w in wh),'failed_queries':sum(w['failed_queries'] for w in wh),'remote_spill_gb':sum(w['remote_gb'] for w in wh),'local_spill_gb':sum(w['local_gb'] for w in wh),'queued_seconds':sum(w['queued_s'] for w in wh)},f,warehouses=wh,query_shapes=shapes,errors=errors)

def pipelines(account,days=7):
    end=end_time(account);start=end-timedelta(days=days);f=[]
    data=rows('''SELECT name,kind,is_system,count(*) runs,count(*) FILTER(WHERE state IN ('FAILED','UPSTREAM_FAILED','FAILED_AND_AUTO_SUSPENDED')) failures,
        count(*) FILTER(WHERE state='SUCCEEDED') successes,(array_agg(state ORDER BY occurred_at DESC))[1] last_state,
        max(error_message) error_message,bool_or(auto_suspended) auto_suspended,max(occurred_at) last_run
        FROM pipelines WHERE account=%s AND occurred_at>=%s AND occurred_at<%s GROUP BY 1,2,3 ORDER BY failures DESC''',[account,start,end])
    for p in data:
        if not p['failures']:continue
        kind=p['kind'];latest=p['last_state'] in ['FAILED','UPSTREAM_FAILED','FAILED_AND_AUTO_SUSPENDED']
        typ=('TASK_FAILING_NOW' if latest else 'TASK_INTERMITTENT') if kind=='TASK' else ('LOAD_ERRORS' if kind=='LOAD' else 'DT_REFRESH_FAILED')
        sev='low' if p['is_system'] else ('high' if latest or kind=='LOAD' and '.' in p['name'] else 'medium')
        f.append(finding(typ,sev,p['name'],f'{p["failures"]}/{p["runs"]} runs failed; latest {p["last_state"]}. {p["error_message"] or ""}',
            'Inspect the source data and failure details; resume suspended tasks only after correcting the cause.',is_system=p['is_system']))
    runs=sum(p['runs'] for p in data if not p['is_system']);success=sum(p['successes'] for p in data if not p['is_system'])
    return pack({'runs':runs,'failures':sum(p['failures'] for p in data if not p['is_system']),'success_pct':100*success/runs if runs else None,
        'failing_tasks':sum(p['failures']>0 and p['kind']=='TASK' and not p['is_system'] for p in data),'failing_loads':sum(p['failures']>0 and p['kind']=='LOAD' for p in data),'failing_dynamic_tables':sum(p['failures']>0 and p['kind']=='DYNAMIC_TABLE' for p in data)},f,items=data)

def rpo_assurance(refreshes,start,end,target_min=60):
    complete=sorted([r for r in refreshes if r['state']=='COMPLETED' and r['snapshot_time']],key=lambda r:r['end_time'])
    if not complete:return {'current_rpo_min':None,'worst_rpo_min':None,'p95_rpo_min':None,'rpo_assurance_pct':None,'rpo_breach_min':None,'rpo_observed_pct':0}
    import numpy as np
    covered=breach=0.;peaks=[]
    for i,r in enumerate(complete):
        lo=max(start,r['end_time']);hi=min(end,complete[i+1]['end_time'] if i+1<len(complete) else end)
        if hi<=lo:continue
        snap=r['snapshot_time'];covered+=(hi-lo).total_seconds();breach+=max(0,(hi-max(lo,snap+timedelta(minutes=target_min))).total_seconds());peaks.append((hi-snap).total_seconds()/60)
    return {'current_rpo_min':round((end-complete[-1]['snapshot_time']).total_seconds()/60,2),
        'worst_rpo_min':max(peaks) if peaks else None,'p95_rpo_min':float(np.percentile(peaks,95)) if peaks else None,
        'rpo_assurance_pct':round(100*(1-breach/covered),2) if covered else None,'rpo_breach_min':round(breach/60,2),
        'rpo_observed_pct':round(min(100,100*covered/max(1,(end-start).total_seconds())),1)}

def replication(account,days=7):
    end=end_time(account);start=end-timedelta(days=days);f=[];items=[]
    groups=rows('SELECT * FROM replication_groups WHERE account=%s',[account])
    for g in groups:
        refresh=rows('SELECT * FROM refreshes WHERE account=%s AND group_name=%s AND end_time>=%s AND end_time<%s ORDER BY end_time',[account,g['name'],start-timedelta(days=1),end])
        rpo=rpo_assurance(refresh,start,end);fails=sum(r['state']=='FAILED' and r['end_time']>=start for r in refresh)
        row={**g,**rpo,'failed_refreshes':fails,'refreshes':sum(r['end_time']>=start for r in refresh)};items.append(row)
        def add(t,s,txt,action):f.append(finding(t,s,g['name'],txt,action))
        if g['is_primary'] and not g['schedule']:add('NO_SCHEDULE','medium','Primary group has no refresh schedule.','Review the required recovery point and configure an appropriate schedule.')
        if not g['is_primary'] and g['secondary_state']!='STARTED':add('SECONDARY_SUSPENDED','high','Secondary refresh is suspended.','Inspect refresh errors before resuming the secondary.')
        if not refresh:add('STALE_GROUP','medium','No observed refreshes in this window.','Check monitoring privileges and replication state.')
        elif not g['is_primary']:
            if (rpo['current_rpo_min'] or 0)>60:add('RPO_BREACH','high',f'Current recovery point is {rpo["current_rpo_min"]:.1f} minutes; target 60.','Inspect refresh progress and upstream snapshot availability.')
            assurance=rpo['rpo_assurance_pct']
            if assurance is not None and assurance<99:add('RPO_ASSURANCE','high' if assurance<90 else 'medium',f'RPO assurance is {assurance:.2f}%; target 99%.','Review refresh cadence and failure causes.')
        if fails:add('REFRESH_FAILED','high',f'{fails} failed refreshes.','Inspect replication refresh error history.')
    databases=rows('SELECT * FROM replication_databases WHERE account=%s',[account])
    for d in databases:
        if d['is_primary'] and not d['has_secondary']:
            f.append(finding('NO_SECONDARY','medium',d['name'],'Primary database has no secondary replica.','Review disaster-recovery requirements and provision a secondary if required.'))
        elif not d['is_primary']:
            if not d['last_refresh'] or d['last_refresh']<start:
                f.append(finding('NO_RECENT_REFRESH','medium',d['name'],'No database replication usage observed in this window.','Review database refresh state and monitoring permissions.'))
            elif (end-d['last_refresh']).total_seconds()/60>60:
                f.append(finding('RPO_BREACH','high',d['name'],f'Database refresh lag {(end-d["last_refresh"]).total_seconds()/60:.1f} minutes (hourly usage approximation).','Inspect database replication refresh status.'))
    secondary=[i for i in items if not i['is_primary']]
    k={'groups':len(items),'failed_refreshes':sum(i['failed_refreshes'] for i in items),'current_rpo_min':max([i['current_rpo_min'] for i in secondary if i['current_rpo_min'] is not None],default=None),'rpo_assurance_pct':min([i['rpo_assurance_pct'] for i in secondary if i['rpo_assurance_pct'] is not None],default=None),'target_min':60}
    k['replicated_databases']=len(databases)
    return pack(k,f,enabled=bool(groups or databases),groups=items,databases=databases,message=None if groups or databases else f'Replication is not enabled in account {account}.',notes=['RPO is measured on secondary accounts. Unobserved time is unknown.'])

def access(account,days=7):
    end=end_time(account);start=end-timedelta(days=days);f=[]
    k=one('''SELECT count(*) attempts,count(*) FILTER(WHERE NOT success) failures,count(DISTINCT user_name) users FROM logins WHERE account=%s AND occurred_at>=%s AND occurred_at<%s''',[account,start,end]);k['failure_pct']=100*k['failures']/k['attempts'] if k['attempts'] else None
    groups=rows('''SELECT error_code,auth,count(*) failures,count(DISTINCT nullif(user_name,'')) users,
        string_agg(DISTINCT client_ip,', ') client_ips,max(error_message) message FROM logins WHERE account=%s AND occurred_at>=%s AND occurred_at<%s AND NOT success GROUP BY 1,2 ORDER BY failures DESC''',[account,start,end])
    for g in groups:
        if g['failures']>=50 or g['users']==0 and g['failures']>=10:
            f.append(finding('AUTH_FAILURE_STORM','high',f'{g["error_code"]}/{g["auth"]}',f'{g["failures"]} failures, {g["users"]} resolved users. {g["message"] or ""}',AUTH_HINTS.get(g['error_code'],'Inspect authentication logs.')))
    principals=rows('''SELECT l.user_name,count(*) FILTER(WHERE NOT success) failures,count(*) FILTER(WHERE success) successes,
        max(l.auth) auth,max(l.error_code) error_code FROM logins l WHERE account=%s AND occurred_at>=%s AND occurred_at<%s AND user_name<>'' GROUP BY 1 HAVING count(*) FILTER(WHERE NOT success)>0 ORDER BY failures DESC''',[account,start,end])
    for p in principals:
        if p['successes']==0 and p['failures']>=5:f.append(finding('PRINCIPAL_LOCKED_OUT','high',p['user_name'],f'{p["failures"]} failures and no successes.',AUTH_HINTS.get(p['error_code'],'Review authentication configuration.')))
        if p['successes']==0 and ('snowflake-' in p['user_name'] or p['auth']=='RSA_KEYPAIR'):f.append(finding('SERVICE_USER_FAILING','high',p['user_name'],f'Service principal has {p["failures"]} failures and no successes.',AUTH_HINTS.get(p['error_code'],'Check service credentials.')))
    return pack(k,f,error_groups=groups,principals=principals[:100])

def warehouses(account,days=7):
    end=end_time(account);start=end-timedelta(days=days);f=[]
    data=rows('''WITH active AS (SELECT warehouse_name,start_time,
        start_time-row_number() OVER(PARTITION BY warehouse_name ORDER BY start_time)*interval '5 minutes' grp
        FROM warehouse_load WHERE account=%s AND start_time>=%s AND start_time<%s AND avg_running>0),
        stretches AS (SELECT warehouse_name,count(*)*5.0/60 hours FROM active GROUP BY warehouse_name,grp),
        runs AS (SELECT warehouse_name,max(hours) longest_run_h,count(*) FILTER(WHERE hours>=24) runs_over_24h,sum(hours) active_hours FROM stretches GROUP BY 1),
        q AS (SELECT warehouse_name,max(elapsed_ms)/60000 max_query_min,count(*) FILTER(WHERE elapsed_ms>=3600000) long_queries FROM queries WHERE account=%s AND start_time>=%s AND start_time<%s GROUP BY 1)
        SELECT w.*,coalesce(r.longest_run_h,0)::float longest_run_h,coalesce(r.runs_over_24h,0) runs_over_24h,coalesce(r.active_hours,0)::float active_hours,
        coalesce(q.max_query_min,0) max_query_min,coalesce(q.long_queries,0) long_queries,
        CASE WHEN w.state IN ('STARTED','RUNNING') THEN greatest(0,extract(epoch FROM (%s-w.resumed_on))/3600)::float ELSE 0 END up_now_h
        FROM warehouses w LEFT JOIN runs r ON w.name=r.warehouse_name LEFT JOIN q ON q.warehouse_name=w.name WHERE w.account=%s''',[account,start,end,account,start,end,end,account])
    for w in data:
        if w['type']=='ADAPTIVE':continue
        def add(t,s,txt,action):f.append(finding(t,s,w['name'],txt,action))
        if w['up_now_h']>=24:add('RUNNING_NOW_24H','high',f'Running for {w["up_now_h"]:.1f} hours.','Check running and queued queries before considering suspension.')
        if w['runs_over_24h']:add('CONTINUOUS_24H','high' if not w['auto_suspend'] else 'medium',f'Longest continuous run {w["longest_run_h"]:.1f} hours.','Inspect polling and recurring workloads.')
        elif max(w['longest_run_h'],w['up_now_h'])>=4:add('LONG_RUN','low',f'Longest run {w["longest_run_h"]:.1f} hours.','Confirm expected workload schedule.')
        if not w['auto_suspend']:add('NO_AUTO_SUSPEND','high','Automatic suspension is disabled.',f'ALTER WAREHOUSE {w["name"]} SET AUTO_SUSPEND = 60; -- review required')
        elif w['auto_suspend']>600:add('HIGH_AUTO_SUSPEND','medium',f'Auto suspend {w["auto_suspend"]}s.',f'ALTER WAREHOUSE {w["name"]} SET AUTO_SUSPEND = 60; -- review required')
        if w['max_query_min']>=60:add('LONG_QUERY','medium',f'Longest query {w["max_query_min"]:.1f} minutes.','Inspect query profile and statement timeout policy.')
    return pack({'warehouses':len(data),'long_running_warehouses':sum(max(w['longest_run_h'],w['up_now_h'])>=4 for w in data),'no_auto_suspend':sum(x['type']=='NO_AUTO_SUSPEND' for x in f),'longest_run_h':max([w['longest_run_h'] for w in data],default=0)},f,warehouses=data)

def workload(account,days=7):
    p=performance(account,days);w=warehouses(account,days);end=end_time(account);f=[]
    long=rows('''SELECT query_id,warehouse_name,user_name,elapsed_ms/60000 elapsed_min,query_text FROM queries WHERE account=%s AND start_time>=%s AND start_time<%s AND elapsed_ms>=3600000 ORDER BY elapsed_ms DESC LIMIT 10''',[account,end-timedelta(days=days),end])
    buckets={'long_running_sql':[],'long_running_warehouse':[x for x in w['findings'] if x['type']!='LONG_QUERY'],'spillage':[],'queueing':[],'warehouse_load':[]}
    for q in long:buckets['long_running_sql'].append(finding('LONG_SQL','high' if q['elapsed_min']>=240 else 'medium',q['query_id'],f'{q["elapsed_min"]:.1f} minute query on {q["warehouse_name"]}.','Review query plan, partitions and statement timeout.'))
    for item in p['findings']:
        if item['type'] in ['REMOTE_SPILL','LOCAL_SPILL']:buckets['spillage'].append(item)
    for q in p['warehouses']:
        if q['queued_s']>=60:buckets['queueing'].append(finding('QUEUEING','high' if q['queued_s']>=3600 else 'medium',q['warehouse_name'],f'{q["queued_s"]:.0f}s queued.','Review workload concurrency.'))
        if q['provisioning_s']>=300:buckets['queueing'].append(finding('PROVISIONING_WAIT','low',q['warehouse_name'],f'{q["provisioning_s"]:.0f}s provisioning wait.','Review cluster warm-up and scaling.'))
    load=rows('''SELECT warehouse_name,avg(avg_queued_load) avg_queued_load,avg(avg_blocked) avg_blocked,
        max(avg_running) peak_running,count(*) FILTER(WHERE avg_running>0)*5.0/60 active_hours,
        100.0*count(*) FILTER(WHERE avg_queued_load>0)/nullif(count(*),0) queued_interval_pct
        FROM warehouse_load WHERE account=%s AND start_time>=%s AND start_time<%s GROUP BY 1''',[account,end-timedelta(days=days),end])
    for l in load:
        if l['avg_queued_load']>=.1 or l['queued_interval_pct']>=10:buckets['warehouse_load'].append(finding('QUEUED_LOAD','high' if l['avg_queued_load']>=.5 else 'medium',l['warehouse_name'],f'Average queued load {l["avg_queued_load"]:.2f}.','Review concurrency pressure and workload scheduling.'))
        if l['avg_blocked']>=.05:buckets['warehouse_load'].append(finding('BLOCKED_LOAD','medium',l['warehouse_name'],f'Blocked load {l["avg_blocked"]:.2f}.','Inspect long transactions and write locks.'))
        if l['active_hours']>=24 and l['peak_running']<.2:buckets['warehouse_load'].append(finding('UNDERUTILIZED','low',l['warehouse_name'],f'{l["active_hours"]:.0f} active hours; peak {l["peak_running"]:.2f}.','Review workload frequency and warehouse sizing.'))
    scores={k:max(0,100-sum({'high':25,'medium':10,'low':3}[x['severity']] for x in v)) for k,v in buckets.items()};scores['overall']=round(sum(scores.values())/5)
    totals=one('SELECT count(*) FILTER(WHERE elapsed_ms>=3600000) long_queries,coalesce(max(elapsed_ms)/60000,0) max_min FROM queries WHERE account=%s AND start_time>=%s AND start_time<%s',[account,end-timedelta(days=days),end])
    return pack({'overall_score':scores['overall'],'long_sql_queries':totals['long_queries'],'max_query_min':totals['max_min'],'queued_hours':p['kpis']['queued_seconds']/3600},[f for fs in buckets.values() for f in fs],scores=scores,use_cases=buckets,longest_queries=long,warehouse_load=load)

def area(account,name,days=7):
    if name not in AREAS:raise ValueError('Unknown governance area')
    return globals()[name](account,days)
def overview(account,days=7):
    result={a:area(account,a,days) for a in AREAS}
    return {'areas':result,'scores':result['workload']['scores'],'findings':[dict(x,area=a) for a,r in result.items() if a!='workload' for x in r['findings']]}
