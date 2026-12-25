"""Make operation windows realistic and create explicit threshold scenarios."""
from datetime import datetime,timedelta,timezone
from shared.db import db,anchor,ROOT,Jsonb

def main():
    end=datetime.combine(anchor(),datetime.min.time(),timezone.utc)
    with db() as c:
        # Working schedules have regular gaps so continuous uptime is not falsely inferred.
        c.execute("UPDATE warehouse_load SET avg_running=CASE WHEN extract(hour FROM start_time) BETWEEN 9 AND 10 AND extract(isodow FROM start_time)<6 THEN .35 ELSE 0 END WHERE account IN ('snwflk1','snwflk2','snwflk3')")
        for a,wh,hours in [('snwflk1','T001_DXP_PROD_VEGASYS_QUERY_WH',27),('snwflk2','DXP_AUTOMATION_WH',52),('snwflk3','T007_DXP_DEV_CALA_QUERY_WH',6)]:
            c.execute('UPDATE warehouse_load SET avg_running=.7 WHERE account=%s AND warehouse_name=%s AND start_time>=%s',[a,wh,end-timedelta(hours=hours)])
        c.execute("UPDATE warehouse_load SET avg_running=.08 WHERE account='snwflk3' AND warehouse_name='DXP_MONITOR_WH' AND start_time>=%s",[end-timedelta(hours=30)])
        c.execute("UPDATE warehouse_load SET avg_running=0 WHERE account='snwflk3' AND warehouse_name='DXP_MONITOR_WH' AND start_time<%s",[end-timedelta(hours=30)])
        # Distinct spill, pruning, queueing and workload scenarios on recent queries.
        c.execute("UPDATE queries SET local_bytes=72*power(1024,3) WHERE account='snwflk2' AND query_id='Q000000001'")
        c.execute("UPDATE queries SET remote_bytes=38*power(1024,3),queued_ms=15120000,elapsed_ms=16000000,partitions_scanned=95,partitions_total=100 WHERE account='snwflk1' AND query_id='Q000000001'")
        c.execute("UPDATE queries SET provisioning_ms=600000 WHERE account='snwflk2' AND query_id='Q000000002'")
        c.execute("UPDATE queries SET query_hash='PATTERN_041',partitions_scanned=95,partitions_total=100 WHERE account='snwflk2' AND query_id='Q000000001'")
        # An idle batch warehouse with no query workload exercises the oversized rule.
        batch='T005_DXP_PROD_INFO360_BATCH_WH'
        c.execute("INSERT INTO warehouses VALUES('snwflk1',%s,'T005','PROD','INFO360','STANDARD','X-Large',60,true,'T005_PROD_RM',1,1,1,'STANDARD','SUSPENDED',NULL) ON CONFLICT DO NOTHING",[batch])
        if not c.execute("SELECT 1 FROM metering WHERE account='snwflk1' AND resource_name=%s LIMIT 1",[batch]).fetchone():
            c.execute("""INSERT INTO metering SELECT 'snwflk1',h,h+interval '1 hour','WAREHOUSE_METERING',%s,'T005','PROD','INFO360',.5,.5,0,0 FROM generate_series(%s::timestamptz,%s::timestamptz,interval '1 hour') h""",[batch,end-timedelta(days=30),end-timedelta(hours=1)])
            c.execute("""INSERT INTO daily_cost SELECT account,(start_time AT TIME ZONE 'UTC')::date,service_type,resource_name,tenant,environment,application,sum(credits),sum(compute_credits),sum(cloud_credits),sum(attributed_credits) FROM metering WHERE account='snwflk1' AND resource_name=%s GROUP BY 1,2,3,4,5,6,7""",[batch])
        c.execute("INSERT INTO replication_groups VALUES('snwflk2','ZEN_PROD_T003_RG',false,'REPLICATION','10 MINUTE','STARTED','DATABASES',%s,1) ON CONFLICT DO NOTHING",[Jsonb(['T003_DXP_PROD_DB'])])
        c.execute("INSERT INTO replication_databases VALUES('snwflk1','T006_DXP_PROD_DB',true,false,NULL),('snwflk2','T003_DXP_PROD_DB',false,true,%s),('snwflk2','T002_DXP_PPD_DB',false,true,NULL) ON CONFLICT(account,name) DO UPDATE SET last_refresh=excluded.last_refresh",[end-timedelta(minutes=97)])
        # Isolate repeated errors into an older window, preserving the clean one-day account.
        c.execute("UPDATE queries SET execution_status='SUCCESS',error_code=NULL,error_message=NULL,local_bytes=0,remote_bytes=0,queued_ms=0,elapsed_ms=least(elapsed_ms,20000) WHERE account='snwflk3' AND start_time>=%s",[end-timedelta(days=1)])
        # Ensure password hygiene counts refer to active users rather than disabled accounts.
        for a,n in [('snwflk1',22),('snwflk2',61),('snwflk3',9)]:
            c.execute('UPDATE users SET has_mfa=true WHERE account=%s',[a])
            c.execute('UPDATE users SET has_mfa=false WHERE account=%s AND name IN (SELECT name FROM users WHERE account=%s AND NOT disabled ORDER BY name LIMIT %s)',[a,a,n])
        c.execute("DELETE FROM ml_metrics_snapshot WHERE account IN ('snwflk1','snwflk2','snwflk3')")
        counts={t:c.execute(f'SELECT count(*) n FROM {t}').fetchone()['n'] for t in ['metering','daily_cost','queries','warehouse_load','pipelines','logins','roles','grants','graph_nodes','graph_edges','llm_calls','health_runs']}
        c.execute("UPDATE dataset_manifest SET details=jsonb_set(details,'{rows}',%s) WHERE id='reference'",[Jsonb(counts)])
        for table in ['metering','daily_cost','queries','warehouse_load','logins','grants']:c.execute('ANALYZE '+table)
    print('Operational scenarios refined; database statistics updated.')
    import json
    from shared.db import one
    manifest=one("SELECT seed,anchor,details FROM dataset_manifest WHERE id='reference'")
    (ROOT/'data/manifest.json').write_text(json.dumps({'seed':manifest['seed'],'anchor':str(manifest['anchor']),**manifest['details']},indent=2))
if __name__=='__main__':main()
