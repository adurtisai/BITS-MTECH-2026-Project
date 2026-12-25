from __future__ import annotations
import json,io,csv,threading
from datetime import datetime,timezone
from typing import Literal
from fastapi import FastAPI,HTTPException,Query,Request
from fastapi.responses import JSONResponse,Response,FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel,Field
from shared.db import one,rows,execute,ROOT,Jsonb
from connections import accounts
from cost_agent import service as cost,ml
from governance_agent import service as governance
from sre_agent import service as sre
from knowledge_graph import service as kg
from llm_usage_metrics import service as metrics
from llm_usage_metrics.workflow import analyze
from executive_dashboard import service as executive

app=FastAPI(title='ASTRO Agentic Snowflake Twin For Reliability And Optimization',version='1.0.0')
_locks={};_guard=threading.Lock();sync_jobs={}

@app.middleware('http')
async def local_requests(request:Request,call_next):
    host=request.headers.get('host','').split(':')[0].lower()
    if host not in ['127.0.0.1','localhost','testserver']:return JSONResponse({'detail':'Local requests only'},400)
    if request.method not in ['GET','HEAD','OPTIONS']:
        origin=request.headers.get('origin')
        if origin and origin not in [f'http://{h}:{p}' for h in ['127.0.0.1','localhost'] for p in [8015,5173]]:return JSONResponse({'detail':'Untrusted request origin'},403)
    response=await call_next(request)
    response.headers['Cache-Control']='no-store';response.headers['X-Content-Type-Options']='nosniff';response.headers['Referrer-Policy']='same-origin'
    return response

@app.exception_handler(ValueError)
async def invalid(request,e):return JSONResponse({'detail':str(e)},422)
@app.exception_handler(Exception)
async def failure(request,e):
    import logging
    logging.getLogger('astro').error('Request failed at %s (%s)',request.url.path,type(e).__name__)
    return JSONResponse({'detail':f'{type(e).__name__}: operation failed. Check database availability, account permissions, and collection status.'},500)

def cached(key,loader,refresh=False):
    from shared.saved_results import saved_result
    return saved_result(key,loader,refresh)

def result(key,loader,refresh=False,account=None,days=None):
    from shared.saved_results import saved_result
    return saved_result(key,loader,refresh,account,days)

@app.get('/api/health')
def health():return {'status':'ok','api_contract_version':1,'persistent_result_cache':True,'database':one('SELECT current_database() name')['name'],'dataset':one('SELECT * FROM dataset_manifest WHERE id=%s',['reference']),
    'capabilities':['cost','cost_ml','governance','sre','knowledge_graph','executive','llm_metrics','snowflake_accounts','comparison']}
@app.get('/api/accounts')
def get_accounts():return {'accounts':accounts.list_accounts(),'default':'snwflk1'}

@app.get('/api/dataset/revision')
def reference_revision():
    from shared.db import dataset_version
    import hashlib
    assessment=one("SELECT details->>'assessment_revision' revision FROM dataset_manifest WHERE id='reference'")
    collections=json.dumps(jsonable_encoder(rows('SELECT id,last_sync FROM accounts ORDER BY id')),sort_keys=True)
    return {'version':dataset_version()+':'+(assessment.get('revision') or '')+':'+hashlib.sha256(collections.encode()).hexdigest()[:16]}

