from datetime import timedelta
import numpy as np
from shared.db import rows,one,account_info,anchor

def scope(account,days=30,tenant=None,environment=None,service=None):
    info=account_info(account)
    end=anchor() if info['source']=='reference' else info['last_sync'].date() if info.get('last_sync') else __import__('datetime').datetime.now(__import__('datetime').timezone.utc).date()
    where='account=%s AND usage_date >= %s AND usage_date < %s';args=[account,end-timedelta(days=days),end]
    for col,val in [('tenant',tenant),('environment',environment),('service_type',service)]:
        if val:where+=f' AND {col}=%s';args.append(val)
    return where,args,end

def summary(account='snwflk1',days=30,tenant=None,environment=None,service=None):
    info=account_info(account);where,args,end=scope(account,days,tenant,environment,service);price=info['price']
    k=one(f'''SELECT coalesce(sum(credits),0) credits,coalesce(sum(compute_credits),0) compute_credits,
        coalesce(sum(cloud_credits),0) cloud_credits,coalesce(sum(attributed_credits),0) attributed_credits FROM daily_cost WHERE {where}''',args)
    k['usd']=round(k['credits']*price,2)
    daily=rows(f'SELECT usage_date AS day,sum(credits) credits,sum(credits)*%s usd FROM daily_cost WHERE {where} GROUP BY 1 ORDER BY 1',[price,*args])
    breakdown={dim:rows(f'SELECT {dim} name,sum(credits) credits,sum(credits)*%s usd FROM daily_cost WHERE {where} GROUP BY 1 ORDER BY 2 DESC',[price,*args]) for dim in ['service_type','tenant','environment','application','resource_name']}
    periods={}
    for name,start,prevstart,prevend in [
        ('Yesterday',end-timedelta(days=1),end-timedelta(days=2),end-timedelta(days=1)),
        ('WTD',end-timedelta(days=end.weekday()),end-timedelta(days=end.weekday()+7),end-timedelta(days=7)),
        ('MTD',end.replace(day=1),(end.replace(day=1)-timedelta(days=1)).replace(day=1),(end.replace(day=1)-timedelta(days=1)).replace(day=min(end.day,(end.replace(day=1)-timedelta(days=1)).day))),
        ('YTD',end.replace(month=1,day=1),end.replace(year=end.year-1,month=1,day=1),end.replace(year=end.year-1))]:
        extra='';p=[]
        for col,val in [('tenant',tenant),('environment',environment),('service_type',service)]:
            if val:extra+=f' AND {col}=%s';p.append(val)
        current=one('SELECT coalesce(sum(credits),0) n FROM daily_cost WHERE account=%s AND usage_date >=%s AND usage_date <%s'+extra,[account,start,end,*p])['n']
        prev=one('SELECT coalesce(sum(credits),0) n FROM daily_cost WHERE account=%s AND usage_date >=%s AND usage_date <%s'+extra,[account,prevstart,prevend,*p])['n']
        periods[name]={'credits':round(current,2),'usd':round(current*price,2),'previous':round(prev,2),'change_pct':round(100*(current-prev)/prev,1) if prev>0 and prev>=.05*current else None}
    storage=rows('''SELECT database_name,avg(database_bytes)/power(1024,4) avg_tb,
        avg(failsafe_bytes)/power(1024,4) failsafe_tb,avg(database_bytes)/power(1024,4)*23 est_usd_month
        FROM storage WHERE account=%s AND usage_date>=%s AND usage_date<%s GROUP BY 1 ORDER BY avg_tb DESC''',[account,end-timedelta(days=min(days,90)),end])
    transfer=rows('''SELECT source_region,target_region,transfer_type,sum(bytes_transferred)/power(1024,4) transferred_tb
        FROM transfers WHERE account=%s AND start_time>=%s AND start_time<%s GROUP BY 1,2,3''',[account,end-timedelta(days=days),end])
    return {'kpis':k,'daily':daily,'breakdown':breakdown,'periods':periods,'storage':storage,'transfers':transfer,'price_per_credit':price,'currency':info['currency'],'window_days':days,'source':info['source'],'anchor':end}

def anomalies(account,days=30,tenant=None,environment=None,service=None):
    where,args,end=scope(account,days,tenant,environment,service)
    return rows(f'''WITH series AS (SELECT usage_date,tenant,service_type,sum(credits) credits FROM daily_cost
        WHERE account=%s AND usage_date >=%s AND usage_date <%s {'AND environment=%s' if environment else ''} GROUP BY 1,2,3), scored AS (
        SELECT s.*, (SELECT avg(p.credits) FROM series p WHERE p.tenant=s.tenant AND p.service_type=s.service_type
            AND p.usage_date >= s.usage_date-7 AND p.usage_date < s.usage_date) baseline FROM series s)
        SELECT *,credits/nullif(baseline,0) ratio FROM scored WHERE usage_date >= %s AND credits>=1 AND credits>1.5*coalesce(baseline,0)
        {'AND tenant=%s' if tenant else ''} {'AND service_type=%s' if service else ''}
        ORDER BY ratio DESC NULLS FIRST LIMIT 200''',[account,end-timedelta(days=days+7),end,*([environment] if environment else []),end-timedelta(days=days),*([tenant] if tenant else []),*([service] if service else [])])

