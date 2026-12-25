"""Independent labelled scenarios: does not overwrite collected operating history."""
from datetime import date,timedelta
import numpy as np
from shared.db import db,Jsonb

ACCOUNTS=('snwflk1','snwflk2','snwflk3')
FEATURES=['log_credits','weekday_ratio','daily_change','log_queries','log_execution_seconds','log_queue_seconds','log_spill_gb','active_warehouses']

def feature_vector(credits,baseline,previous,queries,execution,queue,spill,warehouses):
    return [float(np.log1p(max(0,credits))),float(credits/max(baseline,.01)),float((credits-previous)/max(previous,.01)),
        float(np.log1p(max(0,queries))),float(np.log1p(max(0,execution))),float(np.log1p(max(0,queue))),
        float(np.log1p(max(0,spill))),float(warehouses)]

def records(account,seed,anchor):
    rng=np.random.default_rng(seed+ACCOUNTS.index(account)*1001)
    for i in range(420):
        day=anchor-timedelta(days=420-i);split='train' if i<240 else 'validation' if i<330 else 'test'
        baseline=120*(1 if day.weekday()<5 else .5)*(1+.0005*i)
        for replicate in range(4):
            credits=baseline*rng.lognormal(0,.07);previous=baseline*rng.lognormal(0,.08)
            q=1000*rng.lognormal(0,.08);execution=q*2;queue=q*.015;spill=rng.uniform(0,.1);warehouses=8
            scenario='normal';label=False
            if rng.random()<.10:
                label=True;scenario=str(rng.choice(['cost_spike','queue_burst','spill','runaway_query','combined']))
                if scenario in ('cost_spike','combined'):credits*=rng.uniform(2.2,4.5)
                if scenario in ('queue_burst','combined'):queue*=rng.uniform(30,100)
                if scenario in ('spill','combined'):spill+=rng.uniform(10,100)
                if scenario=='runaway_query':execution*=8;credits*=1.7
            vector=feature_vector(credits,baseline,previous,q,execution,queue,spill,warehouses)
            yield (account,f'labelled-v1-{seed}-{anchor}',f'{i:03d}-{replicate}',day,split,Jsonb(vector),label,scenario,
                Jsonb({'synthetic':True,'injected':label,'warehouse':f'BENCH_WH_{replicate}','user':f'BENCH_USER_{replicate}',
                    'query_id':f'BENCH_{account}_{i}_{replicate}','seed':seed,'feature_names':FEATURES}))

def generate_for_account(c,account,seed,anchor):
    if account not in ACCOUNTS:raise ValueError('Benchmark generation is restricted to snwflk1, snwflk2, snwflk3.')
    source=c.execute('SELECT source FROM accounts WHERE id=%s',[account]).fetchone()
    if not source or source['source']!='reference':raise ValueError('Benchmark account must be an existing reference account. Live accounts are excluded.')
    version=f'labelled-v1-{seed}-{anchor}'
    with c.cursor().copy('COPY ml_anomaly_benchmark(account,version,sample_id,usage_date,split,features,label,scenario,truth) FROM STDIN') as cp:
        for row in records(account,seed,anchor):cp.write_row(row)
    return version

def generate(seed=20261224,anchor=None):
    anchor=anchor or date.today();counts={}
    with db() as c:
        c.execute('SELECT pg_advisory_xact_lock(182736466)')
        for account in ACCOUNTS:
            version=f'labelled-v1-{seed}-{anchor}'
            if not c.execute('SELECT 1 FROM ml_anomaly_benchmark WHERE account=%s AND version=%s LIMIT 1',[account,version]).fetchone():
                generate_for_account(c,account,seed,anchor)
            counts[account]=c.execute('SELECT count(*) n,count(*) FILTER(WHERE label) anomalies FROM ml_anomaly_benchmark WHERE account=%s AND version=%s',[account,version]).fetchone()
    return {'version':version,'accounts':counts,'synthetic':True,'operational_data_unchanged':True}
