"""Read compatible account/area assessments from a saved executive report.

No Snowflake session or inference is opened by this module. This is a labeled
projection of existing AI output, not a newly generated agent-specific summary.
"""
from datetime import datetime,timezone
from fastapi.encoders import jsonable_encoder
from shared.db import rows,one,dataset_version
from shared.saved_results import freshness
from llm_usage_metrics.assessment_prompt import PROMPT_VERSION

AREAS={
    'cost':{'spend','anomalies','forecast','savings','optimization','cost_warehouses','spenders'},
    'governance':{'performance','pipelines','replication','access','warehouses','workload'},
    'sre':{'performance','pipelines','replication','access','warehouses','workload','operations'},
    'knowledge_graph':{'rbac'},
}


def _time(value):
    if not value:return None
    return value if isinstance(value,datetime) else datetime.fromisoformat(str(value).replace('Z','+00:00'))


def operations_staleness(value,account):
    operations=next((s for s in value['calculated_sections'] if s['area']=='operations'),None)
    if not operations:return
    saved_data=operations.get('data',{})
    incidents=rows('SELECT status,count(*) count FROM sre_incidents WHERE account=%s GROUP BY status ORDER BY status',[account])
    actions=rows('SELECT status,count(*) count FROM sre_actions WHERE account=%s GROUP BY status ORDER BY status',[account])
    stale=(sorted(saved_data.get('incidents',[]),key=lambda r:r['status'])!=incidents
        or sorted(saved_data.get('actions',[]),key=lambda r:r['status'])!=actions)
    missing=set(value['missing_sections']);stale_sections=set(value.get('stale_sections',[]))
    if stale:missing.add('operations');stale_sections.add('operations')
    elif any(s['area']=='operations' for s in value['sections']):
        missing.discard('operations');stale_sections.discard('operations')
    value['missing_sections']=sorted(missing);value['stale_sections']=sorted(stale_sections)
    source_areas={s['area'] for s in value['calculated_sections']}-set(value.get('supplemented_sections',[]))
    value['incremental']['reused_sections']=len(source_areas-missing)