def warehouse_profiles(account,days=30):
    where,args,end=scope(account,days)
    return rows(f'''SELECT w.*,coalesce(d.metered,0) metered,coalesce(d.attributed,0) attributed,
        CASE WHEN d.attributed IS NULL THEN NULL ELSE greatest(0,d.metered-d.attributed) END idle_credits,
        100*greatest(0,d.metered-d.attributed)/nullif(d.metered,0) idle_pct,coalesce(q.queries,0) queries,
        coalesce(q.dml_pct,0) dml_pct,coalesce(l.avg_queued_load,0) avg_queued_load
        FROM warehouses w LEFT JOIN (SELECT resource_name,sum(compute_credits) metered,sum(attributed_credits) attributed FROM daily_cost WHERE {where} AND service_type='WAREHOUSE_METERING' GROUP BY 1) d ON d.resource_name=w.name
        LEFT JOIN (SELECT warehouse_name,count(*) queries,100.0*count(*) FILTER(WHERE query_type IN ('INSERT','MERGE','UPDATE','DELETE'))/nullif(count(*),0) dml_pct FROM queries WHERE account=%s AND start_time >=%s AND start_time<%s GROUP BY 1) q ON q.warehouse_name=w.name
        LEFT JOIN (SELECT warehouse_name,avg(avg_queued_load) avg_queued_load FROM warehouse_load WHERE account=%s AND start_time >=%s AND start_time<%s GROUP BY 1) l ON l.warehouse_name=w.name
        WHERE w.account=%s ORDER BY metered DESC''',[*args,account,end-timedelta(days=days),end,account,end-timedelta(days=days),end,account])

def savings(account,days=30):
    findings=[];price=account_info(account)['price'];_,_,end=scope(account,days)
    for w in warehouse_profiles(account,days):
        def add(typ,sev,text,action,est=None):
            findings.append({'type':typ,'severity':sev,'object':w['name'],'finding':text,'action':action,'est_credits_month':est,'est_usd_month':round(est*price,2) if est else None,'needs_approval':True})
        if w['type']=='ADAPTIVE':
            if not w['monitor']:add('NO_RESOURCE_MONITOR','low','Adaptive warehouse has no budget monitor.','Assign an account budget for per-query spend.')
            continue
        idle=w['idle_pct'] or 0
        if idle>=50 and w['idle_credits']>=.5:
            est=round(w['idle_credits']*(.5 if not w['auto_suspend'] or w['auto_suspend']>60 else .2)*30/days,2)
            add('IDLE_WAREHOUSE','high' if est>5 else 'medium',f'{idle:.1f}% idle compute; {w["idle_credits"]:.2f} credits; {w["queries"]} queries.',f'ALTER WAREHOUSE {w["name"]} SET AUTO_SUSPEND = 60;' if w['auto_suspend']!=60 else 'Review scheduling and workload consolidation.',est)
        if not w['auto_suspend']:add('NO_AUTO_SUSPEND','high','Automatic suspension is disabled.',f'ALTER WAREHOUSE {w["name"]} SET AUTO_SUSPEND = 60;')
        elif w['auto_suspend']>300 and idle<50:add('LONG_AUTO_SUSPEND','low',f'Auto suspend is {w["auto_suspend"]} seconds.',f'ALTER WAREHOUSE {w["name"]} SET AUTO_SUSPEND = 60;')
        if w['size'] in ['Large','X-Large','2X-Large','3X-Large','4X-Large'] and w['queries']<50*days/30:
            add('OVERSIZED_WAREHOUSE','medium',f'{w["size"]} warehouse with {w["queries"]} queries.','Test the next smaller warehouse size.',round(w['metered']*.5*30/days,2))
        if w['max_clusters']>1 and w['scaling_policy']=='STANDARD':add('SCALING_POLICY','low','Multi-cluster uses STANDARD scaling.',f"ALTER WAREHOUSE {w['name']} SET SCALING_POLICY = 'ECONOMY';")
        if not w['monitor'] and w['metered']>0:add('NO_RESOURCE_MONITOR','low','No resource monitor; spend is uncapped.','Assign a resource monitor.')
    growth=rows('''SELECT service_type,sum(credits) FILTER(WHERE usage_date>=%s) recent,
        sum(credits) FILTER(WHERE usage_date<%s) prior FROM daily_cost WHERE account=%s AND usage_date>=%s AND usage_date<%s GROUP BY 1''',
        [end-timedelta(days=7),end-timedelta(days=7),account,end-timedelta(days=14),end])
    for g in growth:
        if (g['recent'] or 0)>=1 and g['prior'] and g['recent']>=1.5*g['prior']:
            findings.append({'type':'SERVICE_GROWTH','severity':'medium','object':g['service_type'],'finding':f'{100*(g["recent"]-g["prior"])/g["prior"]:.1f}% weekly growth.','action':'Investigate users and objects; set a budget alert.','est_credits_month':None})
    findings.sort(key=lambda f:({'high':0,'medium':1,'low':2}[f['severity']],-(f.get('est_credits_month') or 0)))
    # Estimates may overlap; explicitly report a conservative per-object maximum.
    per={}
    for f in findings:per[f['object']]=max(per.get(f['object'],0),f.get('est_credits_month') or 0)
    total=round(sum(per.values()),2)
    return {'findings':findings,'total_est_credits_month':total,'total_est_usd_month':round(total*price,2),'notes':['Planning estimates; per-object maximum avoids overlapping idle and resize estimates. Changes require review.']}

