"""Explicit refresh jobs for local/native model comparisons; GET never trains."""
import subprocess,sys
from uuid import uuid4
from datetime import datetime,timezone
from shared.db import one,execute,db,Jsonb,ROOT,account_info
from llm_usage_metrics.analysis_jobs import alive
from cost_agent.forecast_comparison import view_key,history_status

def public(row):
    if not row:return None
    return {k:row.get(k) for k in ('id','status','created_at','started_at','finished_at','heartbeat','progress','error')}

def status(ident):
    row=one('SELECT * FROM cost_forecast_jobs WHERE id=%s',[ident])
    if row and row['status'] in ('queued','running') and not alive(row['pid']) and (datetime.now(timezone.utc)-row['heartbeat']).total_seconds()>120:
        execute("UPDATE cost_forecast_jobs SET status='interrupted',finished_at=now(),error=%s WHERE id=%s AND status IN ('queued','running')",['Forecast worker stopped. Successful model results remain saved. Click Refresh to reuse them and finish missing work.',ident])
        row=one('SELECT * FROM cost_forecast_jobs WHERE id=%s',[ident])
    return public(row)

def selection_key(args):return view_key(args)+(':native' if args.get('include_native') else ':local')

def latest(args):
    row=one('SELECT id FROM cost_forecast_jobs WHERE selection_key=%s ORDER BY created_at DESC LIMIT 1',[selection_key(args)])
    return status(row['id']) if row else None

def progress(ident,**fields):
    execute("UPDATE cost_forecast_jobs SET progress=progress||%s,heartbeat=now() WHERE id=%s AND status='running'",[Jsonb(fields),ident])

def launch(ident):
    import os
    flags=(subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP|subprocess.CREATE_NO_WINDOW) if os.name=='nt' else 0
    with (ROOT/'data'/'forecast-worker.log').open('a',encoding='utf-8') as log:
        process=subprocess.Popen([sys.executable,'-B','-m','cost_agent.forecast_worker',ident],cwd=ROOT,
            stdin=subprocess.DEVNULL,stdout=log,stderr=log,close_fds=True,creationflags=flags,start_new_session=os.name!='nt')
    execute("UPDATE cost_forecast_jobs SET pid=%s WHERE id=%s AND status='queued'",[process.pid,ident])

def start(args):
    account_info(args['account'])
    if args.get('include_native'):
        from cost_agent.snowflake_forecast import validate_destination
        validate_destination(args)
    if history_status(args)['observed_days']<2:raise ValueError('At least two observed daily cost dates are required.')
    key=selection_key(args)
    with db() as c:
        c.execute('SELECT pg_advisory_xact_lock(182736461,hashtext(%s))',[key])
        row=c.execute("SELECT * FROM cost_forecast_jobs WHERE selection_key=%s AND status IN ('queued','running')",[key]).fetchone()
        if row:
            current=status(row['id'])
            if current['status'] in ('queued','running'):return current
        ident=str(uuid4())
        row=c.execute("INSERT INTO cost_forecast_jobs(id,selection_key,arguments,status) VALUES(%s,%s,%s,'queued') RETURNING *",[ident,key,Jsonb(args)]).fetchone()
    try:launch(ident)
    except Exception:
        execute("UPDATE cost_forecast_jobs SET status='failed',finished_at=now(),error=%s WHERE id=%s",['Forecast worker could not start. No new model was trained by this job.',ident]);raise
    return public(row)
