from datetime import timedelta
from data_foundation.generate import rng_for,copy

def seed_calls(c,account,now,seed):
    r=rng_for(seed,account,'telemetry')
    for agent,base in [('cost',2100),('governance',1750),('sre',400),('knowledge_graph',180),('executive',240)]:
        n=int(base*({'snwflk1':.45,'snwflk2':.35,'snwflk3':.20}[account]))
        calls=[];workflows=[];runs=[];tools=[]
        for i in range(n):
            ident=f'REF-{account}-{agent}-{i+1:05d}';dt=now-timedelta(days=int(r.integers(0,90)),seconds=int(r.integers(1,86400)))
            prompt=int(r.integers(2000,18000));completion=int(r.integers(150,2800));latency=float(r.lognormal(7.65,.75))
            err=['timeout','rate_limited','invalid_json','model_unavailable','permission_denied','max_tokens'][i%6] if i%31==0 else None
            model=['claude-haiku-4-5','claude-haiku-4-5','llama3.1-70b','unpriced-model'][i%4]
            # Planning rates, explicitly labelled estimates. No fabricated invoice amounts.
            credits=None if model=='unpriced-model' else (prompt*.3+completion*1.5)/1e6
            purpose=['tool_routing','plan','answer','report','detect','predict','triage','repair','incremental','executive_account','executive_synth'][i%11]
            status='error' if err else 'success';end=dt+timedelta(milliseconds=latency)
            calls.append((ident,ident,ident,agent,account,dt,model,'reference',purpose,'balanced' if i%10>6 else 'efficient',prompt,completion,prompt+completion,latency,status,err,2 if i%25==0 else 1,i%50==0,credits,None if credits is None else credits*3,True,'planning-v1'))
            workflows.append((ident,agent,account,dt,end,status));runs.append((ident,ident,agent,account,purpose,dt,end,status));tools.append((ident,ident,'collect_evidence',dt,latency*.15,status))
        copy(c,'llm_calls','id,workflow_id,agent_run_id,agent,account,started_at,model,provider,purpose,tier,prompt_tokens,completion_tokens,total_tokens,latency_ms,status,error_kind,attempt,fallback,credits,cost_usd,estimated,rate_version',calls)
        copy(c,'workflow_runs','id,agent,account,started_at,ended_at,status',workflows)
        copy(c,'agent_runs','id,workflow_id,agent,account,purpose,started_at,ended_at,status',runs)
        copy(c,'tool_calls','id,agent_run_id,tool,started_at,latency_ms,status',tools)