def optimizations(account,days=30):
    result=[];_,_,end=scope(account,days)
    for w in warehouse_profiles(account,days):
        if w['type']!='STANDARD':continue
        if (w['idle_pct'] or 0)>=60 or w['avg_queued_load']>=.05:
            result.append({'category':'Adaptive compute','object':w['name'],'basis':f'Idle {w["idle_pct"] or 0:.1f}%; queued load {w["avg_queued_load"]:.2f}',
                'credits_month':round(w['metered']*.20*30/days,2),'assumption':'20% planning improvement; benchmark before conversion.'})
        if w['generation']==1 and w['dml_pct']>=20:
            result.append({'category':'Generation 2','object':w['name'],'basis':f'DML {w["dml_pct"]:.1f}%', 'credits_month':round(w['metered']*.15*30/days,2),'assumption':'15% planning improvement; benchmark before conversion.'})
    for g in rows('''SELECT g.*,coalesce(sum(r.credits),0) credits,coalesce(sum(r.bytes_transferred),0) bytes,
        100.0*count(*) FILTER(WHERE r.object_count=0)/nullif(count(r.*),0) no_change_pct FROM replication_groups g
        LEFT JOIN refreshes r ON r.account=g.account AND r.group_name=g.name AND r.end_time >= %s AND r.end_time < %s
        WHERE g.account=%s GROUP BY g.account,g.name''',[end-timedelta(days=days),end,account]):
        if (g['no_change_pct'] or 0)>50:result.append({'category':'Replication schedule','object':g['name'],'basis':f'{g["no_change_pct"]:.1f}% refreshes without changes','credits_month':round(g['credits']*.3*30/days,2),'assumption':'Reduce empty refreshes by 30%; preserve RPO.'})
        if g['type']=='REPLICATION' and g['object_types']=='DATABASES':result.append({'category':'Direct sharing','object':g['name'],'basis':'Data distribution without failover objects','credits_month':round(g['credits']*.5*30/days,2),'assumption':'50% planning estimate; confirm sharing eligibility.'})
    realized=[]
    for e in rows('SELECT * FROM warehouse_events WHERE account=%s',[account]):
        q=rows('''SELECT CASE WHEN start_time<%s THEN 'before' ELSE 'after' END period,
            sum(attributed_credits)/nullif(count(*),0) credits_per_query,count(*) queries FROM queries
            WHERE account=%s AND warehouse_name=%s AND start_time >=%s AND start_time<%s GROUP BY 1''',[e['timestamp'],account,e['warehouse_name'],e['timestamp']-timedelta(days=30),e['timestamp']+timedelta(days=30)])
        values={r['period']:r for r in q}
        if 'before' in values and 'after' in values:
            before=values['before']['credits_per_query'];after=values['after']['credits_per_query']
            realized.append({'object':e['warehouse_name'],'event':e['event_name'],'before_credits_per_query':before,'after_credits_per_query':after,'change_pct':100*(after-before)/before if before else None,'basis':'Observed pre/post difference; workload effects are not controlled.'})
    return {'potential':result,'realized':realized,'notes':['Categories overlap. Do not add estimates across categories for the same warehouse.']}

def top_spenders(account,days=30,by='user_name'):
    allowed={'user_name','role_name','database_name','warehouse_name','query_hash','query_id'}
    if by not in allowed:raise ValueError('Unknown spender dimension')
    _,_,end=scope(account,days)
    return rows(f'''SELECT {by} name,count(*) queries,sum(attributed_credits) credits,
        sum(elapsed_ms)/60000 execution_minutes,sum(attributed_credits)*%s usd FROM queries
        WHERE account=%s AND start_time >=%s AND start_time <%s GROUP BY 1 ORDER BY credits DESC LIMIT 25''',[account_info(account)['price'],account,end-timedelta(days=days),end])

def overview(account,days=30,**filters):
    return {**summary(account,days,**filters),'anomalies':anomalies(account,days,**filters),'savings':savings(account,days),'optimizations':optimizations(account,days),'top_spenders':top_spenders(account,days)}
