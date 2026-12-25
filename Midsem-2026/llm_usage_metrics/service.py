from datetime import datetime,timedelta,timezone
from shared.db import rows,one,anchor

def dashboard(agent=None,account=None,days=7,provider=None):
    # History windows include both seeded midnight records and today's interactive calls.
    end=max(datetime.now(timezone.utc),datetime.combine(anchor()+timedelta(days=1),datetime.min.time(),timezone.utc))
    start=end-timedelta(days=days);where='started_at>=%s AND started_at<%s';args=[start,end]
    for col,val in [('agent',agent),('account',account),('provider',provider)]:
        if val:where+=f' AND {col}=%s';args.append(val)
    sql=f'''SELECT count(*) calls,coalesce(sum(prompt_tokens),0) prompt_tokens,coalesce(sum(completion_tokens),0) completion_tokens,
        coalesce(sum(total_tokens),0) tokens,sum(credits) credits,sum(cost_usd) cost_usd,
        avg(latency_ms) avg_latency_ms,percentile_cont(.5) WITHIN GROUP(ORDER BY latency_ms) p50_latency_ms,
        percentile_cont(.95) WITHIN GROUP(ORDER BY latency_ms) p95_latency_ms,
        percentile_cont(.99) WITHIN GROUP(ORDER BY latency_ms) p99_latency_ms,
        count(*) FILTER(WHERE status='error') errors,count(*) FILTER(WHERE credits IS NULL) unpriced_calls,
        count(*) FILTER(WHERE attempt>1) retries,count(*) FILTER(WHERE fallback) fallbacks,count(DISTINCT model) active_models
        FROM llm_calls WHERE {where}'''
    k=one(sql,args);prev=one(sql,[start-timedelta(days=days),start,*args[2:]])
    k['error_rate_pct']=100*k['errors']/k['calls'] if k['calls'] else 0
    k['credits_per_1k_tokens']=1000*k['credits']/k['tokens'] if k['tokens'] and k['credits'] is not None else None
    delta={key:100*(k[key]-prev[key])/prev[key] if isinstance(prev.get(key),(int,float)) and prev[key] and k.get(key) is not None else None for key in ['calls','tokens','credits','cost_usd','avg_latency_ms','errors']}
    breakdown={dim:rows(f'''SELECT {dim} name,count(*) calls,sum(total_tokens) tokens,sum(credits) credits,sum(cost_usd) cost_usd,
        avg(latency_ms) avg_latency_ms,count(*) FILTER(WHERE status='error') errors FROM llm_calls WHERE {where} GROUP BY 1 ORDER BY calls DESC''',args) for dim in ['agent','account','llm_account','model','purpose','tier','status','error_kind','provider']}
    trend=rows(f"SELECT (started_at AT TIME ZONE 'UTC')::date AS day,count(*) calls,sum(total_tokens) tokens,sum(credits) credits FROM llm_calls WHERE {where} GROUP BY 1 ORDER BY 1",args)
    calls=rows(f'SELECT * FROM llm_calls WHERE {where} ORDER BY started_at DESC LIMIT 500',args)
    return {'kpis':k,'delta':delta,'previous':prev,'breakdown':breakdown,'daily':trend,'calls':calls,
        'notes':['Credit amounts use the configured planning rate card and are estimates; unpriced calls are excluded from credit totals.','Reference analysis records are labelled separately from Snowflake Cortex calls.'],'schema_version':2,'window_days':days}
