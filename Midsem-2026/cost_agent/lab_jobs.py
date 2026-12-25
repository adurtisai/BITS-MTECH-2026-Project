"""Independent, cancellable background workers with durable progress/checkpoints."""
import os,sys,subprocess,threading
from uuid import uuid4
from datetime import datetime,timezone
from shared.db import one,execute,db,connect,Jsonb,ROOT,account_info
from cost_agent.lab_store import key,publish
from llm_usage_metrics.analysis_jobs import alive

class Cancelled(Exception):pass

def public(r):return {k:r.get(k) for k in ('id','status','created_at','started_at','finished_at','progress','error','cancel_requested')} if r else None

def status(ident):
    r=one('SELECT * FROM cost_lab_jobs WHERE id=%s',[ident])
    if r and r['status'] in ('queued','running') and not alive(r['pid']) and (datetime.now(timezone.utc)-r['heartbeat']).total_seconds()>60:
        execute("UPDATE cost_lab_jobs SET status='interrupted',finished_at=now(),error='Worker stopped; successful checkpoints remain saved. Run again to resume.' WHERE id=%s",[ident])
        r=one('SELECT * FROM cost_lab_jobs WHERE id=%s',[ident])
    return public(r)

def latest(args):
    r=one('SELECT id FROM cost_lab_jobs WHERE selection_key=%s ORDER BY created_at DESC LIMIT 1',[key(args)])
    return status(r['id']) if r else None

def launch(ident):
    flags=subprocess.CREATE_NO_WINDOW|subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP if os.name=='nt' else 0
    with (ROOT/'data'/'cost-lab-worker.log').open('a',encoding='utf-8') as log:
        env={**os.environ,'OMP_NUM_THREADS':'2','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1','TOKENIZERS_PARALLELISM':'false'}
        p=subprocess.Popen([sys.executable,'-B','-u','-m','cost_agent.lab_jobs',ident],cwd=ROOT,stdin=subprocess.DEVNULL,
            stdout=log,stderr=log,creationflags=flags,start_new_session=os.name!='nt',close_fds=True,env=env)
    execute("UPDATE cost_lab_jobs SET pid=%s WHERE id=%s AND status='queued'",[p.pid,ident])

def start(args):
    account_info(args['account']);ident=uuid4().hex;selection=key(args)
    with db() as c:
        c.execute('SELECT pg_advisory_xact_lock(182736465,hashtext(%s))',[selection])
        old=c.execute("SELECT id FROM cost_lab_jobs WHERE selection_key=%s AND status IN ('queued','running')",[selection]).fetchone()
        if old and status(old['id'])['status'] in ('queued','running'):return status(old['id'])
        r=c.execute("INSERT INTO cost_lab_jobs(id,selection_key,arguments) VALUES(%s,%s,%s) RETURNING *",[ident,selection,Jsonb(args)]).fetchone()
    try:launch(ident)
    except Exception:
        execute("UPDATE cost_lab_jobs SET status='failed',finished_at=now(),error='Worker could not start; no models were run.' WHERE id=%s",[ident]);raise
    return public(r)

def cancel(ident):
    execute("UPDATE cost_lab_jobs SET cancel_requested=true WHERE id=%s AND status IN ('queued','running')",[ident])
    return status(ident)

def run(ident):
    r=one("UPDATE cost_lab_jobs SET status='running',started_at=now(),pid=%s WHERE id=%s AND status='queued' RETURNING *",[os.getpid(),ident])
    if not r:return
    stop=threading.Event()
    def heartbeat():
        while not stop.wait(5):
            try:execute('UPDATE cost_lab_jobs SET heartbeat=now() WHERE id=%s',[ident])
            except Exception:pass
    t=threading.Thread(target=heartbeat,daemon=True);t.start()
    def progress(**fields):
        if one('SELECT cancel_requested FROM cost_lab_jobs WHERE id=%s',[ident]).get('cancel_requested'):raise Cancelled()
        execute('UPDATE cost_lab_jobs SET progress=progress||%s,heartbeat=now() WHERE id=%s',[Jsonb(fields),ident])
    try:
        args=r['arguments']
        # Serialize heavy work before importing NumPy/Torch. Waiting workers stay small.
        # A session lock is automatically released on crash/restart.
        with connect(autocommit=True) as lease:
            while not lease.execute('SELECT pg_try_advisory_lock(182736467) locked').fetchone()['locked']:
                progress(stage='waiting_for_local_compute');stop.wait(2)
            try:
                progress(stage='loading')
                if args['kind']=='forecasts':
                    from cost_agent.advanced_forecast import calculate
                elif args['kind']=='anomalies':
                    from cost_agent.advanced_anomaly import calculate
                else:
                    from cost_agent.twin import calculate
                value=calculate(args,progress);progress(stage='saving');publish(args,value)
            finally:lease.execute('SELECT pg_advisory_unlock(182736467)')
        execute("UPDATE cost_lab_jobs SET status='completed',finished_at=now(),progress=progress||jsonb_build_object('stage','completed','completed',coalesce(progress->'total',progress->'completed','0'::jsonb)) WHERE id=%s",[ident])
    except Cancelled:
        execute("UPDATE cost_lab_jobs SET status='cancelled',finished_at=now(),error='Stopped at a checkpoint. Saved models and the previous report were retained.' WHERE id=%s",[ident])
    except Exception as e:
        import traceback;traceback.print_exc()
        message=str(e) if isinstance(e,ValueError) else f'{type(e).__name__}: calculation failed. Saved checkpoints remain available.'
        execute("UPDATE cost_lab_jobs SET status='failed',finished_at=now(),error=%s WHERE id=%s",[message,ident])
    finally:stop.set();t.join(timeout=6)

if __name__=='__main__':run(sys.argv[1])
