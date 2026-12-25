"""Validate stored records against independent calculations; report actual scenario coverage."""
import json,hashlib
from datetime import timedelta,datetime,timezone
from fastapi.encoders import jsonable_encoder
from shared.db import rows,one,ROOT,anchor
from cost_agent import service as cost,ml
from governance_agent.service import AREAS,area
from knowledge_graph.service import insights,compare
from sre_agent.service import health
from data_foundation.universe import ACCOUNTS

def validate():
    report={'checked_at':datetime.now(timezone.utc).isoformat(),'anchor':str(anchor()),'accounts':{},'coverage':{},'checks':[]}
    for account,*_ in ACCOUNTS:
        hourly=one('SELECT sum(credits) n FROM metering WHERE account=%s',[account])['n'];daily=one('SELECT sum(credits) n FROM daily_cost WHERE account=%s',[account])['n']
        assert abs(hourly-daily)<.01,f'{account}: daily reconciliation failed'
        value=cost.summary(account,30);independent=sum(r['credits'] for r in rows('SELECT credits FROM daily_cost WHERE account=%s AND usage_date>=%s AND usage_date<%s',[account,anchor()-timedelta(days=30),anchor()]))
        assert abs(value['kpis']['credits']-independent)<.01
        rollups={k:sum(r['credits'] for r in data) for k,data in value['breakdown'].items()}
        for total in rollups.values():assert abs(total-value['kpis']['credits'])<.01
        scenario={}
        for name in AREAS:
            response=area(account,name,7)
            for f in response['findings']:
                scenario[f['type']]=scenario.get(f['type'],0)+1
                report['coverage'].setdefault(f['type'],set()).add(account)
            if name=='workload':
                scores=response['scores'];assert scores['overall']==round(sum(v for k,v in scores.items() if k!='overall')/5)
        for f in cost.savings(account,30)['findings']:report['coverage'].setdefault(f['type'],set()).add(account)
        graph=compare(account);assert graph['expected_edges']==graph['matched_edges']+len(graph['missing_in_snowflake'])
        h=health(account);m=ml.metrics(account)
        report['accounts'][account]={'credits_30d':value['kpis']['credits'],'usd_30d':value['kpis']['usd'],'reconciled':True,'scenario_counts':scenario,'health':h['status'],'graph':{k:v for k,v in graph.items() if not isinstance(v,list)},'ml_forecast_metrics':m.get('forecast',{}).get('overall',{})}
    manifest=one("SELECT details FROM dataset_manifest WHERE id='reference'")
    report['rows']=manifest.get('details',{}).get('rows',{})
    report['coverage']={k:sorted(v) for k,v in sorted(report['coverage'].items())}
    report['checks']=['hourly-to-daily credit reconciliation','independent 30-day credit totals','all five spend breakdown totals','workload score arithmetic','graph relationship partition','forecast backtests measured from held-out data']
    from knowledge_graph.provisioning import inspect
    model=inspect();report['permission_model']={'tenants':len(model['tenants']),'app_models':len(model['app_models']),'defects':[f['type'] for f in model['defects']]}
    required={'REMOTE_SPILL','LOCAL_SPILL','QUEUEING','POOR_PRUNING','REPEATED_QUERY_ERROR','TASK_FAILING_NOW','TASK_INTERMITTENT','LOAD_ERRORS','DT_REFRESH_FAILED','NO_SCHEDULE','SECONDARY_SUSPENDED','STALE_GROUP','RPO_BREACH','RPO_ASSURANCE','REFRESH_FAILED','NO_SECONDARY','NO_RECENT_REFRESH','AUTH_FAILURE_STORM','PRINCIPAL_LOCKED_OUT','SERVICE_USER_FAILING','RUNNING_NOW_24H','CONTINUOUS_24H','LONG_RUN','NO_AUTO_SUSPEND','HIGH_AUTO_SUSPEND','LONG_QUERY','LONG_SQL','PROVISIONING_WAIT','QUEUED_LOAD','BLOCKED_LOAD','UNDERUTILIZED','IDLE_WAREHOUSE','LONG_AUTO_SUSPEND','OVERSIZED_WAREHOUSE','SCALING_POLICY','NO_RESOURCE_MONITOR','SERVICE_GROWTH'}
    report['missing_rule_types']=sorted(required-set(report['coverage']))
    assert not report['missing_rule_types'],f'Missing rule scenarios: {report["missing_rule_types"]}'
    report['status']='passed'
    (ROOT/'data/validation-report.json').write_text(json.dumps(jsonable_encoder(report),indent=2),encoding='utf-8')
    print(json.dumps({'status':report['status'],'covered_rule_types':len(report['coverage']),'rows':report['rows']},indent=2))
    return report
if __name__=='__main__':validate()