def project(source,selection,current,source_started=None,reference_generated=None):
    agent=selection['agent'];account=selection['account'];area=selection.get('area','overview')
    if agent not in AREAS or selection.get('question') or selection.get('analysis_mode','llm')!='llm':return None
    if source.get('assessment_version')!=PROMPT_VERSION or source.get('window_days')!=selection['days']:return None
    accounts=current['accounts']
    if len(accounts)!=1 or accounts[0]['status']=='syncing':return None
    window=next((w for w in source.get('evidence_windows',[]) if w['account']==account),None)
    if not window or not window.get('end'):return None
    selected=accounts[0]
    if window.get('label')!=selected['label'] or window.get('source')!=selected['source']:return None
    if _time(window.get('last_collected_at'))!=_time(selected.get('last_sync')):return None
    snapshot=source.get('snapshot')
    if snapshot:
        original=next((a for a in snapshot.get('accounts',[]) if a['id']==account),None)
        if original!=selected:return None
        if selected['source']=='reference' and snapshot.get('reference_generation')!=current.get('reference_generation'):return None
    elif selected['source']=='reference':
        # Compatibility for older preliminary reports without snapshot metadata:
        # never carry them across a synthetic-data generation.
        if not reference_generated or not source_started or _time(reference_generated)>_time(source_started):return None
    allowed=AREAS[agent] if area=='overview' else AREAS[agent]&{area}
    sections=[v for v in source.get('calculated_sections',[]) if v['account']==account and v['area'] in allowed]
    if not allowed or not sections:return None
    reports=[v for v in source.get('sections',[]) if v.get('account')==account and v.get('area') in allowed]
    if not reports:return None
    missing=sorted(allowed-({v['area'] for v in reports}&{v['area'] for v in sections}))
    def selected_items(field):
        return [v for v in source.get(field,[]) if v.get('account')==account and v.get('area') in allowed]
    now=datetime.now(timezone.utc).isoformat()
    value={key:source.get(key) for key in ('model','assessment_version','analysis_generated_at')}
    value.update({'summary':f'Showing saved Executive Dashboard AI assessments for {account}, '
        f'{selection["days"]} day(s). Existing section assessments, KPI explanations and proposed actions '
        'are reused below. No new agent-specific AI summary or model call was requested.',
        'status':'unknown','answer':'','assembled_report':True,'partial_report':False,
        'source_report_partial':bool(source.get('partial_report')),'reused_from_agent':'executive',
        'missing_sections':missing,
        'source_llm_account':source.get('llm_account'),'analysis_origin':{'llm_account':source.get('llm_account'),'model':source.get('model')},
        'llm_account':selection.get('llm_account'),'account':account,'account_scope':account,
        'window_days':selection['days'],'analysis_mode':'llm','analysis_method':'Saved Snowflake AI assessments',
        'assembled_at':now,'last_checked_at':now,'generated_at':source.get('analysis_generated_at') or source.get('partial_generated_at'),
        'snapshot':current,'dataset_version':dataset_version(account),'calculated_sections':sections,'sections':reports,
        'evidence_windows':[window],'account_assessments':[],'coverage':[v for v in source.get('coverage',[]) if v.get('account')==account],
        'charts':[v for v in source.get('charts',[]) if v.get('account')==account],
        'usage':[],'incremental':{'reused_sections':len(sections),'new_model_calls':0,'synthesis_skipped':True,'cross_agent_reuse':True},
        'notes':['Saved Executive Dashboard AI output was filtered to this data account and agent scope. '
            'Its original model/account provenance is retained. Recommendations require human approval.'],
        'workflow':['load_saved_executive_assessments','filter_account_and_area','reuse_without_inference']})
    for field in ('findings','recommendations','predictions','kpi_insights','evidence_gaps'):
        value[field]=selected_items(field)
    for recommendation in value['recommendations']:recommendation['needs_approval']=True
    return value


def saved_executive_view(selection):
    if selection['agent'] not in AREAS or selection.get('question') or selection.get('analysis_mode','llm')!='llm':return None
    current=freshness(selection['account'])
    pricing=one('SELECT price,currency FROM accounts WHERE id=%s',[selection['account']])
    manifest=one("SELECT details->>'generated_at' generated_at FROM dataset_manifest WHERE id='reference'")
    candidates=rows("""SELECT response,generated_at AS source_started,generated_at AS source_updated FROM llm_memory
        WHERE agent='executive' AND account='__estate__' AND days=%s AND tier=%s
        AND question='' AND analysis_mode='llm' AND response->>'assessment_version'=%s
        ORDER BY generated_at DESC LIMIT 5""",[selection['days'],selection['tier'],PROMPT_VERSION])
    candidates+=rows("""SELECT partial_result AS response,started_at AS source_started,partial_updated_at AS source_updated,id AS source_job_id
        FROM analysis_jobs WHERE arguments->>'agent'='executive'
        AND arguments->>'days'=%s AND arguments->>'tier'=%s AND COALESCE(arguments->>'question','')=''
        AND partial_result IS NOT NULL ORDER BY created_at DESC LIMIT 5""",[str(selection['days']),selection['tier']])
    candidates.sort(key=lambda row:row['source_updated'] or row['source_started'],reverse=True)
    for row in candidates:
        window=next((w for w in row['response'].get('evidence_windows',[]) if w['account']==selection['account']),None)
        if not window or not pricing or window.get('currency')!=pricing['currency'] or window.get('price_per_credit')!=pricing['price']:continue
        value=project(row['response'],selection,current,row['source_started'],(manifest or {}).get('generated_at'))
        if value:
            value['source_job_id']=row.get('source_job_id')
            value['source_refreshed_at']=row['source_updated']
            if selection['agent']=='sre':operations_staleness(value,selection['account'])
            # A fresh agent-specific section can fill gaps in older Executive
            # reports (notably SRE operations), without repeating shared areas.
            if value['missing_sections']:
                own=rows("""SELECT response FROM llm_memory WHERE agent=%s AND account=%s
                    AND area=%s AND days=%s AND tier=%s AND question='' AND analysis_mode='llm'
                    ORDER BY generated_at DESC LIMIT 5""",[selection['agent'],selection['account'],selection.get('area','overview'),selection['days'],selection['tier']])
                for saved in own:
                    if saved['response'].get('snapshot')==current and saved['response'].get('assessment_version')==PROMPT_VERSION:
                        value=combine(value,saved['response'])
                        if not value['missing_sections']:break
            if selection['agent']=='sre':operations_staleness(value,selection['account'])
            # Preserve the same adaptive-warehouse and approval checks as a new report.
            from llm_usage_metrics.workflow import validate
            checked=validate({**selection,'result':value,'notes':value['notes']})
            value=checked['result'];value['notes']=checked['notes']
            return jsonable_encoder(value)
    return None