@app.get('/api/results/status')
def results_status(agent:str,account:str='snwflk1',days:int=Query(7,ge=1,le=90),llm_account:str|None=None,tier:Literal['efficient','balanced','intelligent']='efficient'):
    from shared.saved_results import freshness
    scope='__estate__' if agent=='executive' else account
    deterministic=one("SELECT max(created_at) refreshed_at FROM result_cache WHERE value->'selection'->>'account'=%s AND value->'selection'->>'days'=%s AND key LIKE %s",[scope,str(days),('kg' if agent=='knowledge_graph' else agent)+':%'])
    assisted=one("SELECT generated_at refreshed_at,COALESCE(response->>'analysis_generated_at',response->>'generated_at') analyzed_at,response->>'llm_account' source_account FROM llm_memory WHERE agent=%s AND account=%s AND days=%s AND analysis_mode='llm' AND response->>'llm_account'=%s ORDER BY generated_at DESC,id DESC LIMIT 1",[agent,scope,days,llm_account or account])
    if not assisted:
        from llm_usage_metrics.assessment_prompt import PROMPT_VERSION
        assisted=one("SELECT generated_at refreshed_at,COALESCE(response->>'analysis_generated_at',response->>'generated_at') analyzed_at,response->>'llm_account' source_account FROM llm_memory WHERE agent=%s AND account=%s AND days=%s AND analysis_mode='llm' AND response->>'assessment_version'=%s ORDER BY generated_at DESC,id DESC LIMIT 1",[agent,scope,days,PROMPT_VERSION])
    from llm_usage_metrics.source_reuse import saved_executive_view
    shared=saved_executive_view({'agent':agent,'account':scope,'area':'overview','question':'','days':days,'tier':tier,'llm_account':llm_account,'analysis_mode':'llm'})
    if shared and not assisted:
        assisted={'refreshed_at':shared.get('source_refreshed_at'),'analyzed_at':shared.get('analysis_generated_at'),'source_account':shared.get('source_llm_account')}
    return {'data':freshness(scope),'deterministic_refreshed_at':deterministic.get('refreshed_at'),'llm_refreshed_at':assisted.get('refreshed_at'),'llm_analyzed_at':assisted.get('analyzed_at'),'llm_source_account':assisted.get('source_account'),'window_days':days,
        'llm_reused_from_agent':'executive' if shared else None,'llm_shared_sections':shared['incremental']['reused_sections'] if shared else 0,'llm_missing_sections':shared.get('missing_sections',[]) if shared else []}

@app.get('/api/archives')
def archive_history():return {'archives':rows('SELECT * FROM analysis_archive_databases ORDER BY created_at DESC')}

@app.get('/api/archives/{ident}/results')
def archived_results(ident:str,mode:Literal['deterministic','llm']='deterministic',offset:int=Query(0,ge=0)):
    from shared.db import connect
    record=one("SELECT database_name FROM analysis_archive_databases WHERE id=%s AND status='complete'",[ident])
    if not record:raise HTTPException(404,'Archive not found')
    with connect(record['database_name']) as c:
        data=c.execute('SELECT key,created_at,value FROM deterministic_results ORDER BY created_at DESC LIMIT 100 OFFSET %s' if mode=='deterministic' else 'SELECT id,record FROM llm_results ORDER BY id DESC LIMIT 100 OFFSET %s',[offset]).fetchall()
    return {'database':record['database_name'],'mode':mode,'results':data,'offset':offset}

class AccountPayload(BaseModel):
    label:str='';identifier:str;user:str='';role:str='';warehouse:str='';database:str='';schema_name:str=Field(default='',alias='schema');region:str='UNKNOWN'
    authenticator:Literal['snowflake','externalbrowser','oauth','SNOWFLAKE_JWT']='snowflake'
    password:str|None=None;token:str|None=None;private_key:str|None=None;private_key_password:str|None=None
    price:float=Field(default=3,gt=0);currency:str='USD';model:str='';reference_account:str='snwflk1';llm_rates:dict={}
@app.post('/api/accounts')
def add_account(p:AccountPayload):return accounts.save(p.model_dump(by_alias=True))
@app.put('/api/accounts/{account}')
def edit_account(account:str,p:AccountPayload):return accounts.save(p.model_dump(by_alias=True),account)
@app.delete('/api/accounts/{account}')
def remove_account(account:str):
    if one('SELECT source FROM accounts WHERE id=%s',[account]).get('source')=='reference':raise HTTPException(422,'Reference accounts belong to the reference dataset.')
    execute('DELETE FROM accounts WHERE id=%s',[account]);return {'removed':account}
@app.post('/api/accounts/{account}/test')
def test_account(account:str):
    return accounts.test(account)
