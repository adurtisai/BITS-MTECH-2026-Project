from datetime import timedelta,datetime,timezone
from shared.db import rows,execute,Jsonb,account_info
from governance_agent.service import overview,end_time,area

def health(account,save=False,refresh_live=False,days=1):
    from sre_agent import operations
    operations.ensure_schema()
    info=account_info(account)
    if refresh_live and info['source']=='snowflake':
        from connections.sync import sync
        sync(account)
        info=account_info(account)
    end=end_time(account);hours=days*24
    storms=rows('''SELECT error_code,auth,count(*) failures,count(DISTINCT nullif(user_name,'')) users
        FROM logins WHERE account=%s AND occurred_at>=%s AND occurred_at<%s AND NOT success GROUP BY 1,2
        HAVING count(*)>=50 OR (count(DISTINCT nullif(user_name,''))=0 AND count(*)>=10)''',[account,end-timedelta(hours=hours),end])
    pipes=rows('''SELECT name,kind,is_system,count(*) failures,max(error_message) message FROM pipelines
        WHERE account=%s AND occurred_at>=%s AND occurred_at<%s AND state IN ('FAILED','UPSTREAM_FAILED','FAILED_AND_AUTO_SUSPENDED') GROUP BY 1,2,3''',[account,end-timedelta(hours=hours),end])
    counts={k:sum(p['kind']==kind and not p['is_system'] for p in pipes) for k,kind in [('tasks','TASK'),('loads','LOAD'),('dynamic_tables','DYNAMIC_TABLE')]};counts['logins']=len(storms)
    status='FAILED' if any(counts.values()) else 'OK'
    report=f'ASTRO Access & Pipeline Health — {account}\nACCESS: {len(storms)} failure storms (selected day window)\nPIPELINES: {sum(v for k,v in counts.items() if k!="logins")} failing user items (selected day window)\n'
    report+='\n'.join(f'- {p["name"]}: {p["failures"]} failures'+(' (system; not alerted)' if p['is_system'] else '') for p in pipes)
    report+=f'\nASTRO_HEALTH_{status}'
    query_failures=rows("SELECT count(*) failures FROM queries WHERE account=%s AND start_time>=%s AND start_time<%s AND execution_status IN ('FAIL','FAILED','INCIDENT')",[account,end-timedelta(hours=hours),end])[0]['failures']
    counts['query_failures']=query_failures
    counts['authentication_failures']=rows('SELECT count(*) failures FROM logins WHERE account=%s AND occurred_at>=%s AND occurred_at<%s AND NOT success',[account,end-timedelta(hours=hours),end])[0]['failures']
    counts['warehouse_pressure']=rows('SELECT count(DISTINCT warehouse_name) failures FROM warehouse_load WHERE account=%s AND start_time>=%s AND start_time<%s AND avg_queued_load>=0.1',[account,end-timedelta(hours=hours),end])[0]['failures']
    notes=list(info.get('sync_notes') or [])
    stale=info['source']=='snowflake' and (not info.get('last_sync') or (datetime.now(timezone.utc)-info['last_sync']).total_seconds()>900)
    status='FAILED' if any(counts.values()) else 'UNKNOWN' if stale or notes else 'OK'
    report=f'ASTRO health assessment - {account} - {days} day window\n'+report.rsplit('\nASTRO_HEALTH_',1)[0]+f'\nQuery failures: {query_failures}\nAuthentication failures: {counts["authentication_failures"]}\nWarehouse pressure: {counts["warehouse_pressure"]}\nASTRO_HEALTH_{status}'
    result={'window_days':days,'status':status,'ran_at':datetime.now(timezone.utc),'evidence_end':end,'sections':counts,'storms':storms,'pipelines':pipes,'report':report,'notes':notes,'last_sync':info.get('last_sync'),'stale':stale,'source':info['source']}
    if save:
        operations.detect(account,result)
        execute('INSERT INTO health_runs VALUES(%s,%s,%s,%s,%s)',[account,result['ran_at'],status,Jsonb(counts),report])
        operations.event(account,'health_check',status)
    return result

def dashboard(account,days=7):
    from sre_agent.operations import state
    current=health(account,days=days)
    from sre_agent.operations import detect
    detect(account,current)
    return {'health':current,'history':rows('SELECT * FROM health_runs WHERE account=%s ORDER BY ran_at DESC LIMIT 72',[account]),**state(account)}

def route(question):
    q=question.lower();keywords={'access':['login','oauth','auth','network','password','key','lock'],
        'pipelines':['task','pipe','copy','load','feed','dynamic'],'replication':['rpo','replica','lag','failover'],
        'warehouses':['warehouse','running','suspend','uptime'],'performance':['query','slow','spill','queue','performance']}
    return [k for k,words in keywords.items() if any(w in q for w in words)][:3] or ['performance','warehouses']
