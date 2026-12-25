from shared.db import rows
from cost_agent.service import summary,savings
from governance_agent.service import workload,replication,pipelines,access

def overview(days=7,account_ids=None):
    accounts=[];notes=[]
    for a in rows('SELECT id,label,source,status,last_sync FROM accounts ORDER BY id'):
        if account_ids is not None and a['id'] not in account_ids:continue
        try:
            cost=summary(a['id'],days);sav=savings(a['id'],days);w=workload(a['id'],days);r=replication(a['id'],days);p=pipelines(a['id'],days);ac=access(a['id'],days)
            accounts.append({**a,'credits':cost['kpis']['credits'],'usd':cost['kpis']['usd'],'savings_usd_month':sav['total_est_usd_month'],
                'overall_score':w['scores']['overall'],'scores':w['scores'],'pipeline_success_pct':p['kpis']['success_pct'],'login_failure_pct':ac['kpis']['failure_pct'],
                'rpo_min':r['kpis']['current_rpo_min'],'rpo_assurance_pct':r['kpis']['rpo_assurance_pct'],'findings':len(w['findings'])+len(r['findings'])+len(p['findings'])+len(ac['findings']),
                'top_risks':(r['findings']+w['findings']+p['findings']+ac['findings'])[:8]})
        except Exception as e:notes.append(f'{a["label"]}: evidence unavailable ({type(e).__name__}).')
    return {'accounts':accounts,'totals':{'credits':sum(a['credits'] for a in accounts),'usd':sum(a['usd'] for a in accounts),'savings_usd_month':sum(a['savings_usd_month'] for a in accounts)},
        'most_expensive_account':max(accounts,key=lambda a:a['usd'])['id'] if accounts else None,
        'healthiest_account':max(accounts,key=lambda a:a['overall_score'])['id'] if accounts else None,
        'least_healthy_account':min(accounts,key=lambda a:a['overall_score'])['id'] if accounts else None,'notes':notes,'partial':bool(notes),'window_days':days}
