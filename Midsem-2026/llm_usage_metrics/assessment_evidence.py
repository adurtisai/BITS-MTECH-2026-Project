"""Read-only calculation dossiers, built only during an explicit LLM refresh.

These are derived views of collected evidence, never extra events to add to raw totals.
The existing service formulas remain the source of deterministic KPI values.
"""
from fastapi.encoders import jsonable_encoder
from shared.db import rows

TITLES={'spend':'Spend and allocation','anomalies':'Spend anomalies','forecast':'Forecast',
 'savings':'Savings opportunities','optimization':'Optimization and observed changes',
 'cost_warehouses':'Warehouse efficiency','spenders':'Top spenders','workload':'Workload health',
 'performance':'Query performance','pipelines':'Task and pipeline failures','replication':'Replication and recovery',
 'access':'Access and authentication','warehouses':'Warehouses and workload','rbac':'RBAC and model drift',
 'operations':'SRE incidents and approvals'}

def jobs(agent,account,days,area):
    from cost_agent import service as cost
    from governance_agent import service as governance
    from knowledge_graph import service as graph
    from cost_agent.ml import forecast
    result=[]
    if agent in {'cost','executive'}:
        def anomalies():
            values=cost.anomalies(account,days)
            return {'kpis':{'anomalies':len(values)},'anomalies':values,'notes':['Rule: credits >= 1 and > 1.5 times prior seven-day mean. Output capped at 200; raw daily evidence is also supplied.']}
        def projected():
            value=forecast(account,30,'deterministic')
            return {**value,'kpis':{key:value.get(key,{}).get('credits') for key in ['next_30_days','month_end','year_end']},
                'notes':['Local statistical forecast uses up to 400 days of collected training history, separately from the selected observation window. Bounds are model estimates, not guarantees.']}
        def saved_ml():
            value=rows('SELECT generated_at,last_date,metrics FROM ml_metrics_snapshot WHERE account=%s',[account])
            return value
        def savings():
            value=cost.savings(account,days)
            return {**value,'kpis':{k:value[k] for k in ['total_est_credits_month','total_est_usd_month']}}
        def optimization():
            value=cost.optimizations(account,days)
            return {**value,'kpis':{'potential_improvements':len(value['potential']),'observed_comparisons':len(value['realized'])}}
        def warehouses():
            value=cost.warehouse_profiles(account,days)
            return {'kpis':{'warehouses':len(value),'standard_warehouses':sum(w['type']=='STANDARD' for w in value),
                'adaptive_warehouses':sum(w['type']=='ADAPTIVE' for w in value)},'warehouses':value}
        def spenders():
            data={key:cost.top_spenders(account,days,key) for key in ['user_name','role_name','database_name']}
            return {'kpis':{'reported_users':len(data['user_name']),'reported_roles':len(data['role_name']),'reported_databases':len(data['database_name'])},
                'breakdown':data,'notes':['Top-spender tables are ranked views, not account totals.']}
        def spend():
            value=cost.summary(account,days)
            value['saved_ml_metrics']=saved_ml()
            from cost_agent.lab_store import assessment_evidence
            value['saved_advanced_ml']=assessment_evidence(account)
            return value
        result.extend([('spend',spend),('anomalies',anomalies),('forecast',projected),('savings',savings),
            ('optimization',optimization),('cost_warehouses',warehouses),('spenders',spenders)])
    if agent in {'governance','sre','executive'}:
        areas=governance.AREAS if agent!='governance' or area=='overview' else [area]
        result.extend((key,lambda key=key:governance.area(account,key,days)) for key in areas)
    if agent in {'knowledge_graph','executive'}:
        def rbac():
            value=graph.insights(account)
            return {**value,'kpis':{key:value[key] for key in ['roles','users','grants']},
                'notes':['RBAC is the last collected inventory, not historical access. Finding object examples are bounded; aggregate counts and raw inventory coverage remain authoritative.']}
        result.append(('rbac',rbac))
    if agent in {'sre','executive'}:
        def operations():
            incidents=rows('SELECT status,count(*) count FROM sre_incidents WHERE account=%s GROUP BY status',[account])
            actions=rows('SELECT status,count(*) count FROM sre_actions WHERE account=%s GROUP BY status',[account])
            return {'kpis':{'open_incidents':sum(i['count'] for i in incidents if i['status']!='resolved'),
                'pending_approvals':sum(a['count'] for a in actions if a['status']=='pending')},
                'incidents':incidents,'actions':actions,'notes':['Current saved operational state. Counts are separate from selected-window event counts. No live health check or incident detection was performed by this assessment.']}
        result.append(('operations',operations))
    return result

