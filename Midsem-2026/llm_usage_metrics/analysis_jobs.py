"""Durable background analyses; HTTP requests only enqueue, observe or retrieve."""
import hashlib,json,os,subprocess,sys
from datetime import datetime,timezone
from uuid import uuid4
from shared.db import db,one,execute,Jsonb,ROOT,account_info

ACTIVE={'queued','running'}

def normalize(arguments):
    value={'agent':arguments['agent'],'account':arguments.get('account','snwflk1'),
        'area':arguments.get('area','overview'),'question':arguments.get('question',''),
        'days':arguments.get('days',7),'tier':arguments.get('tier','efficient'),
        'analysis_mode':arguments.get('analysis_mode','llm'),'reference_only':False}
    value['llm_account']=arguments.get('llm_account') or value['account']
    if value['agent']=='executive':value['account']='__estate__'
    return value

def selection_key(arguments):return hashlib.sha256(json.dumps(normalize(arguments),sort_keys=True).encode()).hexdigest()

def alive(pid):
    if not pid:return False
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:return False
        try:
            code=wintypes.DWORD()
            return bool(kernel.GetExitCodeProcess(handle,ctypes.byref(code))) and code.value==259
        finally:kernel.CloseHandle(handle)
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return True

def reconcile(row):
    if not row or row['status'] not in ACTIVE:return row
    age=(datetime.now(timezone.utc)-row['heartbeat']).total_seconds()
    # A living detached worker survives API restarts. Never expire a slow provider call
    # based only on duration; queued workers receive a startup grace period.
    if not alive(row.get('pid')) and age>120:
        execute("UPDATE analysis_jobs SET status='interrupted',finished_at=now(),error=%s WHERE id=%s AND status IN ('queued','running')",
            ['The analysis worker stopped. Click Refresh to resume using saved PostgreSQL evidence-group checkpoints; previous analyses remain available.',row['id']])
        if row.get('workflow_id'):
            execute("UPDATE agent_runs SET status='error',ended_at=now() WHERE workflow_id=%s AND status='running'",[row['workflow_id']])
            execute("UPDATE workflow_runs SET status='error',ended_at=now() WHERE id=%s AND status='running'",[row['workflow_id']])
        return one('SELECT * FROM analysis_jobs WHERE id=%s',[row['id']])
    return row

def public(row):
    if not row:return None
    return {**{key:row.get(key) for key in ['id','status','created_at','started_at','finished_at','heartbeat','progress','error']},
        'partial_updated_at':row.get('partial_updated_at')}

def save_partial(ident,value):
    from fastapi.encoders import jsonable_encoder
    execute("UPDATE analysis_jobs SET partial_result=%s,partial_updated_at=now(),heartbeat=now() WHERE id=%s AND status='running'",
        [Jsonb(jsonable_encoder(value)),ident])

def partial_result(ident):
    row=one('SELECT partial_result,partial_updated_at FROM analysis_jobs WHERE id=%s',[ident])
    if not row:return None
    return {'response':row['partial_result'],'updated_at':row['partial_updated_at']}

def prepared_input(ident,snapshot):
    if not ident:return None
    from llm_usage_metrics.assessment_prompt import PROMPT_VERSION
    row=one('SELECT prepared_input FROM analysis_jobs WHERE id=%s',[ident])
    saved=row.get('prepared_input') or {}
    if saved.get('contract')==PROMPT_VERSION and saved.get('snapshot')==snapshot:
        return saved.get('evidence')
    return None

def save_prepared_input(ident,snapshot,evidence):
    if not ident:return
    from llm_usage_metrics.assessment_prompt import PROMPT_VERSION
    from fastapi.encoders import jsonable_encoder
    execute("UPDATE analysis_jobs SET prepared_input=%s WHERE id=%s AND status='running'",
        [Jsonb(jsonable_encoder({'contract':PROMPT_VERSION,'snapshot':snapshot,'evidence':evidence})),ident])

def latest(arguments):
    return public(reconcile(one('SELECT * FROM analysis_jobs WHERE selection_key=%s ORDER BY created_at DESC LIMIT 1',[selection_key(arguments)])))

def status(ident):return public(reconcile(one('SELECT * FROM analysis_jobs WHERE id=%s',[ident])))

def result(ident):
    row=one('SELECT status,result FROM analysis_jobs WHERE id=%s',[ident])
    if not row:return None
    if row['status']!='completed':raise ValueError('This analysis has not completed. Check its job status; do not start a duplicate refresh.')
    return row['result']

def launch_worker(ident):
    flags=(subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP|subprocess.CREATE_NO_WINDOW) if os.name=='nt' else 0
    with (ROOT/'data'/'analysis-worker.log').open('a',encoding='utf-8') as log:
        process=subprocess.Popen([sys.executable,'-B','-m','llm_usage_metrics.analysis_worker',ident],cwd=ROOT,
            stdin=subprocess.DEVNULL,stdout=log,stderr=log,close_fds=True,creationflags=flags,
            start_new_session=os.name!='nt')
    # The Windows venv launcher can have a child PID. The worker overwrites this
    # with its real PID after atomically claiming the queued job.
    execute("UPDATE analysis_jobs SET pid=%s WHERE id=%s AND status='queued'",[process.pid,ident])

def start(arguments):
    arguments=normalize(arguments)
    if arguments['analysis_mode']!='llm':raise ValueError('Background assessment jobs require LLM-assisted mode.')
    if arguments['account']!='__estate__':account_info(arguments['account'])
    if account_info(arguments['llm_account'])['source']!='snowflake':raise ValueError('Select a live Snowflake LLM account to refresh LLM-assisted analysis')
    key=selection_key(arguments)
    with db() as connection:
        # Serialize enqueue requests without holding a database lock during inference.
        connection.execute('SELECT pg_advisory_xact_lock(182736456,hashtext(%s))',[key])
        existing=connection.execute("SELECT * FROM analysis_jobs WHERE selection_key=%s AND status IN ('queued','running')",[key]).fetchone()
        if existing:
            existing=reconcile(existing)
            if existing['status'] in ACTIVE:return public(existing)
        ident=str(uuid4())
        row=connection.execute("INSERT INTO analysis_jobs(id,selection_key,arguments,status) VALUES(%s,%s,%s,'queued') RETURNING *",[ident,key,Jsonb(arguments)]).fetchone()
    try:launch_worker(ident)
    except Exception:
        execute("UPDATE analysis_jobs SET status='failed',finished_at=now(),error=%s WHERE id=%s AND status='queued'",
            ['The analysis worker could not start. Check the local worker log and click Refresh to retry. No model request was started by this job.',ident])
        raise ValueError('The background analysis worker could not start. Check ASTRO worker availability; saved analyses are retained.') from None
    return public(row)

def progress(job_id,**fields):
    if job_id:execute("UPDATE analysis_jobs SET progress=progress||%s,heartbeat=now() WHERE id=%s AND status='running'",[Jsonb(fields),job_id])