def combine(base,additional,fresh=False):
    """Add only missing current account/area output; never overwrite shared work."""
    from llm_usage_metrics.incremental import canonical
    value=dict(base);missing=set(base.get('missing_sections',[]))
    account=base['account']
    supplied={v.get('area') for v in additional.get('calculated_sections',[]) if v.get('account')==account}&missing
    if not supplied:return value
    for field in ('calculated_sections','sections','kpi_insights','findings','recommendations','predictions','evidence_gaps'):
        additions=[v for v in additional.get(field,[]) if v.get('account')==account and v.get('area') in supplied]
        retained=[v for v in base.get(field,[]) if v.get('account')!=account or v.get('area') not in supplied]
        value[field]=list({canonical(v):v for v in [*retained,*additions]}.values())
    covered={v['area'] for v in value['sections']}
    value['missing_sections']=sorted(missing-covered)
    value['supplemented_sections']=sorted(set(base.get('supplemented_sections',[]))|supplied)
    value['incremental']={**base['incremental'],'supplemented_sections':len(value['supplemented_sections']),
        'new_model_calls':additional.get('incremental',{}).get('new_model_calls',0) if fresh else 0}
    value['usage']=additional.get('usage',[]) if fresh else []
    value['model']=', '.join(dict.fromkeys([base.get('model') or 'Unknown',additional.get('model') or 'Unknown']))
    if fresh:
        value['summary']='Saved Executive assessments were reused. Only these missing sections were analyzed: '+', '.join(sorted(supplied))+'.'
        value['analysis_generated_at']=additional.get('analysis_generated_at')
        value['notes']=[*base.get('notes',[]),'Only previously missing sections were supplied for new inference.']
        if additional.get('_incremental_manifest'):value['_incremental_manifest']=additional['_incremental_manifest']
    elif additional.get('analysis_generated_at'):
        original=_time(value.get('analysis_generated_at'));updated=_time(additional['analysis_generated_at'])
        if not original or updated>original:value['analysis_generated_at']=additional['analysis_generated_at']
    return value


def missing_evidence(selection,view):
    from llm_usage_metrics.assessment_evidence import collect_calculations
    dossier=collect_calculations(selection['agent'],view['evidence_windows'],selection['days'],
        selection.get('area','overview'),only_areas=set(view['missing_sections']))
    if not dossier['records']:raise ValueError('No calculation evidence is available for the missing sections. Saved Executive assessments remain available; no model call was started.')
    return {'agent':selection['agent'],'window_days':selection['days'],'windows':view['evidence_windows'],
        'records':dossier['records'],'calculated_sections':dossier['sections'],'calculation_gaps':dossier['gaps'],
        'charts':[],'coverage':[],'analysis_scope':'missing_sections',
        'scope_note':'Only agent-specific sections absent from the saved Executive assessment are supplied. Do not reassess other sections or infer a complete account assessment.'}