def collect_calculations(agent,windows,days,area='overview',only_areas=None):
    sections=[];records=[];gaps=[]
    for window in windows:
        account=window['account']
        if not window.get('end'):
            gaps.append({'account':account,'area':'collection','source':'snapshot','limitation':'No collected snapshot exists.',
                'impact':'Health and calculations cannot be assessed.','action':'Collect data in Manage accounts.'})
            continue
        for key,load in jobs(agent,account,days,area):
            if only_areas is not None and key not in only_areas:continue
            try:
                data=jsonable_encoder(load())
                kpis=data.get('kpis',{})
                section={'account':account,'label':window['label'],'area':key,'title':TITLES[key],
                    'kpis':kpis,'method':'Deterministic calculation from collected PostgreSQL evidence',
                    'window_days':days,'evidence_start':window['start'],'evidence_end':window['end'],
                    'currency':window.get('currency'),'notes':data.get('notes',[]),'data':data}
                sections.append(section)
                records.append({'table':'calculation',**{k:v for k,v in section.items() if k!='data'}})
                # Keep individual detail rows independently batchable instead of slicing
                # one enormous calculation JSON object through arbitrary string offsets.
                for name,value in data.items():
                    if name in {'kpis','notes'}:continue
                    parts=value if isinstance(value,list) else [value]
                    for part in parts:records.append({'account':account,'table':'calculation','area':key,'detail':name,'value':part})
            except Exception as exc:
                gaps.append({'account':account,'area':key,'source':'calculation','limitation':f'Calculation unavailable ({type(exc).__name__}).',
                    'impact':'This section cannot be fully assessed.','action':'Review source coverage and calculation diagnostics.'})
    if agent=='executive':
        spending=[s for s in sections if s['area']=='spend']
        currencies={}
        for section in spending:
            currency=section.get('currency') or 'Unknown'
            currencies[currency]=currencies.get(currency,0)+(section['kpis'].get('usd') or 0)
        data={'cost_by_currency':[{'currency':key,'amount':value} for key,value in sorted(currencies.items())],
            'account_performance':[{'account':s['account'],**s['kpis']} for s in sections if s['area']=='performance'],
            'notes':['Cost amounts are grouped by each account configured currency; the legacy service field named usd is not combined across different currencies. Planning savings categories are not added.']}
        estate={'account':'__estate__','label':'All collected accounts','area':'estate','title':'Cross-account comparison',
            'kpis':{'accounts_in_scope':len(windows),'accounts_with_snapshot':sum(bool(w.get('end')) for w in windows),
                'accounts_without_snapshot':sum(not w.get('end') for w in windows),
                'selected_window_credits':sum(s['kpis'].get('credits') or 0 for s in spending)},
            'method':'Deterministic totals from per-account calculations; costs separated by currency',
            'window_days':days,'evidence_start':None,'evidence_end':None,'notes':data['notes'],'data':data}
        sections.append(estate)
        records.append({'table':'calculation',**estate})
    return jsonable_encoder({'sections':sections,'records':records,'gaps':gaps})

def chart_evidence(records):
    """Daily chart points from complete aggregates, never from LLM-generated numbers."""
    groups={}
    for row in records:
        table=row.get('table');day=row.get('query_day') if table=='queries' else row.get('usage_date') if table=='daily_cost' else None
        if not day:continue
        key=(row['account'],'queries' if table=='queries' else 'spend',str(day)[:10])
        point=groups.setdefault(key,{'account':key[0],'area':key[1],'day':key[2]})
        if table=='queries':
            values={'queries':row['row_count'],'failed':row['row_count'] if row.get('execution_status')!='SUCCESS' else 0,
                'queued_hours':(row.get('queued_ms') or 0)/3600000,
                'local_spill_gb':(row.get('local_spill_bytes') or 0)/1024**3,'remote_spill_gb':(row.get('remote_spill_bytes') or 0)/1024**3}
        else:values={'credits':row.get('credits') or 0}
        for name,value in values.items():point[name]=point.get(name,0)+value
    return list(groups[key] for key in sorted(groups))
