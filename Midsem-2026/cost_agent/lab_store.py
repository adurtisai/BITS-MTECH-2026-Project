"""Durable local ML artifacts. Neither reads nor model selection start computation."""
from fastapi.encoders import jsonable_encoder
import hashlib,json
from shared.db import one,execute,Jsonb

VERSION='cost-lab-v1'

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest()

def key(args):return digest([VERSION,args])

def cached(ident):
    row=one('SELECT result FROM cost_lab_cache WHERE key=%s',[ident])
    return row.get('result')

def save(ident,kind,value):
    value=jsonable_encoder(value)
    execute('INSERT INTO cost_lab_cache(key,kind,result) VALUES(%s,%s,%s) ON CONFLICT(key) DO NOTHING',[ident,kind,Jsonb(value)])
    return value

def publish(args,value):
    value={**jsonable_encoder(value),'settings':args}
    # Keep an immutable full report as well as the latest-selection pointer.
    save(digest([VERSION,'published-report',args,value]),'published-'+args['kind'],value)
    execute('INSERT INTO cost_lab_views(key,account,kind,result) VALUES(%s,%s,%s,%s) ON CONFLICT(key) DO UPDATE SET created_at=now(),result=excluded.result',
        [key(args),args['account'],args['kind'],Jsonb(value)])
    return value

def saved(args):
    row=one('SELECT result,created_at FROM cost_lab_views WHERE key=%s',[key(args)])
    if row:return {**row['result'],'saved_at':row['created_at'].isoformat(),'stored':True}
    return {'available':False,'stored':False,'message':'No saved result for these settings. Click Run or the page Refresh button.'}

def assessment_evidence(account):
    """Compact, read-only context for a later explicit cost/executive AI refresh."""
    from shared.db import rows
    records=rows('SELECT DISTINCT ON (kind) kind,created_at,result FROM cost_lab_views WHERE account=%s ORDER BY kind,created_at DESC',[account])
    output=[]
    for row in records:
        result=row['result'];value={'kind':row['kind'],'saved_at':row['created_at'].isoformat(),
            'settings':result.get('settings',{}),'snapshot':result.get('snapshot'),'notes':result.get('notes',[]),
            'basis':'Previously saved local calculation; derived evidence, not additional raw spend. Check its settings and snapshot before comparing it to the selected window.'}
        if row['kind']=='forecasts':
            value['models']=[{k:v for k,v in n.items() if k not in ('points','holdout')} for n in result.get('nodes',[]) if n['dimension']=='account']
            value['errors']=result.get('errors',[])
        elif row['kind']=='anomalies':
            value['flags']=[{'date':f['date'],'credits':f['credits'],'triggered':f['triggered'],'attribution':f['attribution']} for f in result.get('flags',[])]
            value['benchmark']=result.get('benchmark')
        else:
            for field in ('warehouse','savings_credits','savings_amount','baseline_error_pct','replay_quality','elasticity','validation','validated_events'):
                value[field]=result.get(field)
        output.append(value)
    return output
