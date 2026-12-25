"""Independent process: survives a browser disconnect and an API restart."""
import logging,os,sys
from fastapi.encoders import jsonable_encoder
from shared.db import db,execute,Jsonb

def run_job(ident):
    with db() as connection:
        job=connection.execute("UPDATE analysis_jobs SET status='running',pid=%s,started_at=now(),heartbeat=now() WHERE id=%s AND status='queued' RETURNING arguments",[os.getpid(),ident]).fetchone()
    if not job:return
    try:
        from llm_usage_metrics.workflow import analyze
        result=analyze(**job['arguments'],job_id=ident)
        execute("UPDATE analysis_jobs SET status='completed',result=%s,finished_at=now(),heartbeat=now(),progress=progress||%s WHERE id=%s",
            [Jsonb(jsonable_encoder(result)),Jsonb({'stage':'completed'}),ident])
    except Exception as exc:
        message=str(exc) if isinstance(exc,ValueError) else f'{type(exc).__name__}: analysis failed. Check the local worker log; previous saved analyses were retained.'
        logging.exception('Analysis worker %s failed',ident)
        execute("UPDATE analysis_jobs SET status='failed',error=%s,finished_at=now(),heartbeat=now() WHERE id=%s",[message,ident])

if __name__=='__main__':run_job(sys.argv[1])
