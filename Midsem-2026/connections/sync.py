"""Read bounded Snowflake ACCOUNT_USAGE evidence into canonical local tables."""
import re
from datetime import datetime,timezone
from shared.db import db,rows,one,execute,Jsonb
from connections.accounts import connect,run

def attribution(name):
    m=re.match(r'^([A-Z0-9]+)_DXP_([A-Z0-9]+)_',name or '')
    return (m.group(1),m.group(2)) if m else ('SHARED','SHARED')

DATASETS={
 'tags':("SELECT object_name,tag_name,tag_value,domain FROM SNOWFLAKE.ACCOUNT_USAGE.TAG_REFERENCES WHERE object_deleted IS NULL",['object_name','tag_name','tag_value','domain']),
 'daily_cost':("""SELECT TO_DATE(start_time) usage_date,service_type,COALESCE(name,service_type) resource_name,
        SUM(credits_used) credits,SUM(credits_used_compute) compute_credits,SUM(credits_used_cloud_services) cloud_credits
        FROM SNOWFLAKE.ACCOUNT_USAGE.METERING_HISTORY WHERE start_time>=DATEADD(day,-400,CURRENT_DATE()) AND start_time<CURRENT_DATE() GROUP BY 1,2,3""",
        ['usage_date','service_type','resource_name','credits','compute_credits','cloud_credits']),
 'queries':("""SELECT query_id,start_time,end_time,warehouse_name,warehouse_type,warehouse_size,user_name,role_name,database_name,schema_name,
        query_type,query_text,query_hash,execution_status,error_code,error_message,total_elapsed_time elapsed_ms,execution_time execution_ms,
        queued_overload_time queued_ms,queued_provisioning_time provisioning_ms,bytes_spilled_to_local_storage local_bytes,
        bytes_spilled_to_remote_storage remote_bytes,partitions_scanned,partitions_total,bytes_scanned,rows_produced,query_tag
        FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY WHERE start_time>=DATEADD(day,-90,CURRENT_DATE()) ORDER BY start_time DESC LIMIT 250000""",
        ['query_id','start_time','end_time','warehouse_name','warehouse_type','warehouse_size','user_name','role_name','database_name','schema_name','query_type','query_text','query_hash','execution_status','error_code','error_message','elapsed_ms','execution_ms','queued_ms','provisioning_ms','local_bytes','remote_bytes','partitions_scanned','partitions_total','bytes_scanned','rows_produced','query_tag']),
 'warehouse_load':("""SELECT warehouse_name,start_time,avg_running,avg_queued_load,avg_queued_provisioning,avg_blocked FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_LOAD_HISTORY WHERE start_time>=DATEADD(day,-30,CURRENT_DATE())""",
        ['warehouse_name','start_time','avg_running','avg_queued_load','avg_queued_provisioning','avg_blocked']),
 'storage':("""SELECT usage_date,database_name,average_database_bytes database_bytes,average_failsafe_bytes failsafe_bytes,average_hybrid_table_storage_bytes hybrid_bytes FROM SNOWFLAKE.ACCOUNT_USAGE.DATABASE_STORAGE_USAGE_HISTORY WHERE usage_date>=DATEADD(day,-90,CURRENT_DATE())""",
        ['usage_date','database_name','database_bytes','failsafe_bytes','hybrid_bytes']),
 'logins':("""SELECT event_id,event_timestamp occurred_at,user_name,client_ip,first_authentication_factor auth,(is_success='YES') success,error_code,error_message FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY WHERE event_timestamp>=DATEADD(day,-30,CURRENT_DATE())""",
        ['event_id','occurred_at','user_name','client_ip','auth','success','error_code','error_message']),
 'users':("""SELECT name,type,disabled,has_password,COALESCE(ext_authn_duo,FALSE) has_mfa,has_rsa_public_key has_key,last_success_login last_login,owner FROM SNOWFLAKE.ACCOUNT_USAGE.USERS WHERE deleted_on IS NULL""",
        ['name','type','disabled','has_password','has_mfa','has_key','last_login','owner']),
 'roles':("""SELECT name,role_type type,owner FROM SNOWFLAKE.ACCOUNT_USAGE.ROLES WHERE deleted_on IS NULL""",['name','type','owner']),
 'grants':("""SELECT grantee_name grantee,name granted_name,granted_on,privilege,grant_option,granted_by FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES WHERE deleted_on IS NULL
        UNION ALL SELECT grantee_name,role,'ROLE','USAGE',FALSE,granted_by FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_USERS WHERE deleted_on IS NULL""",
        ['grantee','granted_name','granted_on','privilege','grant_option','granted_by']),
}

def sync(account):
    with db() as lock:
        if not lock.execute('SELECT pg_try_advisory_xact_lock(182736454,hashtext(%s)) locked',[account]).fetchone()['locked']:
            raise ValueError('Collection is already running for this account')
        return _sync_locked(account)