@app.post('/api/accounts/{account}/sync')
def sync_account(account:str):
    from connections.sync import sync
    if one('SELECT source FROM accounts WHERE id=%s',[account]).get('source')!='snowflake':return {'status':'ready','message':'Reference data is already stored in PostgreSQL.'}
    if sync_jobs.get(account,{}).get('status')=='running':return sync_jobs[account]
    sync_jobs[account]={'status':'running','account':account}
    def work():
        try:
            result=sync(account);sync_jobs[account]={'status':'complete','result':result}
        except Exception as e:sync_jobs[account]={'status':'error','message':f'Connection or collection failed ({type(e).__name__}). Verify credentials and permissions.'}
    threading.Thread(target=work,daemon=True).start();return sync_jobs[account]
@app.get('/api/accounts/{account}/sync')
def sync_status(account:str):return sync_jobs.get(account,{'status':'idle'})

class CostLabPayload(BaseModel):
    account:str
    kind:Literal['forecasts','anomalies','twin']='forecasts'
    days:int=Field(default=7,ge=1,le=400)
    horizon:Literal[14,30,90]=30
    tenant:str|None=None
    environment:str|None=None
    service:str|None=None
    benchmark_account:Literal['snwflk1','snwflk2','snwflk3']='snwflk1'
    warehouse:str=''
    target_size:Literal['X-Small','Small','Medium','Large','X-Large','2X-Large','3X-Large','4X-Large']='Small'
    auto_suspend:int=Field(default=60,ge=0,le=86400)
    concurrency:int=Field(default=8,ge=1,le=64)
    elasticity:float=Field(default=.7,ge=0,le=1.5)
    resume_seconds:float=Field(default=3,ge=0,le=300)
    rate_multiplier:float=Field(default=1,gt=0,le=10)
    refresh:bool=False

    def selection(self):
        value=self.model_dump()
        common=['account','kind']
        fields={'forecasts':['horizon','tenant','environment','service'],
            'anomalies':['days','tenant','environment','service','benchmark_account'],
            'twin':['days','warehouse','target_size','auto_suspend','concurrency','elasticity','resume_seconds','rate_multiplier']}[self.kind]
        return {k:(value[k] or None) if k in ('tenant','environment','service') else value[k] for k in common+fields}

@app.get('/api/cost/lab')
def cost_lab_saved(account:str='snwflk1',kind:Literal['forecasts','anomalies','twin']='forecasts',days:int=7,horizon:int=30,
    tenant:str|None=None,environment:str|None=None,service:str|None=None,benchmark_account:str='snwflk1',warehouse:str='',
    target_size:str='Small',auto_suspend:int=60,concurrency:int=8,elasticity:float=.7,resume_seconds:float=3,rate_multiplier:float=1):
    from cost_agent.lab_store import saved
    from cost_agent.lab_jobs import latest
    p=CostLabPayload(**locals());args=p.selection()
    return {**saved(args),'job':latest(args)}

@app.post('/api/cost/lab/jobs',status_code=202)
def cost_lab_start(p:CostLabPayload):
    if not p.refresh:raise ValueError('Explicit Refresh is required; opening the page never runs a model.')
    if p.kind=='twin' and not p.warehouse:raise ValueError('Select a warehouse for replay.')
    from cost_agent.lab_jobs import start
    return start(p.selection())

@app.get('/api/cost/lab/jobs/{ident}')
def cost_lab_status(ident:str):
    from cost_agent.lab_jobs import status
    value=status(ident)
    if not value:raise HTTPException(404,'Cost ML job not found')
    return value

@app.post('/api/cost/lab/jobs/{ident}/stop')
def cost_lab_stop(ident:str):
    from cost_agent.lab_jobs import cancel
    value=cancel(ident)
    if not value:raise HTTPException(404,'Cost ML job not found')
    return value

@app.get('/api/cost/lab/warehouses')
def cost_lab_warehouses(account:str='snwflk1'):
    from shared.db import account_info
    account_info(account)
    return {'warehouses':rows('SELECT name,type,size,auto_suspend,max_clusters,generation FROM warehouses WHERE account=%s ORDER BY name',[account])}

class ForecastComparisonPayload(BaseModel):
    account:str
    tenant:str|None=None
    environment:str|None=None
    service:str|None=None
    include_native:bool=False
    execution_account:str|None=None
    database:str=''
    schema_name:str=Field(default='',alias='schema')
    refresh:bool=False

