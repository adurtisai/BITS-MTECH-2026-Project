"""Complete window aggregates: no top-N sampling or silent string truncation."""
from datetime import timedelta
from fastapi.encoders import jsonable_encoder
from shared.db import rows
from governance_agent.service import end_time

# Each selected row contributes to a group; inventory is a point-in-time snapshot.
HISTORY={
 'daily_cost':('usage_date','usage_date,service_type,resource_name,tenant,environment',
    'sum(credits) credits,sum(compute_credits) compute_credits,sum(cloud_credits) cloud_credits,sum(attributed_credits) attributed_credits'),
 'metering':('start_time','service_type','sum(credits) credits,sum(compute_credits) compute_credits'),
 'queries':('start_time',"date_trunc('day',start_time) AS query_day,warehouse_name,execution_status,error_code,query_type",
    'sum(elapsed_ms) elapsed_ms,avg(elapsed_ms) avg_elapsed_ms,max(elapsed_ms) max_elapsed_ms,sum(execution_ms) execution_ms,sum(queued_ms) queued_ms,sum(local_bytes) local_spill_bytes,sum(remote_bytes) remote_spill_bytes,max(error_message) example_error'),
 'warehouse_load':('start_time','warehouse_name','avg(avg_running) avg_running,avg(avg_queued_load) avg_queued_load,max(avg_queued_load) peak_queued_load,avg(avg_blocked) avg_blocked'),
 'pipelines':('occurred_at','name,kind,state,is_system,error_code','max(error_message) example_error,max(occurred_at) last_event,sum(rows_loaded) rows_loaded'),
 'logins':('occurred_at','success,auth,error_code','count(DISTINCT user_name) distinct_users,count(DISTINCT client_ip) distinct_ips,max(error_message) example_error'),
 'refreshes':('start_time','group_name,state','max(end_time) last_end,max(snapshot_time) last_snapshot,sum(bytes_transferred) bytes_transferred'),
 'transfers':('start_time','source_region,target_region,transfer_type','sum(bytes_transferred) bytes_transferred'),
 'storage':('usage_date','database_name','avg(database_bytes) avg_database_bytes,avg(failsafe_bytes) avg_failsafe_bytes'),
 'warehouse_events':('timestamp','warehouse_name,event_name','max(timestamp) last_event'),
}
INVENTORY={
 'warehouses':None,'replication_groups':None,'replication_databases':None,
 'users':'type,disabled,has_password,has_mfa,has_key',
 'roles':'type,owner','grants':'granted_on,privilege,grant_option',
 'tags':'tag_name,tag_value,domain','graph_nodes':'kind','graph_edges':'relation,model',
}

def collect_window(agent,account,days,reference_only=False):
    selected=rows('SELECT id,label,source,last_sync,sync_notes,price,currency FROM accounts ORDER BY id') if agent=='executive' else rows('SELECT id,label,source,last_sync,sync_notes,price,currency FROM accounts WHERE id=%s',[account])
    if reference_only:selected=[a for a in selected if a['source']=='reference']
    records=[];coverage=[];windows=[]
    for a in selected:
        ident=a['id'];end=end_time(ident) if a['last_sync'] or a['source']=='reference' else None
        start=end-timedelta(days=days) if end else None
        windows.append({'account':ident,'label':a['label'],'source':a['source'],'price_per_credit':a['price'],'currency':a['currency'],'start':start,'end':end,'last_collected_at':a['last_sync'],
            'collection_notes':list(a['sync_notes'] or [])+([] if a['last_sync'] else ['No successful collection timestamp exists for this account.'])})
        for table,(timecol,group,metrics) in HISTORY.items():
            # Positional GROUP BY handles aliased expressions, including date_trunc.
            n=group.count(',')+1 if table!='queries' else 5
            columns=','.join(str(i) for i in range(1,n+1))
            data=rows(f'SELECT {group},count(*) row_count,{metrics} FROM {table} WHERE account=%s AND {timecol}>=%s AND {timecol}<%s GROUP BY {columns}',[ident,start.date() if timecol=='usage_date' else start,end.date() if timecol=='usage_date' else end]) if end else []
            coverage.append({'account':ident,'table':table,'rows':sum(r['row_count'] for r in data),'groups':len(data),'scope':'selected_window'})
            records.extend({'account':ident,'table':table,**r} for r in data)
        for table,group in INVENTORY.items():
            data=rows(f'SELECT {group},count(*) row_count FROM {table} WHERE account=%s GROUP BY {group}',[ident]) if group else rows(f'SELECT * FROM {table} WHERE account=%s',[ident])
            coverage.append({'account':ident,'table':table,'rows':sum(r['row_count'] for r in data) if group else len(data),'groups':len(data),'scope':'inventory_at_collection'})
            records.extend({'account':ident,'table':table,**r} for r in data)
    return jsonable_encoder({'agent':agent,'window_days':days,'windows':windows,'coverage':coverage,'records':records,
        'scope_note':'Every collected history row in the selected window contributes to these aggregates. Daily cost/storage use complete calendar dates; timestamp histories use the recorded collection cutoff. Inventory is the last collected snapshot. Source retention, collection caps and unavailable sources are reflected in account collection notes.'})
