"""Reuse completed account assessments when only another account was refreshed."""
from copy import deepcopy
from shared.db import rows
from llm_usage_metrics.assessment_prompt import PROMPT_VERSION

FIELDS=('sections','kpi_insights','findings','recommendations','predictions','evidence_gaps')


def apply(s):
    evidence=s['evidence']
    if s['agent']!='executive' or s.get('question') or evidence.get('account_reuse_applied'):return evidence
    from llm_usage_metrics.incremental import canonical,fingerprint
    from llm_usage_metrics.complete_analysis import batches
    from llm_usage_metrics.analysis_jobs import save_prepared_input
    current=s.get('input_snapshot') or {}
    candidates=rows("""SELECT id,partial_result AS response FROM analysis_jobs
        WHERE arguments->>'agent'='executive' AND arguments->>'days'=%s
        AND arguments->>'tier'=%s AND COALESCE(arguments->>'question','')=''
        AND partial_result IS NOT NULL AND progress->>'groups_done'=progress->>'groups_total'
        AND id<>%s ORDER BY created_at DESC LIMIT 12""",[str(s['days']),s['tier'],s.get('job_id') or ''])
    candidates+=rows("""SELECT id::text,response FROM llm_memory WHERE agent='executive'
        AND days=%s AND tier=%s AND question='' AND analysis_mode='llm'
        ORDER BY generated_at DESC LIMIT 5""",[s['days'],s['tier']])
    result=deepcopy(evidence);packets=[];reused={}
    accounts={a['id']:a for a in current.get('accounts',[])}
    for window in evidence.get('windows',[]):
        account=window['account'];now=accounts.get(account)
        if not now or not window.get('end'):continue
        current_sections={v['area']:v for v in evidence.get('calculated_sections',[]) if v['account']==account}
        for candidate in candidates:
            source=candidate['response'];snapshot=source.get('snapshot') or {}
            if source.get('assessment_version')!=PROMPT_VERSION or source.get('window_days')!=s['days']:continue
            old=next((a for a in snapshot.get('accounts',[]) if a['id']==account),None)
            if old!=now:continue
            if now['source']=='reference' and snapshot.get('reference_generation')!=current.get('reference_generation'):continue
            before=next((w for w in source.get('evidence_windows',[]) if w['account']==account),None)
            if not before or any(before.get(k)!=window.get(k) for k in ('start','end','currency','price_per_credit')):continue
            saved_sections={v['area']:v for v in source.get('calculated_sections',[]) if v['account']==account}
            if not set(current_sections)<=set(saved_sections):continue
            reports=[v for v in source.get('sections',[]) if v.get('account')==account]
            if not reports:continue
            changed_operations=(current_sections.get('operations',{}).get('data')!=saved_sections.get('operations',{}).get('data'))
            excluded={'operations'} if changed_operations else set()
            if not any(v.get('area') not in excluded for v in reports):continue
            selected=[v for v in source.get('calculated_sections',[]) if v['account']==account and v['area'] not in excluded]
            result['calculated_sections']=[v for v in result.get('calculated_sections',[]) if v['account']!=account or v['area'] in excluded]+selected
            result['records']=[r for r in result['records'] if r.get('account')!=account or (r.get('table')=='calculation' and r.get('area') in excluded)]
            result['charts']=[v for v in result.get('charts',[]) if v.get('account')!=account]+[v for v in source.get('charts',[]) if v.get('account')==account]
            entries=[{'field':field,'value':v} for field in FIELDS for v in source.get(field,[])
                if v.get('account')==account and v.get('area') not in excluded]
            # Preserve every saved finding/explanation, bounding packet size so
            # reusing a complete account does not create a huge reducer input.
            for index,chunk in enumerate(batches(entries,limit=16000)):
                report={field:[] for field in FIELDS}
                report.update({'summary':'Saved AI assessments for '+account,
                    'answer':'','status':'attention','model':', '.join(sorted({v.strip() for v in (source.get('model') or 'Saved models').split(',') if v.strip()}))})
                for item in chunk:
                    if 'field' in item:report[item['field']].append(item['value'])
                    else:report.setdefault('saved_text_fragments',[]).append(item)
                reference={'account':account,'snapshot':now,
                    'generation':snapshot.get('reference_generation') if now['source']=='reference' else None,'packet':index,'content':fingerprint(report)}
                packets.append({'unit_id':canonical([account,'saved_account_assessment',index]),
                    'account':account,'family':'saved_account','records':[reference],
                    'saved_result':report,'source_llm_account':source.get('llm_account'),
                    'source_job_id':candidate['id'],
                    'source_origins':source.get('reused_group_origins',[])})
            reused[account]=candidate['id'];break
    result['account_reuse_applied']=True;result['saved_account_packets']=packets
    result['saved_accounts_reused']=reused
    save_prepared_input(s.get('job_id'),current,result)
    return result