@app.get('/api/cost/ml/comparison')
def forecast_comparison(account:str='snwflk1',tenant:str|None=None,environment:str|None=None,service:str|None=None):
    from cost_agent.forecast_comparison import saved_view
    return saved_view({'account':account,'tenant':tenant,'environment':environment,'service':service})

@app.post('/api/cost/ml/comparison/jobs',status_code=202)
def forecast_comparison_start(p:ForecastComparisonPayload):
    if not p.refresh:raise ValueError('Click Refresh explicitly to calculate forecasts.')
    from cost_agent.forecast_jobs import start
    args=p.model_dump(by_alias=True);args.pop('refresh')
    return start(args)

@app.get('/api/cost/ml/comparison/jobs/latest')
def forecast_comparison_latest(account:str='snwflk1',include_native:bool=False,tenant:str|None=None,environment:str|None=None,service:str|None=None):
    from cost_agent.forecast_jobs import latest
    return {'job':latest({'account':account,'include_native':include_native,'tenant':tenant,'environment':environment,'service':service})}

@app.get('/api/cost/ml/comparison/jobs/{ident}')
def forecast_comparison_status(ident:str):
    from cost_agent.forecast_jobs import status
    value=status(ident)
    if not value:raise HTTPException(404,'Forecast comparison job not found')
    return value

@app.get('/api/cost/{section}')
def get_cost(section:str,account:str='snwflk1',days:int=Query(30,ge=1,le=400),mode:Literal['deterministic','ml']='deterministic',tenant:str|None=None,environment:str|None=None,service:str|None=None,by:str='user_name',refresh:bool=False):
    filters={'tenant':tenant,'environment':environment,'service':service}
    def load():
        if section in ['overview','summary']:return cost.overview(account,days,**filters) if section=='overview' else cost.summary(account,days,**filters)
        if section=='anomalies':return ml.anomalies(account,min(days,90),**filters) if mode=='ml' else {'anomalies':cost.anomalies(account,min(days,90),**filters)}
        if section=='forecast':return ml.forecast(account,days,mode,**filters)
        if section=='savings':return cost.savings(account,days)
        if section=='optimizations':return cost.optimizations(account,days)
        if section=='warehouses':return {'warehouses':cost.warehouse_profiles(account,days)}
        if section=='top-spenders':return {'items':cost.top_spenders(account,days,by)}
        if section=='ml-metrics':return ml.metrics(account,refresh)
        raise HTTPException(404,'Unknown cost section')
    return result('cost:'+json.dumps([section,account,days,mode,filters,by],sort_keys=True),load,refresh,account,days)
@app.get('/api/governance/{area}')
def get_governance(area:str,account:str='snwflk1',days:int=Query(7,ge=1,le=90),refresh:bool=False):
    if area not in [*governance.AREAS,'overview']:raise HTTPException(404,'Unknown governance area')
    return result(f'governance:{account}:{area}:{days}',lambda:governance.overview(account,days) if area=='overview' else governance.area(account,area,days),refresh,account,days)
@app.get('/api/sre/dashboard')
def sre_dashboard(account:str='snwflk1',days:int=Query(7,ge=1,le=90),refresh:bool=False):return result(f'sre:{account}:{days}',lambda:sre.dashboard(account,days),refresh,account,days)
@app.post('/api/sre/health')
def sre_health(account:str='snwflk1',days:int=Query(1,ge=1,le=90)):return sre.health(account,True,refresh_live=True,days=days)

class SreTriage(BaseModel):
    account:str;status:Literal['open','investigating','resolved'];note:str=Field(default='',max_length=2000)
class SrePlan(BaseModel):
    account:str;kind:Literal['resize','resume','task','unlock'];object:str=Field(min_length=1,max_length=1000)
    target:str|None=None;incident:str|None=None
class SreApproval(BaseModel):
    account:str;approved:Literal[True]
@app.post('/api/sre/incidents/{incident}/triage')
def sre_triage(incident:str,p:SreTriage):
    from sre_agent.operations import triage
    return triage(p.account,incident,p.status,p.note)
@app.post('/api/sre/actions')
def sre_plan(p:SrePlan):
    from sre_agent.operations import prepare
    return prepare(p.account,p.kind,p.object,p.target,p.incident)
