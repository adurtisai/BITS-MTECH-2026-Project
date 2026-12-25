"""Collect Snowflake operational histories independently, retaining old evidence on failed reads."""
from shared.db import db,execute,Jsonb
from connections.accounts import run
from connections.sync import safe_error
from data_foundation.generate import copy

def collect(sf,account):
    counts={};notes=[]
    sources=[('TASK',"""SELECT database_name||'.'||schema_name||'.'||name name,database_name,state,scheduled_time occurred_at,error_code,error_message,
        (database_name IS NULL OR STARTSWITH(name,'_')) is_system FROM SNOWFLAKE.ACCOUNT_USAGE.TASK_HISTORY
        WHERE scheduled_time>=DATEADD(day,-30,CURRENT_DATE())"""),
        ('LOAD',"""SELECT COALESCE(pipe_name,'COPY INTO')||' -> '||table_catalog_name||'.'||table_schema_name||'.'||table_name name,
        CASE WHEN status='Loaded' THEN 'SUCCEEDED' ELSE 'FAILED' END state,last_load_time occurred_at,
        NULL error_code,first_error_message error_message,FALSE is_system,row_count rows_loaded,file_name
        FROM SNOWFLAKE.ACCOUNT_USAGE.COPY_HISTORY WHERE last_load_time>=DATEADD(day,-30,CURRENT_DATE())"""),
        ('DYNAMIC_TABLE',"""SELECT database_name||'.'||schema_name||'.'||name name,state,data_timestamp occurred_at,
        state_code error_code,state_message error_message,FALSE is_system FROM SNOWFLAKE.ACCOUNT_USAGE.DYNAMIC_TABLE_REFRESH_HISTORY
        WHERE data_timestamp>=DATEADD(day,-30,CURRENT_DATE())""")]
    for kind,sql in sources:
        try:
            data=run(sf,sql)
            with db() as c:
                c.execute('DELETE FROM pipelines WHERE account=%s AND kind=%s',[account,kind])
                copy(c,'pipelines','account,name,kind,occurred_at,state,error_code,error_message,is_system,rows_loaded,file_name,target_lag_sec,auto_suspended',
                    ((account,r['name'],kind,r['occurred_at'],r['state'],str(r['error_code']) if r.get('error_code') else None,r.get('error_message'),r['is_system'],r.get('rows_loaded',0),r.get('file_name'),None,r['state']=='FAILED_AND_AUTO_SUSPENDED') for r in data))
            counts[kind]=len(data)
        except Exception as e:notes.append(f'{kind}: {safe_error(e)}; previous collected evidence retained.')
    try:
        data=run(sf,'SHOW REPLICATION GROUPS')
        with db() as c:
            c.execute('DELETE FROM replication_groups WHERE account=%s',[account])
            copy(c,'replication_groups','account,name,is_primary,type,schedule,secondary_state,object_types,databases,consumers',
                ((account,r['name'],str(r.get('is_primary')).lower()=='true',r.get('type','REPLICATION'),r.get('replication_schedule'),r.get('secondary_state'),r.get('object_types'),Jsonb(str(r.get('allowed_databases','')).split(',')),len(str(r.get('allowed_accounts','')).split(','))) for r in data))
        counts['replication_groups']=len(data)
    except Exception as e:notes.append(f'Replication groups: {safe_error(e)}; verify MONITOR privileges.')
    try:
        data=run(sf,"""SELECT replication_group_name group_name,start_time,end_time,primary_snapshot_timestamp snapshot_time,
        phase_name state,total_bytes bytes_transferred,object_count FROM SNOWFLAKE.ACCOUNT_USAGE.REPLICATION_GROUP_REFRESH_HISTORY
        WHERE start_time>=DATEADD(day,-90,CURRENT_DATE()) AND phase_name IN ('COMPLETED','FAILED','CANCELED')""")
        with db() as c:
            c.execute('DELETE FROM refreshes WHERE account=%s',[account])
            copy(c,'refreshes','account,group_name,start_time,end_time,snapshot_time,state,bytes_transferred,object_count,credits',
                ((account,*[r.get(k) for k in ['group_name','start_time','end_time','snapshot_time','state','bytes_transferred','object_count']],None) for r in data))
        counts['refreshes']=len(data)
    except Exception as e:notes.append(f'Refresh history: {safe_error(e)}; previous evidence retained.')
    return counts,notes