def _sync_locked(account):
    from shared.analysis_archive import archive_before_collection
    from shared.db import account_info
    if account_info(account)['source']!='snowflake':raise ValueError('Collection requires a live Snowflake data account')
    archive=archive_before_collection([account])
    notes=[];counts={};tagmap={};execute("UPDATE accounts SET status='syncing' WHERE id=%s",[account])
    try:
        with connect(account) as sf:
            for table,(sql,cols) in DATASETS.items():
                try:
                    data=run(sf,sql)
                    if table=='tags':
                        for r in data:
                            if r.get('tag_value','').upper() not in ['','NA','N/A','NOT APPLICABLE']:
                                tagmap.setdefault(r['object_name'],{})[r['tag_name']]=r['tag_value']
                    extra=['tenant','environment','application','attributed_credits'] if table=='daily_cost' else []
                    with db() as c:
                        c.execute(f'DELETE FROM {table} WHERE account=%s',[account])
                        with c.cursor().copy(f'COPY {table}(account,{",".join(cols+extra)}) FROM STDIN') as cp:
                            for row in data:
                                if table=='queries':
                                    import json
                                    try:row['query_tag']=Jsonb(json.loads(row.get('query_tag') or '{}'))
                                    except (ValueError,TypeError):row['query_tag']=Jsonb({'text':str(row.get('query_tag') or '')})
                                vals=[row.get(k) for k in cols]
                                if extra:
                                    name=row.get('resource_name');tenant,env=attribution(name);tags=tagmap.get(name,{})
                                    tenant=tags.get('TENANT_ID',tags.get('CLIENT_CODE',tenant));env=tags.get('ENVIRONMENT_INDEX',env)
                                    vals += [tenant,env,tags.get('SUB_METERING_CATEGORY','PLATFORM'),None]
                                cp.write_row([account,*vals])
                    counts[table]=len(data)
                    if table=='queries' and len(data)==250000:notes.append('Query history is capped at the latest 250,000 queries; query metrics reflect this collected subset.')
                except Exception as e:notes.append(f'{table}: collection unavailable ({safe_error(e)}). Previous collected rows, if any, are retained.')
            try:counts.update(sync_extra(sf,account))
            except Exception as e:notes.append(f'Operational evidence: {safe_error(e)}')
            from connections.operations import collect
            operational,issues=collect(sf,account);counts.update(operational);notes.extend(issues)
        try:
            from knowledge_graph.build import build
            build(account)
        except Exception as e:notes.append(f'RBAC graph: {safe_error(e)}')
        execute('UPDATE accounts SET status=%s,last_sync=now(),sync_notes=%s WHERE id=%s',['partial' if notes else 'connected',Jsonb(notes),account])
    except Exception:
        execute("UPDATE accounts SET status='connection_failed' WHERE id=%s",[account]);raise
    return {'account':account,'rows':counts,'notes':notes,'partial':bool(notes),'archive':archive}

def safe_error(e):
    # Do not expose connector messages containing credentials, SQL text, or endpoint tokens.
    return f'{type(e).__name__}, code {getattr(e,"errno","unknown")}, SQLSTATE {getattr(e,"sqlstate","unknown")}'

def sync_extra(sf,account):
    from data_foundation.generate import copy
    counts={};data=run(sf,'SHOW WAREHOUSES')
    with db() as c:
        c.execute('DELETE FROM warehouses WHERE account=%s',[account])
        cols=['name','tenant','environment','application','type','size','auto_suspend','auto_resume','monitor','generation','min_clusters','max_clusters','scaling_policy','state','resumed_on']
        out=[]
        for r in data:
            tenant,env=attribution(r['name']);out.append((account,r['name'],tenant,env,'PLATFORM',r.get('type','STANDARD'),r.get('size','Small'),r.get('auto_suspend'),r.get('auto_resume',True),r.get('resource_monitor'),int(r.get('generation') or 1),r.get('min_cluster_count',1),r.get('max_cluster_count',1),r.get('scaling_policy','STANDARD'),r.get('state'),r.get('resumed_on')))
        copy(c,'warehouses','account,'+','.join(cols),out);counts['warehouses']=len(out)
    # Query attribution is collected separately and never inferred from query duration.
    attr=run(sf,"SELECT query_id,credits_attributed_compute,credits_used_query_acceleration FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_ATTRIBUTION_HISTORY WHERE start_time>=DATEADD(day,-90,CURRENT_DATE())")
    with db() as c:
        c.execute('CREATE TEMP TABLE attribution_tmp(query_id text,credits double precision,acceleration double precision) ON COMMIT DROP')
        copy(c,'attribution_tmp','query_id,credits,acceleration',((r['query_id'],r['credits_attributed_compute'],r['credits_used_query_acceleration']) for r in attr))
        c.execute('UPDATE queries q SET attributed_credits=t.credits,acceleration_credits=t.acceleration FROM attribution_tmp t WHERE q.account=%s AND q.query_id=t.query_id',[account])
        c.execute('''UPDATE daily_cost d SET attributed_credits=a.credits FROM (SELECT (start_time AT TIME ZONE 'UTC')::date dt,warehouse_name,sum(attributed_credits) credits FROM queries WHERE account=%s GROUP BY 1,2) a WHERE d.account=%s AND d.usage_date=a.dt AND d.resource_name=a.warehouse_name AND d.service_type='WAREHOUSE_METERING' ''',[account,account])
    return counts
