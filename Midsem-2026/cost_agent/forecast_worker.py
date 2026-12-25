import logging,os,sys
from shared.db import one,execute
from cost_agent.forecast_jobs import progress
from cost_agent.forecast_comparison import calculate

def run(ident):
    row=one("UPDATE cost_forecast_jobs SET status='running',pid=%s,started_at=now(),heartbeat=now() WHERE id=%s AND status='queued' RETURNING arguments",[os.getpid(),ident])
    if not row:return
    try:
        calculate(row['arguments'],lambda **kw:progress(ident,**kw))
        execute("UPDATE cost_forecast_jobs SET status='completed',finished_at=now(),heartbeat=now() WHERE id=%s",[ident])
    except Exception as exc:
        logging.exception('Forecast comparison failed: %s',ident)
        error=str(exc) if isinstance(exc,ValueError) else f'{type(exc).__name__}: forecast calculation failed. Previous saved results remain available.'
        execute("UPDATE cost_forecast_jobs SET status='failed',finished_at=now(),error=%s WHERE id=%s",[error,ident])

if __name__=='__main__':run(sys.argv[1])