@app.post('/api/sre/actions/{action}/approve')
def sre_approve(action:str,p:SreApproval):
    from sre_agent.operations import approve
    return approve(p.account,action)
@app.get('/api/executive/overview')
def executive_overview(days:int=Query(7,ge=1,le=90),refresh:bool=False):return result(f'executive:{days}',lambda:executive.overview(days),refresh,'__estate__',days)
@app.get('/api/kg/snapshot')
def graph(account:str='snwflk1',search:str='',kind:str|None=None,tenant:str|None=None,application:str|None=None,limit:int=Query(180,ge=10,le=500),model:bool=True,refresh:bool=False,days:int=Query(7,ge=1,le=90)):
    key='kg:snapshot:'+json.dumps([account,days,search,kind,tenant,application,limit,model])
    return result(key,lambda:kg.snapshot(account,search,kind,tenant,application,limit,model),refresh,account,days)
@app.get('/api/kg/neighborhood')
def neighborhood(node:str,account:str='snwflk1',depth:int=Query(2,ge=1,le=4),model:bool=True):return kg.neighborhood(account,node,depth,model)
@app.get('/api/kg/insights')
def insights(account:str='snwflk1',refresh:bool=False,days:int=Query(7,ge=1,le=90)):return result(f'kg:{account}:{days}',lambda:kg.insights(account),refresh,account,days)
@app.get('/api/kg/model-insights')
def model_insights():
    from knowledge_graph.provisioning import inspect
    return inspect()
@app.get('/api/kg/compare')
def graph_compare(account:str='snwflk1'):return kg.compare(account)
@app.get('/api/kg/principal')
def principal(name:str,account:str='snwflk1'):return kg.user_view(account,name)
@app.post('/api/kg/build')
def build_graph(account:str='snwflk1'):
    from knowledge_graph.build import build
    return build(account)
@app.get('/api/llm/dashboard')
def llm_dashboard(agent:str|None=None,account:str|None=None,days:int=Query(7,ge=1,le=90),provider:str|None=None,refresh:bool=False):return result('llm:'+json.dumps([agent,account,days,provider]),lambda:metrics.dashboard(agent,account,days,provider),refresh,account or '__estate__',days)
class AnalysisPayload(BaseModel):
    refresh:bool=False
    analysis_mode:Literal['llm','deterministic','auto']='llm'
    llm_account:str|None=Field(default=None,min_length=1)
    agent:Literal['cost','governance','sre','knowledge_graph','executive'];account:str='snwflk1';area:str='overview';question:str=Field(default='',max_length=6000);days:int=Field(default=7,ge=1,le=90);tier:Literal['efficient','balanced','intelligent']='efficient'
@app.post('/api/analyze')
def analysis(p:AnalysisPayload):
    from llm_usage_metrics.workflow import stored_analysis
    args=p.model_dump();refresh=args.pop('refresh')
    if p.agent=='executive':args['account']='__estate__'
    if not refresh:
        saved=stored_analysis(p.agent,args['account'],p.area,p.llm_account,p.days,p.analysis_mode,p.tier,p.question)
        return saved.get('response') or {'empty':True,'message':'No saved analysis for this selection. Click Refresh.'}
    if p.analysis_mode=='auto':raise ValueError('Choose deterministic or LLM-assisted analysis explicitly')
    return analyze(**args)
@app.get('/api/analysis/stored')
def stored(agent:str,account:str='snwflk1',area:str='overview',llm_account:str|None=None,days:int=Query(7,ge=1,le=90),analysis_mode:Literal['llm','deterministic','auto']='llm',tier:Literal['efficient','balanced','intelligent']='efficient',question:str=''):
    from llm_usage_metrics.workflow import stored_analysis
    return stored_analysis(agent,'__estate__' if agent=='executive' else account,area,llm_account,days,analysis_mode,tier,question)

@app.post('/api/analysis/jobs',status_code=202)
def start_analysis_job(p:AnalysisPayload):
    if not p.refresh:raise ValueError('Click Refresh explicitly to start a background assessment.')
    from llm_usage_metrics.analysis_jobs import start
    arguments=p.model_dump();arguments.pop('refresh')
    return start(arguments)

@app.get('/api/analysis/jobs/latest')
def latest_analysis_job(agent:str,account:str='snwflk1',area:str='overview',question:str='',days:int=Query(7,ge=1,le=90),tier:str='efficient',llm_account:str|None=None,analysis_mode:str='llm'):
    from llm_usage_metrics.analysis_jobs import latest
    return {'job':latest({'agent':agent,'account':account,'area':area,'question':question,'days':days,'tier':tier,'llm_account':llm_account,'analysis_mode':analysis_mode})}

@app.get('/api/analysis/jobs/{ident}/result')
def analysis_job_result(ident:str):
    from llm_usage_metrics.analysis_jobs import result
    value=result(ident)
    if value is None:raise HTTPException(404,'Analysis job not found')
    return value

@app.get('/api/analysis/jobs/{ident}/partial')
def analysis_job_partial(ident:str):
    from llm_usage_metrics.analysis_jobs import partial_result
    value=partial_result(ident)
    if value is None:raise HTTPException(404,'Analysis job not found')
    return value

@app.get('/api/analysis/jobs/{ident}')
def analysis_job_status(ident:str):
    from llm_usage_metrics.analysis_jobs import status
    value=status(ident)
    if value is None:raise HTTPException(404,'Analysis job not found')
    return value
@app.post('/api/accounts/{account}/llm-test')
def test_llm_account(account:str,tier:Literal['efficient','balanced','intelligent']='efficient'):
    from llm_usage_metrics.workflow import test_access
    return test_access(account,tier)
@app.get('/api/comparison')
def compare(account:str,reference:str='snwflk1',days:int=Query(7,ge=1,le=90),refresh:bool=False):
    return result(f'comparison:{account}:{reference}:{days}',lambda:comparison_data(account,reference,days),refresh,account,days)

def comparison_data(account,reference,days):
    left=cost.summary(account,days);right=cost.summary(reference,days);lw=governance.workload(account,days);rw=governance.workload(reference,days);data=[]
    for name,a,b in [('Credits',left['kpis']['credits'],right['kpis']['credits']),('Cost USD',left['kpis']['usd'],right['kpis']['usd']),('Workload score',lw['scores']['overall'],rw['scores']['overall'])]:data.append({'metric':name,'account_value':a,'reference_value':b,'difference':a-b,'difference_pct':100*(a-b)/b if b else None})
    return {'account':account,'reference':reference,'metrics':data,'notes':['The same formulas and window length are applied to both datasets. Account size and workload mix affect differences.','Reference data uses its recorded anchor; connected data uses the current date.'],'graph_drift':kg.compare(account)}
@app.get('/api/export/{dataset}')
def export(dataset:str,account:str='snwflk1',days:int=Query(30,ge=1,le=90)):
    if dataset=='cost':data=cost.summary(account,days)['daily']
    elif dataset=='findings':data=governance.overview(account,days)['findings']
    elif dataset=='llm':data=metrics.dashboard(account=account,days=days)['calls']
    elif dataset=='graph':data=kg.snapshot(account,limit=500)['nodes']
    else:raise HTTPException(404,'Unknown export')
    stream=io.StringIO();fields=list(dict.fromkeys(k for row in data for k in row));writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
    for row in data:writer.writerow({k:('\\'+str(v) if isinstance(v,str) and v[:1] in ['=','+','-','@'] else v) for k,v in row.items()})
    return Response(stream.getvalue(),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="astro-{dataset}.csv"'})
@app.post('/api/cache/clear')
def clear_cache():
    from shared.analysis_archive import archive_before_collection
    archive=archive_before_collection([],'manual_cache_clear')
    execute('DELETE FROM result_cache');return {'cleared':True,'archive':archive}
DIST=ROOT/'portal/dist'
if DIST.exists():app.mount('/assets',StaticFiles(directory=DIST/'assets'),name='assets')
@app.get('/{path:path}')
def portal(path:str):
    if path.startswith('api/'):raise HTTPException(404,'Unknown endpoint')
    if not (DIST/'index.html').exists():return JSONResponse({'detail':'Build the portal with start.ps1 -Build'},503)
    return FileResponse(DIST/'index.html')
